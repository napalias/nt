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
from collections.abc import Iterable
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
    for part in str(address or "").split(","):
        tokens = words(part)
        if not tokens or any(t in _MUNICIPALITY_WORDS or t in _COUNTRY_WORDS for t in tokens):
            continue
        if _is_street(tokens):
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
