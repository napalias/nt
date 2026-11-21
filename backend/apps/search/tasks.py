"""Celery tasks of the search app: the daily digest.

The old every-30-minutes saved-search e-mail (`notify_saved_searches`) is gone: the digest
replaces it (item 15). Its stale beat row is pruned at beat start (config/celery.py).
"""

from __future__ import annotations

import logging

from celery import shared_task
from django.conf import settings
from django.utils import timezone

from apps.search import alerts
from apps.search.digest import send_digest

logger = logging.getLogger(__name__)


@shared_task
def send_instant_alerts() -> dict:
    """The every-few-minutes beat entry: announce new ads that match a filter with the instant
    alert on. `run_instant_alerts` never raises for a delivery failure; the guard here is for
    anything unforeseen, so the worker never dies on it."""
    try:
        result = alerts.run_instant_alerts()
    except Exception as exc:
        logger.exception("Instant alerts crashed")
        return {"status": "error", "detail": f"{type(exc).__name__}: {exc}", "announced": 0}
    if result["status"] not in {"nothing", "no_filters"}:
        logger.info(
            "Instant alerts: %s (%s ads) %s",
            result["status"],
            result["announced"],
            result["detail"],
        )
    return result


@shared_task
def send_daily_digest() -> dict:
    """The once-a-day beat entry. Sends nothing a channel already got today."""
    result = send_digest()
    logger.info("Daily digest: %s", result["status"])
    return result


@shared_task
def send_digest_if_due() -> dict:
    """Hourly catch-up for a laptop that was asleep at DIGEST_HOUR: once the local hour has
    come, send today's digest if a channel has not had it yet. Cheap when all are done."""
    now = timezone.now()
    if timezone.localtime(now).hour < settings.DIGEST_HOUR:
        return {"status": "too_early", "dry_run": False, "channels": {}, "preview": ""}
    result = send_digest(now)
    if result["status"] != "skipped":
        logger.info("Digest catch-up: %s", result["status"])
    return result
