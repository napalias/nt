import gzip
import logging
import os
import re
import subprocess
import time
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta
from datetime import time as time_of_day
from pathlib import Path
from urllib.parse import urlsplit

import requests
from celery import shared_task
from celery.exceptions import SoftTimeLimitExceeded
from celery.schedules import crontab
from django.conf import settings
from django.db import transaction
from django.db.models import F, Q, QuerySet
from django.utils import timezone

from apps.classifier import ingest, judge
from apps.listings import channels, health
from apps.listings.blocks import TITLE_RE, classify_response
from apps.listings.models import Listing, ScrapeRun, SourceState
from apps.listings.scrape_runs import INTERRUPTED_REASON, RUN_ID_SETTING, clip_start_url
from apps.listings.scrub import scrub_text
from apps.listings.sources import (
    MIN_DELAY_S,
    SOURCES,
    FetchMode,
    Kind,
    Source,
    Target,
    crawl_command,
    get_source,
    scheduled_sources,
)

logger = logging.getLogger(__name__)

STALE_MARKERS = ["nebepasiekiamas", "skelbimas nerastas", "pašalintas iš sąrašo"]

BACKUP_DIR = Path("/app/backups")

# How much of a crawl's log the row keeps.
LOG_TAIL_LINES = 200
LOG_TAIL_CHARS = 20_000


@shared_task
def run_spider(
    name: str,
    property_type: str | None = None,
    trigger: str = ScrapeRun.Trigger.MANUAL,
    retry_of: int | None = None,
    catch_up: bool = False,
    **spider_args: object,
) -> dict:
    """Run one registry source (see apps/listings/sources.py). Triggered from celery-beat.

    Spider args, delay and timeout come from the registry; keyword args here override
    registry spider args (e.g. `run_spider("domoplius", max_pages=1)`). With no
    `property_type`, every target switched on in settings.SCAN_PROPERTY_TYPES runs, one
    crawl (and one ScrapeRun) each. `trigger` is "beat" from the schedule (config/celery.py)
    and "manual" otherwise; it is recorded, not passed to the spider. Runs on the scraper
    worker, scrapers project at /app.

    Each target is isolated: a crawl that crashes, times out or cannot start fails its own
    ScrapeRun and the next target still runs. Only a worker shutdown or the task's time limit
    stops the task. After every crawl the source's health is updated (apps/listings/health.py)
    and a failed run gets its automatic retry queued. `retry_of` makes this call that retry
    (the failed run's id; target and args come from that run). `catch_up` marks a run queued
    by catch_up_missed_scans: it crawls only the targets still due when it starts (no
    finished crawl since the scan time, none running), and skips when none is. A scheduled
    run (trigger "beat") is skipped while a retry or catch-up is queued for the source, or
    when one just started; a manual run never is.
    """
    if trigger not in ScrapeRun.Trigger.values:
        raise ValueError(f"Unknown trigger {trigger!r}; use one of {ScrapeRun.Trigger.values}")
    source = get_source(name)
    if not source.built:
        raise ValueError(f"Source {name!r} is registered but its spider is not built yet")
    if retry_of is not None:
        if property_type is not None or spider_args or catch_up:
            raise ValueError("A retry repeats its failed run; it takes no other arguments")
        return _retry(source, retry_of)

    now = timezone.now()
    if catch_up:
        health.clear_backoff(source.spider, now)  # this is the queued run, starting now
    skip = _skip_reason(source, trigger, catch_up, now)
    if skip:
        logger.info("Not running %s: %s", name, skip)
        return {"spider": name, "skipped": skip, "crawls": []}

    if property_type is None:
        targets = source.active_targets(settings.SCAN_PROPERTY_TYPES)
    else:
        targets = (source.target(property_type),)
    if catch_up:
        # Another trigger may have got there while this run waited in the queue.
        targets = _still_due(source, targets, now)
        if not targets:
            logger.info("Not running %s: scanned since the catch-up was queued", name)
            return {
                "spider": name,
                "skipped": "scanned since the catch-up was queued",
                "crawls": [],
            }

    if not targets:
        logger.warning(
            "Source %s has no target for SCAN_PROPERTY_TYPES=%s; nothing to crawl",
            name,
            settings.SCAN_PROPERTY_TYPES,
        )
    crawls = [_crawl_isolated(source, target, spider_args, trigger) for target in targets]
    return {"spider": name, "skipped": "", "crawls": crawls}


def _skip_reason(source: Source, trigger: str, catch_up: bool, now: datetime) -> str:
    """Why this automatic run must not start ("" = start it). Manual runs always start, and a
    catch-up run decides per target (`_still_due`)."""
    if catch_up or trigger != ScrapeRun.Trigger.BEAT:
        return ""
    runs = ScrapeRun.objects.filter(spider=source.spider)
    state = SourceState.objects.filter(spider=source.spider).first()
    if state is not None and state.backoff_until is not None and state.backoff_until > now:
        return f"an automatic retry or catch-up is queued for {state.backoff_until:%Y-%m-%d %H:%M}"
    window = timedelta(minutes=settings.SCAN_DUPLICATE_WINDOW_MINUTES)
    if runs.filter(trigger=ScrapeRun.Trigger.BEAT, started_at__gte=now - window).exists():
        return f"an automatic run started less than {window} ago"
    return ""


