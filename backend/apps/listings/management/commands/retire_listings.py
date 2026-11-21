"""Switch off, never delete, the active ads of one source that no scan has sighted since a date.

For rows the scans can no longer reach (old rows from a wider early search, or a search area
the registry narrowed): they keep the removed-ad guard tripping (apps/listings/lifecycle.py)
and the needs-attention queue names this command for them.

    python manage.py retire_listings --source domoplius --not-seen-since 2026-11-01 --dry-run
    python manage.py retire_listings --source domoplius --property-type house \\
        --not-seen-since 2026-11-01

Each matching row gets is_active=False, inactive_since=now, inactive_reason="manual", in one
UPDATE: last_seen_at does not move and no post_save fires (the only Listing receiver,
apps/personal/signals.py, rescores text, which this does not change). Owner marks, notes, price
history and duplicate groups are other rows and stay as they are. A scan that sights a retired
ad again switches it back on (apps/listings/store.py). Running it twice changes nothing more.
"""

from __future__ import annotations

from datetime import date, datetime, time

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Max, Min, QuerySet
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime

from apps.listings.models import Listing
from apps.listings.sources import SOURCES, Kind, get_source

# How many of the matching ads the output names, so the owner sees what is about to go.
PREVIEW = 10


class Command(BaseCommand):
    help = (
        "Switch off (never delete) active listings of one source not sighted by any scan since "
        "a date. Inactive reason 'manual'; a later sighting switches an ad back on."
    )

    def add_arguments(self, parser) -> None:
        parser.add_argument(
            "--source",
            required=True,
            help="A listing source of the registry (apps/listings/sources.py), e.g. domoplius.",
        )
        parser.add_argument(
            "--not-seen-since",
            required=True,
            help=(
                "ISO date (2026-11-01, the start of that day) or datetime (2026-11-01T08:00), "
                "in the project timezone unless it carries an offset. Not in the future."
            ),
        )
        parser.add_argument(
            "--property-type",
            choices=Listing.PropertyType.values,
            help="Only ads of this property type (default: every type of the source).",
        )
        parser.add_argument(
            "--dry-run", action="store_true", help="Show what would be switched off, write nothing."
        )

    def handle(self, *args, **options) -> None:
        spider = _listing_source(options["source"])
        cutoff = _cutoff(options["not_seen_since"])
        property_type: str | None = options["property_type"]
        dry_run: bool = options["dry_run"]

        matching = _matching(spider, cutoff, property_type)
        self._describe(matching, spider, cutoff, property_type)
        if not matching.exists():
            self.stdout.write("Nothing to switch off.")
            return
        if dry_run:
            self.stdout.write("Dry run: nothing written.")
            return
        with transaction.atomic():
            # The same filter, evaluated again at write time: an ad a scan sighted in between
            # has a newer last_seen_at and is left alone.
            switched = _matching(spider, cutoff, property_type).update(
                is_active=False,
                inactive_since=timezone.now(),
                inactive_reason=Listing.InactiveReason.MANUAL,
            )
        self.stdout.write(
            self.style.SUCCESS(
                f"Switched off {switched} listings (inactive reason 'manual'). Nothing was "
                "deleted; a scan that sights one of them again switches it back on."
            )
        )

    def _describe(
        self, matching: QuerySet, spider: str, cutoff: datetime, property_type: str | None
    ) -> None:
        scope = f"{spider}, {property_type or 'every property type'}"
        span = matching.aggregate(oldest=Min("last_seen_at"), newest=Max("last_seen_at"))
        count = matching.count()
        self.stdout.write(
            f"{scope}: {count} active listings not sighted since {_local(cutoff)} "
            f"({timezone.get_current_timezone_name()})."
        )
        if not count:
            return
        self.stdout.write(
            f"Last sighted: oldest {_local(span['oldest'])}, newest {_local(span['newest'])}."
        )
        shown = matching.order_by("-last_seen_at", "-pk")[:PREVIEW]
        self.stdout.write(f"The {min(count, PREVIEW)} most recently sighted:")
        for listing in shown:
            title = listing.title or "(no title)"
            self.stdout.write(
                f"  - [{listing.source}] {title} (last sighted {_local(listing.last_seen_at)}) "
                f"{listing.source_url}"
            )
        if count > PREVIEW:
            self.stdout.write(f"  ... and {count - PREVIEW} more.")


def _listing_source(name: str) -> str:
    """The spider name of a listing source in the registry, or a CommandError."""
    known = ", ".join(s.spider for s in SOURCES if s.kind == Kind.LISTING)
    try:
        source = get_source(name)
    except ValueError as exc:
        raise CommandError(f"Unknown source {name!r}. Listing sources: {known}") from exc
    if source.kind != Kind.LISTING:
        raise CommandError(f"{name} is a {source.kind} source, not a listing source: {known}")
    return source.spider


def _cutoff(value: str) -> datetime:
    """`--not-seen-since` as an aware datetime: a date means the start of that day, a naive
    datetime the project timezone. A moment in the future is refused, so a typo cannot reach
    every active ad of the source."""
    text = value.strip()
    try:
        day: date | None = parse_date(text)
        moment = None if day is not None else parse_datetime(text)
    except ValueError as exc:
        raise CommandError(f"--not-seen-since {value!r} is not a valid date: {exc}") from exc
    if day is not None:
        moment = datetime.combine(day, time.min)
    if moment is None:
        raise CommandError(
            f"--not-seen-since {value!r} is not an ISO date (2026-11-01) or datetime "
            "(2026-11-01T08:00)"
        )
    if timezone.is_naive(moment):
        moment = timezone.make_aware(moment)
    if moment > timezone.now():
        raise CommandError(f"--not-seen-since {value!r} is in the future")
    return moment


def _matching(spider: str, cutoff: datetime, property_type: str | None) -> QuerySet:
    rows = Listing.objects.filter(source=spider, is_active=True, last_seen_at__lt=cutoff)
    if property_type:
        rows = rows.filter(property_type=property_type)
    return rows


def _local(moment: datetime | None) -> str:
    return timezone.localtime(moment).strftime("%Y-%m-%d %H:%M") if moment else "-"
