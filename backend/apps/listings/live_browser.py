"""The live browser: a real Chromium the owner watches and drives from /activity.

It runs in the `live_browser` compose service (scrapers/Dockerfile.live): a virtual screen
(Xvfb), the screen stream on the container's loopback (x11vnc) and a websocket bridge to it
(websockify) on the compose network only, which the dev server proxies to the page as
`/live-browser/socket` (frontend/vite.config.ts checks Origin and Host there). The same
container's Celery worker consumes the `browser` queue, one task at a time
(apps/listings/routing.py), so two kinds of thing appear on that screen in turn:

- scans of browser sources (fetch mode PLAYWRIGHT, or a session source), headed;
- a source's persistent profile opened for the owner: a `LiveBrowserSession`, run by the
  `open_live_browser` task (`run_session` here). He opens one from the page ("manual"), or a
  crawl that meets a CAPTCHA, check or login wall opens the blocked page for him ("block",
  `take_over_block`). Closing a block session resolves its attention item, which queues the
  scan again, on the same screen and profile.

At most one session holds the screen at a time (LiveBrowserSession.holds_screen is unique).
Only registry sources, and only pages on their own sites, can be opened. No credentials pass
through here: the owner types them into the browser, and they stay in the profile.
"""

from __future__ import annotations

import ast
import logging
import os
import signal
import subprocess
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import Protocol
from urllib.parse import urlsplit, urlunsplit

from django.conf import settings
from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.listings.models import AttentionItem, LiveBrowserSession, ScrapeRun
from apps.listings.routing import (
    BROWSER_QUEUE,
    OPEN_LIVE_BROWSER_TASK,
    SCRAPING_QUEUE,
    scans_in_browser,
)
from apps.listings.sources import RUN_SPIDER_TASK, Source, get_source

logger = logging.getLogger(__name__)

S = LiveBrowserSession.Status
P = LiveBrowserSession.Purpose

# The virtual screen (scrapers/live/start.sh starts Xvfb at this size); the owner's browser
# window fills it.
SCREEN_WIDTH, SCREEN_HEIGHT = 1366, 900
URL_MAX_LENGTH = LiveBrowserSession._meta.get_field("url").max_length
NOTE_MAX_LENGTH = LiveBrowserSession._meta.get_field("note").max_length
SNAPSHOT_CACHE_KEY = "live_browser:celery_snapshot"
# What a session's ProfileLock calls its holder (`pnpm session-status` prints it).
LOCK_HOLDER = "session-view"


class LiveBrowserError(Exception):
    """A request the live browser cannot take. `status` is the HTTP answer the API gives."""

    status = 422


class InvalidRequest(LiveBrowserError):
    status = 422


class ScreenBusy(LiveBrowserError):
    status = 409


class NothingOpen(LiveBrowserError):
    status = 409


class Unavailable(LiveBrowserError):
    status = 503


class Ended(StrEnum):
    """Why an open session ended."""

    CLOSED_BY_OWNER = "closed_by_owner"  # "Uždaryti" on the page, or the item was resolved
    WINDOW_CLOSED = "window_closed"  # he closed the Chromium window himself
    TIMED_OUT = "timed_out"  # BROWSER_SESSION_VIEW_MINUTES (or the asked minutes) passed


END_NOTES: dict[Ended, str] = {
    Ended.CLOSED_BY_OWNER: "Uždaryta iš puslapio.",
    Ended.WINDOW_CLOSED: "Naršyklės langas uždarytas.",
    Ended.TIMED_OUT: "Užsidarė pasibaigus laikui.",
}
# Ends that mean "I am done here": a block session's attention item is resolved by them.
DONE_BY_OWNER = frozenset({Ended.CLOSED_BY_OWNER, Ended.WINDOW_CLOSED})


def _clip_note(note: str) -> str:
    return note[:NOTE_MAX_LENGTH]


# --- Which pages may be opened --------------------------------------------------------------


def _host(url: str) -> str:
    return (urlsplit(url).hostname or "").lower().rstrip(".")