def _retry(source: Source, failed_id: int) -> dict:
    """Run a failed run's target again with the same arguments, as attempt + 1.

    Skipped when the run is gone, its target left the registry, or a newer run of the same
    target started meanwhile (it already did what the retry would do)."""
    health.clear_backoff(source.spider)  # this is the queued run, starting now
    failed = ScrapeRun.objects.filter(pk=failed_id, spider=source.spider).first()
    if failed is None:
        return {"spider": source.spider, "skipped": f"run {failed_id} not found", "crawls": []}
    try:
        target = source.target(failed.property_type or None)
    except ValueError as exc:
        return {"spider": source.spider, "skipped": str(exc), "crawls": []}
    # Hand-started crawls record no property type, so they count for every target.
    newer = (
        ScrapeRun.objects.filter(spider=source.spider, started_at__gt=failed.started_at)
        .filter(Q(property_type=failed.property_type) | Q(property_type=""))
        .exclude(pk=failed.pk)
    )
    if newer.exists():
        reason = "a newer run of this target already started"
        logger.info("Not retrying run %d of %s: %s", failed.pk, source.spider, reason)
        return {"spider": source.spider, "skipped": reason, "crawls": []}
    crawl = _crawl_isolated(
        source,
        target,
        call_overrides(source, target, failed.args),
        failed.trigger,
        attempt=failed.attempt + 1,
        retry_of=failed.retry_of_id or failed.pk,
    )
    return {"spider": source.spider, "skipped": "", "crawls": [crawl]}


def call_overrides(source: Source, target: Target, args: dict) -> dict[str, str]:
    """The call's own spider args, recovered from a run's full args: whatever differs from
    what the registry gives that target today."""
    registry = source.crawl_args(target, {})
    return {name: str(value) for name, value in args.items() if registry.get(name) != str(value)}


def _stops_task(exc: BaseException) -> bool:
    """A worker shutdown (SystemExit, KeyboardInterrupt) or the task's time limit ends the
    whole task. Every other error fails one crawl only."""
    return isinstance(exc, SoftTimeLimitExceeded) or not isinstance(exc, Exception)


def _report(target: Target, run_id: int | None) -> dict:
    return {
        "property_type": target.property_type,
        "run_id": run_id,
        "timed_out": False,
        "exit_code": None,
        "stdout_tail": "",
        "stderr_tail": "",
        "error": "",
        "retry_in_s": None,
    }


def _error_text(exc: BaseException) -> str:
    return scrub_text(f"{type(exc).__name__}: {exc}")[:200]


def _crawl_isolated(
    source: Source,
    target: Target,
    overrides: dict[str, object],
    trigger: str,
    attempt: int = 1,
    retry_of: int | None = None,
) -> dict:
    """`_crawl`, with every error short of a shutdown reported instead of raised (the
    database refusing the row, say), so one target never stops the next."""
    try:
        return _crawl(source, target, overrides, trigger, attempt=attempt, retry_of=retry_of)
    except BaseException as exc:
        if _stops_task(exc):
            raise
        logger.exception("Crawl of %s (%s) failed", source.spider, target.property_type)
        return {**_report(target, None), "error": _error_text(exc)}


def _crawl(
    source: Source,
    target: Target,
    overrides: dict[str, object],
    trigger: str,
    attempt: int = 1,
    retry_of: int | None = None,
) -> dict:
    """One `scrapy crawl` subprocess. The row exists before the crawl starts, so a crawl
    that dies early, crashes or times out still leaves a failed run with its log."""
    run = ScrapeRun.objects.create(
        spider=source.spider,
        started_at=timezone.now(),
        trigger=trigger,
        property_type=target.property_type,
        attempt=attempt,
        retry_of_id=retry_of,
        args=source.crawl_args(target, overrides),
        start_url=clip_start_url(target.start_urls[0]),  # Target guarantees one
    )
    cmd = [*crawl_command(source, target, overrides), "-s", f"{RUN_ID_SETTING}={run.pk}"]
    logger.info("Starting spider (run %d, attempt %d): %s", run.pk, attempt, " ".join(cmd))
    report = _report(target, run.pk)
    try:
        result = subprocess.run(
            cmd, cwd="/app", capture_output=True, text=True, timeout=source.timeout_s
        )
    except subprocess.TimeoutExpired as exc:
        # The killed crawl never reached spider_closed; close its row here and now.
        logger.error("Spider %s timed out after %d s", source.spider, source.timeout_s)
        _close_run(run.pk, _text(exc.stderr) or _text(exc.output), "timeout")
        report["timed_out"] = True
    except BaseException as exc:
        # No crawl ran (scrapy missing, fork failed) or the worker is shutting down: close
        # the row as failed now rather than leave it running for the 6 h stale sweep.
        _close_run(run.pk, "", f"error: {type(exc).__name__}")
        if _stops_task(exc):
            _after_run(run.pk, report)  # the queued retry brings the scan back after a restart
            raise
        logger.exception("Spider %s could not be started", source.spider)
        report["error"] = _error_text(exc)
    else:
        if result.returncode != 0:
            logger.error(
                "Spider %s failed (exit %d): %s",
                source.spider,
                result.returncode,
                result.stderr[-500:],
            )
            unclosed_reason = f"exit {result.returncode}"
        else:
            logger.info("Spider %s completed successfully", source.spider)
            # Exit 0, yet the recorder never closed the row: the outcome is unknown.
            unclosed_reason = "unrecorded"
        # Scrapy logs to stderr; stdout only carries what a spider prints.
        _close_run(run.pk, result.stderr or result.stdout or "", unclosed_reason)
        report["exit_code"] = result.returncode
        report["stdout_tail"] = result.stdout[-200:] if result.stdout else ""
        report["stderr_tail"] = result.stderr[-200:] if result.stderr else ""
    _after_run(run.pk, report)
    return report


