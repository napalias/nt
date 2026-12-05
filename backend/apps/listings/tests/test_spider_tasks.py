"""run_spider: the one Celery task that runs every registry source.

Spider tasks must run on the scraper worker (scrapers image), not the backend worker.
The backend image has no Scrapy, so they are routed to a dedicated `scraping` queue
consumed by `scraper_worker`, where the scrapers project is mounted at /app.
"""

import dataclasses
import importlib
import subprocess
from datetime import datetime, timedelta
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

import pytest
from celery.exceptions import SoftTimeLimitExceeded
from celery.schedules import crontab
from celery.signals import worker_ready
from django.conf import settings as django_settings
from django.utils import timezone
from model_bakery import baker

from apps.listings import tasks
from apps.listings.models import ScrapeRun, SourceState
from apps.listings.sources import get_source, scheduled_sources
from apps.listings.tasks import (
    LOG_TAIL_CHARS,
    LOG_TAIL_LINES,
    catch_up_missed_scans,
    last_slot,
    run_spider,
)
from config.celery import CATCH_UP_ON_START_DELAY_S
from config.celery import app as celery_app

# run_spider writes the ScrapeRun row itself (#8), so every crawl test needs the database.
pytestmark = pytest.mark.django_db

PHONE = "+370 600 00001"  # fake

LEGACY_TASKS = (
    "apps.permits.tasks.run_infostatyba_spider",
    "apps.planning.tasks.scrape_tpdris",
)


@pytest.fixture(autouse=True)
def queued():
    """Celery's publish, mocked: a failed crawl queues its retry, and no test reaches Redis."""
    with patch.object(run_spider, "apply_async") as apply_async:
        yield apply_async


def _done() -> MagicMock:
    return MagicMock(returncode=0, stdout="ok", stderr="")


def _a_args(cmd: list[str]) -> list[str]:
    return [cmd[i + 1] for i, part in enumerate(cmd) if part == "-a"]


def test_run_spider_routes_to_scraping_queue() -> None:
    route = celery_app.amqp.router.route({}, "apps.listings.tasks.run_spider")
    assert route["queue"].name == "scraping"


def test_non_spider_tasks_stay_on_default_queue() -> None:
    route = celery_app.amqp.router.route({}, "apps.classifier.tasks.classify_new_listings")
    assert route["queue"].name == "celery"


@pytest.mark.parametrize("task_name", LEGACY_TASKS)
def test_gov_spider_tasks_are_folded_into_run_spider(task_name: str) -> None:
    module, _, _ = task_name.rpartition(".")
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module(module)
    assert task_name not in django_settings.CELERY_TASK_ROUTES


@pytest.mark.parametrize("spider", ["domoplius", "infostatyba", "tpdris"])
def test_runs_scrapy_from_scrapers_dir(spider: str) -> None:
    with patch("subprocess.run", return_value=_done()) as run:
        result = run_spider(spider)
    args, kwargs = run.call_args
    assert args[0][:3] == ["scrapy", "crawl", spider]
    assert kwargs["cwd"] == "/app"
    assert result["spider"] == spider
    assert result["crawls"][0]["exit_code"] == 0


def test_forwards_registry_args_and_delay() -> None:
    with patch("subprocess.run", return_value=_done()) as run:
        run_spider("domoplius")
    cmd = run.call_args.args[0]
    assert ["-s", "DOWNLOAD_DELAY=3"] == cmd[3:5]
    assert set(_a_args(cmd)) == {
        "property_type=namai",
        "region=kretinga",
        "max_pages=10",
        "target=house",
    }


def test_call_kwargs_override_registry_args() -> None:
    with patch("subprocess.run", return_value=_done()) as run:
        run_spider("domoplius", max_pages=1, extra="yes")
    pairs = _a_args(run.call_args.args[0])
    assert "max_pages=1" in pairs
    assert "max_pages=10" not in pairs
    assert "extra=yes" in pairs


def test_gov_source_uses_its_own_timeout() -> None:
    with patch("subprocess.run", return_value=_done()) as run:
        run_spider("tpdris")
    assert run.call_args.kwargs["timeout"] == 7200
    assert _a_args(run.call_args.args[0]) == ["max_pages=50"]


def test_switched_off_property_type_runs_nothing(settings) -> None:
    settings.SCAN_PROPERTY_TYPES = ["flat"]
    with patch("subprocess.run", return_value=_done()) as run:
        result = run_spider("domoplius")
    run.assert_not_called()
    assert result["crawls"] == []


def test_unknown_configured_property_type_fails_loudly(settings) -> None:
    settings.SCAN_PROPERTY_TYPES = ["villa"]
    with patch("subprocess.run") as run, pytest.raises(ValueError, match="villa"):
        run_spider("domoplius")
    run.assert_not_called()


def test_explicit_property_type_without_a_target_fails() -> None:
    with patch("subprocess.run") as run, pytest.raises(ValueError, match="flat"):
        run_spider("domoplius", property_type="flat")
    run.assert_not_called()


