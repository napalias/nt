"""The live browser (apps/listings/live_browser.py): which pages may be opened, one session at
a time, the take-over on a block, what the screen shows, and a session's whole life in the
open_live_browser task. Celery, the profile lock and Chromium are faked; nothing launches."""

from datetime import timedelta
from unittest.mock import MagicMock, patch

import pytest
from django.core.cache import cache
from django.utils import timezone
from model_bakery import baker

from apps.listings import attention, live_browser
from apps.listings.live_browser import (
    CelerySnapshot,
    Ended,
    InvalidRequest,
    NothingOpen,
    QueuedTask,
    ScreenBusy,
    Unavailable,
)
from apps.listings.models import AttentionItem, LiveBrowserSession, ScrapeRun
from apps.listings.sources import get_source
from apps.listings.tasks import open_live_browser

pytestmark = pytest.mark.django_db

S = LiveBrowserSession.Status
P = LiveBrowserSession.Purpose
ONLINE = CelerySnapshot(available=True, queue_known=True)
SKELBIU = "https://www.skelbiu.lt/paieska/namai-kretingoje/"


@pytest.fixture
def online(monkeypatch):
    """A live browser worker answers."""
    monkeypatch.setattr(live_browser, "_inspect_celery", lambda: ONLINE)
    cache.delete(live_browser.SNAPSHOT_CACHE_KEY)


@pytest.fixture
def session_source(settings):
    settings.BROWSER_SESSION_SOURCES = ["skelbiu"]


def _item(spider="skelbiu", kind="captcha", url=SKELBIU + "?page=2", **fields):
    return baker.make(AttentionItem, spider=spider, kind=kind, url=url, **fields)


def _session(status=S.QUEUED, **fields):
    defaults = {"source": "skelbiu", "url": SKELBIU, "minutes": 30}
    if status not in LiveBrowserSession.ACTIVE_STATUSES:
        defaults["holds_screen"] = None
    return LiveBrowserSession.objects.create(status=status, **{**defaults, **fields})


class TestPageAllowed:
    @pytest.mark.parametrize(
        "url",
        [
            SKELBIU,
            "https://www.skelbiu.lt/skelbimai/namas-123.html?x=1",
            "http://skelbiu.lt/",  # the site without www.
            "https://login.skelbiu.lt/prisijungti",  # a subdomain of the site
            "https://WWW.SKELBIU.LT./",
        ],
    )
    def test_pages_on_the_sources_own_site(self, url):
        assert live_browser.page_allowed(get_source("skelbiu"), url)

    @pytest.mark.parametrize(
        "url",
        [
            "https://www.aruodas.lt/",  # another source's site
            "https://evilskelbiu.lt/",  # not a subdomain, only a lookalike
            "https://skelbiu.lt.evil.example/",
            "file:///etc/passwd",
            "javascript:alert(1)",
            "ftp://www.skelbiu.lt/",
            "https://user:pass@www.skelbiu.lt/",
            "https://www.skelbiu.lt:99999/",  # a malformed port
            "https://www.skelbiu.lt/" + "a" * 1000,  # longer than the row holds
            "",
        ],
    )
    def test_anything_else_is_refused(self, url):
        assert not live_browser.page_allowed(get_source("skelbiu"), url)

    def test_display_url_drops_query_and_fragment(self):
        assert live_browser.display_url(SKELBIU + "?q=secret#x") == SKELBIU
        assert live_browser.display_url("") == ""


