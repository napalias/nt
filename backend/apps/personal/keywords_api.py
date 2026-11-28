"""Keyword scoring rules, mounted at /api/keywords/: list, add, edit and switch off the words
that rank ads higher or lower (apps/personal/scoring.py).

A rule is a set of word stems and a weight. The owner's rules are never deleted: switching
one off is `is_active=false`. Creating, editing or switching off a rule re-scores every ad
(apps/personal/signals.py), so the stored `keyword_score` is right when the response is sent.
"""

from __future__ import annotations

import math

from django.conf import settings
from django.db.models import Count, Q, QuerySet
from django.shortcuts import get_object_or_404
from ninja import Router, Schema, Status
from ninja.errors import HttpError
from pydantic import Field, field_validator

from apps.listings.models import Listing
from apps.listings.textnorm import fold
from apps.personal.models import KeywordRule
from apps.personal.queries import word_start_regex
from apps.personal.scoring import rescore_all

router = Router(tags=["keywords"])

DUPLICATE_LABEL = "Taisyklė tokiu pavadinimu jau yra."


# --- Validation -------------------------------------------------------------------------------


def clean_label(value: str) -> str:
    label = " ".join(value.split())
    if not label:
        raise ValueError("Pavadinimas negali būti tuščias.")
    if len(label) > 100:
        raise ValueError("Pavadinimas per ilgas (daugiausia 100 simbolių).")
    return label


def clean_terms(values: list[str]) -> list[str]:
    """Folded stems, blanks dropped, duplicates removed, order kept. Raises ValueError (which
    pydantic turns into a 422) when none is left, one is too short or too long, or there are
    too many."""
    terms = list(dict.fromkeys(term for term in (fold(value) for value in values) if term))
    if not terms:
        raise ValueError("Reikia bent vieno žodžio kamieno.")
    if len(terms) > settings.KEYWORD_MAX_TERMS:
        raise ValueError(f"Per daug kamienų (daugiausia {settings.KEYWORD_MAX_TERMS}).")
    for term in terms:
        if len(term) < settings.KEYWORD_MIN_TERM_LENGTH:
            raise ValueError(
                f"Kamienas „{term}“ per trumpas (bent {settings.KEYWORD_MIN_TERM_LENGTH} raidės)."
            )
        if len(term) > settings.KEYWORD_MAX_TERM_LENGTH:
            raise ValueError(
                f"Kamienas „{term[:20]}…“ per ilgas (daugiausia "
                f"{settings.KEYWORD_MAX_TERM_LENGTH} simbolių)."
            )
        if not any(ch.isalnum() for ch in term):
            raise ValueError(f"Kamienas „{term}“ neturi raidžių ar skaitmenų.")
    return terms


def clean_weight(value: float) -> float:
    limit = settings.KEYWORD_WEIGHT_LIMIT
    if not math.isfinite(value) or abs(value) > limit:
        raise ValueError(f"Svoris turi būti nuo {-limit:g} iki {limit:g}.")
    return float(value)


# --- Schemas ----------------------------------------------------------------------------------


class KeywordRuleIn(Schema):
    label: str = Field(description="Clear Lithuanian name, unique (case ignored).")
    terms: list[str] = Field(description="Word stems; folded, de-duplicated, 3+ characters.")
    weight: float = Field(default=1.0, description="Positive ranks higher, negative lower.")
    is_active: bool = True

    _label = field_validator("label")(clean_label)
    _terms = field_validator("terms")(clean_terms)
    _weight = field_validator("weight")(clean_weight)


class KeywordRulePatch(Schema):
    """Only the fields sent change. `null` is not a value for any of them."""

    label: str | None = None
    terms: list[str] | None = None
    weight: float | None = None
    is_active: bool | None = None

    @field_validator("label", "terms", "weight", "is_active", mode="before")
    @classmethod
    def _not_null(cls, value: object) -> object:
        if value is None:
            raise ValueError("Lauko negalima nustatyti į null.")
        return value

    _label = field_validator("label")(clean_label)
    _terms = field_validator("terms")(clean_terms)
    _weight = field_validator("weight")(clean_weight)


class KeywordRuleOut(Schema):
    id: int
    label: str
    terms: list[str]
    weight: float
    is_active: bool
    match_count: int = Field(description="Active ads this rule matches right now.")


class KeywordPreviewIn(Schema):
    terms: list[str]

    _terms = field_validator("terms")(clean_terms)


