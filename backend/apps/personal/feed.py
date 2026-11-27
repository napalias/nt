"""The unified listing feed, mounted at /api/listings/: one row per property (cross-source
duplicates folded into one, with every source link), carrying price drops, the owner's marks,
keyword score, hidden-by-disliked-area and distance from home.

How it is decided, so the list, the map, the tab counts and a saved filter's match_count
always agree (they all go through `feed_queryset` and `view_q`):

- One row per property. `one_per_property` picks each cluster's representative over all
  its members, whatever the filters say, and the filters then judge the property by that
  representative's price, size, place and dates. Exception: `sources` matches a property
  when any of its listings comes from one of the named portals.
- Marks belong to the property: a favourite, a seen mark or a stage on any of its listings
  counts (`is_favourite`, `seen_at`, "new" when there is no previous visit, the `stage`
  filter), PUT mark writes to all of them (apps/personal/services.apply_mark_to_property),
  and a row shows them folded into one (apps/personal/marks.fold_marks).
- `hide_rejected` leaves a property whose stage is rejected ("Atmesta") out of every view
  but `rejected` (asked for by the list, triage, the map and the export; off by default).
  The `rejected` view lists only those properties, hidden or inactive ones too.
- The land filters (`hide_reserved`, `land_purpose`, `utilities`) judge the property by its
  representative, like price and size. Days on market count from the first sighting on any
  of its portals; the price cuts are the representative's own history (apps/personal/facts).
- Hidden means "inside an active disliked area" (the representative's point). `all`, `new`
  and `inactive` leave hidden ads out unless `show_hidden`; `hidden` shows only them.
  `favourites` shows every favourite, hidden or inactive, flagged, because a favourite is a
  decision the owner already made. A saved filter with `hide_disliked=false` turns
  `show_hidden` on.
- `all`, `new` and `hidden` show active ads unless `include_inactive`; `inactive` shows only
  inactive ones. Ads excluded with the older "hide this ad" button (ExcludedListing) are
  left out of every view.
- New: the property first seen, on any of its portals, after the previous visit
  (UserSettings.previous_visit_at); before any previous visit, not yet marked seen. The
  newest and oldest sorts and a row's `first_seen_at` use that same first sighting, so a
  re-post of an old house on another portal is not new.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

from django.conf import settings
from django.contrib.gis.geos import Point, Polygon
from django.contrib.gis.measure import D
from django.db.models import (
    BooleanField,
    Count,
    Exists,
    ExpressionWrapper,
    F,
    FloatField,
    OuterRef,
    Q,
    QuerySet,
    Subquery,
)
from django.db.models.functions import Coalesce
from django.shortcuts import get_object_or_404
from django.utils import timezone
from ninja import Query, Router
from ninja.errors import HttpError

from apps.listings.models import Listing, ListingChange, PriceChange
from apps.listings.sources import get_source
from apps.personal.facts import (
    PriceFacts,
    annotate_price_facts,
    days_on_market,
    land_purpose_label,
    price_facts_for,
    stage_label,
    total_drop_pct,
    utility_codes,
    utility_labels,
)
from apps.personal.marks import PropertyMark, fold_marks
from apps.personal.models import ListingMark, UserSettings
from apps.personal.queries import (
    annotate_hidden,
    annotate_home_distance,
    hiding_locations,
    one_per_property,
    sources_for,
    with_keywords,
    within_home_distance,
)
from apps.personal.schemas import (
    ErrorOut,
    FeedCountsOut,
    FeedFilters,
    FeedListingDetailOut,
    FeedListingOut,
    FeedPageOut,
    FeedPageParams,
    FeedSort,
    FeedSourceOut,
    FeedView,
    ListingChangeOut,
    MapOut,
    MapPointOut,
    PriceDropOut,
    PriceHistoryOut,
)
from apps.search.filters import apply_saved_search, living_area_q
from apps.search.models import SavedSearch

router = Router(tags=["listings"])

LIST_PHOTOS = 5
# The `stage` filter value meaning "has any stage".
STAGE_ANY = "any"
# Big text columns the list and the map never show.
_HEAVY_FIELDS = ("raw_data", "description", "description_raw", "description_clean", "search_text")
_TRUE = Q(pk__isnull=False)


# --- Building the queryset ------------------------------------------------------------------


@dataclass(frozen=True)
class FeedContext:
    """What a feed request resolved before querying: one settings read, the saved filter."""

    previous_visit_at: datetime | None
    home: Point | None
    max_home_distance_m: int | None
    show_hidden: bool
    include_inactive: bool
    hide_rejected: bool
    saved_search: SavedSearch | None
    now: datetime


def resolve_context(filters: FeedFilters, now: datetime | None = None) -> FeedContext:
    row = UserSettings.load()
    search = None
    if filters.saved_search is not None:
        search = SavedSearch.objects.filter(pk=filters.saved_search).first()
        if search is None:
            raise HttpError(422, f"No saved filter with id {filters.saved_search}")
    if filters.max_home_distance_m is None:
        limit = row.max_home_distance_m
    else:
        limit = filters.max_home_distance_m or None  # 0: no limit
    show_hidden = filters.show_hidden or (search is not None and not search.hide_disliked)
    return FeedContext(
        previous_visit_at=row.previous_visit_at,
        home=row.home_location,
        max_home_distance_m=limit,
        show_hidden=show_hidden,
        include_inactive=filters.include_inactive,
        hide_rejected=filters.hide_rejected,
        saved_search=search,
        now=now or timezone.now(),
    )


def _csv(raw: str | None) -> list[str]:
    return [part.strip() for part in (raw or "").split(",") if part.strip()]


def _known(raw: str | None, allowed: list[str], name: str) -> list[str]:
    """A comma-separated parameter as a list; any value outside `allowed` is a 422."""
    values = _csv(raw)
    unknown = [v for v in values if v not in allowed]
    if unknown:
        raise HttpError(422, f"Unknown {name} {unknown}")
    return values


def _property_types(raw: str | None) -> list[str]:
    return _known(raw, Listing.PropertyType.values, "property_types")


def _bbox(raw: str | None) -> Polygon | None:
    if raw is None:
        return None
    try:
        west, south, east, north = (float(part) for part in raw.split(","))
    except ValueError:
        raise HttpError(422, "bbox must be four numbers: west,south,east,north") from None
    if not (-180 <= west < east <= 180 and -90 <= south < north <= 90):
        raise HttpError(422, "bbox needs west < east and south < north, in degrees")
    return Polygon.from_bbox((west, south, east, north))


def _price_drop_q(now: datetime) -> Q:
    """A price cut inside the badge window (settings.PRICE_DROP_BADGE_DAYS)."""
    since = now - timedelta(days=settings.PRICE_DROP_BADGE_DAYS)
    return Q(
        previous_price__isnull=False,
        price__isnull=False,
        price__lt=F("previous_price"),
        price_changed_at__gte=since,
    )


def _property_mark_q(*conditions: Q, **mark_filter) -> Q:
    """A mark matching the conditions on the listing or on any listing clustered with it."""
    own = ListingMark.objects.filter(*conditions, listing_id=OuterRef("pk"), **mark_filter)
    siblings = ListingMark.objects.filter(
        *conditions, listing__clusters__listings=OuterRef("pk"), **mark_filter
    )
    return Q(Exists(own)) | Q(Exists(siblings))


def _stage_q(stages: list[str]) -> Q:
    if STAGE_ANY in stages:
        return _property_mark_q(~Q(stage=""))
    return _property_mark_q(stage__in=stages)


def _sources_q(names: list[str]) -> Q:
    siblings = Listing.objects.filter(clusters__listings=OuterRef("pk"), source__in=names)
    return Q(source__in=names) | Q(Exists(siblings))


def _apply_filters(qs: QuerySet[Listing], filters: FeedFilters, ctx: FeedContext):
    if ctx.saved_search is not None:
        # The view decides about hidden ads (flagged, not dropped); see show_hidden above.
        search = ctx.saved_search
        search.hide_disliked = False
        qs = apply_saved_search(qs, search)
    bounds = (
        ("price", filters.min_price, filters.max_price),
        ("plot_area_ares", filters.min_plot_ares, filters.max_plot_ares),
    )
    for field, low, high in bounds:
        if low is not None:
            qs = qs.filter(**{f"{field}__gte": Decimal(str(low))})
        if high is not None:
            qs = qs.filter(**{f"{field}__lte": Decimal(str(high))})
    # Living area: buildings only, plots pass (apps/search/filters.living_area_q).
    area_low, area_high = filters.min_area_sqm, filters.max_area_sqm
    qs = qs.filter(
        living_area_q(
            None if area_low is None else Decimal(str(area_low)),
            None if area_high is None else Decimal(str(area_high)),
        )
    )
    if filters.min_rooms is not None:
        qs = qs.filter(rooms__gte=filters.min_rooms)
    types = _property_types(filters.property_types)
    if types:
        qs = qs.filter(property_type__in=types)
    names = _csv(filters.sources)
    if names:
        qs = qs.filter(_sources_q(names))
    if filters.q:
        qs = with_keywords(qs, filters.q.split())
    if filters.price_dropped:
        qs = qs.filter(_price_drop_q(ctx.now))
    if filters.hide_reserved:
        qs = qs.filter(is_reserved=False)
    purposes = _known(filters.land_purpose, Listing.LandPurpose.values, "land_purpose")
    if purposes:
        qs = qs.filter(land_purpose__in=purposes)
    utilities = _known(filters.utilities, Listing.Utility.values, "utilities")
    if utilities:
        qs = qs.filter(utilities__contains=utilities)  # jsonb @>: every code present
    stages = _known(filters.stage, [*ListingMark.Stage.values, STAGE_ANY], "stage")
    if stages:
        qs = qs.filter(_stage_q(stages))
    # `hide_rejected` is not a filter here: it is part of each view (`view_q`), so the
    # "Atmesta" view still finds the rejected properties the other views leave out.
    if (filters.lat is None) != (filters.lng is None):
        raise HttpError(422, "lat and lng go together")
    if filters.lat is not None:
        center = Point(filters.lng, filters.lat, srid=4326)
        qs = qs.filter(location__dwithin=(center, D(m=filters.radius_m)))
    box = _bbox(filters.bbox)
    if box is not None:
        qs = qs.filter(location__intersects=box)
    return within_home_distance(qs, ctx.max_home_distance_m, home=ctx.home)


def _property_first_seen() -> Coalesce:
    """The property's first sighting: the earliest `first_seen_at` of the listing and every
    listing clustered with it, in the row's own query. A re-post on another portal can
    represent the property (more photos), but it does not make an old property new."""
    earliest = (
        Listing.objects.filter(clusters__listings=OuterRef("pk"))
        .order_by("first_seen_at")
        .values("first_seen_at")[:1]
    )
    # In no cluster: the subquery finds nothing and the listing's own sighting counts.
    return Coalesce(Subquery(earliest), F("first_seen_at"))


def _annotate(qs: QuerySet[Listing], ctx: FeedContext) -> QuerySet[Listing]:
    """The per-row flags every view and count filters on: property_first_seen_at, is_hidden,
    is_favourite, is_new, price_dropped, home_distance_m."""
    qs = qs.annotate(property_first_seen_at=_property_first_seen())
    if ctx.previous_visit_at is not None:
        is_new = Q(property_first_seen_at__gt=ctx.previous_visit_at)
    else:
        is_new = ~_property_mark_q(seen_at__isnull=False)
    # Hidden = in a disliked place, or set aside by the owner ("Slėpti") on any of its
    # listings. Both go to the "Paslėpti" tab and leave the other views alike.
    qs = annotate_hidden(qs, also=_property_mark_q(hidden_at__isnull=False))
    qs = annotate_home_distance(qs, home=ctx.home)
    return qs.annotate(
        is_favourite=ExpressionWrapper(
            _property_mark_q(is_favourite=True), output_field=BooleanField()
        ),
        is_new=ExpressionWrapper(is_new, output_field=BooleanField()),
        price_dropped=ExpressionWrapper(_price_drop_q(ctx.now), output_field=BooleanField()),
        # A property is rejected when any of its listings carries that stage (marks are the
        # property's).
        is_rejected=ExpressionWrapper(
            _stage_q([ListingMark.Stage.REJECTED]), output_field=BooleanField()
        ),
    )


def feed_queryset(filters: FeedFilters, ctx: FeedContext) -> QuerySet[Listing]:
    """Every property under the filters, annotated, before a view is chosen."""
    qs = one_per_property(Listing.objects.filter(exclusion__isnull=True))
    return _annotate(_apply_filters(qs, filters, ctx), ctx)


def view_q(view: FeedView, ctx: FeedContext) -> Q:
    """The one definition of each view, used by the list, the map and the tab counts."""
    if view == FeedView.REJECTED:
        # Every rejected property, wherever it lies and whether or not it is still listed:
        # this tab is the one place they are kept.
        return Q(is_rejected=True)
    # The owner's "Atmesti" takes a property off every other view (`hide_rejected`).
    kept = Q(is_rejected=False) if ctx.hide_rejected else _TRUE
    if view == FeedView.FAVOURITES:
        return kept & Q(is_favourite=True)
    shown = _TRUE if ctx.show_hidden else Q(is_hidden=False)
    if view == FeedView.INACTIVE:
        return kept & Q(is_active=False) & shown
    active = _TRUE if ctx.include_inactive else Q(is_active=True)
    if view == FeedView.HIDDEN:
        return kept & active & Q(is_hidden=True)
    if view == FeedView.NEW:
        return kept & active & shown & Q(is_new=True)
    return kept & active & shown


def view_counts(qs: QuerySet[Listing], ctx: FeedContext) -> dict[str, int]:
    """Every tab's count in one query."""
    return qs.aggregate(**{v.value: Count("pk", filter=view_q(v, ctx)) for v in FeedView})


