"""One schema for every scraped ad: the parsers that turn what a portal printed into the values
a Listing stores, and the keys (source id, address key) that say two sightings are one ad.

Plain Python on purpose (no Django import), like sources.py and textnorm.py: the scrapers'
NormalizePipeline and the backend (store, backfill, dedup) share these functions, so the
same input always becomes the same value on both sides.

Every parser returns a clean value or None. A value outside its sanity bounds is None, never
a reason to drop the ad: a listing without a believable price is still a listing.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Literal
from urllib.parse import unquote, urljoin, urlsplit, urlunsplit

from apps.listings.sources import PROPERTY_TYPES
from apps.listings.textnorm import fold, words

# --- Sanity bounds (inclusive). Outside them a value is a typo or a placeholder. ---
# 100 EUR keeps monthly rents and drops the "1 €" placeholder some portals print for
# "price on request"; 50 M is above any property in the scanned regions.
PRICE_MIN_EUR = Decimal("100")
PRICE_MAX_EUR = Decimal("50000000")
AREA_MIN_SQM = Decimal("5")
AREA_MAX_SQM = Decimal("50000")
PLOT_MIN_ARES = Decimal("0.1")  # 10 m²
PLOT_MAX_ARES = Decimal("20000")  # 200 ha
ROOMS_MIN, ROOMS_MAX = 1, 50
FLOOR_MIN, FLOOR_MAX = 0, 100
YEAR_MIN = 1500
YEAR_MAX_AHEAD = 5  # a planned build may be listed a few years before it is finished

# Rough box around Lithuania, the same numbers as scrapers' spiders/listings/fields.py
# (a scraper test keeps them in step). A point outside it is a bad value, not a location.
LT_LAT = (53.8, 56.6)
LT_LON = (20.9, 26.9)

# Photos kept per ad, and the longest photo URL stored (ListingPhotoHash.url holds 1000).
MAX_PHOTOS = 40
MAX_PHOTO_URL_LENGTH = 1000

DEFAULT_CURRENCY = "EUR"
_TWO_PLACES = Decimal("0.01")

# Query parameters that only say where a click came from. Dropped from source URLs; every
# other parameter is kept exactly as written.
TRACKING_PARAMS = frozenset(
    {
        "fbclid",
        "gclid",
        "dclid",
        "gbraid",
        "wbraid",
        "msclkid",
        "yclid",
        "igshid",
        "mc_cid",
        "mc_eid",
        "_ga",
        "_gl",
        "ref_src",
    }
)
TRACKING_PREFIXES = ("utm_",)

# The numeric id in a listing path ("...-1234567.html"): the rule the pipeline always used.
_PATH_ID = re.compile(r"-(\d+)\.html")
_SOURCE_ID_MAX = 64  # Listing.source_id is CharField(max_length=64)


# =============================================================================================
# Numbers
# =============================================================================================

Ambiguous = Literal["thousands", "decimal"]

# A number as portals print it: digits with dots, commas and single spaces between digit
# groups ("1 250 000", "125,000.50", "0,25"). A space only counts when a digit follows.
_NUMBER_TOKEN = re.compile(r"\d(?:[\d.,]|\s(?=\d))*")
_GROUPS_TAIL = re.compile(r"^\d{3}(?:[.,]\d+)?$")


def _quantize(value: Decimal) -> Decimal | None:
    """Two decimal places, or None for NaN, infinity and numbers too long to hold that way
    (more than the 28 digits Decimal works with by default)."""
    if not value.is_finite():
        return None
    try:
        return value.quantize(_TWO_PLACES, rounding=ROUND_HALF_UP)
    except InvalidOperation:
        return None


def _join_space_groups(token: str) -> str:
    """Join thousands groups: "1 250 000" -> "1250000". Space-separated parts that are not
    thousands groups are not one number ("95000 2" is 95000 followed by something else), so
    only the first is kept."""
    parts = token.split()
    if len(parts) == 1:
        return parts[0]
    head, tail = parts[0], parts[1:]
    valid = (
        re.fullmatch(r"\d{1,3}", head) is not None
        and all(re.fullmatch(r"\d{3}", part) for part in tail[:-1])
        and _GROUPS_TAIL.match(tail[-1]) is not None
    )
    return "".join(parts) if valid else head


def _valid_thousands(groups: list[str]) -> bool:
    """Digit groups split on a thousands separator: 1-3 digits, then exactly 3 each."""
    return (
        1 <= len(groups[0]) <= 3
        and groups[0].isdigit()
        and all(len(g) == 3 and g.isdigit() for g in groups[1:])
    )


def _resolve_separators(text: str, ambiguous: Ambiguous) -> Decimal | None:
    """Tell thousands and decimal separators apart by position and group length.

    Both "." and "," present: the last one is the decimal point ("125,000.50",
    "1.250.000,50"). One kind used twice or more: thousands ("1.250.000"). One separator
    once: 1-2 digits after it is a decimal ("66,39"); exactly 3 digits after a 1-3 digit
    head is `ambiguous` ("125.000" is a price of 125000, "1,250 ha" is 1.25 ha); a head of
    "0" is always a decimal."""
    dots, commas = text.count("."), text.count(",")
    if dots and commas:
        decimal_sep = "." if text.rfind(".") > text.rfind(",") else ","
        thousands_sep = "," if decimal_sep == "." else "."
        if text.count(decimal_sep) > 1:
            return None
        whole, frac = text.split(decimal_sep)
        groups = whole.split(thousands_sep)
        if not _valid_thousands(groups):
            return None
        return Decimal(f"{''.join(groups)}.{frac or '0'}")
    if dots or commas:
        sep = "." if dots else ","
        parts = text.split(sep)
        if len(parts) > 2:
            return Decimal("".join(parts)) if _valid_thousands(parts) else None
        whole, frac = parts
        if not frac:
            return Decimal(whole)
        thousands = ambiguous == "thousands" and len(frac) == 3 and whole != "0" and len(whole) <= 3
        return Decimal(whole + frac) if thousands else Decimal(f"{whole}.{frac}")
    return Decimal(text)


def parse_number(value: object, *, ambiguous: Ambiguous = "thousands") -> Decimal | None:
    """The first number in `value` as a Decimal (2 places), or None.

    Ints, floats and Decimals pass through (bools, NaN and infinity do not). Strings may
    carry units, currency signs, words and non-breaking or thin spaces: "209 000 €",
    "nuo 95 000 €", "66,39 m²". A minus sign right before the number makes it negative.
    `ambiguous` decides "1.250"-style values, see _resolve_separators."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, Decimal)):
        return _quantize(Decimal(value))
    if isinstance(value, float):
        if not math.isfinite(value):
            return None
        return _quantize(Decimal(repr(value)))
    if not isinstance(value, str):
        return None
    text = fold(value)  # NFKD also turns non-breaking and thin spaces into plain ones
    match = _NUMBER_TOKEN.search(text)
    if not match:
        return None
    token = _join_space_groups(match.group().rstrip(".,"))
    try:
        number = _resolve_separators(token.rstrip(".,"), ambiguous)
    except InvalidOperation:
        return None
    if number is None:
        return None
    before = text[: match.start()].rstrip()
    if before.endswith(("-", "−")) and not before[:-1].rstrip()[-1:].isdigit():
        number = -number
    return _quantize(number)


