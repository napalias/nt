"""Deterministic "is this the same property?" scoring for two listings. Pure: no database.

`score_pair(a, b)` compares two `ListingFacts` and returns a `PairScore`: a 0..1 score, the
signal breakdown, any hard vetoes, and a verdict ("same", "different" or "grey"). dedup.py
builds the facts from the database, decides the clear cases with this, and sends only the
grey band to the AI judge.

Signals (kind, value 0..1, weight; a missing value on either side means "no evidence", and
the weights of the signals that are present are renormalised):

    cadastral equal cadastral or unique number       1.0  x 4   decisive anchor
    address   street + house number match            1.0  x 3   decisive anchor
              same street, a house number missing    0.7  x 2
              both streets known and different       0.0  x 3
              same settlement only                   0.6  x 1
              different settlements                  0.0  x 4   (0.5 x 2 if street and
                                                                 number still match)
    distance  both precise; 1.0 up to 50 m, 0 at 500 m     x 2 when both "exact", else x 1
    photo     >= 2 near-identical photos             1.0  x 4   decisive anchor
              1 near-identical photo                 0.75 x 2
              none of >= 3 photos on each side       0.3  x 1
    price     1 - relative difference / 10 %              x 1
    area      1 - relative difference / 10 %              x 1.5
    plot      1 - relative difference / 10 %              x 1.5 for plots, x 1 otherwise
    rooms     equal 1.0, one apart 0.6, else 0            x 0.5  (supporting only)
    year      equal 1.0, one apart 0.5, else 0.2          x 0.5  (supporting only)

Hard vetoes (always "different"): different cadastral numbers of the same kind; different
property or listing type; both have house numbers and they differ; for flats and parts of
houses, both have unit numbers and they differ; area (for plots: plot size) differs by more
than `veto_area_diff`; both precise and more than `veto_distance_m` apart.

Verdict: "same" needs the score at or above `auto_same`, at least two positive kinds of
evidence (value >= 0.8) among cadastral, address, distance, photo, price, area and plot, and
one of them a decisive anchor: a cadastral number, a full address match or two matching
photos (for plots, photos only with a matching plot size: one development's plots share their
site photos). Distance supports but cannot anchor on its own: a developer often puts every
house of a project on one map pin, so two different houses sit 0 m apart with the same price
and area. At or below `auto_different` the
verdict is "different". Everything else, and a pair with almost no evidence, is "grey".
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Literal

from apps.listings.textnorm import fold, words

Verdict = Literal["same", "different", "grey"]

# A signal with at least this value is positive evidence of "same".
POSITIVE = 0.8
# A full address match (street or village plus house number) is a decisive anchor.
DECISIVE_ADDRESS = 0.95
# Below this total weight there is too little evidence to decide either way.
MIN_EVIDENCE_WEIGHT = 1.0
# Kinds that count towards "two independent kinds of evidence". Rooms and year are too coarse
# (most houses have 4 rooms) to count, they only move the score.
EVIDENCE_KINDS = ("cadastral", "address", "distance", "photo", "price", "area", "plot")
# A dHash with fewer set bits than this, or more than 64 minus it, comes from a flat or nearly
# flat image (a blank placeholder, a plain logo) and says nothing about the property.
LOW_INFORMATION_BITS = 5

# Types whose address is shared by several properties: a unit number tells them apart.
MULTI_UNIT_TYPES = frozenset({"flat", "part_of_house"})

# Street type words after the street name ("Vilniaus g.", "Taikos pr.").
STREET_MARKERS = frozenset(
    {
        "g",
        "gt",
        "gatve",
        "pr",
        "prosp",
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
        "krant",
        "krantine",
    }
)
# Settlement type words after the settlement name ("Kalnalio k.", "Darbėnų mstl.").
SETTLEMENT_MARKERS = frozenset(
    {"k", "km", "kaimas", "vs", "viensedis", "mstl", "miestelis", "m", "miestas"}
)
# Words after a municipality, district or eldership name ("Kretingos r. sav."): the name
# before them is not the settlement and is dropped with them.
AREA_MARKERS = frozenset(
    {
        "r",
        "raj",
        "rajonas",
        "sav",
        "savivaldybe",
        "apskr",
        "apskritis",
        "sen",
        "seniunija",
    }
)
NOISE_WORDS = frozenset({"lt", "lietuva", "mkr", "mikrorajonas", "nr"})
_HOUSE_NUMBER = re.compile(r"^\d{1,4}[a-z]?$")
_DIGITS = re.compile(r"^\d{1,4}$")
# Lithuanian case endings, longest first, so "Vilniaus" and "Vilnius", "Kretingos",
# "Kretingoje" and "Kretinga", "Kurmaičių" and "Kurmaičiai" reduce to one stem. The locative
# forms ("Padvariuose") are what portals write as "in <town>".
_ENDINGS = (
    "ojoje",
    "iuose",
    "uose",
    "iose",
    "ose",
    "yse",
    "ese",
    "oje",
    "eje",
    "yje",
    "uje",
    "iaus",
    "iai",
    "ius",
    "ies",
    "aus",
    "iu",
    "ai",
    "as",
    "is",
    "ys",
    "us",
    "os",
    "es",
    "e",
    "a",
    "o",
    "u",
    "i",
    "s",
)
_MIN_STEM = 3


@dataclass(frozen=True)
class Thresholds:
    """The tunable numbers. dedup.py fills them from settings (the Dedup block)."""

    auto_same: float = 0.80
    auto_different: float = 0.50
    veto_area_diff: float = 0.25
    veto_distance_m: float = 1000.0
    photo_max_hamming: int = 4


@dataclass(frozen=True)
class Address:
    """An address reduced to comparable parts: stems of the settlement and street names, the
    house number ("12", "12a") and, for flats, the unit number. Blank = unknown."""

    settlement: str = ""
    street: str = ""
    house: str = ""
    unit: str = ""
    other: tuple[str, ...] = ()

    def label(self) -> str:
        parts = [self.street, self.house + (f"-{self.unit}" if self.unit else ""), self.settlement]
        return " ".join(p for p in parts if p)


@dataclass(frozen=True)
class ListingFacts:
    """What the scorer knows about one listing. Numbers are floats; None = not stated."""

    pk: int
    source: str
    property_type: str
    listing_type: str
    address: Address
    price: float | None = None
    area_sqm: float | None = None
    plot_area_ares: float | None = None
    rooms: int | None = None
    year_built: int | None = None
    lat: float | None = None
    lng: float | None = None
    precision: str = ""  # Listing.LocationPrecision: "exact", "street", "city" or ""
    photo_hashes: tuple[int, ...] = field(default=())
    cadastral: str = ""  # normalise_cadastral(): "plot:..." or "unique:..."
    new_construction: bool = False  # a new build's photos are often the project's renders

    @property
    def precise(self) -> bool:
        return self.precision in ("exact", "street") and self.lat is not None

    @classmethod
    def from_listing(cls, listing: Any, photo_hashes: Iterable[int] = ()) -> ListingFacts:
        """Facts from a Listing (or anything with its attribute names)."""
        location = getattr(listing, "location", None)
        return cls(
            pk=listing.pk,
            source=listing.source,
            property_type=listing.property_type or "",
            listing_type=listing.listing_type or "",
            address=parse_address(
                getattr(listing, "address_key", ""),
                getattr(listing, "address_raw", ""),
                getattr(listing, "city", ""),
            ),
            price=_number(listing.price),
            area_sqm=_number(listing.area_sqm),
            plot_area_ares=_number(listing.plot_area_ares),
            rooms=listing.rooms or None,
            year_built=listing.year_built or None,
            lat=location.y if location is not None else None,
            lng=location.x if location is not None else None,
            precision=getattr(listing, "location_precision", "") or "",
            photo_hashes=tuple(photo_hashes),
            cadastral=normalise_cadastral(getattr(listing, "cadastral_number", "")),
            new_construction=bool(getattr(listing, "is_new_construction", False)),
        )


@dataclass(frozen=True)
class Signal:
    kind: str
    value: float
    weight: float
    detail: dict[str, Any] = field(default_factory=dict)

    @property
    def positive(self) -> bool:
        return self.value >= POSITIVE

    def as_dict(self) -> dict[str, Any]:
        return {"value": round(self.value, 4), "weight": self.weight, **self.detail}


@dataclass(frozen=True)
class Veto:
    code: str
    label: str  # Lithuanian, shown in the UI


@dataclass(frozen=True)
class PairScore:
    score: float
    verdict: Verdict
    signals: tuple[Signal, ...]
    vetoes: tuple[Veto, ...] = ()
    evidence: tuple[str, ...] = ()  # positive evidence kinds
    anchored: bool = False  # a decisive anchor (full address or two photos) is among them

    def as_dict(self) -> dict[str, Any]:
        """JSON for DedupPair.signals and ListingCluster.signals."""
        return {
            "score": round(self.score, 4),
            "verdict": self.verdict,
            "vetoes": [{"code": v.code, "label": v.label} for v in self.vetoes],
            "evidence": list(self.evidence),
            "anchored": self.anchored,
            "signals": {s.kind: s.as_dict() for s in self.signals},
        }

    def summary_lt(self) -> str:
        """One Lithuanian line for ListingCluster.reasoning."""
        if self.vetoes:
            return "Skirtingi objektai: " + "; ".join(v.label for v in self.vetoes)
        labels = [EVIDENCE_LABELS[k] for k in self.evidence]
        found = ", ".join(labels) if labels else "nėra aiškių sutapimų"
        return f"Automatinis palyginimas (balas {self.score:.2f}): sutampa {found}"


EVIDENCE_LABELS = {
    "cadastral": "kadastro numeris",
    "address": "adresas",
    "distance": "vieta žemėlapyje",
    "photo": "nuotraukos",
    "price": "kaina",
    "area": "plotas",
    "plot": "sklypo plotas",
}


# --- Address parsing ---


def stem(word: str) -> str:
    """A folded Lithuanian word without its case ending: "kurmaiciu" -> "kurmaic"."""
    word = fold(word)
    for ending in _ENDINGS:
        if word.endswith(ending) and len(word) - len(ending) >= _MIN_STEM:
            return word[: -len(ending)]
    return word


def _is_name(word: str) -> bool:
    """A word that can be (part of) a street or settlement name: not a number, not an
    initial ("S." in "S. Daukanto g."), not a marker."""
    return (
        len(word) > 1
        and not word[0].isdigit()
        and word not in STREET_MARKERS
        and word not in SETTLEMENT_MARKERS
        and word not in AREA_MARKERS
        and word not in NOISE_WORDS
    )


def _number_after(tokens: Sequence[str], start: int) -> tuple[str, str]:
    """House and unit number starting at tokens[start]: "12", "12a", "12 a", "12-3"."""
    if start >= len(tokens) or not _HOUSE_NUMBER.match(tokens[start]):
        return "", ""
    house = tokens[start]
    nxt = start + 1
    if house.isdigit() and nxt < len(tokens) and re.fullmatch(r"[a-z]", tokens[nxt]):
        house += tokens[nxt]
        nxt += 1
    unit = tokens[nxt] if nxt < len(tokens) and _DIGITS.match(tokens[nxt]) else ""
    return house, unit


def _parse_raw(text: str) -> Address:
    """Street, house number, unit and settlement from free address text."""
    tokens = words(text)
    dropped: set[int] = set()
    for i, token in enumerate(tokens):
        if token in AREA_MARKERS:
            dropped.add(i)
            if i > 0 and _is_name(tokens[i - 1]):
                dropped.add(i - 1)

    street = settlement = house = unit = ""
    used: set[int] = set(dropped)
    for i, token in enumerate(tokens):
        if i in dropped or i == 0:
            continue
        prev = tokens[i - 1]
        if (i - 1) in dropped or not _is_name(prev):
            continue
        if token in STREET_MARKERS and not street:
            street = stem(prev)
            used.update({i - 1, i})
            number, flat = _number_after(tokens, i + 1)
            if number:
                house, unit = number, flat
        elif token in SETTLEMENT_MARKERS and not settlement:
            settlement = stem(prev)
            used.update({i - 1, i})
            number, flat = _number_after(tokens, i + 1)
            if number and not house:
                house, unit = number, flat

    other = tuple(
        stem(t) for i, t in enumerate(tokens) if i not in used and _is_name(t) and len(t) >= 3
    )
    return Address(settlement=settlement, street=street, house=house, unit=unit, other=other)


def _settlement_from_city(city: str) -> str:
    """The settlement named in a `city` field, unless it is a municipality ("Kretingos r.")."""
    parsed = _parse_raw(city)
    if parsed.settlement:
        return parsed.settlement
    return parsed.other[0] if parsed.other else ""


def _split_key(address_key: str) -> tuple[str, str, str, str]:
    parts = (address_key or "").split("|")
    if len(parts) != 3:
        return "", "", "", ""
    settlement, street, number = (p.strip() for p in parts)
    house, _, unit = number.partition("-")
    return (
        stem(settlement) if settlement else "",
        stem(street.split()[-1]) if street else "",
        house.replace(" ", ""),
        unit.strip(),
    )


def parse_address(address_key: str, address_raw: str, city: str) -> Address:
    """Comparable address parts. `address_key` ("kretinga|vilniaus|12", written by the
    normaliser) wins part by part; blank parts come from `address_raw`, then `city`."""
    raw = _parse_raw(address_raw)
    k_settlement, k_street, k_house, k_unit = _split_key(address_key)
    settlement = k_settlement or raw.settlement or _settlement_from_city(city)
    if not settlement and raw.other:
        settlement = raw.other[-1]  # "Vilniaus g. 12, Kretinga": the town comes last
    return Address(
        settlement=settlement,
        street=k_street or raw.street,
        house=k_house or raw.house,
        unit=k_unit or raw.unit,
        other=raw.other,
    )


# --- Small helpers ---

_UNIQUE_NUMBER = re.compile(r"^\d{4}-\d{4}-\d{4}(?::\d+)?$")


def normalise_cadastral(value: Any) -> str:
    """A cadastral number reduced to its digits, tagged by kind, so a plot's cadastral number
    ("5531/0004:123") is never compared with a building's unique number ("4400-1234-5678"):
    a portal may show either."""
    text = fold(value).replace(" ", "")
    digits = re.sub(r"\D", "", text)
    if not digits:
        return ""
    if "/" in text:
        return f"plot:{digits}"
    if _UNIQUE_NUMBER.match(text):
        return f"unique:{digits}"
    return ""


def _number(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        number = float(Decimal(str(value)))
    except (ArithmeticError, ValueError):
        return None
    return number if number > 0 and math.isfinite(number) else None


def relative_difference(x: float | None, y: float | None) -> float | None:
    """|x - y| / max(x, y), or None when either is missing."""
    if not x or not y:
        return None
    return abs(x - y) / max(x, y)


def _closeness(diff: float, tolerance: float = 0.10) -> float:
    return max(0.0, 1.0 - diff / tolerance)


def distance_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Great-circle distance in metres (haversine)."""
    radius = 6_371_000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lng2 - lng1)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * radius * math.asin(math.sqrt(h))


