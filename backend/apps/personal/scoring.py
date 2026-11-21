"""Keyword scoring: which of the owner's rules an ad matches, and the stored result.

An ad's `keyword_score` is the sum of the weights of the active rules it matches, and
`keyword_hits` lists those rules (`{"rule_id", "label", "weight"}`, heaviest first). Both are
stored on the row so the list can sort and page by the score in the database. This module
keeps them right; `signals.py` calls it when an ad or a rule changes.

Writes use `QuerySet.update()`, never `save()`: no `post_save` loop, and nothing else on the
row (`updated_at`, `search_text`, ...) moves.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterable, Sequence
from functools import lru_cache
from typing import Any

from django.conf import settings
from django.db import transaction

from apps.listings.models import Listing
from apps.listings.textnorm import fold
from apps.personal.models import KeywordRule
from apps.personal.queries import matches

logger = logging.getLogger(__name__)

Hit = dict[str, Any]


@lru_cache(maxsize=512)
def _folded_stems(terms: tuple[str, ...]) -> tuple[str, ...]:
    """The stems of one rule folded like `search_text`, blanks dropped. Cached: a full
    re-score asks for the same few dozen rules thousands of times."""
    return tuple(stem for stem in (fold(term) for term in terms) if stem)


def _rule_matches(search_text: str, terms: Sequence[str]) -> bool:
    stems = _folded_stems(tuple(terms))
    # A word-start match needs the stem somewhere in the text, and a substring test is far
    # cheaper than the regex: most rules miss most ads, so most regex runs are skipped.
    if not any(stem in search_text for stem in stems):
        return False
    return matches(search_text, stems)


def score_text(search_text: str, rules: Iterable[KeywordRule]) -> tuple[float, list[Hit]]:
    """The score and hits of one folded text (`Listing.search_text`) against `rules`.

    Pure. A rule matches when any of its stems starts a word of the text (`queries.matches`);
    a rule with no usable stems matches nothing, and one that is switched off is skipped. A
    rule counts once however many of its stems match. Hits are ordered by weight, heaviest
    first, then by label, so the stored JSON is the same on every run."""
    hits: list[Hit] = []
    for rule in rules:
        if not getattr(rule, "is_active", True):
            continue
        if _rule_matches(search_text or "", rule.terms or []):
            hits.append({"rule_id": rule.id, "label": rule.label, "weight": rule.weight})
    hits.sort(key=lambda hit: (-hit["weight"], hit["label"]))
    # round(): 0.1 + 0.2 must not be stored as 0.30000000000000004.
    return round(sum(hit["weight"] for hit in hits), 6), hits


def active_rules() -> list[KeywordRule]:
    """The rules that count toward scores, heaviest first (the model's ordering)."""
    return list(KeywordRule.objects.filter(is_active=True))


def rescore_listing(listing: Listing, rules: Sequence[KeywordRule] | None = None) -> bool:
    """Score one listing from its `search_text` and store it when it differs from what the
    instance holds. Updates the instance too, so a later save() of it does not write the old
    value back. Returns whether anything was written. Pass `rules` to skip the rules query."""
    rules = active_rules() if rules is None else rules
    score, hits = score_text(listing.search_text, rules)
    if score == listing.keyword_score and hits == listing.keyword_hits:
        return False
    Listing.objects.filter(pk=listing.pk).update(keyword_score=score, keyword_hits=hits)
    listing.keyword_score = score
    listing.keyword_hits = hits
    return True


def rescore_all(*, only_active: bool = False, batch_size: int | None = None) -> dict[str, int]:
    """Re-score every listing (only the active ones with `only_active`) against the active
    rules, in keyset-paged batches. Writes only rows whose score or hits change, one UPDATE
    per distinct result per batch (most rows share "0, no hits"). Returns
    `{"listings": scanned, "changed": written, "rules": active rule count}`."""
    size = batch_size or settings.KEYWORD_RESCORE_BATCH_SIZE
    rules = active_rules()
    rows = Listing.objects.order_by("pk").values_list(
        "pk", "search_text", "keyword_score", "keyword_hits"
    )
    if only_active:
        rows = rows.filter(is_active=True)

    scanned = changed = 0
    last_pk = 0
    while True:
        batch = list(rows.filter(pk__gt=last_pk)[:size])
        if not batch:
            break
        last_pk = batch[-1][0]
        # (score, hits as sorted JSON) -> (hits, ids that get it)
        groups: dict[tuple[float, str], tuple[list[Hit], list[int]]] = {}
        for pk, text, old_score, old_hits in batch:
            score, hits = score_text(text, rules)
            if score != old_score or hits != (old_hits or []):
                key = (score, json.dumps(hits, sort_keys=True))
                groups.setdefault(key, (hits, []))[1].append(pk)
        with transaction.atomic():
            for (score, _), (hits, ids) in groups.items():
                Listing.objects.filter(pk__in=ids).update(keyword_score=score, keyword_hits=hits)
                changed += len(ids)
        scanned += len(batch)
    return {"listings": scanned, "changed": changed, "rules": len(rules)}
