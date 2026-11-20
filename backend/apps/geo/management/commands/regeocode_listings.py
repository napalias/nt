"""Geocode again the listings that only got a city-centre point (bug B5).

When Nominatim was down during a scan, the scraper stored the listing at its city centre, and
an unchanged ad skips the write on the next scan, so the point stayed wrong. This job asks the
geocoder again, through the cache (a miss is remembered, so it costs nothing until its TTL
passes), and moves a listing only when the new answer is more exact. Only `location` and
`location_precision` are written, with .update(), so nothing else on the row moves.
"""

from __future__ import annotations

import logging

from django.conf import settings
from django.contrib.gis.geos import Point
from django.core.management.base import BaseCommand

from apps.geo.geocoder import GeocoderUnavailable, geocode, is_better
from apps.geo.lt_address import clean_address, geocode_queries
from apps.listings.models import Listing
from apps.listings.textnorm import fold

logger = logging.getLogger(__name__)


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


class Command(BaseCommand):
    help = "Geocode again active listings that only have a city-level or blank precision."

    def add_arguments(self, parser):
        parser.add_argument(
            "--limit",
            type=int,
            default=None,
            help="Listings to try (default: REGEOCODE_BATCH_SIZE).",
        )

    def handle(self, *args, **options):
        counts = regeocode(options["limit"])
        self.stdout.write(
            "checked {checked}, improved {improved}, still city {still_city}, "
            "geocoder down {geocoder_down}".format(**counts)
        )