def _after_run(run_id: int, report: dict) -> None:
    """Bring the source's health up to date and queue the automatic retry the run is due.

    Never raises: the crawl is over and its row closed, and this bookkeeping must not stop
    the next target. A failure here is logged; the health read catches up on its own."""
    try:
        run = ScrapeRun.objects.get(pk=run_id)
        health.record_run(run)
        delay = health.retry_delay(run)
        if delay is not None:
            _queue_retry(run, delay)
            report["retry_in_s"] = int(delay.total_seconds())
    except Exception:
        logger.exception("Could not update health or queue a retry after run %d", run_id)


def _queue_retry(run: ScrapeRun, delay: timedelta) -> None:
    countdown = int(delay.total_seconds())
    run_spider.apply_async(args=[run.spider], kwargs={"retry_of": run.pk}, countdown=countdown)
    # Only after the publish: a backoff with no retry behind it would hold back the schedule.
    health.set_backoff(run.spider, timezone.now() + delay)
    logger.warning(
        "Run %d of %s ended %s (%s); retry %d of %d in %d min",
        run.pk,
        run.spider,
        run.status,
        run.finish_reason,
        run.attempt,
        settings.SCAN_RETRY_MAX_RETRIES,
        countdown // 60,
    )


# --- Missed schedules -------------------------------------------------------------------


def last_slot(source: Source, now: datetime) -> datetime:
    """The latest moment at or before `now` at which the source's schedule said "scan".
    Schedules are local time (settings.TIME_ZONE), like the beat entries made from them."""
    days = crontab(**source.schedule.crontab_kwargs()).day_of_week  # 0 = Sunday
    local = timezone.localtime(now)
    at = time_of_day(source.schedule.hour, source.schedule.minute)
    for back in range(8):
        day = local.date() - timedelta(days=back)
        if day.isoweekday() % 7 not in days:
            continue
        slot = timezone.make_aware(datetime.combine(day, at))
        if slot <= now:
            return slot
    raise ValueError(f"{source.spider}: its schedule names no day of the week")


def next_slot(source: Source, now: datetime) -> datetime:
    """The first moment after `now` at which the source's schedule says "scan" (local time,
    like `last_slot`). It says nothing about whether the source is on the schedule."""
    days = crontab(**source.schedule.crontab_kwargs()).day_of_week  # 0 = Sunday
    local = timezone.localtime(now)
    at = time_of_day(source.schedule.hour, source.schedule.minute)
    for ahead in range(8):
        day = local.date() + timedelta(days=ahead)
        if day.isoweekday() % 7 not in days:
            continue
        slot = timezone.make_aware(datetime.combine(day, at))
        if slot > now:
            return slot
    raise ValueError(f"{source.spider}: its schedule names no day of the week")


def missed_since(source: Source, now: datetime) -> datetime:
    """A target of a scheduled source is behind when no crawl of it that started at or after
    this moment has finished (`_finished_scans`).

    It is the source's last scan time that is at least SCAN_CATCH_UP_GRACE_MINUTES old (a
    time that just passed is left to the scheduled run, which may still wait in the queue),
    less SCAN_CATCH_UP_SLACK_HOURS (a scan started shortly before its time counts for it).
    So a morning scan slept through is due as soon as the laptop is awake, however late the
    previous day's scan ran."""
    slot = last_slot(source, now - timedelta(minutes=settings.SCAN_CATCH_UP_GRACE_MINUTES))
    return slot - timedelta(hours=settings.SCAN_CATCH_UP_SLACK_HOURS)


def _finished_scans(runs: QuerySet[ScrapeRun]) -> QuerySet[ScrapeRun]:
    """The crawls among `runs` that ran to an end. One that crashed, timed out or was blocked
    did (its retries are the retry ladder's business); one still running, or killed with its
    worker (INTERRUPTED_REASON), did not: it is not the day's scan."""
    return runs.exclude(status=ScrapeRun.Status.RUNNING).exclude(
        status=ScrapeRun.Status.FAILED, finish_reason=INTERRUPTED_REASON
    )


