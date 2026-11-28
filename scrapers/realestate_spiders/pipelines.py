from __future__ import annotations

import asyncio
import hashlib
import logging
import re
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import django_setup

django_setup.setup()

from apps.classifier import ingest  # noqa: E402
from apps.geo.geocoder import GeocoderUnavailable, geocode, precision_from_nominatim  # noqa: E402, F401
from apps.listings import normalize, store  # noqa: E402
from apps.listings.scrape_runs import RUN_ID_SETTING, SCREENED_STAT  # noqa: E402
from apps.listings.scrub import scrub_raw_data, scrub_text  # noqa: E402
from apps.listings.sources import get_source  # noqa: E402
from apps.listings.textnorm import fold  # noqa: E402
from django.conf import settings  # noqa: E402
from django.contrib.gis.geos import Point  # noqa: E402
from django.db import connections  # noqa: E402
from scrapy import Spider  # noqa: E402
from scrapy.exceptions import DropItem  # noqa: E402

from realestate_spiders.availability import (  # noqa: E402
    SOLD_DROP_REASON,  # noqa: F401 (the drop reason, re-exported for the tests)
    Availability,
    SoldOnPortal,
    availability,
)
from realestate_spiders.items import ListingItem, PermitItem, PlanningItem  # noqa: E402
from realestate_spiders.lt_address import clean_address, geocode_queries  # noqa: E402

logger = logging.getLogger(__name__)

REQUIRED_FIELDS = ["url", "source", "title", "address", "property_type", "listing_type"]


def _count_write(spider: Spider, created: bool) -> None:
    """New vs updated counts for the run record (ScrapeRunRecorder reads these stats)."""
    spider.crawler.stats.inc_value("nt/items_new" if created else "nt/items_updated")


class ScrubPipeline:
    """Remove contact data before anything is validated, hashed or stored (CLAUDE.md rule 6).

    Drops contact/seller/phone/email keys from raw_data, strips phone numbers and emails from
    the title and description, and caps raw_data size. Only processes ListingItem.
    """

    def process_item(self, item: ListingItem, spider: Spider) -> ListingItem:
        if not isinstance(item, ListingItem):
            return item
        for field in ("title", "description"):
            if item.get(field):
                item[field] = scrub_text(item[field])
        item["raw_data"] = scrub_raw_data(dict(item.get("raw_data") or {}))
        return item


SOLD_STAT = "nt/items_sold"  # sold ads seen (each is dropped)
RESERVED_STAT = "nt/items_reserved"  # reserved ads, kept and stored as active


class AvailabilityPipeline:
    """Sold and reserved ads (realestate_spiders/availability.py). Only processes ListingItem.

    Reads and removes the spider's `_status_marks`, and sets `is_reserved`: the one place that
    decides it, for every item that goes on. Nothing marked: `is_reserved` is False and the
    item is otherwise unchanged.

    Sold: never stored as a for-sale listing. The item is dropped as "Sold on the portal" by a
    `SoldOnPortal` drop that carries the row identity (source, stable source id, canonical URL,
    as the write pipeline would store them). Nothing is written here: the ScrapeRunRecorder
    collects the crawl's sold drops and, once the crawl has finished, settles them together
    behind the mass-sold guard (store.settle_sold). A marker that calls most of what the crawl
    saw sold switches nothing off and makes the run partial; otherwise each held row is switched
    off (reason "stale") and the drops count as screened, so the run stays ok. The dropped
    item's canonical URL is what the recorder counts as present, so the same scan never counts
    the ad as a miss. Offered for sale again, the ad is an ordinary item and save_scraped
    switches it back on.

    Reserved: kept, and stored as active (a reservation can fall through; the ad is still on
    offer), with `is_reserved` True. raw_data also gets `availability: "reserved"` and the
    marks; NormalizePipeline hashes that, so a row is rewritten when a reservation starts or
    ends (and the store compares the flag itself too).

    Runs right after the scrub and before Jev's screens and validation: a sold ad costs no
    judge call and no geocoding, and is not dropped for a missing field instead.
    """

    def process_item(self, item: ListingItem, spider: Spider) -> ListingItem:
        if not isinstance(item, ListingItem):
            return item
        marks = list(item.pop("_status_marks", None) or [])
        state = availability(marks)
        item["is_reserved"] = state is Availability.RESERVED
        if state is None:
            return item
        stats = spider.crawler.stats
        if state is Availability.RESERVED:
            raw = dict(item.get("raw_data") or {})
            raw["availability"] = Availability.RESERVED.value
            raw["availability_marks"] = marks
            item["raw_data"] = raw
            stats.inc_value(RESERVED_STAT)
            return item

        stats.inc_value(SOLD_STAT)
        identity = self._identity(item)
        if identity is not None:
            item["url"] = identity["source_url"]
        logger.info("Sold on the portal: %s", item.get("url"))
        raise SoldOnPortal(identity)

    @staticmethod
    def _identity(item: ListingItem) -> dict[str, str] | None:
        """(source, source id, URL) as NormalizePipeline and DjangoWritePipeline make them, so
        the row a for-sale sighting would write is the row found here. None without a source or
        an http(s) URL: such an item could never be stored either."""
        source = str(item.get("source") or "").strip()[:32]
        if not source or not normalize.is_http_url(item.get("url")):
            return None
        url = normalize.canonical_url(item["url"])
        source_id = normalize.stable_source_id(source, url, item.get("source_id"))
        return {"source": source, "source_id": str(source_id).strip()[:64], "source_url": url[:500]}


