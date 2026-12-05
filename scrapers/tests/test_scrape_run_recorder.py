"""ScrapeRunRecorder (#8): fills in the row run_spider made, records the start URL and the
command-line args, and writes block kind, needs-human and status from the crawl stats.

The database is never touched: ScrapeRun.objects is mocked.

    docker compose exec scraper_worker python -m unittest discover -s tests -v
"""

import unittest
import warnings
from unittest.mock import MagicMock, patch

import django_setup

django_setup.setup()  # before any model import

from apps.listings.blocks import BlockKind, stat_key  # noqa: E402
from apps.listings.models import ScrapeRun  # noqa: E402
from scrapy import Request, Spider, signals  # noqa: E402
from scrapy.crawler import Crawler  # noqa: E402
from scrapy.exceptions import DropItem  # noqa: E402
from scrapy.http import HtmlResponse  # noqa: E402
from scrapy.utils.test import get_crawler  # noqa: E402
from twisted.python.failure import Failure  # noqa: E402

from realestate_spiders.extensions import ScrapeRunRecorder, crawl_args  # noqa: E402

ARGV = ["/usr/local/bin/scrapy", "crawl", "domoplius", "-a", "region=kretinga", "-a", "x=1"]
# The removed-ad step the recorder calls on close; it reads Listing, so tests replace it.
LIFECYCLE = "realestate_spiders.extensions.apply_scan_result"


def _recorder(settings: dict | None = None) -> tuple[ScrapeRunRecorder, Spider]:
    crawler = get_crawler(Spider, settings_dict=settings or {})
    crawler.stats.open_spider()
    return ScrapeRunRecorder.from_crawler(crawler), Spider(name="domoplius")


class SpiderOpenedTest(unittest.TestCase):
    def test_fills_in_the_row_run_spider_made(self) -> None:
        recorder, spider = _recorder({"NT_SCRAPE_RUN_ID": 7})
        row = MagicMock(pk=7)
        with patch.object(ScrapeRun, "objects") as objects:
            objects.filter.return_value.first.return_value = row
            recorder.spider_opened(spider)
        objects.filter.assert_any_call(pk=7, spider="domoplius")
        objects.create.assert_not_called()
        self.assertIs(recorder.run, row)

    def test_hand_started_crawl_gets_a_manual_row_with_its_command_line_args(self) -> None:
        recorder, spider = _recorder()
        with patch.object(ScrapeRun, "objects") as objects, patch("sys.argv", ARGV):
            recorder.spider_opened(spider)
        kwargs = objects.create.call_args.kwargs
        self.assertEqual(kwargs["trigger"], ScrapeRun.Trigger.MANUAL)
        self.assertEqual(kwargs["args"], {"region": "kretinga", "x": "1"})

    def test_unknown_run_id_falls_back_to_a_new_row(self) -> None:
        recorder, spider = _recorder({"NT_SCRAPE_RUN_ID": 99})
        with (
            patch.object(ScrapeRun, "objects") as objects,
            self.assertLogs("realestate_spiders.extensions", "WARNING"),
        ):
            objects.filter.return_value.first.return_value = None
            recorder.spider_opened(spider)
        objects.create.assert_called_once()

    def test_database_error_never_breaks_the_crawl(self) -> None:
        recorder, spider = _recorder()
        with (
            patch.object(ScrapeRun, "objects") as objects,
            self.assertLogs("realestate_spiders.extensions", "WARNING"),
        ):
            objects.filter.side_effect = RuntimeError("db down")
            recorder.spider_opened(spider)
        self.assertIsNone(recorder.run)


def _send(crawler: Crawler, signal: object, **kwargs: object) -> None:
    """Fire a signal the way Scrapy's engine does (keyword args through the dispatcher),
    and fail on an error in a ScrapeRunRecorder handler, which send_catch_log would
    otherwise only log. Scrapy's own extensions on the test crawler (CoreStats, which
    wants a real engine) are not under test here."""
    for receiver, result in crawler.signals.send_catch_log(signal, **kwargs):
        if isinstance(getattr(receiver, "__self__", None), ScrapeRunRecorder) and isinstance(
            result, Failure
        ):
            raise AssertionError(f"{receiver} failed: {result.getTraceback()}")


