"""Walk completion (#4, removed ads): ListingSpider counts how each start URL's index walk
ended, and summarize_stats turns that into ScrapeRun.walk_complete.

Only a walk that reached its natural end everywhere lets the lifecycle step read "not in this
scan" as "gone", so these tests pin down every way a walk can stop. No network, no database.

    docker compose exec scraper_worker python -m unittest tests.test_walk_complete
"""

import unittest
from collections.abc import Iterator

import django_setup

django_setup.setup()  # before any model import

from apps.listings import scrape_runs  # noqa: E402
from apps.listings.scrape_runs import summarize_stats, walk_complete_from_stats  # noqa: E402
from apps.listings.sources import get_source  # noqa: E402
from scrapy import Request, Spider, signals  # noqa: E402
from scrapy.exceptions import IgnoreRequest  # noqa: E402
from scrapy.http import HtmlResponse, Response  # noqa: E402
from scrapy.spidermiddlewares.httperror import HttpError  # noqa: E402
from scrapy.utils.test import get_crawler  # noqa: E402
from twisted.python.failure import Failure  # noqa: E402

from realestate_spiders.spiders.listings import base  # noqa: E402
from realestate_spiders.spiders.listings.base import IndexLink, ListingSpider  # noqa: E402


class OneStartUrlSpider(ListingSpider):
    """A registry source with one start URL; index pages list `<a class="ad">` links, and a
    `<b class="last">` is the page saying it is the last one (what a pager or a count says)."""

    name = "domoplius"

    def index_links(self, response: Response) -> Iterator[IndexLink]:
        for a in response.css("a.ad"):
            yield IndexLink(response.urljoin(a.attrib["href"]), "skip" not in a.attrib["href"])

    def is_last_page(self, response: Response) -> bool:
        return bool(response.css("b.last"))

    def parse_detail(self, response: Response):
        return []


class InferringSpider(OneStartUrlSpider):
    """A source whose site states nothing about its last page (alio, skelbiu)."""

    infers_last_page = True

    def is_last_page(self, response: Response) -> bool:
        return False


class SaysNoneSpider(OneStartUrlSpider):
    """A site whose empty list says so itself (`<i class="none">`, like "Rasti: 0")."""

    def site_says_none(self, response: Response) -> bool:
        return bool(response.css("i.none"))


class TwoStartUrlSpider(OneStartUrlSpider):
    name = "kretingosskelbimai"  # Namai and Sodybos: two start URLs in the registry


def make_spider(spider_class: type[ListingSpider], **kwargs) -> ListingSpider:
    # Same as spider_helpers.make_spider; kept here so `-m unittest tests.test_walk_complete`
    # works without the tests directory on sys.path.
    return get_crawler(spider_class)._create_spider(**kwargs)


def make_response(url: str, markup: str, **meta) -> HtmlResponse:
    request = Request(url, meta=meta)
    return HtmlResponse(url, body=markup.encode("utf-8"), encoding="utf-8", request=request)


def split_requests(spider: ListingSpider, requests: list[Request]):
    """(detail requests, next-page requests) from what `parse_index` yielded."""
    details = [r for r in requests if r.callback == spider.parse_detail]
    pages = [r for r in requests if r.callback == spider.parse_index]
    return details, pages


def _abs(path: str) -> str:
    return "https://domoplius.lt" + path


def _page(*hrefs: str, last: bool = False) -> str:
    links = "".join(f'<a class="ad" href="{h}">ad</a>' for h in hrefs)
    marker = '<b class="last"></b>' if last else ""
    return f"<html><body>{links}{marker}</body>"


def _open(spider_class: type[ListingSpider], **kwargs) -> ListingSpider:
    """A spider whose crawl has opened (the walk count is set on spider_opened)."""
    sp = make_spider(spider_class, **kwargs)
    sp.crawler.signals.send_catch_log(signals.spider_opened, spider=sp)
    return sp