class JevScreenPipeline:
    """Jev's ingest screens (#18): "is this a house for sale?" on mixed-feed sources and the
    new-build flag on every listing. See apps/classifier/ingest.py for the modes.

    Runs right after the scrub and before validation, so an ad that is not a house is
    dropped with its real reason ("Not a house for sale (Jev)", shown on /scans) and not as
    "Missing required field". Drops count in `nt/items_screened`: they are a mixed feed
    losing what it should lose, so they do not make a run partial. With JEV_MODE=off the
    pipeline changes nothing. Only processes ListingItem.
    """

    def process_item(self, item: ListingItem, spider: Spider) -> ListingItem:
        if not isinstance(item, ListingItem):
            return item
        heuristic = item.get("_house_ad_heuristic")
        if "_house_ad_heuristic" in item:
            del item["_house_ad_heuristic"]  # never reaches validation, hashing or the database

        verdict = ingest.screen_listing(
            item, mixed_feed=self._mixed_feed(spider), house_heuristic=heuristic
        )
        if verdict.drop_reason:
            spider.crawler.stats.inc_value(SCREENED_STAT)
            raise DropItem(verdict.drop_reason)
        if verdict.is_new_construction is not None:
            item["is_new_construction"] = verdict.is_new_construction
        return item

    @staticmethod
    def _mixed_feed(spider: Spider) -> bool:
        try:
            return get_source(spider.name).mixed_feed
        except ValueError:  # a spider that is not in the registry
            return False


def _rejected(spider: Spider, field: str, count: int = 1) -> None:
    """Count a value normalize.py could not use (stat nt/normalize/<field>_rejected). The ad
    is kept without the field (a number is taken out of the item, so the store keeps what it
    holds); only an unknown property or listing type drops it."""
    crawler = getattr(spider, "crawler", None)
    if crawler is not None and count:
        crawler.stats.inc_value(f"nt/normalize/{field}_rejected", count)


def _present(value: object) -> bool:
    """A value the spider actually gave (0 counts: it is a value, if a bad one)."""
    return value is not None and value != "" and value != []


def _says_no_price(raw: object) -> bool:
    """The page says the ad has no price ("Kaina sutartinė", negotiable): the seller's
    statement, not a value the spider failed to read. The same word normalize.parse_price
    reads as no price."""
    return isinstance(raw, str) and "sutart" in fold(raw)


def _as_float(value: Decimal | None) -> float | None:
    """Numbers travel in the item as floats (the item contract the spiders' tests and the
    later pipelines read); the store turns them back into 2-place Decimals."""
    return float(value) if value is not None else None


def _hash_value(value: object) -> str:
    """One spelling per value for the content hash: 120000, 120000.0 and "120000.00" agree."""
    if isinstance(value, float | int | Decimal) and not isinstance(value, bool):
        return format(Decimal(str(value)).normalize(), "f")
    return str(value if value is not None else "")


class ValidatePipeline:
    """Drop items missing required fields or without a usable URL. Only processes
    ListingItem."""

    def process_item(self, item: ListingItem, spider: Spider) -> ListingItem:
        if not isinstance(item, ListingItem):
            return item
        for field in REQUIRED_FIELDS:
            if not item.get(field):
                raise DropItem(f"Missing required field: {field}")
        if not normalize.is_http_url(item["url"]):
            raise DropItem("Not an http(s) listing URL")
        return item


