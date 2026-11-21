"""Fill in what rows scraped before the normalisation run lack: the address key, and the first
entry of the price history. Safe to run any number of times; it never deletes and never
rewrites a value that is already there.

    python manage.py backfill_listing_fields
    python manage.py backfill_listing_fields --dry-run
"""

from __future__ import annotations

from django.core.management.base import BaseCommand
from django.db import transaction

from apps.listings.models import Listing, PriceChange
from apps.listings.normalize import address_key

BATCH = 500


class Command(BaseCommand):
    help = (
        "Fill blank Listing.address_key and give every priced listing without price history "
        "its first PriceChange. Idempotent, no deletes."
    )

    def add_arguments(self, parser) -> None:
        parser.add_argument(
            "--dry-run", action="store_true", help="Count what would change, write nothing."
        )

    def handle(self, *args, **options) -> None:
        dry_run: bool = options["dry_run"]
        keys = self._address_keys(dry_run)
        prices = self._first_prices(dry_run)
        verb = "Would fill" if dry_run else "Filled"
        self.stdout.write(f"{verb} address_key on {keys} listings.")
        verb = "Would create" if dry_run else "Created"
        self.stdout.write(f"{verb} {prices} first price-history rows.")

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
