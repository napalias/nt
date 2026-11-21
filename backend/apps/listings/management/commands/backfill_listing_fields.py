"""Fill in what rows scraped before the normalisation run lack: the address key, the city (from
the address, when the source gave none), the first entry of the price history, and the
reserved flag, land purpose and utilities (from the stored raw_data, read as the scrape
pipeline reads it). Safe to run any number of times; it never deletes and never rewrites a
value that is already there.

The three raw_data columns are written by `update()`: no save(), no signal, last_seen_at and
the rest of the row unchanged, and no ListingChange row (filling a column is not a seller's
change).

    python manage.py backfill_listing_fields
    python manage.py backfill_listing_fields --dry-run
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable

from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models import Q, QuerySet

from apps.listings.models import Listing, PriceChange
from apps.listings.normalize import (
    RESERVED,
    address_key,
    land_purpose_from_raw,
    settlement_name,
    utilities_from_raw,
)

BATCH = 500


class Command(BaseCommand):
    help = (
        "Fill blank Listing.address_key, fill a blank city from the address when the "
        "settlement is certain, and give every priced listing without price history its "
        "first PriceChange, and fill is_reserved, land_purpose and utilities from raw_data. "
        "Idempotent, no deletes."
    )

    def add_arguments(self, parser) -> None:
        parser.add_argument(
            "--dry-run", action="store_true", help="Count what would change, write nothing."
        )

    def handle(self, *args, **options) -> None:
        dry_run: bool = options["dry_run"]
        # Keys before cities: a key is computed from the source's own city, as the scrape
        # pipeline does, never from a city this command filled in.
        keys = self._address_keys(dry_run)
        cities = self._cities(dry_run)
        prices = self._first_prices(dry_run)
        reserved = self._reserved(dry_run)
        purposes = self._land_purposes(dry_run)
        utilities = self._utilities(dry_run)
        verb = "Would fill" if dry_run else "Filled"
        self.stdout.write(f"{verb} address_key on {keys} listings.")
        self.stdout.write(f"{verb} city on {cities} listings.")
        self.stdout.write(f"{verb} is_reserved on {reserved} listings.")
        self.stdout.write(f"{verb} land_purpose on {purposes} listings.")
        self.stdout.write(f"{verb} utilities on {utilities} listings.")
        verb = "Would create" if dry_run else "Created"
        self.stdout.write(f"{verb} {prices} first price-history rows.")

    @staticmethod
    def _reserved(dry_run: bool) -> int:
        """A row whose raw_data says reserved (AvailabilityPipeline) and whose flag is still the
        default False gets True. A True flag is never touched; nothing is ever set to False."""
        rows = Listing.objects.filter(is_reserved=False, raw_data__availability=RESERVED)
        return rows.count() if dry_run else rows.update(is_reserved=True)

    @staticmethod
    def _fill(
        rows: QuerySet[Listing],
        column: str,
        value_of: Callable[[object], str | list[str]],
        blank: str | list[str],
        dry_run: bool,
    ) -> int:
        """Give each of `rows` (all with `column` blank) the value `value_of(raw_data)` names,
        when it names one. Rows are grouped by value, one conditional update per group, so a
        row a scrape filled since the read (no longer blank) is left as it is."""
        found: dict[str | tuple[str, ...], list[int]] = defaultdict(list)
        for pk, raw in rows.values_list("pk", "raw_data").iterator(chunk_size=BATCH):
            value = value_of(raw)
            if value:
                found[tuple(value) if isinstance(value, list) else value].append(pk)
        if dry_run:
            return sum(len(pks) for pks in found.values())
        filled = 0
        for value, pks in found.items():
            stored = list(value) if isinstance(value, tuple) else value
            for start in range(0, len(pks), BATCH):
                filled += Listing.objects.filter(
                    pk__in=pks[start : start + BATCH], **{column: blank}
                ).update(**{column: stored})
        return filled

    def _land_purposes(self, dry_run: bool) -> int:
        """A blank land_purpose gets the code of the purpose raw_data states; a row that
        states none stays blank."""
        rows = Listing.objects.filter(land_purpose="", raw_data__has_key="land_purpose")
        return self._fill(rows, "land_purpose", land_purpose_from_raw, "", dry_run)

    def _utilities(self, dry_run: bool) -> int:
        """An empty utilities list gets the codes raw_data's structured feature field names; a
        row whose field names none stays [] (there is nothing to fill)."""
        rows = Listing.objects.filter(
            Q(raw_data__has_key="features") | Q(raw_data__has_key="utilities"), utilities=[]
        )
        return self._fill(rows, "utilities", utilities_from_raw, [], dry_run)

    def _cities(self, dry_run: bool) -> int:
        """A blank city gets the settlement the address names, when that is certain
        (normalize.settlement_name). A city already there is never rewritten; an address that
        names no certain settlement leaves the city blank, so a second run changes nothing."""
        found: dict[int, str] = {}
        rows = Listing.objects.filter(city="").values_list("pk", "address_raw")
        for pk, address in rows.iterator(chunk_size=BATCH):
            name = settlement_name(address)
            if name:
                found[pk] = name
        if dry_run:
            return len(found)
        filled = 0
        pks = list(found)
        for start in range(0, len(pks), BATCH):
            filled += self._save_cities(found, pks[start : start + BATCH])
        return filled

    @staticmethod
    def _save_cities(found: dict[int, str], pks: list[int]) -> int:
        """Lock the rows and look again: a scrape may have written a city since the read.
        save(update_fields=["city"]) writes the city and the search text folded from it
        (Listing.save) and lets the keyword score follow (apps/personal/signals.py)."""
        filled = 0
        with transaction.atomic():
            for row in Listing.objects.select_for_update().filter(pk__in=pks, city=""):
                row.city = found[row.pk]
                row.save(update_fields=["city"])
                filled += 1
        return filled

    def _address_keys(self, dry_run: bool) -> int:
        """Every blank address_key gets computed; "||" (nothing known) is a computed value
        too, so a second run finds nothing left to do."""
        rows = Listing.objects.filter(address_key="").only("pk", "address_raw", "city")
        pending: list[Listing] = []
        count = 0
        for row in rows.iterator(chunk_size=BATCH):
            row.address_key = address_key(row.address_raw, row.city)
            pending.append(row)
            count += 1
            if len(pending) == BATCH:
                self._save_keys(pending, dry_run)
                pending = []
        self._save_keys(pending, dry_run)
        return count

    @staticmethod
    def _save_keys(rows: list[Listing], dry_run: bool) -> None:
        if rows and not dry_run:
            # bulk_update writes only this column: no save(), so last_seen_at and every
            # other value stay as they are.
            Listing.objects.bulk_update(rows, ["address_key"])

    def _first_prices(self, dry_run: bool) -> int:
        """A priced listing with no history gets one row: no old price, its current price,
        dated when the listing was first seen (the earliest price we know of)."""
        rows = Listing.objects.filter(price__isnull=False, price_changes__isnull=True).only(
            "pk", "price", "currency", "first_seen_at"
        )
        count = 0
        batch: list[PriceChange] = []
        for row in rows.iterator(chunk_size=BATCH):
            batch.append(
                PriceChange(
                    listing_id=row.pk,
                    old_price=None,
                    new_price=row.price,
                    currency=row.currency,
                    changed_at=row.first_seen_at,
                )
            )
            count += 1
            if len(batch) == BATCH:
                self._create(batch, dry_run)
                batch = []
        self._create(batch, dry_run)
        return count

    @staticmethod
    def _create(batch: list[PriceChange], dry_run: bool) -> None:
        if batch and not dry_run:
            with transaction.atomic():
                PriceChange.objects.bulk_create(batch)
