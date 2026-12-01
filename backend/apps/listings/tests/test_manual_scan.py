"""Scans started by hand on /scans (apps/listings/manual_scan.py, POST /api/scrapes/run) and the
schedule fields of GET /api/scrapes/health."""

from datetime import datetime, timedelta
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest
from django.test import Client
from django.utils import timezone
from model_bakery import baker

from apps.listings import manual_scan
from apps.listings.models import ScrapeRun, SourceState
from apps.listings.sources import get_source, scheduled_sources
from apps.listings.tasks import next_slot

pytestmark = pytest.mark.django_db

VILNIUS = ZoneInfo("Europe/Vilnius")
DELAY = "apps.listings.tasks.run_spider.delay"


def _at(day: int, hour: int, minute: int = 0) -> datetime:
    """A moment in November 2026, Lithuanian time (the 22nd is a Sunday)."""
    return datetime(2026, 11, day, hour, minute, tzinfo=VILNIUS)


def _post(path: str, **headers: str):
    return Client().post(path, **headers)


class TestNextSlot:
    def test_a_daily_source_before_at_and_after_its_time(self) -> None:
        domoplius = get_source("domoplius")
        assert next_slot(domoplius, _at(23, 5, 59)) == _at(23, 6)
        assert next_slot(domoplius, _at(23, 6)) == _at(24, 6)  # the slot itself has come
        assert next_slot(domoplius, _at(23, 9)) == _at(24, 6)

    def test_a_weekly_source_goes_on_to_its_weekday(self) -> None:
        tpdris = get_source("tpdris")
        assert next_slot(tpdris, _at(23, 9)) == _at(29, 4)  # Monday: next Sunday
        assert next_slot(tpdris, _at(22, 3)) == _at(22, 4)  # Sunday before 04:00: today
        assert next_slot(tpdris, _at(22, 4)) == _at(29, 4)


class TestQueue:
    def test_queues_a_manual_run_once_committed(self, django_capture_on_commit_callbacks):
        with patch(DELAY) as delay, django_capture_on_commit_callbacks(execute=True):
            outcome = manual_scan.queue(get_source("domoplius"))
        assert outcome == manual_scan.Outcome("domoplius", True, manual_scan.Skip.NONE)
        delay.assert_called_once_with("domoplius")  # trigger defaults to manual
        assert SourceState.objects.get(spider="domoplius").manual_queued_at is not None

    def test_a_second_click_waits_for_the_first(self, django_capture_on_commit_callbacks):
        source = get_source("domoplius")
        with patch(DELAY) as delay, django_capture_on_commit_callbacks(execute=True):
            manual_scan.queue(source)
            again = manual_scan.queue(source)
        assert again.skip == manual_scan.Skip.QUEUED
        delay.assert_called_once()

    def test_once_the_run_starts_another_may_be_queued_after_it_ends(
        self, django_capture_on_commit_callbacks
    ):
        source = get_source("domoplius")
        now = timezone.now()
        with patch(DELAY), django_capture_on_commit_callbacks(execute=True):
            manual_scan.queue(source, now)
        run = baker.make(ScrapeRun, spider="domoplius", status="running", started_at=now)
        with patch(DELAY) as delay:
            assert manual_scan.queue(source, now).skip == manual_scan.Skip.RUNNING
            run.status = ScrapeRun.Status.OK
            run.save()
            assert manual_scan.queue(source, now).queued is True
        delay.assert_not_called()  # on_commit callbacks are not run without the capture

    def test_a_lost_task_stops_blocking_after_the_limit(self, settings):
        settings.SCAN_MANUAL_QUEUED_MAX_HOURS = 6
        now = timezone.now()
        baker.make(SourceState, spider="domoplius", manual_queued_at=now - timedelta(hours=7))
        with patch(DELAY):
            assert manual_scan.queue(get_source("domoplius"), now).queued is True

    def test_a_dead_running_row_does_not_block(self):
        source = get_source("domoplius")
        now = timezone.now()
        baker.make(
            ScrapeRun,
            spider="domoplius",
            status="running",
            started_at=now - timedelta(seconds=source.timeout_s + 60),
        )
        with patch(DELAY):
            assert manual_scan.queue(source, now).queued is True

    @pytest.mark.parametrize("spider", ["aruodas", "rasknt", "ntseptynetas"])
    def test_sources_off_the_schedule_are_never_queued(self, spider):
        with patch(DELAY) as delay:
            outcome = manual_scan.queue(get_source(spider))
        assert outcome.skip == manual_scan.Skip.NOT_SCHEDULED
        delay.assert_not_called()
        assert not SourceState.objects.filter(spider=spider, manual_queued_at__isnull=False)

    def test_all_queues_every_scheduled_source(self, django_capture_on_commit_callbacks):
        with patch(DELAY) as delay, django_capture_on_commit_callbacks(execute=True):
            outcomes = manual_scan.queue_all()
        expected = [s.spider for s in scheduled_sources()]
        assert [o.spider for o in outcomes] == expected
        assert [c.args[0] for c in delay.call_args_list] == expected


