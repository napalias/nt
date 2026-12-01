"""Scan history for the /scans page: which sites ran, what they found, what was new."""

from __future__ import annotations

from datetime import datetime, timedelta

from django.db.models import Count
from django.shortcuts import get_object_or_404
from django.utils import timezone
from ninja import Field, Router, Schema, Status

from apps.listings import manual_scan
from apps.listings.health import capped_scans, next_retry_at, sync_states
from apps.listings.models import AttentionItem, Listing, ScrapeRun, SourceState
from apps.listings.notify import open_problems
from apps.listings.sources import SOURCES, Kind, get_source
from apps.listings.tasks import next_slot
from apps.personal import origin

router = Router(tags=["scrapes"])


class ScrapeRunOut(Schema):
    id: int
    spider: str
    status: str  # running | ok | partial | empty | blocked | failed
    trigger: str  # beat | manual
    started_at: datetime
    finished_at: datetime | None
    finish_reason: str
    args: dict[str, str]
    start_url: str
    property_type: str  # the Listing.PropertyType this crawl scanned; "" for gov sources
    attempt: int  # 1 for a first try, counting up for automatic retries
    # The id of the run this one retries. Read from the foreign key's own column
    # (`retry_of_id`), so listing runs costs no query per row.
    retry_of: int | None = Field(default=None, alias="retry_of_id")
    pages_crawled: int
    links_seen: int
    items_found: int
    items_saved: int
    items_new: int
    items_updated: int
    items_unchanged: int
    items_dropped: int
    errors: int
    drop_reasons: dict[str, int]
    block_kind: str  # "" or captcha | challenge | login | robots | forbidden | rate_limited
    needs_human: bool
    notified_at: datetime | None
    # How the index walks ended: started, ended, cut (stopped at max_pages), failed, empty.
    # {} for crawls that are not a listing walk and for runs from before it was recorded.
    walk_stats: dict[str, int]


class DroppedItemOut(Schema):
    url: str  # the original ad
    reason: str  # normalized, groups like ScrapeRun.drop_reasons
    title: str  # "" when the item had none


class ScrapeRunDetailOut(ScrapeRunOut):
    log_tail: str
    # The ads the run dropped (capped); the list endpoint leaves them out to stay light.
    dropped_items: list[DroppedItemOut]
    dropped_items_cut: int  # dropped ads left out of the list because of the cap


class AttentionOut(Schema):
    spider: str
    label: str  # from the source registry
    problem: str  # needs_human | blocked | failed | empty_twice | partial
    severity: str  # error (e-mailed) | warning (listed only)
    what_to_do: str
    notified_at: datetime | None
    run: ScrapeRunOut  # the last finished run, which shows the problem


class SpiderSummaryOut(Schema):
    spider: str
    # From the source registry, so never-run and not-built sources still show.
    label: str
    kind: str
    state: str  # scheduled | paused | not_built | needs_login
    enabled: bool
    fetch_mode: str
    delay_s: float
    schedule: str  # cron: minute hour day month weekday (Europe/Vilnius)
    start_urls: list[str]
    note: str
    last_run: ScrapeRunOut | None
    last_ok_at: datetime | None
    runs_7d: int
    listings_total: int | None
    new_7d: int | None
    # Added by T7; the full picture is /api/scrapes/health.
    health: str  # unknown | healthy | degraded | failing | blocked | paused


class CappedScansOut(Schema):
    property_type: str  # "" when the scans recorded none
    scans_in_row: int  # latest scheduled scans in a row that stopped at the page cap
    max_pages: int | None  # the cap those scans ran with
    last_scan_at: datetime  # when the newest of them started


class SourceHealthOut(Schema):
    spider: str
    # From the source registry, so never-run and not-built sources still show.
    label: str
    state: str  # scheduled | paused | not_built | needs_login
    enabled: bool
    health: str  # unknown | healthy | degraded | failing | blocked | paused
    health_label: str  # the same in Lithuanian, for the UI
    last_run_at: datetime | None  # when the latest finished run ended
    last_ok_at: datetime | None
    consecutive_failures: int  # failed, empty or blocked runs in a row
    backoff_until: datetime | None  # no automatic run before this (a retry or catch-up waits)
    next_retry_at: datetime | None  # when the queued automatic retry runs, if one is queued
    last_error: str  # short, contact data scrubbed; "" after an ok run
    session_status: str  # none | ok | expired | needs_human (browser profile, if any)
    open_attention: int  # open AttentionItem rows (the needs-attention queue)
    # Where the latest scans were cut at max_pages (removed ads are then not noticed); empty
    # unless it happened SCAN_CAP_WARN_AFTER times in a row.
    capped: list[CappedScansOut]
    schedule: str  # cron: minute hour day month weekday (Europe/Vilnius)
    next_scan_at: datetime | None  # the next scheduled scan; None for a source off the schedule
    running_since: datetime | None  # a run of the source is going now, started then
    manual_queued_at: datetime | None  # a scan started by hand waits for its worker since then
    can_run: bool  # "Skenuoti dabar" may start it (only sources on the schedule)


class ManualScanOut(Schema):
    spider: str
    label: str
    queued: bool
    # Why it was not queued: "" | running | queued (one already waits) | not_scheduled
    skipped: str


class ErrorOut(Schema):
    detail: str


class NewListingOut(Schema):
    id: int
    title: str
    source_url: str
    price: float | None
    city: str
    address_raw: str
    first_seen_at: datetime


