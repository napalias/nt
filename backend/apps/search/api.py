from __future__ import annotations

import hashlib
import logging
from datetime import datetime
from decimal import Decimal
from functools import wraps
from typing import Annotated

from django.conf import settings
from django.contrib.gis.db.models.functions import Distance
from django.contrib.gis.geos import Point
from django.contrib.gis.measure import D
from django.core.cache import cache
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django_ratelimit.core import is_ratelimited
from ninja import Field, Query, Router, Schema, Status
from ninja.errors import HttpError
from pydantic import StringConstraints

from apps.cadastre.models import CadastralPlot, HeritageObject, SpecialLandUseCondition
from apps.developers.models import Developer
from apps.geo.geocoder import GeocoderUnavailable, nominatim_search
from apps.listings.models import ExcludedListing, Listing
from apps.listings.textnorm import fold
from apps.permits.models import BuildingPermit
from apps.personal.feed import match_count
from apps.personal.schemas import AreaRadius, ErrorOut, HomeDistance, Lat, Lng
from apps.planning.models import PlanningDocument
from apps.search.models import SavedSearch

logger = logging.getLogger(__name__)

router = Router(tags=["search"])


def ratelimit(rate: str = "60/m", key: str = "ip", group: str | None = None):
    """Decorator to apply rate limiting to django-ninja endpoints."""

    def decorator(func):
        @wraps(func)
        def wrapper(request, *args, **kwargs):
            ratelimited = is_ratelimited(
                request=request,
                group=group or f"api:{func.__name__}",
                key=key,
                rate=rate,
                increment=True,
            )
            if ratelimited:
                return JsonResponse(
                    {"detail": "Rate limit exceeded. Try again later."},
                    status=429,
                )
            return func(request, *args, **kwargs)

        return wrapper

    return decorator


MAX_RESULTS = 200
MAX_RADIUS_M = 50_000


class SearchParams(Schema):
    lat: float
    lng: float
    radius_m: int = settings.DEFAULT_SEARCH_RADIUS_M
    min_price: float | None = None
    max_price: float | None = None
    rooms: int | None = None
    property_type: str | None = None
    listing_type: str | None = None
    is_new_construction: bool | None = None


class ListingOut(Schema):
    id: int
    source: str
    source_url: str
    title: str
    property_type: str
    listing_type: str
    price: float | None
    price_per_sqm: float | None
    currency: str
    area_sqm: float | None
    plot_area_ares: float | None
    rooms: int | None
    floor: int | None
    total_floors: int | None
    year_built: int | None
    building_type: str
    is_new_construction: bool
    address_raw: str
    city: str
    district: str
    lat: float
    lng: float
    photo_urls: list[str]
    distance_m: float


class SearchResponse(Schema):
    center: dict
    radius_m: int
    count: int
    results: list[ListingOut]


class GeocodeResult(Schema):
    lat: float
    lng: float
    display_name: str


class SearchDefaultsOut(Schema):
    radius_m: int


@router.get("/search/defaults", response=SearchDefaultsOut)
def search_defaults(request):
    """Search defaults the frontend reads instead of hardcoding them."""
    return {"radius_m": settings.DEFAULT_SEARCH_RADIUS_M}


@router.get("/search", response=SearchResponse)
@ratelimit(rate="60/m", key="ip")
def search_listings(request, params: Query[SearchParams]):
    """Search listings within a radius of a point, with optional filters."""
    center = Point(params.lng, params.lat, srid=4326)
    radius_m = min(params.radius_m, MAX_RADIUS_M)

    qs = (
        Listing.objects.filter(
            is_active=True,
            location__dwithin=(center, D(m=radius_m)),
        )
        .exclude(exclusion__isnull=False)
        .annotate(distance=Distance("location", center))
        .order_by("distance")
    )

    if params.min_price is not None:
        qs = qs.filter(price__gte=params.min_price)
    if params.max_price is not None:
        qs = qs.filter(price__lte=params.max_price)
    if params.rooms is not None:
        qs = qs.filter(rooms=params.rooms)
    if params.property_type:
        qs = qs.filter(property_type=params.property_type)
    if params.listing_type:
        qs = qs.filter(listing_type=params.listing_type)
    if params.is_new_construction is not None:
        qs = qs.filter(is_new_construction=params.is_new_construction)

    listings = qs[:MAX_RESULTS]

    return {
        "center": {"lat": params.lat, "lng": params.lng},
        "radius_m": radius_m,
        "count": len(listings),
        "results": [_listing_to_out(listing) for listing in listings],
    }


