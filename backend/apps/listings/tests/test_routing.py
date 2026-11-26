"""Which queue each scan goes to (apps/listings/routing.py): browser sources to `browser`
(the live browser, headed), the rest to `scraping`, by every path a scan is queued."""

from datetime import timedelta
from unittest.mock import patch

import pytest
from django.utils import timezone
from model_bakery import baker

from apps.listings import attention
from apps.listings.models import AttentionItem, ScrapeRun
from apps.listings.routing import (
    BROWSER_QUEUE,
    SCRAPING_QUEUE,
    queue_for_source,
    route_task,
    scans_in_browser,
)
from apps.listings.sources import RUN_SPIDER_TASK, SOURCES, FetchMode
from apps.listings.tasks import _queue_retry, catch_up_missed_scans, run_spider
from config.celery import SCAN_ENTRIES
from config.celery import app as celery_app

OPEN_TASK = "apps.listings.tasks.open_live_browser"


def _queue(name: str, args=(), kwargs=None) -> str:
    """The queue Celery's own router picks, as it does on every publish."""
    return celery_app.amqp.router.route({}, name, args, kwargs or {})["queue"].name


class TestQueueForSource:
    @pytest.mark.parametrize("spider", ["infostatyba", "tpdris", "aruodas"])
    def test_playwright_sources_scan_in_the_browser(self, spider):
        assert queue_for_source(spider) == BROWSER_QUEUE

    @pytest.mark.parametrize("spider", ["domoplius", "realu", "skelbiu", "alio"])
    def test_plain_and_curl_cffi_sources_go_to_the_scraper(self, spider):
        assert queue_for_source(spider) == SCRAPING_QUEUE

    def test_a_session_source_scans_in_the_browser_whatever_its_fetch_mode(self, settings):
        settings.BROWSER_SESSION_SOURCES = ["skelbiu"]
        assert queue_for_source("skelbiu") == BROWSER_QUEUE
        assert queue_for_source("alio") == SCRAPING_QUEUE

    def test_unknown_name_goes_to_the_scraper_which_refuses_it(self):
        assert queue_for_source("no-such-site") == SCRAPING_QUEUE
        assert scans_in_browser("no-such-site") is False

    def test_every_registry_source_has_a_queue(self):
        for source in SOURCES:
            expected = (
                BROWSER_QUEUE if source.fetch_mode == FetchMode.PLAYWRIGHT else SCRAPING_QUEUE
            )
            assert queue_for_source(source.spider) == expected, source.spider


class TestRouter:
    def test_run_spider_by_its_first_argument(self):
        assert _queue(RUN_SPIDER_TASK, ["infostatyba"]) == BROWSER_QUEUE
        assert _queue(RUN_SPIDER_TASK, ["domoplius"]) == SCRAPING_QUEUE

    def test_run_spider_by_keyword(self):
        assert _queue(RUN_SPIDER_TASK, (), {"name": "tpdris"}) == BROWSER_QUEUE

    def test_run_spider_without_arguments_stays_on_scraping(self):
        assert _queue(RUN_SPIDER_TASK) == SCRAPING_QUEUE

    def test_open_live_browser_goes_to_the_browser(self):
        assert _queue(OPEN_TASK, [7]) == BROWSER_QUEUE

    def test_other_tasks_stay_on_the_default_queue(self):
        assert route_task("apps.classifier.tasks.classify_new_listings") is None
        assert _queue("apps.listings.tasks.notify_scrape_problems") == "celery"


@pytest.mark.django_db
class TestEveryEnqueuePath:
    """Each place that queues run_spider passes the source first, so the router sees it."""

    def test_beat_entries(self):
        for name, entry in SCAN_ENTRIES.items():
            spider = entry["args"][0]
            assert _queue(entry["task"], entry["args"], entry["kwargs"]) == queue_for_source(
                spider
            ), name

    def test_catch_up_runs(self):
        with patch.object(run_spider, "apply_async") as apply_async:
            catch_up_missed_scans()
        assert apply_async.call_args_list, "nothing was due: the test needs missed scans"
        for call in apply_async.call_args_list:
            args, kwargs = call.kwargs["args"], call.kwargs["kwargs"]
            assert _queue(RUN_SPIDER_TASK, args, kwargs) == queue_for_source(args[0])
        queued = {call.kwargs["args"][0] for call in apply_async.call_args_list}
        assert "infostatyba" in queued  # a browser source among them

    def test_automatic_retry(self):
        run = baker.make(
            ScrapeRun,
            spider="infostatyba",
            status=ScrapeRun.Status.FAILED,
            started_at=timezone.now(),
        )
        with patch.object(run_spider, "apply_async") as apply_async:
            _queue_retry(run, timedelta(minutes=10))
        call = apply_async.call_args
        assert _queue(RUN_SPIDER_TASK, call.kwargs["args"], call.kwargs["kwargs"]) == BROWSER_QUEUE

    def test_resume_after_attention(self, settings):
        settings.BROWSER_SESSION_SOURCES = ["aruodas"]
        item = baker.make(AttentionItem, spider="aruodas", kind="captcha")
        with patch("apps.listings.tasks.resume_after_attention.delay"):
            attention.resolve(item)
        with patch.object(run_spider, "apply_async") as apply_async:
            attention.resume(item.pk)
        args, kwargs = apply_async.call_args.args
        assert _queue(RUN_SPIDER_TASK, args, kwargs) == BROWSER_QUEUE

    def test_hand_queued_run_with_page_limit(self):
        # `pnpm scrape infostatyba 2` queues run_spider("infostatyba", max_pages=2).
        with patch.object(run_spider, "apply_async") as apply_async:
            run_spider.delay("infostatyba", max_pages=2)
        args, kwargs = apply_async.call_args.args
        assert kwargs == {"max_pages": 2}
        assert _queue(RUN_SPIDER_TASK, args, kwargs) == BROWSER_QUEUE