def _bounded(value: Decimal | None, low: Decimal, high: Decimal) -> Decimal | None:
    if value is None or not low <= value <= high:
        return None
    return value


def parse_price(value: object) -> Decimal | None:
    """A price in currency units, or None for "sutartinė" (negotiable), blanks, zero,
    negatives and anything outside PRICE_MIN_EUR..PRICE_MAX_EUR.

    "1.250.000" -> 1250000, "125,000.50" -> 125000.50, "125 000,50" -> 125000.50."""
    if isinstance(value, str) and "sutart" in fold(value):
        return None
    return _bounded(parse_number(value), PRICE_MIN_EUR, PRICE_MAX_EUR)


def parse_area_sqm(value: object) -> Decimal | None:
    """A floor area in m²: "66,39 m²" -> 66.39, "1 500 kv. m" -> 1500."""
    return _bounded(parse_number(value), AREA_MIN_SQM, AREA_MAX_SQM)


# Plot units, matched on folded text (where "m²" has become "m2"). The unit written right
# after the number wins ("12 a (0,12 ha)" is 12 a); otherwise a unit anywhere in the text.
_HECTARES = r"ha\b|hektar"
_SQUARE_METRES = r"m\s?2\b|kv\.?\s?m\b|kvm\b|sq\.?\s?m\b|sqm\b"
_ARES = r"a\b|ar(?:ai|as|u|o|ams|es?)?\b"
_UNIT_AFTER_NUMBER = re.compile(
    rf"\s*(?:(?P<ha>{_HECTARES})|(?P<m2>{_SQUARE_METRES})|(?P<a>{_ARES}))"
)
_UNIT_ANYWHERE = re.compile(rf"\b(?:(?P<ha>{_HECTARES})|(?P<m2>{_SQUARE_METRES}))")
PlotUnit = Literal["a", "ha", "m2"]
_UNIT_ALIASES: dict[str, PlotUnit] = {
    "a": "a",
    "ar": "a",
    "are": "a",
    "ares": "a",
    "aru": "a",
    "arai": "a",
    "ha": "ha",
    "hektarai": "ha",
    "m2": "m2",
    "sqm": "m2",
    "kv. m": "m2",
    "kv.m": "m2",
}


def _plot_unit(value: object, unit: str | None) -> PlotUnit:
    if isinstance(value, str):
        text = fold(value)
        number = _NUMBER_TOKEN.search(text)
        found = _UNIT_AFTER_NUMBER.match(text, number.end()) if number else None
        found = found or _UNIT_ANYWHERE.search(text)
        if found:
            return next(name for name in ("ha", "m2", "a") if found.group(name))
    if unit:
        known = _UNIT_ALIASES.get(fold(unit))
        if known is None:
            raise ValueError(f"Unknown plot unit: {unit!r}")
        return known
    return "a"


def parse_plot_ares(value: object, unit: str | None = None) -> Decimal | None:
    """A plot size in ares (1 a = 100 m², 1 ha = 100 a).

    A bare number is in `unit` (ares when None). A string's own unit wins: "12 a", "15 arų",
    "0,25 ha" (25 a), "1500 m²" or "1500 kv. m" (15 a). Hectares and ares read "1,250" as
    1.25; square metres read it as 1250."""
    plot_unit = _plot_unit(value, unit)
    number = parse_number(value, ambiguous="thousands" if plot_unit == "m2" else "decimal")
    if number is None:
        return None
    if plot_unit == "ha":
        number *= 100
    elif plot_unit == "m2":
        number /= 100
    return _bounded(_quantize(number), PLOT_MIN_ARES, PLOT_MAX_ARES)


def _whole(value: object, low: int, high: int) -> int | None:
    """A whole number inside low..high. "3 kamb." -> 3; 3.0 -> 3; 3.5 -> None."""
    if isinstance(value, str):
        match = re.search(r"\d+", fold(value))
        if not match:
            return None
        number = int(match.group())
    else:
        parsed = parse_number(value)
        if parsed is None or parsed != parsed.to_integral_value():
            return None
        number = int(parsed)
    return number if low <= number <= high else None


def parse_rooms(value: object) -> int | None:
    """Rooms: "3 kamb." -> 3, "4" -> 4, 0 or 80 -> None."""
    return _whole(value, ROOMS_MIN, ROOMS_MAX)


