"""Scrapy extensions for realestate_spiders."""

from __future__ import annotations

import logging
import sys
from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import timedelta
from typing import Any

import django_setup

django_setup.setup()

from apps.listings.lifecycle import apply_scan_result  # noqa: E402
from apps.listings.models import ScrapeRun  # noqa: E402
from apps.listings.scrape_runs import (  # noqa: E402
    NONE_AGREED_STAT,
    RUN_ID_SETTING,
    SCREENED_STAT,
    SOLD_DOUBTED_REASON,
    SOLD_DOUBTED_STAT,
    DroppedItemLog,
    clip_start_url,
    holds_active_ads,
    lists_none_of_ours,
    normalize_drop_reason,
    site_lists_none,
    spider_args_from_argv,
    summarize_stats,
)
from apps.listings.sources import PROPERTY_TYPES  # noqa: E402
from apps.listings.store import settle_sold  # noqa: E402
from django.utils import timezone  # noqa: E402
from scrapy import Request, Spider, signals  # noqa: E402
from scrapy.crawler import Crawler  # noqa: E402

from realestate_spiders.availability import SOLD_DROP_REASON, SoldOnPortal  # noqa: E402

logger = logging.getLogger(__name__)

# Held rows the recorder switched off as sold when the crawl closed (store.settle_sold).
SOLD_SWITCHED_OFF_STAT = "nt/items_sold_switched_off"

# Push live counts to the /scans page every N items, so a running scan shows progress.
FLUSH_EVERY = 10
STALE_AFTER_H = 6
# Spider args recorded when a crawl was not started from a `scrapy crawl` command line.
FALLBACK_ARG_NAMES = ("max_pages", "region", "target", "property_type")