def test_unknown_spider_fails() -> None:
    with patch("subprocess.run") as run, pytest.raises(ValueError, match="nope"):
        run_spider("nope")
    run.assert_not_called()


def test_unbuilt_spider_is_refused() -> None:
    with patch("subprocess.run") as run, pytest.raises(ValueError, match="not built"):
        run_spider("ntseptynetas")
    run.assert_not_called()


def test_login_walled_spider_is_refused() -> None:
    with patch("subprocess.run") as run, pytest.raises(ValueError, match="not built"):
        run_spider("rasknt")
    run.assert_not_called()


def test_paused_source_can_still_be_run_by_hand() -> None:
    with patch("subprocess.run", return_value=_done()) as run:
        run_spider("aruodas")
    assert "max_pages=3" in _a_args(run.call_args.args[0])


def test_failed_crawl_is_reported() -> None:
    failed = MagicMock(returncode=1, stdout="", stderr="Traceback ... boom")
    with patch("subprocess.run", return_value=failed):
        result = run_spider("domoplius")
    assert result["crawls"][0]["exit_code"] == 1
    assert "boom" in result["crawls"][0]["stderr_tail"]


def test_timed_out_crawl_is_reported_not_raised() -> None:
    timeout = subprocess.TimeoutExpired(cmd=["scrapy"], timeout=3600)
    with patch("subprocess.run", side_effect=timeout):
        result = run_spider("domoplius")
    assert result["crawls"][0]["timed_out"] is True
    assert result["crawls"][0]["exit_code"] is None


# --- ScrapeRun v2 (#8): run_spider owns the row, so beat runs keep their log -------------


def _crawl_cmd(run: MagicMock) -> list[str]:
    return run.call_args.args[0]


class TestRunRow:
    def test_creates_the_row_and_hands_its_id_to_the_crawl(self) -> None:
        with patch("subprocess.run", return_value=_done()) as run:
            result = run_spider("domoplius")
        row = ScrapeRun.objects.get()
        assert row.spider == "domoplius"
        assert row.trigger == ScrapeRun.Trigger.MANUAL
        assert row.args == {
            "property_type": "namai",
            "region": "kretinga",
            "max_pages": "10",
            "target": "house",
        }
        assert row.start_url.startswith("https://domoplius.lt/")
        assert _crawl_cmd(run)[-2:] == ["-s", f"NT_SCRAPE_RUN_ID={row.pk}"]
        assert result["crawls"][0]["run_id"] == row.pk

    def test_beat_trigger_is_recorded_and_not_sent_to_the_spider(self) -> None:
        with patch("subprocess.run", return_value=_done()) as run:
            run_spider("domoplius", trigger="beat")
        assert ScrapeRun.objects.get().trigger == ScrapeRun.Trigger.BEAT
        assert not any(pair.startswith("trigger=") for pair in _a_args(_crawl_cmd(run)))

    def test_unknown_trigger_fails(self) -> None:
        with patch("subprocess.run") as run, pytest.raises(ValueError, match="cron"):
            run_spider("domoplius", trigger="cron")
        run.assert_not_called()
        assert not ScrapeRun.objects.exists()

    def test_one_row_per_target_crawl(self, settings) -> None:
        settings.SCAN_PROPERTY_TYPES = ["house"]
        with patch("subprocess.run", return_value=_done()):
            run_spider("domoplius")
        assert ScrapeRun.objects.count() == 1

    def test_log_tail_is_kept_scrubbed_and_capped(self) -> None:
        lines = [f"2026-11-15 INFO: line {i}" for i in range(1000)]
        lines.append(f"WARNING: Dropped item, contact {PHONE} or info@example.test")
        done = MagicMock(returncode=0, stdout="", stderr="\n".join(lines))
        with patch("subprocess.run", return_value=done):
            run_spider("domoplius")
        tail = ScrapeRun.objects.get().log_tail
        assert tail.splitlines()[-1].startswith("WARNING: Dropped item")
        assert "line 999" in tail
        assert "line 0\n" not in tail
        assert len(tail.splitlines()) <= LOG_TAIL_LINES
        assert len(tail) <= LOG_TAIL_CHARS
        assert PHONE not in tail
        assert "info@example.test" not in tail

    def test_one_huge_line_is_capped_too(self) -> None:
        done = MagicMock(returncode=0, stdout="", stderr="x" * (LOG_TAIL_CHARS * 3))
        with patch("subprocess.run", return_value=done):
            run_spider("domoplius")
        assert len(ScrapeRun.objects.get().log_tail) <= LOG_TAIL_CHARS

    def test_row_closed_by_the_recorder_keeps_its_status(self) -> None:
        def crawl(cmd: list[str], **kwargs: object) -> MagicMock:
            # What ScrapeRunRecorder does inside the crawl process.
            ScrapeRun.objects.update(status=ScrapeRun.Status.OK, finish_reason="finished")
            return MagicMock(returncode=0, stdout="", stderr="INFO: Spider closed (finished)")

        with patch("subprocess.run", side_effect=crawl):
            run_spider("domoplius")
        row = ScrapeRun.objects.get()
        assert row.status == ScrapeRun.Status.OK
        assert row.finish_reason == "finished"
        assert row.log_tail == "INFO: Spider closed (finished)"

    def test_crash_before_the_recorder_closed_the_row_is_failed(self) -> None:
        failed = MagicMock(returncode=1, stdout="", stderr="Traceback ... KeyError: 'boom'")
        with patch("subprocess.run", return_value=failed):
            run_spider("domoplius")
        row = ScrapeRun.objects.get()
        assert row.status == ScrapeRun.Status.FAILED
        assert row.finish_reason == "exit 1"
        assert row.finished_at is not None
        assert "KeyError" in row.log_tail

    def test_clean_exit_that_never_closed_the_row_is_failed_unrecorded(self) -> None:
        with patch("subprocess.run", return_value=_done()):
            run_spider("domoplius")
        row = ScrapeRun.objects.get()
        assert row.status == ScrapeRun.Status.FAILED
        assert row.finish_reason == "unrecorded"

    def test_timeout_is_failed_now_with_the_partial_log(self) -> None:
        timeout = subprocess.TimeoutExpired(
            cmd=["scrapy"], timeout=3600, output=b"", stderr=b"INFO: Crawled 3 pages"
        )
        with patch("subprocess.run", side_effect=timeout):
            run_spider("domoplius")
        row = ScrapeRun.objects.get()
        assert row.status == ScrapeRun.Status.FAILED
        assert row.finish_reason == "timeout"
        assert row.finished_at is not None
        assert row.log_tail == "INFO: Crawled 3 pages"

    def test_crawl_that_cannot_start_is_failed_and_reported(self) -> None:
        # T7: one target's error no longer ends the task (the next target still runs).
        with patch("subprocess.run", side_effect=FileNotFoundError("scrapy")):
            result = run_spider("domoplius")
        row = ScrapeRun.objects.get()
        assert row.status == ScrapeRun.Status.FAILED
        assert row.finish_reason == "error: FileNotFoundError"
        assert row.finished_at is not None
        assert result["crawls"][0]["error"].startswith("FileNotFoundError")

    def test_long_start_url_is_cut_to_the_column(self, settings) -> None:
        settings.SCAN_PROPERTY_TYPES = ["house"]
        source = get_source("domoplius")
        long_url = "https://domoplius.lt/skelbimai?q=" + "a" * 1000
        target = dataclasses.replace(source.target("house"), start_urls=(long_url,))
        with (
            patch(
                "apps.listings.tasks.get_source",
                return_value=dataclasses.replace(source, targets=(target,)),
            ),
            patch("subprocess.run", return_value=_done()),
        ):
            run_spider("domoplius")
        assert ScrapeRun.objects.get().start_url == long_url[: ScrapeRun.START_URL_MAX_LENGTH]


