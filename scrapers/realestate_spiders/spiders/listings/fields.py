"""The one place listing spiders read numbers and plot sizes ("66,39 m²", "1,000 a", "0,25 ha").

Every listing spider reads its numbers here, so a fix to how "12 000 m²" is read reaches all of
them. They return clean numbers or None, so an item never carries a half-parsed string for the
pipeline to guess at.

Thousands and decimals. Lithuanian portals write thousands with a space (plain, no-break, thin
or narrow no-break: "209 000 €") or, on some sites, a comma ("129,000 €"), and decimals with a
comma ("66,39 m²") or a dot ("12.23 a"). A separator followed by one, two or four or more
digits ("21,68", "0.1223") can only be a decimal mark, and so can one after a leading "0".
Three digits after a single comma or dot ("1,000", "10.500") are ambiguous; the caller says
which mark is that site's decimal (`decimal_mark`), read from the site's own pages, and without
it the value is None rather than a size a thousand times wrong.
"""

from __future__ import annotations

import math
import re
from typing import Literal

BUILDING_TYPE_MAP = {
    "mūrinis": "brick",
    "blokinis": "block",
    "medinis": "wooden",
    "monolitinis": "monolithic",
    "rąstinis": "log",
    "karkasinis": "frame",
}

ENERGY_CLASS = re.compile(r"^[A-G]\+{0,2}$")
# "Laukžemės k.", "Kretingos m.", "Darbėnų mstl.": a place written with its kind.
_SETTLEMENT_KIND = re.compile(r"\s(?:m|k|km|vs|mstl)\.$", re.IGNORECASE)
# Rough box around Lithuania; a coordinate outside it is a bad value, not a location.
LT_LAT, LT_LON = (53.8, 56.6), (20.9, 26.9)

DecimalMark = Literal[".", ","]
PlotUnit = Literal["a", "ha", "m2"]

# One space a site puts between thousands: plain, no-break, figure, thin or narrow no-break.
GROUP_SPACE = "[ \u00a0\u2007\u2009\u202f]"
# A number as written: digits, thousands groups after a space, then dot or comma groups.
_NUMBER = re.compile(rf"\d+(?:{GROUP_SPACE}\d{{3}}(?!\d))*(?:[.,]\d+)*")
_GROUPS_OF_THREE = re.compile(r"\d{1,3}(?:,\d{3})*|\d{1,3}(?:\.\d{3})*")
# The plot unit written right after the number: "12 a", "13 a.", "15 arų", "0,25 ha",
# "1 200 m²", "1500 m2", "850 kv. m", "127.22 m 2" (a `<sup>2</sup>` joined with a space).
_UNIT_AFTER = re.compile(
    r"\s*(?:(?P<ha>ha\b|hektar\w*)|(?P<m2>m\s?[²2](?!\d)|kv\.?\s?m\b)"
    r"|(?P<a>a\b|ar(?:ai|as|ų|u|o|ams|ę|e|es)?\b))",
    re.IGNORECASE,
)
# A hectare or square-metre unit further on ("0,25 (ha)"), read only when no other number
# follows, so "15 (0,15 ha)" is not taken for 15 ha. Ares are the default.
_UNIT_LATER = re.compile(r"\b(?:(?P<ha>ha|hektar\w*)\b|(?P<m2>m[²2]|kv\.?\s?m)\b)", re.I)
_TO_ARES = {"a": 1.0, "ha": 100.0, "m2": 0.01}
_YEAR = re.compile(r"\b(1[6-9]\d{2}|20\d{2})\b")


def _decimal_of(token: str, decimal_mark: DecimalMark | None) -> float | None:
    """The value of one number token with its group spaces already removed."""
    dots, commas = token.count("."), token.count(",")
    if not dots and not commas:
        return float(token)
    if dots and commas:
        # "1,061.20" or "1.250,50": the mark written last is the decimal, once.
        last = "." if token.rfind(".") > token.rfind(",") else ","
        whole, _, frac = token.rpartition(last)
        if last in whole or not _GROUPS_OF_THREE.fullmatch(whole):
            return None
        return float(f"{re.sub(r'[.,]', '', whole)}.{frac}")
    mark = "." if dots else ","
    parts = token.split(mark)
    if len(parts) > 2:
        # "1.250.000": the same mark twice is a thousands separator, never a decimal.
        if mark == decimal_mark or not _GROUPS_OF_THREE.fullmatch(token):
            return None
        return float("".join(parts))
    whole, frac = parts
    could_be_thousands = len(frac) == 3 and len(whole) <= 3 and whole != "0"
    if could_be_thousands:
        if decimal_mark is None:
            return None  # "1,000" is one or a thousand: the site's convention decides
        if mark != decimal_mark:
            return float(whole + frac)
    return float(f"{whole}.{frac}")