def parse_floor(value: object) -> int | None:
    """A floor number or floor count: "2 aukštas" -> 2."""
    return _whole(value, FLOOR_MIN, FLOOR_MAX)


def parse_year(value: object) -> int | None:
    """A build year: "1982, 2024 renovuotas" -> 1982 (the first year written), 2024 -> 2024.
    Years before YEAR_MIN or more than YEAR_MAX_AHEAD years ahead are None."""
    latest = date.today().year + YEAR_MAX_AHEAD
    if isinstance(value, str):
        match = re.search(r"(?<!\d)(\d{4})(?!\d)", value)
        return _whole(match.group(1), YEAR_MIN, latest) if match else None
    return _whole(value, YEAR_MIN, latest)


# =============================================================================================
# Categories
# =============================================================================================

_CURRENCIES = {
    "eur": "EUR",
    "euro": "EUR",
    "eurai": "EUR",
    "euru": "EUR",
    "€": "EUR",
    "usd": "USD",
    "$": "USD",
    "gbp": "GBP",
    "£": "GBP",
    "pln": "PLN",
}


def normalize_currency(value: object) -> str | None:
    """An ISO code: "€", "eur", "EUR" -> "EUR". Blank -> DEFAULT_CURRENCY (every portal in
    scope prices in euro). Something else that is not a currency -> None, so the caller can
    count it instead of storing it."""
    text = fold(value).strip(" .")
    if not text:
        return DEFAULT_CURRENCY
    if text in _CURRENCIES:
        return _CURRENCIES[text]
    if re.fullmatch(r"[a-z]{3}", text):
        return text.upper()
    return None


# (property type, pattern) on folded words. When several match, the one whose match starts
# first wins ("namas su sklypu" is a house, "sklypas su namu" a plot); at the same position
# the earlier entry wins, so "namo dalis" and "sodo namas" beat plain "namas".
_PROPERTY_TYPE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("part_of_house", re.compile(r"\bnamo dal(?:is|ies|i)\b|\bdalis namo\b|\bpart of house\b")),
    (
        "cottage",
        re.compile(r"\bsodo nam|\bsodyb|\bsodas\b|\bsodai\b|\bvienkiem|\bcottage|\bfarmstead"),
    ),
    ("plot", re.compile(r"\bsklyp|\bzemes?\b|\bplots?\b|\bland\b")),
    ("flat", re.compile(r"\bbut(?:as|ai|o|u|ui)\b|\bflats?\b|\bapartament|\bapartment")),
    (
        "commercial",
        re.compile(
            r"\bpatalp|\bkomercin|\bcommercial\b|\bbiur(?:as|ai|o|u)\b|\bsandel|\boffices?\b"
        ),
    ),
    (
        "house",
        re.compile(
            r"\bnam(?:as|ai|o|u|ui|e)\b|\bhouses?\b|\bkotedz|\bsublokuot|\bdvibut"
            r"|\bgyvenamasis\b|\bgyvenamieji\b"
        ),
    ),
)


def normalize_property_type(value: object) -> str | None:
    """A Listing.PropertyType value from a type label in Lithuanian or English: "namas",
    "Kotedžas" -> "house"; "butas" -> "flat"; "sklypas" -> "plot"; "sodyba", "sodo namas" ->
    "cottage"; "namo dalis" -> "part_of_house"; "patalpos" -> "commercial". The values
    themselves pass through. Anything else -> None."""
    raw = str(value or "").strip().lower()
    if raw in PROPERTY_TYPES:
        return raw
    text = " ".join(words(value))
    if not text:
        return None
    best: tuple[int, int, str] | None = None
    for priority, (kind, pattern) in enumerate(_PROPERTY_TYPE_PATTERNS):
        match = pattern.search(text)
        if match and (best is None or (match.start(), priority) < best[:2]):
            best = (match.start(), priority, kind)
    return best[2] if best else None


_SALE_WORDS = re.compile(r"\b(?:sale|for sale|pardav|parduod|parduoda)")
_RENT_WORDS = re.compile(r"\b(?:rent|for rent|nuom|isnuomo)")


def normalize_listing_type(value: object) -> str | None:
    """A Listing.ListingType, "sale" or "rent", from "pardavimas", "parduodamas", "nuoma",
    "nuomojamas", "for rent", ...; anything else -> None."""
    text = " ".join(words(value))
    if not text:
        return None
    if _RENT_WORDS.search(text):
        return "rent"
    if _SALE_WORDS.search(text):
        return "sale"
    return None


# =============================================================================================
# Land purpose, utilities, reservation (read from the shared raw_data keys)
# =============================================================================================
#
# The spiders put a plot's facts into raw_data under keys shared by every source
# (scrapers' spiders/listings/plots.py): `land_purpose` (the purpose as the page states it),
# `features` (the page's structured feature list) and `utilities` (the entries of it that name
# a utility). AvailabilityPipeline adds `availability: "reserved"`. Only these structured keys
# are read: a purpose or a utility is never guessed from the free-text description.

# Listing.LandPurpose and Listing.Utility values (a backend test keeps them in step).
LAND_PURPOSES = ("house_plot", "agricultural", "forest", "recreational", "commercial", "other")
UTILITIES = ("electricity", "water", "sewage", "gas", "paved_road")
RESERVED = "reserved"  # raw_data["availability"] of an ad the portal shows reserved

