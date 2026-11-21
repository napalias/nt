"""Keeps the stored keyword score current (connected in `PersonalConfig.ready`).

- A listing is saved: score it when it is new, or when a text it is folded from was written.
  The scrapers save through `update_or_create`, which passes `update_fields`; a save that only
  touches `last_seen_at` or the price costs nothing here.
- A rule is created, changed, switched off or deleted in the admin: score everything again.

Scoring is a ranking detail. It must never take down the write path of the scrapers or the
owner's own save, so every failure is logged and swallowed.
"""

from __future__ import annotations

import logging
from typing import Any

from django.db import transaction
from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver

from apps.listings.models import SEARCH_TEXT_FIELDS, Listing
from apps.personal.models import KeywordRule
from apps.personal.scoring import rescore_all, rescore_listing

logger = logging.getLogger(__name__)

_TEXT_FIELDS = frozenset(SEARCH_TEXT_FIELDS) | {"search_text"}


def _text_may_have_changed(created: bool, update_fields: frozenset[str] | None) -> bool:
    # update_fields=None is a full save: anything may have changed, so look. A partial save
    # matters only when it writes one of the texts (Listing.save adds search_text then).
    return created or update_fields is None or bool(_TEXT_FIELDS & set(update_fields))


@receiver(post_save, sender=Listing, dispatch_uid="personal_rescore_listing")
def rescore_saved_listing(
    sender: type[Listing],
    instance: Listing,
    created: bool,
    raw: bool = False,
    update_fields: frozenset[str] | None = None,
    **kwargs: Any,
) -> None:
    if raw or not _text_may_have_changed(created, update_fields):
        return
    if created and (instance.keyword_score or instance.keyword_hits):
        return  # the row came with its own score (a fixture, a copy): trust it
    try:
        # A savepoint, so a database error here cannot poison the caller's transaction.
        with transaction.atomic():
            rescore_listing(instance)
    except Exception:
        logger.exception("Keyword scoring failed for listing %s; the save is kept", instance.pk)


@receiver(post_save, sender=KeywordRule, dispatch_uid="personal_rescore_on_rule_save")
@receiver(post_delete, sender=KeywordRule, dispatch_uid="personal_rescore_on_rule_delete")
def rescore_everything(sender: type[KeywordRule], **kwargs: Any) -> None:
    if kwargs.get("raw"):
        return
    try:
        rescore_all()
    except Exception:
        logger.exception("Re-scoring after a keyword rule change failed; the rule is kept")
