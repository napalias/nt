"""Market context and similar ads: where one ad's asking price sits among the similar ads the
database holds. Pure query logic; the HTTP layer is apps/personal/market_api.py.

What the numbers are, so nobody reads them as more than they are:

- Asking prices of ads that are online now, not sale prices. A house that sold last month is
  not here.
- Price per size: EUR per m² of living area, or EUR per are (a) of plot for a plot. A house
  price includes its land and its condition, which the size does not capture.
- A pin at the town centre (`location_precision` "city", or blank on older rows) says
  "somewhere in this town".
  Such an ad still counts as a comparable (dropping every village ad would empty the
  countryside, where most of this owner's search is) and the answer says how many there were;
  as the subject it is flagged, because the radius around it is then a guess.

The rule ("similar") lives in `comparables`; the settings are in `config/settings/base.py`
under "Market context and similar ads". Both endpoints read through `comparables`, so the
sample the verdict is drawn from and the ads listed as similar can never disagree about what
"similar" means. The only difference is deliberate: the list also leaves out ads the owner
has hidden (disliked area, "hide this ad"), the market statistics do not, because a hidden ad
is still on the market.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from django.conf import settings
from django.contrib.gis.db.models.functions import Distance
from django.contrib.gis.measure import D
from django.db.models import Exists, FloatField, OuterRef, QuerySet
from django.db.models.functions import Cast

from apps.listings.models import Listing
from apps.personal.queries import not_dismissed, one_per_property, visible

Status = Literal["ok", "not_enough", "cannot_compare"]
Verdict = Literal["cheaper", "similar", "dearer"]
Reason = Literal["no_price", "no_size"]

ASKING_NOTE = "Tai skelbimų kainos, ne sandorių kainos; palyginti tik su šiuo metu aktualiais."
# A town-level pin, or one whose precision was never recorded (older rows): "somewhere in this
# town". The list card, the ad page and the map treat both as approximate; so does this.
APPROXIMATE_PRECISIONS = (Listing.LocationPrecision.CITY, "")

APPROXIMATE_SUBJECT_NOTE = (
    "Šio skelbimo vieta pažymėta tik miesto ar gyvenvietės centre, todėl atstumai apytiksliai."
)


# --- The rule ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class Rule:
    """The tunable part of "similar", read from settings once per request."""

    radius_m: int
    size_tolerance_pct: Decimal
    min_sample: int
    band_pct: Decimal


def current_rule() -> Rule:
    return Rule(
        radius_m=settings.MARKET_RADIUS_M,
        size_tolerance_pct=Decimal(str(settings.MARKET_SIZE_TOLERANCE_PCT)),
        min_sample=settings.MARKET_MIN_SAMPLE,
        band_pct=Decimal(str(settings.MARKET_VERDICT_BAND_PCT)),
    )


@dataclass(frozen=True)
class Basis:
    """What an ad's size is measured in: living area for buildings, plot size for plots."""

    code: Literal["living_area", "plot_area"]
    field: str
    label: str
    size_unit: str


_LIVING = Basis("living_area", "area_sqm", "gyvenamasis plotas", "m²")
_PLOT = Basis("plot_area", "plot_area_ares", "sklypo plotas", "a")


def basis_for(property_type: str) -> Basis:
    return _PLOT if property_type == Listing.PropertyType.PLOT else _LIVING


def price_unit(basis: Basis, listing_type: str) -> str:
    """The unit of a price per size: "€/m²", "€/a", with "per mėn." for a rent."""
    unit = f"€/{basis.size_unit}"
    return f"{unit} per mėn." if listing_type == Listing.ListingType.RENT else unit


@dataclass(frozen=True)
class Subject:
    """The ad being judged and what the comparison needs from it."""

    listing: Listing
    basis: Basis
    size: Decimal | None
    price: Decimal | None

    @property
    def reason(self) -> Reason | None:
        """Why it cannot be compared: no price (or not above zero), or no size."""
        if self.price is None or self.price <= 0:
            return "no_price"
        if self.size is None or self.size <= 0:
            return "no_size"
        return None

    @property
    def approximate(self) -> bool:
        return self.listing.location_precision in APPROXIMATE_PRECISIONS


def subject_of(listing: Listing) -> Subject:
    basis = basis_for(listing.property_type)
    return Subject(listing, basis, getattr(listing, basis.field), listing.price)


def reason_text(subject: Subject) -> str:
    if subject.reason == "no_price":
        return "Skelbime nenurodyta kaina, todėl palyginti nepavyksta."
    if subject.reason == "no_size":
        return f"Skelbime nenurodytas {subject.basis.label}, todėl palyginti nepavyksta."
    return ""