def _index(
    sp: ListingSpider, start_url: str, page: int, *hrefs: str, last: bool = False
) -> list[Request]:
    """Feed one index page to the spider (`last`: the page says it is the last one); what it
    asked for next."""
    url = sp.page_url(start_url, page)
    response = make_response(url, _page(*hrefs, last=last), index_url=start_url, page=page)
    return list(sp.parse_index(response))


def _complete(sp: ListingSpider, finish_reason: str = "finished") -> bool | None:
    stats = {**sp.crawler.stats.get_stats(), "finish_reason": finish_reason}
    return walk_complete_from_stats(stats)


def _failure(exc: BaseException, request: Request) -> Failure:
    failure = Failure(exc)
    failure.request = request  # what Scrapy sets on a failure it hands to an errback
    return failure


class SiteSaysNoneTest(unittest.TestCase):
    """An empty first page on which the site itself says it lists nothing is counted apart
    from a page the spider cannot read. The walk is still not complete: a search URL that
    drifted to another filter shows the same words."""

    NONE = '<html><body><i class="none"></i></body>'

    def _first_page(self, sp: ListingSpider, markup: str) -> list[Request]:
        start = sp.start_urls[0]
        response = make_response(sp.page_url(start, 1), markup, index_url=start, page=1)
        return list(sp.parse_index(response))

    def test_the_sites_own_word_is_counted_and_the_walk_is_still_not_complete(self) -> None:
        sp = _open(SaysNoneSpider)
        self.assertEqual(self._first_page(sp, self.NONE), [])
        self.assertEqual(sp.crawler.stats.get_value("nt/walks_none_listed"), 1)
        self.assertEqual(sp.crawler.stats.get_value("nt/walks_empty"), 1)
        self.assertIs(_complete(sp), False)

    def test_an_empty_page_that_says_nothing_is_not_counted(self) -> None:
        sp = _open(SaysNoneSpider)
        self._first_page(sp, "<html><body></body>")
        self.assertIsNone(sp.crawler.stats.get_value("nt/walks_none_listed"))
        self.assertEqual(sp.crawler.stats.get_value("nt/walks_empty"), 1)

    def test_a_page_with_ads_is_never_none(self) -> None:
        sp = _open(SaysNoneSpider)
        self._first_page(sp, '<html><body><i class="none"></i><a class="ad" href="/a/1">x</a>')
        self.assertIsNone(sp.crawler.stats.get_value("nt/walks_none_listed"))

    def test_a_spider_that_was_not_taught_the_sites_word_knows_nothing(self) -> None:
        sp = _open(OneStartUrlSpider)
        self._first_page(sp, self.NONE)
        self.assertIsNone(sp.crawler.stats.get_value("nt/walks_none_listed"))


