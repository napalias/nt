"""The owner's actions on the personal layer: the visit clock, disliked areas and marks.

Kept out of the API module so the rules (what moves the visit clock, which timestamps a mark
change stamps) are plain functions with their own tests. Nothing here deletes a row."""

from __future__ import annotations

import logging
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from enum import Enum

from django.conf import settings
from django.contrib.gis.geos import Point
from django.contrib.gis.measure import D
from django.db import IntegrityError, transaction
from django.db.models import (
    BooleanField,
    Count,
    F,
    Func,
    IntegerField,
    OuterRef,
    QuerySet,
    Subquery,
    Value,
)
from django.db.models.functions import Coalesce
from django.utils import timezone

from apps.listings.models import Listing
from apps.personal.marks import fold_marks
from apps.personal.models import DislikedLocation, ListingMark, UserSettings
from apps.personal.queries import sources_for

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class VisitResult:
    last_visit_at: datetime
    previous_visit_at: datetime | None
    started_new_visit: bool


def record_visit(now: datetime | None = None) -> VisitResult:
    """Move the "new since last visit" clock, unless this is a reload inside the gap.

    A visit more than settings.VISIT_GAP_MINUTES after the last one starts a new visit: the
    old last visit becomes the previous one, which is what "new" is measured from. Inside
    the gap nothing moves, so reloading the page keeps today's new ads new."""
    now = now or timezone.now()
    gap = timedelta(minutes=settings.VISIT_GAP_MINUTES)
    with transaction.atomic():
        UserSettings.load()
        row = UserSettings.objects.select_for_update().get(pk=UserSettings.SINGLETON_PK)
        if row.last_visit_at is not None and now - row.last_visit_at <= gap:
            return VisitResult(row.last_visit_at, row.previous_visit_at, False)
        row.previous_visit_at = row.last_visit_at
        row.last_visit_at = now
        row.save(update_fields=["previous_visit_at", "last_visit_at", "updated_at"])
    return VisitResult(row.last_visit_at, row.previous_visit_at, True)


def with_hidden_count(locations: QuerySet[DislikedLocation]) -> QuerySet[DislikedLocation]:
    """Annotate `hidden_count`: active listings inside each area, in the same query.

    An inactive entry hides nothing, so its count is 0. Counts listing rows: two portals'
    ads of one property count twice here (the feed folds them into one row)."""
    # ST_DWithin as a plain function: the dwithin lookup does not resolve an OuterRef radius.
    within = Func(
        F("location"),
        OuterRef("location"),
        OuterRef("radius_m"),
        function="ST_DWithin",
        output_field=BooleanField(),
    )
    inside = (
        Listing.objects.filter(within, is_active=True)
        .order_by()
        .annotate(group=Value(1))
        .values("group")
        .annotate(n=Count("pk"))
        .values("n")
    )
    return locations.annotate(
        _inside_count=Coalesce(Subquery(inside, output_field=IntegerField()), 0)
    )


def hidden_count_of(location: DislikedLocation) -> int:
    """`hidden_count` of one entry, read from the annotation when it is there."""
    if not location.is_active:
        return 0
    annotated = getattr(location, "_inside_count", None)
    if annotated is not None:
        return annotated
    return Listing.objects.filter(
        is_active=True, location__dwithin=(location.location, D(m=location.radius_m))
    ).count()


def default_label_for(listing: Listing) -> str:
    """The label a "don't like this location" entry gets from its ad: the place name."""
    label = listing.city or listing.address_raw or ""
    return label[:200]


def create_disliked_location(
    *,
    point: Point,
    listing: Listing | None,
    radius_m: int | None,
    label: str | None,
    note: str,
) -> DislikedLocation:
    if radius_m is None:
        radius_m = UserSettings.load().default_dislike_radius_m
    if label is None:
        label = default_label_for(listing) if listing is not None else ""
    return DislikedLocation.objects.create(
        location=point, listing=listing, radius_m=radius_m, label=label, note=note
    )


def set_location_active(location: DislikedLocation, active: bool, now: datetime) -> None:
    """Undo (`active=False`) stamps when; restore clears it. A repeat keeps the first stamp."""
    if active:
        location.deactivated_at = None
    elif location.is_active or location.deactivated_at is None:
        location.deactivated_at = now
    location.is_active = active


class Keep(Enum):
    """Leave this mark field alone: for the fields where None means "clear"."""

    KEEP = "keep"


KEEP = Keep.KEEP