def _live_runs(source: Source, now: datetime) -> QuerySet[ScrapeRun]:
    """Running rows of `source` inside its time limit: crawls that may still be going."""
    return ScrapeRun.objects.filter(
        spider=source.spider,
        status=ScrapeRun.Status.RUNNING,
        started_at__gte=now - timedelta(seconds=source.timeout_s),
    )


def _still_due(source: Source, targets: tuple[Target, ...], now: datetime) -> tuple[Target, ...]:
    """The targets among `targets` with no finished crawl since the scan time and none
    running now."""
    scans = _finished_scans(
        ScrapeRun.objects.filter(spider=source.spider, started_at__gte=missed_since(source, now))
    )
    live = _live_runs(source, now)
    return tuple(
        t
        for t in targets
        if not health.runs_of_target(scans, t.property_type).exists()
        and not health.runs_of_target(live, t.property_type).exists()
    )


def close_dead_runs(now: datetime | None = None) -> list[int]:
    """Close as failed/interrupted every row of a registry source left running past the
    source's time limit (Source.timeout_s). Returns their ids.

    run_spider kills a crawl at that limit and closes its row itself, so a row still running
    after it belongs to a crawl whose worker died with it (pnpm stop or restart, Docker
    quitting, the laptop asleep): its recorder never reached spider_closed. Without this the
    row stays running until the next crawl of the spider sweeps it after STALE_AFTER_H
    (scrapers/realestate_spiders/extensions.py). A row inside the limit may be a crawl that is
    still going and is never touched. finished_at stays empty, as with that sweep: when the
    crawl died is not known. The health of each source that had one is rebuilt."""
    now = now or timezone.now()
    limits = {s.spider: timedelta(seconds=s.timeout_s) for s in SOURCES}
    running = ScrapeRun.objects.filter(spider__in=limits, status=ScrapeRun.Status.RUNNING).only(
        "pk", "spider", "started_at"
    )
    dead = [run for run in running if run.started_at < now - limits[run.spider]]
    closed: list[int] = []
    for run in dead:
        # Only while still running: a recorder that closed the row meanwhile has the outcome.
        if ScrapeRun.objects.filter(pk=run.pk, status=ScrapeRun.Status.RUNNING).update(
            status=ScrapeRun.Status.FAILED, finish_reason=INTERRUPTED_REASON
        ):
            logger.warning(
                "Run %d of %s still running past its %s limit; closed as %s",
                run.pk,
                run.spider,
                limits[run.spider],
                INTERRUPTED_REASON,
            )
            closed.append(run.pk)
    for spider in sorted({run.spider for run in dead}):
        try:
            health.refresh_state(spider)
        except Exception:
            logger.exception("Could not refresh the health of %s", spider)
    return closed


def _catch_up_calls(active: tuple[Target, ...], missing: tuple[Target, ...]) -> list[dict]:
    """The run_spider kwargs that catch a source up: none when no target is missing, one for
    the whole source when every target is (as for a source with one target), else one per
    missing target."""
    base = {"trigger": ScrapeRun.Trigger.BEAT, "catch_up": True}
    if not missing:
        return []
    if len(missing) == len(active):
        return [base]
    return [{**base, "property_type": t.property_type} for t in missing]


@shared_task
def catch_up_missed_scans() -> dict:
    """Queue a run for each target of a scheduled source whose scan time passed without a
    finished crawl of it: the laptop slept, the stack was off, the run was lost, or the crawl
    died with its worker. Runs when a worker starts and every SCAN_CATCH_UP_EVERY_MINUTES
    (config/celery.py), so a missed scan starts within minutes of the machine being back.

    First, rows left running by a dead crawl are closed (`close_dead_runs`). Then a target
    the source scans under SCAN_PROPERTY_TYPES is due when no crawl of it that started since
    the source's last scan time (`missed_since`) finished; only the due targets are queued
    (the whole source when every target is due). Never two: a source with a crawl inside its
    time limit is left alone (it may still be going, and its own task may run the other
    targets), so is a source with a retry or catch-up already queued
    (SourceState.backoff_until ahead); the row is locked while deciding, and the queued run
    checks its targets again when it starts. Runs are spaced SCAN_CATCH_UP_SPACING_MINUTES
    apart, so the one scraper worker takes them in turn. One source's error never stops the
    others."""
    now = timezone.now()
    queued: list[str] = []
    targets: dict[str, list[str]] = {}
    skipped: dict[str, str] = {}
    slots = 0  # catch-up runs queued so far, for the spacing
    try:
        close_dead_runs(now)
    except Exception:
        logger.exception("Could not close runs left running by a dead crawl")
    for source in scheduled_sources():
        try:
            if _live_runs(source, now).exists():
                skipped[source.spider] = "a crawl of this source is running"
                continue
            active = source.active_targets(settings.SCAN_PROPERTY_TYPES)
            missing = _still_due(source, active, now)
            calls = _catch_up_calls(active, missing)
            if not calls:
                continue  # every target finished a crawl since its scan time
            with transaction.atomic():
                state, _ = SourceState.objects.select_for_update().get_or_create(
                    spider=source.spider
                )
                if state.backoff_until is not None and state.backoff_until > now:
                    skipped[source.spider] = "a retry or catch-up is already queued"
                    continue
                for kwargs in calls:
                    countdown = (
                        settings.SCAN_CATCH_UP_FIRST_DELAY_S
                        + slots * settings.SCAN_CATCH_UP_SPACING_MINUTES * 60
                    )
                    run_spider.apply_async(args=[source.spider], kwargs=kwargs, countdown=countdown)
                    slots += 1
                # No automatic run before the last of them has started.
                state.backoff_until = now + timedelta(seconds=countdown)
                state.save(update_fields=["backoff_until", "updated_at"])
            queued.append(source.spider)
            targets[source.spider] = [t.property_type for t in missing]
        except Exception as exc:
            logger.exception("Could not queue a catch-up scan of %s", source.spider)
            skipped[source.spider] = _error_text(exc)
    if queued:
        logger.warning(
            "Queued catch-up scans for missed schedules: %s",
            ", ".join(f"{spider} {targets[spider]}" for spider in queued),
        )
    return {"queued": queued, "targets": targets, "skipped": skipped}