class TestRequestOpen:
    def test_opens_the_first_start_url_by_default(
        self, online, django_capture_on_commit_callbacks, no_live_browser_publish
    ):
        with django_capture_on_commit_callbacks(execute=True):
            session = live_browser.request_open("skelbiu")
        assert session.url == SKELBIU
        assert session.purpose == P.MANUAL and session.status == S.QUEUED
        assert session.minutes == 30 and session.holds_screen is True
        no_live_browser_publish.assert_called_once_with(args=[session.pk])

    def test_a_page_of_the_site(self, online):
        session = live_browser.request_open("skelbiu", "  https://login.skelbiu.lt/x  ", minutes=5)
        assert session.url == "https://login.skelbiu.lt/x"
        assert session.minutes == 5

    def test_minutes_are_capped(self, online, settings):
        settings.BROWSER_SESSION_VIEW_MINUTES = 15
        assert live_browser.request_open("skelbiu", minutes=600).minutes == 15

    def test_zero_minutes_is_refused(self, online):
        with pytest.raises(InvalidRequest):
            live_browser.request_open("skelbiu", minutes=0)

    def test_only_registry_sources(self, online):
        with pytest.raises(InvalidRequest, match="Nežinomas šaltinis"):
            live_browser.request_open("nera-tokio")
        assert not LiveBrowserSession.objects.exists()

    def test_off_site_page_is_refused(self, online):
        with pytest.raises(InvalidRequest):
            live_browser.request_open("skelbiu", "https://www.aruodas.lt/")
        assert not LiveBrowserSession.objects.exists()

    def test_offline_is_refused_and_nothing_is_queued(self, no_live_browser_publish):
        with pytest.raises(Unavailable):
            live_browser.request_open("skelbiu")
        assert not LiveBrowserSession.objects.exists()
        no_live_browser_publish.assert_not_called()

    def test_one_session_at_a_time(self, online):
        live_browser.request_open("skelbiu")
        with pytest.raises(ScreenBusy):
            live_browser.request_open("domoplius")
        assert LiveBrowserSession.objects.count() == 1

    def test_a_closed_session_frees_the_screen(self, online):
        _session(status=S.CLOSED)
        assert live_browser.request_open("skelbiu").status == S.QUEUED

    def test_an_items_page_is_a_block_session(self, online, session_source):
        item = _item()
        session = live_browser.request_open("skelbiu", attention_item_id=item.pk)
        assert session.purpose == P.BLOCK
        assert session.attention_item_id == item.pk
        assert session.url == item.url

    def test_an_item_off_the_site_opens_the_start_url(self, online):
        item = _item(url="https://elsewhere.example/")
        assert live_browser.request_open("skelbiu", attention_item_id=item.pk).url == SKELBIU

    def test_a_mass_miss_item_opens_as_a_plain_look(self, online):
        item = _item(kind=AttentionItem.Kind.MASS_MISS)
        session = live_browser.request_open("skelbiu", attention_item_id=item.pk)
        assert session.purpose == P.MANUAL and session.attention_item_id == item.pk

    @pytest.mark.parametrize("problem", ["other_source", "closed", "missing"])
    def test_a_wrong_item_is_refused(self, online, problem):
        item = _item(spider="domoplius" if problem == "other_source" else "skelbiu")
        if problem == "closed":
            item.status = AttentionItem.Status.RESOLVED
            item.save()
        item_id = item.pk + 1000 if problem == "missing" else item.pk
        with pytest.raises(InvalidRequest):
            live_browser.request_open("skelbiu", attention_item_id=item_id)

    def test_a_broker_that_refuses_the_task_frees_the_screen(
        self, online, django_capture_on_commit_callbacks, no_live_browser_publish
    ):
        no_live_browser_publish.side_effect = ConnectionError("redis down")
        with django_capture_on_commit_callbacks(execute=True):
            session = live_browser.request_open("skelbiu")
        session.refresh_from_db()
        assert session.status == S.FAILED and session.holds_screen is None
        assert "eilę" in session.note


class TestClose:
    def test_nothing_open(self):
        with pytest.raises(NothingOpen):
            live_browser.request_close()

    def test_a_queued_session_closes_at_once(self):
        session = _session(status=S.QUEUED)
        closed = live_browser.request_close()
        assert closed.pk == session.pk
        assert closed.status == S.CLOSED and closed.holds_screen is None
        assert closed.ended_at is not None and closed.close_requested

    def test_an_open_session_is_asked_to_close(self):
        session = _session(status=S.OPEN, started_at=timezone.now())
        closed = live_browser.request_close()
        assert closed.pk == session.pk
        assert closed.status == S.OPEN and closed.close_requested

    def test_resolving_the_item_closes_its_session(self, session_source):
        item = _item()
        session = _session(status=S.OPEN, purpose=P.BLOCK, attention_item=item)
        with patch("apps.listings.tasks.resume_after_attention.delay"):
            attention.resolve(item)
        session.refresh_from_db()
        assert session.close_requested

    def test_dismissing_the_item_closes_its_session(self):
        item = _item()
        session = _session(status=S.QUEUED, purpose=P.BLOCK, attention_item=item)
        attention.dismiss(item)
        session.refresh_from_db()
        assert session.status == S.CLOSED

    def test_another_items_session_is_left_open(self):
        mine, other = _item(), _item(kind="login")
        session = _session(status=S.OPEN, purpose=P.BLOCK, attention_item=other)
        attention.dismiss(mine)
        session.refresh_from_db()
        assert not session.close_requested


