"""Request-level retries with backoff and per-fetch-mode timeouts (realestate_spiders/retry.py).

Unit tests drive the middleware's hooks directly with the wait patched out; one end-to-end
crawl runs `scrapy runspider` with the project settings against a local HTTP server, so the
awaited wait is proven inside Scrapy's own engine. No network beyond 127.0.0.1, no database.

    docker compose exec scraper_worker python -m unittest tests.test_retry
"""

import asyncio
import json
import subprocess
import sys
import tempfile
import threading
import unittest
from collections import Counter
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from scrapy import Request, Spider
from scrapy.http import Response
from scrapy.settings import Settings
from scrapy.utils.test import get_crawler
from twisted.internet.error import TimeoutError

from realestate_spiders import settings as project_settings
from realestate_spiders.retry import (
    BackoffRetryMiddleware,
    FetchModeTimeoutMiddleware,
    backoff_delay,
    parse_retry_after,
)

SCRAPERS_DIR = Path(__file__).resolve().parent.parent
URL = "https://example.invalid/namai/1"
CURL = "realestate_spiders.handlers.CurlCffiDownloadHandler"
PLAYWRIGHT = "scrapy_playwright.handler.ScrapyPlaywrightDownloadHandler"


def _project_settings(**overrides: object) -> dict:
    # The reactor is the crawl process's business; a unit test installs none.
    names = [n for n in dir(project_settings) if n.isupper() and n != "TWISTED_REACTOR"]
    return {**{name: getattr(project_settings, name) for name in names}, **overrides}


def _middleware(**overrides: object) -> BackoffRetryMiddleware:
    crawler = get_crawler(Spider, _project_settings(**overrides))
    crawler.spider = crawler._create_spider("probe")
    middleware = BackoffRetryMiddleware.from_crawler(crawler)
    middleware.rand = lambda: 0.0  # no jitter, so the delays are exact
    return middleware


def _response(status: int, headers: dict | None = None, **meta: object) -> tuple[Request, Response]:
    request = Request(URL, meta=dict(meta))
    return request, Response(URL, status=status, headers=headers or {}, request=request)


class _Waits:
    """Patches the awaited sleep; `.delays` lists what each retry waited."""

    def __enter__(self) -> "_Waits":
        self.mock = AsyncMock()
        self.patcher = patch("realestate_spiders.retry.sleep", self.mock)
        self.patcher.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.patcher.stop()

    @property
    def delays(self) -> list[float]:
        return [call.args[0] for call in self.mock.await_args_list]


def _on_response(middleware: BackoffRetryMiddleware, request: Request, response: Response):
    return asyncio.run(middleware.process_response(request, response))


class BackoffDelayTest(unittest.TestCase):
    def _delay(self, n: int, rand: float = 0.0, floor: float = 3.0) -> float:
        return backoff_delay(
            n, base=5, factor=3, cap=120, jitter=0.2, floor=floor, rand=lambda: rand
        )

    def test_grows_five_fifteen_forty_five(self) -> None:
        self.assertEqual([self._delay(n) for n in (1, 2, 3)], [5, 15, 45])

    def test_jitter_only_adds(self) -> None:
        self.assertAlmostEqual(self._delay(1, rand=0.999), 5 * 1.1998, places=3)
        self.assertGreaterEqual(self._delay(2, rand=0.5), 15)

    def test_is_capped(self) -> None:
        self.assertEqual(self._delay(6), 120)

    def test_never_below_the_source_delay(self) -> None:
        self.assertEqual(self._delay(1, floor=10), 10)

    def test_retry_number_starts_at_one(self) -> None:
        with self.assertRaises(ValueError):
            self._delay(0)


class ParseRetryAfterTest(unittest.TestCase):
    NOW = datetime(2026, 11, 21, 12, 0, tzinfo=UTC)

    def test_seconds(self) -> None:
        self.assertEqual(parse_retry_after(b"120"), 120)
        self.assertEqual(parse_retry_after(" 30 "), 30)

    def test_http_date(self) -> None:
        when = format_datetime(self.NOW + timedelta(minutes=5), usegmt=True)
        self.assertEqual(parse_retry_after(when.encode(), now=self.NOW), 300)

    def test_past_date_is_zero(self) -> None:
        when = format_datetime(self.NOW - timedelta(minutes=5), usegmt=True)
        self.assertEqual(parse_retry_after(when, now=self.NOW), 0)

    def test_absent_or_unreadable(self) -> None:
        for value in (None, b"", "soon", "-5"):
            self.assertIsNone(parse_retry_after(value), value)