@router.get("/runs", response=list[ScrapeRunOut])
def list_runs(request, spider: str | None = None, limit: int = 50):
    runs = ScrapeRun.objects.all()
    if spider:
        runs = runs.filter(spider=spider)
    return runs[: max(1, min(limit, 500))]


@router.get("/summary", response=list[SpiderSummaryOut])
def summary(request):
    week_ago = timezone.now() - timedelta(days=7)
    states = sync_states()
    rows = []
    for source in SOURCES:
        runs = ScrapeRun.objects.filter(spider=source.spider)
        last_ok = runs.filter(status=ScrapeRun.Status.OK).first()
        is_listing = source.kind == Kind.LISTING
        listings = Listing.objects.filter(source=source.spider)
        rows.append(
            {
                "spider": source.spider,
                "label": source.label,
                "kind": source.kind.value,
                "state": source.state.value,
                "enabled": source.enabled,
                "fetch_mode": source.fetch_mode.value,
                "delay_s": source.delay_s,
                "schedule": str(source.schedule),
                "start_urls": list(source.start_urls),
                "note": source.note,
                "last_run": runs.first(),
                "last_ok_at": last_ok.started_at if last_ok else None,
                "runs_7d": runs.filter(started_at__gte=week_ago).count(),
                "listings_total": listings.count() if is_listing else None,
                "new_7d": listings.filter(first_seen_at__gte=week_ago).count()
                if is_listing
                else None,
                "health": states[source.spider].health,
            }
        )
    return rows


@router.get("/health", response=list[SourceHealthOut])
def source_health(request):
    """One row per registry source: is it working, and when will it be tried again.

    Reading it also catches up runs the stored state has not seen (crawls started by hand
    with `scrapy crawl` never update it themselves)."""
    now = timezone.now()
    states = sync_states()
    open_counts = dict(
        AttentionItem.objects.filter(status=AttentionItem.Status.OPEN)
        .order_by()
        .values_list("spider")
        .annotate(n=Count("pk"))
    )
    rows = []
    for source in SOURCES:
        state = states[source.spider]
        latest = (
            ScrapeRun.objects.filter(spider=source.spider)
            .exclude(status=ScrapeRun.Status.RUNNING)
            .order_by("-started_at", "-pk")
            .first()
        )
        rows.append(
            {
                "spider": source.spider,
                "label": source.label,
                "state": source.state.value,
                "enabled": source.enabled,
                "health": state.health,
                "health_label": SourceState.Health(state.health).label,
                "last_run_at": state.last_run_at,
                "last_ok_at": state.last_ok_at,
                "consecutive_failures": state.consecutive_failures,
                "backoff_until": state.backoff_until,
                "next_retry_at": next_retry_at(state, latest, now),
                "last_error": state.last_error,
                "session_status": state.session_status,
                "open_attention": open_counts.get(source.spider, 0),
                "capped": capped_scans(source.spider),
                "schedule": str(source.schedule),
                "next_scan_at": next_slot(source, now) if source.enabled else None,
                "running_since": manual_scan.running_since(source, now),
                "manual_queued_at": manual_scan.waiting_since(state, now),
                "can_run": manual_scan.can_start(source),
            }
        )
    return rows


def _scan_out(outcome: manual_scan.Outcome) -> ManualScanOut:
    return ManualScanOut(
        spider=outcome.spider,
        label=get_source(outcome.spider).label,
        queued=outcome.queued,
        skipped=outcome.skip.value,
    )


@router.post("/run", response={200: list[ManualScanOut], 403: ErrorOut, 404: ErrorOut})
def run_now(request, spider: str | None = None):
    """Start a scan now: of one source (`spider`), or of every source on the schedule when it
    is left out. A source already running, or with a hand-started scan still waiting, is not
    queued again (`skipped` says why). Only the Mac's own pages may start scans."""
    origin.require_mac_page(request, "Šis adresas negali paleisti nuskaitymų")
    if spider is None:
        return Status(200, [_scan_out(o) for o in manual_scan.queue_all()])
    try:
        source = get_source(spider)
    except ValueError:
        return Status(404, ErrorOut(detail=f"Nežinomas šaltinis: {spider}"))
    return Status(200, [_scan_out(manual_scan.queue(source))])


@router.get("/attention", response=list[AttentionOut])
def attention(request):
    """Open scan problems, one per source, with what a person should do about each."""
    return [
        {
            "spider": p.source.spider,
            "label": p.label,
            "problem": p.kind.value,
            "severity": p.severity,
            "what_to_do": p.what_to_do,
            "notified_at": p.run.notified_at,
            "run": p.run,
        }
        for p in open_problems()
    ]


@router.get("/runs/{run_id}", response=ScrapeRunDetailOut)
def run_detail(request, run_id: int):
    """One run with its log tail (kept for runs started by run_spider)."""
    return get_object_or_404(ScrapeRun, pk=run_id)


@router.get("/runs/{run_id}/new", response=list[NewListingOut])
def run_new_listings(request, run_id: int):
    """Listings first seen while this run was going (new ads it brought in)."""
    run = get_object_or_404(ScrapeRun, pk=run_id)
    end = run.finished_at or timezone.now()
    return Listing.objects.filter(
        source=run.spider, first_seen_at__gte=run.started_at, first_seen_at__lte=end
    ).order_by("-first_seen_at")[:200]
