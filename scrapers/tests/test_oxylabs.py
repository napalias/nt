import unittest
from unittest.mock import Mock, patch

from scrapy import Request
from scrapy.crawler import Crawler
from scrapy.exceptions import NotConfigured
from scrapy.utils.test import get_crawler

from realestate_spiders.oxylabs import (
    API_URL,
    SMOKE_TEST_URL,
    OxylabsDownloadHandler,
    OxylabsError,
    OxylabsRoutingMiddleware,
)
from realestate_spiders.spiders.listings.domoplius import DomopliusSpider


class OxylabsRoutingTest(unittest.TestCase):
    def test_source_must_opt_in_and_obey_robots(self):
        for settings in ({}, {"OXYLABS_SOURCES": ["domoplius"], "ROBOTSTXT_OBEY": False}):
            with self.subTest(settings=settings), self.assertRaises(NotConfigured):
                OxylabsRoutingMiddleware.from_crawler(Crawler(DomopliusSpider, settings))

        crawler = Crawler(
            DomopliusSpider, {"OXYLABS_SOURCES": ["domoplius"], "ROBOTSTXT_OBEY": True}
        )
        with (
            patch.dict("os.environ", {}, clear=True),
            self.assertRaisesRegex(OxylabsError, "OXYLABS_USERNAME"),
        ):
            OxylabsRoutingMiddleware.from_crawler(crawler)

    def test_routes_only_public_gets(self):
        middleware = OxylabsRoutingMiddleware()
        request = Request(SMOKE_TEST_URL)
        self.assertIsNone(middleware.process_request(request))
        self.assertEqual(request.meta["download_handler"], "oxylabs")

        for excluded in (
            request.replace(url="https://example.com/robots.txt"),
            request.replace(method="POST"),
            request.replace(headers={"Cookie": "session=sample"}),
            request.replace(headers={"Authorization": "Bearer sample"}),
            request.replace(meta={"playwright": True}),
            request.replace(meta={"dont_obey_robotstxt": True}),
            request.replace(meta={"body_file": True}),
        ):
            middleware.process_request(excluded)
            self.assertNotIn("download_handler", excluded.meta)


class OxylabsDownloadTest(unittest.IsolatedAsyncioTestCase):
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
            handler = OxylabsDownloadHandler(get_crawler())
            response = await handler.download_request(Request(SMOKE_TEST_URL))

        post.assert_called_once_with(
            API_URL,
            auth=("user", "secret"),
            json={"source": "universal", "url": SMOKE_TEST_URL},
            timeout=(10, 90),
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
            handler = OxylabsDownloadHandler(get_crawler())
            await handler.download_request(Request(SMOKE_TEST_URL))