# (purpose, pattern) on folded words. The match that starts first wins ("namų valda + žemės ūkio"
# is a house plot); at one position the earlier entry wins. A purpose these do not name is
# "other". Multi-storey residential land ("daugiaaukštės gyvenamosios") is not a house plot: it
# is caught as "other" before "gyvenam" can match a word later.
_LAND_PURPOSE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("other", re.compile(r"\bdaugiaaukst")),
    (
        "house_plot",
        re.compile(r"\bnam(?:u|o) vald|\bnam(?:u|o) statyb|\bgyvenam|\bvienbuc|\bdvibuc|\bkotedz"),
    ),
    (
        "agricultural",
        re.compile(r"\bzemes uki|\bukinink|\bsod(?:u|o|ai|as)\b|\bsodinink"),
    ),
    ("forest", re.compile(r"\bmisk")),
    ("recreational", re.compile(r"\brekreac|\bpoilsio\b")),
    ("commercial", re.compile(r"\bkomercin")),
)


def normalize_land_purpose(value: object) -> str:
    """A Listing.LandPurpose value from the purpose a page states: "Namų valda", "Namų valdos",
    "Namo statybai", "Mažaaukščių gyvenamųjų namų statybos" -> "house_plot"; "žemės ūkio
    paskirties", "sodų bendrijų" -> "agricultural"; "Miškų ūkio" -> "forest"; "Rekreacinė" ->
    "recreational"; "Komercinė" -> "commercial". A stated purpose none of these name ("Kita",
    "daugiaaukštės gyvenamosios paskirties") -> "other". Blank or not a text -> "" (unknown).
    Case and diacritics do not matter; the codes themselves pass through."""
    if not isinstance(value, str):
        return ""
    raw = value.strip().lower()
    if raw in LAND_PURPOSES:
        return raw
    text = " ".join(words(value))
    if not text:
        return ""
    best: tuple[int, int, str] | None = None
    for priority, (purpose, pattern) in enumerate(_LAND_PURPOSE_PATTERNS):
        match = pattern.search(text)
        if match and (best is None or (match.start(), priority) < best[:2]):
            best = (match.start(), priority, purpose)
    return best[2] if best else "other"


# An entry with one of these words says the utility is missing or only possible ("Vanduo:
# nėra", "Elektra: galima prisijungti"): it names no utility.
_NOT_THERE = frozenset(
    {"nera", "be", "nebus", "neprivesta", "neprivestas", "galima", "galimybe", "galimybes"}
)
# "vandens ..." names a water supply only with one of these after it ("vandens tiekimas",
# "vandens įvadas"), not "vandens telkinys" (a lake nearby).
_WATER_AFTER_VANDENS = ("tiek", "ivad", "pajung", "prived", "sistem")


def _entry_utilities(entry: str) -> set[str]:
    """The Listing.Utility codes one structured feature entry names."""
    tokens = words(entry)
    if not tokens or _NOT_THERE.intersection(tokens):
        return set()
    found: set[str] = set()
    for i, token in enumerate(tokens):
        after = tokens[i + 1] if i + 1 < len(tokens) else ""
        before = tokens[i - 1] if i else ""
        if token.startswith("elektr"):
            found.add("electricity")
        if (
            token == "vanduo"
            or token.startswith("vandentiek")
            or (token == "vandens" and after.startswith(_WATER_AFTER_VANDENS))
        ):
            found.add("water")
        # "lietaus nuotekos" is storm drainage, not a sewer.
        if token.startswith("kanaliz") or (token.startswith("nuotek") and before != "lietaus"):
            found.add("sewage")
        if token in ("dujos", "duju") or token.startswith(("dujotiek", "dujin")):
            found.add("gas")
        if token.startswith("asfalt"):
            found.add("paved_road")
    return found


def normalize_utilities(value: object) -> list[str]:
    """The Listing.Utility codes a structured feature list names, each once, in UTILITIES
    order: ["Elektra", "Vanduo: Miesto", "Asfaltuotas privažiavimas", "Tvora"] ->
    ["electricity", "water", "paved_road"]. Entries that name no utility ("Tvora",
    "Geodeziniai matavimai") or say it is missing ("Vanduo: nėra") are left out. A text is split
    on commas and semicolons ("Elektra, Vanduo"); anything else that is not a list -> []."""
    if isinstance(value, str):
        entries: list[object] = re.split(r"[,;]", value)
    elif isinstance(value, list | tuple):
        entries = list(value)
    else:
        return []
    found: set[str] = set()
    for entry in entries:
        if isinstance(entry, str):
            found |= _entry_utilities(entry)
    return [code for code in UTILITIES if code in found]


def _raw(raw_data: object) -> dict:
    return raw_data if isinstance(raw_data, dict) else {}


def land_purpose_from_raw(raw_data: object) -> str:
    """Listing.land_purpose for an ad whose raw_data is `raw_data` ("" when it states none)."""
    return normalize_land_purpose(_raw(raw_data).get("land_purpose"))


def has_structured_features(raw_data: object) -> bool:
    """Whether the ad's page had a structured feature field (so [] utilities means "none
    named", not "never read")."""
    raw = _raw(raw_data)
    return "features" in raw or "utilities" in raw


def utilities_from_raw(raw_data: object) -> list[str]:
    """Listing.utilities for an ad whose raw_data is `raw_data`: from the whole structured
    `features` list (it also names a paved road, which the spiders' `utilities` subset leaves
    out), else from `utilities`; [] when the page had neither."""
    raw = _raw(raw_data)
    if "features" in raw:
        return normalize_utilities(raw["features"])
    return normalize_utilities(raw.get("utilities"))


def reserved_from_raw(raw_data: object) -> bool:
    """Whether AvailabilityPipeline recorded the ad as reserved in `raw_data`."""
    return _raw(raw_data).get("availability") == RESERVED


# =============================================================================================
# URLs, photos, ids
# =============================================================================================


def is_http_url(url: object) -> bool:
    """An absolute http(s) URL with a host."""
    if not isinstance(url, str):
        return False
    parts = urlsplit(url.strip())
    return parts.scheme in ("http", "https") and bool(parts.netloc)