# --- T7: isolation, run-level retries, catch-up of missed schedules ----------------------


def _failed_exit() -> MagicMock:
    return MagicMock(returncode=1, stdout="", stderr="Traceback ... KeyError: 'boom'")


def _closes(status: str, **fields: object):
    """A crawl whose recorder closes its row with `status` (what ScrapeRunRecorder does)."""

    def crawl(cmd: list[str], **kwargs: object) -> MagicMock:
        run_id = int(cmd[-1].split("=", 1)[1])
        ScrapeRun.objects.filter(pk=run_id).update(
            status=status, finish_reason="finished", finished_at=timezone.now(), **fields
        )
        return MagicMock(returncode=0, stdout="", stderr="")

    return crawl


@pytest.fixture
def two_targets(settings):
    """domoplius with its plot target switched on, so one call makes two crawls."""
    settings.SCAN_PROPERTY_TYPES = ["house", "plot"]


def _backoff(spider: str = "domoplius"):
    return SourceState.objects.get(spider=spider).backoff_until


class TestIsolation:
    def test_new_rows_record_target_and_first_attempt(self) -> None:
        with patch("subprocess.run", side_effect=_closes(ScrapeRun.Status.OK)):
            run_spider("domoplius")
        row = ScrapeRun.objects.get()
        assert (row.property_type, row.attempt, row.retry_of) == ("house", 1, None)

    def test_a_target_that_cannot_start_does_not_stop_the_next(self, two_targets) -> None:
        with patch("subprocess.run", side_effect=[OSError("fork failed"), _done()]) as run:
            result = run_spider("domoplius")
        assert run.call_count == 2
        house, plot = ScrapeRun.objects.order_by("pk")
        assert house.finish_reason == "error: OSError"
        assert plot.property_type == "plot"
        assert result["crawls"][0]["error"] == "OSError: fork failed"
        assert result["crawls"][1]["exit_code"] == 0

    def test_a_timed_out_target_does_not_stop_the_next(self, two_targets) -> None:
        timeout = subprocess.TimeoutExpired(cmd=["scrapy"], timeout=3600)
        with patch("subprocess.run", side_effect=[timeout, _done()]) as run:
            result = run_spider("domoplius")
        assert run.call_count == 2
        assert [c["timed_out"] for c in result["crawls"]] == [True, False]

    def test_an_error_outside_the_subprocess_does_not_stop_the_next(self, two_targets) -> None:
        # The database refusing the first row, for example.
        real_crawl = tasks._crawl
        calls = []

        def crawl(source, target, *args, **kwargs):
            calls.append(target.property_type)
            if target.property_type == "house":
                raise RuntimeError("db is gone")
            return real_crawl(source, target, *args, **kwargs)

        with (
            patch("apps.listings.tasks._crawl", side_effect=crawl),
            patch("subprocess.run", return_value=_done()),
        ):
            result = run_spider("domoplius")
        assert calls == ["house", "plot"]
        assert result["crawls"][0]["error"] == "RuntimeError: db is gone"
        assert result["crawls"][0]["run_id"] is None
        assert result["crawls"][1]["run_id"] == ScrapeRun.objects.get().pk

    def test_health_bookkeeping_errors_never_fail_the_crawl(self, two_targets) -> None:
        with (
            patch("apps.listings.health.record_run", side_effect=RuntimeError("bug")),
            patch("subprocess.run", side_effect=_closes(ScrapeRun.Status.OK)) as run,
        ):
            result = run_spider("domoplius")
        assert run.call_count == 2
        assert [c["error"] for c in result["crawls"]] == ["", ""]

    @pytest.mark.parametrize("stop", [KeyboardInterrupt, SystemExit, SoftTimeLimitExceeded])
    def test_worker_shutdown_or_time_limit_stops_the_task(self, two_targets, queued, stop) -> None:
        with patch("subprocess.run", side_effect=stop()) as run, pytest.raises(stop):
            run_spider("domoplius")
        assert run.call_count == 1  # the plot target never started
        row = ScrapeRun.objects.get()
        assert row.status == ScrapeRun.Status.FAILED
        assert row.finish_reason == f"error: {stop.__name__}"
        # The interrupted scan comes back by itself once the worker is up again.
        queued.assert_called_once_with(
            args=["domoplius"], kwargs={"retry_of": row.pk}, countdown=600
        )