class RetryDecisionTest(unittest.TestCase):
    def test_transient_statuses_are_retried_after_five_seconds(self) -> None:
        for status in (408, 500, 502, 503, 504, 522, 524):
            middleware = _middleware()
            request, response = _response(status)
            with _Waits() as waits:
                result = _on_response(middleware, request, response)
            self.assertIsInstance(result, Request, status)
            self.assertEqual(result.meta["retry_times"], 1)
            self.assertEqual(waits.delays, [5], status)

    def test_401_and_403_are_never_retried(self) -> None:
        # Even when someone adds them to RETRY_HTTP_CODES: asking again is hammering.
        middleware = _middleware(RETRY_HTTP_CODES=[401, 403, 503])
        for status in (401, 403):
            request, response = _response(status)
            with _Waits() as waits:
                result = _on_response(middleware, request, response)
            self.assertIs(result, response, status)
            self.assertEqual(waits.delays, [])

    def test_other_answers_pass_through(self) -> None:
        middleware = _middleware()
        for status in (200, 301, 404, 410):
            request, response = _response(status)
            with _Waits() as waits:
                self.assertIs(_on_response(middleware, request, response), response)
            self.assertEqual(waits.delays, [])

    def test_waits_grow_per_retry_then_give_up(self) -> None:
        middleware = _middleware()
        delays = []
        for retry_times in (0, 1, 2):
            request, response = _response(503, retry_times=retry_times)
            with _Waits() as waits:
                self.assertIsInstance(_on_response(middleware, request, response), Request)
            delays += waits.delays
        self.assertEqual(delays, [5, 15, 45])
        request, response = _response(503, retry_times=3)  # RETRY_TIMES = 3 used up
        with _Waits() as waits:
            self.assertIs(_on_response(middleware, request, response), response)
        self.assertEqual(waits.delays, [])

    def test_wait_never_shorter_than_the_source_delay(self) -> None:
        middleware = _middleware(DOWNLOAD_DELAY=10)  # pamario-nt's robots.txt Crawl-delay
        request, response = _response(503)
        with _Waits() as waits:
            _on_response(middleware, request, response)
        self.assertEqual(waits.delays, [10])

    def test_429_waits_much_longer(self) -> None:
        middleware = _middleware()
        delays = []
        for retry_times in (0, 1, 2):
            request, response = _response(429, retry_times=retry_times)
            with _Waits() as waits:
                self.assertIsInstance(_on_response(middleware, request, response), Request)
            delays += waits.delays
        self.assertEqual(delays, [60, 180, 540])

    def test_429_honours_retry_after(self) -> None:
        middleware = _middleware()
        request, response = _response(429, {"Retry-After": "300"})
        with _Waits() as waits:
            self.assertIsInstance(_on_response(middleware, request, response), Request)
        self.assertEqual(waits.delays, [300])

    def test_short_retry_after_does_not_shorten_the_backoff(self) -> None:
        middleware = _middleware()
        request, response = _response(429, {"Retry-After": "1"})
        with _Waits() as waits:
            _on_response(middleware, request, response)
        self.assertEqual(waits.delays, [60])

    def test_retry_after_beyond_the_limit_gives_up(self) -> None:
        middleware = _middleware()
        request, response = _response(429, {"Retry-After": "3600"})
        with _Waits() as waits:
            self.assertIs(_on_response(middleware, request, response), response)
        self.assertEqual(waits.delays, [])
        stats = middleware.crawler.stats
        self.assertEqual(stats.get_value("nt/retry/retry_after_too_long"), 1)

    def test_retry_after_is_honoured_on_503_too(self) -> None:
        middleware = _middleware()
        request, response = _response(503, {"Retry-After": "20"})
        with _Waits() as waits:
            _on_response(middleware, request, response)
        self.assertEqual(waits.delays, [20])

    def test_429_slows_the_whole_site_down(self) -> None:
        middleware = _middleware()
        slot = SimpleNamespace(delay=3.0)
        middleware.crawler.engine = SimpleNamespace(
            downloader=SimpleNamespace(slots={"example.invalid": slot})
        )
        request, response = _response(429, download_slot="example.invalid")
        with _Waits():
            _on_response(middleware, request, response)
        self.assertEqual(slot.delay, 30)  # min(60 s wait, the 30 s slot cap)

    def test_dont_retry_is_respected(self) -> None:
        middleware = _middleware()
        request, response = _response(503, dont_retry=True)
        with _Waits() as waits:
            self.assertIs(_on_response(middleware, request, response), response)
        self.assertEqual(waits.delays, [])

    def test_waits_are_counted_in_the_stats(self) -> None:
        middleware = _middleware()
        request, response = _response(503)
        with _Waits():
            _on_response(middleware, request, response)
        stats = middleware.crawler.stats
        self.assertEqual(stats.get_value("nt/retry/waits"), 1)
        self.assertEqual(stats.get_value("nt/retry/wait_seconds"), 5)
        self.assertEqual(stats.get_value("retry/count"), 1)  # Scrapy's own stat still counts

    def test_network_timeout_is_retried_with_backoff(self) -> None:
        middleware = _middleware()
        request = Request(URL)
        with _Waits() as waits:
            result = asyncio.run(middleware.process_exception(request, TimeoutError()))
        self.assertIsInstance(result, Request)
        self.assertEqual(waits.delays, [5])

    def test_other_exceptions_are_not_retried(self) -> None:
        middleware = _middleware()
        with _Waits() as waits:
            result = asyncio.run(middleware.process_exception(Request(URL), ValueError("x")))
        self.assertIsNone(result)
        self.assertEqual(waits.delays, [])


