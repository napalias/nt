"""Shared base for listing spiders that walk paged index pages and then each listing's page.

A subclass sets `name` (a source in `apps/listings/sources.py`) and fills two hooks:

    index_links(response)  -> list[IndexLink]   the listing links on one index page
    parse_detail(response) -> ListingItem(s)    one listing page into items

Everything else lives here:

- Config comes from the registry. Start URLs, `max_pages`, `region` and any other spider
  args are the registry entry's, for the target named by `-a target=house` (the one target
  when a source has only one). Explicit `-a` args win over the registry, so
  `scrapy crawl domoplius -a max_pages=1` works by hand and `run_spider` sends the same set.
- `async def start()` requests page 1 of every start URL. Each start URL is its own walk.
- A walk stops on a page that says it is the last one (`is_last_page`), on a page with no new
  links, or at `max_pages` (0 means no cap).
- Stats: `nt/links_seen` counts distinct listing links found on index pages (including those
  not followed) and `nt/links_skipped` those a subclass chose not to follow.
- Walk outcomes: every start URL's walk ends once, and the `nt/walks_*` stats count how.
  ScrapeRun.walk_complete is True only when every walk ended naturally: only then may
  removed-ad detection (apps/listings/lifecycle.py) read "not in this scan" as "gone", and a
  false "complete" switches off ads that are still for sale. So "ended" (natural) needs the
  site's own word: an index page for which `is_last_page` is True (its pager says it is the
  last page, its result count was reached, it says explicitly that nothing more is found).
  A page with no new links that does not say so (a 200 error page, a list the spider can no
  longer read), a later page holding only links of this walk's earlier pages (the site
  serving a page again because it stopped honouring the page parameter: whatever that page
  says), or a page redirected back to one already walked, is "failed", as is an index request
  that errored or was dropped. "cut" is `max_pages`; "empty" a first page with no listing
  links at all, even one saying "nothing found" (a search URL that drifted to another filter
  looks exactly like this). A walk that never reports an end (a lost request) is not complete.
- The one exception: a spider that sets `infers_last_page` (its site states nothing about its
  last page: alio, skelbiu) ends naturally, by inference, on a later page with no new links
  (empty or repeated) or a redirect back to a walked page, as all walks did before; still
  never on an empty first page, and a cut or a failed request is still not complete.

Pages are `?page=N` by default; override `page_url` for any other scheme. `is_last_page` is
False by default: a spider whose pages give no evidence of their end, and that does not set
`infers_last_page`, crawls as before but is never complete. The first page is always the
start URL as registered (minus a `page` parameter), because some sites redirect `?page=1` to
the bare URL.
"""

from __future__ import annotations

from collections.abc import Iterable
from enum import StrEnum
from typing import NamedTuple
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import scrapy
from apps.classifier import ingest
from apps.listings.sources import get_source
from scrapy import signals
from scrapy.crawler import Crawler
from scrapy.exceptions import IgnoreRequest
from scrapy.http import Request, Response
from scrapy.spidermiddlewares.httperror import HttpError
from twisted.python.failure import Failure

# Read by apps/listings/scrape_runs.walk_complete_from_stats. Literals, not imports: spiders do
# not set up Django, and scrape_runs needs it (tests/test_walk_complete.py keeps them in step).
WALKS_STARTED_STAT = "nt/walks_started"
# An empty first page on which the site itself said it lists nothing (`site_says_none`).
WALKS_NONE_STAT = "nt/walks_none_listed"


class WalkEnd(StrEnum):
    """How one start URL's walk ended; the value is the stat that counts it."""

    ENDED = "nt/walks_ended"  # a page said it is the last: the only complete end
    CUT = "nt/walks_cut"  # max_pages
    FAILED = "nt/walks_failed"  # an index request failed, or the walk stopped unconfirmed
    EMPTY = "nt/walks_empty"  # no listing links on the first page


def numbered_page_is_last(current: object, last: object, asked: int) -> bool:
    """For a list that states "page `current` of `last`" (domoplius' `pagination`, realu's
    endpoint): True when the page is the one asked for and no page follows it. Anything that
    is not a whole number, or a page other than the one asked for, says nothing."""
    if not all(type(value) is int for value in (current, last)):
        return False  # missing, a string, a float, a bool
    return current == asked and 1 <= last <= current


class IndexLink(NamedTuple):
    """A listing link found on an index page. `follow=False` counts it as seen but does not
    request it (a rental on a for-sale scan, say), so a page of only such links is not an
    empty page."""

    url: str
    follow: bool = True


