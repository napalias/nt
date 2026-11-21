"""Request-level retries with exponential backoff, and a download timeout per fetch mode.

Scrapy's own RetryMiddleware retries at once (2 retries, no wait). BackoffRetryMiddleware
replaces it in settings.py and keeps its contract (RETRY_TIMES, RETRY_HTTP_CODES,
RETRY_EXCEPTIONS, the `dont_retry` / `max_retry_times` meta keys, the retry/* stats); it is a
subclass that only adds the wait. Scrapy 2.20 awaits a coroutine process_response /
process_exception, so the wait is an `await` on the reactor's loop, not a blocking sleep. The
downloader slot is free while a retry waits, so the site's other pages still go at
DOWNLOAD_DELAY and no extra concurrency is added.

What is retried: what can clear by waiting. Network errors and timeouts (RETRY_EXCEPTIONS),
408, 5xx gateway errors, and 429 (with a much longer wait). Never 401 or 403: that is a block,
and asking again is hammering; BlockDetectionMiddleware records it and the run says so.

How long: the n-th retry waits base * factor ** (n - 1), plus up to `jitter` more so parallel
retries do not line up, never more than the cap and never less than the source's own delay.
Defaults: 5 s, 15 s, 45 s. A 429 starts at 60 s (60, 180, 540 s), honours a Retry-After header
(seconds or an HTTP date) as a minimum, gives up when Retry-After asks for more than
NT_RETRY_AFTER_MAX_S, and also slows the whole site down (the slot delay) for the rest of the
crawl, so the requests queued behind it do not keep hitting the limit.
"""

from __future__ import annotations

import logging
import random
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import TYPE_CHECKING, Self
from urllib.parse import urlsplit

from scrapy.downloadermiddlewares.retry import RetryMiddleware
from scrapy.utils.asyncio import sleep
from scrapy.utils.response import response_status_message

if TYPE_CHECKING:
    from scrapy.crawler import Crawler
    from scrapy.http import Request, Response
    from scrapy.settings import BaseSettings

logger = logging.getLogger(__name__)

# A block, not a hiccup: never asked again, whatever RETRY_HTTP_CODES says.
NEVER_RETRY = frozenset({401, 403})
RATE_LIMITED = 429


def backoff_delay(
    retry_number: int,
    *,
    base: float,
    factor: float,
    cap: float,
    jitter: float,
    floor: float,
    rand: Callable[[], float] = random.random,
) -> float:
    """Seconds before the `retry_number`-th retry (1 = the first): base * factor ** (n - 1),
    capped, then up to `jitter` (a share) more, and never below `floor`."""
    if retry_number < 1:
        raise ValueError(f"retry_number starts at 1, got {retry_number}")
    nominal = min(base * factor ** (retry_number - 1), cap)
    return max(nominal * (1 + jitter * rand()), floor)


