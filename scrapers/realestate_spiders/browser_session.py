"""Persistent browser profiles for sources that need a real browser (item 18).

A source that only works in a real browser (a login, a challenge a person passes once) can
scan through a **persistent Chromium profile**: one directory per source on the
`browser_profiles` Docker volume (`/profiles/<source>`). The owner opens that same profile in
a browser he can see (`pnpm session <source>`, docs/BROWSER_SESSIONS.md), logs in or passes
the check by hand, closes it, and the next scan reuses its cookies. No credentials pass
through the app: they live only in the profile.

Nothing here hides automation. The scan browser is Playwright's own Chromium, headless,
with its own user agent and its own headers (`PLAYWRIGHT_PROCESS_REQUEST_HEADERS = None`, so
Scrapy's user agent is not put on it). No stealth plugin, no flag that masks automation, no
rotation, no proxy.

Two switches, both needed, so nothing changes by accident:
1. the spider class mixes in `BrowserSessionSpider` (it can scan in a session), and
2. its name is in `BROWSER_SESSION_SOURCES` (env var, comma-separated; empty by default):
   the owner turned the session on for it.

With both, `apply_session_settings` gives that crawl one request at a time, the browser's
own headers and cookies, and `BrowserSessionMiddleware`, which
- takes the profile lock (`ProfileLock`) so the scan and the session browser never open
  one profile at once,
- paces requests: the source's delay as a floor plus a random extra wait,
- stops at a page cap per crawl and per day,
- sends every request through the persistent context, and
- records afterwards whether the profile still got real pages (SourceState.session_status).
"""

from __future__ import annotations

import argparse
import asyncio
import fcntl
import json
import logging
import os
import random
import re
import socket
import subprocess
import sys
import time
import uuid
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from apps.listings.blocks import BlockKind, stat_key
from apps.listings.sources import MIN_DELAY_S, get_source
from scrapy import Request, signals
from scrapy.crawler import Crawler
from scrapy.exceptions import IgnoreRequest, NotConfigured
from scrapy.http import Response
from scrapy.settings import BaseSettings

logger = logging.getLogger(__name__)

SOURCES_SETTING = "BROWSER_SESSION_SOURCES"
PROFILES_DIR_SETTING = "BROWSER_PROFILES_DIR"
DEFAULT_PROFILES_DIR = "/profiles"
MIDDLEWARE_PATH = "realestate_spiders.browser_session.BrowserSessionMiddleware"
# After UserAgentMiddleware (500) and CookiesMiddleware (700) in process_request order, so
# what it sets on the request is the last word before the download handler.
MIDDLEWARE_ORDER = 950

SESSION_CONTEXT = "session"  # the scrapy-playwright context name of the persistent profile
LOCK_FILE = ".nt-profile.lock"
# flock'ed while a ProfileLock reads, judges and writes LOCK_FILE (never holds any content).
MUTEX_FILE = ".nt-profile.lock.mutex"
MUTEX_WAIT_S = 10.0  # the most a process waits for that flock before giving up
# How long an unparsable lock file counts as held after it was written: one being written.
UNREADABLE_LOCK_GRACE_S = 60.0
PAGES_FILE = ".nt-pages.json"
STAT_PREFIX = "nt/session/"
LOCAL_TZ = ZoneInfo("Europe/Vilnius")  # the owner's day, for the per-day page cap

_SOURCE_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")  # sources.py's spider-name rule

# Kinds that mean the profile no longer gets real pages: a person has to look again.
SESSION_LOST_KINDS = (BlockKind.CAPTCHA, BlockKind.CHALLENGE, BlockKind.LOGIN)


def stat(name: str) -> str:
    return f"{STAT_PREFIX}{name}"


def session_sources(settings: BaseSettings) -> tuple[str, ...]:
    return tuple(s.strip() for s in settings.getlist(SOURCES_SETTING) if s.strip())


def is_session_source(settings: BaseSettings, source: str) -> bool:
    return source in session_sources(settings)