def size_window(size: Decimal, rule: Rule) -> tuple[Decimal, Decimal]:
    """The sizes that count as comparable to `size`: plus or minus the tolerance."""
    spread = size * rule.size_tolerance_pct / 100
    return size - spread, size + spread


def _number(value: Decimal | float) -> str:
    """A number for a sentence: no trailing zeros, a comma for the decimal point."""
    text = f"{float(value):.1f}".rstrip("0").rstrip(".")
    return text.replace(".", ",")


def rule_text(subject: Subject, rule: Rule) -> str:
    """The rule in words, with this ad's own size window when it has a size."""
    listing = subject.listing
    kind = Listing.PropertyType(listing.property_type).label.lower()
    deal = Listing.ListingType(listing.listing_type).label.lower()
    parts = [
        f"turto tipas: {kind}, {deal}",
        f"ne toliau kaip {_number(Decimal(rule.radius_m) / 1000)} km",
    ]
    if subject.size is not None and subject.size > 0:
        low, high = size_window(subject.size, rule)
        parts.append(
            f"{subject.basis.label} {_number(low)}–{_number(high)} {subject.basis.size_unit} "
            f"(±{_number(rule.size_tolerance_pct)} %)"
        )
    else:
        parts.append(f"panašus {subject.basis.label}")
    parts.append("po vieną skelbimą kiekvienam turtui")
    parts.append("tik aktyvūs")
    return "Panašūs skelbimai: " + "; ".join(parts) + "."


# --- Who is comparable ------------------------------------------------------------------------


def comparables(subject: Subject, rule: Rule, *, for_list: bool = False) -> QuerySet[Listing]:
    """The ads `subject` is compared with: same property type and listing type and currency,
    active, with a price, a size within the tolerance, inside the radius, one row per property,
    never the ad itself nor any listing of its own property (clustered with it).

    `for_list` also leaves out what the owner has hidden: ads in a disliked area, ads
    excluded with "hide this ad", and properties he set aside ("Slėpti") or rejected, the way
    the list does. The statistics use the full set (see the module docstring).
    The subject must be comparable (`subject.reason is None`)."""
    listing = subject.listing
    low, high = size_window(subject.size, rule)  # type: ignore[arg-type]
    field = subject.basis.field
    qs = Listing.objects.filter(
        is_active=True,
        property_type=listing.property_type,
        listing_type=listing.listing_type,
        currency=listing.currency,
        price__gt=0,
        **{f"{field}__gte": low, f"{field}__lte": high},
        location__dwithin=(listing.location, D(m=rule.radius_m)),
    ).exclude(pk=listing.pk)
    own_property = Listing.objects.filter(pk=OuterRef("pk"), clusters__listings=listing.pk)
    qs = one_per_property(qs.filter(~Exists(own_property)))
    if for_list:
        # No home-distance limit: similar ads are picked by distance from the subject ad, and
        # a test (test_a_home_distance_limit_does_not_hide_similar_ads) pins that.
        qs = not_dismissed(visible(qs.filter(exclusion__isnull=True)), home_limit=False)
    return qs


def per_unit(price: Decimal, size: Decimal) -> Decimal:
    return price / size


# --- Market context ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Context:
    status: Status
    verdict: Verdict | None
    reason: Reason | None
    unit: str
    basis: Basis
    rule: Rule
    rule_text: str
    size_min: Decimal | None
    size_max: Decimal | None
    sample_size: int
    approximate_comparables: int
    median: Decimal | None
    q1: Decimal | None
    q3: Decimal | None
    value: Decimal | None
    difference_pct: Decimal | None
    subject_approximate: bool
    notes: list[str]


def quartiles(values: list[Decimal]) -> tuple[Decimal, Decimal, Decimal]:
    """(first quartile, median, third quartile), linear interpolation between ranks (the same
    as SQL's percentile_cont), so a sample of one gives it three times."""
    if len(values) == 1:
        return values[0], values[0], values[0]
    q1, median, q3 = statistics.quantiles(values, n=4, method="inclusive")
    return q1, median, q3


def verdict_for(difference_pct: Decimal, band_pct: Decimal) -> Verdict:
    """Inside the band, edges included, is "similar"."""
    if difference_pct < -band_pct:
        return "cheaper"
    if difference_pct > band_pct:
        return "dearer"
    return "similar"