def photo_url(url: object, base_url: str | None = None) -> str | None:
    """One photo URL made absolute against `base_url` ("//cdn/x.jpg" gets https), or None
    when it is not an http(s) URL or is longer than MAX_PHOTO_URL_LENGTH."""
    if not isinstance(url, str) or not url.strip():
        return None
    candidate = url.strip()
    if base_url:
        candidate = urljoin(base_url, candidate)
    elif candidate.startswith("//"):
        candidate = "https:" + candidate
    if not is_http_url(candidate) or len(candidate) > MAX_PHOTO_URL_LENGTH:
        return None
    return candidate


def clean_photos(urls: object, base_url: str | None = None) -> list[str]:
    """Absolute http(s) photo URLs in the portal's order, duplicates dropped, at most
    MAX_PHOTOS. A single string counts as a list of one."""
    if urls is None:
        return []
    if isinstance(urls, str):
        urls = [urls]
    if not isinstance(urls, Iterable):
        return []
    kept: list[str] = []
    seen: set[str] = set()
    for raw in urls:
        url = photo_url(raw, base_url)
        if url is None or url in seen:
            continue
        seen.add(url)
        kept.append(url)
        if len(kept) == MAX_PHOTOS:
            break
    return kept


def _is_tracking(param: str) -> bool:
    key = unquote(param.split("=", 1)[0]).strip().lower()
    return key in TRACKING_PARAMS or key.startswith(TRACKING_PREFIXES)


def canonical_url(url: str) -> str:
    """`url` without its fragment and without tracking parameters (utm_*, fbclid, ...).
    Nothing else changes: other parameters keep their order and encoding, the host its case."""
    parts = urlsplit(str(url).strip())
    kept = [p for p in parts.query.split("&") if p and not _is_tracking(p)]
    return urlunsplit(parts._replace(query="&".join(kept), fragment=""))


# The length of Listing.source_url (apps/listings/models.py; a test holds the two equal).
SOURCE_URL_MAX = 500


def stored_source_url(url: str) -> str:
    """The form an ad's address is stored in as Listing.source_url: canonical_url, cut to the
    column. A link found on a page is compared with stored ones in this form."""
    return canonical_url(url)[:SOURCE_URL_MAX]


def _path_digest(url: str) -> str:
    return hashlib.md5(urlsplit(canonical_url(url)).path.encode()).hexdigest()[:16]


def stable_source_id(source: str, url: str, given: object = None) -> str:
    """The id that makes two sightings of an ad one row (Listing is unique on source +
    source_id).

    1. The id the spider read off the page, when it gave one.
    2. Else the number in a "...-1234567.html" path (the pipeline's rule since the start).
    3. Else a digest of the URL path alone: a changed tracking parameter, query or fragment
       does not make a second row for the same ad (bug B4).

    `source` is part of the contract (ids are only unique within a source) but not of the
    value, so ids already stored stay valid."""
    if given is not None:
        text = str(given).strip()
        if text and text.lower() != "none":
            return text[:_SOURCE_ID_MAX]
    path = urlsplit(canonical_url(url)).path
    match = _PATH_ID.search(path)
    if match:
        return match.group(1)
    return _path_digest(url)


def legacy_source_id(url: str) -> str:
    """The id the pipeline gave an id-less ad before stable_source_id: a digest of the whole
    URL. The store uses it to find such a row once and move it to its stable id."""
    return hashlib.md5(str(url).encode()).hexdigest()[:16]


# =============================================================================================
# Coordinates
# =============================================================================================


def lt_coordinates(lat: object, lon: object) -> tuple[float, float] | None:
    """(lat, lon) as floats when both are numbers inside the Lithuania box, else None."""
    try:
        la, lo = float(lat), float(lon)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    if LT_LAT[0] <= la <= LT_LAT[1] and LT_LON[0] <= lo <= LT_LON[1]:
        return la, lo
    return None


# =============================================================================================
# Address key
# =============================================================================================

# Folded words that carry no place identity.
_MUNICIPALITY_WORDS = frozenset(
    {
        "r",
        "raj",
        "rajonas",
        "rajono",
        "sav",
        "savivaldybe",
        "apskr",
        "apskritis",
        "sen",
        "seniunija",
        "mikrorajonas",
        "mkr",
    }
)
_COUNTRY_WORDS = frozenset({"lietuva", "lithuania"})
# A settlement-type word after the name: the name is then in the genitive ("Padvarių k.").
_SETTLEMENT_MARKERS = frozenset(
    {"k", "kaimas", "km", "m", "miestas", "mstl", "miestelis", "vs", "viensedis", "gyv"}
)
_STREET_MARKERS = frozenset(
    {
        "g",
        "gatve",
        "pr",
        "prospektas",
        "al",
        "aleja",
        "pl",
        "plentas",
        "skg",
        "skersgatvis",
        "kel",
        "kelias",
        "tak",
        "takas",
        "a",
        "aikste",
    }
)
_HOUSE_NUMBER = re.compile(r"^\d+[a-z]?$")

# Locative (where) -> nominative, on folded words, longest first. The same endings as
# scrapers' lt_address.LOCATIVE_ENDINGS, with "ojoje" (Šventojoje) added and one answer per
# ending: "yje" -> "is" (Kretingsodyje -> Kretingsodis; Panevėžyje would come out wrong).
_LOCATIVE = (
    ("ojoje", "oji"),
    ("iuose", "iai"),
    ("uose", "ai"),
    ("iose", "ios"),
    ("ese", "es"),
    ("ose", "os"),
    ("yse", "ys"),
    ("oje", "a"),
    ("eje", "e"),
    ("yje", "is"),
    ("uje", "us"),
)
# Genitive -> nominative, only applied before a settlement marker ("Padvarių k." ->
# padvariai, "Kretingos m." -> kretinga, "Jokūbavo k." -> jokubavas).
_GENITIVE = (
    ("osios", "oji"),
    ("iu", "iai"),
    ("u", "ai"),
    ("os", "a"),
    ("es", "e"),
    ("io", "is"),
    ("o", "as"),
)
_MIN_STEM = 3
ADDRESS_KEY_MAX = 200  # Listing.address_key is CharField(max_length=200)
_KEY_SHAPE = re.compile(r"^[a-z0-9 ]*\|[a-z0-9 ]*\|[a-z0-9]*$")