class ScrapeRunRecorder:
    """Record every spider run as a ScrapeRun row (shown on the frontend /scans page).

    A crawl started by run_spider fills in the row that task made (setting
    NT_SCRAPE_RUN_ID); a hand-started `scrapy crawl` gets a new row with trigger "manual"
    and the `-a` args of its command line. The row also gets the property type the spider
    scanned (its `target`) and whether every index walk was complete. When the crawl closes,
    the removed-ad step (apps/listings/lifecycle.py) runs on the finished row; it decides for
    itself whether the run may count misses. A failure here is logged and never breaks the
    crawl.

    Each handler is named after its signal and declares only the signal arguments it
    uses: Scrapy passes signal arguments by keyword and hands a handler just the ones it
    names (and warns at connect time about a name the signal never sends).
    """

    def __init__(self, crawler: Crawler) -> None:
        self.stats = crawler.stats
        self.run_id = crawler.settings.getint(RUN_ID_SETTING, 0)
        self.run: ScrapeRun | None = None
        self.start_url_recorded = False
        self.drop_reasons: Counter[str] = Counter()
        # URLs of items the pipelines dropped: on the portal, though not saved this run.
        self.dropped_urls: set[str] = set()
        # The same ads for the owner to read (URL, reason, title), capped. The removed-ad step
        # still gets every URL through `dropped_urls`, whatever the cap.
        self.dropped = DroppedItemLog()
        # Ads the AvailabilityPipeline dropped as sold: settled together when the crawl has
        # finished (`_settle_sold`), never while it runs. Keyed by row, so a repeat is one ad.
        self.sold_identities: dict[tuple[str, str], dict[str, str]] = {}
        self.sold_items = 0
        self.property_type = ""
        self.seen = 0  # items saved or dropped: every ad the crawl built

    @classmethod
    def from_crawler(cls, crawler: Crawler) -> ScrapeRunRecorder:
        ext = cls(crawler)
        crawler.signals.connect(ext.spider_opened, signal=signals.spider_opened)
        crawler.signals.connect(ext.request_scheduled, signal=signals.request_scheduled)
        crawler.signals.connect(ext.item_scraped, signal=signals.item_scraped)
        crawler.signals.connect(ext.item_dropped, signal=signals.item_dropped)
        crawler.signals.connect(ext.spider_closed, signal=signals.spider_closed)
        return ext

    def spider_opened(self, spider: Spider) -> None:
        self.property_type = scanned_property_type(spider)
        try:
            # A run killed mid-crawl never reaches spider_closed; don't leave it "running".
            ScrapeRun.objects.filter(
                spider=spider.name,
                status=ScrapeRun.Status.RUNNING,
                started_at__lt=timezone.now() - timedelta(hours=STALE_AFTER_H),
            ).update(status=ScrapeRun.Status.FAILED, finish_reason="interrupted")
            if self.run_id:
                self.run = ScrapeRun.objects.filter(pk=self.run_id, spider=spider.name).first()
                if self.run is None:
                    logger.warning(
                        "%s=%d is not a %s run; recording a new row",
                        RUN_ID_SETTING,
                        self.run_id,
                        spider.name,
                    )
            if self.run is None:
                self.run = ScrapeRun.objects.create(
                    spider=spider.name,
                    started_at=timezone.now(),
                    trigger=ScrapeRun.Trigger.MANUAL,
                    args=crawl_args(spider, sys.argv),
                    property_type=self.property_type,
                )
        except Exception:
            logger.warning("Could not create ScrapeRun for %s", spider.name, exc_info=True)

    def request_scheduled(self, request: Request) -> None:
        """The first start request is the run's start URL (what was actually asked for).

        Scrapy's StartSpiderMiddleware marks start requests with meta `is_start_request`.
        Runs for every request, so the common case returns at once. It never raises: an
        IgnoreRequest here would drop the request, and any other error would be logged as
        an ERROR and turn an ok run partial."""
        if self.start_url_recorded or self.run is None:
            return
        if not request.meta.get("is_start_request"):
            return
        self.start_url_recorded = True
        try:
            ScrapeRun.objects.filter(pk=self.run.pk).update(start_url=clip_start_url(request.url))
        except Exception:
            logger.warning("Could not record start URL of run %s", self.run.pk, exc_info=True)

    def item_scraped(self) -> None:
        self._tick()

    def item_dropped(self, item: Any, exception: BaseException) -> None:
        self.drop_reasons[normalize_drop_reason(str(exception))] += 1
        url = item.get("url") if isinstance(item, Mapping) else None
        if isinstance(url, str) and url:
            self.dropped_urls.add(url)
            title = item.get("title")  # only the ad's address and title are kept, no contacts
            self.dropped.add(url, str(exception), title if isinstance(title, str) else None)
        if isinstance(exception, SoldOnPortal):
            self.sold_items += 1
            identity = exception.identity
            if identity:
                self.sold_identities[(identity["source"], identity["source_id"])] = identity
        self._tick()

    def spider_closed(self, spider: Spider, reason: str) -> None:
        self._settle_sold(reason)  # first: it decides how the sold drops count in the status
        self._agree_none_listed(spider, reason)  # and this, whether "nothing listed" is in order
        self._save({**self.stats.get_stats(), "finish_reason": reason}, running=False)
        self._apply_lifecycle(spider)

    def _agree_none_listed(self, spider: Spider, reason: str) -> None:
        """A list with nothing for us is a good scan only while no active ad of that source
        and type is held (scrape_runs.holds_active_ads): then NONE_AGREED_STAT lets
        summarize_stats call the run ok. Asked once, on close, and only when every walk met the
        site's "nothing listed" or the lists were read to their end and every ad on them was
        turned away on purpose (scrape_runs.lists_none_of_ours). A failing lookup agrees to
        nothing: the run stays "empty"."""
        stats = {**self.stats.get_stats(), "finish_reason": reason}
        if not (site_lists_none(stats) or lists_none_of_ours(stats)):
            return
        try:
            if not holds_active_ads(spider.name, self.property_type):
                self.stats.set_value(NONE_AGREED_STAT, 1)
        except Exception:
            logger.warning("Could not check the held ads of %s", spider.name, exc_info=True)

    def _settle_sold(self, reason: str) -> None:
        """Switch off the held rows of ads this crawl saw marked sold (store.settle_sold).

        Only a crawl that finished settles anything: one that was stopped, cut or crashed
        switches nothing off (a killed process never gets here at all, and nothing was written
        while it ran). The mass-sold guard, judged on the source's active rows of the run's
        property type (`self.property_type`), may refuse: then nothing is switched off, the drops
        are filed under SOLD_DOUBTED_REASON and SOLD_DOUBTED_STAT makes the run partial. When
        the sightings are applied, the drops count as screened, so they do not make it partial.
        A failure is logged; the drops then count as trouble, as for any unexplained drop."""
        if not self.sold_items:
            return
        if reason != "finished":
            logger.warning(
                "Crawl closed as %r: %d ads marked sold, nothing switched off",
                reason,
                self.sold_items,
            )
            return
        try:
            result = settle_sold(
                list(self.sold_identities.values()), property_type=self.property_type
            )
        except Exception:
            logger.warning("Could not settle %d sold ads", self.sold_items, exc_info=True)
            return
        if result["applied"]:
            self.stats.inc_value(SCREENED_STAT, self.sold_items)
            self.stats.set_value(SOLD_SWITCHED_OFF_STAT, result["switched_off"])
        else:
            self.stats.set_value(SOLD_DOUBTED_STAT, self.sold_items)
            moved = self.drop_reasons.pop(SOLD_DROP_REASON, 0)
            if moved:
                self.drop_reasons[SOLD_DOUBTED_REASON] += moved
        logger.info("Sold ads of this crawl: %s", result)

    def _apply_lifecycle(self, spider: Spider) -> None:
        """Count misses for ads this run did not see (apps/listings/lifecycle.py), on the row as
        it was just closed. The step itself refuses every run it cannot trust."""
        if self.run is None:
            return
        try:
            run = ScrapeRun.objects.get(pk=self.run.pk)
            present = set(getattr(spider, "index_link_urls", ())) | self.dropped_urls
            result = apply_scan_result(run, present_urls=present)
            logger.info("Removed-ad check for run %s: %s", run.pk, result)
        except Exception:
            logger.warning("Removed-ad check failed for run %s", self.run.pk, exc_info=True)

    def _tick(self) -> None:
        self.seen += 1
        if self.seen % FLUSH_EVERY == 0:
            self._save({**self.stats.get_stats(), "finish_reason": "finished"}, running=True)

    def _save(self, stats: Mapping[str, Any], running: bool) -> None:
        if self.run is None:
            return
        try:
            fields = summarize_stats(stats)
            fields["property_type"] = self.property_type
            if running:
                fields["status"] = ScrapeRun.Status.RUNNING
                fields["finish_reason"] = ""
                fields["walk_complete"] = None  # not known until the crawl has closed
            else:
                fields["finished_at"] = timezone.now()
            fields["drop_reasons"] = dict(self.drop_reasons.most_common(20))
            fields.update(self.dropped.fields())
            ScrapeRun.objects.filter(pk=self.run.pk).update(**fields)
        except Exception:
            logger.warning("Could not update ScrapeRun %s", self.run.pk, exc_info=True)


def scanned_property_type(spider: Spider) -> str:
    """The Listing.PropertyType a listing spider scans (ListingSpider's `target`), or "" for a
    spider without one (aruodas's own `property_type` is a site slug; gov spiders have none)."""
    target = getattr(spider, "target", "")
    return target if isinstance(target, str) and target in PROPERTY_TYPES else ""


def crawl_args(spider: Spider, argv: Sequence[str]) -> dict[str, str]:
    """Every `-a` arg of the `scrapy crawl` command line; without one (a crawl started from
    Python), the spider's well-known arg attributes."""
    from_argv = spider_args_from_argv(argv)  # the -a args, or None outside `scrapy crawl`
    if from_argv is not None:
        return from_argv
    return {k: str(getattr(spider, k)) for k in FALLBACK_ARG_NAMES if hasattr(spider, k)}