def _site(host: str) -> str:
    """A start URL's host without a leading "www.", so the site's other hosts (its login
    page, say) count as the same site."""
    return host.removeprefix("www.")


def allowed_sites(source: Source) -> frozenset[str]:
    return frozenset(_site(_host(url)) for url in source.start_urls if _host(url))


def page_allowed(source: Source, url: str) -> bool:
    """http(s), no user name or password in it, and on one of the source's own sites: the
    host of one of its start URLs (www. dropped) or a subdomain of it."""
    try:
        parts = urlsplit(url)
        _ = parts.port  # a malformed port raises here
    except ValueError:
        return False
    if parts.scheme not in ("http", "https") or parts.username or parts.password:
        return False
    host = _host(url)
    if not host or len(url) > URL_MAX_LENGTH:
        return False
    return any(host == site or host.endswith("." + site) for site in allowed_sites(source))


def display_url(url: str) -> str:
    """The URL without its query and fragment, for the page: enough to see where the browser
    is, without echoing search terms or tokens."""
    if not url:
        return ""
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))


def _registry_source(spider: str) -> Source:
    try:
        return get_source(spider)
    except ValueError as exc:
        raise InvalidRequest(f"Nežinomas šaltinis {spider!r}") from exc


def _minutes(minutes: int | None) -> int:
    cap = settings.BROWSER_SESSION_VIEW_MINUTES
    if minutes is None:
        return cap
    if minutes < 1:
        raise InvalidRequest("Trukmė turi būti bent 1 minutė")
    return min(minutes, cap)


# --- Is a worker there, and what is queued ----------------------------------------------------


@dataclass(frozen=True)
class QueuedTask:
    """A task a worker took but has not started (reserved), or holds for later (scheduled)."""

    task: str  # "scan" | "live_browser"
    spider: str  # the source; "" for a live browser session (its row says which)
    queue: str
    eta: datetime | None = None
    session_id: int | None = None


@dataclass(frozen=True)
class CelerySnapshot:
    available: bool  # a worker consumes the `browser` queue and answered
    queue_known: bool  # the workers answered the queue questions
    queued: tuple[QueuedTask, ...] = field(default_factory=tuple)


OFFLINE = CelerySnapshot(available=False, queue_known=False)


def _args(raw: object) -> list[object]:
    """Task args from an inspect reply: a list, or its repr on older Celery versions."""
    if isinstance(raw, list | tuple):
        return list(raw)
    if isinstance(raw, str):
        try:
            value = ast.literal_eval(raw)
        except (ValueError, SyntaxError):
            return []
        return list(value) if isinstance(value, list | tuple) else []
    return []


def _queued_task(request: Mapping[str, object], eta: object = None) -> QueuedTask | None:
    name = request.get("name")
    if name not in (RUN_SPIDER_TASK, OPEN_LIVE_BROWSER_TASK):
        return None
    delivery = request.get("delivery_info")
    queue = ""
    if isinstance(delivery, Mapping):
        queue = str(delivery.get("routing_key") or "")
    args = _args(request.get("args"))
    when: datetime | None = None
    if isinstance(eta, str) and eta:
        try:
            when = datetime.fromisoformat(eta)
        except ValueError:
            when = None
    if name == OPEN_LIVE_BROWSER_TASK:
        session_id = args[0] if args and isinstance(args[0], int) else None
        return QueuedTask("live_browser", "", queue or BROWSER_QUEUE, when, session_id)
    spider = str(args[0]) if args else ""
    return QueuedTask("scan", spider, queue or SCRAPING_QUEUE, when)