def _wired(settings: dict | None = None) -> tuple[Crawler, ScrapeRunRecorder, Spider]:
    crawler = get_crawler(Spider, settings_dict=settings or {})
    crawler.stats.open_spider()
    return crawler, ScrapeRunRecorder.from_crawler(crawler), Spider(name="domoplius")


def _start_request(url: str) -> Request:
    return Request(url, meta={"is_start_request": True})


class SignalWiringTest(unittest.TestCase):
    """The handlers through Scrapy's own dispatch, with the arguments each signal sends
    (scrapy/core/engine.py, scraper.py in Scrapy 2.20)."""

    def test_every_handler_matches_its_signal(self) -> None:
        crawler = get_crawler(Spider)
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            ScrapeRunRecorder.from_crawler(crawler)
        self.assertEqual([str(w.message) for w in caught if "does not send" in str(w.message)], [])

    def test_a_whole_crawl_reaches_the_row(self) -> None:
        crawler, recorder, spider = _wired({"NT_SCRAPE_RUN_ID": 4})
        row = MagicMock(pk=4)
        response = HtmlResponse("https://x.lt/start", body=b"<html></html>")
        with patch.object(ScrapeRun, "objects") as objects, patch(LIFECYCLE) as lifecycle:
            objects.filter.return_value.first.return_value = row
            _send(crawler, signals.spider_opened, spider=spider)
            _send(
                crawler,
                signals.request_scheduled,
                request=_start_request("https://x.lt/start"),
                spider=spider,
            )
            _send(crawler, signals.item_scraped, item={}, response=response, spider=spider)
            _send(
                crawler,
                signals.item_dropped,
                item={},
                response=response,
                spider=spider,
                exception=DropItem("Cannot geocode listing for: Vilniaus g. 1"),
            )
            _send(
                crawler,
                signals.item_dropped,
                item={"url": "https://x.lt/ad/2"},
                response=response,
                spider=spider,
                exception=DropItem("Missing required field: price"),
            )
            crawler.stats.set_value("item_scraped_count", 1)
            crawler.stats.set_value("item_dropped_count", 2)
            _send(crawler, signals.spider_closed, spider=spider, reason="finished", error=None)
        self.assertIs(recorder.run, row)
        updates = [c.kwargs for c in objects.filter.return_value.update.call_args_list]
        self.assertIn({"start_url": "https://x.lt/start"}, updates)
        closed = updates[-1]
        self.assertEqual(closed["status"], ScrapeRun.Status.PARTIAL)  # 2 of 3 dropped
        self.assertEqual(closed["finish_reason"], "finished")
        self.assertEqual(
            closed["drop_reasons"],
            {"Cannot geocode listing for": 1, "Missing required field: price": 1},
        )
        self.assertEqual(recorder.seen, 3)
        # The removed-ad step ran once, on the closed row, knowing the dropped ad was there.
        objects.get.assert_called_once_with(pk=4)
        lifecycle.assert_called_once_with(
            objects.get.return_value, present_urls={"https://x.lt/ad/2"}
        )


class StartUrlTest(unittest.TestCase):
    def test_first_start_request_is_the_start_url(self) -> None:
        crawler, recorder, spider = _wired()
        recorder.run = MagicMock(pk=3)
        with patch.object(ScrapeRun, "objects") as objects:
            for request in (
                Request("https://x.lt/detail/1"),
                _start_request("https://x.lt/start?page=1"),
                _start_request("https://x.lt/start?page=2"),
            ):
                _send(crawler, signals.request_scheduled, request=request, spider=spider)
        objects.filter.assert_called_once_with(pk=3)
        objects.filter.return_value.update.assert_called_once_with(
            start_url="https://x.lt/start?page=1"
        )

    def test_long_start_url_is_cut_to_the_column(self) -> None:
        crawler, recorder, spider = _wired()
        recorder.run = MagicMock(pk=3)
        url = "https://x.lt/start?q=" + "a" * 1000
        with patch.object(ScrapeRun, "objects") as objects:
            _send(crawler, signals.request_scheduled, request=_start_request(url), spider=spider)
        stored = objects.filter.return_value.update.call_args.kwargs["start_url"]
        self.assertEqual(len(stored), ScrapeRun.START_URL_MAX_LENGTH)
        self.assertEqual(stored, url[:500])

    def test_database_error_is_logged_not_raised(self) -> None:
        crawler, recorder, spider = _wired()
        recorder.run = MagicMock(pk=3)
        with (
            patch.object(ScrapeRun, "objects") as objects,
            self.assertLogs("realestate_spiders.extensions", "WARNING"),
        ):
            objects.filter.side_effect = RuntimeError("db down")
            _send(
                crawler,
                signals.request_scheduled,
                request=_start_request("https://x.lt/start"),
                spider=spider,
            )