def apply_mark(
    listing: Listing,
    *,
    is_favourite: bool | None,
    note: str | None,
    seen: bool | None,
    stage: str | None = None,
    viewing_at: datetime | None | Keep = KEEP,
    remind_at: date | None | Keep = KEEP,
    hidden: bool | None = None,
    stage_stamp: datetime | None = None,
    now: datetime | None = None,
) -> ListingMark:
    """Apply a partial mark change, stamping each timestamp only when its value changes.

    Unfavouriting clears `favourited_at` (it says when the ad became a favourite); `seen`
    false clears `seen_at`. `stage` None leaves it, "" clears it; a different stage stamps
    `stage_changed_at` with `stage_stamp` (default: now). `viewing_at` and `remind_at` are
    left alone with KEEP and cleared with None. `hidden` True stamps `hidden_at` (once),
    False clears it, None leaves it. A call that changes nothing on an unmarked ad
    creates no row and returns an unsaved, empty mark."""
    if stage and stage not in ListingMark.Stage.values:
        raise ValueError(f"Unknown stage {stage!r}")
    now = now or timezone.now()

    def change(mark: ListingMark) -> bool:
        """Apply the change to `mark` in memory; True when a value moved."""
        changed = False
        if is_favourite is not None and is_favourite != mark.is_favourite:
            mark.is_favourite = is_favourite
            mark.favourited_at = now if is_favourite else None
            changed = True
        if note is not None and note != mark.note:
            mark.note = note
            mark.note_updated_at = now
            changed = True
        if seen is True and mark.seen_at is None:
            mark.seen_at = now
            changed = True
        elif seen is False and mark.seen_at is not None:
            mark.seen_at = None
            changed = True
        if stage is not None and stage != mark.stage:
            mark.stage = stage
            mark.stage_changed_at = stage_stamp or now
            changed = True
        if viewing_at is not KEEP and viewing_at != mark.viewing_at:
            mark.viewing_at = viewing_at
            changed = True
        if remind_at is not KEEP and remind_at != mark.remind_at:
            mark.remind_at = remind_at
            changed = True
        if hidden is True and mark.hidden_at is None:
            mark.hidden_at = now
            changed = True
        elif hidden is False and mark.hidden_at is not None:
            mark.hidden_at = None
            changed = True
        return changed

    with transaction.atomic():
        mark = ListingMark.objects.select_for_update().filter(listing=listing).first()
        if mark is not None:
            if change(mark):
                mark.save()
            return mark
        mark = ListingMark(listing=listing)
        if change(mark) and not _insert_first_mark(mark):
            # Another request made the ad's first mark between the read above and this insert
            # (the seen batch as the card scrolled into view): apply the change to its row.
            mark = ListingMark.objects.select_for_update().get(listing=listing)
            if change(mark):
                mark.save()
    return mark


def _insert_first_mark(mark: ListingMark) -> bool:
    """Insert a listing's first mark row. False when the listing has a row by now: a row no
    lock could guard (it did not exist when it was read), made by a request that committed
    meanwhile. Any other integrity error is raised."""
    try:
        with transaction.atomic():  # a savepoint: the caller's transaction stays usable
            mark.save(force_insert=True)
    except IntegrityError:
        if ListingMark.objects.filter(listing_id=mark.listing_id).exists():
            return False
        raise
    return True


def apply_mark_to_property(
    listing: Listing,
    *,
    is_favourite: bool | None,
    note: str | None,
    seen: bool | None,
    stage: str | None = None,
    viewing_at: datetime | None | Keep = KEEP,
    remind_at: date | None | Keep = KEEP,
    hidden: bool | None = None,
    now: datetime | None = None,
) -> ListingMark:
    """Apply a mark change to the listing and every listing clustered with it.

    The feed shows one row per property and reads its marks from all of its listings
    (favourite if any is), so an unfavourite or a cleared note must reach all of them, or
    the row would keep showing the old value. Returns the given listing's mark.

    The stage is the property's: `stage_changed_at` moves only when the new stage differs
    from the property's current one (marks.fold_marks). Listings that lag behind (an ad that
    joined the property later) take the stage with the property's existing time."""
    now = now or timezone.now()
    with transaction.atomic():
        members = sources_for([listing])[listing.pk]
        stage_stamp = None
        if stage is not None:
            marks = ListingMark.objects.select_for_update().filter(listing__in=members)
            current = fold_marks(marks)
            stage_stamp = current.stage_changed_at if stage == current.stage else now
        change = {
            "is_favourite": is_favourite,
            "note": note,
            "seen": seen,
            "stage": stage,
            "viewing_at": viewing_at,
            "remind_at": remind_at,
            "hidden": hidden,
            "stage_stamp": stage_stamp,
            "now": now,
        }
        for member in members:
            if member.pk != listing.pk:
                apply_mark(member, **change)
        return apply_mark(listing, **change)


@dataclass(frozen=True)
class MarkFix:
    """One field of one listing's mark that reconciling sets to the property's value."""

    listing_id: int
    field: str
    old: object
    new: object


def _is_empty(value: object) -> bool:
    return value is None or value == "" or value is False


def _property_target(marks: list[ListingMark]) -> dict[str, object]:
    """The mark every listing of the property should carry, field by field, from fold_marks.

    Only fields some listing has a value for are listed, so spreading the target never
    clears anything. The stage is the latest-stamped non-empty one: when the latest change
    was a clear on one listing while another still has a stage, the stage is kept, because
    writing the clear would erase the other listing's stage."""
    folded = fold_marks(marks)
    target: dict[str, object] = {
        "is_favourite": folded.is_favourite,
        "seen_at": folded.seen_at,
        "note": folded.note,
        "viewing_at": folded.viewing_at,
        "remind_at": folded.remind_at,
        "hidden_at": folded.hidden_at,
    }
    staged = fold_marks(m for m in marks if m.stage)
    target["stage"] = staged.stage
    if staged.stage and staged.stage_changed_at is not None:
        target["stage_changed_at"] = staged.stage_changed_at
    return {name: value for name, value in target.items() if not _is_empty(value)}