def _inspect_celery() -> CelerySnapshot:
    """Ask the workers: who is there, which queues they consume, what they hold.

    One ping with LIVE_BROWSER_PING_TIMEOUT_S (Celery waits that long for answers), then the
    three questions to the workers that answered, which come back as soon as all of them have.
    Tests never reach this: backend/conftest.py replaces it."""
    from config.celery import app

    timeout = settings.LIVE_BROWSER_PING_TIMEOUT_S
    workers = sorted(app.control.inspect(timeout=timeout).ping() or {})
    if not workers:
        return OFFLINE
    asked = app.control.inspect(destination=workers, timeout=timeout, limit=len(workers))
    queues = asked.active_queues() or {}
    available = any(
        isinstance(entry, Mapping) and entry.get("name") == BROWSER_QUEUE
        for entries in queues.values()
        for entry in (entries or [])
    )
    reserved = asked.reserved()
    scheduled = asked.scheduled()
    queue_known = reserved is not None and scheduled is not None
    found: list[QueuedTask] = []
    for requests in (reserved or {}).values():
        for request in requests or []:
            if isinstance(request, Mapping) and (task := _queued_task(request)) is not None:
                found.append(task)
    for entries in (scheduled or {}).values():
        for entry in entries or []:
            request = entry.get("request") if isinstance(entry, Mapping) else None
            if isinstance(request, Mapping):
                task = _queued_task(request, entry.get("eta"))
                if task is not None:
                    found.append(task)
    return CelerySnapshot(available=available, queue_known=queue_known, queued=tuple(found))


def celery_snapshot() -> CelerySnapshot:
    """`_inspect_celery`, reused for LIVE_BROWSER_STATUS_CACHE_S, so a page that polls every
    few seconds does not ask the workers each time. A broker that does not answer means
    "not available", never an error for the page."""
    cached = cache.get(SNAPSHOT_CACHE_KEY)
    if isinstance(cached, CelerySnapshot):
        return cached
    try:
        snapshot = _inspect_celery()
    except Exception:
        logger.info("Could not ask the Celery workers; the live browser counts as offline")
        snapshot = OFFLINE
    cache.set(SNAPSHOT_CACHE_KEY, snapshot, settings.LIVE_BROWSER_STATUS_CACHE_S)
    return snapshot


# --- Sessions ---------------------------------------------------------------------------------


def _finish(session_id: int, status: str, note: str, **fields: object) -> None:
    """Close a session's row: it no longer holds the screen. Only from queued or open."""
    LiveBrowserSession.objects.filter(
        pk=session_id, status__in=LiveBrowserSession.ACTIVE_STATUSES
    ).update(
        status=status,
        holds_screen=None,
        ended_at=timezone.now(),
        note=_clip_note(note),
        **fields,
    )


def expire_stale(now: datetime | None = None) -> int:
    """Free the screen from sessions nothing will ever end: an open one long past its end time
    (its worker was restarted under it), a queued one that waited past
    LIVE_BROWSER_QUEUE_MAX_MINUTES. They are marked failed, never deleted. Returns how many."""
    now = now or timezone.now()
    stale_open = LiveBrowserSession.objects.filter(
        status=S.OPEN,
        ends_at__lt=now - timedelta(minutes=settings.LIVE_BROWSER_STALE_GRACE_MINUTES),
    ).update(
        status=S.FAILED,
        holds_screen=None,
        ended_at=now,
        note="Naršyklė nebeatsakė (darbuotojas paleistas iš naujo?).",
    )
    stale_queued = LiveBrowserSession.objects.filter(
        status=S.QUEUED,
        requested_at__lt=now - timedelta(minutes=settings.LIVE_BROWSER_QUEUE_MAX_MINUTES),
    ).update(
        status=S.FAILED,
        holds_screen=None,
        ended_at=now,
        note="Per ilgai laukė eilėje; neatidaryta.",
    )
    return stale_open + stale_queued


def active_session() -> LiveBrowserSession | None:
    """The session that holds the screen (queued or open), if any."""
    return (
        LiveBrowserSession.objects.select_related("attention_item")
        .filter(holds_screen=True)
        .first()
    )


def _publish(session_id: int) -> None:
    """Queue the task that opens the session. A broker that refuses it fails the session, so
    it does not hold the screen for nothing."""
    from apps.listings.tasks import open_live_browser

    try:
        open_live_browser.apply_async(args=[session_id])
    except Exception:
        logger.exception("Could not queue live browser session %d", session_id)
        _finish(session_id, S.FAILED, "Nepavyko įdėti į eilę (Celery neatsako).")


