"""Per-source health (SourceState) and the run-level retry policy.

ScrapeRun is the history; SourceState is the one-row-per-source answer to "is it working, and
when may it be tried again?". The state is a pure function of the source's finished runs, so
`refresh_state` can rebuild it at any time and calling it twice changes nothing.

Health is judged per target (house, plot, ...: Source.targets), from each target's latest
finished run (a run that is still going says nothing yet):

    paused    the source is off the beat schedule in the registry (whatever its runs say)
    blocked   the latest run was blocked or needs a person (captcha, login, robots, 403/429)
    failing   SCAN_FAILING_AFTER failures in a row, or the last two runs both empty
    degraded  partial; a single failure (a retry is usually queued); ok right after failures
    healthy   ok, and the run before it was not a failure
    unknown   never ran

The source's state is its worst target's (blocked > failing > degraded > healthy > unknown):
with SCAN_PROPERTY_TYPES=house,plot the plot crawl runs after the house crawl, so the source's
newest run alone would let a good plot run hide a house target that is blocked every day. Only
the targets the source scans under SCAN_PROPERTY_TYPES count; a run with no property type (an
old row, a gov crawl, a hand-started crawl of a spider without targets) counts for every
target. The stored fields stay the source's: health, consecutive_failures, last_ok_at and
last_error are the worst target's, and last_error starts with that target's name ("Namas: ")
when the source scans several; last_run_at is the source's newest finished run.

A failure is a run that saved nothing: failed, empty or blocked. Partial and ok runs end a
streak. `run_spider` calls `record_run` after every crawl. Crawls started by hand with
`scrapy crawl` never go through it, so `sync_states` (the health read) notices a finished run
the state has not seen and rebuilds from the runs.

`retry_delay` is the run-level retry policy run_spider follows; `set_backoff` and
`clear_backoff` keep `SourceState.backoff_until` ("no automatic run before this") in step with
the retries and catch-up scans that are queued.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import Q, QuerySet
from django.utils import timezone

from apps.listings.models import Listing, ScrapeRun, SourceState
from apps.listings.scrub import scrub_text
from apps.listings.sources import SOURCES, Source, Target, get_source

logger = logging.getLogger(__name__)

Health = SourceState.Health
Status = ScrapeRun.Status

# Which target's state stands for the source: the highest. Paused is the source's, not a
# target's (every target is paused at once).
HEALTH_RANK = {
    Health.UNKNOWN: 0,
    Health.HEALTHY: 1,
    Health.DEGRADED: 2,
    Health.FAILING: 3,
    Health.BLOCKED: 4,
    Health.PAUSED: 5,
}

# What a finished run counts as for health.
OK, PARTIAL, EMPTY, FAILED, BLOCKED = "ok", "partial", "empty", "failed", "blocked"
FAILURE_OUTCOMES = frozenset({EMPTY, FAILED, BLOCKED})
FAILURE_STATUSES = (Status.EMPTY, Status.FAILED, Status.BLOCKED)

LAST_ERROR_CHARS = 200  # SourceState.last_error max_length


def outcome(run: ScrapeRun) -> str:
    """What one finished run means for health. Needing a person beats every status."""
    if run.needs_human or run.status == Status.BLOCKED:
        return BLOCKED
    if run.status == Status.FAILED:
        return FAILED
    if run.status == Status.EMPTY:
        return EMPTY
    if run.status == Status.PARTIAL:
        return PARTIAL
    if run.status == Status.OK:
        return OK
    raise ValueError(f"Run {run.pk} is still {run.status}; only finished runs have an outcome")


def health_of(latest: str | None, previous: str | None, failures: int, paused: bool) -> str:
    """The health for the latest outcome, the one before it, and the failures in a row
    (`failures` counts `latest` itself when it is a failure)."""
    if paused:
        return Health.PAUSED
    if latest is None:
        return Health.UNKNOWN
    if latest == BLOCKED:
        return Health.BLOCKED
    if latest in FAILURE_OUTCOMES:
        if failures >= settings.SCAN_FAILING_AFTER or (latest == EMPTY and previous == EMPTY):
            return Health.FAILING
        return Health.DEGRADED
    if latest == PARTIAL or previous in FAILURE_OUTCOMES:
        return Health.DEGRADED
    return Health.HEALTHY


def short_error(run: ScrapeRun) -> str:
    """One line on what went wrong in a run, for the dashboard (Lithuanian): status, reason,
    block kind, counts and the last ERROR line of its log. Contact data scrubbed, at most
    200 chars."""
    # Lithuanian, like the page. The finish reason is a Scrapy/exit code and the log line is
    # the crawl's own English; both stay as recorded. The fixed part (status, reason, block,
    # counts) is at most about 180 characters even with 64-character reasons, so only the
    # log line is ever cut.
    parts = [run.get_status_display()]
    if run.finish_reason and run.finish_reason != "finished":
        parts.append(run.finish_reason)
    if run.block_kind:
        parts.append(run.get_block_kind_display())
    if run.needs_human:
        parts.append("reikia žmogaus")
    head = ", ".join(parts)
    counts = f"išsaugota {run.items_saved}, atmesta {run.items_dropped}, klaidų {run.errors}"
    error_lines = [line for line in run.log_tail.splitlines() if "ERROR" in line]
    detail = f" | {error_lines[-1].strip()}" if error_lines else ""
    return scrub_text(f"{head} ({counts}){detail}")[:LAST_ERROR_CHARS]


def _finished_runs(spider: str):
    return ScrapeRun.objects.filter(spider=spider).exclude(status=Status.RUNNING)


def _when(run: ScrapeRun) -> datetime:
    return run.finished_at or run.started_at


def _registry_source(spider: str) -> Source | None:
    try:
        return get_source(spider)
    except ValueError:  # a spider that left the registry still keeps its row
        return None


def _paused(spider: str) -> bool:
    source = _registry_source(spider)
    return source is not None and not source.enabled


def runs_of_target(runs: QuerySet[ScrapeRun], property_type: str) -> QuerySet[ScrapeRun]:
    """The runs among `runs` that scanned the target of `property_type`. A run that recorded
    no property type (an old row, a gov crawl, a spider without targets) counts for every
    target: nothing says which one it scanned."""
    return runs.filter(Q(property_type=property_type) | Q(property_type=""))


def scanned_targets(source: Source) -> tuple[Target, ...]:
    """The targets `source` scans under settings.SCAN_PROPERTY_TYPES. An unknown type there
    fails run_spider loudly; the health read logs it and judges the source as one whole."""
    try:
        return source.active_targets(settings.SCAN_PROPERTY_TYPES)
    except ValueError:
        logger.exception("SCAN_PROPERTY_TYPES is not valid; judging %s as one", source.spider)
        return ()


def target_label(property_type: str) -> str:
    """A target's name for the owner (Lithuanian, like the page): "Namas", "Sklypas"."""
    return Listing.PropertyType(property_type).label if property_type else ""