@router.get("/geocode", response=list[GeocodeResult])
@ratelimit(rate="60/m", key="ip")
def geocode(request, q: str):
    """Geocode an address via Nominatim. Returns the top matches, remembered for a day per
    folded query so typing the same place again does not reach Nominatim. [] means "nothing
    found"; a geocoder that does not answer (or answers with junk) is 503 with a Lithuanian
    `detail`, so the page can tell the two apart, and is not remembered."""
    key = "geocode:search:" + hashlib.sha1(fold(q).encode()).hexdigest()
    cached = cache.get(key)
    if cached is not None:
        return cached
    try:
        results = nominatim_search(q, limit=settings.GEOCODE_SEARCH_RESULTS, addressdetails=True)
        found = [
            {
                "lat": float(r["lat"]),
                "lng": float(r["lon"]),
                "display_name": r["display_name"],
            }
            for r in results
        ]
    except (GeocoderUnavailable, KeyError, TypeError, ValueError):
        logger.warning("Nominatim request failed for q=%s", q, exc_info=True)
        raise HttpError(503, "Adresų paieška dabar neveikia: geokoderis neatsako.") from None
    cache.set(key, found, settings.GEOCODE_SEARCH_CACHE_S)
    return found


# --- Saved searches ---


# A saved filter is a named set of optional conditions the list applies with one click and
# the daily digest uses. Never deleted: DELETE switches it off (is_active=false), so its
# digest history stays. Bodies are checked twice: field by field by the schema, then as a
# whole (lat with lng, min below max) after a PATCH is merged into the stored row.

NonNegative = Annotated[float, Field(ge=0)]
SearchName = Annotated[str, Field(min_length=1, max_length=200)]
SearchRooms = Annotated[int, Field(ge=1, le=50)]
SearchKeyword = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50)
]
SearchKeywords = Annotated[list[SearchKeyword], Field(max_length=20)]
# Compared with Listing.keyword_score, which may be negative; NaN and infinities are refused
# (Python's JSON parser accepts them).
AlertScore = Annotated[float, Field(allow_inf_nan=False)]


class SavedSearchIn(Schema):
    name: SearchName
    lat: Lat | None = Field(default=None, description="With lng; none of both means anywhere")
    lng: Lng | None = None
    radius_m: AreaRadius = settings.DEFAULT_SEARCH_RADIUS_M
    min_price: NonNegative | None = None
    max_price: NonNegative | None = None
    rooms: SearchRooms | None = None
    property_type: str = Field(default="", description="Legacy single type; use property_types")
    property_types: list[Listing.PropertyType] = Field(default=[], description="Empty: any")
    listing_type: Listing.ListingType = Listing.ListingType.SALE
    is_new_construction: bool | None = Field(default=None, description="None: either")
    min_area_sqm: NonNegative | None = None
    max_area_sqm: NonNegative | None = None
    min_plot_ares: NonNegative | None = None
    max_plot_ares: NonNegative | None = None
    keywords: SearchKeywords = Field(default=[], description="Words that must all appear")
    max_home_distance_m: HomeDistance | None = None
    hide_disliked: bool = True
    include_in_digest: bool = True
    instant_alert: bool = Field(default=False, description="Send a new match at once")
    alert_min_score: AlertScore | None = Field(
        default=None, description="Instant alerts only for ads with keyword_score >= this"
    )
    is_active: bool = True