def _ordered(qs: QuerySet[Listing], sort: FeedSort, ctx: FeedContext) -> QuerySet[Listing]:
    newest = (F("property_first_seen_at").desc(),)
    if sort == FeedSort.SCORE:
        keys = (F("keyword_score").desc(), *newest)
    elif sort == FeedSort.PRICE_ASC:
        keys = (F("price").asc(nulls_last=True),)
    elif sort == FeedSort.PRICE_DESC:
        keys = (F("price").desc(nulls_last=True),)
    elif sort == FeedSort.PRICE_DROP:
        qs = qs.annotate(
            drop_ratio=ExpressionWrapper(
                (F("previous_price") - F("price")) / F("previous_price"),
                output_field=FloatField(),
            )
        )
        # Only a cut inside the badge window ranks; everything else follows, newest first.
        keys = (
            F("price_dropped").desc(),
            F("drop_ratio").desc(nulls_last=True),
            *newest,
        )
    elif sort == FeedSort.DISTANCE and ctx.home is not None:
        keys = (F("home_distance_m").asc(nulls_last=True),)
    elif sort == FeedSort.PLOT_DESC:
        keys = (F("plot_area_ares").desc(nulls_last=True),)
    elif sort == FeedSort.OLDEST:
        # The mirror of newest, ties included: the longest on the list first.
        return qs.order_by(F("property_first_seen_at").asc(), F("pk").asc())
    else:  # newest, and distance without a home point
        keys = newest
    return qs.order_by(*keys, F("pk").desc())