def _replace_ending(word: str, endings: tuple[tuple[str, str], ...]) -> str:
    for ending, replacement in endings:
        if word.endswith(ending) and len(word) - len(ending) >= _MIN_STEM:
            return word[: -len(ending)] + replacement
    return word


def _settlement(tokens: list[str]) -> str:
    """A settlement name in the nominative from the words of one address part."""
    genitive = any(t in _SETTLEMENT_MARKERS for t in tokens)
    names = [t for t in tokens if t not in _SETTLEMENT_MARKERS and not t.isdigit()]
    endings = _GENITIVE if genitive else _LOCATIVE
    return " ".join(_replace_ending(word, endings) for word in names)


def _street(tokens: list[str]) -> tuple[str, str]:
    """(street name, house number) from the words of one street part: "S. Daukanto g. 12-3"
    -> ("daukanto", "12"). Initials are dropped so "J. Basanavičiaus" and "Basanavičiaus"
    agree; a flat number after the house number is dropped."""
    marker = next((i for i, t in enumerate(tokens) if t in _STREET_MARKERS and i > 0), None)
    name_part = tokens[:marker] if marker is not None else tokens
    after = tokens[marker + 1 :] if marker is not None else tokens
    name = " ".join(t for t in name_part if not t.isdigit() and not _is_initial(t))
    number = next((t for t in after if _HOUSE_NUMBER.match(t)), "")
    return name, number


def _is_initial(token: str) -> bool:
    return len(token) == 1 and token.isalpha()


def _is_street(tokens: list[str]) -> bool:
    if any(t in _STREET_MARKERS for t in tokens[1:]):
        return True
    # "Vilniaus 12": words, then a house number, and no settlement marker.
    return (
        len(tokens) >= 2
        and _HOUSE_NUMBER.match(tokens[-1]) is not None
        and not tokens[0].isdigit()
        and not any(t in _SETTLEMENT_MARKERS for t in tokens)
    )


PartKind = Literal["skip", "street", "place"]


def _address_parts(address: object) -> Iterator[tuple[PartKind, list[str], str]]:
    """Each comma part of an address as (kind, folded words, original text). "skip" is a
    blank, municipality, eldership, district or country part ("Kretingos r. sav."), "street"
    a part with a street marker or "name number", "place" the rest: a settlement name.
    address_key and settlement_name both read the address through this one split."""
    for part in str(address or "").split(","):
        tokens = words(part)
        if not tokens or any(t in _MUNICIPALITY_WORDS or t in _COUNTRY_WORDS for t in tokens):
            yield "skip", tokens, part
        elif _is_street(tokens):
            yield "street", tokens, part
        else:
            yield "place", tokens, part


def address_key(address: object, city: object = "") -> str:
    """What two portals would agree on for one address: "settlement|street|number".

    Text is folded (textnorm.fold: lower case, no diacritics). Municipality, eldership,
    district and country parts are dropped ("Kretingos r. sav.", "Kretingos sen.",
    "Lietuva"), as are street and settlement markers ("g.", "gatvė", "pr.", "al.", "k.",
    "kaimas", "m."). Locative settlement names become nominative ("Kretingoje" ->
    "kretinga", "Padvariuose" -> "padvariai"), and so do genitive ones before a marker
    ("Padvarių k." -> "padvariai").

    The settlement is `city` when the address names it too, else the first settlement the
    address names, else `city`. The street is the part with a street marker (or "name
    number"); the house number is its first number, without a flat number or a letter
    written apart. Unknown parts are blank: "kretinga||". A key passed back in comes out
    unchanged."""
    address_text = fold(address)
    if not fold(city) and _KEY_SHAPE.match(address_text):
        return address_text

    settlements: list[str] = []
    street, number = "", ""
    for kind, tokens, _ in _address_parts(address):
        if kind == "skip":
            continue
        if kind == "street":
            if not street:
                street, number = _street(tokens)
            continue
        name = _settlement(tokens)
        if name:
            settlements.append(name)
        if not number:
            number = next((t for t in tokens if t.isdigit()), "")

    city_tokens = words(city)
    city_name = (
        ""
        if any(t in _MUNICIPALITY_WORDS or t in _COUNTRY_WORDS for t in city_tokens)
        else _settlement(city_tokens)
    )
    if city_name and city_name in settlements:
        settlement = city_name
    elif settlements:
        settlement = settlements[0]
    else:
        settlement = city_name
    return f"{settlement}|{street}|{number}"[:ADDRESS_KEY_MAX]


# =============================================================================================
# City from the address
# =============================================================================================