class SavedSearchPatch(Schema):
    """Partial. Fields typed without `| None` may be left out but not sent as null."""

    name: SearchName = None
    lat: Lat | None = None
    lng: Lng | None = None
    radius_m: AreaRadius = None
    min_price: NonNegative | None = None
    max_price: NonNegative | None = None
    rooms: SearchRooms | None = None
    property_type: str = None
    property_types: list[Listing.PropertyType] = None
    listing_type: Listing.ListingType = None
    is_new_construction: bool | None = None
    min_area_sqm: NonNegative | None = None
    max_area_sqm: NonNegative | None = None
    min_plot_ares: NonNegative | None = None
    max_plot_ares: NonNegative | None = None
    keywords: SearchKeywords = None
    max_home_distance_m: HomeDistance | None = None
    hide_disliked: bool = None
    include_in_digest: bool = None
    instant_alert: bool = None
    alert_min_score: AlertScore | None = Field(default=None, description="null: no threshold")
    is_active: bool = None


class SavedSearchOut(Schema):
    id: int
    name: str
    lat: float | None = Field(description="None: the filter has no location limit")
    lng: float | None
    radius_m: int
    min_price: float | None
    max_price: float | None
    rooms: int | None
    property_type: str
    property_types: list[str]
    listing_type: str
    is_new_construction: bool | None
    min_area_sqm: float | None
    max_area_sqm: float | None
    min_plot_ares: float | None
    max_plot_ares: float | None
    keywords: list[str]
    max_home_distance_m: int | None
    hide_disliked: bool
    include_in_digest: bool
    instant_alert: bool
    alert_min_score: float | None = Field(description="None: every match is alerted")
    is_active: bool
    created_at: datetime
    updated_at: datetime
    last_notified_at: datetime
    match_count: int = Field(
        description="Ads GET /api/listings/?saved_search=<id> lists now (the 'all' view)"
    )


_SAVED_SEARCH_DECIMALS = frozenset(
    {"min_price", "max_price", "min_area_sqm", "max_area_sqm", "min_plot_ares", "max_plot_ares"}
)
_SAVED_SEARCH_RANGES = (
    ("min_price", "max_price"),
    ("min_area_sqm", "max_area_sqm"),
    ("min_plot_ares", "max_plot_ares"),
)


def _apply_saved_search_fields(search: SavedSearch, values: dict) -> None:
    """Copy schema values onto the model: floats to Decimal, enum members to their value."""
    for field, value in values.items():
        if field in _SAVED_SEARCH_DECIMALS and value is not None:
            value = Decimal(str(value))
        elif field == "property_types":
            value = list(dict.fromkeys(str(v) for v in value))
        elif field == "listing_type":
            value = str(value)
        setattr(search, field, value)


def _saved_search_problems(search: SavedSearch) -> list[str]:
    """What is wrong with the filter as a whole (each field is already valid on its own)."""
    problems = []
    if (search.lat is None) != (search.lng is None):
        problems.append("lat and lng go together: give both or neither")
    for low, high in _SAVED_SEARCH_RANGES:
        low_value, high_value = getattr(search, low), getattr(search, high)
        if low_value is not None and high_value is not None and low_value > high_value:
            problems.append(f"{low} is above {high}")
    if search.property_type and search.property_type not in Listing.PropertyType.values:
        problems.append(f"Unknown property_type {search.property_type!r}")
    return problems


def _save_checked(search: SavedSearch) -> None:
    problems = _saved_search_problems(search)
    if problems:
        raise HttpError(422, "; ".join(problems))
    search.save()


@router.post("/searches", response={201: SavedSearchOut, 422: ErrorOut})
def create_saved_search(request, payload: SavedSearchIn):
    """Save a filter. Every condition is optional; no lat/lng means anywhere."""
    search = SavedSearch()
    _apply_saved_search_fields(search, payload.model_dump())
    _save_checked(search)
    return Status(201, _saved_search_to_out(search))


