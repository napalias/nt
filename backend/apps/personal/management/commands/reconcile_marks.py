"""Give every listing of each existing property the property's folded mark, once.

Dedup does this itself whenever it joins listings into one property (apps/classifier/dedup.py
file_same). This command catches up the properties merged before it did:

    python manage.py reconcile_marks --dry-run
    python manage.py reconcile_marks

For each duplicate group, every listing gets the mark the feed's card shows
(apps/personal/services.reconcile_property_marks): the notes joined, a favourite or "Slėpti"
on one listing on all, the latest stage, viewing time and reminder on all. Nothing is cleared
or deleted; a replaced stage, viewing time or reminder is named in the output (and logged).
Running it twice changes nothing more.
"""

from __future__ import annotations

from django.core.management.base import BaseCommand
from django.db.models import Count

from apps.classifier.models import ListingCluster
from apps.personal.services import MarkFix, reconcile_property_marks

# Long notes are shown on one line, clipped to this many characters.
NOTE_PREVIEW = 60


def _shown(value: object) -> str:
    if isinstance(value, str):
        one_line = " ".join(value.split())
        clipped = one_line if len(one_line) <= NOTE_PREVIEW else one_line[:NOTE_PREVIEW] + "…"
        return repr(clipped)
    return repr(value)


class Command(BaseCommand):
    help = (
        "Give every listing of each duplicate group the group's folded owner mark (notes "
        "joined, latest stage). Never clears or deletes anything."
    )

    def add_arguments(self, parser) -> None:
        parser.add_argument(
            "--dry-run", action="store_true", help="List what would change, write nothing."
        )

    def handle(self, *args, **options) -> None:
        dry_run: bool = options["dry_run"]
        groups = (
            ListingCluster.objects.annotate(size=Count("listings"))
            .filter(size__gte=2)
            .order_by("pk")
        )
        fixes: list[MarkFix] = []
        changed_groups = 0
        for group in groups:
            found = reconcile_property_marks(group.listings.all(), dry_run=dry_run)
            if not found:
                continue
            changed_groups += 1
            fixes.extend(found)
            self.stdout.write(f"Group {group.pk}:")
            for fix in found:
                change = f"{_shown(fix.old)} -> {_shown(fix.new)}"
                self.stdout.write(f"  listing {fix.listing_id} {fix.field}: {change}")
        if not fixes:
            self.stdout.write("Every property's listings already carry the same mark.")
            return
        listings = len({fix.listing_id for fix in fixes})
        verb = "Would change" if dry_run else "Changed"
        self.stdout.write(
            f"{verb} {len(fixes)} fields on {listings} listings in {changed_groups} groups."
        )
        if dry_run:
            self.stdout.write("Dry run: nothing written.")