class TestRunEndpoint:
    def test_one_source(self, django_capture_on_commit_callbacks):
        with patch(DELAY) as delay, django_capture_on_commit_callbacks(execute=True):
            response = _post("/api/scrapes/run?spider=alio")
        assert response.status_code == 200
        assert response.json() == [
            {"spider": "alio", "label": get_source("alio").label, "queued": True, "skipped": ""}
        ]
        delay.assert_called_once_with("alio")

    def test_all_sources_and_a_repeat(self, django_capture_on_commit_callbacks):
        with patch(DELAY), django_capture_on_commit_callbacks(execute=True):
            first = _post("/api/scrapes/run").json()
            second = _post("/api/scrapes/run").json()
        assert all(row["queued"] for row in first)
        assert {row["skipped"] for row in second} == {"queued"}

    def test_a_paused_source_is_reported_not_queued(self):
        with patch(DELAY) as delay:
            rows = _post("/api/scrapes/run?spider=aruodas").json()
        assert rows[0]["queued"] is False and rows[0]["skipped"] == "not_scheduled"
        delay.assert_not_called()

    def test_unknown_source_is_404(self):
        with patch(DELAY) as delay:
            assert _post("/api/scrapes/run?spider=nope").status_code == 404
        delay.assert_not_called()

    def test_another_site_cannot_start_scans(self):
        with patch(DELAY) as delay:
            response = _post("/api/scrapes/run", HTTP_ORIGIN="https://evil.example")
        assert response.status_code == 403
        delay.assert_not_called()


class TestHealthScheduleFields:
    def _rows(self) -> dict[str, dict]:
        return {r["spider"]: r for r in Client().get("/api/scrapes/health").json()}

    def test_next_scan_and_schedule(self):
        rows = self._rows()
        assert rows["domoplius"]["schedule"] == "0 6 * * *"
        assert rows["domoplius"]["can_run"] is True
        nxt = datetime.fromisoformat(rows["domoplius"]["next_scan_at"])
        assert timezone.now() < nxt <= timezone.now() + timedelta(days=1)
        assert (nxt.astimezone(VILNIUS).hour, nxt.minute) == (6, 0)
        assert rows["aruodas"]["next_scan_at"] is None  # paused: no next scan
        assert rows["aruodas"]["can_run"] is False

    def test_running_and_waiting(self, django_capture_on_commit_callbacks):
        started = timezone.now() - timedelta(minutes=3)
        baker.make(ScrapeRun, spider="alio", status="running", started_at=started)
        with patch(DELAY), django_capture_on_commit_callbacks(execute=True):
            manual_scan.queue(get_source("domoplius"))
        rows = self._rows()
        running = datetime.fromisoformat(rows["alio"]["running_since"])
        assert abs(running - started) < timedelta(milliseconds=1)  # JSON keeps milliseconds
        assert rows["alio"]["manual_queued_at"] is None
        assert rows["domoplius"]["manual_queued_at"] is not None
        assert rows["domoplius"]["running_since"] is None