def _scope_fields(finished: QuerySet[ScrapeRun], paused: bool) -> dict:
    """Health fields of one scope (a target's runs, or a whole source's), plus its latest
    finished run under "latest"."""
    finished = finished.order_by("-started_at", "-pk")
    latest_two = list(finished[:2])
    latest = latest_two[0] if latest_two else None
    previous = latest_two[1] if len(latest_two) > 1 else None
    last_ok = finished.filter(status=Status.OK, needs_human=False).first()
    # The streak: finished runs after the latest one that saved something (ok or partial).
    last_good = finished.filter(status__in=(Status.OK, Status.PARTIAL), needs_human=False).first()
    streak = finished.filter(status__in=FAILURE_STATUSES) | finished.filter(needs_human=True)
    if last_good is not None:
        streak = streak.filter(started_at__gt=last_good.started_at)
    failures = streak.count()

    latest_outcome = outcome(latest) if latest else None
    previous_outcome = outcome(previous) if previous else None
    return {
        "health": health_of(latest_outcome, previous_outcome, failures, paused),
        "consecutive_failures": min(failures, 32767),  # PositiveSmallIntegerField
        "last_ok_at": _when(last_ok) if last_ok else None,
        "last_error": short_error(latest) if latest and latest_outcome != OK else "",
        "latest": latest,
    }


def compute(spider: str) -> dict:
    """SourceState field values for `spider`, from its finished runs: its worst target's
    state (see the module docstring), and its newest finished run as last_run_at."""
    finished = _finished_runs(spider)
    paused = _paused(spider)
    source = _registry_source(spider)
    targets = scanned_targets(source) if source is not None else ()
    if targets:
        scopes = [_scope_fields(runs_of_target(finished, t.property_type), paused) for t in targets]
    else:  # not in the registry, or no valid target: the source as one whole
        scopes = [_scope_fields(finished, paused)]
    # max() keeps the first of equals: on a tie the earlier target in the registry speaks.
    worst = max(scopes, key=lambda s: (HEALTH_RANK[s["health"]], s["consecutive_failures"]))
    latest = worst.pop("latest")
    if len(targets) > 1 and worst["last_error"] and latest.property_type:
        label = target_label(latest.property_type)
        worst["last_error"] = f"{label}: {worst['last_error']}"[:LAST_ERROR_CHARS]
    newest = finished.order_by("-started_at", "-pk").first()
    return {**worst, "last_run_at": _when(newest) if newest else None}


def refresh_state(spider: str) -> SourceState:
    """Rebuild one source's state from its runs and save it (the row is created if needed).
    The row is locked meanwhile, so two writers never interleave."""
    with transaction.atomic():
        state, _ = SourceState.objects.select_for_update().get_or_create(spider=spider)
        fields = compute(spider)
        for name, value in fields.items():
            setattr(state, name, value)
        state.save(update_fields=[*fields, "updated_at"])
    return state


def record_run(run: ScrapeRun) -> SourceState:
    """Bring the source's state up to date after `run` finished. Called by run_spider."""
    return refresh_state(run.spider)