def hamming(x: int, y: int) -> int:
    return (x ^ y).bit_count()


def hash_from_hex(text: str) -> int | None:
    """A stored 16-hex-character dHash as an int, or None when malformed."""
    if not isinstance(text, str) or len(text) != 16:
        return None
    try:
        return int(text, 16)
    except ValueError:
        return None


def informative(photo_hash: int) -> bool:
    """False for the hash of a flat image (placeholder, plain logo)."""
    bits = photo_hash.bit_count()
    return LOW_INFORMATION_BITS <= bits <= 64 - LOW_INFORMATION_BITS


def matching_photos(a: Sequence[int], b: Sequence[int], max_hamming: int) -> int:
    """How many photos of `a` have a near-identical partner in `b`, each used once."""
    unused = [h for h in b if informative(h)]
    matches = 0
    for h in a:
        if not informative(h):
            continue
        for i, other in enumerate(unused):
            if hamming(h, other) <= max_hamming:
                matches += 1
                del unused[i]
                break
    return matches


# --- Signals ---


def _address_signal(a: ListingFacts, b: ListingFacts) -> Signal | None:
    x, y = a.address, b.address
    detail = {"a": x.label(), "b": y.label()}
    multi_unit = a.property_type in MULTI_UNIT_TYPES or b.property_type in MULTI_UNIT_TYPES
    settlements_differ = bool(x.settlement and y.settlement and x.settlement != y.settlement)
    # Flats and parts of houses share their building's number: only the unit tells them apart.
    houses_match = bool(
        x.house and x.house == y.house and (not multi_unit or (x.unit and x.unit == y.unit))
    )
    same_street = bool(x.street and x.street == y.street)

    if settlements_differ:
        if same_street and houses_match:
            return Signal("address", 0.5, 2.0, {**detail, "match": "settlement_differs"})
        return Signal("address", 0.0, 4.0, {**detail, "match": "settlement_differs"})
    if x.street and y.street:
        if not same_street:
            return Signal("address", 0.0, 3.0, {**detail, "match": "street_differs"})
        if houses_match:
            return Signal("address", 1.0, 3.0, {**detail, "match": "full"})
        return Signal("address", 0.7, 2.0, {**detail, "match": "street"})
    village_full = not x.street and not y.street and x.settlement and x.settlement == y.settlement
    if village_full and houses_match:  # rural address, no street: "Kalnalio k. 5"
        return Signal("address", 1.0, 3.0, {**detail, "match": "full"})
    if x.settlement and y.settlement:
        return Signal("address", 0.6, 1.0, {**detail, "match": "settlement"})
    return None