class TestTakeOver:
    """A crawl in the live browser meets a wall: open_for_block opens the page for the owner."""

    def _block(self, spider="skelbiu", kind="captcha", url=SKELBIU + "?page=3"):
        return attention.open_for_block(spider, kind, url, None)

    def test_a_session_source_gets_a_block_session(
        self, session_source, django_capture_on_commit_callbacks, no_live_browser_publish
    ):
        with django_capture_on_commit_callbacks(execute=True):
            item = self._block()
        session = LiveBrowserSession.objects.get()
        assert session.purpose == P.BLOCK and session.attention_item_id == item.pk
        assert session.url == SKELBIU + "?page=3"
        assert session.status == S.QUEUED
        no_live_browser_publish.assert_called_once_with(args=[session.pk])

    def test_the_owners_message_points_to_the_activity_page(self, session_source, settings):
        settings.APP_BASE_URL = "http://app.test"
        item = self._block()
        assert "http://app.test/activity" in attention.steps_for(item)

    def test_a_blocked_page_off_the_site_opens_the_start_url(self, session_source):
        self._block(url="https://captcha.example/challenge")
        assert LiveBrowserSession.objects.get().url == SKELBIU

    def test_not_for_a_source_without_a_session(self):
        self._block()
        assert not LiveBrowserSession.objects.exists()

    def test_not_for_a_block_a_browser_does_not_clear(self, session_source):
        self._block(kind="forbidden")
        assert not LiveBrowserSession.objects.exists()

    def test_not_when_switched_off(self, session_source, settings):
        settings.LIVE_BROWSER_TAKE_OVER = False
        self._block()
        assert not LiveBrowserSession.objects.exists()

    def test_a_busy_screen_is_left_alone(self, session_source):
        busy = _session(status=S.OPEN, source="domoplius", url="https://domoplius.lt/")
        item = self._block()
        assert list(LiveBrowserSession.objects.all()) == [busy]
        assert item.status == AttentionItem.Status.OPEN  # the block itself is still queued

    def test_a_failing_take_over_never_fails_the_block(self, session_source):
        with patch.object(live_browser, "take_over_block", side_effect=RuntimeError("boom")):
            item = self._block()
        assert item.pk is not None


class TestExpireStale:
    def test_an_open_session_long_past_its_end_is_failed(self, settings):
        settings.LIVE_BROWSER_STALE_GRACE_MINUTES = 5
        now = timezone.now()
        stale = _session(status=S.OPEN, ends_at=now - timedelta(minutes=6))
        assert live_browser.expire_stale(now) == 1
        stale.refresh_from_db()
        assert stale.status == S.FAILED and stale.holds_screen is None

    def test_an_open_session_just_past_its_end_is_left(self):
        now = timezone.now()
        _session(status=S.OPEN, ends_at=now - timedelta(minutes=1))
        assert live_browser.expire_stale(now) == 0

    def test_a_session_queued_too_long_is_failed(self, settings):
        settings.LIVE_BROWSER_QUEUE_MAX_MINUTES = 60
        now = timezone.now()
        _session(requested_at=now - timedelta(minutes=61))
        assert live_browser.expire_stale(now) == 1
        assert live_browser.active_session() is None