def _text(output: str | bytes | None) -> str:
    """TimeoutExpired carries bytes even with text=True; decode whatever it holds."""
    if isinstance(output, bytes):
        return output.decode("utf-8", errors="replace")
    return output or ""


def log_tail(log: str) -> str:
    """The last lines of a crawl log, contact data scrubbed (dropped-item warnings print the
    item), at most LOG_TAIL_LINES lines and LOG_TAIL_CHARS characters."""
    tail = "\n".join(log.splitlines()[-LOG_TAIL_LINES:])
    return scrub_text(tail)[-LOG_TAIL_CHARS:]


def _close_run(run_id: int, log: str, unclosed_reason: str) -> None:
    """Keep the log tail; a row the recorder left running is failed with `unclosed_reason`.

    So is one a catch-up check marked interrupted as the crawl reached its time limit
    (close_dead_runs): this worker ran the crawl and knows how it ended."""
    ScrapeRun.objects.filter(pk=run_id).update(log_tail=log_tail(log))
    unclosed = Q(status=ScrapeRun.Status.RUNNING) | Q(
        status=ScrapeRun.Status.FAILED, finish_reason=INTERRUPTED_REASON
    )
    closed = ScrapeRun.objects.filter(unclosed, pk=run_id).update(
        status=ScrapeRun.Status.FAILED,
        finish_reason=unclosed_reason,
        finished_at=timezone.now(),
    )
    if closed:
        logger.error("Run %d never closed its row; marked failed (%s)", run_id, unclosed_reason)


@shared_task
def notify_scrape_problems() -> dict:
    """E-mail the principal about blocked, needs-human, failed or twice-empty scans.

    At most once per source per 24 h; see apps/listings/notify.py. Scheduled hourly."""
    from apps.listings.notify import send_problem_notifications

    return send_problem_notifications()


# --- Nightly database backup -----------------------------------------------------------------

# How many nightly files the rotation keeps (unchanged here; the policy is IMPROVEMENTS_LOG D10).
BACKUP_KEEP = 7
BACKUP_TIMEOUT_S = 30 * 60
# pg_dump writes this comment after the last object of a plain-SQL dump. Since 17.6 an
# `\unrestrict` line follows it, so it is looked for in the tail, not as the last line.
DUMP_COMPLETE_MARKER = b"-- PostgreSQL database dump complete"
_DUMP_TAIL_BYTES = 4096
_REASON_CHARS = 500


class BackupError(Exception):
    """A nightly dump that must not be kept. The message is the reason the owner is told."""


def _pg_dump_args(db: dict, outfile: Path) -> list[str]:
    """pg_dump writes gzip-compressed plain SQL itself, so its own exit status decides (no
    shell pipeline). Values go in as `--opt=value`, so none can be read as another option;
    the password stays in the environment."""
    return [
        "pg_dump",
        f"--host={db.get('HOST') or 'localhost'}",
        f"--port={db.get('PORT') or 5432}",
        f"--username={db['USER']}",
        f"--dbname={db['NAME']}",
        "--no-owner",
        "--no-acl",
        "--compress=gzip:6",
        f"--file={outfile}",
    ]


def _verify_dump(path: Path) -> None:
    """Raise BackupError unless `path` is a whole gzip stream of a finished plain-SQL dump.
    Decompresses once, in chunks, keeping only the tail (the disk may be nearly full)."""
    if not path.is_file() or path.stat().st_size == 0:
        raise BackupError("pg_dump left no output file")
    tail = b""
    try:
        with gzip.open(path, "rb") as stream:
            while chunk := stream.read(1024 * 1024):
                tail = (tail + chunk)[-_DUMP_TAIL_BYTES:]
    except (OSError, EOFError) as exc:
        raise BackupError(f"damaged gzip output: {exc}") from exc
    if not tail:
        raise BackupError("pg_dump wrote an empty dump")
    if DUMP_COMPLETE_MARKER not in tail:
        raise BackupError("the dump has no completion marker (truncated)")