class FetchModeTimeoutTest(unittest.TestCase):
    TIMEOUTS = {"plain": 30, "curl_cffi": 45, "playwright": 90}

    def _timeout(self, handler: str, **meta: object) -> float:
        middleware = FetchModeTimeoutMiddleware(self.TIMEOUTS, {"https": handler})
        request = Request(URL, meta=dict(meta))
        middleware.process_request(request)
        return request.meta["download_timeout"]

    def test_per_fetch_mode(self) -> None:
        plain = "scrapy.core.downloader.handlers.http11.HTTP11DownloadHandler"
        self.assertEqual(self._timeout(plain), 30)
        self.assertEqual(self._timeout(CURL), 45)
        self.assertEqual(self._timeout(PLAYWRIGHT, playwright=True), 90)
        # The project default handler without the playwright meta is plain Scrapy HTTP.
        self.assertEqual(self._timeout(PLAYWRIGHT), 30)

    def test_a_request_s_own_timeout_wins(self) -> None:
        self.assertEqual(self._timeout(CURL, download_timeout=5), 5)

    def test_every_mode_needs_a_timeout(self) -> None:
        with self.assertRaises(ValueError):
            FetchModeTimeoutMiddleware({"plain": 30}, {})


class ProjectSettingsTest(unittest.TestCase):
    """Politeness stays exactly as it was; retries are added on top."""

    def setUp(self) -> None:
        self.settings = Settings(_project_settings())

    def test_politeness_is_unchanged(self) -> None:
        self.assertIs(self.settings.getbool("ROBOTSTXT_OBEY"), False)  # owner's call, 2 Dec
        self.assertEqual(self.settings.getfloat("DOWNLOAD_DELAY"), 3)
        self.assertEqual(self.settings.getint("CONCURRENT_REQUESTS_PER_DOMAIN"), 1)

    def test_backoff_middleware_replaces_scrapy_s(self) -> None:
        middlewares = self.settings.getdict("DOWNLOADER_MIDDLEWARES")
        self.assertIsNone(middlewares["scrapy.downloadermiddlewares.retry.RetryMiddleware"])
        self.assertEqual(middlewares["realestate_spiders.retry.BackoffRetryMiddleware"], 550)
        # Before Scrapy's DownloadTimeoutMiddleware (350), which only fills in a gap.
        self.assertLess(middlewares["realestate_spiders.retry.FetchModeTimeoutMiddleware"], 350)

    def test_blocks_are_not_in_the_retry_codes(self) -> None:
        codes = {int(code) for code in self.settings.getlist("RETRY_HTTP_CODES")}
        self.assertFalse(codes & {401, 403})
        self.assertIn(429, codes)