@router.get("/searches", response=list[SavedSearchOut])
def list_saved_searches(request, include_inactive: bool = False):
    """Newest first. Switched-off filters only with include_inactive=true."""
    qs = SavedSearch.objects.all()
    if not include_inactive:
        qs = qs.filter(is_active=True)
    return [_saved_search_to_out(s) for s in qs]


@router.patch("/searches/{search_id}", response={200: SavedSearchOut, 404: ErrorOut, 422: ErrorOut})
def patch_saved_search(request, search_id: int, payload: SavedSearchPatch):
    """Change only the fields sent; `is_active: true` brings a switched-off filter back."""
    search = get_object_or_404(SavedSearch, pk=search_id)
    _apply_saved_search_fields(search, payload.model_dump(include=payload.model_fields_set))
    _save_checked(search)
    return _saved_search_to_out(search)


@router.delete("/searches/{search_id}", response={200: SavedSearchOut, 404: ErrorOut})
def delete_saved_search(request, search_id: int):
    """Switch the filter off (is_active=false). The row and its digest history stay; PATCH
    with `is_active: true` restores it."""
    search = get_object_or_404(SavedSearch, pk=search_id)
    if search.is_active:
        search.is_active = False
        search.save(update_fields=["is_active", "updated_at"])
    return _saved_search_to_out(search)


def _decimal_or_none(value: Decimal | None) -> float | None:
    return float(value) if value is not None else None


def _saved_search_to_out(search: SavedSearch) -> SavedSearchOut:
    return SavedSearchOut(
        id=search.pk,
        name=search.name,
        lat=search.lat,
        lng=search.lng,
        radius_m=search.radius_m,
        min_price=_decimal_or_none(search.min_price),
        max_price=_decimal_or_none(search.max_price),
        rooms=search.rooms,
        property_type=search.property_type,
        property_types=list(search.property_types or []),
        listing_type=search.listing_type,
        is_new_construction=search.is_new_construction,
        min_area_sqm=_decimal_or_none(search.min_area_sqm),
        max_area_sqm=_decimal_or_none(search.max_area_sqm),
        min_plot_ares=_decimal_or_none(search.min_plot_ares),
        max_plot_ares=_decimal_or_none(search.max_plot_ares),
        keywords=list(search.keywords or []),
        max_home_distance_m=search.max_home_distance_m,
        hide_disliked=search.hide_disliked,
        include_in_digest=search.include_in_digest,
        instant_alert=search.instant_alert,
        alert_min_score=search.alert_min_score,
        is_active=search.is_active,
        created_at=search.created_at,
        updated_at=search.updated_at,
        last_notified_at=search.last_notified_at,
        # A few queries per filter; there are a handful of filters, not hundreds.
        match_count=match_count(search),
    )


def _listing_to_out(listing: Listing) -> dict:
    return {
        "id": listing.id,
        "source": listing.source,
        "source_url": listing.source_url,
        "title": listing.title,
        "property_type": listing.property_type,
        "listing_type": listing.listing_type,
        "price": float(listing.price) if listing.price else None,
        "price_per_sqm": float(listing.price_per_sqm) if listing.price_per_sqm else None,
        "currency": listing.currency,
        "area_sqm": float(listing.area_sqm) if listing.area_sqm else None,
        "plot_area_ares": float(listing.plot_area_ares) if listing.plot_area_ares else None,
        "rooms": listing.rooms,
        "floor": listing.floor,
        "total_floors": listing.total_floors,
        "year_built": listing.year_built,
        "building_type": listing.building_type,
        "is_new_construction": listing.is_new_construction,
        "address_raw": listing.address_raw,
        "city": listing.city,
        "district": listing.district,
        "lat": listing.location.y,
        "lng": listing.location.x,
        "photo_urls": listing.photo_urls or [],
        "distance_m": round(listing.distance.m, 1),
    }