class SingleWalkTest(unittest.TestCase):
    def setUp(self) -> None:
        self.sp = _open(OneStartUrlSpider)
        self.start = self.sp.start_urls[0]

    def test_opening_counts_one_walk_per_start_url(self) -> None:
        self.assertEqual(self.sp.crawler.stats.get_value(base.WALKS_STARTED_STAT), 1)
        self.assertFalse(_complete(self.sp))  # opened, nothing ended yet

    def test_a_page_that_says_it_is_the_last_is_the_natural_end(self) -> None:
        details, pages = split_requests(self.sp, _index(self.sp, self.start, 1, "/a/1", last=True))
        self.assertEqual(len(details), 1)
        self.assertEqual(pages, [])  # no request for a page the site says does not exist
        self.assertEqual(self.sp.crawler.stats.get_value("nt/walks_ended"), 1)
        self.assertIs(_complete(self.sp), True)

    def test_a_page_with_new_links_and_no_word_on_the_end_asks_for_the_next(self) -> None:
        _, pages = split_requests(self.sp, _index(self.sp, self.start, 1, "/a/1", "/a/2"))
        self.assertEqual([r.meta["page"] for r in pages], [2])
        self.assertIs(_complete(self.sp), False)  # nothing has ended yet

    def test_a_repeated_page_that_does_not_say_it_is_the_last_is_not_complete(self) -> None:
        # F7: the site repeating a page is also what a paging scheme it stopped honouring
        # looks like; only the page's own word makes it the end.
        _index(self.sp, self.start, 1, "/a/1", "/a/2")
        self.assertEqual(_index(self.sp, self.start, 2, "/a/1"), [])
        self.assertEqual(self.sp.crawler.stats.get_value("nt/walks_failed"), 1)
        self.assertIs(_complete(self.sp), False)

    def test_a_last_page_with_some_links_seen_before_is_the_natural_end(self) -> None:
        # An ad that moved from page 1 to page 2 while the walk ran shows twice.
        _index(self.sp, self.start, 1, "/a/1", "/a/2")
        _index(self.sp, self.start, 2, "/a/2", "/a/3", last=True)
        self.assertIs(_complete(self.sp), True)

    def test_a_page_repeating_this_walks_links_is_not_the_end_whatever_it_says(self) -> None:
        # A site that ignores the page parameter serves page 1 again, pager and all; a pager
        # with two pages then reads as "page 2, nothing after it". Same links, same walk: not
        # the last page, whatever the page says.
        _index(self.sp, self.start, 1, "/a/1", "/a/2")
        _index(self.sp, self.start, 2, "/a/2", "/a/1", last=True)
        self.assertEqual(self.sp.crawler.stats.get_value("nt/walks_failed"), 1)
        self.assertIs(_complete(self.sp), False)

    def test_a_broken_page_after_the_first_is_not_complete(self) -> None:
        # F7: a 200 error page, or a list the spider can no longer read, has no listing links:
        # without the page saying "nothing more", it is not the natural end.
        _index(self.sp, self.start, 1, "/a/1")
        self.assertEqual(_index(self.sp, self.start, 2), [])
        self.assertEqual(self.sp.crawler.stats.get_value("nt/walks_failed"), 1)
        self.assertIs(_complete(self.sp), False)

    def test_an_explicitly_empty_page_after_the_first_is_the_natural_end(self) -> None:
        _index(self.sp, self.start, 1, "/a/1")
        _index(self.sp, self.start, 2, last=True)  # "nothing found" past the last page
        self.assertIs(_complete(self.sp), True)

    def test_an_empty_first_page_is_not_complete(self) -> None:
        # A changed search URL or a redesign looks exactly like a source with no ads.
        _index(self.sp, self.start, 1)
        self.assertEqual(self.sp.crawler.stats.get_value("nt/walks_empty"), 1)
        self.assertIs(_complete(self.sp), False)

    def test_an_explicitly_empty_first_page_is_still_not_complete(self) -> None:
        # A search URL that drifted to another filter shows the site's own "nothing found"
        # too, so even that word does not make an empty first page complete.
        _index(self.sp, self.start, 1, last=True)
        self.assertEqual(self.sp.crawler.stats.get_value("nt/walks_empty"), 1)
        self.assertIs(_complete(self.sp), False)

    def test_a_first_page_of_only_skipped_links_is_not_empty(self) -> None:
        _index(self.sp, self.start, 1, "/skip/1", last=True)
        self.assertIs(_complete(self.sp), True)
        self.assertEqual(self.sp.index_link_urls, {_abs("/skip/1")})  # seen, though not followed

    def test_links_on_walk_counts_this_walks_links_followed_or_not(self) -> None:
        _index(self.sp, self.start, 1, "/a/1", "/skip/1")
        url = self.sp.page_url(self.start, 2)
        response = make_response(url, _page("/a/1", "/a/2"), index_url=self.start, page=2)
        list(self.sp.parse_index(response))
        self.assertEqual(self.sp.links_on_walk(response), 3)

    def test_an_abnormal_close_is_not_complete(self) -> None:
        _index(self.sp, self.start, 1, "/a/1", last=True)
        self.assertIs(_complete(self.sp, "shutdown"), False)
        self.assertIs(_complete(self.sp, "closespider_timeout"), False)

    def test_a_walk_that_never_reports_an_end_is_not_complete(self) -> None:
        _index(self.sp, self.start, 1, "/a/1")  # page 2 was asked for, its answer never came
        self.assertIs(_complete(self.sp), False)


