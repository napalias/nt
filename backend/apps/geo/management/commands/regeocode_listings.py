"""Geocode again the listings that only got a city-centre point (bug B5), and, with
--wrong-pins, re-check the listings a geocode hit pinned that the geocoder would not use now.

When Nominatim was down during a scan, the scraper stored the listing at its city centre, and
an unchanged ad skips the write on the next scan, so the point stayed wrong. This job asks the
geocoder again, through the cache (a miss is remembered, so it costs nothing until its TTL
passes), and moves a listing only when the new answer is more exact. Only `location` and
`location_precision` are written, with .update(), so nothing else on the row moves.

--wrong-pins: the parser once sent queries that name no place ("k." matched Taxiway K in
Šiauliai, "m., kretingos, ..." a street in Salantai), and before GEOCODE_FALLBACK_MAX_KM a
query without the municipality could match a same-named village in another district. The
cached answers need no clean-up (the geocoder refuses them on every read), but an unchanged
ad keeps its point, at whatever precision, until it is moved here.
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
from apps.geo.lt_address import Candidates, clean_address, geocode_queries, is_place_query
from apps.geo.models import GeocodeCache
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


def _wrong_kind(location: Point, queries: Candidates) -> str | None:
    """Why the pin at `location` is wrong, or None when it is not, or not the geocoder's.

    The pin is the geocoder's when a cached hit sits on it (within a metre); with none, the
    point came from the portal or a town-centre fallback and is left alone. It is fine when
    one of those hits is of a query the parser still sends for this address (or of its
    municipality, where a run with no answer puts an ad), unless that hit is "far". Otherwise
    it is "junk" when a hit is of a query that names no place, else "stale"."""
    on_point = set(
        GeocodeCache.objects.filter(found=True, location__dwithin=(location, D(m=1))).values_list(
            "query", flat=True
        )
    )
    if not on_point:
        return None
    current = {cache_key(q) for q in queries}
    if queries.anchor:
        current.add(cache_key(queries.anchor))
    if on_point & current:
        if queries.anchor:
            centre = anchor_point(queries.anchor)
            if centre is not None and is_far(location.y, location.x, centre):
                return "far"
        return None
    if any(not is_place_query(query) for query in on_point):
        return "junk"
    return "stale"


def recheck_wrong_pins(*, dry_run: bool) -> dict[str, int]:
    """Find active listings, at any precision, pinned on a cached geocode hit the geocoder
    would no longer use (_wrong_kind: junk, stale, far). Without `dry_run` each one is
    geocoded again with today's candidates.

    A junk or far pin is known to be wrong: it moves to the answer, or, with none, to its
    municipality's point as "city" precision, which the daily run asks again; with neither it
    is left where it is and counted unresolved. A stale pin is not known to be wrong (it may
    be right, made by an old spelling of its query): it moves only to an answer at least as
    precise as the one it has, and otherwise stays and is counted "kept". A dry run asks
    nothing, so it cannot tell which stale pins would be kept. Only `location` and
    `location_precision` are written. Returns the counts."""
    counts = dict.fromkeys(
        (
            "checked",
            "junk",
            "stale",
            "far",
            "moved",
            "unchanged",
            "kept",
            "unresolved",
            "geocoder_down",
        ),
        0,
    )
    rows = Listing.objects.filter(is_active=True, location__isnull=False).values_list(
        "pk", "address_raw", "city", "location", "location_precision"
    )
    for pk, address_raw, city, location, precision in rows.iterator():
        counts["checked"] += 1
        queries = geocode_queries(clean_address(address_raw), city)
        try:
            kind = _wrong_kind(location, queries)
            if kind is None:
                continue
            counts[kind] += 1
            if dry_run:
                continue
            hit = geocode(queries)
            if kind == "stale":
                if hit is None or is_better(precision, hit.precision):  # less precise
                    counts["kept"] += 1
                    continue
                target = hit
            else:
                target = hit or (anchor_point(queries.anchor) if queries.anchor else None)
        except GeocoderUnavailable:
            counts["geocoder_down"] += 1
            continue
        if target is None:
            counts["unresolved"] += 1
            logger.warning("Wrong pin of listing %s (%s): nothing answers, left as is", pk, kind)
            continue
        new_precision = hit.precision if hit else "city"
        new_point = Point(target.lng, target.lat, srid=4326)
        if new_precision == precision and new_point.distance(location) < 1e-5:  # degrees, ~1 m
            counts["unchanged"] += 1
            continue
        # Only if the point is still the one judged here: a scan may have moved it meanwhile.
        updated = Listing.objects.filter(pk=pk, location__dwithin=(location, D(m=1))).update(
            location=new_point, location_precision=new_precision
        )
        counts["moved"] += updated
        logger.info("Wrong pin of listing %s (%s) moved to '%s'", pk, kind, target.query)
    logger.info("regeocode_listings --wrong-pins (dry run: %s): %s", dry_run, counts)
    return counts


class Command(BaseCommand):
    help = (
        "Geocode again active listings that only have a city-level or blank precision. "
        "With --wrong-pins: re-check every pin that sits on a geocode hit the geocoder would "
        "no longer use (a query that names no place, one the parser no longer sends, or a far "
        "fallback)."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--limit",
            type=int,
            default=None,
            help="Listings to try (default: REGEOCODE_BATCH_SIZE).",
        )
        parser.add_argument(
            "--wrong-pins",
            action="store_true",
            help="Re-check pins on junk, stale or far geocode hits, and move them.",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="With --wrong-pins: only count, by kind; write nothing.",
        )

    def handle(self, *args, **options):
        if options["wrong_pins"]:
            counts = recheck_wrong_pins(dry_run=options["dry_run"])
            suffix = " (dry run, nothing written)" if options["dry_run"] else ""
            self.stdout.write(
                "wrong pins: checked {checked}, junk {junk}, stale {stale}, far {far}; "
                "moved {moved}, unchanged {unchanged}, kept {kept}, unresolved {unresolved}, "
                "geocoder down {geocoder_down}".format(**counts)
                + suffix
            )
            return
        if options["dry_run"]:
            raise CommandError("--dry-run goes with --wrong-pins")
        counts = regeocode(options["limit"])
        self.stdout.write(
            "checked {checked}, improved {improved}, still city {still_city}, "
            "geocoder down {geocoder_down}".format(**counts)
        )