def _ratio_signal(
    kind: str, x: float | None, y: float | None, weight: float
) -> tuple[Signal | None, float | None]:
    diff = relative_difference(x, y)
    if diff is None:
        return None, None
    signal = Signal(kind, _closeness(diff), weight, {"a": x, "b": y, "diff": round(diff, 4)})
    return signal, diff


def _rooms_signal(a: ListingFacts, b: ListingFacts) -> Signal | None:
    if not (a.rooms and b.rooms):
        return None
    gap = abs(a.rooms - b.rooms)
    value = 1.0 if gap == 0 else 0.6 if gap == 1 else 0.0
    return Signal("rooms", value, 0.5, {"a": a.rooms, "b": b.rooms})


def _year_signal(a: ListingFacts, b: ListingFacts) -> Signal | None:
    if not (a.year_built and b.year_built):
        return None
    gap = abs(a.year_built - b.year_built)
    value = 1.0 if gap == 0 else 0.5 if gap == 1 else 0.2
    return Signal("year", value, 0.5, {"a": a.year_built, "b": b.year_built})


def _distance_signal(a: ListingFacts, b: ListingFacts) -> tuple[Signal | None, float | None]:
    if not (a.precise and b.precise):
        return None, None
    meters = distance_m(a.lat, a.lng, b.lat, b.lng)  # type: ignore[arg-type]
    value = 1.0 if meters <= 50 else max(0.0, 1.0 - (meters - 50) / 450)
    weight = 2.0 if a.precision == b.precision == "exact" else 1.0
    return Signal("distance", value, weight, {"meters": round(meters)}), meters