def _rotate_backups() -> None:
    """Keep the newest BACKUP_KEEP nightly files. Runs only after a verified new dump."""
    backups = sorted(BACKUP_DIR.glob("realestate_*.sql.gz"))
    for old_backup in backups[:-BACKUP_KEEP]:
        old_backup.unlink()
        logger.info("Removed old backup: %s", old_backup.name)


def _notify_backup_failed(reason: str) -> None:
    """Tell the owner. A delivery that fails or raises is logged; it never hides the error."""
    subject = "[NT] Nepavyko naktinė duomenų bazės atsarginė kopija"
    text = (
        f"Šiąnakt duomenų bazės atsarginė kopija nepadaryta: {reason}\n\n"
        "Ankstesnės kopijos aplanke backend/backups/ nepaliestos. Patikrinkite laisvą vietą "
        "diske (pnpm disk) ir padarykite kopiją ranka (pnpm backup)."
    )
    try:
        results = channels.send(subject, text)
    except Exception:
        logger.exception("Could not send the backup failure notice")
        return
    if "sent" not in results.values():
        logger.error("No channel delivered the backup failure notice: %s", results)


@shared_task
def nightly_db_backup() -> dict:
    """Dump the database to BACKUP_DIR/realestate_<timestamp>.sql.gz: gzip-compressed plain
    SQL, the format `pnpm restore-check` reads.

    Fails closed. The dump is written under a temporary name and takes its final name only
    once pg_dump exited 0 and the file is a whole gzip stream ending in pg_dump's completion
    marker; only then does the rotation run. Any failure removes the temporary file, leaves
    every existing backup in place, tells the owner and returns status "error".
    """
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = f"realestate_{timestamp}.sql.gz"
    filepath = BACKUP_DIR / filename
    # Matched neither by the rotation glob (realestate_*.sql.gz) nor by restore-check's.
    partial = BACKUP_DIR / f"{filename}.partial"
    db = settings.DATABASES["default"]
    env = {**os.environ, "PGPASSWORD": db.get("PASSWORD") or ""}

    logger.info("Starting database backup to %s", filepath)
    try:
        BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        try:
            result = subprocess.run(
                _pg_dump_args(db, partial),
                capture_output=True,
                text=True,
                timeout=BACKUP_TIMEOUT_S,
                env=env,
            )
        except subprocess.TimeoutExpired as exc:
            raise BackupError(f"pg_dump timed out after {BACKUP_TIMEOUT_S // 60} min") from exc
        if result.returncode != 0:
            stderr = (result.stderr or "").strip()[-_REASON_CHARS:]
            raise BackupError(f"pg_dump exited {result.returncode}: {stderr or 'no message'}")
        _verify_dump(partial)
        partial.replace(filepath)
    except Exception as exc:
        reason = str(exc) if isinstance(exc, BackupError) else f"{type(exc).__name__}: {exc}"
        logger.error(
            "Database backup failed: %s", reason, exc_info=not isinstance(exc, BackupError)
        )
        try:
            partial.unlink(missing_ok=True)  # this run's own unfinished output, never a backup
        except OSError:
            logger.exception("Could not remove the unfinished dump %s", partial)
        _notify_backup_failed(reason)
        return {"status": "error", "message": reason}

    size_mb = round(filepath.stat().st_size / (1024 * 1024), 2)
    logger.info(
        "Database backup completed: %s (%.2f MB). Practise a restore with: "
        "pnpm restore-check backend/backups/%s",
        filename,
        size_mb,
        filename,
    )
    _rotate_backups()
    return {"status": "ok", "file": filename, "size_mb": size_mb}


# --- Validity checker ---------------------------------------------------------------------

REQUEST_TIMEOUT_S = 10
# One run never goes past this many listings, whatever the caller asks for (3 s apart, that is
# five minutes of polite traffic at most).
MAX_VALIDITY_BATCH = 100
# A source whose latest finished scan was blocked within this long ago is not checked.
BLOCKED_SCAN_WINDOW = timedelta(days=7)
# After this many blocked answers from one source in one run, the run leaves that source alone.
STOP_SOURCE_AFTER_BLOCKS = 2
STATE_TEXT_CHARS = 1500

_SCRIPT_STYLE_RE = re.compile(r"<(script|style)\b.*?</\1>", re.IGNORECASE | re.DOTALL)
_TAG_RE = re.compile(r"<[^>]+>")

AD_GONE = judge.Question.yes_no(
    "ad_is_gone",
    "`final_url` is where a request for `listing_url` ended up. Is this page a notice that the "
    "ad is no longer available (removed, expired, sold), or a search, category or home page "
    "shown in its place, rather than the ad itself?",
    yes="The page says the ad is gone, or is a generic page that replaced it",
    no="The page is the ad itself, even if its URL changed",
)


class _FetchError(Exception):
    """The request failed before any answer: network, TLS, timeout."""