# --- End to end: the awaited wait inside a real crawl ----------------------------------

SPIDER = """
import json
import scrapy


class ProbeSpider(scrapy.Spider):
    name = "probe"

    async def start(self):
        for path in self.paths.split(","):
            yield scrapy.Request(self.base + path, callback=self.parse, errback=self.failed)

    def parse(self, response):
        return None

    def failed(self, failure):
        return None

    def closed(self, reason):
        with open(self.out, "w") as f:
            json.dump(self.crawler.stats.get_stats(), f, default=str)
"""


class _FlakySite(BaseHTTPRequestHandler):
    hits: Counter = Counter()

    def do_GET(self) -> None:  # noqa: N802 (http.server API)
        self.hits[self.path] += 1
        first = self.hits[self.path] == 1
        if self.path == "/robots.txt":
            status, body = 200, b"User-agent: *\nAllow: /\n"
        elif self.path == "/flaky":
            status, body = (503 if first else 200), b"<html>ok</html>"
        elif self.path == "/slow":
            if first:
                threading.Event().wait(1.5)  # past the 0.5 s timeout the crawl is given
            status, body = 200, b"<html>ok</html>"
        else:  # /forbidden
            status, body = 403, b"<html>no</html>"
        try:
            self.send_response(status)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass  # the client gave up on /slow, as intended

    def log_message(self, *args: object) -> None:
        return None


class RetryCrawlTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _FlakySite)
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()

    def test_transient_failures_are_retried_after_a_wait_and_403_is_not(self) -> None:
        plain = "scrapy.core.downloader.handlers.http11.HTTP11DownloadHandler"
        with tempfile.TemporaryDirectory() as tmp:
            workdir = Path(tmp)
            (workdir / "probe_spider.py").write_text(SPIDER)
            out = workdir / "stats.json"
            settings = {
                "DOWNLOAD_DELAY": "0",
                "LOG_LEVEL": "WARNING",
                "NT_RETRY_BASE_S": "0.2",
                "NT_RETRY_JITTER": "0",
                "EXTENSIONS": json.dumps({"realestate_spiders.extensions.ScrapeRunRecorder": None}),
                "DOWNLOAD_HANDLERS": json.dumps({"http": plain, "https": plain}),
                "ITEM_PIPELINES": "{}",
                "NT_DOWNLOAD_TIMEOUTS_S": json.dumps(
                    {"plain": 0.5, "curl_cffi": 0.5, "playwright": 0.5}
                ),
            }
            cmd = [sys.executable, "-m", "scrapy", "runspider", str(workdir / "probe_spider.py")]
            for name, value in settings.items():
                cmd += ["-s", f"{name}={value}"]
            cmd += ["-a", f"base={self.base}", "-a", "paths=/flaky,/forbidden,/slow"]
            cmd += ["-a", f"out={out}"]
            result = subprocess.run(
                cmd, cwd=SCRAPERS_DIR, capture_output=True, text=True, timeout=120
            )
            if result.returncode != 0 or not out.exists():
                self.fail(f"crawl failed (exit {result.returncode}):\n{result.stderr[-3000:]}")
            stats = json.loads(out.read_text())

        self.assertEqual(_FlakySite.hits["/flaky"], 2)  # 503, waited, then 200
        self.assertEqual(_FlakySite.hits["/forbidden"], 1)  # a 403 is asked once
        self.assertEqual(_FlakySite.hits["/slow"], 2)  # timed out, waited, then answered
        self.assertEqual(stats.get("retry/count"), 2, stats)
        self.assertEqual(stats.get("nt/retry/waits"), 2, stats)
        self.assertEqual(stats.get("downloader/response_status_count/403"), 1, stats)
        # The flaky page and the slow one; robots.txt is not asked for (ROBOTSTXT_OBEY off).
        self.assertEqual(stats.get("downloader/response_status_count/200"), 2, stats)


if __name__ == "__main__":
    unittest.main()