def _photo_signal(a: ListingFacts, b: ListingFacts, max_hamming: int) -> Signal | None:
    xs = [h for h in a.photo_hashes if informative(h)]
    ys = [h for h in b.photo_hashes if informative(h)]
    if not xs or not ys:
        return None
    matches = matching_photos(xs, ys, max_hamming)
    detail = {"matches": matches, "a": len(xs), "b": len(ys)}
    if matches >= 2:
        return Signal("photo", 1.0, 4.0, detail)
    if matches == 1:
        return Signal("photo", 0.75, 2.0, detail)
    if len(xs) >= 3 and len(ys) >= 3:
        return Signal("photo", 0.3, 1.0, detail)
    return None


def _cadastral_signal(a: ListingFacts, b: ListingFacts) -> Signal | None:
    if a.cadastral and a.cadastral == b.cadastral:
        return Signal("cadastral", 1.0, 4.0, {"a": a.cadastral, "b": b.cadastral})
    return None


def _vetoes(
    a: ListingFacts,
    b: ListingFacts,
    area_diff: float | None,
    plot_diff: float | None,
    meters: float | None,
    t: Thresholds,
) -> list[Veto]:
    vetoes = []
    if a.cadastral and b.cadastral and a.cadastral.split(":")[0] == b.cadastral.split(":")[0]:
        if a.cadastral != b.cadastral:
            vetoes.append(Veto("cadastral", "Skirtingi kadastro numeriai"))
    if a.property_type != b.property_type:
        vetoes.append(Veto("property_type", "Skirtingas turto tipas"))
    if a.listing_type != b.listing_type:
        vetoes.append(Veto("listing_type", "Skirtingas skelbimo tipas"))
    if a.address.house and b.address.house and a.address.house != b.address.house:
        vetoes.append(Veto("house_number", "Skirtingi namo numeriai"))
    multi_unit = a.property_type in MULTI_UNIT_TYPES or b.property_type in MULTI_UNIT_TYPES
    if multi_unit and a.address.unit and b.address.unit and a.address.unit != b.address.unit:
        vetoes.append(Veto("unit_number", "Skirtingi buto ar namo dalies numeriai"))
    size_diff = plot_diff if a.property_type == "plot" else area_diff
    if size_diff is not None and size_diff > t.veto_area_diff:
        vetoes.append(Veto("area", "Plotai skiriasi daugiau nei leidžiama"))
    if meters is not None and meters > t.veto_distance_m:
        vetoes.append(Veto("distance", "Vietos žemėlapyje per toli viena nuo kitos"))
    return vetoes