def parse_retry_after(value: bytes | str | None, now: datetime | None = None) -> float | None:
    """Seconds a Retry-After header asks for: delta-seconds or an HTTP date. None when absent
    or unreadable; a date in the past is 0."""
    if value is None:
        return None
    text = value.decode("latin-1") if isinstance(value, bytes) else value
    text = text.strip()
    if not text:
        return None
    if text.isdigit():
        return float(text)
    try:
        when = parsedate_to_datetime(text)
    except (TypeError, ValueError, IndexError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return max(0.0, (when - (now or datetime.now(UTC))).total_seconds())


class BackoffRetryMiddleware(RetryMiddleware):
    """RetryMiddleware that waits before each retry (see the module docstring)."""

    def __init__(self, settings: BaseSettings) -> None:
        super().__init__(settings)
        self.retry_http_codes -= NEVER_RETRY
        self.base_s = settings.getfloat("NT_RETRY_BASE_S", 5.0)
        self.factor = settings.getfloat("NT_RETRY_FACTOR", 3.0)
        self.max_s = settings.getfloat("NT_RETRY_MAX_S", 120.0)
        self.jitter = settings.getfloat("NT_RETRY_JITTER", 0.2)
        self.rate_limit_base_s = settings.getfloat("NT_RETRY_429_BASE_S", 60.0)
        self.rate_limit_max_s = settings.getfloat("NT_RETRY_429_MAX_S", 600.0)
        self.retry_after_max_s = settings.getfloat("NT_RETRY_AFTER_MAX_S", 600.0)
        self.slot_delay_max_s = settings.getfloat("NT_RATE_LIMIT_SLOT_DELAY_MAX_S", 30.0)
        self.rand: Callable[[], float] = random.random

    @classmethod
    def from_crawler(cls, crawler: Crawler) -> Self:
        o = cls(crawler.settings)
        o.crawler = crawler
        return o

    # --- decisions (pure, unit-tested) ---

    def source_delay(self) -> float:
        """The source's own delay between requests: the floor of every wait."""
        spider = getattr(self.crawler, "spider", None)
        own = getattr(spider, "download_delay", None) if spider is not None else None
        return max(self.crawler.settings.getfloat("DOWNLOAD_DELAY"), float(own or 0))

    def delay_for(
        self, retry_number: int, status: int | None, retry_after: float | None
    ) -> float | None:
        """Seconds before this retry, or None to give up (Retry-After beyond what a crawl
        waits). `status` is None for a network error or timeout."""
        if retry_after is not None and retry_after > self.retry_after_max_s:
            return None
        rate_limited = status == RATE_LIMITED
        delay = backoff_delay(
            retry_number,
            base=self.rate_limit_base_s if rate_limited else self.base_s,
            factor=self.factor,
            cap=self.rate_limit_max_s if rate_limited else self.max_s,
            jitter=self.jitter,
            floor=self.source_delay(),
            rand=self.rand,
        )
        return max(delay, retry_after or 0.0)

    # --- Scrapy hooks ---

    async def process_response(self, request: Request, response: Response) -> Request | Response:
        if request.meta.get("dont_retry", False):
            return response
        status = response.status
        if status in NEVER_RETRY or status not in self.retry_http_codes:
            return response
        retry_after = parse_retry_after(response.headers.get(b"Retry-After"))
        delay = self.delay_for(request.meta.get("retry_times", 0) + 1, status, retry_after)
        stats = self.crawler.stats
        if delay is None:
            stats.inc_value("nt/retry/retry_after_too_long")
            logger.warning(
                "Not retrying %s: %d asks to wait %.0f s (more than %.0f s)",
                request.url,
                status,
                retry_after,
                self.retry_after_max_s,
            )
            return response
        if status == RATE_LIMITED:
            self._slow_down_site(request, delay)
        retry = self._retry(request, response_status_message(status))
        if retry is None:
            return response
        await self._wait(request, delay, str(status))
        return retry

    async def process_exception(self, request: Request, exception: Exception) -> Request | None:
        if request.meta.get("dont_retry", False):
            return None
        if not isinstance(exception, self.exceptions_to_retry):
            return None
        retry = self._retry(request, exception)
        if retry is None:
            return None
        delay = self.delay_for(request.meta.get("retry_times", 0) + 1, None, None)
        await self._wait(request, delay, type(exception).__name__)
        return retry

    async def _wait(self, request: Request, delay: float, reason: str) -> None:
        stats = self.crawler.stats
        stats.inc_value("nt/retry/waits")
        stats.inc_value("nt/retry/wait_seconds", round(delay))
        logger.info("Retrying %s in %.0f s (%s)", request.url, delay, reason)
        await sleep(delay)

    def _slow_down_site(self, request: Request, delay: float) -> None:
        """After a 429, space every request to that site at least min(delay, cap) apart for
        the rest of the crawl (the downloader slot AutoThrottle also adjusts)."""
        try:
            engine = self.crawler.engine
        except RuntimeError:  # no crawl running (Scrapy raises until the engine exists)
            return
        slots = getattr(getattr(engine, "downloader", None), "slots", None) or {}
        slot = slots.get(request.meta.get("download_slot"))
        if slot is None:
            return
        wanted = min(delay, self.slot_delay_max_s)
        if wanted > slot.delay:
            slot.delay = wanted
            self.crawler.stats.set_value("nt/retry/slot_delay_s", wanted)
            logger.warning(
                "Rate limited by %s: %.0f s between its requests from now on",
                urlsplit(request.url).hostname,
                wanted,
            )


class FetchModeTimeoutMiddleware:
    """A download timeout suited to how the request is fetched (NT_DOWNLOAD_TIMEOUTS_S):
    a real browser needs longer than plain HTTP. Runs before Scrapy's DownloadTimeoutMiddleware
    (350), which only fills in a timeout the request does not carry yet, so a spider's own
    `download_timeout` meta still wins."""

    def __init__(self, timeouts: Mapping[str, float], handlers: Mapping[str, object]) -> None:
        missing = {"plain", "curl_cffi", "playwright"} - set(timeouts)
        if missing:
            raise ValueError(f"NT_DOWNLOAD_TIMEOUTS_S lacks {sorted(missing)}")
        self.timeouts = {mode: float(seconds) for mode, seconds in timeouts.items()}
        self.handlers = handlers

    @classmethod
    def from_crawler(cls, crawler: Crawler) -> Self:
        settings = crawler.settings
        return cls(
            settings.getdict("NT_DOWNLOAD_TIMEOUTS_S"), settings.getdict("DOWNLOAD_HANDLERS")
        )

    def fetch_mode(self, request: Request) -> str:
        """playwright for browser-rendered requests, curl_cffi when the spider's handler for the
        scheme is the curl_cffi one, plain otherwise."""
        if request.meta.get("playwright"):
            return "playwright"
        handler = self.handlers.get(urlsplit(request.url).scheme)
        if handler is not None and "CurlCffiDownloadHandler" in str(handler):
            return "curl_cffi"
        return "plain"

    def process_request(self, request: Request) -> None:
        request.meta.setdefault("download_timeout", self.timeouts[self.fetch_mode(request)])
        return None