def scan_hold_s(settings: BaseSettings, source: str) -> float:
    """How long a scan of `source` holds the profile lock: BROWSER_SESSION_SCAN_HOLD_S, but no
    longer than the source's time limit (`timeout_s`), at which run_spider kills the crawl, so
    a killed scan's lock is free as soon as the scan is certainly gone."""
    hold_s = settings.getfloat("BROWSER_SESSION_SCAN_HOLD_S", 7200)
    try:
        return min(hold_s, get_source(source).timeout_s)
    except ValueError:  # not a registry source (a test spider): the setting alone
        return hold_s


def profile_dir(root: str | Path, source: str) -> Path:
    """`/profiles/<source>`. The name is checked: it becomes a path."""
    if not _SOURCE_NAME.match(source):
        raise ValueError(f"Invalid source name for a browser profile: {source!r}")
    return Path(root) / source


# --- The profile lock ---------------------------------------------------------------------


@dataclass(frozen=True)
class LockInfo:
    holder: str  # "scan" or "session-view": who has the profile open
    host: str  # container hostname: a pid only means something on the same host
    pid: int
    token: str  # proves ownership on release
    acquired_at: float  # epoch seconds
    expires_at: float  # after this the lock is stale, whoever holds it

    def describe(self) -> str:
        def at(ts: float) -> str:
            return datetime.fromtimestamp(ts, LOCAL_TZ).strftime("%Y-%m-%d %H:%M")

        return (
            f"{self.holder} (host {self.host}, pid {self.pid}, since {at(self.acquired_at)}, "
            f"until {at(self.expires_at)} at the latest)"
        )


class ProfileLocked(Exception):
    """Somebody else has the profile open. The message says who, and what to do."""

    def __init__(self, source: str, info: LockInfo) -> None:
        self.source = source
        self.info = info
        super().__init__(
            f"The browser profile of {source} is in use by {info.describe()}. "
            "Close the session browser (or wait for the scan) and try again. If nothing is "
            f"running any more: pnpm session-release {source}"
        )


def pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # exists, belongs to someone else
    return True


# Chromium's own lock on a profile directory: SingletonLock is a link whose target reads
# "<hostname>-<pid>"; the other two belong to it.
CHROMIUM_LOCK_FILES = ("SingletonLock", "SingletonCookie", "SingletonSocket")


def chromium_lock_owner(directory: Path) -> tuple[str, int] | None:
    """(host, pid) of the Chromium that wrote the profile's SingletonLock, or None when the
    lock is there but names nobody (a plain file, a target in another shape). Raises
    FileNotFoundError when there is no lock."""
    path = directory / CHROMIUM_LOCK_FILES[0]
    try:
        target = os.readlink(path)
    except FileNotFoundError:
        raise
    except OSError:  # not a link
        return None
    host, dash, pid = target.rpartition("-")
    if not dash or not host or not pid.isdigit():
        return None
    return host, int(pid)


def clear_stale_chromium_lock(directory: Path, host: str) -> bool:
    """Remove Chromium's own lock files when the Chromium that wrote them is gone. Returns
    whether anything was removed.

    A killed Chromium leaves SingletonLock behind. Started again on the same host it sees the
    dead pid and takes the profile, but a lock written under another hostname it cannot judge:
    it exits with "the profile appears to be in use ... on another computer". Every recreated
    container has a new hostname, so one kill followed by a restart shut the profile for good
    (4 Dec 2026: every aruodas scan ended empty with a TargetClosedError, and the window
    opened for the owner died at once).

    Call it only while holding the ProfileLock: then no scan or session of ours has the
    profile open, so a lock from another host, from a dead process here, or one that names
    nobody is stale. A lock of a process alive on this host is left: that Chromium runs, and
    a second one must fail rather than share the profile."""
    try:
        owner = chromium_lock_owner(directory)
    except FileNotFoundError:
        return False
    if owner is not None and owner[0] == host and pid_alive(owner[1]):
        return False
    logger.warning(
        "Removing Chromium's stale profile lock in %s (left by %s)",
        directory,
        f"{owner[0]}-{owner[1]}" if owner else "nobody it names",
    )
    for name in CHROMIUM_LOCK_FILES:
        (directory / name).unlink(missing_ok=True)
    return True


