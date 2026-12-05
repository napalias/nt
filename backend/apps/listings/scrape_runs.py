"""Turn Scrapy crawl stats into ScrapeRun fields. Pure functions, used by the scrapers'
ScrapeRunRecorder extension and unit-tested here.

Which spiders exist, and which feed Listing, is the source registry's job
(apps/listings/sources.py). Block kinds come from the scrapers' BlockDetectionMiddleware
through the stats named in apps/listings/blocks.py."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from django.conf import settings

from apps.listings.blocks import (
    FINISH_REASON_KINDS,
    NEEDS_HUMAN,
    NEEDS_HUMAN_STAT,
    PRIORITY,
    STATUS_KINDS,
    BlockKind,
    stat_key,
)
from apps.listings.models import Listing, ScrapeRun
from apps.listings.scrub import scrub_text

# Scrapy setting carrying the ScrapeRun id from run_spider (apps/listings/tasks.py) to the
# crawl's ScrapeRunRecorder, which fills in that row instead of making its own.
RUN_ID_SETTING = "NT_SCRAPE_RUN_ID"
# The finish reason of a failed row whose crawl died with its worker and never closed the row
# (tasks.close_dead_runs; the scrapers' ScrapeRunRecorder stale sweep writes the same literal).
# Such a crawl did not finish: it is not the day's scan (tasks.catch_up_missed_scans).
INTERRUPTED_REASON = "interrupted"

# A run that saved items but dropped more than this share of what it found is partial.
MAX_DROPPED_SHARE = 0.3
# Counted by the scrapers' JevScreenPipeline for each ad it drops as "not a house for sale",
# and by the ScrapeRunRecorder for the ads it applied as sold when the crawl closed.
SCREENED_STAT = "nt/items_screened"
# Set by the ScrapeRunRecorder when the mass-sold guard tripped (apps/listings/store.settle_sold):
# how many ads the crawl dropped as sold while nothing was switched off. Such a run is never ok.
SOLD_DOUBTED_STAT = "nt/items_sold_doubted"
# The drop reason the recorder puts those drops under on the /scans page.
SOLD_DOUBTED_REASON = (
    "Sold on the portal (marker doubted: most active ads marked sold, none switched off)"
)

# How each index walk of a ListingSpider ended, one count per start URL (written by
# scrapers/realestate_spiders/spiders/listings/base.py, which keeps the same literals because
# spiders do not set up Django; a scraper test keeps the two in step). A crawl without
# WALKS_STARTED_STAT is not a ListingSpider walk (aruodas, the gov spiders).
WALKS_STARTED_STAT = "nt/walks_started"
WALKS_ENDED_STAT = "nt/walks_ended"  # natural end: a page said it is the last (or inferred)
WALKS_CUT_STAT = "nt/walks_cut"  # stopped at max_pages
WALKS_FAILED_STAT = "nt/walks_failed"  # a request failed or the end was not confirmed
WALKS_EMPTY_STAT = "nt/walks_empty"  # the first page had no listing links at all
INCOMPLETE_WALK_STATS = (WALKS_CUT_STAT, WALKS_FAILED_STAT, WALKS_EMPTY_STAT)
# An empty first page on which the site itself said it lists nothing ("Rasti: 0"); counted by
# ListingSpider beside WALKS_EMPTY_STAT, never instead of it.
WALKS_NONE_STAT = "nt/walks_none_listed"
# Set by the scrapers' ScrapeRunRecorder on close: the site lists nothing for this scan (every
# walk met its "nothing listed", or the lists were read to their end and every ad on them was
# another place or kind) and no active ad of that source and type is held (site_lists_none,
# lists_none_of_ours, holds_active_ads).
NONE_AGREED_STAT = "nt/none_listed_agreed"
# What a ListingSpider counts on the way: distinct ad links found on index pages, those of
# them a spider chose not to follow (a card that names another place), and ad pages it read
# and turned away on purpose (another kind, another place).
LINKS_SEEN_STAT = "nt/links_seen"
LINKS_SKIPPED_STAT = "nt/links_skipped"
DETAILS_SKIPPED_STAT = "nt/details_skipped"


def clip_start_url(url: str) -> str:
    """A start URL cut to what ScrapeRun.start_url holds. Every writer goes through this,
    because `.update()` and `create()` on Postgres fail on an over-long value instead."""
    return url[: ScrapeRun.START_URL_MAX_LENGTH]


def normalize_drop_reason(message: str) -> str:
    """'Cannot geocode ... for: <address>' → 'Cannot geocode ... for', so reasons group.
    A one-word detail (a field name) is kept: 'Missing required field: price'."""
    head, sep, detail = str(message).partition(": ")
    if sep and len(detail.split()) == 1:
        return f"{head}: {detail}"[:120]
    return head[:120]


def _status_count(stats: Mapping, code: int) -> int:
    return stats.get(f"downloader/response_status_count/{code}", 0)


def block_kind_from_stats(stats: Mapping) -> BlockKind | None:
    """The most actionable block kind the crawl ran into, or None.

    Kinds the middleware recorded come first; bare 401/403/429 counts and a blocking close
    reason (robotstxt_denied) are the fallback, so stats from a crawl without the
    middleware still name the block."""
    recorded = {kind for kind in BlockKind if stats.get(stat_key(kind), 0) > 0}
    recorded |= {kind for code, kind in STATUS_KINDS.items() if _status_count(stats, code)}
    if (closed_by := FINISH_REASON_KINDS.get(stats.get("finish_reason", ""))) is not None:
        recorded.add(closed_by)
    return next((kind for kind in PRIORITY if kind in recorded), None)


def walk_complete_from_stats(stats: Mapping) -> bool | None:
    """Whether every index walk of the crawl reached its natural end (ScrapeRun.walk_complete).

    None: the crawl is not a ListingSpider walk, so nothing is known. False: the crawl did not
    close as "finished", or a walk stopped at max_pages, failed, found an empty first page, or
    never reported an end at all (a request lost on the way counts as not complete). True only
    when every start URL reported a natural end. Only True lets the lifecycle step treat "not
    in this scan" as evidence that an ad is gone (apps/listings/lifecycle.py).
    """
    started = stats.get(WALKS_STARTED_STAT)
    if started is None:
        return None
    if stats.get("finish_reason", "") != "finished" or started <= 0:
        return False
    if any(stats.get(key, 0) for key in INCOMPLETE_WALK_STATS):
        return False
    return stats.get(WALKS_ENDED_STAT, 0) == started


def site_lists_none(stats: Mapping) -> bool:
    """Whether a finished crawl's every index walk met the site's own "nothing listed" on its
    first page. Not the same as an empty first page: that is also what a changed search URL or
    a redesign looks like."""
    started = stats.get(WALKS_STARTED_STAT) or 0
    return (
        stats.get("finish_reason", "") == "finished"
        and started > 0
        and stats.get(WALKS_NONE_STAT, 0) == started
    )


def lists_none_of_ours(stats: Mapping) -> bool:
    """Whether a finished crawl read its lists to the end and every ad on them was turned away
    on purpose: the card named another place (a link not followed) or the ad's own page was
    another kind or place (DETAILS_SKIPPED_STAT).

    That is a small agency's whole list on a day it has nothing in the scan area: read, and
    none of it ours. Every walk must have reached its natural end or met the site's own
    "nothing listed"; a walk that was cut, failed, never reported, or stopped on an empty first
    page without the site's word says nothing. So does an ad page that was asked for and not
    counted (it failed, or the spider left it without saying why): the numbers then differ.
    No ad read at all is not this rule (site_lists_none is)."""
    started = stats.get(WALKS_STARTED_STAT) or 0
    if stats.get("finish_reason", "") != "finished" or started <= 0:
        return False
    none = stats.get(WALKS_NONE_STAT, 0)
    if stats.get(WALKS_CUT_STAT, 0) or stats.get(WALKS_FAILED_STAT, 0):
        return False
    if stats.get(WALKS_EMPTY_STAT, 0) != none or stats.get(WALKS_ENDED_STAT, 0) + none != started:
        return False
    seen = stats.get(LINKS_SEEN_STAT, 0)
    followed = seen - stats.get(LINKS_SKIPPED_STAT, 0)
    return seen > 0 and followed == stats.get(DETAILS_SKIPPED_STAT, 0)


def holds_active_ads(spider: str, property_type: str) -> bool:
    """Whether an active ad of this source is held, of `property_type` when the crawl has one.

    Asked when the site lists nothing for the scan (its own "nothing listed", or lists read to
    the end with none of ours on them): with none held the two agree and the scan is in order.
    With ads held they are gone, or the search URL drifted to a filter that finds nothing, or
    the spider's place filter stopped matching; no page can tell which, so the run stays
    "empty" and a person looks."""
    rows = Listing.objects.filter(source=spider, is_active=True)
    if property_type:
        rows = rows.filter(property_type=property_type)
    return rows.exists()


def walk_stats_from_stats(stats: Mapping) -> dict[str, int]:
    """How each index walk of the crawl ended (ScrapeRun.walk_stats), as counts per start URL:
    started, ended (natural end), cut (stopped at max_pages), failed, empty (first page had no
    listing links), none_listed (of the empty ones: the site itself said it lists nothing). {}
    when the crawl is not a ListingSpider walk. Unlike the one-bit
    `walk_complete`, this keeps the reason, so a page cap can be told from an error later."""
    started = stats.get(WALKS_STARTED_STAT)
    if started is None:
        return {}
    return {
        "started": int(started),
        "ended": int(stats.get(WALKS_ENDED_STAT, 0)),
        "cut": int(stats.get(WALKS_CUT_STAT, 0)),
        "failed": int(stats.get(WALKS_FAILED_STAT, 0)),
        "empty": int(stats.get(WALKS_EMPTY_STAT, 0)),
        "none_listed": int(stats.get(WALKS_NONE_STAT, 0)),
    }


class DroppedItemLog:
    """The ads one run dropped, for ScrapeRun.dropped_items: URL, reason and title, capped.

    The scrapers' ScrapeRunRecorder adds every dropped item; `fields()` is what goes on the row.
    An ad is listed once per run, however often it was dropped. Only the ad's address and title
    are kept (CLAUDE.md: no contact details; the title is scrubbed anyway, because a seller
    sometimes puts a number in it). An item without a URL cannot be linked and is left out."""

    TITLE_MAX_LENGTH = 200

    def __init__(self, cap: int | None = None) -> None:
        self.cap = settings.SCAN_DROPPED_ITEMS_MAX if cap is None else cap
        self.items: list[dict[str, str]] = []
        self._urls: set[str] = set()  # every URL seen, kept or cut
        self.cut = 0

    def add(self, url: str, reason: str, title: str | None) -> None:
        if not url or url in self._urls:
            return
        self._urls.add(url)
        if len(self.items) >= self.cap:
            self.cut += 1
            return
        self.items.append(
            {
                "url": url,
                "reason": normalize_drop_reason(reason),
                "title": scrub_text(title or "")[: self.TITLE_MAX_LENGTH],
            }
        )

    def fields(self) -> dict:
        """ScrapeRun field values."""
        return {"dropped_items": list(self.items), "dropped_items_cut": self.cut}


def summarize_stats(stats: Mapping) -> dict:
    """ScrapeRun field values from a finished crawl's stats dict.

    failed: the crawl did not finish normally, and not because a site blocked it.
    blocked: nothing saved and a block was hit (this includes Scrapy closing the crawl with
    "robotstxt_denied"). empty: nothing saved, no block; but ok when nothing was found, the
    site itself said it lists nothing or its lists were read to the end with none of ours on
    them, and no active ad of that source and type is held (NONE_AGREED_STAT): that is a list
    with nothing for us, not a scan that is broken. partial: saved
    some, but logged errors, got 401/403/429 answers or a block page, dropped more than 30% of
    what it found, or tripped the mass-sold guard. ok: the rest. walk_complete: see
    walk_complete_from_stats.
    """
    saved = stats.get("item_scraped_count", 0)
    dropped = stats.get("item_dropped_count", 0)
    found = saved + dropped
    errors = stats.get("log_count/ERROR", 0)
    finish_reason = stats.get("finish_reason", "")
    block_kind = block_kind_from_stats(stats)
    # Ads a screen turned away on purpose (not a house for sale) are drops with a reason on the
    # /scans page, but they are what a mixed feed is supposed to lose: they do not make a run
    # partial. Only the drops that mean trouble (missing fields, geocoding) count here.
    trouble = max(0, dropped - stats.get(SCREENED_STAT, 0))
    trouble_found = saved + trouble
    dropped_too_many = trouble_found > 0 and trouble / trouble_found > MAX_DROPPED_SHARE
    crashed = finish_reason != "finished" and finish_reason not in FINISH_REASON_KINDS

    if crashed:
        status = ScrapeRun.Status.FAILED
    elif saved == 0 and block_kind is not None:
        status = ScrapeRun.Status.BLOCKED
    elif saved == 0:
        agreed_none = bool(
            stats.get(NONE_AGREED_STAT)
            and found == 0
            and not errors
            and (site_lists_none(stats) or lists_none_of_ours(stats))
        )
        status = ScrapeRun.Status.OK if agreed_none else ScrapeRun.Status.EMPTY
    elif errors or block_kind is not None or dropped_too_many or stats.get(SOLD_DOUBTED_STAT):
        status = ScrapeRun.Status.PARTIAL
    else:
        status = ScrapeRun.Status.OK

    return {
        "status": status,
        "finish_reason": str(finish_reason)[:64],
        "pages_crawled": stats.get("response_received_count", 0),
        "links_seen": stats.get("nt/links_seen", stats.get("scheduler/enqueued", 0)),
        "items_found": found,
        "items_saved": saved,
        "items_new": stats.get("nt/items_new", 0),
        "items_updated": stats.get("nt/items_updated", 0),
        "items_unchanged": stats.get("nt/items_unchanged", 0),
        "items_dropped": dropped,
        "errors": errors,
        "block_kind": block_kind.value if block_kind else "",
        "needs_human": block_kind in NEEDS_HUMAN or bool(stats.get(NEEDS_HUMAN_STAT)),
        "walk_complete": walk_complete_from_stats(stats),
        "walk_stats": walk_stats_from_stats(stats),
    }


def spider_args_from_argv(argv: Sequence[str]) -> dict[str, str] | None:
    """Every `-a NAME=VALUE` of a `scrapy crawl` command line; None if argv is not one.

    Scrapy keeps spider arguments only as spider attributes, so the command line is the one
    complete record of what a hand-started crawl was given. `-aNAME=VALUE` is accepted
    too; a pair without "=" is not a spider argument and is skipped.
    """
    if "crawl" not in argv:
        return None
    args: dict[str, str] = {}
    parts = list(argv)
    i = 0
    while i < len(parts):
        part = parts[i]
        if part == "-a":
            pair = parts[i + 1] if i + 1 < len(parts) else ""
            i += 2  # the value is consumed, never read as an option itself
        elif part.startswith("-a") and len(part) > 2:
            pair = part[2:]
            i += 1
        else:
            i += 1
            continue
        name, sep, value = pair.partition("=")
        if sep and name:
            args[name] = value
    return args