class TestRunRetries:
    def test_failed_run_queues_a_retry_in_ten_minutes(self, queued) -> None:
        before = timezone.now()
        with patch("subprocess.run", return_value=_failed_exit()):
            result = run_spider("domoplius")
        row = ScrapeRun.objects.get()
        queued.assert_called_once_with(
            args=["domoplius"], kwargs={"retry_of": row.pk}, countdown=600
        )
        assert result["crawls"][0]["retry_in_s"] == 600
        ten = timedelta(minutes=10)
        assert before + ten <= _backoff() <= timezone.now() + ten

    def test_timeout_queues_a_retry_too(self, queued) -> None:
        timeout = subprocess.TimeoutExpired(cmd=["scrapy"], timeout=3600)
        with patch("subprocess.run", side_effect=timeout):
            run_spider("domoplius")
        assert queued.call_args.kwargs["countdown"] == 600

    def test_retries_count_up_back_off_and_stop(self, queued) -> None:
        with patch("subprocess.run", return_value=_failed_exit()):
            run_spider("domoplius")
            countdowns = [queued.call_args.kwargs["countdown"]]
            for _ in range(3):
                retry_kwargs = queued.call_args.kwargs["kwargs"]
                queued.reset_mock()
                run_spider("domoplius", **retry_kwargs)
                if queued.called:
                    countdowns.append(queued.call_args.kwargs["countdown"])
        assert countdowns == [600, 1800, 5400]  # 10, 30, 90 minutes; none after the 4th try
        first, *retries = ScrapeRun.objects.order_by("pk")
        assert [r.attempt for r in (first, *retries)] == [1, 2, 3, 4]
        assert all(r.retry_of_id == first.pk for r in retries)
        assert first.retry_of_id is None

    def test_retry_repeats_the_call_s_own_args(self) -> None:
        with patch("subprocess.run", return_value=_failed_exit()) as run:
            run_spider("domoplius", max_pages=1)
            failed = ScrapeRun.objects.get()
            run_spider("domoplius", retry_of=failed.pk)
        pairs = _a_args(run.call_args.args[0])
        assert "max_pages=1" in pairs
        assert "max_pages=10" not in pairs
        assert ScrapeRun.objects.latest("pk").args == failed.args

    def test_retry_keeps_the_trigger(self) -> None:
        with patch("subprocess.run", return_value=_failed_exit()):
            run_spider("domoplius", trigger="beat")
            failed = ScrapeRun.objects.get()
            run_spider("domoplius", retry_of=failed.pk)
        assert ScrapeRun.objects.latest("pk").trigger == ScrapeRun.Trigger.BEAT

    def test_retry_is_skipped_when_a_newer_run_already_started(self) -> None:
        with patch("subprocess.run", return_value=_failed_exit()):
            run_spider("domoplius")
        failed = ScrapeRun.objects.get()
        baker.make(ScrapeRun, spider="domoplius", status="ok", started_at=timezone.now())
        SourceState.objects.update(backoff_until=timezone.now())  # the retry is due now
        with patch("subprocess.run") as run:
            result = run_spider("domoplius", retry_of=failed.pk)
        run.assert_not_called()
        assert result["skipped"] == "a newer run of this target already started"
        assert _backoff() is None

    def test_retry_of_a_missing_run_is_skipped(self) -> None:
        with patch("subprocess.run") as run:
            result = run_spider("domoplius", retry_of=999_999)
        run.assert_not_called()
        assert "not found" in result["skipped"]

    def test_retry_takes_no_other_arguments(self) -> None:
        with pytest.raises(ValueError, match="no other arguments"):
            run_spider("domoplius", retry_of=1, max_pages=2)

    @pytest.mark.parametrize(
        ("status", "fields"),
        [
            (ScrapeRun.Status.BLOCKED, {"block_kind": "forbidden"}),
            (ScrapeRun.Status.BLOCKED, {"block_kind": "captcha", "needs_human": True}),
            (ScrapeRun.Status.FAILED, {"needs_human": True}),
            (ScrapeRun.Status.FAILED, {"block_kind": "rate_limited"}),
            (ScrapeRun.Status.EMPTY, {"errors": 0}),
            (ScrapeRun.Status.PARTIAL, {"errors": 3}),
            (ScrapeRun.Status.OK, {}),
        ],
    )
    def test_no_retry_for_blocked_needs_human_or_good_runs(self, queued, status, fields) -> None:
        with patch("subprocess.run", side_effect=_closes(status, **fields)):
            result = run_spider("domoplius")
        queued.assert_not_called()
        assert result["crawls"][0]["retry_in_s"] is None

    def test_empty_run_with_errors_is_retried(self, queued) -> None:
        with patch("subprocess.run", side_effect=_closes(ScrapeRun.Status.EMPTY, errors=2)):
            run_spider("domoplius")
        assert queued.call_args.kwargs["countdown"] == 600

    def test_paused_source_run_by_hand_is_not_retried(self, queued) -> None:
        with patch("subprocess.run", return_value=_failed_exit()):
            run_spider("aruodas")
        queued.assert_not_called()

    def test_scheduled_run_waits_for_a_queued_retry(self) -> None:
        with patch("subprocess.run", return_value=_failed_exit()):
            run_spider("domoplius")
        with patch("subprocess.run") as run:
            result = run_spider("domoplius", trigger="beat")
        run.assert_not_called()
        assert result["skipped"].startswith("an automatic retry or catch-up is queued")

    def test_manual_run_is_never_held_back(self) -> None:
        with patch("subprocess.run", return_value=_failed_exit()):
            run_spider("domoplius")
        with patch("subprocess.run", return_value=_done()) as run:
            run_spider("domoplius")
        run.assert_called_once()

    def test_scheduled_run_skips_when_an_automatic_run_just_started(self) -> None:
        _old_run("domoplius", hours=0.5, trigger="beat")
        with patch("subprocess.run") as run:
            result = run_spider("domoplius", trigger="beat")
        run.assert_not_called()
        assert result["skipped"].startswith("an automatic run started")

    def test_a_recent_manual_run_does_not_hold_back_the_schedule(self) -> None:
        _old_run("domoplius", hours=0.5, trigger="manual")
        with patch("subprocess.run", return_value=_done()) as run:
            run_spider("domoplius", trigger="beat")
        run.assert_called_once()

    def test_every_crawl_updates_health(self) -> None:
        with patch("subprocess.run", side_effect=_closes(ScrapeRun.Status.OK)):
            run_spider("domoplius")
        state = SourceState.objects.get(spider="domoplius")
        assert state.health == SourceState.Health.HEALTHY
        assert state.last_ok_at is not None