def _create_session(
    source: Source,
    url: str,
    purpose: str,
    minutes: int,
    item: AttentionItem | None,
) -> LiveBrowserSession:
    """The row, then its task once the row is committed. ScreenBusy when another session
    holds the screen (the unique holds_screen column decides, so a race cannot make two)."""
    try:
        with transaction.atomic():
            session = LiveBrowserSession.objects.create(
                source=source.spider,
                url=url,
                purpose=purpose,
                minutes=minutes,
                attention_item=item,
            )
    except IntegrityError:
        raise ScreenBusy("Gyva naršyklė jau atidaryta arba laukia eilėje") from None
    transaction.on_commit(lambda: _publish(session.pk))
    return session


def _item_for(source: Source, attention_item_id: int | None) -> AttentionItem | None:
    if attention_item_id is None:
        return None
    item = AttentionItem.objects.filter(pk=attention_item_id).first()
    if item is None:
        raise InvalidRequest(f"Nėra įspėjimo Nr. {attention_item_id}")
    if item.spider != source.spider:
        raise InvalidRequest("Įspėjimas priklauso kitam šaltiniui")
    if item.status != AttentionItem.Status.OPEN:
        raise InvalidRequest("Įspėjimas jau uždarytas")
    return item


def request_open(
    spider: str,
    url: str | None = None,
    minutes: int | None = None,
    attention_item_id: int | None = None,
) -> LiveBrowserSession:
    """Open a source's profile for the owner (POST /api/live-browser/open).

    `url` defaults to the attention item's page when it is on the source's site, else the
    source's first start URL; one that is given must be on the source's site (InvalidRequest).
    With an item of a kind solved in a browser (CAPTCHA, check, login) the session is a
    "block" one: closing it resolves the item. Unavailable when no worker consumes the
    browser queue, ScreenBusy when a session already holds the screen."""
    from apps.listings import attention

    source = _registry_source(spider)
    item = _item_for(source, attention_item_id)
    if url:
        url = url.strip()
        if not page_allowed(source, url):
            raise InvalidRequest(
                "Galima atidaryti tik šaltinio svetainės puslapį (http arba https)"
            )
    elif item is not None and item.url and page_allowed(source, item.url):
        url = item.url
    else:
        url = source.start_urls[0]
    length = _minutes(minutes)
    expire_stale()
    if not celery_snapshot().available:
        raise Unavailable("Gyva naršyklė neprieinama: paleiskite pnpm restart")
    purpose = P.BLOCK if item is not None and item.kind in attention.SESSION_KINDS else P.MANUAL
    return _create_session(source, url, purpose, length, item)


def take_over_block(item: AttentionItem) -> LiveBrowserSession | None:
    """A crawl met a CAPTCHA, check or login wall: open the blocked page in the live browser
    for the owner, in the source's profile. Only for session sources (their scans read that
    profile, so what he solves there helps the next scan), only when the source scans in the
    browser, and only when the screen is free: a session already queued or open is left as it
    is. No worker check: the crawl itself runs in the live browser."""
    from apps.listings import attention

    if not settings.LIVE_BROWSER_TAKE_OVER:
        return None
    if item.kind not in attention.SESSION_KINDS or not attention.is_session_source(item.spider):
        return None
    if not scans_in_browser(item.spider):
        return None
    source = get_source(item.spider)
    url = item.url if item.url and page_allowed(source, item.url) else source.start_urls[0]
    expire_stale()
    try:
        session = _create_session(source, url, P.BLOCK, _minutes(None), item)
    except ScreenBusy:
        logger.info("Live browser busy; %s's blocked page is not opened for the owner", source)
        return None
    logger.warning(
        "Opening %s's blocked page in the live browser (session %d)", item.spider, session.pk
    )
    return session


def request_close() -> LiveBrowserSession:
    """ "Uždaryti": an open session closes within LIVE_BROWSER_POLL_S; a queued one is closed
    at once and never opens. NothingOpen when no session holds the screen."""
    session = active_session()
    if session is None:
        raise NothingOpen("Gyva naršyklė neatidaryta")
    _close(session)
    session.refresh_from_db()
    return session


