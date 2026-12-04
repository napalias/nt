"""Persistent browser profiles (item 18): the profile lock, pacing and caps, the opt-in
switch and the session middleware. No browser is started: these test the decisions."""

import asyncio
import json
import multiprocessing
import os
import random
import socket
import tempfile
import time
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

import django_setup

django_setup.setup()  # spider_closed records the session status through the ORM module

from apps.listings.blocks import BlockKind, stat_key  # noqa: E402
from apps.listings.sources import get_source  # noqa: E402
from scrapy import Request, Spider  # noqa: E402
from scrapy.exceptions import IgnoreRequest, NotConfigured  # noqa: E402
from scrapy.http import HtmlResponse  # noqa: E402
from scrapy.settings import Settings  # noqa: E402
from scrapy.utils.test import get_crawler  # noqa: E402

from realestate_spiders import browser_session as bs  # noqa: E402

URL = "https://example.lt/namai/"


class FakeClock:
    def __init__(self, now: float = 1_000_000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


class TempDirTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.dir = self.root / "demo"


class ProfileDirTest(unittest.TestCase):
    def test_source_name_becomes_a_subdirectory(self) -> None:
        self.assertEqual(bs.profile_dir("/profiles", "pamario-nt"), Path("/profiles/pamario-nt"))

    def test_path_tricks_are_refused(self) -> None:
        for name in ("../etc", "a/b", "", "UPPER"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                bs.profile_dir("/profiles", name)


class ProfileLockTest(TempDirTest):
    def lock(self, holder: str = "scan", clock: FakeClock | None = None, **kw) -> bs.ProfileLock:
        return bs.ProfileLock(self.dir, "demo", holder, 600, clock=clock or FakeClock(), **kw)

    def test_acquire_writes_who_holds_it_and_release_removes_it(self) -> None:
        lock = self.lock()
        info = lock.acquire()
        self.assertEqual(bs.ProfileLock.read(self.dir), info)
        self.assertEqual(info.holder, "scan")
        self.assertEqual(info.expires_at - info.acquired_at, 600)
        lock.release()
        self.assertFalse((self.dir / bs.LOCK_FILE).exists())

    def test_second_holder_gets_a_clear_message(self) -> None:
        self.lock("session-view").acquire()
        with self.assertRaises(bs.ProfileLocked) as ctx:
            self.lock("scan").acquire()
        message = str(ctx.exception)
        self.assertIn("demo", message)
        self.assertIn("session-view", message)
        self.assertIn("pnpm session-release demo", message)

    def test_expired_lock_is_taken_over(self) -> None:
        clock = FakeClock()
        self.lock("session-view", clock).acquire()
        clock.now += 601
        info = self.lock("scan", clock).acquire()
        self.assertEqual(info.holder, "scan")

    def test_lock_of_a_dead_process_on_this_host_is_stale(self) -> None:
        self.lock("scan", pid=999_999_999).acquire()
        info = self.lock("scan").acquire()  # same host, our own (live) pid
        self.assertNotEqual(info.pid, 999_999_999)

    def test_dead_pid_on_another_host_is_not_judged(self) -> None:
        # The other container's pids mean nothing here: only the expiry counts.
        self.lock("session-view", host="other-container", pid=999_999_999).acquire()
        with self.assertRaises(bs.ProfileLocked):
            self.lock("scan", host=socket.gethostname()).acquire()

    def test_release_leaves_a_lock_someone_else_took_over(self) -> None:
        clock = FakeClock()
        old = self.lock("scan", clock)
        old.acquire()
        clock.now += 601
        new = self.lock("session-view", clock)
        new.acquire()
        old.release()
        self.assertEqual(bs.ProfileLock.read(self.dir).token, new.token)

    def test_an_old_unreadable_lock_file_is_stale(self) -> None:
        self.dir.mkdir(parents=True)
        path = self.dir / bs.LOCK_FILE
        path.write_text("{half")
        old = time.time() - bs.UNREADABLE_LOCK_GRACE_S - 1
        os.utime(path, (old, old))
        with self.assertLogs("realestate_spiders.browser_session", "WARNING"):
            self.lock().acquire()

    def test_a_lock_file_still_being_written_is_held(self) -> None:
        # F15: a holder that has just created its lock file and not yet written it. Taking
        # that for stale let a second process take the profile the first one was opening.
        self.dir.mkdir(parents=True)
        (self.dir / bs.LOCK_FILE).touch()
        with self.assertRaises(bs.ProfileLocked) as ctx:
            self.lock().acquire()
        self.assertIn("pnpm session-release demo", str(ctx.exception))
        self.assertEqual((self.dir / bs.LOCK_FILE).read_text(), "")  # left alone

    def test_context_manager(self) -> None:
        with self.lock():
            self.assertIsNotNone(bs.ProfileLock.read(self.dir))
        self.assertIsNone(bs.ProfileLock.read(self.dir))

    def test_hold_must_be_positive(self) -> None:
        with self.assertRaises(ValueError):
            bs.ProfileLock(self.dir, "demo", "scan", 0)


class ChromiumLockTest(TempDirTest):
    """Chromium's own lock on a profile (SingletonLock -> "<host>-<pid>"). A killed Chromium
    leaves it behind, and a Chromium on another hostname refuses the profile for good: on
    4 Dec a restart gave the container a new hostname and every aruodas scan and every
    session window died at launch until the files were removed by hand."""

    def lock(self, **kw) -> bs.ProfileLock:
        return bs.ProfileLock(self.dir, "demo", "scan", 600, clock=FakeClock(), **kw)

    def leave_chromium_lock(self, owner: str) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.dir / "SingletonLock").symlink_to(owner)
        (self.dir / "SingletonCookie").symlink_to("5659967745949623485")
        (self.dir / "SingletonSocket").symlink_to("/tmp/org.chromium.Chromium.x/SingletonSocket")

    def chromium_files(self) -> list[str]:
        return sorted(name for name in bs.CHROMIUM_LOCK_FILES if os.path.lexists(self.dir / name))

    def test_a_lock_left_by_another_host_goes_once_the_profile_is_ours(self) -> None:
        self.leave_chromium_lock("a3504b9f29fd-2426")
        with self.assertLogs("realestate_spiders.browser_session", "WARNING") as logs:
            self.lock().acquire()
        self.assertEqual(self.chromium_files(), [])
        self.assertIn("a3504b9f29fd-2426", "\n".join(logs.output))

    def test_a_lock_of_a_dead_process_on_this_host_goes(self) -> None:
        self.leave_chromium_lock(f"{socket.gethostname()}-999999999")
        self.lock().acquire()
        self.assertEqual(self.chromium_files(), [])

    def test_a_lock_of_a_live_process_on_this_host_stays(self) -> None:
        # A Chromium that really runs here: launching a second one must fail, not corrupt.
        self.leave_chromium_lock(f"{socket.gethostname()}-{os.getpid()}")
        self.lock().acquire()
        self.assertEqual(self.chromium_files(), sorted(bs.CHROMIUM_LOCK_FILES))

    def test_a_lock_that_names_no_owner_goes(self) -> None:
        self.dir.mkdir(parents=True)
        (self.dir / "SingletonLock").write_text("")  # not a link: nobody to ask
        self.lock().acquire()
        self.assertEqual(self.chromium_files(), [])

    def test_nothing_is_touched_while_someone_else_holds_the_profile(self) -> None:
        self.leave_chromium_lock("other-container-77")
        self.lock(host="other-container", pid=77).acquire()
        self.assertEqual(self.chromium_files(), [])  # the holder's own acquire cleared it
        self.leave_chromium_lock("other-container-77")  # its Chromium starts
        with self.assertRaises(bs.ProfileLocked):
            self.lock().acquire()
        self.assertEqual(self.chromium_files(), sorted(bs.CHROMIUM_LOCK_FILES))

    def test_a_profile_with_no_chromium_lock_is_taken_quietly(self) -> None:
        with self.assertNoLogs("realestate_spiders.browser_session", "WARNING"):
            self.lock().acquire()

    def test_a_lock_that_cannot_be_removed_does_not_cost_the_profile(self) -> None:
        self.leave_chromium_lock("a3504b9f29fd-2426")
        with (
            mock.patch.object(
                bs, "clear_stale_chromium_lock", side_effect=PermissionError("read-only")
            ),
            self.assertLogs("realestate_spiders.browser_session", "WARNING"),
        ):
            info = self.lock().acquire()  # Chromium will say what is wrong; we still hold it
        self.assertEqual(info.holder, "scan")


def _contend(directory: str, start, done, results) -> None:
    """One process of ProfileLockRaceTest: try the lock when every process does, report, keep
    a won lock until every process has tried, then let it go."""
    lock = bs.ProfileLock(Path(directory), "demo", f"pid {os.getpid()}", 600)
    start.wait(timeout=30)
    try:
        lock.acquire()
        results.put("won")
    except bs.ProfileLocked:
        results.put("lost")
    except Exception as exc:  # anything else is a failure of the lock itself
        results.put(f"error: {exc!r}")
    done.wait(timeout=30)
    lock.release()


class ProfileLockRaceTest(unittest.TestCase):
    """F15: several real processes reach for one profile at the same moment; exactly one may
    hold it, also when they all find a stale lock to take over (the old unlink-and-create step
    let two of them win)."""

    PROCESSES = 6
    ROUNDS = 15

    def contend(self, directory: Path) -> list[str]:
        context = multiprocessing.get_context("fork")
        start = context.Barrier(self.PROCESSES)
        done = context.Barrier(self.PROCESSES)
        results = context.Queue()
        workers = [
            context.Process(target=_contend, args=(str(directory), start, done, results))
            for _ in range(self.PROCESSES)
        ]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(timeout=60)
            self.assertEqual(worker.exitcode, 0)
        return sorted(results.get(timeout=5) for _ in workers)

    def run_rounds(self, prepare) -> None:
        for round_ in range(self.ROUNDS):
            with tempfile.TemporaryDirectory() as tmp, self.subTest(round=round_):
                directory = Path(tmp) / "demo"
                prepare(directory)
                outcome = self.contend(directory)
                self.assertEqual(outcome, ["lost"] * (self.PROCESSES - 1) + ["won"])
                self.assertFalse((directory / bs.LOCK_FILE).exists())  # the winner let go

    def test_one_holder_when_the_profile_is_free(self) -> None:
        self.run_rounds(lambda directory: None)

    def test_one_holder_when_all_find_a_stale_lock(self) -> None:
        def stale(directory: Path) -> None:
            expired = bs.ProfileLock(directory, "demo", "scan", 1, clock=lambda: 0.0)
            expired.acquire()  # expired since 1970

        self.run_rounds(stale)


def pacing(**kw) -> bs.Pacing:
    values = dict(floor_s=5, extra_min_s=2, extra_max_s=8, max_pages=3, max_pages_per_day=5)
    values.update(kw)
    return bs.Pacing(**values)


class PacingTest(unittest.TestCase):
    def test_floor_cannot_go_below_the_politeness_floor(self) -> None:
        with self.assertRaises(ValueError):
            pacing(floor_s=2.9)

    def test_extra_wait_bounds_are_checked(self) -> None:
        for lo, hi in ((-1, 2), (5, 4)):
            with self.subTest(lo=lo, hi=hi), self.assertRaises(ValueError):
                pacing(extra_min_s=lo, extra_max_s=hi)

    def test_caps_must_be_positive(self) -> None:
        with self.assertRaises(ValueError):
            pacing(max_pages=0)
        with self.assertRaises(ValueError):
            pacing(max_pages_per_day=0)

    def test_from_settings_uses_the_source_delay_as_floor(self) -> None:
        settings = Settings({"DOWNLOAD_DELAY": 10, "BROWSER_SESSION_MAX_PAGES": 4})
        p = bs.Pacing.from_settings(settings)
        self.assertEqual((p.floor_s, p.max_pages), (10, 4))
        self.assertEqual(bs.Pacing.from_settings(Settings({"DOWNLOAD_DELAY": 0})).floor_s, 3)

    def test_gaps_stay_between_floor_plus_min_and_floor_plus_max(self) -> None:
        pacer = bs.Pacer(pacing(), rng=random.Random(1))
        gaps = [pacer.next_gap() for _ in range(500)]
        self.assertGreaterEqual(min(gaps), 7)
        self.assertLessEqual(max(gaps), 13)
        self.assertGreater(max(gaps) - min(gaps), 3)  # really random, not a constant

    def test_first_request_goes_at_once_later_ones_wait_out_the_gap(self) -> None:
        clock = FakeClock(0)
        pacer = bs.Pacer(pacing(extra_min_s=0, extra_max_s=0), clock=clock)
        self.assertEqual(pacer.wait_before_next(), 0)
        pacer.mark_sent()
        clock.now = 2
        self.assertEqual(pacer.wait_before_next(), 3)
        clock.now = 9
        self.assertEqual(pacer.wait_before_next(), 0)

    def test_page_cap(self) -> None:
        pacer = bs.Pacer(pacing(max_pages=2), clock=FakeClock())
        pacer.mark_sent()
        self.assertFalse(pacer.cap_reached)
        pacer.mark_sent()
        self.assertTrue(pacer.cap_reached)


class DayCounterTest(TempDirTest):
    def test_counts_per_day_and_resets_on_a_new_day(self) -> None:
        day = [date(2026, 11, 21)]
        counter = bs.DayCounter(self.dir, today=lambda: day[0])
        self.assertEqual(counter.count(), 0)
        counter.add()
        counter.add()
        self.assertEqual(bs.DayCounter(self.dir, today=lambda: day[0]).count(), 2)
        day[0] = date(2026, 11, 22)
        self.assertEqual(counter.count(), 0)
        self.assertEqual(counter.add(), 1)

    def test_garbage_file_counts_as_zero(self) -> None:
        self.dir.mkdir(parents=True)
        (self.dir / bs.PAGES_FILE).write_text(json.dumps({"date": "x", "pages": "many"}))
        self.assertEqual(bs.DayCounter(self.dir).count(), 0)


class DemoSpider(bs.BrowserSessionSpider, Spider):
    name = "demo"


class OtherSpider(bs.BrowserSessionSpider, Spider):
    name = "other"


def crawler_for(spidercls=DemoSpider, root: Path | None = None, **settings):
    values = {
        "BROWSER_SESSION_SOURCES": ["demo"],
        "BROWSER_PROFILES_DIR": str(root or "/nonexistent"),
        "DOWNLOAD_DELAY": 5,
        "BROWSER_SESSION_MAX_PAGES": 2,
        "BROWSER_SESSION_MAX_PAGES_PER_DAY": 3,
        "BROWSER_SESSION_EXTRA_WAIT_MIN_S": 0,
        "BROWSER_SESSION_EXTRA_WAIT_MAX_S": 0,
    }
    values.update(settings)
    crawler = get_crawler(spidercls, settings_dict=values)
    crawler.stats.open_spider()
    return crawler


class OptInTest(unittest.TestCase):
    def test_a_listed_spider_gets_the_session_settings(self) -> None:
        settings = crawler_for().settings
        self.assertEqual(settings.getdict("DOWNLOADER_MIDDLEWARES")[bs.MIDDLEWARE_PATH], 950)
        self.assertIsNone(settings["PLAYWRIGHT_PROCESS_REQUEST_HEADERS"])
        self.assertFalse(settings.getbool("COOKIES_ENABLED"))
        self.assertEqual(settings.getint("CONCURRENT_REQUESTS"), 1)
        self.assertEqual(settings.getint("CONCURRENT_REQUESTS_PER_DOMAIN"), 1)
        self.assertFalse(settings.getbool("RANDOMIZE_DOWNLOAD_DELAY"))
        self.assertEqual(settings.getdict("PLAYWRIGHT_CONTEXTS"), {})
        self.assertEqual(settings.getint("PLAYWRIGHT_MAX_CONTEXTS"), 1)

    def test_an_unlisted_spider_is_untouched(self) -> None:
        settings = crawler_for(OtherSpider).settings
        self.assertNotIn(bs.MIDDLEWARE_PATH, settings.getdict("DOWNLOADER_MIDDLEWARES"))
        self.assertNotIn("PLAYWRIGHT_PROCESS_REQUEST_HEADERS", settings)

    def test_only_aruodas_is_a_session_source_by_default(self) -> None:
        # The owner solves aruodas's captcha in the live browser (2 Dec 2026).
        from scrapy.utils.project import get_project_settings

        with mock.patch.dict("os.environ", {}, clear=False) as env:
            env.pop("BROWSER_SESSION_SOURCES", None)
            self.assertEqual(bs.session_sources(get_project_settings()), ("aruodas",))

    def test_middleware_is_not_configured_for_other_spiders(self) -> None:
        with self.assertRaises(NotConfigured):
            bs.BrowserSessionMiddleware.from_crawler(crawler_for(OtherSpider))

    def test_a_scan_holds_the_profile_no_longer_than_its_time_limit(self) -> None:
        # F15: run_spider kills a crawl at its source's timeout_s; a lock held past that
        # belongs to a dead scan, so it expires then (3600 s for aruodas, not 7200).
        class AruodasLike(bs.BrowserSessionSpider, Spider):
            name = "aruodas"

        crawler = crawler_for(AruodasLike, BROWSER_SESSION_SOURCES=["aruodas"])
        mw = bs.BrowserSessionMiddleware.from_crawler(crawler)
        self.assertEqual(get_source("aruodas").timeout_s, 3600)
        self.assertEqual(mw.lock.hold_s, 3600)

    def test_a_spider_outside_the_registry_keeps_the_hold_setting(self) -> None:
        mw = bs.BrowserSessionMiddleware.from_crawler(crawler_for())
        self.assertEqual(mw.lock.hold_s, 7200)


class MiddlewareTest(TempDirTest):
    def setUp(self) -> None:
        super().setUp()
        self.crawler = crawler_for(root=self.root)
        self.mw = bs.BrowserSessionMiddleware.from_crawler(self.crawler)
        self.stats = self.crawler.stats
        self.sleep = mock.patch("asyncio.sleep", new=mock.AsyncMock()).start()
        self.addCleanup(mock.patch.stopall)

    def send(self, url: str = URL, **meta) -> Request:
        request = Request(url, meta=meta)
        self.assertIsNone(asyncio.run(self.mw.process_request(request)))
        return request

    def test_requests_go_through_the_persistent_context(self) -> None:
        self.mw.spider_opened()
        request = self.send()
        self.assertTrue(request.meta["playwright"])
        self.assertEqual(request.meta["playwright_context"], bs.SESSION_CONTEXT)
        kwargs = request.meta["playwright_context_kwargs"]
        self.assertEqual(kwargs["user_data_dir"], str(self.dir))
        self.assertTrue(kwargs["headless"])
        self.assertNotIn("args", kwargs)  # no launch flags at all, so none that hide anything
        self.assertEqual(self.stats.get_value("nt/session/pages"), 1)

    def test_second_request_waits_at_least_the_floor(self) -> None:
        self.mw.spider_opened()
        self.send()
        self.send()
        waited = self.sleep.await_args.args[0]
        self.assertGreater(waited, 4.9)
        self.assertLessEqual(waited, 5)

    def test_page_cap_per_crawl(self) -> None:
        self.mw.spider_opened()
        self.send()
        self.send()
        with self.assertRaises(IgnoreRequest):
            self.send()
        self.assertEqual(self.stats.get_value("nt/session/skipped/page_cap"), 1)

    def test_a_request_routed_to_oxylabs_is_not_a_profile_page(self) -> None:
        # A full aruodas crawl is 3 lists and 75 ads, all fetched by the Oxylabs API when it is
        # configured. None of them opens the profile, so none counts against its caps (30 a
        # crawl cut every crawl to 30 of 78), waits at its pace or is marked as its page.
        self.mw.spider_opened()
        for _ in range(5):  # the page cap here is 2, the day cap 3
            request = self.send(download_handler="oxylabs")
            self.assertNotIn("playwright_context", request.meta)
        self.assertIsNone(self.stats.get_value("nt/session/pages"))
        self.assertEqual(bs.DayCounter(self.dir).count(), 0)
        self.sleep.assert_not_awaited()
        self.send()  # the profile's own budget is untouched
        self.assertEqual(self.stats.get_value("nt/session/pages"), 1)

    def test_an_oxylabs_answer_is_not_credited_to_the_profile(self) -> None:
        self.mw.spider_opened()
        request = self.send(download_handler="oxylabs")
        self.mw.process_response(request, HtmlResponse(URL, status=200, request=request))
        self.assertEqual(self.mw.good_pages, 0)

    def test_a_locked_profile_does_not_stop_an_oxylabs_request(self) -> None:
        bs.ProfileLock(self.dir, "demo", "session-view", 600, host="viewer").acquire()
        with self.assertLogs("realestate_spiders.browser_session", "WARNING"):
            self.mw.spider_opened()
        self.send(download_handler="oxylabs")  # no IgnoreRequest: the profile is not needed

    def test_day_cap_holds_across_crawls(self) -> None:
        bs.DayCounter(self.dir).path.parent.mkdir(parents=True, exist_ok=True)
        for _ in range(3):
            bs.DayCounter(self.dir).add()
        self.mw.spider_opened()
        with self.assertRaises(IgnoreRequest):
            self.send()
        self.assertEqual(self.stats.get_value("nt/session/skipped/day_cap"), 1)

    def test_locked_profile_means_no_request_reaches_the_site(self) -> None:
        bs.ProfileLock(self.dir, "demo", "session-view", 600, host="viewer").acquire()
        with self.assertLogs("realestate_spiders.browser_session", "WARNING"):
            self.mw.spider_opened()
        with self.assertRaises(IgnoreRequest) as ctx:
            self.send()
        self.assertIn("session-view", str(ctx.exception))
        self.assertEqual(self.stats.get_value("nt/session/profile_locked"), 1)

    def test_a_lock_that_cannot_be_taken_at_all_means_no_request_reaches_the_site(self) -> None:
        # The flock stayed busy, the directory is not writable: the scan does not go ahead
        # without the lock (it used to, for any error other than "someone holds it").
        with (
            mock.patch.object(self.mw.lock, "acquire", side_effect=TimeoutError("busy")),
            self.assertLogs("realestate_spiders.browser_session", "ERROR"),
        ):
            self.mw.spider_opened()
        with self.assertRaises(IgnoreRequest) as ctx:
            self.send()
        self.assertIn("busy", str(ctx.exception))
        self.assertIsNone(self.stats.get_value("nt/session/active"))

    def test_robots_txt_fetch_passes_untouched(self) -> None:
        self.mw.spider_opened()
        request = self.send("https://example.lt/robots.txt", dont_obey_robotstxt=True)
        self.assertNotIn("playwright", request.meta)
        self.assertIsNone(self.stats.get_value("nt/session/pages"))

    def test_lock_is_held_while_crawling_and_released_on_close(self) -> None:
        self.mw.spider_opened()
        self.assertEqual(bs.ProfileLock.read(self.dir).holder, "scan")
        with mock.patch("apps.listings.attention.record_session_status", create=True):
            self.mw.spider_closed()
        self.assertIsNone(bs.ProfileLock.read(self.dir))

    def test_session_status_after_real_pages_is_ok(self) -> None:
        self.mw.spider_opened()
        request = self.send()
        self.mw.process_response(request, HtmlResponse(URL, status=200, request=request))
        with mock.patch("apps.listings.attention.record_session_status", create=True) as rec:
            self.mw.spider_closed()
        rec.assert_called_once_with("demo", "ok")

    def test_session_status_after_a_captcha_needs_a_human(self) -> None:
        self.mw.spider_opened()
        request = self.send()
        self.mw.process_response(request, HtmlResponse(URL, status=200, request=request))
        self.stats.inc_value(stat_key(BlockKind.CAPTCHA))
        with mock.patch("apps.listings.attention.record_session_status", create=True) as rec:
            self.mw.spider_closed()
        rec.assert_called_once_with("demo", "needs_human")

    def test_nothing_fetched_records_nothing(self) -> None:
        self.mw.spider_opened()
        with mock.patch("apps.listings.attention.record_session_status", create=True) as rec:
            self.mw.spider_closed()
        rec.assert_not_called()


class AruodasCleanupTest(unittest.TestCase):
    """Bug B10: the aruodas spider carried evasion code for a source that stays off."""

    def setUp(self) -> None:
        from realestate_spiders.spiders.listings import aruodas

        self.module = aruodas
        self.spider_cls = aruodas.AruodasSpider

    def test_no_user_agent_pool(self) -> None:
        self.assertFalse(hasattr(self.module, "USER_AGENTS"))
        self.assertFalse(hasattr(self.spider_cls, "_next_user_agent"))

    def test_obeys_robots_and_passes_no_hiding_flags(self) -> None:
        settings = self.spider_cls.custom_settings
        self.assertNotIn("ROBOTSTXT_OBEY", settings)
        # The launch options are the project's (headless or headed, nothing else).
        self.assertNotIn("PLAYWRIGHT_LAUNCH_OPTIONS", settings)
        self.assertIsNone(settings["PLAYWRIGHT_PROCESS_REQUEST_HEADERS"])

    def test_docstring_names_perimeterx_not_cloudflare_as_the_wall(self) -> None:
        self.assertIn("PerimeterX", self.module.__doc__)
        self.assertNotIn("bypass", (self.spider_cls.__doc__ or "").lower())

    def test_requests_carry_no_user_agent_of_their_own(self) -> None:
        spider = self.spider_cls(max_pages=1)

        async def first():
            async for request in spider.start():
                return request

        request = asyncio.run(first())
        self.assertNotIn(b"User-Agent", request.headers)
        self.assertTrue(request.meta["playwright"])

    def test_can_scan_in_a_session_but_is_off_by_default(self) -> None:
        from apps.listings.sources import get_source

        self.assertTrue(issubclass(self.spider_cls, bs.BrowserSessionSpider))
        self.assertFalse(get_source("aruodas").enabled)
        settings = crawler_for(self.spider_cls, BROWSER_SESSION_SOURCES=[]).settings
        self.assertNotIn(bs.MIDDLEWARE_PATH, settings.getdict("DOWNLOADER_MIDDLEWARES"))


class CommandLineTest(TempDirTest):
    def setUp(self) -> None:
        super().setUp()
        env = mock.patch.dict("os.environ", {"BROWSER_PROFILES_DIR": str(self.root)})
        env.start()
        self.addCleanup(env.stop)

    def test_hold_runs_the_command_with_the_lock_and_releases_it(self) -> None:
        code = bs.main(["hold", "demo", "--minutes", "1", "--", "true"])
        self.assertEqual(code, 0)
        self.assertIsNone(bs.ProfileLock.read(self.dir))

    def test_hold_refuses_while_the_scan_has_the_profile(self) -> None:
        bs.ProfileLock(self.dir, "demo", "scan", 600, host="scraper").acquire()
        with mock.patch("sys.stderr"):
            self.assertEqual(bs.main(["hold", "demo", "--", "true"]), 3)

    def test_release_removes_any_lock(self) -> None:
        bs.ProfileLock(self.dir, "demo", "scan", 600, host="scraper").acquire()
        with mock.patch("sys.stdout"):
            self.assertEqual(bs.main(["release", "demo"]), 0)
        self.assertIsNone(bs.ProfileLock.read(self.dir))


if __name__ == "__main__":
    unittest.main()