class MaxPagesTest(unittest.TestCase):
    def test_stopping_at_max_pages_is_not_complete(self) -> None:
        sp = _open(OneStartUrlSpider, max_pages="1")
        _, pages = split_requests(sp, _index(sp, sp.start_urls[0], 1, "/a/1"))
        self.assertEqual(pages, [])
        self.assertEqual(sp.crawler.stats.get_value("nt/walks_cut"), 1)
        self.assertIs(_complete(sp), False)

    def test_the_last_page_at_max_pages_is_complete_when_the_site_says_so(self) -> None:
        sp = _open(OneStartUrlSpider, max_pages="1")
        _index(sp, sp.start_urls[0], 1, "/a/1", last=True)
        self.assertIs(_complete(sp), True)

    def test_a_walk_ending_before_the_cap_is_complete(self) -> None:
        sp = _open(OneStartUrlSpider, max_pages="5")
        _index(sp, sp.start_urls[0], 1, "/a/1")
        _index(sp, sp.start_urls[0], 2, "/a/2", last=True)
        self.assertIs(_complete(sp), True)


class FailedIndexRequestTest(unittest.TestCase):
    def setUp(self) -> None:
        self.sp = _open(OneStartUrlSpider)
        self.start = self.sp.start_urls[0]

    def test_index_requests_carry_the_errback(self) -> None:
        _, pages = split_requests(self.sp, _index(self.sp, self.start, 1, "/a/1"))
        self.assertEqual(pages[0].errback, self.sp._index_failed)
        self.assertEqual(self.sp._index_request(self.start, 1).errback, self.sp._index_failed)

    def test_a_download_error_is_not_complete_and_logged_as_an_error(self) -> None:
        _, pages = split_requests(self.sp, _index(self.sp, self.start, 1, "/a/1"))
        with self.assertLogs(self.sp.logger.logger, "ERROR"):
            self.sp._index_failed(_failure(ConnectionRefusedError("refused"), pages[0]))
        self.assertEqual(self.sp.crawler.stats.get_value("nt/walks_failed"), 1)
        self.assertIs(_complete(self.sp), False)

    def test_an_http_error_answer_is_not_complete_but_logs_no_error(self) -> None:
        # Scrapy logs a non-2xx answer at INFO; an errback must not turn the run partial.
        request = self.sp._index_request(self.start, 2)
        response = HtmlResponse(request.url, status=404, body=b"", request=request)
        failure = Failure(HttpError(response, "Ignoring non-200 response"))
        with self.assertLogs(self.sp.logger.logger, "INFO") as logs:
            self.sp._index_failed(failure)  # no failure.request: found through the response
        self.assertFalse([r for r in logs.records if r.levelname == "ERROR"])
        self.assertIs(_complete(self.sp), False)

    def test_an_ignored_request_is_not_complete(self) -> None:
        request = self.sp._index_request(self.start, 1)
        with self.assertLogs(self.sp.logger.logger, "INFO"):
            self.sp._index_failed(_failure(IgnoreRequest("robots.txt"), request))
        self.assertIs(_complete(self.sp), False)

    def test_a_late_report_does_not_undo_a_failure(self) -> None:
        request = self.sp._index_request(self.start, 1)
        with self.assertLogs(self.sp.logger.logger, "ERROR"):
            self.sp._index_failed(_failure(TimeoutError("slow"), request))
        _index(self.sp, self.start, 1)  # the walk is over: this report is ignored
        self.assertEqual(self.sp.crawler.stats.get_value("nt/walks_ended"), None)
        self.assertIs(_complete(self.sp), False)


