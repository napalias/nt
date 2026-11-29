"""Opt-in transport for public listing requests through Oxylabs Web Scraper API."""

import asyncio
import os
from urllib.parse import urlsplit

import requests
from scrapy.core.downloader.handlers.base import BaseDownloadHandler
from scrapy.crawler import Crawler
from scrapy.exceptions import NotConfigured
from scrapy.http import Request, TextResponse

API_URL = "https://realtime.oxylabs.io/v1/queries"
SMOKE_TEST_URL = "https://example.com/"


class OxylabsError(RuntimeError):
    """An error at the provider, independent of the target HTTP status."""


def api_credentials() -> tuple[str, str]:
    username = os.environ.get("OXYLABS_USERNAME")
    password = os.environ.get("OXYLABS_PASSWORD")
    if not username or not password:
        raise OxylabsError("Set OXYLABS_USERNAME and OXYLABS_PASSWORD for the Web Scraper API.")
    return username, password


def fetch_page(url: str, auth: tuple[str, str]) -> tuple[str, int, bytes]:
    try:
        reply = requests.post(
            API_URL,
            auth=auth,
            json={"source": "universal", "url": url},
            timeout=(10, 90),
            allow_redirects=False,
        )
    except requests.RequestException as exc:
        raise OxylabsError(f"Oxylabs API request failed ({type(exc).__name__}).") from None

    if reply.status_code != 200:
        raise OxylabsError(f"Oxylabs API returned HTTP {reply.status_code}.")

    try:
        result = reply.json()["results"][0]
        status, final_url, content = result["status_code"], result["url"], result["content"]
    except (ValueError, TypeError, KeyError, IndexError):
        raise OxylabsError("Oxylabs API response is missing the page result.") from None

    if (
        type(status) is not int
        or not 100 <= status <= 599
        or not isinstance(final_url, str)
        or not final_url.startswith(("http://", "https://"))
        or not isinstance(content, str)
    ):
        raise OxylabsError("Oxylabs API returned an invalid page result.")
    return final_url, status, content.encode("utf-8")


class OxylabsRoutingMiddleware:
    @classmethod
    def from_crawler(cls, crawler: Crawler) -> "OxylabsRoutingMiddleware":
        if crawler.spidercls.name not in crawler.settings.getlist(
            "OXYLABS_SOURCES"
        ) or not crawler.settings.getbool("ROBOTSTXT_OBEY"):
            raise NotConfigured
        from realestate_spiders.spiders.listings.base import ListingSpider

        if not issubclass(crawler.spidercls, ListingSpider):
            raise NotConfigured
        api_credentials()
        return cls()

    def process_request(self, request: Request) -> None:
        # Redirects and retries inherit meta. Re-evaluate eligibility for every request.
        if request.meta.get("download_handler") == "oxylabs":
            request.meta.pop("download_handler")

        url = urlsplit(request.url)
        if (
            request.method == "GET"
            and not request.body
            and url.scheme in {"http", "https"}
            and url.username is None
            and url.path != "/robots.txt"
            and not request.meta.get("dont_obey_robotstxt")
            and not request.meta.get("playwright")
            and not request.meta.get("body_file")
            and "download_handler" not in request.meta
            and b"Authorization" not in request.headers
            and b"Cookie" not in request.headers
        ):
            request.meta["download_handler"] = "oxylabs"


class OxylabsDownloadHandler(BaseDownloadHandler):
    def __init__(self, crawler: Crawler) -> None:
        super().__init__(crawler)
        self.auth = api_credentials()

    async def download_request(self, request: Request) -> TextResponse:
        url, status, body = await asyncio.to_thread(fetch_page, request.url, self.auth)
        return TextResponse(url=url, status=status, body=body, encoding="utf-8")


if __name__ == "__main__":
    try:
        _, status, body = fetch_page(SMOKE_TEST_URL, api_credentials())
        if status != 200 or b"Example Domain" not in body:
            raise OxylabsError(f"Unexpected response from the sample page (HTTP {status}).")
    except OxylabsError as exc:
        raise SystemExit(str(exc)) from None
    print(f"Oxylabs returned the example.com page (HTTP {status}).")