class TestLiveStatus:
    def test_offline(self):
        status = live_browser.live_status()
        assert status.available is False and status.state == "offline"

    def test_idle(self, online):
        status = live_browser.live_status()
        assert status.available and status.state == "idle" and status.source is None

    def test_a_browser_scan(self, online):
        run = baker.make(
            ScrapeRun,
            spider="infostatyba",
            status=ScrapeRun.Status.RUNNING,
            started_at=timezone.now(),
            start_url="https://www.planuojustatyti.lt/statybos-leidimu-paieska?x=1",
        )
        baker.make(
            ScrapeRun,
            spider="domoplius",
            status=ScrapeRun.Status.RUNNING,
            started_at=timezone.now(),
        )
        status = live_browser.live_status()
        assert status.state == "scan"
        assert status.source == "infostatyba" and status.label == "Infostatyba"
        assert status.url == "https://www.planuojustatyti.lt/statybos-leidimu-paieska"
        assert status.running_run_id == run.pk

    def test_a_leftover_running_row_is_not_a_scan(self, online, settings):
        settings.ACTIVITY_RUNNING_MAX_HOURS = 6
        baker.make(
            ScrapeRun,
            spider="infostatyba",
            status=ScrapeRun.Status.RUNNING,
            started_at=timezone.now() - timedelta(hours=7),
        )
        assert live_browser.live_status().state == "idle"

    @pytest.mark.parametrize("purpose", [P.MANUAL, P.BLOCK])
    def test_an_open_session(self, online, purpose):
        now = timezone.now()
        session = _session(
            status=S.OPEN, purpose=purpose, started_at=now, ends_at=now + timedelta(minutes=30)
        )
        status = live_browser.live_status()
        assert status.state == purpose
        assert status.source == "skelbiu" and status.label == "Skelbiu.lt"
        assert status.session_id == session.pk and status.session_status == S.OPEN
        assert status.ends_at == session.ends_at

    def test_a_session_waiting_behind_a_scan(self, online):
        session = _session(status=S.QUEUED)
        run = baker.make(
            ScrapeRun, spider="tpdris", status=ScrapeRun.Status.RUNNING, started_at=timezone.now()
        )
        status = live_browser.live_status()
        assert status.state == "scan" and status.source == "tpdris"
        assert status.session_id == session.pk and status.session_status == S.QUEUED
        assert status.running_run_id == run.pk

    def test_a_queued_session_on_a_free_screen(self, online):
        _session(status=S.QUEUED)
        status = live_browser.live_status()
        assert status.state == "queued" and status.source == "skelbiu"

    def test_an_open_session_with_no_worker_is_offline(self):
        _session(status=S.OPEN, started_at=timezone.now())
        assert live_browser.live_status().state == "offline"


class TestCelerySnapshot:
    def test_cached(self, monkeypatch):
        calls = []

        def ask():
            calls.append(1)
            return ONLINE

        monkeypatch.setattr(live_browser, "_inspect_celery", ask)
        cache.delete(live_browser.SNAPSHOT_CACHE_KEY)
        assert live_browser.celery_snapshot().available
        assert live_browser.celery_snapshot().available
        assert len(calls) == 1

    def test_a_broker_that_does_not_answer_is_offline(self, monkeypatch):
        def ask():
            raise ConnectionError("redis down")

        monkeypatch.setattr(live_browser, "_inspect_celery", ask)
        cache.delete(live_browser.SNAPSHOT_CACHE_KEY)
        assert live_browser.celery_snapshot() == live_browser.OFFLINE

    def _inspector(self, ping, queues, reserved, scheduled):
        inspector = MagicMock()
        inspector.ping.return_value = ping
        inspector.active_queues.return_value = queues
        inspector.reserved.return_value = reserved
        inspector.scheduled.return_value = scheduled
        return inspector

    def test_reads_who_is_there_and_what_waits(self, settings):
        from config.celery import app

        reserved = {
            "browser@a": [
                {
                    "name": "apps.listings.tasks.run_spider",
                    "args": ["tpdris"],
                    "delivery_info": {"routing_key": "browser"},
                },
                {
                    "name": "apps.listings.tasks.open_live_browser",
                    "args": "(12,)",  # older Celery: a repr
                    "delivery_info": {"routing_key": "browser"},
                },
            ],
            "scraper@b": [{"name": "apps.classifier.tasks.cluster_listings", "args": []}],
        }
        scheduled = {
            "scraper@b": [
                {
                    "eta": "2026-11-26T10:00:00+00:00",
                    "request": {
                        "name": "apps.listings.tasks.run_spider",
                        "args": ["domoplius"],
                        "delivery_info": {"routing_key": "scraping"},
                    },
                }
            ]
        }
        inspector = self._inspector(
            {"browser@a": {"ok": "pong"}, "scraper@b": {"ok": "pong"}},
            {"browser@a": [{"name": "browser"}], "scraper@b": [{"name": "scraping"}]},
            reserved,
            scheduled,
        )
        with patch.object(app.control, "inspect", return_value=inspector):
            snapshot = _real_inspect()
        assert snapshot.available and snapshot.queue_known
        assert snapshot.queued == (
            QueuedTask("scan", "tpdris", "browser"),
            QueuedTask("live_browser", "", "browser", None, 12),
            QueuedTask(
                "scan",
                "domoplius",
                "scraping",
                timezone.datetime.fromisoformat("2026-11-26T10:00:00+00:00"),
            ),
        )

    def test_no_browser_worker_is_offline(self):
        from config.celery import app

        inspector = self._inspector(
            {"scraper@b": {"ok": "pong"}}, {"scraper@b": [{"name": "scraping"}]}, {}, {}
        )
        with patch.object(app.control, "inspect", return_value=inspector):
            snapshot = _real_inspect()
        assert not snapshot.available and snapshot.queue_known

    def test_no_worker_at_all(self):
        from config.celery import app

        inspector = self._inspector(None, None, None, None)
        with patch.object(app.control, "inspect", return_value=inspector):
            assert _real_inspect() == live_browser.OFFLINE


