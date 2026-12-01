"""Scans the owner starts by hand on /scans: one source, or every source on the schedule.

A scan is queued as `run_spider(name)` with the manual trigger, so it takes the same road as a
scheduled one (the router picks the worker, the run is recorded, health is updated) and is
never skipped for a recent run. Each worker runs one crawl at a time, so "all" queues them
one after another on each worker; the per-site delays still hold.

A source is not queued twice: while one of its runs is going, or while a hand-queued scan
waits for its worker (`SourceState.manual_queued_at`, until a run of the source starts after
it, at most settings.SCAN_MANUAL_QUEUED_MAX_HOURS). Only sources on the schedule can be
started: a paused source is paused for a reason its note gives.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.listings.models import ScrapeRun, SourceState
from apps.listings.sources import SOURCES, Source, State


class Skip(StrEnum):
    NONE = ""
    RUNNING = "running"  # a run of the source is going now
    QUEUED = "queued"  # a hand-queued scan still waits for its worker
    NOT_SCHEDULED = "not_scheduled"  # paused, not built, or behind a login


@dataclass(frozen=True)
class Outcome:
    spider: str
    queued: bool
    skip: Skip


def running_since(source: Source, now: datetime) -> datetime | None:
    """When the run of the source that is going now started, if one is. A row older than the
    source's time limit is a dead one waiting to be closed (tasks.close_dead_runs)."""
    run = (
        ScrapeRun.objects.filter(
            spider=source.spider,
            status=ScrapeRun.Status.RUNNING,
            started_at__gte=now - timedelta(seconds=source.timeout_s),
        )
        .order_by("started_at")
        .first()
    )
    return run.started_at if run else None


def waiting_since(state: SourceState | None, now: datetime) -> datetime | None:
    """When a hand-queued scan that has not started yet was queued, if one waits."""
    at = state.manual_queued_at if state else None
    if at is None or at < now - timedelta(hours=settings.SCAN_MANUAL_QUEUED_MAX_HOURS):
        return None
    started = ScrapeRun.objects.filter(spider=state.spider, started_at__gte=at).exists()
    return None if started else at


def can_start(source: Source) -> bool:
    return source.state == State.SCHEDULED


def queue(source: Source, now: datetime | None = None) -> Outcome:
    """Queue one scan of `source` unless it is running or already waiting."""
    from apps.listings.tasks import run_spider  # tasks imports much; keep this module light

    now = now or timezone.now()
    if not can_start(source):
        return Outcome(source.spider, False, Skip.NOT_SCHEDULED)
    with transaction.atomic():
        # The row lock makes two quick clicks queue one scan, not two.
        state, _ = SourceState.objects.select_for_update().get_or_create(spider=source.spider)
        if running_since(source, now) is not None:
            return Outcome(source.spider, False, Skip.RUNNING)
        if waiting_since(state, now) is not None:
            return Outcome(source.spider, False, Skip.QUEUED)
        state.manual_queued_at = now
        state.save(update_fields=["manual_queued_at", "updated_at"])
        transaction.on_commit(lambda: run_spider.delay(source.spider))
    return Outcome(source.spider, True, Skip.NONE)


def queue_all(now: datetime | None = None) -> list[Outcome]:
    """Queue a scan of every source on the schedule (sources that cannot start are left out)."""
    now = now or timezone.now()
    return [queue(source, now) for source in SOURCES if can_start(source)]