def _listing_to_out_simple(listing: Listing) -> dict:
    """Listing serializer for contexts where distance annotation is not available."""
    return {
        "id": listing.id,
        "source": listing.source,
        "source_url": listing.source_url,
        "title": listing.title,
        "property_type": listing.property_type,
        "listing_type": listing.listing_type,
        "price": float(listing.price) if listing.price else None,
        "price_per_sqm": float(listing.price_per_sqm) if listing.price_per_sqm else None,
        "currency": listing.currency,
        "area_sqm": float(listing.area_sqm) if listing.area_sqm else None,
        "plot_area_ares": float(listing.plot_area_ares) if listing.plot_area_ares else None,
        "rooms": listing.rooms,
        "floor": listing.floor,
        "total_floors": listing.total_floors,
        "year_built": listing.year_built,
        "building_type": listing.building_type,
        "is_new_construction": listing.is_new_construction,
        "address_raw": listing.address_raw,
        "city": listing.city,
        "district": listing.district,
        "lat": listing.location.y,
        "lng": listing.location.x,
        "photo_urls": listing.photo_urls or [],
    }


# --- Multi-layer full search ---


MAX_FULL_RESULTS_PER_LAYER = 200

PROPERTY_REPORT_NEARBY_M = 100


class FullSearchParams(Schema):
    lat: float
    lng: float
    radius_m: int = settings.DEFAULT_SEARCH_RADIUS_M


class PermitSummaryOut(Schema):
    id: int
    permit_number: str
    applicant_name: str
    status: str
    issued_at: str | None
    building_purpose: str
    project_type: str
    lat: float | None
    lng: float | None
    source_url: str


class DeveloperSummaryOut(Schema):
    id: int
    name: str
    company_code: str
    active_permits_count: int
    registered_point: list[float] | None


class PlanningSummaryOut(Schema):
    id: int
    title: str
    doc_type: str
    status: str
    max_floors: int | None
    allowed_uses: list
    source_url: str


class HeritageOut(Schema):
    type: str = "heritage_zone"
    kvr_code: str
    name: str
    protection_level: str


class SpecialLandUseOut(Schema):
    type: str = "special_land_use"
    category: str
    description: str


class RestrictionsOut(Schema):
    heritage: list[HeritageOut]
    special_land_use: list[SpecialLandUseOut]


class FullSearchResponse(Schema):
    center: dict
    radius_m: int
    listings: list[dict]
    permits: list[PermitSummaryOut]
    developers: list[DeveloperSummaryOut]
    planning: list[PlanningSummaryOut]
    restrictions: RestrictionsOut


@router.get("/search/full", response=FullSearchResponse)
@ratelimit(rate="60/m", key="ip")
def search_full(request, params: Query[FullSearchParams]):
    """Multi-layer search: returns listings, permits, developers, planning docs,
    and restrictions within a radius of a point."""
    center = Point(params.lng, params.lat, srid=4326)
    radius_m = min(params.radius_m, MAX_RADIUS_M)

    # Listings
    listings_qs = (
        Listing.objects.filter(
            is_active=True,
            location__dwithin=(center, D(m=radius_m)),
        )
        .exclude(exclusion__isnull=False)
        .annotate(distance=Distance("location", center))
        .order_by("distance")[:MAX_FULL_RESULTS_PER_LAYER]
    )

    # Permits
    permits_qs = BuildingPermit.objects.filter(
        location__dwithin=(center, D(m=radius_m)),
    ).order_by("-issued_at")[:MAX_FULL_RESULTS_PER_LAYER]

    # Developers (by registered office)
    developers_qs = Developer.objects.filter(
        registered_address_point__dwithin=(center, D(m=radius_m)),
    ).order_by("name")[:MAX_FULL_RESULTS_PER_LAYER]

    # Planning documents (boundary intersects search circle)
    planning_qs = PlanningDocument.objects.filter(
        boundary__dwithin=(center, D(m=radius_m)),
    ).order_by("-approved_at")[:MAX_FULL_RESULTS_PER_LAYER]

    # Restrictions - heritage
    heritage_qs = HeritageObject.objects.filter(
        geometry__dwithin=(center, D(m=radius_m)),
    )[:MAX_FULL_RESULTS_PER_LAYER]

    # Restrictions - special land use
    slu_qs = SpecialLandUseCondition.objects.filter(
        geometry__dwithin=(center, D(m=radius_m)),
    )[:MAX_FULL_RESULTS_PER_LAYER]

    return {
        "center": {"lat": params.lat, "lng": params.lng},
        "radius_m": radius_m,
        "listings": [_listing_to_out(listing) for listing in listings_qs],
        "permits": [_permit_summary(p) for p in permits_qs],
        "developers": [_developer_summary(d) for d in developers_qs],
        "planning": [_planning_summary(doc) for doc in planning_qs],
        "restrictions": {
            "heritage": [_heritage_out(h) for h in heritage_qs],
            "special_land_use": [_slu_out(s) for s in slu_qs],
        },
    }