# --- Rows -------------------------------------------------------------------------------------


def _float(value: Decimal | float | None) -> float | None:
    return float(value) if value is not None else None


def _source_label(name: str) -> str:
    try:
        return get_source(name).label
    except ValueError:
        return name


def _price_drop(listing: Listing, now: datetime) -> PriceDropOut | None:
    since = now - timedelta(days=settings.PRICE_DROP_BADGE_DAYS)
    old, new, changed = listing.previous_price, listing.price, listing.price_changed_at
    if old is None or new is None or changed is None or new >= old or changed < since:
        return None
    amount = old - new
    return PriceDropOut(
        previous_price=float(old),
        price=float(new),
        amount=float(amount),
        percent=round(float(amount / old * 100), 1),
        changed_at=changed,
    )


def _property_marks(members_of: dict[int, list[Listing]]) -> dict[int, PropertyMark]:
    """Fold the marks of each property's listings into one (one query); see fold_marks."""
    member_ids = {m.pk for members in members_of.values() for m in members}
    marks = {m.listing_id: m for m in ListingMark.objects.filter(listing_id__in=member_ids)}
    return {
        listing_id: fold_marks(marks[m.pk] for m in members if m.pk in marks)
        for listing_id, members in members_of.items()
    }


def _source_out(listing: Listing) -> FeedSourceOut:
    return FeedSourceOut(
        listing_id=listing.pk,
        source=listing.source,
        source_label=_source_label(listing.source),
        source_url=listing.source_url,
        price=_float(listing.price),
        first_seen_at=listing.first_seen_at,
        last_seen_at=listing.last_seen_at,
        is_active=listing.is_active,
    )