class NormalizePipeline:
    """Put every ad into the one schema (apps/listings/normalize.py) and compute
    `_content_hash`. Only processes ListingItem.

    Prices, areas and plot sizes become numbers (plots in ares), rooms and years whole
    numbers, the currency an ISO code, the property and listing type Listing choices, photos
    absolute unique URLs, the URL canonical (no fragment, no tracking parameters), the source
    id stable, and `address_key` is added. `land_purpose` and `utilities` become Listing codes,
    read from raw_data's shared keys only (spiders/listings/plots.py: `land_purpose`,
    `features`, `utilities`; never the description), "" and [] when the page names none; a
    spider's own value for them is ignored. A number that was not read (the spider gave none,
    or a value the parser rejects, counted in `nt/normalize/<field>_rejected`) is taken out of
    the item, so the store keeps what it holds instead of logging a removal; a price the page
    calls negotiable ("Kaina sutartinė") stays in it as None, the seller's no-price. An ad
    whose property or listing type is not known is dropped. Coordinates outside Lithuania are
    removed so the geocoder runs.

    The content hash covers what a reader sees and what the store compares: source, URL,
    types, price, currency, area, plot, rooms, title, address, description, and a reservation
    when there is one. Not photos (CDN URLs churn) and not coordinates (the geocoder's answer
    may vary). The build year, the photo count, land purpose and utilities are not hashed
    either: the store compares those columns itself (store.UNHASHED_FIELDS), so adding them
    here would change every stored ad's hash for nothing."""

    # (item field, parser, rejected-stat name)
    NUMBERS = (
        ("price", normalize.parse_price, "price"),
        ("area_sqm", normalize.parse_area_sqm, "area_sqm"),
        ("plot_area_ares", normalize.parse_plot_ares, "plot_area_ares"),
    )
    WHOLE_NUMBERS = (
        ("rooms", normalize.parse_rooms, "rooms"),
        ("floor", normalize.parse_floor, "floor"),
        ("total_floors", normalize.parse_floor, "total_floors"),
        ("year_built", normalize.parse_year, "year_built"),
    )
    HASHED = (
        "source",
        "url",
        "property_type",
        "listing_type",
        "price",
        "currency",
        "area_sqm",
        "plot_area_ares",
        "rooms",
        "title",
        "address",
        "description",
    )

    def process_item(self, item: ListingItem, spider: Spider) -> ListingItem:
        if not isinstance(item, ListingItem):
            return item
        self._types(item, spider)
        for field in ("title", "description", "address", "city", "municipality", "district"):
            if isinstance(item.get(field), str):
                item[field] = item[field].strip()

        for field, parse, stat in self.NUMBERS:
            self._read_number(item, spider, field, parse, stat, _as_float)
        for field, parse, stat in self.WHOLE_NUMBERS:
            self._read_number(item, spider, field, parse, stat, int)

        currency = normalize.normalize_currency(item.get("currency"))
        if currency is None:
            _rejected(spider, "currency")
        item["currency"] = currency or normalize.DEFAULT_CURRENCY

        item["url"] = normalize.canonical_url(item["url"])
        item["source_id"] = normalize.stable_source_id(
            item["source"], item["url"], item.get("source_id")
        )
        self._photos(item, spider)
        self._coordinates(item, spider)
        raw = item.get("raw_data")
        item["land_purpose"] = normalize.land_purpose_from_raw(raw)
        item["utilities"] = normalize.utilities_from_raw(raw)
        item["address_key"] = normalize.address_key(item.get("address"), item.get("city"))
        # After the key, which stays what the source's own city gives: a source city is kept
        # as written, a missing one comes from the address (or stays "" when unsure).
        item["city"] = normalize.listing_city(item.get("address"), item.get("city"))

        if not item.get("scraped_at"):
            item["scraped_at"] = datetime.now(UTC).isoformat()
        item["_content_hash"] = self._compute_hash(item)
        return item

    @staticmethod
    def _read_number(
        item: ListingItem,
        spider: Spider,
        field: str,
        parse: Callable[[object], Decimal | int | None],
        stat: str,
        convert: Callable[[Any], float | int],
    ) -> None:
        """One number field as the store takes it: the parsed value; None for a price the page
        calls negotiable; otherwise not read, so the field is taken out (a value the parser
        rejected is counted). A field the spider never set stays out."""
        if field not in item:
            return
        raw = item[field]
        value = parse(raw)
        if value is not None:
            item[field] = convert(value)
        elif field == "price" and _says_no_price(raw):
            item[field] = None
        else:
            if _present(raw):
                _rejected(spider, stat)
            del item[field]

    @staticmethod
    def _types(item: ListingItem, spider: Spider) -> None:
        raw = item.get("property_type")
        kind = normalize.normalize_property_type(raw)
        if kind is None:
            _rejected(spider, "property_type")
            raise DropItem(f"Unknown property type: {raw}")
        item["property_type"] = kind
        raw = item.get("listing_type")
        listing_type = normalize.normalize_listing_type(raw)
        if listing_type is None:
            _rejected(spider, "listing_type")
            raise DropItem(f"Unknown listing type: {raw}")
        item["listing_type"] = listing_type

    @staticmethod
    def _photos(item: ListingItem, spider: Spider) -> None:
        raw = item.get("photo_urls")
        if raw is None:
            item["photo_urls"] = []
            return
        listed = [raw] if isinstance(raw, str) else list(raw)
        bad = sum(1 for u in listed if _present(u) and normalize.photo_url(u, item["url"]) is None)
        _rejected(spider, "photo_urls", bad)
        item["photo_urls"] = normalize.clean_photos(listed, base_url=item["url"])

    @staticmethod
    def _coordinates(item: ListingItem, spider: Spider) -> None:
        lat, lon = item.get("latitude"), item.get("longitude")
        if not _present(lat) and not _present(lon):
            return
        point = normalize.lt_coordinates(lat, lon)
        if point is None:
            # Not a place in Lithuania: forget it, and the precision the spider gave it, so
            # GeocodePipeline looks the address up instead.
            _rejected(spider, "coordinates")
            for field in ("latitude", "longitude", "location_precision"):
                item.pop(field, None)
            return
        item["latitude"], item["longitude"] = point

    def _compute_hash(self, item: ListingItem) -> str:
        parts = [_hash_value(item.get(field)) for field in self.HASHED]
        # A reserved ad (AvailabilityPipeline) hashes differently, so the store rewrites the row
        # when a reservation starts or ends. Ads without one keep the hash they always had.
        state = (item.get("raw_data") or {}).get("availability")
        if state:
            parts.append(f"availability={state}")
        return hashlib.sha256("|".join(parts).encode()).hexdigest()


