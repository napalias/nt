"""The owner's personal API, mounted at /api/me/: settings (default radius, home point, the
visit clock), disliked locations and marks on ads (seen, favourite, note, search stage).

Nothing here deletes: undoing a disliked location is `is_active=false`, clearing a mark is
a value change. Unknown ids in the path are 404; bad bodies are 422, both with `detail`."""

from __future__ import annotations

from django.contrib.gis.geos import Point
from django.shortcuts import get_object_or_404
from django.utils import timezone
from ninja import Router, Status
from ninja.errors import HttpError

from apps.listings.models import Listing
from apps.personal import lan, services
from apps.personal.facts import stage_label
from apps.personal.models import DislikedLocation, ListingMark, UserSettings
from apps.personal.schemas import (
    DislikedLocationIn,
    DislikedLocationOut,
    DislikedLocationPatch,
    ErrorOut,
    MarkIn,
    MarkOut,
    SeenIn,
    SeenOut,
    SettingsOut,
    SettingsPatch,
    VisitOut,
)

router = Router(tags=["personal"])


# --- Settings and the visit clock ---


def _settings_out(row: UserSettings) -> SettingsOut:
    home = None
    if row.home_location is not None:
        home = {"lat": row.home_location.y, "lng": row.home_location.x, "label": row.home_label}
    return SettingsOut(
        default_dislike_radius_m=row.default_dislike_radius_m,
        home=home,
        max_home_distance_m=row.max_home_distance_m,
        last_visit_at=row.last_visit_at,
        previous_visit_at=row.previous_visit_at,
    )


@router.get("/settings", response=SettingsOut)
def get_settings(request):
    return _settings_out(UserSettings.load())


@router.patch("/settings", response={200: SettingsOut, 422: ErrorOut})
def patch_settings(request, payload: SettingsPatch):
    """Change only the fields sent. `home: null` clears the home point (and its label);
    `max_home_distance_m: null` removes the distance limit."""
    row = UserSettings.load()
    sent = payload.model_fields_set
    if "default_dislike_radius_m" in sent:
        row.default_dislike_radius_m = payload.default_dislike_radius_m
    if "home" in sent:
        if payload.home is None:
            row.home_location = None
            row.home_label = ""
        else:
            row.home_location = Point(payload.home.lng, payload.home.lat, srid=4326)
            row.home_label = payload.home.label
    if "max_home_distance_m" in sent:
        row.max_home_distance_m = payload.max_home_distance_m
    row.save()
    return _settings_out(row)


@router.post("/visit", response=VisitOut)
def visit(request):
    """Call once when the list opens. Starts a new visit only after settings.VISIT_GAP_MINUTES
    away; a reload inside the gap changes nothing, so new ads stay new."""
    result = services.record_visit()
    return VisitOut(
        last_visit_at=result.last_visit_at,
        previous_visit_at=result.previous_visit_at,
        started_new_visit=result.started_new_visit,
    )


# --- Disliked locations ---


def _location_out(location: DislikedLocation) -> DislikedLocationOut:
    return DislikedLocationOut(
        id=location.pk,
        lat=location.location.y,
        lng=location.location.x,
        radius_m=location.radius_m,
        label=location.label,
        note=location.note,
        is_active=location.is_active,
        created_at=location.created_at,
        deactivated_at=location.deactivated_at,
        listing_id=location.listing_id,
        hidden_count=services.hidden_count_of(location),
    )


def _annotated_location(location_id: int) -> DislikedLocation:
    qs = services.with_hidden_count(DislikedLocation.objects.all())
    return get_object_or_404(qs, pk=location_id)


@router.get("/disliked-locations", response=list[DislikedLocationOut])
def list_disliked_locations(request, include_inactive: bool = False):
    """Newest first. Switched-off entries (the undone ones) only with include_inactive."""
    qs = DislikedLocation.objects.all()
    if not include_inactive:
        qs = qs.filter(is_active=True)
    return [_location_out(loc) for loc in services.with_hidden_count(qs)]