def _row_fields(
    listing: Listing,
    members: list[Listing],
    mark: PropertyMark,
    hidden_by: list[int],
    price_facts: PriceFacts,
    now: datetime,
    photos: int | None,
) -> dict:
    photo_urls = list(listing.photo_urls or [])
    utilities = utility_codes(listing.utilities)
    return {
        "id": listing.pk,
        "title": listing.title,
        "property_type": listing.property_type,
        "listing_type": listing.listing_type,
        "price": _float(listing.price),
        "currency": listing.currency,
        "price_per_sqm": _float(listing.price_per_sqm),
        "area_sqm": _float(listing.area_sqm),
        "plot_area_ares": _float(listing.plot_area_ares),
        "rooms": listing.rooms,
        "year_built": listing.year_built,
        "is_new_construction": listing.is_new_construction,
        "address_raw": listing.address_raw,
        "city": listing.city,
        "municipality": listing.municipality,
        "lat": listing.location.y,
        "lng": listing.location.x,
        "location_precision": listing.location_precision,
        "photo_urls": photo_urls[:photos] if photos is not None else photo_urls,
        "photo_count": len(photo_urls),
        # The property's first sighting, like days_on_market and the newest sort; each
        # source keeps its own in `sources`.
        "first_seen_at": min(m.first_seen_at for m in members),
        "last_seen_at": listing.last_seen_at,
        "is_active": listing.is_active,
        "inactive_since": listing.inactive_since,
        "inactive_reason": listing.inactive_reason,
        "sources": [_source_out(m) for m in members],
        "price_drop": _price_drop(listing, now),
        "is_new": bool(listing.is_new),
        "seen_at": mark.seen_at,
        "is_favourite": mark.is_favourite,
        "note": mark.note,
        "keyword_score": listing.keyword_score,
        "keyword_hits": list(listing.keyword_hits or []),
        "is_hidden": bool(hidden_by) or mark.hidden_at is not None,
        "hidden_by": hidden_by,
        "hidden_at": mark.hidden_at,
        "home_distance_m": listing.home_distance_m,
        "is_reserved": listing.is_reserved,
        "land_purpose": listing.land_purpose,
        "land_purpose_label": land_purpose_label(listing.land_purpose),
        "utilities": utilities,
        "utility_labels": utility_labels(utilities),
        "stage": mark.stage,
        "stage_label": stage_label(mark.stage),
        "viewing_at": mark.viewing_at,
        "remind_at": mark.remind_at,
        "stage_changed_at": mark.stage_changed_at,
        "days_on_market": days_on_market(members, now),
        "price_drop_count": price_facts.drop_count,
        "price_drop_total_pct": total_drop_pct(price_facts.first_known_price, listing.price),
    }