_REAL_INSPECT = live_browser._inspect_celery  # before conftest replaces it per test


def _real_inspect():
    return _REAL_INSPECT()


# --- A session's life in open_live_browser ------------------------------------------------------


class FakeLock:
    def __init__(self, fail: Exception | None = None):
        self.fail = fail
        self.acquired = self.released = 0

    def acquire(self):
        if self.fail:
            raise self.fail
        self.acquired += 1

    def release(self):
        self.released += 1


class FakeBrowser:
    def __init__(self, exits_after: int | None = None, exit_code: int = 0):
        self.exits_after = exits_after
        self.code = exit_code
        self.polls = 0
        self.stopped_with: float | None = None

    def running(self) -> bool:
        self.polls += 1
        return self.exits_after is None or self.polls <= self.exits_after

    def exit_code(self) -> int | None:
        gone = self.exits_after is not None and self.polls > self.exits_after
        return self.code if gone else None

    def stop(self, grace_s: float) -> None:
        self.stopped_with = grace_s


class Harness:
    """run_session with every outside thing faked. `on_sleep` runs at each poll's wait."""

    def __init__(self, browser=None, lock=None, on_sleep=None):
        self.browser = browser or FakeBrowser()
        self.lock = lock or FakeLock()
        self.on_sleep = on_sleep or (lambda n: None)
        self.commands: list[list[str]] = []
        self.locked: list[tuple[str, int]] = []
        self.sleeps = 0

    def lock_factory(self, source, minutes):
        self.locked.append((source, minutes))
        return self.lock

    def launch(self, command):
        self.commands.append(list(command))
        return self.browser

    def sleep(self, seconds):
        self.sleeps += 1
        self.on_sleep(self.sleeps)

    def run(self, session_id):
        return live_browser.run_session(
            session_id,
            lock_factory=self.lock_factory,
            executable=lambda: "/ms-playwright/chrome",
            launch=self.launch,
            profile=lambda source: f"/profiles/{source}",
            sleep=self.sleep,
        )


def _ask_close(session_id, after=1):
    def on_sleep(n):
        if n == after:
            LiveBrowserSession.objects.filter(pk=session_id).update(close_requested=True)

    return on_sleep