class KeywordSample(Schema):
    id: int
    title: str


class KeywordPreviewOut(Schema):
    count: int = Field(description="Active ads the stems match.")
    samples: list[KeywordSample] = Field(description="Up to 10 of them, newest first.")


class RescoreOut(Schema):
    listings: int = Field(description="Ads looked at.")
    changed: int = Field(description="Ads whose score or hits changed.")
    rules: int = Field(description="Active rules used.")


# --- Helpers ----------------------------------------------------------------------------------


def _matching_ads(terms: list[str]) -> QuerySet[Listing]:
    """Active ads whose text a rule with these stems matches: the same word-start regex the
    list filters use, in the database."""
    ads = Listing.objects.filter(is_active=True)
    try:
        return ads.filter(search_text__regex=word_start_regex(terms))
    except ValueError:  # no usable stems: matches nothing
        return ads.none()


def _match_counts(rules: list[KeywordRule]) -> dict[int, int]:
    """Active ads each rule matches (the _matching_ads regex), every rule in one aggregate
    query: one pass over the ads, not one per rule. A rule with no usable stems matches 0."""
    counts: dict[str, Count] = {}
    for rule in rules:
        try:
            regex = word_start_regex(rule.terms)
        except ValueError:
            continue
        counts[f"rule_{rule.pk}"] = Count("pk", filter=Q(search_text__regex=regex))
    totals = Listing.objects.filter(is_active=True).aggregate(**counts) if counts else {}
    return {rule.pk: totals.get(f"rule_{rule.pk}", 0) for rule in rules}


def _out(rule: KeywordRule, match_count: int | None = None) -> KeywordRuleOut:
    if match_count is None:
        match_count = _match_counts([rule])[rule.pk]
    return KeywordRuleOut(
        id=rule.pk,
        label=rule.label,
        terms=list(rule.terms),
        weight=rule.weight,
        is_active=rule.is_active,
        match_count=match_count,
    )


def _check_label_free(label: str, *, exclude_pk: int | None = None) -> None:
    taken = KeywordRule.objects.filter(label__iexact=label)
    if exclude_pk is not None:
        taken = taken.exclude(pk=exclude_pk)
    if taken.exists():
        raise HttpError(422, DUPLICATE_LABEL)


# --- Endpoints --------------------------------------------------------------------------------


@router.get("/", response=list[KeywordRuleOut])
def list_rules(request, include_inactive: bool = False) -> list[KeywordRuleOut]:
    """The rules, heaviest first. Switched-off rules only with `include_inactive=true`."""
    rules = KeywordRule.objects.all()
    if not include_inactive:
        rules = rules.filter(is_active=True)
    listed = list(rules)
    counts = _match_counts(listed)
    return [_out(rule, counts[rule.pk]) for rule in listed]


@router.post("/", response={201: KeywordRuleOut})
def create_rule(request, payload: KeywordRuleIn):
    """Add a rule and re-score every ad."""
    _check_label_free(payload.label)
    rule = KeywordRule.objects.create(
        label=payload.label,
        terms=payload.terms,
        weight=payload.weight,
        is_active=payload.is_active,
    )
    return Status(201, _out(rule))


@router.post("/preview", response=KeywordPreviewOut)
def preview_terms(request, payload: KeywordPreviewIn) -> KeywordPreviewOut:
    """Test stems before saving them: how many active ads match, and a few titles."""
    ads = _matching_ads(payload.terms)
    samples = ads.order_by("-scraped_at", "-pk").values("id", "title")[
        : settings.KEYWORD_PREVIEW_SAMPLES
    ]
    return KeywordPreviewOut(
        count=ads.count(), samples=[KeywordSample(**sample) for sample in samples]
    )


@router.post("/rescore", response=RescoreOut)
def rescore(request) -> dict[str, int]:
    """Re-score every ad now. Rule changes already do this; use it after a bulk import."""
    return rescore_all()


@router.patch("/{rule_id}", response=KeywordRuleOut)
def update_rule(request, rule_id: int, payload: KeywordRulePatch) -> KeywordRuleOut:
    """Change a rule, or switch it off with `is_active=false`. There is no delete."""
    rule = get_object_or_404(KeywordRule, pk=rule_id)
    changes = payload.model_dump(exclude_unset=True)
    if "label" in changes:
        _check_label_free(changes["label"], exclude_pk=rule.pk)
    for field, value in changes.items():
        setattr(rule, field, value)
    rule.save()
    return _out(rule)