class DroppedIndexRequestTest(unittest.TestCase):
    def setUp(self) -> None:
        self.sp = _open(OneStartUrlSpider)
        self.start = self.sp.start_urls[0]
        _index(self.sp, self.start, 1, "/a/1")

    def _drop(self, request: Request) -> None:
        self.sp.crawler.signals.send_catch_log(
            signals.request_dropped, request=request, spider=self.sp
        )

    def test_a_page_redirected_back_to_a_walked_page_is_not_complete(self) -> None:
        # F7: a site sending every unknown page back to page 1 looks the same past the last
        # page as after it changed its paging scheme; only a page's own word ends a walk.
        redirected = self.sp._index_request(self.start, 2).replace(url=self.start)
        redirected.meta["redirect_urls"] = [self.sp.page_url(self.start, 2)]
        self._drop(redirected)
        self.assertEqual(self.sp.crawler.stats.get_value("nt/walks_failed"), 1)
        self.assertIs(_complete(self.sp), False)

    def test_a_dropped_page_without_a_redirect_is_not_complete(self) -> None:
        self._drop(self.sp._index_request(self.start, 2))
        self.assertIs(_complete(self.sp), False)

    def test_a_dropped_detail_request_does_not_touch_the_walk(self) -> None:
        self._drop(Request(_abs("/a/1")))
        self.assertIs(_complete(self.sp), False)  # page 2 still outstanding
        self.assertEqual(self.sp.crawler.stats.get_value("nt/walks_failed"), None)


class InferredEndTest(unittest.TestCase):
    """A spider that declares its site gives no word about the last page ends its walk the
    way every walk did before F7: on a later page with no new links, or a redirect back to a
    walked page. The log says the end was inferred."""

    def setUp(self) -> None:
        self.sp = _open(InferringSpider)
        self.start = self.sp.start_urls[0]

    def test_an_empty_later_page_ends_the_walk_by_inference(self) -> None:
        _index(self.sp, self.start, 1, "/a/1")
        with self.assertLogs(self.sp.logger.logger, "INFO") as logs:
            self.assertEqual(_index(self.sp, self.start, 2), [])
        self.assertTrue(any("inferred" in line for line in logs.output), logs.output)
        self.assertIs(_complete(self.sp), True)

    def test_a_repeated_later_page_ends_the_walk_by_inference(self) -> None:
        # Past the last page or a page parameter ignored: no saved alio or skelbiu page shows
        # which, so this ends the walk as it always did.
        _index(self.sp, self.start, 1, "/a/1", "/a/2")
        _index(self.sp, self.start, 2, "/a/2", "/a/1")
        self.assertIs(_complete(self.sp), True)

    def test_a_redirect_back_to_a_walked_page_ends_the_walk_by_inference(self) -> None:
        _index(self.sp, self.start, 1, "/a/1")
        redirected = self.sp._index_request(self.start, 2).replace(url=self.start)
        redirected.meta["redirect_urls"] = [self.sp.page_url(self.start, 2)]
        self.sp.crawler.signals.send_catch_log(
            signals.request_dropped, request=redirected, spider=self.sp
        )
        self.assertIs(_complete(self.sp), True)

    def test_never_on_the_first_page(self) -> None:
        _index(self.sp, self.start, 1)
        self.assertIs(_complete(self.sp), False)

    def test_a_cut_or_a_failed_request_is_still_not_complete(self) -> None:
        sp = _open(InferringSpider, max_pages="1")
        _index(sp, sp.start_urls[0], 1, "/a/1")
        self.assertIs(_complete(sp), False)
        request = self.sp._index_request(self.start, 1)
        with self.assertLogs(self.sp.logger.logger, "ERROR"):
            self.sp._index_failed(_failure(TimeoutError("slow"), request))
        self.assertIs(_complete(self.sp), False)

    def test_only_alio_capital_and_skelbiu_infer_their_end(self) -> None:
        # The other seven state their last page; F7's rule holds for them unchanged.
        from realestate_spiders.spiders.listings import (
            alginosnt,
            alio,
            capital,
            domoplius,
            kretingosskelbimai,
            meguvosbustas,
            pamario_nt,
            realu,
            skelbiu,
        )

        spiders = {
            module.__name__.rsplit(".", 1)[1]: cls
            for module in (
                alginosnt,
                alio,
                capital,
                domoplius,
                kretingosskelbimai,
                meguvosbustas,
                pamario_nt,
                realu,
                skelbiu,
            )
            for cls in vars(module).values()
            if isinstance(cls, type) and issubclass(cls, ListingSpider) and cls is not ListingSpider
        }
        self.assertEqual(len(spiders), 9)
        inferring = {name for name, cls in spiders.items() if cls.infers_last_page}
        # alio and skelbiu: no saved page states their last page. capital: its result count
        # did not confirm the end on the live site on 28 Nov (see the spider), so its end is
        # inferred as well, on top of the count.
        self.assertEqual(inferring, {"alio", "capital", "skelbiu"})
        self.assertFalse(ListingSpider.infers_last_page)


class TwoStartUrlsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.sp = _open(TwoStartUrlSpider)
        self.first, self.second = self.sp.start_urls

    def test_the_registry_gives_two_walks(self) -> None:
        self.assertEqual(len(get_source("kretingosskelbimai").start_urls), 2)
        self.assertEqual(self.sp.crawler.stats.get_value(base.WALKS_STARTED_STAT), 2)

    def test_both_walks_ending_naturally_is_complete(self) -> None:
        _index(self.sp, self.first, 1, "/a/1")
        _index(self.sp, self.first, 2, "/a/2", last=True)
        _index(self.sp, self.second, 1, "/b/1", last=True)
        self.assertIs(_complete(self.sp), True)

    def test_one_walk_cut_short_makes_the_run_incomplete(self) -> None:
        _index(self.sp, self.first, 1, "/a/1", last=True)
        for page in (1, 2, 3):  # registry max_pages=3, the site still has more
            _index(self.sp, self.second, page, f"/b/{page}")
        self.assertEqual(self.sp.crawler.stats.get_value("nt/walks_cut"), 1)
        self.assertIs(_complete(self.sp), False)

    def test_one_walk_without_an_end_makes_the_run_incomplete(self) -> None:
        _index(self.sp, self.first, 1, "/a/1", last=True)
        self.assertIs(_complete(self.sp), False)

    def test_a_second_walk_listing_only_known_ads_ends_naturally(self) -> None:
        # Namai and Sodybos may list the same ad: page 1 of the second walk has links, none new.
        _index(self.sp, self.first, 1, "/a/1", last=True)
        _index(self.sp, self.second, 1, "/a/1", last=True)
        self.assertIs(_complete(self.sp), True)

    def test_links_on_walk_includes_ads_another_walk_found_first(self) -> None:
        _index(self.sp, self.first, 1, "/a/1", "/a/2")
        response = make_response(self.second, _page("/a/1", "/b/1"), index_url=self.second, page=1)
        list(self.sp.parse_index(response))
        self.assertEqual(self.sp.links_on_walk(response), 2)


class SummarizeStatsTest(unittest.TestCase):
    def test_a_spider_that_is_not_a_listing_walk_is_unknown(self) -> None:
        self.assertIsNone(summarize_stats({"finish_reason": "finished"})["walk_complete"])

    def test_a_plain_spider_never_counts_walks(self) -> None:
        crawler = get_crawler(Spider)
        crawler.stats.open_spider()
        sp = crawler._create_spider(name="aruodas")
        crawler.signals.send_catch_log(signals.spider_opened, spider=sp)
        self.assertIsNone(crawler.stats.get_value(base.WALKS_STARTED_STAT))

    def test_stat_names_match_the_backend(self) -> None:
        self.assertEqual(base.WALKS_STARTED_STAT, scrape_runs.WALKS_STARTED_STAT)
        self.assertEqual(base.WalkEnd.ENDED.value, scrape_runs.WALKS_ENDED_STAT)
        self.assertEqual(base.WalkEnd.CUT.value, scrape_runs.WALKS_CUT_STAT)
        self.assertEqual(base.WalkEnd.FAILED.value, scrape_runs.WALKS_FAILED_STAT)
        self.assertEqual(base.WalkEnd.EMPTY.value, scrape_runs.WALKS_EMPTY_STAT)
        self.assertEqual(base.WALKS_NONE_STAT, scrape_runs.WALKS_NONE_STAT)


if __name__ == "__main__":
    unittest.main()