class ProfileLock:
    """A lock file in the profile directory that the scan and the session browser respect.

    A lock is stale, and taken over, once its `expires_at` has passed, or when it was taken on
    this same host by a process that no longer exists. The two containers have different
    hostnames, so across them only the expiry counts: that is why every holder states a
    maximum hold time.

    Two processes can never both hold it. Reading the lock, judging it and writing ours happen
    under an exclusive `flock` on a second file (MUTEX_FILE; the kernel drops it when its
    holder dies, so it cannot go stale), and the lock file is written whole under another name
    and moved into place, so nobody sees it half written. Checking, then deleting a stale lock
    and creating a new one without that, let every process that found the same stale lock
    delete the one the first had just made and think it held the profile. A lock file that
    cannot be parsed is held for UNREADABLE_LOCK_GRACE_S after it was last written (a writer
    of an older version, which created the file empty first, may still be filling it), then
    stale.

    Chromium's own SingletonLock would also refuse a second user, but only with a dialog or a
    crash and without saying who holds it; this one gives a clear message first. Taking this
    lock also clears a SingletonLock a dead Chromium left behind
    (`clear_stale_chromium_lock`), which Chromium itself cannot do across containers.
    """

    def __init__(
        self,
        directory: Path,
        source: str,
        holder: str,
        hold_s: float,
        *,
        clock: Callable[[], float] = time.time,
        host: str | None = None,
        pid: int | None = None,
    ) -> None:
        if hold_s <= 0:
            raise ValueError(f"hold_s must be positive, got {hold_s}")
        self.directory = directory
        self.source = source
        self.holder = holder
        self.hold_s = hold_s
        self.clock = clock
        self.host = host or socket.gethostname()
        self.pid = pid if pid is not None else os.getpid()
        self.token = uuid.uuid4().hex
        self.held = False

    @property
    def path(self) -> Path:
        return self.directory / LOCK_FILE

    @staticmethod
    def read(directory: Path) -> LockInfo | None:
        """The current lock, or None when there is none or it cannot be parsed (`acquire`
        holds an unparsable one for UNREADABLE_LOCK_GRACE_S after it was written)."""
        try:
            data = json.loads((directory / LOCK_FILE).read_text(encoding="utf-8"))
            return LockInfo(**data)
        except FileNotFoundError:
            return None
        except (OSError, ValueError, TypeError):
            logger.warning("Unreadable profile lock in %s", directory)
            return None

    def is_stale(self, info: LockInfo | None) -> bool:
        if info is None:
            return True
        if self.clock() >= info.expires_at:
            return True
        return info.host == self.host and not pid_alive(info.pid)

    @contextmanager
    def _mutex(self) -> Iterator[None]:
        """Exclusive, between processes, for the few file operations of acquire and release.
        Waits at most MUTEX_WAIT_S (the holder only reads and writes a small file)."""
        fd = os.open(self.directory / MUTEX_FILE, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            deadline = time.monotonic() + MUTEX_WAIT_S
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise TimeoutError(
                            f"The profile lock of {self.source} stayed busy for {MUTEX_WAIT_S:g} s"
                        ) from None
                    time.sleep(0.01)
            yield
        finally:
            os.close(fd)  # closing the descriptor drops the flock

    def _written_at(self) -> float | None:
        """When the lock file was last written, or None when there is none."""
        try:
            return self.path.stat().st_mtime
        except FileNotFoundError:
            return None

    def acquire(self) -> LockInfo:
        self.directory.mkdir(parents=True, exist_ok=True)
        now = self.clock()
        info = LockInfo(
            holder=self.holder,
            host=self.host,
            pid=self.pid,
            token=self.token,
            acquired_at=now,
            expires_at=now + self.hold_s,
        )
        with self._mutex():
            current = self.read(self.directory)
            written_at = self._written_at()
            if current is not None and not self.is_stale(current):
                raise ProfileLocked(self.source, current)
            if current is None and written_at is not None:
                if time.time() - written_at < UNREADABLE_LOCK_GRACE_S:
                    raise ProfileLocked(self.source, self._being_written(written_at))
            if written_at is not None:
                logger.warning(
                    "Taking over a stale profile lock of %s: %s",
                    self.source,
                    current.describe() if current else "unreadable",
                )
            self._write(info)
            # The profile is ours now: whatever Chromium lock is still in it is a leftover.
            try:
                clear_stale_chromium_lock(self.directory, self.host)
            except OSError as exc:  # Chromium will refuse the profile and say why
                logger.warning(
                    "Could not remove Chromium's stale lock in %s: %s", self.directory, exc
                )
        self.held = True
        return info

    @staticmethod
    def _being_written(written_at: float) -> LockInfo:
        """What ProfileLocked reports for a lock file that is still being written."""
        return LockInfo(
            holder="unknown (its lock file is being written)",
            host="?",
            pid=0,
            token="",
            acquired_at=written_at,
            expires_at=written_at + UNREADABLE_LOCK_GRACE_S,
        )

    def _write(self, info: LockInfo) -> None:
        """The lock file, whole: written under a name of its own, then moved into place."""
        partial = self.directory / f"{LOCK_FILE}.{self.token}.tmp"
        try:
            fd = os.open(partial, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(asdict(info), handle)
            os.replace(partial, self.path)
        finally:
            partial.unlink(missing_ok=True)  # only left over when the write failed

    def release(self) -> None:
        """Remove the lock if it is still ours (an expired one may have been taken over).
        Never raises: a lock that cannot be removed now expires on its own."""
        if not self.held:
            return
        self.held = False
        try:
            with self._mutex():
                current = self.read(self.directory)
                if current is not None and current.token == self.token:
                    self.path.unlink(missing_ok=True)
        except OSError as exc:  # TimeoutError from _mutex included
            logger.warning("Could not release the profile lock of %s: %s", self.source, exc)

    def __enter__(self) -> ProfileLock:
        self.acquire()
        return self

    def __exit__(self, *exc: object) -> None:
        self.release()


# --- Pacing and caps ----------------------------------------------------------------------


@dataclass(frozen=True)
class Pacing:
    """How a session source is paced. `floor_s` is the source's delay (never below the
    CLAUDE.md 3 s floor); every gap between two requests is floor plus a random extra."""

    floor_s: float
    extra_min_s: float
    extra_max_s: float
    max_pages: int  # per crawl
    max_pages_per_day: int  # per profile and Vilnius day, across crawls

    def __post_init__(self) -> None:
        if self.floor_s < MIN_DELAY_S:
            raise ValueError(f"floor {self.floor_s}s is below the {MIN_DELAY_S}s politeness floor")
        if not 0 <= self.extra_min_s <= self.extra_max_s:
            raise ValueError(
                f"extra wait must satisfy 0 <= min <= max, got {self.extra_min_s}, "
                f"{self.extra_max_s}"
            )
        if self.max_pages < 1 or self.max_pages_per_day < 1:
            raise ValueError("page caps must be at least 1")

    @classmethod
    def from_settings(cls, settings: BaseSettings) -> Pacing:
        return cls(
            floor_s=max(settings.getfloat("DOWNLOAD_DELAY"), MIN_DELAY_S),
            extra_min_s=settings.getfloat("BROWSER_SESSION_EXTRA_WAIT_MIN_S", 2.0),
            extra_max_s=settings.getfloat("BROWSER_SESSION_EXTRA_WAIT_MAX_S", 8.0),
            max_pages=settings.getint("BROWSER_SESSION_MAX_PAGES", 30),
            max_pages_per_day=settings.getint("BROWSER_SESSION_MAX_PAGES_PER_DAY", 60),
        )


class Pacer:
    """Spacing between requests of one crawl, and the per-crawl page count."""

    def __init__(
        self,
        pacing: Pacing,
        *,
        rng: random.Random | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.pacing = pacing
        self.rng = rng or random.Random()
        self.clock = clock
        self.last_sent: float | None = None
        self.pages = 0

    def next_gap(self) -> float:
        """The gap wanted before the next request: floor plus a random extra."""
        return self.pacing.floor_s + self.rng.uniform(
            self.pacing.extra_min_s, self.pacing.extra_max_s
        )

    def wait_before_next(self) -> float:
        """Seconds to wait now so that the gap since the last request is respected."""
        if self.last_sent is None:
            return 0.0
        elapsed = self.clock() - self.last_sent
        return max(0.0, self.next_gap() - elapsed)

    def mark_sent(self) -> None:
        self.last_sent = self.clock()
        self.pages += 1

    @property
    def cap_reached(self) -> bool:
        return self.pages >= self.pacing.max_pages


def vilnius_today() -> date:
    return datetime.now(LOCAL_TZ).date()


class DayCounter:
    """Pages fetched with one profile today, kept in a small file in the profile directory,
    so the daily cap holds across crawls and restarts."""

    def __init__(self, directory: Path, today: Callable[[], date] = vilnius_today) -> None:
        self.path = directory / PAGES_FILE
        self.today = today

    def count(self) -> int:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return 0
        except (OSError, ValueError):
            logger.warning("Unreadable page counter %s; starting the day at 0", self.path)
            return 0
        if not isinstance(data, dict) or data.get("date") != self.today().isoformat():
            return 0
        pages = data.get("pages", 0)
        return pages if isinstance(pages, int) and pages >= 0 else 0

    def add(self) -> int:
        pages = self.count() + 1
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"date": self.today().isoformat(), "pages": pages}))
        tmp.replace(self.path)
        return pages