def _old_run(spider: str, hours: float, status: str = "ok", trigger: str = "beat") -> ScrapeRun:
    return baker.make(
        ScrapeRun,
        spider=spider,
        status=status,
        trigger=trigger,
        started_at=timezone.now() - timedelta(hours=hours),
    )


VILNIUS = ZoneInfo("Europe/Vilnius")
# A Monday morning after every daily scan time (06:00 to 08:20) and after Sunday's 04:00.
MONDAY_9 = datetime(2026, 11, 23, 9, 0, tzinfo=VILNIUS)


def _at(day: int, hour: int, minute: int = 0) -> datetime:
    """A moment in November 2026, Lithuanian time (the 22nd is a Sunday)."""
    return datetime(2026, 11, day, hour, minute, tzinfo=VILNIUS)


def _run_at(
    spider: str, when: datetime, status: str = "ok", trigger: str = "beat", **fields: object
) -> ScrapeRun:
    return baker.make(
        ScrapeRun, spider=spider, status=status, trigger=trigger, started_at=when, **fields
    )


def _queued_spiders(queued) -> list[str]:
    return [c.kwargs["args"][0] for c in queued.call_args_list]


class TestLastSlot:
    def test_a_daily_source_after_and_before_its_time(self) -> None:
        domoplius = get_source("domoplius")
        assert (domoplius.schedule.hour, domoplius.schedule.minute) == (6, 0)
        assert last_slot(domoplius, _at(23, 9)) == _at(23, 6)
        assert last_slot(domoplius, _at(23, 6)) == _at(23, 6)
        assert last_slot(domoplius, _at(23, 5, 59)) == _at(22, 6)

    def test_a_weekly_source_goes_back_to_its_weekday(self) -> None:
        tpdris = get_source("tpdris")
        assert (tpdris.schedule.day_of_week, tpdris.schedule.hour) == ("sun", 4)
        assert last_slot(tpdris, _at(23, 9)) == _at(22, 4)  # Monday: yesterday
        assert last_slot(tpdris, _at(28, 23)) == _at(22, 4)  # Saturday: six days back
        assert last_slot(tpdris, _at(22, 3)) == _at(15, 4)  # Sunday before 04:00: a week back


