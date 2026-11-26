"""The activity page's API: what runs now, what waits, what needs the owner, what got done,
and the live browser (apps/listings/live_browser.py).

- `GET /api/live-browser/` what the live browser's screen shows, and whether it is there.
- `POST /api/live-browser/open` open a source's profile there for the owner.
- `POST /api/live-browser/close` close it.
- `GET /api/activity/` everything /activity shows, in one answer (the page polls it).

Only the app's own pages may open or close the browser: a POST that carries another Origin
(a web page on another site, in the owner's own browser) is refused. Nothing is deleted here.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta

from django.conf import settings
from django.db.models import Count, Q, Sum
from django.utils import timezone
from ninja import Router, Schema, Status
from ninja.errors import HttpError

from apps.listings import attention, live_browser
from apps.listings.models import AttentionItem, LiveBrowserSession, ScrapeRun
from apps.listings.routing import scans_in_browser
from apps.listings.sources import SOURCES, get_source

live_router = Router(tags=["live-browser"])
activity_router = Router(tags=["activity"])


class ErrorOut(Schema):
    detail: str


class LiveBrowserOut(Schema):
    available: bool  # a worker consumes the `browser` queue (Celery ping, a few seconds old)
    state: str  # offline | idle | scan | manual | block | queued: what the screen shows
    source: str | None  # the source on screen (or queued)
    label: str | None  # its label from the registry
    url: str | None  # where it is: scheme, host and path only (no query)
    started_at: datetime | None
    ends_at: datetime | None  # when an open session closes by itself
    session_id: int | None  # the session holding the screen (queued or open), if any
    session_status: str | None  # queued | open
    purpose: str | None  # manual | block
    attention_item_id: int | None  # the item a block session was opened for
    running_run_id: int | None  # a scan of a browser source that is running now


class SessionOut(Schema):
    id: int
    source: str
    label: str
    url: str  # scheme, host and path only
    purpose: str  # manual | block
    purpose_label: str
    status: str  # queued | open | closed | failed
    status_label: str
    attention_item_id: int | None
    minutes: int
    close_requested: bool
    requested_at: datetime
    started_at: datetime | None
    ends_at: datetime | None
    ended_at: datetime | None
    note: str


class OpenIn(Schema):
    source: str  # a registry source name
    url: str | None = None  # a page on the source's site; default: its first start URL
    minutes: int | None = None  # capped at BROWSER_SESSION_VIEW_MINUTES (also the default)
    attention_item_id: int | None = None  # open this item's page; closing resolves it


class RunningOut(Schema):
    id: int
    spider: str
    label: str
    property_type: str
    trigger: str  # beat | manual
    attempt: int
    started_at: datetime
    pages_crawled: int
    items_found: int
    items_new: int
    items_updated: int
    in_browser: bool  # runs in the live browser (on screen), not in the plain scraper


class QueuedOut(Schema):
    task: str  # scan | live_browser
    spider: str  # the source; "" for a live browser session
    label: str
    queue: str  # browser | scraping
    eta: datetime | None  # a retry or catch-up held for later; None = next in line
    session_id: int | None


class AttentionOpenOut(Schema):
    id: int
    spider: str
    label: str
    kind: str
    kind_label: str
    url: str  # the blocked page; "" if unknown
    message: str
    opened_at: datetime
    last_seen_at: datetime
    # The page "Spręsti naršyklėje" opens (the item's page when it is on the source's site,
    # else the source's first start URL); None for a source that left the registry.
    browser_url: str | None
    # Solved in a browser (CAPTCHA, check, login of a session source): closing the browser
    # resolves the item and scans again.
    solves_in_browser: bool


class RecentRunOut(Schema):
    id: int
    spider: str
    label: str
    status: str  # ok | partial | empty | blocked | failed
    status_label: str
    property_type: str
    trigger: str
    started_at: datetime
    finished_at: datetime | None
    items_found: int
    items_new: int
    items_updated: int
    items_dropped: int
    needs_human: bool


class TodayOut(Schema):
    date: date  # the Vilnius day
    runs: int  # scans started today, running ones included
    ok: int
    failed: int  # failed or blocked
    needs_human: int
    new_ads: int  # new ads those scans found
    running: int


class SourceOptionOut(Schema):
    spider: str
    label: str
    start_url: str  # what "Atidaryti naršyklę" opens when no address is given
    in_browser: bool  # its scans run in the live browser


class ActivityOut(Schema):
    live_browser: LiveBrowserOut
    running: list[RunningOut]
    queued: list[QueuedOut]
    queue_known: bool  # the workers answered; False: the queue could not be read
    attention_open: list[AttentionOpenOut]
    recent: list[RecentRunOut]
    today: TodayOut
    sessions: list[SessionOut]  # the latest live browser sessions, newest first
    sources: list[SourceOptionOut]  # every registry source, for the "open" form


# --- Helpers ----------------------------------------------------------------------------------


def _allowed_origins() -> set[str]:
    return {
        origin.rstrip("/")
        for origin in (*settings.LIVE_BROWSER_ALLOWED_ORIGINS, settings.APP_BASE_URL)
        if origin
    }


def _check_origin(request) -> None:
    """A browser sends Origin with a POST: only the app's own pages may drive the live
    browser. Tools (curl, the e2e client, `pnpm session`) send none and pass."""
    origin = request.headers.get("Origin")
    if origin and origin.rstrip("/") not in _allowed_origins():
        raise HttpError(403, "Šis adresas negali valdyti gyvos naršyklės")


def _live_out(status: live_browser.LiveStatus) -> LiveBrowserOut:
    return LiveBrowserOut(**status.__dict__)


def _session_out(session: LiveBrowserSession) -> SessionOut:
    return SessionOut(
        id=session.pk,
        source=session.source,
        label=live_browser.source_label(session.source),
        url=live_browser.display_url(session.url),
        purpose=session.purpose,
        purpose_label=session.get_purpose_display(),
        status=session.status,
        status_label=session.get_status_display(),
        attention_item_id=session.attention_item_id,
        minutes=session.minutes,
        close_requested=session.close_requested,
        requested_at=session.requested_at,
        started_at=session.started_at,
        ends_at=session.ends_at,
        ended_at=session.ended_at,
        note=session.note,
    )


def _browser_url(item: AttentionItem) -> str | None:
    try:
        source = get_source(item.spider)
    except ValueError:
        return None
    if item.url and live_browser.page_allowed(source, item.url):
        return item.url
    return source.start_urls[0]


def _attention_out(item: AttentionItem) -> AttentionOpenOut:
    return AttentionOpenOut(
        id=item.pk,
        spider=item.spider,
        label=attention.source_label(item.spider),
        kind=item.kind,
        kind_label=item.get_kind_display(),
        url=item.url,
        message=item.message,
        opened_at=item.created_at,
        last_seen_at=item.last_seen_at,
        browser_url=_browser_url(item),
        solves_in_browser=(
            item.kind in attention.SESSION_KINDS and attention.is_session_source(item.spider)
        ),
    )


def _running(now: datetime) -> list[RunningOut]:
    since = now - timedelta(hours=settings.ACTIVITY_RUNNING_MAX_HOURS)
    runs = ScrapeRun.objects.filter(status=ScrapeRun.Status.RUNNING, started_at__gte=since)
    return [
        RunningOut(
            id=run.pk,
            spider=run.spider,
            label=live_browser.source_label(run.spider),
            property_type=run.property_type,
            trigger=run.trigger,
            attempt=run.attempt,
            started_at=run.started_at,
            pages_crawled=run.pages_crawled,
            items_found=run.items_found,
            items_new=run.items_new,
            items_updated=run.items_updated,
            in_browser=scans_in_browser(run.spider),
        )
        for run in runs.order_by("-started_at")
    ]


def _queued(snapshot: live_browser.CelerySnapshot) -> list[QueuedOut]:
    session_ids = [t.session_id for t in snapshot.queued if t.session_id is not None]
    session_labels = {
        pk: live_browser.source_label(source)
        for pk, source in LiveBrowserSession.objects.filter(pk__in=session_ids).values_list(
            "pk", "source"
        )
    }

    def label(task: live_browser.QueuedTask) -> str:
        if task.task == "live_browser":
            return session_labels.get(task.session_id, "Gyva naršyklė")
        return live_browser.source_label(task.spider) if task.spider else "Nežinomas šaltinis"

    return [
        QueuedOut(
            task=task.task,
            spider=task.spider,
            label=label(task),
            queue=task.queue,
            eta=task.eta,
            session_id=task.session_id,
        )
        for task in snapshot.queued
    ]


def _today(now: datetime) -> TodayOut:
    day = timezone.localdate(now)
    start = timezone.make_aware(datetime.combine(day, time.min))
    S = ScrapeRun.Status
    counts = ScrapeRun.objects.filter(started_at__gte=start).aggregate(
        runs=Count("pk"),
        ok=Count("pk", filter=Q(status=S.OK)),
        failed=Count("pk", filter=Q(status__in=[S.FAILED, S.BLOCKED])),
        needs_human=Count("pk", filter=Q(needs_human=True)),
        running=Count("pk", filter=Q(status=S.RUNNING)),
        new_ads=Sum("items_new"),
    )
    return TodayOut(date=day, **{k: v or 0 for k, v in counts.items()})


def _recent() -> list[RecentRunOut]:
    runs = ScrapeRun.objects.exclude(status=ScrapeRun.Status.RUNNING).order_by(
        "-started_at", "-pk"
    )[: settings.ACTIVITY_RECENT_RUNS]
    return [
        RecentRunOut(
            id=run.pk,
            spider=run.spider,
            label=live_browser.source_label(run.spider),
            status=run.status,
            status_label=run.get_status_display(),
            property_type=run.property_type,
            trigger=run.trigger,
            started_at=run.started_at,
            finished_at=run.finished_at,
            items_found=run.items_found,
            items_new=run.items_new,
            items_updated=run.items_updated,
            items_dropped=run.items_dropped,
            needs_human=run.needs_human,
        )
        for run in runs
    ]


def _sources() -> list[SourceOptionOut]:
    return [
        SourceOptionOut(
            spider=source.spider,
            label=source.label,
            start_url=source.start_urls[0],
            in_browser=scans_in_browser(source.spider),
        )
        for source in SOURCES
    ]


# --- The live browser ---------------------------------------------------------------------------


@live_router.get("/", response=LiveBrowserOut)
def get_live_browser(request):
    """What the live browser's screen shows now, and whether the live browser is there."""
    return _live_out(live_browser.live_status())