@dataclass(frozen=True)
class _Page:
    status: int
    url: str  # where the request ended up, after redirects
    text: str


def _fetch(source: Source | None, url: str) -> _Page:
    """GET `url` the way its source's scraper does: curl_cffi's browser TLS fingerprint for
    FetchMode.CURL_CFFI sources, plain requests for the rest. Never a browser."""
    if source is not None and source.fetch_mode == FetchMode.CURL_CFFI:
        try:
            from curl_cffi import requests as curl_requests
            from curl_cffi.requests import exceptions as curl_exceptions
        except ImportError:
            logger.warning("curl_cffi is not installed here; %s is fetched with requests", url)
        else:
            try:
                reply = curl_requests.get(
                    url, impersonate="chrome", timeout=REQUEST_TIMEOUT_S, allow_redirects=True
                )
            except curl_exceptions.RequestException as exc:
                raise _FetchError(str(exc)) from exc
            return _Page(reply.status_code, str(reply.url), reply.text)
    try:
        reply = requests.get(
            url,
            timeout=REQUEST_TIMEOUT_S,
            allow_redirects=True,
            headers={"User-Agent": "Mozilla/5.0 (compatible; NTBot/1.0)"},
        )
    except requests.RequestException as exc:
        raise _FetchError(str(exc)) from exc
    return _Page(reply.status_code, str(reply.url), reply.text)


class _Pacer:
    """Keeps requests to one source at least its registry delay apart (never under 3 s)."""

    def __init__(self) -> None:
        self._last_request_end: dict[str, float] = {}

    def wait(self, spider: str, delay_s: float) -> None:
        last = self._last_request_end.get(spider)
        if last is not None and (remaining := delay_s - (time.monotonic() - last)) > 0:
            time.sleep(remaining)

    def done(self, spider: str) -> None:
        self._last_request_end[spider] = time.monotonic()


def _registered(spider: str) -> Source | None:
    try:
        return get_source(spider)
    except ValueError:  # a listing from a source that left the registry
        return None


def _skipped_sources() -> dict[str, str]:
    """Spiders whose listings this run must not request, with the reason.

    A source is skipped when it cannot be checked from here (its data is behind a login, or
    its pages need a real browser) or when its latest finished scan was blocked: a block page
    must never read as "the ad is still up"."""
    skipped = {}
    for source in SOURCES:
        if source.needs_login:
            skipped[source.spider] = "needs login"
        elif source.kind == Kind.LISTING and source.fetch_mode == FetchMode.PLAYWRIGHT:
            skipped[source.spider] = "needs a browser"
    since = timezone.now() - BLOCKED_SCAN_WINDOW
    latest = (
        ScrapeRun.objects.filter(started_at__gte=since)
        .exclude(status=ScrapeRun.Status.RUNNING)
        .order_by("spider", "-started_at")
        .distinct("spider")
        .values_list("spider", "status")
    )
    for spider, status in latest:
        if status == ScrapeRun.Status.BLOCKED:
            skipped.setdefault(spider, "latest scan blocked")
    return skipped


def _moved(original: str, final: str) -> bool:
    """Did the request end on a different path than it asked for?"""

    def path(url: str) -> str:
        return urlsplit(url).path.rstrip("/") or "/"

    return path(original) != path(final)


def _page_state(listing_url: str, page: _Page) -> dict:
    title = TITLE_RE.search(page.text)
    visible = _TAG_RE.sub(" ", _SCRIPT_STYLE_RE.sub(" ", page.text))
    return {
        "listing_url": listing_url,
        "final_url": page.url,
        "title": " ".join(title.group(1).split()) if title else "",
        "text": " ".join(visible.split())[:STATE_TEXT_CHARS],
    }


def _ad_is_gone(listing_id: int, listing_url: str, page: _Page) -> bool:
    """Ask Jev (apps/classifier/judge.py) whether the page a request was redirected to is the
    ad's removal notice. Only an explicit yes counts. With JEV_MODE=off the fallback abstains,
    so nothing is deactivated on a hunch."""
    result = judge.ask(
        "validity",
        listing_id,
        _page_state(listing_url, page),
        [AD_GONE],
        lambda pending: {q.name: None for q in pending},
    )
    return result[AD_GONE.name].value is True


def _judge_page(listing_id: int, source_url: str, page: _Page) -> str:
    """The Listing.CheckResult for one fetched page."""
    moved = _moved(source_url, page.url)
    if classify_response(page.status, page.url, page.text, redirected=moved) is not None:
        return Listing.CheckResult.BLOCKED
    if page.status in (404, 410):
        return Listing.CheckResult.GONE
    if page.status != 200:
        return Listing.CheckResult.ERROR  # 5xx, odd 3xx/4xx: says nothing about the ad
    if moved:
        # A redirect gets the one question that also sees where the request ended up
        # (ad_is_gone), not page_expired as well: one Jev call per page, not two.
        if any(marker in page.text.lower() for marker in STALE_MARKERS):
            return Listing.CheckResult.STALE
        if _ad_is_gone(listing_id, source_url, page):
            return Listing.CheckResult.STALE
        return Listing.CheckResult.OK
    # The markers decide with JEV_MODE off; Jev reads the page in shadow (logged) and on.
    if ingest.page_expired(listing_id, page.text, STALE_MARKERS):
        return Listing.CheckResult.STALE
    return Listing.CheckResult.OK