def _is_stale(state: SourceState | None, spider: str) -> bool:
    latest = _finished_runs(spider).order_by("-started_at", "-pk").first()
    if state is None:
        return True
    if latest is not None and _when(latest) != state.last_run_at:
        return True  # a run this state has not seen (a hand-started crawl, a stale sweep)
    return (state.health == Health.PAUSED) != _paused(spider)  # the registry changed


def sync_states() -> dict[str, SourceState]:
    """The state of every registry source, rebuilt first where it is behind its runs or the
    registry. This is the health read: it catches up runs that never called record_run."""
    spiders = [source.spider for source in SOURCES]
    states = {state.spider: state for state in SourceState.objects.filter(spider__in=spiders)}
    for source in SOURCES:
        if _is_stale(states.get(source.spider), source.spider):
            states[source.spider] = refresh_state(source.spider)
    return states


# --- Page cap ----------------------------------------------------------------------------


def capped_scans(spider: str) -> list[dict]:
    """Where the source's latest scans were cut at `max_pages`, per property type.

    A walk cut at the cap is not complete, so removed-ad detection counts nothing for that scan
    (apps/listings/lifecycle.py): ads that vanish from the site are not noticed. Nothing else
    shows that, hence this. Returns one dict per property type whose latest scheduled scans, in
    a row, were cut at least settings.SCAN_CAP_WARN_AFTER times: property_type, scans_in_row,
    max_pages (the cap that scan ran with, None if unrecorded) and last_scan_at.

    Per run, newest first: cut (ScrapeRun.walk_stats) adds one; a complete walk or a row from
    before walk_stats ends the count (nothing is known past it); a walk that failed or found an
    empty first page says nothing about the cap and is skipped; hand-started scans are ignored
    (a debug run with `-a max_pages=1` is cut on purpose)."""
    runs = (
        _finished_runs(spider)
        .filter(trigger=ScrapeRun.Trigger.BEAT)
        .order_by("-started_at", "-pk")
        .only("property_type", "started_at", "finished_at", "walk_stats", "walk_complete", "args")
    )[: settings.SCAN_CAP_LOOKBACK]
    streaks: dict[str, dict] = {}
    ended: set[str] = set()
    for run in runs:
        kind = run.property_type
        if kind in ended:
            continue
        stats = run.walk_stats or {}
        if not stats or run.walk_complete is True:
            ended.add(kind)
        elif stats.get("cut"):
            entry = streaks.setdefault(
                kind,
                {
                    "property_type": kind,
                    "scans_in_row": 0,
                    "max_pages": _int_or_none((run.args or {}).get("max_pages")),
                    "last_scan_at": _when(run),
                },
            )
            entry["scans_in_row"] += 1
    return [e for e in streaks.values() if e["scans_in_row"] >= settings.SCAN_CAP_WARN_AFTER]


def _int_or_none(value: object) -> int | None:
    try:
        return int(str(value))
    except ValueError:
        return None


# --- Run-level retries -----------------------------------------------------------------


def retry_delay(run: ScrapeRun) -> timedelta | None:
    """How long to wait before retrying `run` automatically, or None for no retry.

    Retried: a failed run (crash, timeout, non-zero exit) or an empty run that logged errors.
    Never retried: a blocked run, a run that hit any block kind or needs a person (repeating it
    is hammering), a source off the schedule, a run that was already the last retry. The n-th
    retry waits SCAN_RETRY_BASE_MINUTES * SCAN_RETRY_FACTOR ** (n - 1)."""
    retryable = run.status == Status.FAILED or (run.status == Status.EMPTY and run.errors > 0)
    if not retryable or run.needs_human or run.block_kind:
        return None
    source = _registry_source(run.spider)
    if source is None or not source.enabled:
        return None
    if run.attempt > settings.SCAN_RETRY_MAX_RETRIES:
        return None
    minutes = settings.SCAN_RETRY_BASE_MINUTES * settings.SCAN_RETRY_FACTOR ** (run.attempt - 1)
    return timedelta(minutes=minutes)


def set_backoff(spider: str, until: datetime) -> None:
    """No automatic run of `spider` before `until`: a retry or catch-up scan is queued for then."""
    with transaction.atomic():
        state, _ = SourceState.objects.select_for_update().get_or_create(spider=spider)
        state.backoff_until = until
        state.save(update_fields=["backoff_until", "updated_at"])


def clear_backoff(spider: str, now: datetime | None = None) -> None:
    """The queued automatic run is starting (or skipping): lift a backoff that is due.

    A backoff further ahead belongs to another queued run and stays (a minute of slack for
    the queue's own timing)."""
    now = now or timezone.now()
    SourceState.objects.filter(spider=spider, backoff_until__lte=now + timedelta(minutes=1)).update(
        backoff_until=None, updated_at=now
    )


def next_retry_at(state: SourceState, latest: ScrapeRun | None, now: datetime) -> datetime | None:
    """When the queued automatic retry runs: the backoff, if the latest finished run is one
    that gets retried. A backoff for a catch-up scan is not a retry."""
    if state.backoff_until is None or state.backoff_until <= now or latest is None:
        return None
    return state.backoff_until if retry_delay(latest) is not None else None
