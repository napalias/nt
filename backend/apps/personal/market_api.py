"""Market context and similar ads, mounted at /api/market/. The rule and the numbers are
explained in apps/personal/market.py; this module only turns them into responses."""

from __future__ import annotations

from decimal import Decimal
from typing import Literal

from django.conf import settings
from django.shortcuts import get_object_or_404
from ninja import Field, Router, Schema
from ninja.errors import HttpError

from apps.listings.models import Listing
from apps.personal import market
from apps.personal.facts import annotate_price_facts
from apps.personal.feed import _HEAVY_FIELDS, LIST_PHOTOS, _rows, feed_queryset, resolve_context
from apps.personal.schemas import ErrorOut, FeedFilters, FeedListingOut

router = Router(tags=["market"])


class MarketRuleOut(Schema):
    """What "similar" meant for this answer, from the settings and the ad's own size."""

    text: str = Field(description="The rule in plain Lithuanian words")
    radius_m: int
    size_tolerance_pct: float
    min_sample: int
    verdict_band_pct: float = Field(
        description="The verdict is 'similar' while the difference from the median is inside "
        "plus or minus this"
    )
    basis: Literal["living_area", "plot_area"] = Field(
        description="What size is compared: living area, or plot size for a plot"
    )
    size_unit: str = Field(description="'m²' or 'a'")
    size_min: float | None = Field(description="Lowest comparable size; None without a size")
    size_max: float | None


class MarketContextOut(Schema):
    listing_id: int
    status: Literal["ok", "not_enough", "cannot_compare"] = Field(
        description="ok: the numbers and verdict are given; not_enough: fewer similar ads than "
        "the minimum, only the count; cannot_compare: the ad lacks a price or a size"
    )
    verdict: Literal["cheaper", "similar", "dearer"] | None = Field(
        description="Only when status is ok"
    )
    reason: Literal["no_price", "no_size"] | None = Field(
        description="Why the ad cannot be compared; only when status is cannot_compare"
    )
    reason_text: str = Field(description="The reason in Lithuanian; '' when there is none")
    unit: str = Field(description="Unit of the price per size: '€/m²', '€/a'; 'per mėn.' for rent")
    value: float | None = Field(description="This ad's price per size, 2 decimals")
    median: float | None
    q1: float | None = Field(description="First quartile of the comparables")
    q3: float | None = Field(description="Third quartile of the comparables")
    difference_pct: float | None = Field(
        description="This ad against the median, per cent, 1 decimal; negative is cheaper"
    )
    sample_size: int = Field(description="Similar ads found, also below the minimum")
    min_sample: int
    rule: MarketRuleOut
    subject_location_approximate: bool = Field(
        description="The ad's pin is only a town centre, so distances to it are a guess"
    )
    approximate_comparables: int = Field(
        description="How many of the comparables have only a town-centre pin"
    )
    notes: list[str] = Field(
        description="Plain Lithuanian caveats to show with the numbers: asking prices, not sale "
        "prices, and the approximate-pin warnings"
    )


class SimilarAdOut(FeedListingOut):
    """A list item, plus how it relates to the ad it is similar to."""

    distance_m: float = Field(description="Metres from the ad asked about, on the spheroid")
    similarity_score: float = Field(
        description="0 is identical, up to 1 is far; lower is more similar (see "
        "apps/personal/market.py similarity_score)"
    )


class SimilarOut(Schema):
    listing_id: int
    limit: int
    candidates: int = Field(description="How many ads qualified, before the limit")
    reason: Literal["no_size"] | None = Field(
        description="Why nothing can be matched: the ad has no size"
    )
    reason_text: str
    rule: MarketRuleOut
    results: list[SimilarAdOut] = Field(description="Most similar first")


def _float(value: Decimal | None, digits: int) -> float | None:
    return None if value is None else round(float(value), digits)