# --- Property report ---


class CadastralPlotOut(Schema):
    id: int
    cadastral_number: str
    area_sqm: float
    purpose: str
    purpose_category: str
    municipality: str


class PropertyReportResponse(Schema):
    plot: CadastralPlotOut | None
    listings: list[dict]
    permits: list[PermitSummaryOut]
    planning: list[PlanningSummaryOut]
    developers: list[DeveloperSummaryOut]
    restrictions: RestrictionsOut


class PropertyReportErrorOut(Schema):
    detail: str


@router.get(
    "/property/{path:cadastral_number}",
    response=PropertyReportResponse,
)
@ratelimit(rate="60/m", key="ip")
def property_report(request, cadastral_number: str):
    """Assemble everything we know about a single cadastral plot."""
    plot = get_object_or_404(CadastralPlot, cadastral_number=cadastral_number)

    plot_geom = plot.geometry

    # Listings within 100m of the plot centroid
    centroid = plot_geom.centroid
    nearby_listings = (
        Listing.objects.filter(
            is_active=True,
            location__dwithin=(centroid, D(m=PROPERTY_REPORT_NEARBY_M)),
        )
        .exclude(exclusion__isnull=False)
        .order_by("-scraped_at")[:MAX_FULL_RESULTS_PER_LAYER]
    )

    # Permits matching the cadastral number
    permits = BuildingPermit.objects.filter(
        cadastral_number=cadastral_number,
    ).order_by("-issued_at")[:MAX_FULL_RESULTS_PER_LAYER]

    # Planning documents whose boundary intersects the plot geometry
    planning = PlanningDocument.objects.filter(
        boundary__intersects=plot_geom,
    ).order_by("-approved_at")[:MAX_FULL_RESULTS_PER_LAYER]

    # Heritage objects intersecting the plot
    heritage = HeritageObject.objects.filter(
        geometry__intersects=plot_geom,
    )[:MAX_FULL_RESULTS_PER_LAYER]

    # Special land use conditions intersecting the plot
    slu = SpecialLandUseCondition.objects.filter(
        geometry__intersects=plot_geom,
    )[:MAX_FULL_RESULTS_PER_LAYER]

    # Developers with permits on this plot
    developer_ids = (
        BuildingPermit.objects.filter(cadastral_number=cadastral_number)
        .exclude(applicant__isnull=True)
        .values_list("applicant_id", flat=True)
        .distinct()
    )
    developers = Developer.objects.filter(id__in=developer_ids)

    return 200, {
        "plot": _cadastral_plot_out(plot),
        "listings": [_listing_to_out_simple(listing) for listing in nearby_listings],
        "permits": [_permit_summary(p) for p in permits],
        "planning": [_planning_summary(doc) for doc in planning],
        "developers": [_developer_summary(d) for d in developers],
        "restrictions": {
            "heritage": [_heritage_out(h) for h in heritage],
            "special_land_use": [_slu_out(s) for s in slu],
        },
    }


# --- Serialization helpers ---