class ListingSpider(scrapy.Spider):
    page_param = "page"
    # True for a site whose saved pages state nothing about the last page (no pager, no
    # count): its walk ends naturally, by inference, on a later page with no new links or a
    # redirect back to a walked page, as every walk did before is_last_page. A decision, not
    # evidence (coordinator, 28 Nov): without it such a source would never be complete and its
    # removed ads would stay active for good. Only alio and skelbiu set it.
    infers_last_page = False

    def __init__(self, target: str | None = None, **kwargs) -> None:
        source = get_source(self.name)
        chosen = source.target(target or None)
        args = {**source.crawl_args(chosen, {}), **kwargs}
        super().__init__(**args)
        self.target: str = chosen.property_type
        self.start_urls = list(chosen.start_urls)
        self.max_pages = int(getattr(self, "max_pages", 0) or 0)
        self._seen_links: set[str] = set()
        self._walk_links: dict[str, set[str]] = {}  # start URL -> every link on its pages
        self._walk_ends: dict[str, WalkEnd] = {}  # start URL -> how its walk ended

    @classmethod
    def from_crawler(cls, crawler: Crawler, *args, **kwargs):
        spider = super().from_crawler(crawler, *args, **kwargs)
        # Stats exist by spider_opened, not necessarily while the spider is being built.
        crawler.signals.connect(spider._count_walks, signal=signals.spider_opened)
        crawler.signals.connect(spider._index_request_dropped, signal=signals.request_dropped)
        return spider

    @property
    def index_link_urls(self) -> frozenset[str]:
        """Every listing link seen on this crawl's index pages, followed or not: ads that are
        on the portal even when no item came of them (the lifecycle step does not miss them)."""
        return frozenset(self._seen_links)

    # --- hooks ---------------------------------------------------------------------
    def index_links(self, response: Response) -> Iterable[IndexLink]:
        """Every listing link on one index page."""
        raise NotImplementedError

    def parse_detail(self, response: Response):
        """Turn one listing page into items."""
        raise NotImplementedError

    def defer_house_check(self, response: Response, reason: str) -> bool:
        """Where a mixed-feed spider's code filter says "not a house for sale": whether to
        build the item anyway and let the judge decide.

        JEV_MODE=off: no. The page is counted in `nt/details_skipped` and skipped, as always.
        shadow and on: yes. The caller yields the item with `_house_ad_heuristic=False`;
        JevScreenPipeline asks Jev, logs both answers, and drops the item unless Jev (on)
        says it is a house for sale after all. The page is already fetched, so this costs no
        request. Hard filters (the scan area, say) stay skips: only house-ness is judged.
        """
        if ingest.screens_active():
            self.logger.info("Kept for the judge %s: %s", response.url, reason)
            return True
        self.logger.info("Skipping %s: %s", response.url, reason)
        self.crawler.stats.inc_value("nt/details_skipped")
        return False

    def is_last_page(self, response: Response) -> bool:
        """Whether index page `response` itself says that no page follows it: its pager marks it
        as the last page, the walk has reached the result count it shows, or it says explicitly
        that nothing (more) is found. Only True ends a walk as complete, so say True only on
        evidence the site's page gives, read from saved pages; a missing pager, an unreadable
        payload or a page that is not the one asked for is False. The default, False, means
        the site gives no such evidence: the walk goes on while pages bring new links and is
        never complete. `links_on_walk` counts what a result count is compared with."""
        return False

    def site_says_none(self, response: Response) -> bool:
        """Whether a first index page with no listing links says, in the site's own words, that
        it lists nothing ("Rasti: 0"). Say True only on a marker read from a saved empty page.

        It never makes the walk complete: a search URL that drifted to another filter shows the
        same words. It only tells this page from one the spider cannot read, so that a list
        which is empty on the site and in the database is not reported as a broken scan
        (apps/listings/scrape_runs.site_lists_none). The default, False: nothing is known."""
        return False

    def links_on_walk(self, response: Response) -> int:
        """Distinct listing links on the pages of `response`'s walk so far, this page included,
        followed or not, also those another walk found first. What a page's result count is
        compared with in `is_last_page`."""
        return len(self._walk_links.get(response.meta["index_url"], ()))

    def count_reached(self, response: Response, total: float | None) -> bool:
        """`is_last_page` for a site that shows its result count: True when the count is a
        positive number and this walk has seen at least that many links. A count that is
        missing or 0 says nothing (an empty first page is never the natural end)."""
        return bool(total and total > 0 and self.links_on_walk(response) >= total)

    def page_url(self, start_url: str, page: int) -> str:
        """URL of index page `page` of the walk that starts at `start_url`."""
        parts = urlsplit(start_url)
        query = [(k, v) for k, v in parse_qsl(parts.query) if k != self.page_param]
        if page > 1:
            query.append((self.page_param, str(page)))
        return urlunsplit(parts._replace(query=urlencode(query)))

    # --- the walk ------------------------------------------------------------------
    async def start(self):  # Scrapy >= 2.13 entry point; start_requests() is no longer called
        for url in self.start_urls:
            yield self._index_request(url, 1)

    def _index_request(self, start_url: str, page: int) -> Request:
        return Request(
            self.page_url(start_url, page),
            callback=self.parse_index,
            errback=self._index_failed,
            meta={"index_url": start_url, "page": page},
        )

    def parse_index(self, response: Response):
        start_url, page = response.meta["index_url"], response.meta["page"]
        links = list({link.url: link for link in self.index_links(response)}.values())
        new = [link for link in links if link.url not in self._seen_links]
        self._seen_links.update(link.url for link in new)
        walk_links = self._walk_links.setdefault(start_url, set())
        # Every link already on an earlier page of this same walk: the site served a page it
        # had already given (it ignores the page parameter), whatever that page says.
        repeated = page > 1 and bool(links) and all(link.url in walk_links for link in links)
        walk_links.update(link.url for link in links)

        stats = self.crawler.stats
        stats.inc_value("nt/links_seen", len(new))
        stats.inc_value("nt/links_skipped", sum(1 for link in new if not link.follow))
        self.logger.info("Page %d of %s: %d new links of %d", page, start_url, len(new), len(links))

        if page == 1 and not links:
            # Either the site has no such ads right now or the page is not what the spider
            # expects (a changed search URL, a redesign): no way to tell, so not complete.
            # The site's own "nothing listed" is counted apart; the walk ends the same way.
            if self.site_says_none(response):
                self.logger.info("%s says it lists nothing, stopping", start_url)
                stats.inc_value(WALKS_NONE_STAT)
            else:
                self.logger.info("No listing links on the first page of %s, stopping", start_url)
            self._end_walk(start_url, WalkEnd.EMPTY)
            return
        for link in new:
            if link.follow:
                yield Request(link.url, callback=self.parse_detail)

        # The site's own "last page" beats the cap: a walk that ends on page max_pages
        # because there is no page after it is complete.
        if not repeated and self.is_last_page(response):
            self.logger.info("Page %d of %s says it is the last, stopping", page, start_url)
            self._end_walk(start_url, WalkEnd.ENDED)
            return
        if not new and self.infers_last_page:
            # The site never states its last page: the end is inferred, as every walk's was
            # before is_last_page (an empty or repeated later page).
            self.logger.info(
                "Page %d of %s has no new links: end inferred, not stated by the site",
                page,
                start_url,
            )
            self._end_walk(start_url, WalkEnd.ENDED)
            return
        if not new:
            # An empty or repeated page that does not say it is the last: past the end, or a
            # broken page, or a page parameter the site no longer honours. Not complete.
            self.logger.warning(
                "Page %d of %s has no new links and does not say it is the last; stopping, "
                "walk not complete",
                page,
                start_url,
            )
            self._end_walk(start_url, WalkEnd.FAILED)
            return
        if self.max_pages and page >= self.max_pages:
            self.logger.info("Reached max_pages=%d for %s, stopping", self.max_pages, start_url)
            self._end_walk(start_url, WalkEnd.CUT)
            return
        yield self._index_request(start_url, page + 1)

    # --- walk outcomes ---------------------------------------------------------------
    def _count_walks(self) -> None:
        self.crawler.stats.set_value(WALKS_STARTED_STAT, len(set(self.start_urls)))

    def _end_walk(self, start_url: str, end: WalkEnd) -> None:
        """Record how the walk from `start_url` ended. A walk ends once; a later report for the
        same walk (it cannot normally happen) is ignored, so the first outcome stands."""
        if start_url in self._walk_ends:
            return
        self._walk_ends[start_url] = end
        self.crawler.stats.inc_value(end.value)

    def _index_failed(self, failure: Failure) -> None:
        """Errback of index requests: the walk stops here and is not complete.

        Logged at the level Scrapy itself would have used without an errback, so a run's
        status does not change because of it: an HTTP error answer (a 404 past the last page,
        say) or an ignored request at INFO, a download error at ERROR (which makes the run
        partial, as before)."""
        request = getattr(failure, "request", None)
        if request is None and isinstance(failure.value, HttpError):
            request = failure.value.response.request
        meta = request.meta if request is not None else {}
        start_url, page = meta.get("index_url"), meta.get("page")
        if failure.check(HttpError, IgnoreRequest):
            self.logger.info("Index page %s of %s failed: %s", page, start_url, failure.value)
        else:
            self.logger.error("Index page %s of %s failed: %r", page, start_url, failure.value)
        if start_url is not None:
            self._end_walk(start_url, WalkEnd.FAILED)

    def _index_request_dropped(self, request: Request) -> None:
        """The scheduler dropped a request as a duplicate. For an index page that was
        redirected, the site sent the walk back to a page it already had: past the last page on
        some sites, but also what a site does once it stops honouring the page parameter, so
        it is not the site's word that the list ended and the walk is not complete. Any other
        dropped index request ends the walk early too."""
        start_url, page = request.meta.get("index_url"), request.meta.get("page")
        if start_url is None or page is None:
            return  # a detail page or a subclass's own request: not part of the walk
        if request.meta.get("redirect_urls") and self.infers_last_page:
            self.logger.info(
                "Page %s of %s redirected to a page already walked: end inferred, not stated "
                "by the site",
                page,
                start_url,
            )
            self._end_walk(start_url, WalkEnd.ENDED)
        elif request.meta.get("redirect_urls"):
            self.logger.info(
                "Page %s of %s redirected to a page already walked, stopping (not complete)",
                page,
                start_url,
            )
            self._end_walk(start_url, WalkEnd.FAILED)
        else:
            self.logger.info("Page %s of %s was dropped as a duplicate, stopping", page, start_url)
            self._end_walk(start_url, WalkEnd.FAILED)
