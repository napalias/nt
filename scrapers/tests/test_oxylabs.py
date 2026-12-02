import asyncio
import unittest
from unittest.mock import Mock, patch

from scrapy import Request
from scrapy.crawler import Crawler
from scrapy.exceptions import NotConfigured
from scrapy.utils.project import get_project_settings
from scrapy.utils.test import get_crawler

from realestate_spiders.oxylabs import (
    API_TIMEOUT_S,
    API_URL,
    SMOKE_TEST_URL,
    OxylabsDownloadHandler,
    OxylabsError,
    OxylabsRoutingMiddleware,
)
from realestate_spiders.spiders.listings.aruodas import AruodasSpider
from realestate_spiders.spiders.listings.domoplius import DomopliusSpider

CREDENTIALS = {"OXYLABS_USERNAME": "user", "OXYLABS_PASSWORD": "secret"}


class OxylabsRoutingTest(unittest.TestCase):
    def test_only_aruodas_uses_oxylabs_and_only_with_credentials(self):
        settings = get_project_settings()
        self.assertEqual(settings.getlist("OXYLABS_SOURCES"), ["aruodas"])

        with patch.dict("os.environ", CREDENTIALS):
            self.assertIsInstance(
                OxylabsRoutingMiddleware.from_crawler(Crawler(AruodasSpider, settings)),
                OxylabsRoutingMiddleware,
            )
            with self.assertRaises(NotConfigured):
                OxylabsRoutingMiddleware.from_crawler(Crawler(DomopliusSpider, settings))

        for environ in ({}, {"OXYLABS_USERNAME": "user", "OXYLABS_PASSWORD": ""}):
            with (
                self.subTest(environ=environ),
                patch.dict("os.environ", environ, clear=True),
                self.assertRaises(NotConfigured),
            ):
                OxylabsRoutingMiddleware.from_crawler(Crawler(AruodasSpider, settings))

    def test_routes_gets_and_browser_requests(self):
        middleware = OxylabsRoutingMiddleware()
        request = Request(SMOKE_TEST_URL)
        self.assertIsNone(middleware.process_request(request))
        self.assertEqual(request.meta["download_handler"], "oxylabs")

        browser = request.replace(meta={"playwright": True})
        middleware.process_request(browser)
        self.assertEqual(browser.meta["download_handler"], "oxylabs")

        for excluded in (
            request.replace(method="POST"),
            request.replace(headers={"Cookie": "session=sample"}),
            request.replace(headers={"Authorization": "Bearer sample"}),
            request.replace(meta={"body_file": True}),
        ):
            middleware.process_request(excluded)
            self.assertNotIn("download_handler", excluded.meta)

    def test_fallback_is_a_browser_request_again(self):
        middleware = OxylabsRoutingMiddleware()
        browser_meta = {"playwright": True, "playwright_context": "default"}
        request = Request(SMOKE_TEST_URL, meta=dict(browser_meta))
        middleware.process_request(request)
        with self.assertLogs("realestate_spiders.oxylabs", level="WARNING"):
            fallback = middleware.process_exception(request, OxylabsError("HTTP 401."))
        self.assertEqual(fallback.meta, browser_meta)

    def test_api_failure_requeues_request_once_and_disables_routing_for_this_crawl(self):
        middleware = OxylabsRoutingMiddleware()
        request = Request(SMOKE_TEST_URL, meta={"retry_times": 1})
        middleware.process_request(request)
        failure = OxylabsError("Oxylabs API returned HTTP 401.")

        with self.assertLogs("realestate_spiders.oxylabs", level="WARNING"):
            fallback = middleware.process_exception(request, failure)
        self.assertTrue(fallback.dont_filter)
        self.assertEqual(fallback.url, request.url)
        self.assertEqual(fallback.meta, {"retry_times": 1})

        middleware.process_request(fallback)
        self.assertNotIn("download_handler", fallback.meta)
        self.assertIsNone(middleware.process_exception(fallback, failure))

        next_request = Request(SMOKE_TEST_URL + "next")
        middleware.process_request(next_request)
        self.assertNotIn("download_handler", next_request.meta)
        OxylabsRoutingMiddleware().process_request(next_request)
        self.assertEqual(next_request.meta["download_handler"], "oxylabs")


class OxylabsDownloadTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.crawler = get_crawler()
        self.routing = OxylabsRoutingMiddleware()
        self.enterContext(
            patch.object(self.crawler, "get_downloader_middleware", return_value=self.routing)
        )

    async def test_returns_target_status_and_utf8_content_to_scrapy(self):
        reply = Mock(status_code=200)
        reply.json.return_value = {
            "results": [
                {
                    "status_code": 403,
                    "url": SMOKE_TEST_URL + "challenge",
                    "content": "<html><h1>Patikrinkite naršyklę</h1></html>",
                }
            ]
        }
        with (
            patch("realestate_spiders.oxylabs.api_credentials", return_value=("user", "secret")),
            patch("realestate_spiders.oxylabs.requests.post", return_value=reply) as post,
        ):
            handler = OxylabsDownloadHandler(self.crawler)
            response = await handler.download_request(Request(SMOKE_TEST_URL))

        post.assert_called_once_with(
            API_URL,
            auth=("user", "secret"),
            json={"source": "universal", "url": SMOKE_TEST_URL},
            timeout=API_TIMEOUT_S,
            allow_redirects=False,
        )
        self.assertEqual(response.status, 403)
        self.assertEqual(response.url, SMOKE_TEST_URL + "challenge")
        self.assertEqual(response.css("h1::text").get(), "Patikrinkite naršyklę")

    async def test_provider_auth_failure_is_a_download_error(self):
        with (
            patch("realestate_spiders.oxylabs.api_credentials", return_value=("user", "secret")),
            patch("realestate_spiders.oxylabs.requests.post", return_value=Mock(status_code=401)),
            self.assertRaisesRegex(OxylabsError, "Oxylabs API returned HTTP 401"),
        ):
            handler = OxylabsDownloadHandler(self.crawler)
            await handler.download_request(Request(SMOKE_TEST_URL))
        self.assertFalse(self.routing.use_oxylabs)

    async def test_provider_deadline_becomes_a_fallback_error(self):
        async def wait_forever(*_):
            await asyncio.Event().wait()

        with (
            patch("realestate_spiders.oxylabs.api_credentials", return_value=("user", "secret")),
            patch("realestate_spiders.oxylabs.PROVIDER_TIMEOUT_S", 0.01),
            patch("realestate_spiders.oxylabs.asyncio.to_thread", side_effect=wait_forever),
            self.assertRaisesRegex(OxylabsError, "timed out"),
        ):
            handler = OxylabsDownloadHandler(self.crawler)
            await handler.download_request(Request(SMOKE_TEST_URL))
        self.assertFalse(self.routing.use_oxylabs)

    async def test_queued_requests_skip_the_api_after_failure(self):
        self.routing.use_oxylabs = False
        with (
            patch("realestate_spiders.oxylabs.api_credentials", return_value=("user", "secret")),
            patch("realestate_spiders.oxylabs.requests.post") as post,
            self.assertRaisesRegex(OxylabsError, "disabled for this crawl"),
        ):
            handler = OxylabsDownloadHandler(self.crawler)
            await handler.download_request(Request(SMOKE_TEST_URL))
        post.assert_not_called()

    def test_handler_without_credentials_is_quietly_not_configured(self):
        # Scrapy skips a NotConfigured handler without logging an error (a crawl with the
        # credentials empty used to log a traceback at start).
        with patch.dict("os.environ", {}, clear=True), self.assertRaises(NotConfigured):
            OxylabsDownloadHandler(self.crawler)