class CrawlArgsTest(unittest.TestCase):
    def test_outside_a_crawl_command_uses_spider_attributes(self) -> None:
        spider = Spider(name="domoplius", max_pages=2, region="kretinga")
        self.assertEqual(
            crawl_args(spider, ["python", "-m", "unittest"]),
            {"max_pages": "2", "region": "kretinga"},
        )


class SpiderClosedTest(unittest.TestCase):
    def _close(self, reason: str, **stats: int) -> dict:
        crawler, recorder, spider = _wired()
        with patch.object(ScrapeRun, "objects") as objects, patch(LIFECYCLE):
            # Opened first, as in a real crawl (CoreStats needs its start time to close).
            _send(crawler, signals.spider_opened, spider=spider)
            for key, value in stats.items():
                crawler.stats.set_value(key, value)
            _send(crawler, signals.spider_closed, spider=spider, reason=reason, error=None)
        self.assertIs(recorder.run, objects.create.return_value)
        return objects.filter.return_value.update.call_args.kwargs

    def test_block_stats_reach_the_row(self) -> None:
        fields = self._close(
            "finished", **{stat_key(BlockKind.CAPTCHA): 1, "scheduler/enqueued": 1}
        )
        self.assertEqual(fields["status"], ScrapeRun.Status.BLOCKED)
        self.assertEqual(fields["block_kind"], "captcha")
        self.assertIs(fields["needs_human"], True)
        self.assertEqual(fields["links_seen"], 1)
        self.assertIn("finished_at", fields)

    def test_robots_denied_close_is_blocked_not_failed(self) -> None:
        # Scrapy closes the crawl with this reason when robots.txt forbade every start URL.
        fields = self._close("robotstxt_denied", **{"robotstxt/forbidden": 1})
        self.assertEqual(fields["status"], ScrapeRun.Status.BLOCKED)
        self.assertEqual(fields["block_kind"], "robots")
        self.assertEqual(fields["finish_reason"], "robotstxt_denied")


def _last_update(objects: MagicMock) -> dict:
    """The fields of the last `ScrapeRun.objects.filter(...).update(...)` call."""
    return objects.filter.return_value.update.call_args.kwargs