class TestRunSession:
    def test_open_then_closed_from_the_page(self, settings):
        settings.LIVE_BROWSER_STOP_GRACE_S = 7
        session = _session(minutes=20)
        harness = Harness(on_sleep=_ask_close(session.pk, after=2))
        result = harness.run(session.pk)
        session.refresh_from_db()
        assert result["ended"] == Ended.CLOSED_BY_OWNER
        assert session.status == S.CLOSED and session.holds_screen is None
        assert session.started_at is not None and session.ended_at is not None
        assert session.ends_at - session.started_at == timedelta(minutes=20)
        assert session.note == "Uždaryta iš puslapio."
        assert harness.locked == [("skelbiu", 20)]
        assert harness.lock.acquired == 1 and harness.lock.released == 1
        assert harness.browser.stopped_with == 7
        assert harness.commands == [
            [
                "/ms-playwright/chrome",
                "--user-data-dir=/profiles/skelbiu",
                "--no-first-run",
                "--no-default-browser-check",
                "--no-sandbox",
                "--lang=lt",
                "--window-position=0,0",
                "--window-size=1366,900",
                SKELBIU,
            ]
        ]

    def test_is_open_while_it_waits(self):
        session = _session()
        seen = []

        def on_sleep(n):
            seen.append(LiveBrowserSession.objects.get(pk=session.pk).status)
            LiveBrowserSession.objects.filter(pk=session.pk).update(close_requested=True)

        Harness(on_sleep=on_sleep).run(session.pk)
        assert seen == [S.OPEN]

    def test_the_owner_closed_the_window(self):
        session = _session()
        harness = Harness(browser=FakeBrowser(exits_after=1))
        assert harness.run(session.pk)["ended"] == Ended.WINDOW_CLOSED
        session.refresh_from_db()
        assert session.status == S.CLOSED and session.note == "Naršyklės langas uždarytas."
        assert harness.browser.stopped_with is not None  # helpers are stopped too
        assert harness.lock.released == 1

    def test_a_browser_that_dies_at_launch_is_a_failure_not_a_closed_window(self):
        # 4 Dec: Chromium refused the profile (exit code 21, a stale lock) and was gone before
        # the first look. That was recorded as "he closed the window".
        session = _session()
        harness = Harness(browser=FakeBrowser(exits_after=0, exit_code=21))
        result = harness.run(session.pk)
        assert result["result"] == S.FAILED and result["exit_code"] == 21
        session.refresh_from_db()
        assert session.status == S.FAILED and session.holds_screen is None
        assert "21" in session.note
        assert harness.browser.stopped_with is not None and harness.lock.released == 1

    def test_a_browser_killed_by_a_signal_is_a_failure(self):
        session = _session()
        result = Harness(browser=FakeBrowser(exits_after=3, exit_code=-9)).run(session.pk)
        assert result["result"] == S.FAILED
        session.refresh_from_db()
        assert session.status == S.FAILED

    def test_time_is_up(self, monkeypatch):
        session = _session(minutes=1)
        start = timezone.now()
        clock = {"now": start}
        monkeypatch.setattr(live_browser.timezone, "now", lambda: clock["now"])

        def on_sleep(n):
            clock["now"] = start + timedelta(seconds=30 * n)

        harness = Harness(on_sleep=on_sleep)
        assert harness.run(session.pk)["ended"] == Ended.TIMED_OUT
        assert harness.sleeps == 2  # 30 s, 60 s: then the minute is up
        session.refresh_from_db()
        assert session.status == S.CLOSED and session.note == "Užsidarė pasibaigus laikui."

    def test_a_locked_profile_fails_without_a_browser(self):
        session = _session()
        harness = Harness(lock=FakeLock(fail=RuntimeError("in use by scan")))
        assert harness.run(session.pk)["result"] == S.FAILED
        session.refresh_from_db()
        assert session.status == S.FAILED and "in use by scan" in session.note
        assert session.holds_screen is None
        assert harness.commands == []

    def test_a_browser_that_does_not_start_fails_and_releases_the_lock(self):
        session = _session()
        harness = Harness()
        harness.launch = MagicMock(side_effect=OSError("no display"))
        assert harness.run(session.pk)["result"] == S.FAILED
        session.refresh_from_db()
        assert session.status == S.FAILED and "OSError" in session.note
        assert harness.lock.released == 1

    def test_a_worker_shutdown_frees_the_screen(self):
        session = _session()

        def on_sleep(n):
            raise SystemExit(0)

        harness = Harness(on_sleep=on_sleep)
        with pytest.raises(SystemExit):
            harness.run(session.pk)
        session.refresh_from_db()
        assert session.status == S.FAILED and session.holds_screen is None
        assert harness.browser.stopped_with is not None and harness.lock.released == 1

    def test_closed_before_it_opened(self):
        session = _session(close_requested=True)
        harness = Harness()
        assert harness.run(session.pk)["result"] == S.CLOSED
        assert harness.locked == [] and harness.commands == []

    def test_closed_while_the_lock_was_taken_never_opens(self):
        """ "Uždaryti" lands between the task's first look and its switch to open."""
        session = _session()

        class ClosingLock(FakeLock):
            def acquire(self):
                super().acquire()
                live_browser.request_close()

        harness = Harness(lock=ClosingLock())
        assert harness.run(session.pk)["result"] == "closed before it opened"
        session.refresh_from_db()
        assert session.status == S.CLOSED and session.holds_screen is None
        assert harness.commands == [] and harness.lock.released == 1

    def test_waited_too_long(self, settings):
        settings.LIVE_BROWSER_QUEUE_MAX_MINUTES = 60
        session = _session(requested_at=timezone.now() - timedelta(minutes=61))
        assert Harness().run(session.pk)["result"] == S.FAILED

    def test_a_session_that_is_not_queued_is_left_alone(self):
        session = _session(status=S.CLOSED)
        assert Harness().run(session.pk)["result"] == "already closed"
        assert Harness().run(session.pk + 999)["result"] == "missing"

    def test_a_block_session_resolves_its_item_and_scans_again(
        self, session_source, django_capture_on_commit_callbacks
    ):
        item = _item()
        session = _session(purpose=P.BLOCK, attention_item=item, url=item.url)
        with (
            patch("apps.listings.tasks.resume_after_attention.delay") as resume,
            django_capture_on_commit_callbacks(execute=True),
        ):
            result = Harness(browser=FakeBrowser(exits_after=1)).run(session.pk)
        assert result["resolved"] is True
        item.refresh_from_db()
        assert item.status == AttentionItem.Status.RESOLVED
        assert item.resolution_note == "Išspręsta gyvoje naršyklėje"
        resume.assert_called_once_with(item.pk)

    def test_a_block_session_whose_browser_died_leaves_the_item_open(
        self, session_source, django_capture_on_commit_callbacks
    ):
        # Nothing was shown, so nothing was solved: no "Išspręsta" and no rescan.
        item = _item()
        session = _session(purpose=P.BLOCK, attention_item=item, url=item.url)
        with (
            patch("apps.listings.tasks.resume_after_attention.delay") as resume,
            django_capture_on_commit_callbacks(execute=True),
        ):
            result = Harness(browser=FakeBrowser(exits_after=0, exit_code=21)).run(session.pk)
        assert result["result"] == S.FAILED and "resolved" not in result
        item.refresh_from_db()
        assert item.status == AttentionItem.Status.OPEN
        resume.assert_not_called()

    def test_a_block_session_that_timed_out_leaves_the_item_open(self, monkeypatch):
        item = _item()
        session = _session(purpose=P.BLOCK, attention_item=item, minutes=1)
        start = timezone.now()
        clock = {"now": start}
        monkeypatch.setattr(live_browser.timezone, "now", lambda: clock["now"])

        def on_sleep(n):
            clock["now"] = start + timedelta(minutes=2)

        assert Harness(on_sleep=on_sleep).run(session.pk)["resolved"] is False
        item.refresh_from_db()
        assert item.status == AttentionItem.Status.OPEN

    def test_a_block_session_whose_item_was_solved_meanwhile_does_not_open(self):
        item = _item(status=AttentionItem.Status.RESOLVED)
        session = _session(purpose=P.BLOCK, attention_item=item)
        harness = Harness()
        assert harness.run(session.pk)["result"] == S.CLOSED
        assert harness.commands == []

    def test_the_task_runs_the_session(self):
        with patch.object(live_browser, "run_session", return_value={"ok": 1}) as run:
            assert open_live_browser(5) == {"ok": 1}
        run.assert_called_once_with(5)


class TestChromium:
    def test_env_keeps_the_screen_and_drops_secrets(self):
        env = live_browser.chromium_env(
            {
                "DISPLAY": ":99",
                "HOME": "/root",
                "PATH": "/bin",
                "DATABASE_URL": "x",
                "SECRET_KEY": "y",
            }
        )
        assert env == {"DISPLAY": ":99", "HOME": "/root", "PATH": "/bin"}

    # live_browser.profile_lock needs the scrapers package, which the backend image does not
    # have: it is tested in scrapers/tests/test_live_browser.py (SessionLockTest), which runs in
    # the scrapers image. A test here could only ever skip.