def _number_match(text: str, decimal_mark: DecimalMark | None) -> tuple[float, int] | None:
    """(value, end offset) of the first number in `text`, or None."""
    match = _NUMBER.search(text)
    if not match:
        return None
    groups = re.split(GROUP_SPACE, match.group())
    if len(groups[0]) > 3:
        # "12345 678" is not one number written in groups: keep the first part only.
        token, end = groups[0], match.start() + len(groups[0])
    else:
        # "1 000.00": once the groups are joined the whole part has four or more digits, so
        # the dot or comma after them can only be the decimal mark.
        token, end = "".join(groups), match.end()
    value = _decimal_of(token, decimal_mark)
    return (value, end) if value is not None and math.isfinite(value) else None


def number(text: object, *, decimal_mark: DecimalMark | None = None) -> float | None:
    """The first number in `text`: "66,39 m²" -> 66.39, "209 000 €" -> 209000.0,
    "1,061.20 €" -> 1061.2; "1,000" -> None unless `decimal_mark` says which it is."""
    if isinstance(text, bool):
        return None
    if isinstance(text, (int, float)):
        return float(text) if math.isfinite(text) else None
    found = _number_match(str(text or ""), decimal_mark)
    return found[0] if found else None


def price_reading(text: object, *, decimal_mark: DecimalMark | None = None) -> float | str | None:
    """What a listing item carries as its price, from the text of the page's price place.

    The number when one is read ("209 000 €" -> 209000.0; "0 €" -> 0.0, which the pipeline
    rejects). When the place holds words and no digit ("Kaina sutartinė"), those words,
    whitespace collapsed: NormalizePipeline then tells the seller's "no price" (its one rule,
    `_says_no_price`) from a price place the spider did not find, which is None. Digits that
    are not one readable number ("1,000" with no decimal mark) are None too, so the pipeline
    never guesses at them. The words are not judged here."""
    value = number(text, decimal_mark=decimal_mark)
    if value is not None or not isinstance(text, str):
        return value
    words = " ".join(text.split())
    return words if words and not any(char.isdigit() for char in words) else None


def whole_number(text: object, *, decimal_mark: DecimalMark | None = None) -> int | None:
    """The first number in `text`, whole: "3 kamb." -> 3, "2" -> 2."""
    value = number(text, decimal_mark=decimal_mark)
    return int(value) if value is not None else None


def plot_ares(
    text: object, *, decimal_mark: DecimalMark | None = None, default_unit: PlotUnit = "a"
) -> float | None:
    """A plot size in ares (1 ha = 100 a, 100 m² = 1 a), or None if unreadable.

    "17.00 a", "13 a.", "21,68 a", "15 arų" are ares; "0,25 ha" is 25; "1 200 m²", "1500 m2"
    and "850 kv. m" are square metres. The unit written right after the number wins
    ("489.42 a (4.89 ha)" is 489.42); a number with no unit, or a bare int or float, is in
    `default_unit`."""
    if isinstance(text, bool):
        return None
    if isinstance(text, (int, float)):
        value, unit = number(text), default_unit
    else:
        string = str(text or "")
        found = _number_match(string, decimal_mark)
        if found is None:
            return None
        value, end = found
        unit_match = _UNIT_AFTER.match(string, end)
        if unit_match is None and not re.search(r"\d", string[end:]):
            unit_match = _UNIT_LATER.search(string, end)
        unit = (
            next(name for name in ("ha", "m2", "a") if unit_match.group(name))
            if unit_match
            else default_unit
        )
    if value is None:
        return None
    # Rounded so "0.1201 ha" is 12.01, not 12.010000000000002.
    return round(value * _TO_ARES[unit], 4)


def year(text: object) -> int | None:
    """The first plausible build year: "1982, 2024 renovuotas" -> 1982."""
    match = _YEAR.search(str(text or ""))
    return int(match.group()) if match else None


def town_name(place: object) -> str:
    """The `city` to pass for a place as a site writes it. A bare name ("Kretinga") is the
    town's own and is passed on. A place written with its kind ("Laukžemės k.", "Kretingos
    m.") is in the genitive: "" is passed, and the pipeline reads the settlement's own name
    from the address (`normalize.listing_city`), or stores none when that is not certain.
    Cutting the kind off is not enough: "Laukžemės" is not the village's name."""
    name = " ".join(str(place or "").split())
    return "" if _SETTLEMENT_KIND.search(name) else name


def lt_point(lat: object, lon: object) -> tuple[float, float] | None:
    """(lat, lon) when the portal gave a usable point inside Lithuania, else None."""
    try:
        la, lo = float(lat), float(lon)
    except (TypeError, ValueError):
        return None
    if LT_LAT[0] <= la <= LT_LAT[1] and LT_LON[0] <= lo <= LT_LON[1]:
        return la, lo
    return None