def score_pair(a: ListingFacts, b: ListingFacts, t: Thresholds | None = None) -> PairScore:
    """Score two listings and decide "same", "different" or "grey" (see the module doc)."""
    t = t or Thresholds()
    plot_weight = 1.5 if "plot" in (a.property_type, b.property_type) else 1.0
    price, _ = _ratio_signal("price", a.price, b.price, 1.0)
    area, area_diff = _ratio_signal("area", a.area_sqm, b.area_sqm, 1.5)
    plot, plot_diff = _ratio_signal("plot", a.plot_area_ares, b.plot_area_ares, plot_weight)
    distance, meters = _distance_signal(a, b)
    candidates = [
        _cadastral_signal(a, b),
        _address_signal(a, b),
        distance,
        _photo_signal(a, b, t.photo_max_hamming),
        price,
        area,
        plot,
        _rooms_signal(a, b),
        _year_signal(a, b),
    ]
    signals = tuple(s for s in candidates if s is not None)

    vetoes = tuple(_vetoes(a, b, area_diff, plot_diff, meters, t))
    if vetoes:
        return PairScore(score=0.0, verdict="different", signals=signals, vetoes=vetoes)

    total = sum(s.weight for s in signals)
    evidence = tuple(s.kind for s in signals if s.kind in EVIDENCE_KINDS and s.positive)
    # Plots of one development are sold with the same site photos: for a plot, photos anchor
    # only together with a matching plot size.
    photo_can_anchor = "plot" not in (a.property_type, b.property_type) or "plot" in evidence
    anchored = any(
        (s.kind == "cadastral")
        or (s.kind == "address" and s.value >= DECISIVE_ADDRESS)
        or (s.kind == "photo" and s.value >= 1.0 and photo_can_anchor)
        for s in signals
    )
    if total < MIN_EVIDENCE_WEIGHT:
        return PairScore(0.5, "grey", signals, evidence=evidence, anchored=anchored)

    score = sum(s.value * s.weight for s in signals) / total
    if score >= t.auto_same and anchored and len(evidence) >= 2:
        verdict: Verdict = "same"
    elif score <= t.auto_different:
        verdict = "different"
    else:
        verdict = "grey"
    return PairScore(score, verdict, signals, evidence=evidence, anchored=anchored)


