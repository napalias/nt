"""Facts the feed rows derive from what is stored: labels for the land, utility and stage
codes, days on market, and the ad's price cuts.

Kept apart from the feed so other readers (market context, export, the digest) compute the
same numbers. The price facts are two subqueries on the page query (`annotate_price_facts`),
so a page costs no extra query; `price_facts_for` falls back to one query for listings that
were fetched without them."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from django.db.models import (
    Count,
    F,
    IntegerField,
    OuterRef,
    QuerySet,
    Subquery,
    TextChoices,
    Value,
)
from django.db.models.functions import Coalesce

from apps.listings.models import Listing, PriceChange
from apps.personal.models import ListingMark

# --- Labels -----------------------------------------------------------------------------------


def _label(choices: type[TextChoices], code: str) -> str:
    """The Lithuanian label of a code; "" for no code, the code itself when unknown (the
    writer of a code may be newer than this reader)."""
    if not code:
        return ""
    try:
        return choices(code).label
    except ValueError:
        return code


def land_purpose_label(code: str) -> str:
    return _label(Listing.LandPurpose, code)


def stage_label(code: str) -> str:
    return _label(ListingMark.Stage, code)


def utility_codes(stored: object) -> list[str]:
    """Listing.utilities as a list of strings, whatever the JSON column holds."""
    if not isinstance(stored, list):
        return []
    return [str(code) for code in stored]


def utility_labels(codes: Iterable[str]) -> list[str]:
    return [_label(Listing.Utility, code) for code in codes]


# --- Days on market ---------------------------------------------------------------------------


def days_on_market(members: Sequence[Listing], now: datetime) -> int:
    """Whole days from the property's first sighting on any portal until now, or, when none
    of its listings is active any more, until the last of them went inactive (its last
    sighting when that was not recorded). `members` is the property's listings."""
    start = min(m.first_seen_at for m in members)
    if any(m.is_active for m in members):
        end = now
    else:
        end = max(m.inactive_since or m.last_seen_at for m in members)
    return max(0, (end - start).days)


# --- Price cuts -------------------------------------------------------------------------------


def _drop_count(listing_ref: OuterRef) -> QuerySet:
    return (
        PriceChange.objects.filter(
            listing_id=listing_ref,
            old_price__isnull=False,
            new_price__isnull=False,
            new_price__lt=F("old_price"),
        )
        .order_by()
        .annotate(group=Value(1))
        .values("group")
        .annotate(n=Count("pk"))
        .values("n")
    )


def _first_known_price(listing_ref: OuterRef) -> QuerySet:
    # The first row is normally the first sighting (old_price None, new_price the price); a
    # history that starts with a change starts from that change's old price.
    return (
        PriceChange.objects.filter(listing_id=listing_ref)
        .annotate(known=Coalesce("old_price", "new_price"))
        .filter(known__isnull=False)
        .order_by("changed_at", "pk")
        .values("known")[:1]
    )


def annotate_price_facts(qs: QuerySet[Listing]) -> QuerySet[Listing]:
    """Adds `price_drop_count` (recorded changes to a lower price) and `first_known_price`
    (the earliest recorded price, None without history), from the listing's own history."""
    return qs.annotate(
        price_drop_count=Coalesce(
            Subquery(_drop_count(OuterRef("pk")), output_field=IntegerField()), 0
        ),
        first_known_price=Subquery(_first_known_price(OuterRef("pk"))),
    )


@dataclass(frozen=True)
class PriceFacts:
    drop_count: int
    first_known_price: Decimal | None


def price_facts_for(listings: Sequence[Listing]) -> dict[int, PriceFacts]:
    """listing id -> its price facts, read from `annotate_price_facts` when the instance has
    them; the rest in one query."""
    facts: dict[int, PriceFacts] = {}
    missing = []
    for listing in listings:
        if hasattr(listing, "price_drop_count"):
            facts[listing.pk] = PriceFacts(listing.price_drop_count, listing.first_known_price)
        else:
            missing.append(listing.pk)
    if missing:
        rows = annotate_price_facts(Listing.objects.filter(pk__in=missing)).values_list(
            "pk", "price_drop_count", "first_known_price"
        )
        facts.update({pk: PriceFacts(count, first) for pk, count, first in rows})
    for listing_id in missing:
        facts.setdefault(listing_id, PriceFacts(0, None))  # gone since the page was read
    return facts


def total_drop_pct(first_price: Decimal | None, price: Decimal | None) -> float | None:
    """How far the price is below the first known one, in per cent with one decimal; None
    when either is unknown or the price is not lower."""
    if first_price is None or price is None or first_price <= 0 or price >= first_price:
        return None
    return round(float((first_price - price) / first_price * 100), 1)