@live_router.post(
    "/open",
    response={200: SessionOut, 403: ErrorOut, 409: ErrorOut, 422: ErrorOut, 503: ErrorOut},
)
def open_live_browser(request, payload: OpenIn):
    """Open a source's profile in the live browser for the owner. 422 for a source not in the
    registry, a page off its site, or a closed attention item; 409 when a session already
    holds the screen; 503 when no live browser runs. A scan on the screen finishes first:
    the session waits in the queue meanwhile (status "queued")."""
    _check_origin(request)
    try:
        session = live_browser.request_open(
            payload.source, payload.url, payload.minutes, payload.attention_item_id
        )
    except live_browser.LiveBrowserError as exc:
        return Status(exc.status, ErrorOut(detail=str(exc)))
    return Status(200, _session_out(session))


@live_router.post("/close", response={200: SessionOut, 403: ErrorOut, 409: ErrorOut})
def close_live_browser(request):
    """Close the session that holds the screen (an open one within a few seconds, a queued
    one at once). 409 when none does."""
    _check_origin(request)
    try:
        session = live_browser.request_close()
    except live_browser.LiveBrowserError as exc:
        return Status(exc.status, ErrorOut(detail=str(exc)))
    return Status(200, _session_out(session))


# --- The activity page ------------------------------------------------------------------------


@activity_router.get("/", response=ActivityOut)
def get_activity(request):
    """Everything /activity shows: the live browser, running and queued scans, what needs
    the owner, today's numbers, the latest finished runs and live browser sessions."""
    now = timezone.now()
    status = live_browser.live_status(now)
    snapshot = live_browser.celery_snapshot()
    items = AttentionItem.objects.filter(status=AttentionItem.Status.OPEN).order_by(
        "-last_seen_at", "-pk"
    )
    sessions = LiveBrowserSession.objects.order_by("-requested_at", "-pk")[
        : settings.ACTIVITY_SESSIONS
    ]
    return ActivityOut(
        live_browser=_live_out(status),
        running=_running(now),
        queued=_queued(snapshot),
        queue_known=snapshot.queue_known,
        attention_open=[_attention_out(item) for item in items],
        recent=_recent(),
        today=_today(now),
        sessions=[_session_out(s) for s in sessions],
        sources=_sources(),
    )