# --- Scrapy wiring ------------------------------------------------------------------------


def apply_session_settings(settings: BaseSettings, source: str) -> bool:
    """Turn one crawl into a session crawl when the owner switched the source on.

    Called from `BrowserSessionSpider.update_settings`, before the crawler's components are
    built. Returns whether the crawl is a session crawl."""
    if not is_session_source(settings, source):
        return False
    middlewares = dict(settings.getdict("DOWNLOADER_MIDDLEWARES"))
    middlewares[MIDDLEWARE_PATH] = MIDDLEWARE_ORDER
    settings.set("DOWNLOADER_MIDDLEWARES", middlewares, priority="spider")
    # The browser sends its own headers, user agent and cookies (the profile's): Scrapy's
    # default header processing would replace them on every navigation.
    settings.set("PLAYWRIGHT_PROCESS_REQUEST_HEADERS", None, priority="spider")
    settings.set("COOKIES_ENABLED", False, priority="spider")
    settings.set("CONCURRENT_REQUESTS", 1, priority="spider")
    settings.set("CONCURRENT_REQUESTS_PER_DOMAIN", 1, priority="spider")
    # One context, the persistent one, created on the first request (the middleware puts it
    # in the request meta). No startup contexts: one would take the only context slot and
    # launch a second, profile-less browser before the profile lock is even checked.
    settings.set("PLAYWRIGHT_CONTEXTS", {}, priority="spider")
    settings.set("PLAYWRIGHT_MAX_CONTEXTS", 1, priority="spider")
    # The middleware adds its own random extra on top of the delay; Scrapy's randomizer
    # would go as low as half the delay, under the floor.
    settings.set("RANDOMIZE_DOWNLOAD_DELAY", False, priority="spider")
    return True