class GeocodePipeline:
    """Geocode address through the cached geocoder if lat/lng are missing, and flag how
    precise it is.

    Sets item["location_precision"]: "exact" for coordinates the source gave or a building
    hit, "street" for a street hit, "city" for a settlement hit. If no query matches, or the
    geocoder is unavailable, uses city-center fallback coordinates so items aren't dropped,
    flagged "city": imprecise but better than losing the listing. The regeocode_listings job
    (apps/geo) later fixes the rows that got a fallback while the geocoder was down.

    The lookup (database cache plus HTTP) runs in a small thread pool, not in the reactor:
    process_item is a coroutine, which Scrapy awaits under the asyncio reactor.
    """

    CITY_FALLBACK = {
        "kretinga": (55.8835, 21.2420),
        "palanga": (55.9175, 21.0686),
        "klaipėda": (55.7033, 21.1443),
        "klaipeda": (55.7033, 21.1443),
        "vilnius": (54.6872, 25.2797),
        "kaunas": (54.8985, 23.9036),
        "šiauliai": (55.9349, 23.3137),
        "siauliai": (55.9349, 23.3137),
        "panevėžys": (55.7348, 24.3575),
        "panevezys": (55.7348, 24.3575),
        "alytus": (54.3963, 24.0459),
        "marijampolė": (54.5593, 23.3500),
        "marijampole": (54.5593, 23.3500),
        "mažeikiai": (56.3092, 22.3423),
        "mazeikiai": (56.3092, 22.3423),
        "jonava": (55.0724, 24.2800),
        "utena": (55.4980, 25.6027),
        "kėdainiai": (55.2878, 23.9833),
        "kedainiai": (55.2878, 23.9833),
        "telšiai": (55.9864, 22.2472),
        "telsiai": (55.9864, 22.2472),
        "tauragė": (55.2513, 22.2900),
        "taurage": (55.2513, 22.2900),
        "ukmergė": (55.2453, 24.7706),
        "ukmerge": (55.2453, 24.7706),
        "visaginas": (55.5980, 26.4310),
        "plungė": (55.9117, 21.8453),
        "plunge": (55.9117, 21.8453),
        "raseiniai": (55.3822, 23.1178),
        "radviliškis": (55.8100, 23.5400),
        "radviliskis": (55.8100, 23.5400),
        "biržai": (56.2019, 24.7544),
        "birzai": (56.2019, 24.7544),
        "gargždai": (55.7125, 21.3917),
        "gargzdai": (55.7125, 21.3917),
        "kartena": (55.9275, 21.4900),
        "skuodas": (56.2686, 21.5300),
        # Kretinga district villages
        "kiauleikiai": (55.8700, 21.2000),
        "jokūbavas": (55.8950, 21.2600),
        "jokubavas": (55.8950, 21.2600),
        "rūdaičiai": (55.9100, 21.2900),
        "rudaiciai": (55.9100, 21.2900),
        "girkaliai": (55.8500, 21.1800),
        "jakubavai": (55.8700, 21.1900),
        "dupulčiai": (55.8820, 21.2100),
        "dupulciai": (55.8820, 21.2100),
        "klonaičiai": (55.8950, 21.2700),
        "klonaiciai": (55.8950, 21.2700),
        "raguviškiai": (55.9000, 21.2200),
        "raguviskiai": (55.9000, 21.2200),
        "padvariai": (55.9013, 21.2606),
        "kluonaliai": (55.8724, 21.2694),
        "būbeliai": (55.8704, 21.2862),
        "bubeliai": (55.8704, 21.2862),
        "kretingsodis": (55.9016, 21.2259),
        "vydmantai": (55.8600, 21.3200),
        "darbėnai": (56.0200, 21.2200),
        "darbenai": (56.0200, 21.2200),
        "salantai": (56.0500, 21.5700),
        "šventoji": (56.0250, 21.0800),
        "sventoji": (56.0250, 21.0800),
        "nida": (55.3100, 20.9700),
        "neringa": (55.3600, 21.0000),
    }

    def __init__(self):
        self._pool = ThreadPoolExecutor(
            max_workers=settings.GEOCODE_THREADS, thread_name_prefix="geocode"
        )

    def close_spider(self) -> None:
        self._pool.shutdown(wait=False)

    def _clean_address(self, address: str) -> str:
        return clean_address(address)

    @staticmethod
    def _lookup(queries: list[str]):
        """Runs in a pool thread. Django keeps one database connection per thread; close it
        so a finished lookup leaves none open."""
        try:
            return geocode(queries)
        finally:
            connections.close_all()

    async def process_item(self, item: ListingItem, spider: Spider) -> ListingItem:
        if not isinstance(item, ListingItem):
            return item
        if item.get("latitude") and item.get("longitude"):
            item["location_precision"] = item.get("location_precision") or "exact"
            return item

        address = self._clean_address(item.get("address", ""))
        city = item.get("city", "")

        # Portals write "Klaipėdos r. sav., Stančiuose" (locative, abbreviated); Nominatim
        # only matches nominative names, so try normalized queries, most specific first.
        queries = geocode_queries(address, city)
        try:
            loop = asyncio.get_running_loop()
            hit = await loop.run_in_executor(self._pool, self._lookup, queries)
        except GeocoderUnavailable:
            # Not "address not found": the row gets the city centre now and is geocoded
            # again later by regeocode_listings.
            logger.warning("Geocoder unavailable for: %s", address)
            hit = None

        if hit is not None:
            item["latitude"] = hit.lat
            item["longitude"] = hit.lng
            item["location_precision"] = hit.precision
            logger.debug(
                "Geocoded '%s' via '%s' → (%s, %s)%s",
                address,
                hit.query,
                hit.lat,
                hit.lng,
                " [cache]" if hit.from_cache else "",
            )
            return item

        self._apply_fallback(item)
        return item

    # Municipalities as portals write them, in the genitive ("Kretingos r. sav.", "Kretingos
    # m."), folded, with the CITY_FALLBACK key of their centre.
    MUNICIPALITY_GENITIVES = {
        "kretingos": "kretinga",
        "palangos": "palanga",
        "klaipedos": "klaipeda",
        "skuodo": "skuodas",
        "plunges": "plunge",
        "telsiu": "telsiai",
        "mazeikiu": "mazeikiai",
        "taurages": "taurage",
        "siauliu": "siauliai",
        "radviliskio": "radviliskis",
        "raseiniu": "raseiniai",
        "kedainiu": "kedainiai",
        "panevezio": "panevezys",
        "birzu": "birzai",
        "kauno": "kaunas",
        "jonavos": "jonava",
        "ukmerges": "ukmerge",
        "utenos": "utena",
        "visagino": "visaginas",
        "vilniaus": "vilnius",
        "alytaus": "alytus",
        "marijampoles": "marijampole",
    }
    # A genitive counts only right before a municipality word ("m.", "r.", "raj.", "miesto"),
    # so a street named after a town ("Vilniaus g.") never moves an ad to that town.
    MUNICIPALITY_RE = re.compile(r"\b([a-z]+)\s+(?:m\.|r\.|raj\w*|miest\w*)")

    def _apply_fallback(self, item: ListingItem) -> None:
        city = (item.get("city") or "").lower()
        address = (item.get("address") or "").lower()
        for name, (lat, lng) in self.CITY_FALLBACK.items():
            if name in city or name in address:
                self._set_fallback(item, name, lat, lng)
                return
        # No place named in the nominative: fall back to the centre of the municipality the
        # address names. Further off than a town centre, but the row is flagged "city" (shown
        # as approximate) and regeocode_listings asks again once the geocoder answers.
        for genitive in self.MUNICIPALITY_RE.findall(fold(f"{address}, {city}")):
            name = self.MUNICIPALITY_GENITIVES.get(genitive)
            if name is not None:
                self._set_fallback(item, name, *self.CITY_FALLBACK[name])
                return
        raise DropItem(f"Cannot geocode and no fallback for: {item.get('address')}")

    @staticmethod
    def _set_fallback(item: ListingItem, name: str, lat: float, lng: float) -> None:
        item["latitude"] = lat
        item["longitude"] = lng
        item["location_precision"] = "city"
        logger.info("Fallback geocode: %s → %s center", item.get("address"), name)