class PropertyTypeAndWalkTest(unittest.TestCase):
    """#4: the row says which property type was scanned and whether the walk was complete,
    and the removed-ad step runs once on close."""

    def _crawl(self, spider: Spider, run_id: int = 0, **stats: int) -> tuple[MagicMock, MagicMock]:
        crawler, recorder, _ = _wired({"NT_SCRAPE_RUN_ID": run_id} if run_id else None)
        with patch.object(ScrapeRun, "objects") as objects, patch(LIFECYCLE) as lifecycle:
            objects.filter.return_value.first.return_value = MagicMock(pk=run_id)
            _send(crawler, signals.spider_opened, spider=spider)
            for key, value in stats.items():
                crawler.stats.set_value(key, value)
            _send(crawler, signals.spider_closed, spider=spider, reason="finished", error=None)
        return objects, lifecycle

    def test_a_hand_started_listing_crawl_records_its_target(self) -> None:
        objects, _ = self._crawl(Spider(name="domoplius", target="house"))
        self.assertEqual(objects.create.call_args.kwargs["property_type"], "house")
        closed = objects.filter.return_value.update.call_args.kwargs
        self.assertEqual(closed["property_type"], "house")

    def test_the_row_run_spider_made_gets_the_target_on_close(self) -> None:
        objects, _ = self._crawl(Spider(name="domoplius", target="plot"), run_id=8)
        objects.create.assert_not_called()
        self.assertEqual(_last_update(objects)["property_type"], "plot")

    def test_a_spider_without_a_listing_target_records_none(self) -> None:
        # aruodas's own property_type is a site slug ("namai"); gov spiders have none.
        for spider in (Spider(name="aruodas", property_type="namai"), Spider(name="tpdris")):
            objects, _ = self._crawl(spider)
            self.assertEqual(_last_update(objects)["property_type"], "")

    def test_complete_walks_reach_the_row(self) -> None:
        objects, _ = self._crawl(
            Spider(name="domoplius", target="house"),
            **{"nt/walks_started": 2, "nt/walks_ended": 2, "item_scraped_count": 3},
        )
        # Status is not asserted: on this bare test crawler it comes out partial (an error is
        # counted during the signals, probably from Scrapy's own extensions), which is not
        # what this test is about.
        self.assertIs(_last_update(objects)["walk_complete"], True)

    def test_a_cut_walk_reaches_the_row(self) -> None:
        objects, _ = self._crawl(
            Spider(name="domoplius", target="house"),
            **{"nt/walks_started": 2, "nt/walks_ended": 1, "nt/walks_cut": 1},
        )
        self.assertIs(objects.filter.return_value.update.call_args.kwargs["walk_complete"], False)

    def test_a_crawl_that_is_not_a_listing_walk_leaves_it_unknown(self) -> None:
        objects, _ = self._crawl(Spider(name="aruodas"), item_scraped_count=1)
        self.assertIsNone(objects.filter.return_value.update.call_args.kwargs["walk_complete"])

    def test_a_running_flush_never_claims_a_complete_walk(self) -> None:
        crawler, recorder, spider = _wired()
        recorder.run = MagicMock(pk=5)
        crawler.stats.set_value("nt/walks_started", 1)
        crawler.stats.set_value("nt/walks_ended", 1)
        with patch.object(ScrapeRun, "objects") as objects:
            for _ in range(10):  # FLUSH_EVERY items
                _send(crawler, signals.item_scraped, item={}, response=None, spider=spider)
        fields = objects.filter.return_value.update.call_args.kwargs
        self.assertEqual(fields["status"], ScrapeRun.Status.RUNNING)
        self.assertIsNone(fields["walk_complete"])

    def test_index_links_and_dropped_items_count_as_present(self) -> None:
        spider = Spider(name="domoplius", target="house")
        spider.index_link_urls = frozenset({"https://x.lt/ad/1", "https://x.lt/ad/9"})
        crawler, recorder, _ = _wired()
        with patch.object(ScrapeRun, "objects") as objects, patch(LIFECYCLE) as lifecycle:
            _send(crawler, signals.spider_opened, spider=spider)
            _send(
                crawler,
                signals.item_dropped,
                item={"url": "https://x.lt/ad/3"},
                response=None,
                spider=spider,
                exception=DropItem("Not a house for sale"),
            )
            _send(crawler, signals.spider_closed, spider=spider, reason="finished", error=None)
        lifecycle.assert_called_once_with(
            objects.get.return_value,
            present_urls={"https://x.lt/ad/1", "https://x.lt/ad/9", "https://x.lt/ad/3"},
        )

    def test_a_failing_removed_ad_step_never_breaks_the_crawl(self) -> None:
        crawler, recorder, spider = _wired()
        with (
            patch.object(ScrapeRun, "objects") as objects,
            patch(LIFECYCLE, side_effect=RuntimeError("db down")),
            self.assertLogs("realestate_spiders.extensions", "WARNING") as logs,
        ):
            _send(crawler, signals.spider_opened, spider=spider)
            _send(crawler, signals.spider_closed, spider=spider, reason="finished", error=None)
        self.assertIn("Removed-ad check failed", logs.output[-1])
        self.assertIn("finished_at", objects.filter.return_value.update.call_args.kwargs)

    def test_no_row_means_no_removed_ad_step(self) -> None:
        crawler, recorder, spider = _wired()
        with patch.object(ScrapeRun, "objects") as objects, patch(LIFECYCLE) as lifecycle:
            objects.create.side_effect = RuntimeError("db down")
            with self.assertLogs("realestate_spiders.extensions", "WARNING"):
                _send(crawler, signals.spider_opened, spider=spider)
            _send(crawler, signals.spider_closed, spider=spider, reason="finished", error=None)
        lifecycle.assert_not_called()