def _rows(page: list[Listing], ctx: FeedContext, photos: int | None) -> list[dict]:
    """The page's rows in a fixed number of queries: sources (2), hiders (1), marks (1). The
    price facts ride on the page query (annotate_price_facts); without them, one more."""
    if not page:
        return []
    members_of = sources_for(page)
    hiders = hiding_locations(page)
    marks = _property_marks(members_of)
    facts = price_facts_for(page)
    return [
        _row_fields(
            listing,
            members_of[listing.pk],
            marks[listing.pk],
            hiders[listing.pk],
            facts[listing.pk],
            ctx.now,
            photos,
        )
        for listing in page
    ]


def match_count(search: SavedSearch) -> int:
    """How many ads `GET /api/listings/?saved_search=<id>` lists (the `all` view)."""
    filters = FeedFilters(saved_search=search.pk)
    ctx = resolve_context(filters)
    qs = feed_queryset(filters, ctx)
    return qs.filter(view_q(FeedView.ALL, ctx)).count()


# --- Endpoints --------------------------------------------------------------------------------


@router.get("/", response={200: FeedPageOut, 422: ErrorOut})
def list_feed(request, params: Query[FeedPageParams]):
    """The owner's daily list, paged in the database. Query cost is fixed per page (see
    tests/test_feed.py::TestQueryCount for the breakdown)."""
    ctx = resolve_context(params)
    qs = feed_queryset(params, ctx)
    counts = view_counts(qs, ctx)
    count = counts[params.view.value]
    start = (params.page - 1) * params.page_size
    ordered = _ordered(qs.filter(view_q(params.view, ctx)), params.sort, ctx)
    page = list(
        annotate_price_facts(ordered).defer(*_HEAVY_FIELDS)[start : start + params.page_size]
    )
    return FeedPageOut(
        count=count,
        page=params.page,
        page_size=params.page_size,
        pages=max(1, math.ceil(count / params.page_size)),
        results=[FeedListingOut(**row) for row in _rows(page, ctx, LIST_PHOTOS)],
        counts=FeedCountsOut(**counts),
        previous_visit_at=ctx.previous_visit_at,
    )


