"""Address -> coordinates through Nominatim, with a database cache.

Why: each address is looked up once (GeocodeCache), a geocoder outage is told apart from
"address not found" (GeocoderUnavailable: nothing is cached, so the caller can retry later
instead of keeping wrong coordinates for ever), and a dead Nominatim does not cost a timeout
per ad (a small circuit breaker).

Used by the scraper's GeocodePipeline, the regeocode_listings job and the /api/geocode search
box. Plain synchronous code: callers that must not block an event loop run it in a thread.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import timedelta

import requests
from django.conf import settings
from django.contrib.gis.geos import Point
from django.db.models import F
from django.utils import timezone

from apps.classifier.fuzzy import distance_m
from apps.geo.lt_address import Candidates, is_place_query
from apps.geo.models import GeocodeCache
from apps.listings.textnorm import fold

logger = logging.getLogger(__name__)

# Better precision ranks higher. Blank (never geocoded) is below a settlement-level hit.
# The clock and the pause, named here so tests can swap them without touching the time module.
_clock = time.monotonic
_sleep = time.sleep

PRECISION_RANK = {"": 0, "city": 1, "street": 2, "exact": 3}


class GeocoderUnavailable(Exception):
    """Nominatim did not give an answer (network error, 5xx, junk). Not the same as "no match"."""


@dataclass(frozen=True)
class GeocodeHit:
    lat: float
    lng: float
    precision: str  # exact / street / city
    display_name: str
    query: str  # the query that matched (as asked, not folded)
    from_cache: bool


def precision_from_nominatim(result: dict) -> str:
    """How exact a Nominatim hit is: "exact" (a building), "street" or "city" (a settlement
    or anything coarser). Uses place_rank (30 building, 26-29 street) and falls back to the
    OSM class/type when the rank is missing."""
    rank = result.get("place_rank")
    if rank is not None:
        rank = int(rank)
        if rank >= 30:
            return "exact"
        if rank >= 26:
            return "street"
        return "city"
    if result.get("class") == "building" or result.get("type") == "house":
        return "exact"
    if result.get("class") == "highway":
        return "street"
    return "city"


def is_better(new: str, old: str) -> bool:
    """True when precision `new` is strictly more exact than `old`."""
    return PRECISION_RANK.get(new, 0) > PRECISION_RANK.get(old, 0)


def cache_key(query: str) -> str:
    """The cache key of a query: folded, whitespace collapsed, cut to the column length."""
    max_length = GeocodeCache._meta.get_field("query").max_length
    return fold(query)[:max_length]


# --- Circuit breaker -------------------------------------------------------------------------


class _Breaker:
    """After a lookup failed (twice), refuse network calls for a while. Monotonic clock, so a
    wall-clock change cannot hold it open."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._open_until = 0.0

    def is_open(self) -> bool:
        with self._lock:
            return _clock() < self._open_until

    def trip(self) -> None:
        with self._lock:
            self._open_until = _clock() + settings.GEOCODE_BREAKER_S

    def reset(self) -> None:
        with self._lock:
            self._open_until = 0.0


_breaker = _Breaker()


def reset_breaker() -> None:
    """Close the breaker (tests, and a process that knows Nominatim is back)."""
    _breaker.reset()


# --- The HTTP call ---------------------------------------------------------------------------


def nominatim_search(query: str, limit: int = 1, addressdetails: bool = False) -> list[dict]:
    """Ask Nominatim. Returns its results ([] = no match). Raises GeocoderUnavailable after one
    retry, and at once while the breaker is open. Nothing is cached here."""
    if _breaker.is_open():
        raise GeocoderUnavailable("Nominatim failed a moment ago; not asking again yet")
    params: dict[str, str | int] = {
        "q": query,
        "format": "json",
        "limit": limit,
        "countrycodes": "lt",
    }
    if addressdetails:
        params["addressdetails"] = 1
    last_error: Exception | None = None
    for attempt in (1, 2):
        try:
            resp = requests.get(
                f"{settings.NOMINATIM_URL}/search",
                params=params,
                timeout=settings.GEOCODE_TIMEOUT_S,
            )
            resp.raise_for_status()
            results = resp.json()
            if not isinstance(results, list):
                raise ValueError("Nominatim answered with something other than a list")
        except (requests.RequestException, ValueError) as exc:
            last_error = exc
            if attempt == 1:
                _sleep(settings.GEOCODE_RETRY_BACKOFF_S)
            continue
        _breaker.reset()
        return results
    _breaker.trip()
    raise GeocoderUnavailable(f"Nominatim unavailable: {last_error}") from last_error