def _close(session: LiveBrowserSession) -> None:
    if session.status == S.QUEUED:
        _finish(session.pk, S.CLOSED, "Uždaryta dar neatsidarius.", close_requested=True)
    # Also for a queued row that the worker started meanwhile: the open loop sees the flag.
    LiveBrowserSession.objects.filter(pk=session.pk, status=S.OPEN).update(close_requested=True)


def close_for_item(item_id: int) -> None:
    """The owner resolved or dismissed an attention item on the page: close its session, so
    the resume scan does not wait behind a browser left open."""
    session = active_session()
    if session is not None and session.attention_item_id == item_id:
        _close(session)


# --- What the screen shows --------------------------------------------------------------------


def browser_scan_running(now: datetime | None = None) -> ScrapeRun | None:
    """The newest running scan of a browser source that is young enough to be real (older
    "running" rows are leftovers of killed crawls)."""
    now = now or timezone.now()
    since = now - timedelta(hours=settings.ACTIVITY_RUNNING_MAX_HOURS)
    runs = ScrapeRun.objects.filter(status=ScrapeRun.Status.RUNNING, started_at__gte=since)
    for run in runs.order_by("-started_at"):
        if scans_in_browser(run.spider):
            return run
    return None


@dataclass(frozen=True)
class LiveStatus:
    available: bool
    # offline | idle | scan | manual | block | queued: what the screen shows now
    state: str
    source: str | None = None
    label: str | None = None
    url: str | None = None
    started_at: datetime | None = None
    ends_at: datetime | None = None
    session_id: int | None = None  # the session holding the screen (queued or open)
    session_status: str | None = None
    purpose: str | None = None
    attention_item_id: int | None = None
    running_run_id: int | None = None


def source_label(spider: str) -> str:
    try:
        return get_source(spider).label
    except ValueError:
        return spider


def live_status(now: datetime | None = None) -> LiveStatus:
    """What the screen shows, for GET /api/live-browser and the activity page."""
    now = now or timezone.now()
    expire_stale(now)
    available = celery_snapshot().available
    session = active_session()
    run = browser_scan_running(now)
    common = {
        "available": available,
        "session_id": session.pk if session else None,
        "session_status": session.status if session else None,
        "purpose": session.purpose if session else None,
        "attention_item_id": session.attention_item_id if session else None,
        "running_run_id": run.pk if run else None,
    }
    if session is not None and (session.status == S.OPEN or run is None):
        state = session.purpose if session.status == S.OPEN else "queued"
        return LiveStatus(
            state=state if available else "offline",
            source=session.source,
            label=source_label(session.source),
            url=display_url(session.url),
            started_at=session.started_at,
            ends_at=session.ends_at,
            **common,
        )
    if run is not None:
        return LiveStatus(
            state="scan" if available else "offline",
            source=run.spider,
            label=source_label(run.spider),
            url=display_url(run.start_url),
            started_at=run.started_at,
            **common,
        )
    return LiveStatus(state="idle" if available else "offline", **common)


# --- Running a session (the open_live_browser task) -------------------------------------------


class Lock(Protocol):
    def acquire(self) -> object: ...
    def release(self) -> None: ...


class Browser(Protocol):
    def running(self) -> bool: ...
    def exit_code(self) -> int | None: ...
    def stop(self, grace_s: float) -> None: ...


class ChromiumProcess:
    """The owner's Chromium: its own process group, so stopping it ends its helpers too."""

    def __init__(self, command: Sequence[str], env: Mapping[str, str]) -> None:
        self.process = subprocess.Popen(
            list(command),
            env=dict(env),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )

    def running(self) -> bool:
        return self.process.poll() is None

    def exit_code(self) -> int | None:
        """How it ended, None while it runs. 0 is a window he closed; anything else is a
        Chromium that refused to start or crashed (21: the profile is in use), and a negative
        number the signal that killed it."""
        return self.process.poll()

    def _signal(self, sig: int) -> None:
        try:
            os.killpg(self.process.pid, sig)
        except ProcessLookupError:
            pass

    def stop(self, grace_s: float) -> None:
        """SIGTERM to the group (Chromium saves the profile and quits), SIGKILL after
        `grace_s`. Also after the window was closed: helpers may outlive the main process."""
        self._signal(signal.SIGTERM)
        try:
            self.process.wait(timeout=grace_s)
        except subprocess.TimeoutExpired:
            self._signal(signal.SIGKILL)
            self.process.wait()