@pytest.fixture
def monday(monkeypatch):
    """Freeze the clock the catch-up code reads; returns a setter to move it."""

    def set_now(when: datetime) -> None:
        monkeypatch.setattr(tasks.timezone, "now", lambda: when)

    set_now(MONDAY_9)
    return set_now


class TestCatchUp:
    def test_queues_every_scheduled_source_once_spaced_out(self, queued, settings) -> None:
        result = catch_up_missed_scans()
        spiders = [s.spider for s in scheduled_sources()]
        assert result["queued"] == spiders
        assert [c.kwargs["args"] for c in queued.call_args_list] == [[s] for s in spiders]
        assert all(
            c.kwargs["kwargs"] == {"trigger": "beat", "catch_up": True}
            for c in queued.call_args_list
        )
        spacing = settings.SCAN_CATCH_UP_SPACING_MINUTES * 60
        assert [c.kwargs["countdown"] for c in queued.call_args_list] == [
            settings.SCAN_CATCH_UP_FIRST_DELAY_S + i * spacing for i in range(len(spiders))
        ]
        assert all(_backoff(s) is not None for s in spiders)

    def test_never_queues_twice(self, queued) -> None:
        catch_up_missed_scans()
        first = queued.call_count
        result = catch_up_missed_scans()
        assert queued.call_count == first
        assert result["queued"] == []
        assert set(result["skipped"].values()) == {"a retry or catch-up is already queued"}

    def test_sources_scanned_since_their_time_or_running_are_left_alone(
        self, queued, monday
    ) -> None:
        _run_at("domoplius", _at(23, 6, 1))  # on time this morning
        _run_at("realu", _at(23, 8), status="running")  # still crawling
        _run_at("alio", _at(22, 6, 20))  # yesterday's scan; today's 06:20 was missed
        catch_up_missed_scans()
        spiders = _queued_spiders(queued)
        assert "domoplius" not in spiders
        assert "realu" not in spiders
        assert "alio" in spiders

    def test_a_morning_missed_asleep_is_caught_up_even_after_a_late_scan_yesterday(
        self, queued, monday
    ) -> None:
        # The laptop slept through 06:00. Yesterday's scan was itself a late one (21:30), so
        # "no scan for a day" would wait until this evening; the scan time is what counts.
        _run_at("domoplius", _at(22, 21, 30))
        catch_up_missed_scans()
        assert "domoplius" in _queued_spiders(queued)

    def test_before_today_s_time_yesterday_s_scan_is_enough(self, queued, monday) -> None:
        monday(_at(23, 5))  # 05:00: today's 06:00 has not come yet
        _run_at("domoplius", _at(22, 6, 1))
        catch_up_missed_scans()
        assert "domoplius" not in _queued_spiders(queued)

    def test_a_scan_time_that_just_passed_is_given_time_to_start(
        self, queued, monday, settings
    ) -> None:
        settings.SCAN_CATCH_UP_GRACE_MINUTES = 30
        _run_at("domoplius", _at(22, 6, 1))
        monday(_at(23, 6, 10))  # ten minutes after 06:00: the scheduled run may still be queued
        catch_up_missed_scans()
        assert "domoplius" not in _queued_spiders(queued)
        monday(_at(23, 6, 40))
        SourceState.objects.update(backoff_until=None)
        queued.reset_mock()
        catch_up_missed_scans()
        assert "domoplius" in _queued_spiders(queued)

    def test_a_scan_shortly_before_its_time_counts_for_it(self, queued, monday, settings) -> None:
        settings.SCAN_CATCH_UP_SLACK_HOURS = 2
        _run_at("domoplius", _at(23, 5), trigger="manual")  # by hand, an hour early
        _run_at("alio", _at(23, 3), trigger="manual")  # too early for 06:20
        catch_up_missed_scans()
        spiders = _queued_spiders(queued)
        assert "domoplius" not in spiders
        assert "alio" in spiders

    def test_a_weekly_source_is_due_when_its_weekday_passed_without_a_scan(
        self, queued, monday
    ) -> None:
        _run_at("tpdris", _at(22, 4, 5))  # yesterday, Sunday 04:05
        catch_up_missed_scans()
        assert "tpdris" not in _queued_spiders(queued)
        SourceState.objects.update(backoff_until=None)
        ScrapeRun.objects.filter(spider="tpdris").update(started_at=_at(20, 12))  # Friday
        queued.reset_mock()
        catch_up_missed_scans()
        assert "tpdris" in _queued_spiders(queued)

    def test_paused_and_unbuilt_sources_are_not_caught_up(self, queued) -> None:
        catch_up_missed_scans()
        spiders = {c.kwargs["args"][0] for c in queued.call_args_list}
        assert not spiders & {"aruodas", "rasknt", "ntseptynetas"}

    def test_one_source_s_error_does_not_stop_the_others(self, queued) -> None:
        # One answer per queue call: a source may have two targets (house, plot).
        queued.side_effect = [RuntimeError("broker"), *[None] * (2 * len(scheduled_sources()))]
        result = catch_up_missed_scans()
        first = scheduled_sources()[0].spider
        assert result["skipped"][first] == "RuntimeError: broker"
        assert first not in result["queued"]
        assert len(result["queued"]) == len(scheduled_sources()) - 1
        assert not SourceState.objects.filter(spider=first, backoff_until__isnull=False).exists()

    def test_queued_catch_up_skips_when_the_source_was_scanned_meanwhile(self, monday) -> None:
        catch_up_missed_scans()
        SourceState.objects.filter(spider="domoplius").update(backoff_until=MONDAY_9)
        _run_at("domoplius", _at(23, 8, 30))
        with patch("subprocess.run") as run:
            result = run_spider("domoplius", trigger="beat", catch_up=True)
        run.assert_not_called()
        assert result["skipped"] == "scanned since the catch-up was queued"
        assert _backoff() is None

    def test_queued_catch_up_runs_and_lifts_its_backoff(self) -> None:
        catch_up_missed_scans()
        SourceState.objects.filter(spider="domoplius").update(backoff_until=timezone.now())
        with patch("subprocess.run", side_effect=_closes(ScrapeRun.Status.OK)) as run:
            run_spider("domoplius", trigger="beat", catch_up=True)
        run.assert_called_once()
        assert _backoff() is None
        assert ScrapeRun.objects.get().trigger == ScrapeRun.Trigger.BEAT

    # --- A crawl that did not finish is not the day's scan (finding 1) ---

    def test_a_crawl_killed_with_the_worker_does_not_count_and_is_closed(
        self, queued, monday
    ) -> None:
        # Started on time, then the worker died (pnpm stop, the laptop slept): the recorder
        # never closed the row. domoplius's time limit is an hour; at 09:00 it is long past.
        assert get_source("domoplius").timeout_s == 3600
        killed = _run_at("domoplius", _at(23, 6, 1), status="running", property_type="house")
        result = catch_up_missed_scans()
        assert "domoplius" in result["queued"]
        killed.refresh_from_db()
        assert (killed.status, killed.finish_reason) == ("failed", "interrupted")
        assert SourceState.objects.get(spider="domoplius").health != SourceState.Health.UNKNOWN

    def test_a_crawl_closed_as_interrupted_earlier_does_not_count_either(
        self, queued, monday
    ) -> None:
        # The recorder's own stale sweep writes the same reason.
        _run_at("domoplius", _at(23, 6, 1), status="failed", finish_reason="interrupted")
        catch_up_missed_scans()
        assert "domoplius" in _queued_spiders(queued)

    def test_a_crawl_inside_its_time_limit_is_left_alone_and_not_doubled(
        self, queued, monday
    ) -> None:
        # Both started at 07:30. skelbiu may crawl for two hours, domoplius for one.
        assert get_source("skelbiu").timeout_s == 7200
        live = _run_at("skelbiu", _at(23, 7, 30), status="running", property_type="house")
        dead = _run_at("domoplius", _at(23, 7, 30), status="running", property_type="house")
        result = catch_up_missed_scans()
        assert "skelbiu" not in result["queued"]
        assert "domoplius" in result["queued"]
        live.refresh_from_db()
        dead.refresh_from_db()
        assert (live.status, live.finish_reason) == ("running", "")
        assert (dead.status, dead.finish_reason) == ("failed", "interrupted")

    def test_a_queued_catch_up_does_not_start_beside_a_running_crawl(self, monday) -> None:
        catch_up_missed_scans()
        SourceState.objects.filter(spider="skelbiu").update(backoff_until=MONDAY_9)
        _run_at("skelbiu", _at(23, 8, 30), status="running", property_type="house")
        with patch("subprocess.run") as run:
            result = run_spider("skelbiu", trigger="beat", catch_up=True)
        run.assert_not_called()
        assert result["skipped"] == "scanned since the catch-up was queued"

    def test_a_finished_failed_crawl_counts_its_retries_take_over(self, queued, monday) -> None:
        # A crash or a timeout is a finished crawl: the retry ladder owns it, not catch-up.
        _run_at("domoplius", _at(23, 6, 1), status="failed", finish_reason="exit 1")
        _run_at("alio", _at(23, 6, 21), status="failed", finish_reason="timeout")
        catch_up_missed_scans()
        assert not {"domoplius", "alio"} & set(_queued_spiders(queued))

    def test_the_crawl_s_own_outcome_replaces_an_interrupted_mark(self, monday) -> None:
        # The crawl hit its time limit just as a catch-up check closed it: the worker that ran
        # it knows better and writes the real reason.
        row = _run_at("domoplius", _at(23, 7, 59), status="failed", finish_reason="interrupted")
        tasks._close_run(row.pk, "log", "timeout")
        row.refresh_from_db()
        assert (row.status, row.finish_reason) == ("failed", "timeout")

    # --- Catch-up is per target (finding 2) ---

    def test_only_the_target_that_did_not_finish_is_queued(
        self, queued, monday, two_targets
    ) -> None:
        _run_at("domoplius", _at(23, 6, 1), property_type="house")
        _run_at("domoplius", _at(23, 6, 30), status="running", property_type="plot")  # killed
        result = catch_up_missed_scans()
        calls = [c for c in queued.call_args_list if c.kwargs["args"] == ["domoplius"]]
        assert len(calls) == 1
        assert calls[0].kwargs["kwargs"] == {
            "trigger": "beat",
            "catch_up": True,
            "property_type": "plot",
        }
        assert result["targets"]["domoplius"] == ["plot"]
        SourceState.objects.filter(spider="domoplius").update(backoff_until=MONDAY_9)
        with patch("subprocess.run", side_effect=_closes(ScrapeRun.Status.OK)) as run:
            run_spider("domoplius", **calls[0].kwargs["kwargs"])
        run.assert_called_once()
        assert "target=plot" in _a_args(run.call_args.args[0])

    def test_a_source_with_every_target_scanned_is_left_alone(
        self, queued, monday, two_targets
    ) -> None:
        _run_at("domoplius", _at(23, 6, 1), property_type="house")
        _run_at("domoplius", _at(23, 6, 30), property_type="plot")
        catch_up_missed_scans()
        assert "domoplius" not in _queued_spiders(queued)

    def test_a_source_with_no_target_scanned_is_queued_whole_as_before(
        self, queued, monday, two_targets
    ) -> None:
        catch_up_missed_scans()
        calls = [c for c in queued.call_args_list if c.kwargs["args"] == ["domoplius"]]
        assert [c.kwargs["kwargs"] for c in calls] == [{"trigger": "beat", "catch_up": True}]

    def test_a_queued_whole_source_catch_up_runs_only_the_targets_still_missing(
        self, monday, two_targets
    ) -> None:
        catch_up_missed_scans()
        SourceState.objects.filter(spider="domoplius").update(backoff_until=MONDAY_9)
        _run_at("domoplius", _at(23, 8, 30), property_type="house")  # a scan by hand meanwhile
        with patch("subprocess.run", side_effect=_closes(ScrapeRun.Status.OK)) as run:
            run_spider("domoplius", trigger="beat", catch_up=True)
        run.assert_called_once()
        assert "target=plot" in _a_args(run.call_args.args[0])

    def test_a_hand_started_crawl_without_a_target_counts_for_every_target(
        self, queued, monday, two_targets
    ) -> None:
        _run_at("domoplius", _at(23, 6, 1), trigger="manual")  # property_type ""
        catch_up_missed_scans()
        assert "domoplius" not in _queued_spiders(queued)

    def test_runs_every_few_minutes_and_when_a_worker_starts(self) -> None:
        entry = celery_app.conf.beat_schedule["catch-up-missed-scans"]
        assert entry["task"] == "apps.listings.tasks.catch_up_missed_scans"
        assert entry["schedule"] == crontab(
            minute=f"*/{django_settings.SCAN_CATCH_UP_EVERY_MINUTES}"
        )
        with patch.object(celery_app, "send_task") as send:
            worker_ready.send(sender=None)
        send.assert_called_once_with(
            "apps.listings.tasks.catch_up_missed_scans", countdown=CATCH_UP_ON_START_DELAY_S
        )