def _earliest(values: Iterable[datetime | None]) -> datetime | None:
    present = [v for v in values if v is not None]
    return min(present) if present else None


def _latest(values: Iterable[datetime | None]) -> datetime | None:
    present = [v for v in values if v is not None]
    return max(present) if present else None


def reconcile_property_marks(
    listings: Iterable[Listing], *, dry_run: bool = False, now: datetime | None = None
) -> list[MarkFix]:
    """Give every listing of the given listings' properties the property's folded mark.

    The feed's filters read a mark on any listing of a property, the card reads them folded
    (fold_marks); they agree only while the listings carry the same mark. Owner writes keep
    it so (apply_mark_to_property); dedup breaks it when it joins listings marked apart, and
    calls this right after. Only values are spread, nothing is cleared: the notes are joined
    (fold_notes), a favourite or "Slėpti" on one listing reaches all, the latest stage,
    viewing time and reminder replace older ones. A listing with no mark row gets one only
    when the property has something to carry. Returns what changed (or would, with
    `dry_run`); each overwritten value is also logged."""
    now = now or timezone.now()
    given = list(listings)
    if not given:
        return []
    member_ids = sorted({m.pk for group in sources_for(given).values() for m in group})
    if len(member_ids) < 2:
        return []
    try:
        return _reconcile(member_ids, dry_run=dry_run, now=now)
    except IntegrityError:
        # A listing that had no mark row got its first one (an owner click) between the read
        # and the insert here; the transaction rolled back. Read again and spread on top of it.
        return _reconcile(member_ids, dry_run=dry_run, now=now)


def _reconcile(member_ids: list[int], *, dry_run: bool, now: datetime) -> list[MarkFix]:
    """reconcile_property_marks for one property's listing ids, in one transaction."""
    with transaction.atomic():
        rows = ListingMark.objects.filter(listing_id__in=member_ids).order_by("listing_id")
        if not dry_run:
            rows = rows.select_for_update()
        marks = {mark.listing_id: mark for mark in rows}
        if not marks:
            return []
        target = _property_target(list(marks.values()))
        favourited_at = _earliest(m.favourited_at for m in marks.values() if m.is_favourite)
        note_updated_at = _latest(m.note_updated_at for m in marks.values())
        fixes: list[MarkFix] = []
        for listing_id in member_ids:
            mark = marks.get(listing_id) or ListingMark(listing_id=listing_id)
            changed = [
                MarkFix(listing_id, name, getattr(mark, name), value)
                for name, value in target.items()
                if getattr(mark, name) != value
            ]
            if not changed:
                continue
            for fix in changed:
                if _is_empty(fix.new) and not _is_empty(fix.old):
                    raise ValueError(f"Reconciling would clear {fix.field} on {listing_id}")
            fixes.extend(changed)
            if dry_run:
                continue
            for fix in changed:
                setattr(mark, fix.field, fix.new)
                if fix.field == "is_favourite":
                    mark.favourited_at = favourited_at or now
                elif fix.field == "note":
                    mark.note_updated_at = note_updated_at
                # A replaced value leaves a trace. Notes are never replaced (the joined note
                # holds the old one) and their text stays out of the log.
                if fix.field != "note" and not _is_empty(fix.old):
                    logger.info(
                        "Marks of listing %s reconciled: %s %r -> %r",
                        listing_id,
                        fix.field,
                        fix.old,
                        fix.new,
                    )
            mark.save()
    return fixes


@dataclass(frozen=True)
class SeenResult:
    marked: int
    already_seen: int
    unknown: int


def mark_seen(ids: list[int], now: datetime | None = None) -> SeenResult:
    """Mark many ads seen in a fixed number of queries. Unknown ids are counted, not errors;
    ads seen before keep their first `seen_at`.

    Every known ad first gets a mark row if it has none, with conflicts ignored (ON CONFLICT
    DO NOTHING): a first mark another request makes meanwhile (a favourite click on the card
    that just scrolled into view) is kept, never an error. One update then stamps every row
    not seen yet, the other request's included."""
    now = now or timezone.now()
    wanted = set(ids)
    with transaction.atomic():
        known = set(Listing.objects.filter(pk__in=wanted).values_list("pk", flat=True))
        ListingMark.objects.bulk_create(
            [ListingMark(listing_id=pk) for pk in sorted(known)], ignore_conflicts=True
        )
        marked = ListingMark.objects.filter(listing_id__in=known, seen_at__isnull=True).update(
            seen_at=now, updated_at=now
        )
    return SeenResult(
        marked=marked,
        already_seen=len(known) - marked,
        unknown=len(wanted - known),
    )