class DjangoWritePipeline:
    """Save scraped listings through apps/listings/store.save_scraped (upsert, sighting,
    price history). This class only turns the item into Listing field names and counts the
    outcome for the run record. Only processes ListingItem."""

    OUTCOME_STATS = {
        "created": "nt/items_new",
        "updated": "nt/items_updated",
        "unchanged": "nt/items_unchanged",
    }

    def __init__(self, run_id: int | None = None) -> None:
        self.run_id = run_id

    @classmethod
    def from_crawler(cls, crawler) -> DjangoWritePipeline:
        """The ScrapeRun this crawl fills in (set by run_spider); hand-started crawls have
        none, and their price changes are saved without a run."""
        return cls(run_id=crawler.settings.getint(RUN_ID_SETTING, 0) or None)

    def process_item(self, item: ListingItem, spider: Spider) -> ListingItem:
        if not isinstance(item, ListingItem):
            return item
        listing, outcome = store.save_scraped(self.fields(item), run_id=self.run_id)
        spider.crawler.stats.inc_value(self.OUTCOME_STATS[outcome])
        log = logger.debug if outcome == "unchanged" else logger.info
        log("%s listing %s: %s", outcome.capitalize(), listing.pk, listing.title[:60])
        return item

    # Number columns: passed when NormalizePipeline read a value (it takes out what it did not).
    NUMBER_COLUMNS = ("area_sqm", "plot_area_ares", "rooms", "floor", "total_floors", "year_built")
    # Text columns and their sizes: passed when not blank. A blank is what a spider gives when
    # its selector misses as well as when the page has nothing, so it cannot say the seller
    # removed a value; the store keeps the stored one.
    TEXT_COLUMNS = (
        ("building_type", "building_type", 16),
        ("heating_type", "heating_type", 64),
        ("energy_class", "energy_class", 8),
        ("cadastral_number", "cadastral_number", 64),
        ("city", "city", 100),
        ("municipality", "municipality", 100),
        ("district", "district", 100),
        ("address_key", "address_key", 200),
        ("land_purpose", "land_purpose", 16),
        ("description_raw", "description", None),
    )

    @classmethod
    def fields(cls, item: ListingItem) -> dict:
        """The item as Listing column values, cut to their column sizes.

        A field the spider did not read is left out, and the store keeps what it holds for a
        field it is not given (store.save_scraped). Always passed: the identity, the hashed
        title, address and types, the pin, the sighting and the reserved flag. The price when
        NormalizePipeline kept it (None is the page's "Kaina sutartinė"), the other numbers
        when read, texts and photos when not blank, utilities when the page had a feature
        field, the new-build flag when a spider or Jev set it."""

        def s(val, maxlen=None):
            v = str(val or "").strip()
            return v[:maxlen] if maxlen else v

        fields = {
            "source": s(item["source"], 32),
            "source_id": s(item["source_id"], 64),
            "source_url": item["url"][:500],
            "content_hash": s(item.get("_content_hash"), 64),
            "title": s(item.get("title"), 500),
            "property_type": s(item["property_type"], 16),
            "listing_type": s(item["listing_type"], 8),
            "currency": s(item.get("currency") or "EUR", 3),
            "address_raw": s(item.get("address"), 500),
            "location": Point(float(item["longitude"]), float(item["latitude"]), srid=4326),
            "location_precision": s(item.get("location_precision"), 8),
            # Decided by AvailabilityPipeline: always passed, so a reservation that ends
            # writes False.
            "is_reserved": bool(item.get("is_reserved")),
            "scraped_at": datetime.fromisoformat(item["scraped_at"]),
            "raw_data": scrub_raw_data(dict(item.get("raw_data") or {})),
        }
        if "price" in item:
            fields["price"] = item["price"]
        for name in cls.NUMBER_COLUMNS:
            if item.get(name) is not None:
                fields[name] = item[name]
        for column, field, size in cls.TEXT_COLUMNS:
            if text := s(item.get(field), size):
                fields[column] = text
        if photos := list(item.get("photo_urls") or []):
            fields["photo_urls"] = photos
        if normalize.has_structured_features(item.get("raw_data")):
            fields["utilities"] = list(item.get("utilities") or [])
        if isinstance(item.get("is_new_construction"), bool):
            fields["is_new_construction"] = item["is_new_construction"]
        return fields