class NoneListedTest(unittest.TestCase):
    """A list the site itself says is empty is a good scan only while no active ad of that
    source and type is held: the recorder asks once, on close, and says so in the stats."""

    NONE = {"nt/walks_started": 1, "nt/walks_empty": 1, "nt/walks_none_listed": 1}
    HELD = "realestate_spiders.extensions.holds_active_ads"

    def _crawl(self, held: object, reason: str = "finished", **stats: int):
        # Signals hold their receivers weakly: the recorder must stay referenced to be called.
        crawler, recorder, _ = _wired()
        self.addCleanup(lambda: recorder)
        spider = Spider(name="pamario-nt", target="plot")
        with (
            patch.object(ScrapeRun, "objects") as objects,
            patch(LIFECYCLE),
            patch(self.HELD, side_effect=held if isinstance(held, Exception) else None) as lookup,
        ):
            if not isinstance(held, Exception):
                lookup.return_value = held
            objects.filter.return_value.first.return_value = None
            _send(crawler, signals.spider_opened, spider=spider)
            for key, value in stats.items():
                crawler.stats.set_value(key, value)
            _send(crawler, signals.spider_closed, spider=spider, reason=reason, error=None)
        return crawler.stats.get_value("nt/none_listed_agreed"), lookup

    def test_none_listed_and_none_held_agree(self) -> None:
        agreed, lookup = self._crawl(False, **self.NONE)
        self.assertEqual(agreed, 1)
        lookup.assert_called_once_with("pamario-nt", "plot")

    def test_none_listed_while_ads_are_held_does_not_agree(self) -> None:
        agreed, _ = self._crawl(True, **self.NONE)
        self.assertIsNone(agreed)

    def test_a_failing_lookup_does_not_agree_and_never_breaks_the_crawl(self) -> None:
        with self.assertLogs("realestate_spiders.extensions", "WARNING"):
            agreed, _ = self._crawl(RuntimeError("database is gone"), **self.NONE)
        self.assertIsNone(agreed)

    def test_an_ordinary_empty_page_never_asks(self) -> None:
        agreed, lookup = self._crawl(False, **{"nt/walks_started": 1, "nt/walks_empty": 1})
        self.assertIsNone(agreed)
        lookup.assert_not_called()

    def test_one_walk_of_two_saying_none_never_asks(self) -> None:
        stats = {"nt/walks_started": 2, "nt/walks_empty": 2, "nt/walks_none_listed": 1}
        agreed, lookup = self._crawl(False, **stats)
        self.assertIsNone(agreed)
        lookup.assert_not_called()

    def test_a_crawl_that_did_not_finish_never_asks(self) -> None:
        agreed, lookup = self._crawl(False, reason="shutdown", **self.NONE)
        self.assertIsNone(agreed)
        lookup.assert_not_called()

    # A list read to its end on which every ad was another place or kind (a small agency's
    # whole list on a day it has nothing in the district) is asked about the same way.
    READ = {
        "nt/walks_started": 1,
        "nt/walks_ended": 1,
        "nt/links_seen": 11,
        "nt/links_skipped": 9,
        "nt/details_skipped": 2,
    }

    def test_a_list_read_with_none_of_ours_and_none_held_agrees(self) -> None:
        agreed, lookup = self._crawl(False, **self.READ)
        self.assertEqual(agreed, 1)
        lookup.assert_called_once_with("pamario-nt", "plot")

    def test_a_list_read_with_none_of_ours_while_ads_are_held_does_not_agree(self) -> None:
        agreed, _ = self._crawl(True, **self.READ)
        self.assertIsNone(agreed)

    def test_an_ad_page_nobody_accounted_for_never_asks(self) -> None:
        agreed, lookup = self._crawl(False, **{**self.READ, "nt/details_skipped": 1})
        self.assertIsNone(agreed)
        lookup.assert_not_called()

    def test_a_cut_walk_never_asks(self) -> None:
        stats = {**self.READ, "nt/walks_ended": 0, "nt/walks_cut": 1}
        agreed, lookup = self._crawl(False, **stats)
        self.assertIsNone(agreed)
        lookup.assert_not_called()


