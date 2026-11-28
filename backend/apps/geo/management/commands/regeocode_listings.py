"""Geocode again the listings that only got a city-centre point (bug B5), and, with
--far-pins, re-check the listings a far geocode hit pinned before the fallback rule existed.

When Nominatim was down during a scan, the scraper stored the listing at its city centre, and
an unchanged ad skips the write on the next scan, so the point stayed wrong. This job asks the
geocoder again, through the cache (a miss is remembered, so it costs nothing until its TTL
passes), and moves a listing only when the new answer is more exact. Only `location` and
`location_precision` are written, with .update(), so nothing else on the row moves.

--far-pins (owner-layer review F7): before GEOCODE_FALLBACK_MAX_KM, a query that left the
municipality out could match a same-named village in another district, and that point was
stored with street precision, which the daily run never revisits. The cached answer itself
needs no clean-up (the geocoder refuses it on every read), but the listing keeps its point
until it is moved here.
"""

from __future__ import annotations

import logging

from django.conf import settings
from django.contrib.gis.geos import Point
from django.contrib.gis.measure import D
from django.core.management.base import BaseCommand, CommandError

from apps.geo.geocoder import (
    GeocoderUnavailable,
    anchor_point,
    cache_key,
    geocode,
    is_better,
    is_far,
)
from apps.geo.lt_address import Candidates, clean_address, geocode_queries
from apps.geo.models import GeocodeCache
from apps.listings.models import Listing
from apps.listings.textnorm import fold

logger = logging.getLogger(__name__)

# The precisions of a geocode hit that the daily run never asks again.
PINNED = ["street", "exact"]


def has_more_than_city(address: str, city: str) -> bool:
    """True when the address names something besides the city (a street, a village, ...)."""
    city_key = fold(city)
    parts = (fold(part) for part in clean_address(address).split(","))
    return any(part and part != city_key for part in parts)


def regeocode(limit: int | None = None) -> dict[str, int]:
    """Try up to `limit` (default settings.REGEOCODE_BATCH_SIZE) active listings whose
    precision is "city" or blank. Returns the counts: checked, improved, still_city,
    geocoder_down."""
    limit = settings.REGEOCODE_BATCH_SIZE if limit is None else limit
    counts = {"checked": 0, "improved": 0, "still_city": 0, "geocoder_down": 0}
    # Random order: listings that stay unfound do not starve the rest of the batch.
    candidates = (
        Listing.objects.filter(is_active=True, location_precision__in=["city", ""])
        .order_by("?")
        .values_list("pk", "address_raw", "city", "location_precision")
    )
    for pk, address_raw, city, precision in candidates.iterator():
        if counts["checked"] >= limit:
            break
        if not has_more_than_city(address_raw, city):
            continue
        counts["checked"] += 1
        try:
            hit = geocode(geocode_queries(clean_address(address_raw), city))
        except GeocoderUnavailable:
            counts["geocoder_down"] += 1
            continue
        if hit is None or not is_better(hit.precision, precision):
            counts["still_city"] += 1
            continue
        # The precision filter repeats here: a scan may have set a better point meanwhile.
        updated = Listing.objects.filter(pk=pk, location_precision__in=["city", ""]).update(
            location=Point(hit.lng, hit.lat, srid=4326),
            location_precision=hit.precision,
        )
        counts["improved" if updated else "still_city"] += 1
    logger.info("regeocode_listings: %s", counts)
    return counts


def _made_by_geocoder(location: Point, queries: Candidates) -> bool:
    """True when a cached hit of one of the address's own queries sits on this point: the pin
    came from the geocoder, not from coordinates the portal gave."""
    return GeocodeCache.objects.filter(
        query__in={cache_key(q) for q in queries},
        found=True,
        location__dwithin=(location, D(m=1)),
    ).exists()


def recheck_far_pins(*, dry_run: bool) -> dict[str, int]:
    """Find active, street- or exact-pinned listings whose address names a municipality and
    whose point is a geocode hit too far from it (settings.GEOCODE_FALLBACK_MAX_KM). Without
    `dry_run` each one moves to what the geocoder answers now, or, with no answer, to the
    municipality's own point as "city" precision, which the daily run asks again. Returns the
    counts: checked, far, moved, geocoder_down."""
    counts = {"checked": 0, "far": 0, "moved": 0, "geocoder_down": 0}
    rows = Listing.objects.filter(is_active=True, location_precision__in=PINNED).values_list(
        "pk", "address_raw", "city", "location"
    )
    for pk, address_raw, city, location in rows.iterator():
        queries = geocode_queries(clean_address(address_raw), city)
        if not queries.anchor or location is None:
            continue
        counts["checked"] += 1
        try:
            centre = anchor_point(queries.anchor)
            if centre is None or not is_far(location.y, location.x, centre):
                continue
            if not _made_by_geocoder(location, queries):
                continue
            counts["far"] += 1
            if dry_run:
                continue
            hit = geocode(queries)
        except GeocoderUnavailable:
            counts["geocoder_down"] += 1
            continue
        target = hit or centre
        # The precision filter repeats here, as in regeocode().
        updated = Listing.objects.filter(pk=pk, location_precision__in=PINNED).update(
            location=Point(target.lng, target.lat, srid=4326),
            location_precision=hit.precision if hit else "city",
        )
        counts["moved"] += updated
        logger.info("Far pin of listing %s moved to '%s'", pk, target.query)
    logger.info("regeocode_listings --far-pins (dry run: %s): %s", dry_run, counts)
    return counts


class Command(BaseCommand):
    help = (
        "Geocode again active listings that only have a city-level or blank precision. "
        "With --far-pins: re-check street and exact pins that lie far from the municipality "
        "their address names."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--limit",
            type=int,
            default=None,
            help="Listings to try (default: REGEOCODE_BATCH_SIZE).",
        )
        parser.add_argument(
            "--far-pins",
            action="store_true",
            help="Re-check pins a far fallback hit made (GEOCODE_FALLBACK_MAX_KM).",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="With --far-pins: only count, write nothing.",
        )

    def handle(self, *args, **options):
        if options["far_pins"]:
            counts = recheck_far_pins(dry_run=options["dry_run"])
            suffix = " (dry run, nothing written)" if options["dry_run"] else ""
            self.stdout.write(
                "far pins: checked {checked}, far {far}, moved {moved}, "
                "geocoder down {geocoder_down}".format(**counts)
                + suffix
            )
            return
        if options["dry_run"]:
            raise CommandError("--dry-run goes with --far-pins")
        counts = regeocode(options["limit"])
        self.stdout.write(
            "checked {checked}, improved {improved}, still city {still_city}, "
            "geocoder down {geocoder_down}".format(**counts)
        )