class PlanningWritePipeline:
    """Upsert planning documents from TPDRIS into Django models."""

    def process_item(self, item: PlanningItem, spider: Spider) -> PlanningItem:
        if not isinstance(item, PlanningItem):
            return item

        from apps.documents.models import Document
        from apps.planning.models import PlanningDocument

        if not item.get("tpdris_id"):
            raise DropItem("Missing tpdris_id")
        if not item.get("title"):
            raise DropItem("Missing title")

        approved_at = None
        if item.get("approved_at"):
            try:
                approved_at = datetime.fromisoformat(item["approved_at"]).date()
            except (ValueError, TypeError):
                approved_at = None

        expires_at = None
        if item.get("expires_at"):
            try:
                expires_at = datetime.fromisoformat(item["expires_at"]).date()
            except (ValueError, TypeError):
                expires_at = None

        scraped_at = datetime.now(UTC)
        if item.get("scraped_at"):
            try:
                scraped_at = datetime.fromisoformat(item["scraped_at"])
            except (ValueError, TypeError):
                pass

        defaults = {
            "title": item["title"],
            "doc_type": item.get("doc_type", "special"),
            "status": item.get("status", "approved"),
            "municipality": item.get("municipality", ""),
            "organizer": item.get("organizer", ""),
            "approved_at": approved_at,
            "expires_at": expires_at,
            "source_url": item.get("source_url", ""),
            "scraped_at": scraped_at,
        }

        obj, created = PlanningDocument.objects.update_or_create(
            tpdris_id=item["tpdris_id"],
            defaults=defaults,
        )

        # Create Document records for linked PDFs
        pdf_links = item.get("pdf_links", [])
        for pdf in pdf_links:
            pdf_url = pdf.get("url", "")
            pdf_title = pdf.get("title", "Document")
            if not pdf_url:
                continue

            doc, _doc_created = Document.objects.get_or_create(
                url=pdf_url,
                defaults={
                    "title": pdf_title,
                    "storage_path": "",
                    "content_hash": hashlib.sha256(pdf_url.encode()).hexdigest(),
                },
            )
            obj.documents.add(doc)

        _count_write(spider, created)
        action = "Created" if created else "Updated"
        logger.info(
            "%s planning document %s: %s (docs: %d)",
            action,
            obj.pk,
            obj.title[:60],
            obj.documents.count(),
        )

        return item