def profile_lock(spider: str, minutes: int) -> Lock:
    """The scrapers' ProfileLock on /profiles/<source>, held for the session's length plus the
    time to stop, the same lock `pnpm session` and session scans take. Imported here, not at
    the top: only the scrapers image has the scrapers package."""
    from realestate_spiders.browser_session import ProfileLock, profile_dir

    hold_s = minutes * 60 + settings.LIVE_BROWSER_STOP_GRACE_S + 60
    directory = profile_dir(settings.BROWSER_PROFILES_DIR, spider)
    return ProfileLock(directory, spider, LOCK_HOLDER, hold_s)


def profile_path(spider: str) -> Path:
    from realestate_spiders.browser_session import profile_dir

    return profile_dir(settings.BROWSER_PROFILES_DIR, spider)


_executable: str | None = None


def chromium_executable() -> str:
    """Playwright's own Chromium, the build the scans run: one profile format for both."""
    global _executable
    if _executable is None:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as playwright:
            _executable = playwright.chromium.executable_path
    return _executable


def chromium_command(executable: str, profile: Path | str, url: str) -> list[str]:
    """An ordinary headed Chromium on the profile, as scrapers/session/view.sh starts it. No
    automation and no flag that hides anything. --no-sandbox: the container runs as root,
    which Chromium's sandbox refuses; the scans' Playwright Chromium runs the same way."""
    return [
        executable,
        f"--user-data-dir={profile}",
        "--no-first-run",
        "--no-default-browser-check",
        "--no-sandbox",
        "--lang=lt",
        "--window-position=0,0",
        f"--window-size={SCREEN_WIDTH},{SCREEN_HEIGHT}",
        url,
    ]


# What the owner's Chromium inherits from the worker: the screen and the basics, not the
# worker's secrets (database URL, API keys, bot token).
CHROMIUM_ENV_KEYS = ("DISPLAY", "HOME", "PATH", "LANG", "LC_ALL", "TZ", "XDG_RUNTIME_DIR")


def chromium_env(environ: Mapping[str, str] | None = None) -> dict[str, str]:
    source = os.environ if environ is None else environ
    return {key: source[key] for key in CHROMIUM_ENV_KEYS if key in source}


def launch_chromium(command: Sequence[str]) -> Browser:
    return ChromiumProcess(command, chromium_env())


def _reason_not_to_open(session: LiveBrowserSession, now: datetime) -> tuple[str, str] | None:
    """(status, note) when a queued session must not open after all, else None."""
    if session.close_requested:
        return S.CLOSED, "Uždaryta dar neatsidarius."
    waited = now - session.requested_at
    if waited > timedelta(minutes=settings.LIVE_BROWSER_QUEUE_MAX_MINUTES):
        return S.FAILED, "Per ilgai laukė eilėje; neatidaryta."
    try:
        get_source(session.source)
    except ValueError:
        return S.FAILED, "Šaltinio nebėra registre."
    item = session.attention_item
    if session.purpose == P.BLOCK and item is not None and item.status != AttentionItem.Status.OPEN:
        return S.CLOSED, "Įspėjimas jau išspręstas; neatidaryta."
    return None


def _watch(
    session_id: int, browser: Browser, ends_at: datetime, sleep: Callable[[float], None]
) -> Ended:
    while True:
        if not browser.running():
            return Ended.WINDOW_CLOSED
        if LiveBrowserSession.objects.filter(pk=session_id, close_requested=True).exists():
            return Ended.CLOSED_BY_OWNER
        if timezone.now() >= ends_at:
            return Ended.TIMED_OUT
        sleep(settings.LIVE_BROWSER_POLL_S)