def _permit_summary(permit: BuildingPermit) -> dict:
    return {
        "id": permit.id,
        "permit_number": permit.permit_number,
        "applicant_name": permit.applicant_name,
        "status": permit.status,
        "issued_at": permit.issued_at.isoformat() if permit.issued_at else None,
        "building_purpose": permit.building_purpose,
        "project_type": permit.project_type,
        "lat": permit.location.y if permit.location else None,
        "lng": permit.location.x if permit.location else None,
        "source_url": permit.source_url,
    }


def _developer_summary(dev: Developer) -> dict:
    active_count = BuildingPermit.objects.filter(
        applicant=dev, status__in=["issued", "in_progress"]
    ).count()
    return {
        "id": dev.id,
        "name": dev.name,
        "company_code": dev.company_code,
        "active_permits_count": active_count,
        "registered_point": (
            [dev.registered_address_point.y, dev.registered_address_point.x]
            if dev.registered_address_point
            else None
        ),
    }


def _planning_summary(doc: PlanningDocument) -> dict:
    return {
        "id": doc.id,
        "title": doc.title,
        "doc_type": doc.doc_type,
        "status": doc.status,
        "max_floors": doc.max_floors,
        "allowed_uses": doc.allowed_uses or [],
        "source_url": doc.source_url,
    }


def _heritage_out(obj: HeritageObject) -> dict:
    return {
        "type": "heritage_zone",
        "kvr_code": obj.kvr_code,
        "name": obj.name,
        "protection_level": obj.protection_level,
    }


def _slu_out(cond: SpecialLandUseCondition) -> dict:
    return {
        "type": "special_land_use",
        "category": cond.category,
        "description": cond.description,
    }


def _cadastral_plot_out(plot: CadastralPlot) -> dict:
    return {
        "id": plot.id,
        "cadastral_number": plot.cadastral_number,
        "area_sqm": plot.area_sqm,
        "purpose": plot.purpose,
        "purpose_category": plot.purpose_category,
        "municipality": plot.municipality,
    }


# --- Listing exclusion ---


class ValidityCheckQueued(Schema):
    queued: bool
    task_id: str
    batch_size: int


class ValidityCheckUnavailable(Schema):
    detail: str


# Listings one button press checks; the worker spaces requests to a site 3 s or more apart.
VALIDITY_CHECK_BATCH = 50


@router.post("/check-validity", response={202: ValidityCheckQueued, 503: ValidityCheckUnavailable})
def check_validity(request):
    """Queue a validity check of the least recently checked active listings and answer at
    once. The check itself (up to 50 polite fetches, minutes of work) runs on the worker;
    its results show on each listing (last_checked_at, last_check_result)."""
    from apps.listings.tasks import check_listing_validity

    try:
        result = check_listing_validity.delay(batch_size=VALIDITY_CHECK_BATCH)
    except Exception:
        logger.exception("Could not queue the validity check")
        return Status(503, {"detail": "Užduočių eilė nepasiekiama; bandykite vėliau."})
    return Status(
        202, {"queued": True, "task_id": str(result.id), "batch_size": VALIDITY_CHECK_BATCH}
    )


class ExcludeIn(Schema):
    reason: str = ""


class ExcludeOut(Schema):
    listing_id: int
    reason: str
    excluded_at: str


@router.post("/exclude/{listing_id}", response=ExcludeOut)
def exclude_listing(request, listing_id: int, payload: ExcludeIn):
    """Mark a listing as excluded so it no longer appears in search results."""
    listing = get_object_or_404(Listing, id=listing_id)
    exclusion, _created = ExcludedListing.objects.update_or_create(
        listing=listing,
        defaults={"reason": payload.reason},
    )
    return {
        "listing_id": listing.id,
        "reason": exclusion.reason,
        "excluded_at": exclusion.excluded_at.isoformat(),
    }


@router.delete("/exclude/{listing_id}")
def unexclude_listing(request, listing_id: int):
    """Remove the exclusion from a listing so it appears in search results again."""
    listing = get_object_or_404(Listing, id=listing_id)
    deleted, _ = ExcludedListing.objects.filter(listing=listing).delete()
    if not deleted:
        return {"ok": False, "detail": "Listing was not excluded"}
    return {"ok": True}