@router.get("/map", response={200: MapOut, 422: ErrorOut})
def feed_map(request, params: Query[FeedFilters]):
    """Light points for the map, same filters and views as the list, capped at
    settings.FEED_MAP_MAX_POINTS (in the chosen sort order, so the cap keeps the first)."""
    ctx = resolve_context(params)
    limit = settings.FEED_MAP_MAX_POINTS
    qs = _ordered(feed_queryset(params, ctx).filter(view_q(params.view, ctx)), params.sort, ctx)
    rows = list(
        qs.values(
            "pk",
            "location",
            "price",
            "property_type",
            "title",
            "is_new",
            "is_favourite",
            "is_hidden",
            "is_active",
            "price_dropped",
            "location_precision",
        )[: limit + 1]
    )
    points = [
        MapPointOut(
            id=row["pk"],
            lat=row["location"].y,
            lng=row["location"].x,
            price=_float(row["price"]),
            property_type=row["property_type"],
            title=row["title"],
            is_new=bool(row["is_new"]),
            is_favourite=bool(row["is_favourite"]),
            is_hidden=bool(row["is_hidden"]),
            is_active=row["is_active"],
            price_dropped=bool(row["price_dropped"]),
            location_precision=row["location_precision"],
        )
        for row in rows[:limit]
    ]
    return MapOut(points=points, truncated=len(rows) > limit, limit=limit)


@router.get("/{listing_id}", response={200: FeedListingDetailOut, 404: ErrorOut})
def feed_detail(request, listing_id: int):
    """One ad in full: all photos, the description, price history, the other recorded
    changes and every source. Any listing id works, also one that is not its property's
    representative."""
    ctx = resolve_context(FeedFilters())
    qs = annotate_price_facts(_annotate(Listing.objects.all(), ctx))
    listing = get_object_or_404(qs, pk=listing_id)
    row = _rows([listing], ctx, photos=None)[0]
    history = [
        PriceHistoryOut(
            old_price=_float(change.old_price),
            new_price=_float(change.new_price),
            changed_at=change.changed_at,
        )
        for change in PriceChange.objects.filter(listing=listing).order_by("-changed_at", "-pk")
    ]
    changes = [
        ListingChangeOut(
            field=change.field,
            old_value=change.old_value,
            new_value=change.new_value,
            changed_at=change.changed_at,
        )
        for change in ListingChange.objects.filter(listing=listing).order_by("-changed_at", "-pk")
    ]
    return FeedListingDetailOut(
        **row, description=listing.description, price_history=history, change_history=changes
    )