def market_context(listing: Listing, rule: Rule | None = None) -> Context:
    """One query: the comparables' (price, size, precision) rows. The caller has the listing."""
    rule = rule or current_rule()
    subject = subject_of(listing)
    reason = subject.reason
    unit = price_unit(subject.basis, listing.listing_type)
    notes = [ASKING_NOTE]
    if subject.approximate:
        notes.append(APPROXIMATE_SUBJECT_NOTE)
    base = {
        "unit": unit,
        "basis": subject.basis,
        "rule": rule,
        "rule_text": rule_text(subject, rule),
        "subject_approximate": subject.approximate,
        "notes": notes,
        "reason": reason,
    }
    empty = {
        "size_min": None,
        "size_max": None,
        "sample_size": 0,
        "approximate_comparables": 0,
        "median": None,
        "q1": None,
        "q3": None,
        "value": None,
        "difference_pct": None,
        "verdict": None,
    }
    if reason is not None:
        return Context(status="cannot_compare", **base, **empty)

    low, high = size_window(subject.size, rule)  # type: ignore[arg-type]
    rows = list(
        comparables(subject, rule).values_list("price", subject.basis.field, "location_precision")
    )
    sample = len(rows)
    approximate = sum(1 for _, _, precision in rows if precision in APPROXIMATE_PRECISIONS)
    found = {
        **empty,
        "size_min": low,
        "size_max": high,
        "sample_size": sample,
        "approximate_comparables": approximate,
    }
    if approximate:
        notes.append(
            f"{approximate} iš {sample} palyginamų skelbimų turi tik miesto ar gyvenvietės "
            "centro vietą."
        )
    if sample < rule.min_sample or sample == 0:
        return Context(status="not_enough", **base, **found)

    values = sorted(per_unit(price, size) for price, size, _ in rows)
    q1, median, q3 = quartiles(values)
    value = per_unit(subject.price, subject.size)  # type: ignore[arg-type]
    difference = (value - median) / median * 100
    found.update(
        median=median,
        q1=q1,
        q3=q3,
        value=value,
        difference_pct=difference,
        verdict=verdict_for(difference, rule.band_pct),
    )
    return Context(status="ok", **base, **found)


# --- Similar ads ------------------------------------------------------------------------------


def similarity_score(
    *,
    price: Decimal,
    size: Decimal,
    distance_m: float,
    subject: Subject,
    rule: Rule,
) -> float:
    """How far an ad is from the subject: 0 is identical, larger is further. The mean of up
    to three terms, each 0 to 1 and weighted equally:

    - price: the relative price difference, |price - subject price| / subject price, capped
      at 1 (an ad twice or ten times as dear is simply "far"); left out when the subject has
      no price;
    - size: the distance inside the size window, |size - subject size| divided by the window's
      half-width (the tolerance), so the window's edge is 1;
    - distance: metres from the subject divided by the radius, so the radius edge is 1.

    Lower is more similar. Ordering ties go to the lower id (see `similar_ads`)."""
    terms = []
    if subject.price is not None and subject.price > 0:
        terms.append(min(float(abs(price - subject.price) / subject.price), 1.0))
    half_width = subject.size * rule.size_tolerance_pct / 100  # type: ignore[operator]
    if half_width > 0:
        terms.append(min(float(abs(size - subject.size) / half_width), 1.0))  # type: ignore[operator]
    else:
        terms.append(0.0 if size == subject.size else 1.0)
    terms.append(min(distance_m / rule.radius_m, 1.0) if rule.radius_m else 0.0)
    return round(sum(terms) / len(terms), 4)


@dataclass(frozen=True)
class SimilarHit:
    listing_id: int
    distance_m: float
    score: float


@dataclass(frozen=True)
class SimilarResult:
    subject: Subject
    rule: Rule
    reason: Reason | None
    hits: list[SimilarHit]
    candidates: int


def similar_ads(listing: Listing, limit: int, rule: Rule | None = None) -> SimilarResult:
    """The `limit` closest ads by `similarity_score`, with how many qualified in all. One
    query for the candidates' three numbers; the caller fetches the rows of the winners.

    The subject needs a size (the rule is a size window) but not a price: without one the
    price term is left out. An ad without a size has no similar ads and says why."""
    rule = rule or current_rule()
    subject = subject_of(listing)
    if subject.size is None or subject.size <= 0:
        return SimilarResult(subject, rule, "no_size", [], 0)
    candidates = (
        comparables(subject, rule, for_list=True)
        .annotate(distance_m=Cast(Distance("location", listing.location), FloatField()))
        .values_list("pk", "price", subject.basis.field, "distance_m")
    )
    scored = [
        SimilarHit(
            listing_id=pk,
            distance_m=distance,
            score=similarity_score(
                price=price, size=size, distance_m=distance, subject=subject, rule=rule
            ),
        )
        for pk, price, size, distance in candidates
    ]
    scored.sort(key=lambda hit: (hit.score, hit.listing_id))
    return SimilarResult(subject, rule, None, scored[:limit], len(scored))