# ---------------------------------------------------------------------------
# Permit pipelines (Phase 8)
# ---------------------------------------------------------------------------

PERMIT_REQUIRED_FIELDS = ["permit_number", "source_url"]


class PermitValidatePipeline:
    """Drop PermitItem instances missing required fields."""

    def process_item(self, item, spider: Spider):
        if not isinstance(item, PermitItem):
            return item
        for field in PERMIT_REQUIRED_FIELDS:
            if not item.get(field):
                raise DropItem(f"Permit missing required field: {field}")
        return item


class PermitMatchPlotPipeline:
    """Match a permit's cadastral_number to a CadastralPlot for geometry."""

    def process_item(self, item, spider: Spider):
        if not isinstance(item, PermitItem):
            return item

        cadastral_number = item.get("cadastral_number", "").strip()
        if not cadastral_number:
            return item

        from apps.cadastre.models import CadastralPlot

        try:
            plot = CadastralPlot.objects.get(cadastral_number=cadastral_number)
            item["_plot_id"] = plot.id
            # Use the centroid of the plot as a fallback location
            item["_plot_centroid"] = plot.geometry.centroid
        except CadastralPlot.DoesNotExist:
            logger.debug("No CadastralPlot found for %s", cadastral_number)
            item["_plot_id"] = None

        return item