def _rule_out(subject: market.Subject, rule: market.Rule) -> MarketRuleOut:
    if subject.size is not None and subject.size > 0:
        low, high = market.size_window(subject.size, rule)
    else:
        low = high = None
    return MarketRuleOut(
        text=market.rule_text(subject, rule),
        radius_m=rule.radius_m,
        size_tolerance_pct=float(rule.size_tolerance_pct),
        min_sample=rule.min_sample,
        verdict_band_pct=float(rule.band_pct),
        basis=subject.basis.code,
        size_unit=subject.basis.size_unit,
        size_min=_float(low, 2),
        size_max=_float(high, 2),
    )


@router.get("/context/{listing_id}", response={200: MarketContextOut, 404: ErrorOut})
def market_context(request, listing_id: int):
    """How the ad's asking price per size sits among similar ads held now. Any listing id
    works. Two queries in all: the ad and its comparables (one when it cannot be compared)."""
    listing = get_object_or_404(Listing, pk=listing_id)
    context = market.market_context(listing)
    subject = market.subject_of(listing)
    return MarketContextOut(
        listing_id=listing.pk,
        status=context.status,
        verdict=context.verdict,
        reason=context.reason,
        reason_text=market.reason_text(subject),
        unit=context.unit,
        value=_float(context.value, 2),
        median=_float(context.median, 2),
        q1=_float(context.q1, 2),
        q3=_float(context.q3, 2),
        difference_pct=_float(context.difference_pct, 1),
        sample_size=context.sample_size,
        min_sample=context.rule.min_sample,
        rule=_rule_out(subject, context.rule),
        subject_location_approximate=context.subject_approximate,
        approximate_comparables=context.approximate_comparables,
        notes=context.notes,
    )


@router.get("/similar/{listing_id}", response={200: SimilarOut, 404: ErrorOut, 422: ErrorOut})
def similar(request, listing_id: int, limit: int = settings.MARKET_SIMILAR_DEFAULT_LIMIT):
    """The closest similar ads, as list items. Left out: inactive ads, ads in a disliked area,
    ads hidden with "hide this ad", and the ad's own property. Eight queries in all: the ad,
    its candidates, then settings, the winners, sources (2), hiders and marks."""
    if not 1 <= limit <= settings.MARKET_SIMILAR_MAX_LIMIT:
        raise HttpError(422, f"limit must be from 1 to {settings.MARKET_SIMILAR_MAX_LIMIT}")
    listing = get_object_or_404(Listing, pk=listing_id)
    result = market.similar_ads(listing, limit)
    rule_out = _rule_out(result.subject, result.rule)
    reason_text = market.reason_text(result.subject) if result.reason else ""
    if not result.hits:
        return SimilarOut(
            listing_id=listing.pk,
            limit=limit,
            candidates=result.candidates,
            reason=result.reason,
            reason_text=reason_text,
            rule=rule_out,
            results=[],
        )
    # The same rows as the list: feed_queryset adds the flags and home distance (no home
    # limit: 0 means none), then the page helpers fold marks and sources in a fixed number
    # of queries.
    filters = FeedFilters(max_home_distance_m=0)
    ctx = resolve_context(filters)
    by_id = {hit.listing_id: hit for hit in result.hits}
    rank = {hit.listing_id: i for i, hit in enumerate(result.hits)}
    rows = list(
        annotate_price_facts(feed_queryset(filters, ctx).filter(pk__in=list(by_id))).defer(
            *_HEAVY_FIELDS
        )
    )
    rows.sort(key=lambda row: rank[row.pk])
    items = [
        SimilarAdOut(
            **row_fields,
            distance_m=by_id[row.pk].distance_m,
            similarity_score=by_id[row.pk].score,
        )
        for row, row_fields in zip(rows, _rows(rows, ctx, photos=LIST_PHOTOS), strict=True)
    ]
    return SimilarOut(
        listing_id=listing.pk,
        limit=limit,
        candidates=result.candidates,
        reason=None,
        reason_text="",
        rule=rule_out,
        results=items,
    )