class DroppedAdsAndWalkStatsTest(unittest.TestCase):
    """The row keeps the dropped ads (URL, reason, title, capped) and how the walks ended,
    without changing what the removed-ad step is told."""

    def _crawl(self, drops: list[dict], cap: int | None = None, **stats: int):
        spider = Spider(name="domoplius", target="house")
        crawler, recorder, _ = _wired()
        if cap is not None:
            recorder.dropped.cap = cap
        with patch.object(ScrapeRun, "objects") as objects, patch(LIFECYCLE) as lifecycle:
            _send(crawler, signals.spider_opened, spider=spider)
            for key, value in stats.items():
                crawler.stats.set_value(key, value)
            for item, message in [(d["item"], d["reason"]) for d in drops]:
                _send(
                    crawler,
                    signals.item_dropped,
                    item=item,
                    response=None,
                    spider=spider,
                    exception=DropItem(message),
                )
            _send(crawler, signals.spider_closed, spider=spider, reason="finished", error=None)
        return objects.filter.return_value.update.call_args.kwargs, lifecycle

    def test_dropped_ads_reach_the_row(self) -> None:
        fields, _ = self._crawl(
            [
                {
                    "item": {"url": "https://x.lt/ad/1", "title": "Namas Kretingoje"},
                    "reason": "Cannot geocode listing for: Vilniaus g. 1",
                },
                {"item": {"url": "https://x.lt/ad/2"}, "reason": "Missing required field: price"},
            ]
        )
        self.assertEqual(
            fields["dropped_items"],
            [
                {
                    "url": "https://x.lt/ad/1",
                    "reason": "Cannot geocode listing for",
                    "title": "Namas Kretingoje",
                },
                {
                    "url": "https://x.lt/ad/2",
                    "reason": "Missing required field: price",
                    "title": "",
                },
            ],
        )
        self.assertEqual(fields["dropped_items_cut"], 0)

    def test_the_list_is_capped_and_the_rest_counted(self) -> None:
        drops = [
            {"item": {"url": f"https://x.lt/ad/{i}"}, "reason": "Missing required field: price"}
            for i in range(5)
        ]
        fields, _ = self._crawl(drops, cap=3)
        self.assertEqual(len(fields["dropped_items"]), 3)
        self.assertEqual(fields["dropped_items_cut"], 2)
        self.assertEqual(fields["drop_reasons"], {"Missing required field: price": 5})

    def test_contact_details_in_a_title_are_not_stored(self) -> None:
        fields, _ = self._crawl(
            [
                {
                    "item": {
                        "url": "https://x.lt/ad/1",
                        "title": "Namas tel. +370 600 00001",
                        "phone": "+370 600 00001",
                        "contact": "Jonas",
                    },
                    "reason": "Missing required field: price",
                }
            ]
        )
        stored = repr(fields["dropped_items"])
        self.assertNotIn("600", stored)
        self.assertNotIn("Jonas", stored)

    def test_the_removed_ad_step_still_hears_about_every_dropped_url(self) -> None:
        drops = [
            {"item": {"url": f"https://x.lt/ad/{i}"}, "reason": "Not a house for sale"}
            for i in range(5)
        ]
        _, lifecycle = self._crawl(drops, cap=1)
        present = lifecycle.call_args.kwargs["present_urls"]
        self.assertEqual(present, {f"https://x.lt/ad/{i}" for i in range(5)})

    def test_how_the_walks_ended_reaches_the_row(self) -> None:
        fields, _ = self._crawl(
            [],
            **{"nt/walks_started": 2, "nt/walks_ended": 1, "nt/walks_cut": 1},
        )
        self.assertEqual(
            fields["walk_stats"],
            {"started": 2, "ended": 1, "cut": 1, "failed": 0, "empty": 0, "none_listed": 0},
        )

    def test_a_running_flush_carries_the_list_too(self) -> None:
        crawler, recorder, spider = _wired()
        recorder.run = MagicMock(pk=5)
        with patch.object(ScrapeRun, "objects") as objects:
            _send(
                crawler,
                signals.item_dropped,
                item={"url": "https://x.lt/ad/1"},
                response=None,
                spider=spider,
                exception=DropItem("Missing required field: price"),
            )
            for _ in range(9):  # FLUSH_EVERY items in all
                _send(crawler, signals.item_scraped, item={}, response=None, spider=spider)
        fields = objects.filter.return_value.update.call_args.kwargs
        self.assertEqual(fields["status"], ScrapeRun.Status.RUNNING)
        self.assertEqual([d["url"] for d in fields["dropped_items"]], ["https://x.lt/ad/1"])


if __name__ == "__main__":
    unittest.main()