def _resolve_item(session: LiveBrowserSession) -> bool:
    """A block session the owner closed: resolve its item, which queues the scan again. An
    item he already resolved or dismissed on the page is left as it is."""
    from apps.listings import attention

    item = session.attention_item
    if item is None:
        return False
    try:
        attention.resolve(item, "Išspręsta gyvoje naršyklėje")
    except attention.InvalidTransition:
        return False
    return True


def run_session(
    session_id: int,
    *,
    lock_factory: Callable[[str, int], Lock] = profile_lock,
    executable: Callable[[], str] = chromium_executable,
    launch: Callable[[Sequence[str]], Browser] = launch_chromium,
    profile: Callable[[str], Path | str] = profile_path,
    sleep: Callable[[float], None] = time.sleep,
) -> dict:
    """Body of tasks.open_live_browser: take the profile lock, start Chromium on the screen,
    keep it until the owner closes it (page or window) or its time is up, then stop it and
    release the lock. Every way out closes the row; nothing raises for the owner's doing."""
    session = (
        LiveBrowserSession.objects.select_related("attention_item").filter(pk=session_id).first()
    )
    if session is None:
        return {"session": session_id, "result": "missing"}
    if session.status != S.QUEUED:
        return {"session": session_id, "result": f"already {session.status}"}
    reason = _reason_not_to_open(session, timezone.now())
    if reason is not None:
        status, note = reason
        _finish(session.pk, status, note)
        return {"session": session_id, "result": status, "note": note}

    try:
        lock = lock_factory(session.source, session.minutes)
        lock.acquire()
    except Exception as exc:  # ProfileLocked says who holds it; anything else is as bad
        note = f"Profilis užimtas arba nepasiekiamas: {exc}"
        logger.warning("Live browser session %d not opened: %s", session_id, exc)
        _finish(session.pk, S.FAILED, note)
        return {"session": session_id, "result": S.FAILED, "note": _clip_note(note)}

    # Queued -> open only if it is still queued: "Uždaryti" may have closed it meanwhile.
    started = timezone.now()
    ends_at = started + timedelta(minutes=session.minutes)
    opened = LiveBrowserSession.objects.filter(pk=session.pk, status=S.QUEUED).update(
        status=S.OPEN, started_at=started, ends_at=ends_at
    )
    if not opened:
        lock.release()
        return {"session": session_id, "result": "closed before it opened"}

    browser: Browser | None = None
    ended: Ended | None = None
    try:
        command = chromium_command(executable(), profile(session.source), session.url)
        browser = launch(command)
        logger.info(
            "Live browser session %d open: %s until %s", session.pk, session.source, ends_at
        )
        ended = _watch(session.pk, browser, ends_at, sleep)
        # A window that is gone with an error code was never closed by him: Chromium refused
        # to start or crashed. Say so, and leave a block's item open (nothing was solved).
        exit_code = browser.exit_code() if ended is Ended.WINDOW_CLOSED else 0
        if exit_code:
            logger.warning(
                "Live browser session %d: Chromium ended by itself with code %s",
                session_id,
                exit_code,
            )
            _finish(session.pk, S.FAILED, f"Naršyklė neatsidarė arba nutrūko (kodas {exit_code}).")
            return {"session": session_id, "result": S.FAILED, "exit_code": exit_code}
    except Exception as exc:
        logger.exception("Live browser session %d failed", session_id)
        _finish(session.pk, S.FAILED, f"Naršyklė neatsidarė arba nutrūko: {type(exc).__name__}")
        return {"session": session_id, "result": S.FAILED}
    finally:
        if browser is not None:
            try:
                browser.stop(settings.LIVE_BROWSER_STOP_GRACE_S)
            except Exception:
                logger.exception("Could not stop the Chromium of session %d", session_id)
        lock.release()
        if ended is None:
            # A worker shutdown (SystemExit) or the like left the loop: free the screen.
            _finish(session.pk, S.FAILED, "Nutraukta (darbuotojas sustojo).")

    _finish(session.pk, S.CLOSED, END_NOTES[ended])
    resolved = session.purpose == P.BLOCK and ended in DONE_BY_OWNER and _resolve_item(session)
    return {"session": session_id, "result": S.CLOSED, "ended": ended.value, "resolved": resolved}
