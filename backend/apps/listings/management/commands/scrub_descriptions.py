"""Cut the broker's signature out of descriptions already stored (CLAUDE.md rule 6).

The spiders cut it before an item exists (apps/listings/signature.py), and an ad's next scan
replaces its stored text quietly (apps/listings/store.py). This is for the ads no scan sees
again: by default the inactive ones.

    python manage.py scrub_descriptions --dry-run
    python manage.py scrub_descriptions
    python manage.py scrub_descriptions --all      # active ads too (run after a full scan)

For each ad whose `description_raw` holds something the filter cuts (`strip_signature`), the
text is replaced in place: no change-log row (it is not the seller's change), the AI-cleaned
`description_clean` is kept, and `description` (what readers see) follows the new raw text only
when there is no cleaned text. The content hash is not touched, so the ad's next scan, if one
comes, takes the update path, where the store sees no seller's change either. No row is
deleted; marks, notes, stages, prices and history are other rows and other columns. Running it
twice changes nothing more.

Active ads are left out by default: their next scan writes the spider's own text, and on the
few texts where this command would cut more than the spider (a sentence of a realu or aruodas
text that reads like a job title, a line ending in "telefonu" that had no number) that scan
would log the difference as the seller's.
"""

from __future__ import annotations

from collections import Counter

from django.core.management.base import BaseCommand
from django.db import transaction

from apps.listings.models import Listing
from apps.listings.signature import strip_signature


class Command(BaseCommand):
    help = (
        "Cut the broker's signature (contact lines, name, job title, web address) out of stored "
        "descriptions, in place: no change-log row, the AI-cleaned text kept. Inactive ads "
        "only unless --all."
    )

    def add_arguments(self, parser) -> None:
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Write nothing: print how many ads, of which sources, would change.",
        )
        parser.add_argument(
            "--all",
            action="store_true",
            dest="include_active",
            help="Active ads too (best after every source has been scanned once).",
        )

    def handle(self, *args, dry_run: bool = False, include_active: bool = False, **options) -> None:
        rows = Listing.objects.exclude(description_raw="")
        if not include_active:
            rows = rows.filter(is_active=False)
        by_source: Counter[str] = Counter()
        texts = rows.order_by("pk").values_list("pk", "source", "description_raw")
        for pk, source, raw in texts.iterator(chunk_size=500):
            scrubbed = strip_signature(raw)
            if scrubbed == raw:
                continue
            by_source[source] += 1
            if not dry_run:
                _replace(pk, raw, scrubbed)

        scope = "ads" if include_active else "inactive ads"
        verb = "would change" if dry_run else "changed"
        total = sum(by_source.values())
        self.stdout.write(f"{total} {scope} {verb}.")
        for source, count in sorted(by_source.items()):
            self.stdout.write(f"  {source}: {count}")
        if dry_run:
            self.stdout.write("Dry run: nothing was written.")


def _replace(pk: int, raw: str, scrubbed: str) -> None:
    """Write the scrubbed text into one row, if it still holds the text that was read."""
    with transaction.atomic():
        listing = Listing.objects.select_for_update().filter(pk=pk).first()
        if listing is None or listing.description_raw != raw:
            return  # a scan rewrote it meanwhile; that text went through the store's rule
        listing.description_raw = scrubbed
        written = ["description_raw"]
        if not listing.description_clean:
            listing.description = scrubbed
            written.append("description")
        # Listing.save keeps search_text current when `description` is written, and the
        # keyword score follows (apps/personal/signals.py).
        listing.save(update_fields=written)