# Settlements of the search area (Kretinga district and its neighbours, the CITY_FALLBACK
# keys of the scrapers' GeocodePipeline, the places in the real scans) and the towns a portal
# may name with a district after them. An exact answer for any inflection of these names,
# with or without diacritics. Add a place here only when its nominative is known for certain.
_TOWNS = (
    "Alytus",
    "Biržai",
    "Gargždai",
    "Jonava",
    "Kaunas",
    "Kėdainiai",
    "Klaipėda",
    "Kretinga",
    "Marijampolė",
    "Mažeikiai",
    "Neringa",
    "Palanga",
    "Panevėžys",
    "Plungė",
    "Radviliškis",
    "Raseiniai",
    "Salantai",
    "Skuodas",
    "Šiauliai",
    "Šilutė",
    "Tauragė",
    "Telšiai",
    "Ukmergė",
    "Utena",
    "Vilnius",
    "Visaginas",
)
_VILLAGES = (
    "Bruzdeilynas",
    "Būbeliai",
    "Darbėnai",
    "Daubėnai",
    "Drumulis",
    "Dupulčiai",
    "Girkaliai",
    "Grūšlaukė",
    "Jakubavai",
    "Jokūbavas",
    "Kartena",
    "Kiauleikiai",
    "Klibiai",
    "Klonaičiai",
    "Kluonaliai",
    "Kretingalė",
    "Kretingsodis",
    "Kūlupėnai",
    "Kumponai",
    "Kurmaičiai",
    "Kveciai",
    "Laukžemė",
    "Lazdininkai",
    "Nida",
    "Padvariai",
    "Parąžė",
    "Pryšmančiai",
    "Raguviškiai",
    "Rubuliai",
    "Rūdaičiai",
    "Sausdravai",
    "Stančiai",
    "Šventoji",
    "Užpelkiai",
    "Vydmantai",
    "Žibininkai",
    "Žutautai",
)
SETTLEMENTS: dict[str, str] = {fold(name): name for name in (*_TOWNS, *_VILLAGES)}
_TOWN_KEYS = frozenset(fold(name) for name in _TOWNS)

# A settlement word in the locative after a genitive name: "Jokūbavo miestelyje".
_LOCATIVE_MARKERS = frozenset({"kaime", "miestelyje", "mieste", "viensedyje"})
_MUNICIPALITY_AFTER_M = frozenset({"sav", "savivaldybe"})  # "Kretingos m. sav."

# Endings with exactly one nominative, applied to the lower-case original (diacritics kept),
# longest first. Genitive before a settlement marker; "-o" -> "-as" (Jokūbavo) is applied
# apart, only when not "-io" (which can be "-is", "-ys" or "-ias"). Left out on purpose:
# "-ų" (-ai or -os) and "-ių" (-iai, -ės, -ys, -ios).
_GENITIVE_RULES = (("osios", "oji"), ("os", "a"), ("ės", "ė"), ("aus", "us"))
# Locative, no marker: "Stančiuose" -> "Stančiai". Left out: "-yje" (-is or -ys).
_LOCATIVE_RULES = (
    ("ojoje", "oji"),
    ("iuose", "iai"),
    ("uose", "ai"),
    ("iose", "ios"),
    ("ėse", "ės"),
    ("ose", "os"),
    ("yse", "ys"),
    ("oje", "a"),
    ("ėje", "ė"),
    ("uje", "us"),
)
# Every folded nominative a folded locative ending may come from (for the table lookup).
_LOCATIVE_SOURCES = (
    ("ojoje", ("oji",)),
    ("iuose", ("iai",)),
    ("uose", ("ai",)),
    ("iose", ("ios",)),
    ("ese", ("es",)),
    ("ose", ("os",)),
    ("yse", ("ys",)),
    ("oje", ("a",)),
    ("eje", ("e",)),
    ("yje", ("is", "ys")),
    ("uje", ("us",)),
)
_RAW_WORD = re.compile(r"[^\W_]+")

Pair = tuple[str, str]  # (folded word, the word as written)


@dataclass(frozen=True)
class _Place:
    name: str | None  # display nominative, or None when the words do not say it for sure
    marked: bool  # written with a settlement marker ("k.", "m.", ...): a place of its own


def _unpalatalised(stem: str) -> tuple[str, ...]:
    """A folded stem and the one it may come from: "kretingsodz" (Kretingsodžio) may be
    "-dis", "dupulc" may be "-tis"."""
    if stem.endswith("dz"):
        return stem, stem[:-2] + "d"
    if stem.endswith("c"):
        return stem, stem[:-1] + "t"
    return (stem,)


def _genitive_sources(word: str) -> set[str]:
    """Every folded nominative a folded genitive may come from, the word itself included."""
    found = {word}
    if word.endswith("osios"):
        found.add(word[:-5] + "oji")
    if word.endswith("aus"):
        found.add(word[:-3] + "us")
    if word.endswith("os"):
        found.add(word[:-2] + "a")
    if word.endswith("es"):
        found.add(word[:-2] + "e")
    if word.endswith("io"):
        for stem in _unpalatalised(word[:-2]):
            found.update({stem + "is", stem + "ys", stem + "ias"})
    elif word.endswith("o"):
        found.add(word[:-1] + "as")
    if word.endswith("u"):
        stem = word[:-1]
        found.update({stem + "ai", stem + "os"})
        if stem.endswith("i"):
            for base in _unpalatalised(stem[:-1]):
                found.update({base + "es", base + "ys"})
    return found


def _locative_sources(word: str) -> set[str]:
    found = {word}
    for ending, nominatives in _LOCATIVE_SOURCES:
        if word.endswith(ending):
            found.update(word[: -len(ending)] + n for n in nominatives)
            break
    return found


def _from_table(candidates: set[str]) -> str | None:
    hits = {SETTLEMENTS[c] for c in candidates if c in SETTLEMENTS}
    return hits.pop() if len(hits) == 1 else None


def _by_rule(raw: str, rules: tuple[tuple[str, str], ...]) -> str | None:
    word = raw.lower()
    for ending, replacement in rules:
        if word.endswith(ending) and len(word) - len(ending) >= _MIN_STEM:
            name = word[: -len(ending)] + replacement
            return name[:1].upper() + name[1:]
    return None


def _genitive_name(folded: str, raw: str) -> str | None:
    """A name written before a settlement marker: "Žibininkų" -> "Žibininkai" (table),
    "Laukžemės" -> "Laukžemė" (rule), "Medomiškių" -> None (an "-ių" outside the table)."""
    known = _from_table(_genitive_sources(folded))
    if known:
        return known
    name = _by_rule(raw, _GENITIVE_RULES)
    lower = raw.lower()
    if name is None and lower.endswith("o") and not lower.endswith("io"):
        name = _by_rule(raw, (("o", "as"),))
    return name