@router.post(
    "/disliked-locations", response={201: DislikedLocationOut, 403: ErrorOut, 422: ErrorOut}
)
def create_disliked_location(request, payload: DislikedLocationIn):
    """From an ad (`listing_id`: its location, label from its city or address) or a point.
    A device on the home Wi-Fi may only send what "Nepatinka ši vieta" sends (lan.py)."""
    if lan.via_gateway(request) and not lan.dislike_create_allowed(
        payload.model_fields_set, payload.listing_id, payload.note
    ):
        raise HttpError(403, lan.MAC_ONLY_DETAIL)
    listing = None
    if payload.listing_id is not None:
        listing = Listing.objects.filter(pk=payload.listing_id).first()
        if listing is None:
            raise HttpError(422, f"No listing with id {payload.listing_id}")
        point = Point(listing.location.x, listing.location.y, srid=4326)
    else:
        point = Point(payload.lng, payload.lat, srid=4326)
    location = services.create_disliked_location(
        point=point,
        listing=listing,
        radius_m=payload.radius_m,
        label=payload.label,
        note=payload.note,
    )
    return Status(201, _location_out(_annotated_location(location.pk)))


@router.patch(
    "/disliked-locations/{location_id}",
    response={200: DislikedLocationOut, 403: ErrorOut, 404: ErrorOut, 422: ErrorOut},
)
def patch_disliked_location(request, location_id: int, payload: DislikedLocationPatch):
    """Edit radius, label, note; `is_active: false` is the undo, `true` restores it. A device
    on the home Wi-Fi may only send the undo (lan.py)."""
    sent = payload.model_fields_set
    if lan.via_gateway(request) and not lan.dislike_patch_allowed(sent, payload.is_active):
        raise HttpError(403, lan.MAC_ONLY_DETAIL)
    location = get_object_or_404(DislikedLocation, pk=location_id)
    for field in ("radius_m", "label", "note"):
        if field in sent:
            setattr(location, field, getattr(payload, field))
    if "is_active" in sent:
        services.set_location_active(location, payload.is_active, timezone.now())
    location.save()
    return _location_out(_annotated_location(location.pk))


# --- Marks on an ad ---


def _mark_out(mark: ListingMark) -> MarkOut:
    return MarkOut(
        listing_id=mark.listing_id,
        is_favourite=mark.is_favourite,
        favourited_at=mark.favourited_at,
        note=mark.note,
        note_updated_at=mark.note_updated_at,
        seen_at=mark.seen_at,
        stage=mark.stage,
        stage_label=stage_label(mark.stage),
        viewing_at=mark.viewing_at,
        remind_at=mark.remind_at,
        stage_changed_at=mark.stage_changed_at,
        hidden_at=mark.hidden_at,
    )


@router.put("/listings/{listing_id}/mark", response={200: MarkOut, 404: ErrorOut, 422: ErrorOut})
def put_mark(request, listing_id: int, payload: MarkIn):
    """Partial: only the fields sent change. The mark row is made on first use. The change
    goes to every listing of the same property (cross-source duplicates), because the feed
    shows them as one row. `stage`, `viewing_at` and `remind_at` are cleared by null or "";
    `stage_changed_at` moves only when the property's stage really changes."""
    listing = get_object_or_404(Listing, pk=listing_id)
    sent = payload.model_fields_set
    stage = None
    if "stage" in sent:
        stage = payload.stage.value if payload.stage is not None else ""
    mark = services.apply_mark_to_property(
        listing,
        is_favourite=payload.is_favourite if "is_favourite" in sent else None,
        note=payload.note if "note" in sent else None,
        seen=payload.seen if "seen" in sent else None,
        stage=stage,
        viewing_at=payload.viewing_at if "viewing_at" in sent else services.KEEP,
        remind_at=payload.remind_at if "remind_at" in sent else services.KEEP,
        hidden=payload.hidden if "hidden" in sent else None,
    )
    return _mark_out(mark)


@router.post("/listings/seen", response={200: SeenOut, 422: ErrorOut})
def mark_listings_seen(request, payload: SeenIn):
    """Mark many ads seen at once (the list does this as cards scroll into view)."""
    result = services.mark_seen(payload.ids)
    return SeenOut(marked=result.marked, already_seen=result.already_seen, unknown=result.unknown)