class BrowserSessionSpider:
    """Mixin for a spider that can scan through its source's persistent profile.

    Put it before scrapy.Spider in the bases. The session is only used while the spider's
    name is in BROWSER_SESSION_SOURCES; otherwise the spider runs exactly as before."""

    name: str

    @classmethod
    def update_settings(cls, settings: BaseSettings) -> None:
        super().update_settings(settings)  # type: ignore[misc]  # scrapy.Spider's
        apply_session_settings(settings, cls.name)


class BrowserSessionMiddleware:
    """Lock, pace, cap and route a session crawl through the persistent context."""

    def __init__(
        self,
        crawler: Crawler,
        source: str,
        directory: Path,
        pacing: Pacing,
        *,
        headless: bool = True,
        hold_s: float = 7200,
        rng: random.Random | None = None,
        today: Callable[[], date] = vilnius_today,
    ) -> None:
        self.stats = crawler.stats
        self.source = source
        self.directory = directory
        self.pacer = Pacer(pacing, rng=rng)
        self.day = DayCounter(directory, today)
        self.lock = ProfileLock(directory, source, holder="scan", hold_s=hold_s)
        self.send_lock = asyncio.Lock()
        self.refusal = ""  # set when the crawl may not use the profile at all
        self.good_pages = 0
        self.context_kwargs: dict[str, Any] = {
            "user_data_dir": str(directory),
            # A persistent context gets no PLAYWRIGHT_LAUNCH_OPTIONS: say it here.
            "headless": headless,
            # The full Chromium build, the one the session browser runs, not the separate
            # headless shell: one binary, so one profile format for both.
            "channel": "chromium",
            # The owner's real locale and time zone, not a disguise.
            "locale": "lt-LT",
            "timezone_id": "Europe/Vilnius",
        }

    @classmethod
    def from_crawler(cls, crawler: Crawler) -> BrowserSessionMiddleware:
        settings = crawler.settings
        source = crawler.spidercls.name
        if not is_session_source(settings, source):
            raise NotConfigured(f"{source} is not in {SOURCES_SETTING}")
        root = settings.get(PROFILES_DIR_SETTING) or DEFAULT_PROFILES_DIR
        mw = cls(
            crawler,
            source,
            profile_dir(root, source),
            Pacing.from_settings(settings),
            headless=settings.getbool("BROWSER_SESSION_HEADLESS", True),
            hold_s=scan_hold_s(settings, source),
        )
        crawler.signals.connect(mw.spider_opened, signal=signals.spider_opened)
        crawler.signals.connect(mw.spider_closed, signal=signals.spider_closed)
        return mw

    def spider_opened(self) -> None:
        try:
            self.lock.acquire()
        except ProfileLocked as exc:
            self.refusal = str(exc)
            self.stats.set_value(stat("profile_locked"), 1)
            logger.warning("%s", exc)
            return
        except OSError as exc:  # unwritable directory, a flock that stayed busy: no scan
            self.refusal = f"Could not take the browser profile lock of {self.source}: {exc}"
            logger.error("%s", self.refusal)
            return
        self.stats.set_value(stat("active"), 1)
        logger.info("%s scans through its browser profile %s", self.source, self.directory)

    def spider_closed(self) -> None:
        self.lock.release()
        status = self.session_status()
        if status is None:
            return
        try:
            from apps.listings import attention

            attention.record_session_status(self.source, status)
        except Exception:
            logger.warning("Could not record the session status of %s", self.source, exc_info=True)

    def session_status(self) -> str | None:
        """What this crawl says about the profile: "needs_human" when a CAPTCHA, check or
        login wall came back, "ok" when real pages did, None when it fetched nothing."""
        if any(self.stats.get_value(stat_key(kind)) for kind in SESSION_LOST_KINDS):
            return "needs_human"
        if self.good_pages:
            return "ok"
        return None

    def _skip(self, reason: str, why: str) -> IgnoreRequest:
        self.stats.inc_value(stat(f"skipped/{reason}"))
        return IgnoreRequest(why)

    async def process_request(self, request: Request) -> None:
        if request.meta.get("dont_obey_robotstxt"):
            return None  # Scrapy's own robots.txt fetch: not a page, not through the profile
        if request.meta.get("download_handler") == "oxylabs":
            # Fetched by the Oxylabs API (OxylabsRoutingMiddleware runs first): the profile is
            # never opened, so the page is not the profile's. It does not count against the
            # caps (30 a crawl cut every aruodas crawl to 30 of its 78 requests), is not held
            # to a person's pace (the download delay still applies) and needs no lock. If the
            # API fails, the fallback request comes back here without the mark.
            return None
        if self.refusal:
            raise self._skip("profile_locked", self.refusal)
        if self.pacer.cap_reached:
            raise self._skip(
                "page_cap", f"{self.source}: page cap of {self.pacer.pacing.max_pages} reached"
            )
        if self.day.count() >= self.pacer.pacing.max_pages_per_day:
            raise self._skip(
                "day_cap",
                f"{self.source}: {self.pacer.pacing.max_pages_per_day} pages today already",
            )
        async with self.send_lock:
            wait = self.pacer.wait_before_next()
            if wait:
                await asyncio.sleep(wait)
            self.pacer.mark_sent()
            self.day.add()
        self.stats.inc_value(stat("pages"))
        request.meta["playwright"] = True
        request.meta["playwright_context"] = SESSION_CONTEXT
        request.meta["playwright_context_kwargs"] = self.context_kwargs
        return None

    def process_response(self, request: Request, response: Response) -> Response:
        if request.meta.get("playwright_context") == SESSION_CONTEXT and response.status == 200:
            self.good_pages += 1
        return response