def _bare_name(folded: str, raw: str) -> str | None:
    """A name with no marker: a locative ("Stančiuose" -> "Stančiai") or a nominative the
    table knows ("Kretinga"). A nominative outside the table is None: it may be a district
    or a category word ("Centras", "Namai")."""
    known = _from_table(_locative_sources(folded))
    if known:
        return known
    return _by_rule(raw, _LOCATIVE_RULES)


def _word_pairs(text: str) -> list[Pair]:
    """(folded, original) for each word of `text`, in the order words() gives them. When the
    two do not line up the original is the folded word: the table still answers, the rules
    then give no diacritics."""
    folded = words(text)
    pairs: list[Pair] = []
    for raw in _RAW_WORD.findall(text):
        parts = words(raw)
        pairs.extend((w, raw if len(parts) == 1 else w) for w in parts)
    if [w for w, _ in pairs] != folded:
        return [(w, w) for w in folded]
    return pairs


def _is_marker(pairs: list[Pair], i: int) -> bool:
    """A settlement marker at position i. "m." before "sav." is a city municipality, and an
    upper-case one-letter marker in text that is not all capitals is an initial ("Jono K.")."""
    folded, raw = pairs[i]
    if folded not in _SETTLEMENT_MARKERS and folded not in _LOCATIVE_MARKERS:
        return False
    following = pairs[i + 1][0] if i + 1 < len(pairs) else ""
    if folded == "m" and following in _MUNICIPALITY_AFTER_M:
        return False
    all_caps = all(r.isupper() or r.isdigit() for _, r in pairs)
    return not (len(raw) == 1 and raw.isupper() and not all_caps)


def _is_name(pair: Pair) -> bool:
    return not pair[0].isdigit() and not _is_initial(pair[0])


def _place_part(pairs: list[Pair]) -> list[_Place]:
    """The place(s) one settlement part names. "Žibininkų k." is one marked place; a part of
    bare words ("Vilniuje Kairėnuose") is one unmarked place per word."""
    markers = [i for i in range(len(pairs)) if _is_marker(pairs, i)]
    if not markers:
        return [_Place(_bare_name(*p), marked=False) for p in pairs if _is_name(p)]
    names = [i for i, p in enumerate(pairs) if i not in markers and _is_name(p)]
    # One word, written before its marker ("Padvarių k. 5"); anything else is not certain.
    if len(names) != 1 or names[0] > markers[0]:
        return [_Place(None, marked=True)]
    return [_Place(_genitive_name(*pairs[names[0]]), marked=True)]


def _places_without_commas(pairs: list[Pair], kind: PartKind) -> list[_Place]:
    """Places inside a part the key reads as a street or a municipality because a comma is
    missing: "Liepų g. Žibininkų k. Kretingos r. sav.". Only a one-word name right before its
    marker counts, and in a street part only one after the street marker."""
    places: list[_Place] = []
    pending: list[Pair] = []
    after_street = kind != "street"
    for i, pair in enumerate(pairs):
        folded = pair[0]
        following = pairs[i + 1][0] if i + 1 < len(pairs) else ""
        if (
            folded in _MUNICIPALITY_WORDS
            or folded in _COUNTRY_WORDS
            or (folded == "m" and following in _MUNICIPALITY_AFTER_M)
        ):
            pending = []
        elif _is_marker(pairs, i):
            names = [p for p in pending if _is_name(p)]
            if names and after_street:
                name = _genitive_name(*names[0]) if len(names) == 1 else None
                places.append(_Place(name, marked=True))
            pending = []
        elif folded in _STREET_MARKERS and pending:
            pending = []
            after_street = True
        else:
            pending.append(pair)
    if kind != "street" and any(_is_name(p) for p in pending):
        places.extend(_place_part(pending))
    return places


def _choose(places: list[_Place]) -> str:
    """The first place, when the others agree with it or are districts of a town ("Vilniuje
    Kairėnuose", "Klaipėda, Centras"). Two different places, or one not known for sure: ""."""
    if not places or places[0].name is None:
        return ""
    first = places[0].name
    for place in places[1:]:
        if place.name is not None and fold(place.name) == fold(first):
            continue
        if not place.marked and fold(first) in _TOWN_KEYS:
            continue
        return ""
    return first


def settlement_name(address: object) -> str:
    """The settlement an address names, in the nominative with diacritics, or "" when that is
    not certain: a wrong town is worse than none.

    "Liepų g., Žibininkų k., Kretingos r. sav." -> "Žibininkai"; "Kretingos m., Kretingos r.
    sav." -> "Kretinga"; "Kretingos r. sav., Stančiuose" -> "Stančiai". The municipality is
    not the city: "Kretingos r. sav." -> "". Names come from SETTLEMENTS first, then from
    endings with one possible nominative; "Medomiškių k." (an "-ių" the table does not hold)
    -> "". Two different settlements -> "", unless the first is a town and the others are
    its districts ("Vilniuje Kairėnuose" -> "Vilnius"). Parts are read with the same split
    as address_key (_address_parts)."""
    places: list[_Place] = []
    for kind, _, text in _address_parts(address):
        pairs = _word_pairs(text)
        if kind == "place":
            places.extend(_place_part(pairs))
        elif kind == "skip" or any(_is_marker(pairs, i) for i in range(len(pairs))):
            places.extend(_places_without_commas(pairs, kind))
    return _choose(places)


def listing_city(address: object, city: object) -> str:
    """The city to store: the source's own value, untouched, when it gave one; else the
    settlement the address names (settlement_name), which may be ""."""
    if isinstance(city, str) and city.strip():
        return city
    return settlement_name(address)