class PermitMatchDeveloperPipeline:
    """Fuzzy-match applicant name to Developer records.

    Tries exact match on company code first (if the applicant_name contains
    something that looks like a company code). Falls back to name similarity.
    """

    def process_item(self, item, spider: Spider):
        if not isinstance(item, PermitItem):
            return item

        applicant_name = item.get("applicant_name", "").strip()
        if not applicant_name:
            return item

        from apps.developers.models import Developer

        # 1. Try to extract a company code (Lithuanian: 7-9 digit number)
        code_match = re.search(r"\b(\d{7,9})\b", applicant_name)
        if code_match:
            code = code_match.group(1)
            try:
                dev = Developer.objects.get(company_code=code)
                item["_applicant_id"] = dev.id
                return item
            except Developer.DoesNotExist:
                pass

        # 2. Fuzzy name match using database LIKE
        # Normalize: strip UAB/AB/IĮ prefixes for matching
        name_clean = re.sub(
            r"^(UAB|AB|IĮ|VĮ|MB)\s+",
            "",
            applicant_name.upper(),
        ).strip()
        if len(name_clean) < 3:
            return item

        matches = Developer.objects.filter(name__icontains=name_clean)[:1]
        if matches:
            item["_applicant_id"] = matches[0].id
        else:
            item["_applicant_id"] = None

        return item


class PermitWritePipeline:
    """Upsert scraped permits into the Django BuildingPermit model."""

    def process_item(self, item, spider: Spider):
        if not isinstance(item, PermitItem):
            return item

        from apps.permits.models import BuildingPermit

        # Parse issued_at date
        issued_at = None
        issued_at_raw = item.get("issued_at", "")
        if issued_at_raw:
            for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%Y.%m.%d"):
                try:
                    issued_at = datetime.strptime(issued_at_raw, fmt).date()
                    break
                except ValueError:
                    continue

        # Build location from plot centroid if available
        location = None
        plot_centroid = item.get("_plot_centroid")
        if plot_centroid:
            location = Point(plot_centroid.x, plot_centroid.y, srid=4326)

        defaults = {
            "permit_type": item.get("permit_type", ""),
            "status": item.get("status", ""),
            "issued_at": issued_at,
            "applicant_name": item.get("applicant_name", ""),
            "applicant_id": item.get("_applicant_id"),
            "cadastral_number": item.get("cadastral_number", ""),
            "address_raw": item.get("address_raw", ""),
            "location": location,
            "plot_id": item.get("_plot_id"),
            "project_description": item.get("project_description", ""),
            "project_type": item.get("project_type", ""),
            "building_purpose": item.get("building_purpose", ""),
            "source_url": item.get("source_url", ""),
            "raw_data": dict(item.get("raw_data", {})),
            "scraped_at": datetime.fromisoformat(item["scraped_at"]),
        }

        obj, created = BuildingPermit.objects.update_or_create(
            permit_number=item["permit_number"],
            defaults=defaults,
        )

        _count_write(spider, created)
        action = "Created" if created else "Updated"
        logger.info("%s permit %s: %s", action, obj.pk, obj.permit_number)

        return item