# --- Command line, for the session browser and the owner -----------------------------------
# python -m realestate_spiders.browser_session status <source>
# python -m realestate_spiders.browser_session release <source>
# python -m realestate_spiders.browser_session hold <source> --minutes 30 -- <command...>


def _root() -> Path:
    return Path(os.environ.get(PROFILES_DIR_SETTING) or DEFAULT_PROFILES_DIR)


def _status(source: str) -> int:
    directory = profile_dir(_root(), source)
    info = ProfileLock.read(directory)
    print(f"Profile: {directory} ({'exists' if directory.is_dir() else 'not created yet'})")
    print(f"Lock: {info.describe() if info else 'free'}")
    print(f"Pages today: {DayCounter(directory).count()}")
    return 0


def _release(source: str) -> int:
    directory = profile_dir(_root(), source)
    info = ProfileLock.read(directory)
    if info is None:
        print(f"The profile of {source} is not locked.")
        return 0
    (directory / LOCK_FILE).unlink(missing_ok=True)
    print(f"Removed the lock held by {info.describe()}.")
    return 0


def _hold(source: str, minutes: float, command: Sequence[str]) -> int:
    """Run `command` (the session browser) while holding the profile lock, for at most
    `minutes`; the command is stopped when the time is up."""
    if not command:
        print("hold needs a command after --", file=sys.stderr)
        return 2
    lock = ProfileLock(profile_dir(_root(), source), source, "session-view", minutes * 60)
    try:
        lock.acquire()
    except ProfileLocked as exc:
        print(exc, file=sys.stderr)
        return 3
    try:
        return subprocess.run(list(command), timeout=minutes * 60, check=False).returncode
    except subprocess.TimeoutExpired:
        print(f"Session browser closed after {minutes:g} minutes.", file=sys.stderr)
        return 0
    finally:
        lock.release()


def main(argv: Sequence[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    # Everything after "--" is the command `hold` runs, untouched by argparse.
    command: list[str] = []
    if "--" in argv:
        split = argv.index("--")
        argv, command = argv[:split], argv[split + 1 :]
    parser = argparse.ArgumentParser(prog="browser_session", description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="action", required=True)
    for action in ("status", "release"):
        sub.add_parser(action).add_argument("source")
    hold = sub.add_parser("hold")
    hold.add_argument("source")
    hold.add_argument("--minutes", type=float, default=30.0)
    args = parser.parse_args(argv)
    if args.action == "status":
        return _status(args.source)
    if args.action == "release":
        return _release(args.source)
    return _hold(args.source, args.minutes, command)


if __name__ == "__main__":
    sys.exit(main())