# --- The cached lookup -----------------------------------------------------------------------


def _is_fresh(row: GeocodeCache) -> bool:
    """A hit is trusted for good; a miss only for GEOCODE_NEGATIVE_TTL_DAYS."""
    if row.found:
        return True
    ttl = timedelta(days=settings.GEOCODE_NEGATIVE_TTL_DAYS)
    return row.checked_at + ttl > timezone.now()


def _hit_from_row(row: GeocodeCache, query: str) -> GeocodeHit:
    return GeocodeHit(
        lat=row.location.y,
        lng=row.location.x,
        precision=row.precision,
        display_name=row.display_name,
        query=query,
        from_cache=True,
    )


def _resolve(query: str, key: str) -> GeocodeHit | None:
    row = GeocodeCache.objects.filter(query=key).first()
    if row is not None and _is_fresh(row):
        GeocodeCache.objects.filter(pk=row.pk).update(hits=F("hits") + 1)
        return _hit_from_row(row, query) if row.found else None

    results = nominatim_search(query)  # may raise GeocoderUnavailable: nothing is written
    hit: GeocodeHit | None = None
    defaults: dict = {
        "found": False,
        "location": None,
        "precision": "",
        "display_name": "",
        "checked_at": timezone.now(),
    }
    if results:
        top = results[0]
        try:
            lat, lng = float(top["lat"]), float(top["lon"])
        except (KeyError, TypeError, ValueError) as exc:
            raise GeocoderUnavailable(f"Nominatim answer without coordinates: {top!r}") from exc
        precision = precision_from_nominatim(top)
        display_name = str(top.get("display_name", ""))[
            : GeocodeCache._meta.get_field("display_name").max_length
        ]
        defaults.update(
            found=True,
            location=Point(lng, lat, srid=4326),
            precision=precision,
            display_name=display_name,
        )
        hit = GeocodeHit(lat, lng, precision, display_name, query, from_cache=False)
    # update_or_create copes with two workers writing the same unique key at once.
    GeocodeCache.objects.update_or_create(query=key, defaults=defaults)
    return hit


def anchor_point(anchor: str) -> GeocodeHit | None:
    """The geocoder's own point for a municipality, through the cache like any query (so each
    one is asked once). None when Nominatim does not know it."""
    return _resolve(anchor, cache_key(anchor))


def is_far(lat: float, lng: float, centre: GeocodeHit) -> bool:
    """True when (lat, lng) lies more than settings.GEOCODE_FALLBACK_MAX_KM from `centre`."""
    return distance_m(lat, lng, centre.lat, centre.lng) > settings.GEOCODE_FALLBACK_MAX_KM * 1000


def _far_from(hit: GeocodeHit, anchor: str) -> bool:
    """True when `hit` lies too far from the anchor's own point. False when the geocoder does
    not know the anchor: there is nothing to measure from, so the hit is kept as it was before
    this rule."""
    centre = anchor_point(anchor)
    if centre is None or not is_far(hit.lat, hit.lng, centre):
        return False
    logger.info("Geocode hit for '%s' is far from %s; trying the next query", hit.query, anchor)
    return True


def geocode(queries: Sequence[str]) -> GeocodeHit | None:
    """The first query (most specific first) with a match, or None when none matches.

    When `queries` are Candidates naming a municipality (lt_address.geocode_queries), a hit
    of a query that leaves the municipality out counts only within GEOCODE_FALLBACK_MAX_KM of
    it: village and street names repeat across Lithuania, and a hit is cached for good. The
    rule runs on cached hits too, so a far hit cached before it is refused on its next read.

    Cached answers cost no network call. Raises GeocoderUnavailable when a query had to be
    asked and Nominatim gave no answer: the caller must not treat that as "not found"."""
    anchor = queries.anchor if isinstance(queries, Candidates) else ""
    seen: set[str] = set()
    for query in queries:
        if not is_place_query(query):
            # Only a kind of place, a street kind or a number ("k.", "m., Kretingos", "5"):
            # Nominatim answers it with a taxiway or a shop. Refused before the cache is read,
            # so such an answer cached earlier is never used again (and is not deleted).
            continue
        key = cache_key(query)
        if not key or key in seen:
            continue
        seen.add(key)
        hit = _resolve(query, key)
        if hit is None:
            continue
        if anchor and fold(anchor) not in fold(query) and _far_from(hit, anchor):
            continue
        return hit
    return None