# --- Two ads of one portal ---

SAME_PORTAL_LABELS = {
    "photos": "Sutampa bent dvi nuotraukos ir plotas",
    "veto": "Aiškiai skirtingi objektai",
    "low_score": "Per mažai panašūs",
    "no_photos": "To paties portalo skelbimai be sutampančių nuotraukų: sprendžia savininkas",
    "photos_elsewhere": "Tos pačios nuotraukos yra ir kitame skelbime: galimas projektas",
    "new_construction": "Nauja statyba: nuotraukos gali būti projekto vizualizacijos",
    "size": "Plotas nesutampa arba nenurodytas",
    "not_same": "Palyginimas neįsitikino",
    "ambiguous": "Skelbimas panašus į kelis to paties portalo skelbimus",
}


@dataclass(frozen=True)
class PortalVerdict:
    """The verdict on two ads of one portal, with its reason code (SAME_PORTAL_LABELS)."""

    verdict: Verdict
    reason: str
    score: float

    @property
    def label(self) -> str:
        return SAME_PORTAL_LABELS[self.reason]


def _photo_matches(score: PairScore) -> int:
    photo = next((s for s in score.signals if s.kind == "photo"), None)
    return int(photo.detail.get("matches", 0)) if photo is not None else 0


def same_portal_verdict(
    score: PairScore,
    a: ListingFacts,
    b: ListingFacts,
    *,
    min_photos: int,
    review_min: float,
    shared_elsewhere: bool,
) -> PortalVerdict:
    """Decide two ads of one portal from their cross-portal score, more strictly.

    A portal can list one property twice (two brokers), but it also lists every house of a
    development: same address without a number, same price, area and year, often one plot
    number. Nothing in the text tells those apart, so "same" needs, on top of a "same" score:
    at least `min_photos` near-identical photos, no third active ad showing them
    (`shared_elsewhere`: a project or an agency's stock), neither ad new construction
    (renders), and a matching size (plots: plot size). A veto or a score under `review_min` is
    "different": both cards stay, as before. Everything else is "grey", for the owner."""
    if score.verdict == "different":
        return PortalVerdict("different", "veto" if score.vetoes else "low_score", score.score)
    if score.score < review_min:
        return PortalVerdict("different", "low_score", score.score)
    size_kind = "plot" if "plot" in (a.property_type, b.property_type) else "area"
    if _photo_matches(score) < min_photos:
        reason = "no_photos"
    elif shared_elsewhere:
        reason = "photos_elsewhere"
    elif a.new_construction or b.new_construction:
        reason = "new_construction"
    elif size_kind not in score.evidence:
        reason = "size"
    elif score.verdict != "same":
        reason = "not_same"
    else:
        return PortalVerdict("same", "photos", score.score)
    return PortalVerdict("grey", reason, score.score)