@shared_task
def check_listing_validity(batch_size: int = 50) -> dict:
    """Check that active listings are still up on their source sites, a few per run.

    Every attempt stamps `last_checked_at` and `last_check_result`, and the next run takes the
    never-checked and longest-ago listings first, so successive runs walk the whole table.
    A listing is deactivated on a 404/410 or a "removed" marker (or Jev's yes, for a page the
    request was redirected to). A block page, a 401/403/429 or a failed request deactivates
    nothing and verifies nothing: the result is "blocked" or "error". Sources that are blocked
    (latest scan blocked, or two blocked answers this run), need a login or need a browser are
    left alone. Requests to one source are spaced by its registry delay (3 s or more) and
    follow its fetch mode (curl_cffi where the scraper needs it). `batch_size` is capped at
    MAX_VALIDITY_BATCH.
    """
    batch_size = max(0, min(batch_size, MAX_VALIDITY_BATCH))
    skipped = _skipped_sources()
    listings = list(
        Listing.objects.filter(is_active=True)
        .exclude(source__in=skipped)
        .order_by(F("last_checked_at").asc(nulls_first=True), "pk")
        .only("pk", "source", "source_url")[:batch_size]
    )

    pacer = _Pacer()
    blocks: Counter[str] = Counter()
    counts: Counter[str] = Counter()
    for listing in listings:
        spider = listing.source
        if blocks[spider] >= STOP_SOURCE_AFTER_BLOCKS:
            skipped.setdefault(spider, "blocked during this run")
            continue
        source = _registered(spider)
        pacer.wait(spider, max(MIN_DELAY_S, source.delay_s if source else MIN_DELAY_S))
        try:
            page = _fetch(source, listing.source_url)
            result = _judge_page(listing.pk, listing.source_url, page)
        except _FetchError as exc:
            logger.info("Validity check of %s failed: %s", listing.source_url, exc)
            result = Listing.CheckResult.ERROR
        finally:
            pacer.done(spider)
        if result == Listing.CheckResult.BLOCKED:
            blocks[spider] += 1
        counts[result] += 1
        # update(), not save(): last_seen_at is the scraper's, and auto_now would move it.
        checked_at = timezone.now()
        fields = {"last_checked_at": checked_at, "last_check_result": result}
        if result in (Listing.CheckResult.GONE, Listing.CheckResult.STALE):
            # Switched off, never deleted; the reason mirrors what the page showed.
            fields["is_active"] = False
            fields["inactive_since"] = checked_at
            fields["inactive_reason"] = (
                Listing.InactiveReason.GONE
                if result == Listing.CheckResult.GONE
                else Listing.InactiveReason.STALE
            )
        Listing.objects.filter(pk=listing.pk).update(**fields)

    checked = sum(counts.values())
    deactivated = counts[Listing.CheckResult.GONE] + counts[Listing.CheckResult.STALE]
    logger.info(
        "Validity check: %d checked, %d deactivated, %d blocked, %d errors; skipped sources %s",
        checked,
        deactivated,
        counts[Listing.CheckResult.BLOCKED],
        counts[Listing.CheckResult.ERROR],
        skipped or "none",
    )
    return {
        "checked": checked,
        "deactivated": deactivated,
        "blocked": counts[Listing.CheckResult.BLOCKED],
        "errors": counts[Listing.CheckResult.ERROR],
        "skipped_sources": skipped,
    }


# --- T9: resume a source after the owner solved its attention item ------------------------


@shared_task
def resume_after_attention(item_id: int) -> dict:
    """Queue one more scan of the source whose AttentionItem the owner just resolved, so it
    resumes through the browser profile he solved it in (apps/listings/attention.py)."""
    from apps.listings import attention

    return attention.resume(item_id)


# --- The live browser: a source's profile opened for the owner (apps/listings/live_browser.py) --


@shared_task
def open_live_browser(session_id: int) -> dict:
    """Open one LiveBrowserSession on the live browser's screen and keep it until the owner
    closes it or its time is up. Routed to the `browser` queue (apps/listings/routing.py), so
    it waits for a scan on that screen to end, and a scan waits for it."""
    from apps.listings import live_browser

    return live_browser.run_session(session_id)


# --- Site discovery (apps/listings/discovery.py) ---


@shared_task
def discover_sites() -> dict:
    """Weekly: ask the Brave Search API for ad sites sites.yml does not list and store them as
    suggestions for /sites. Default queue (a few HTTP calls, no crawl). With no
    BRAVE_SEARCH_API_KEY it does nothing."""
    from apps.listings import discovery

    run = discovery.run_discovery()
    if run is None:
        return {"enabled": False}
    return {
        "enabled": True,
        "searches": run.searches_sent,
        "results": run.results,
        "new_sites": run.new_sites,
        "error": run.error,
    }
