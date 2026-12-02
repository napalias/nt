"""Oxylabs Web Scraper API as the transport of the sources in OXYLABS_SOURCES (aruodas only).

Optional: with OXYLABS_USERNAME or OXYLABS_PASSWORD empty, the middleware and the handler are
not configured and every spider fetches as before. When both are set, a listed spider's plain
GET requests go to the API instead of its own transport (Playwright for aruodas). The rest of
a request's meta stays on it, so when the API fails the request goes back to that transport,
and so does the rest of the crawl.
"""

import asyncio
import logging
import os
from collections.abc import Mapping
from urllib.parse import urlsplit

import requests
from scrapy.core.downloader.handlers.base import BaseDownloadHandler
from scrapy.crawler import Crawler
from scrapy.exceptions import NotConfigured, NotSupported
from scrapy.http import Request, TextResponse

API_URL = "https://realtime.oxylabs.io/v1/queries"
SMOKE_TEST_URL = "https://example.com/"
# A page behind a bot check can take Oxylabs minutes; its docs advise a 180 s client timeout.
PROVIDER_TIMEOUT_S = 180
API_TIMEOUT_S = (10, 170)  # connect, read
logger = logging.getLogger(__name__)


class OxylabsError(RuntimeError):
    """An error at the provider, independent of the target HTTP status."""


def api_credentials(environ: Mapping[str, str] = os.environ) -> tuple[str, str]:
    username = environ.get("OXYLABS_USERNAME", "").strip()
    password = environ.get("OXYLABS_PASSWORD", "").strip()
    if not username or not password:
        raise OxylabsError("Set OXYLABS_USERNAME and OXYLABS_PASSWORD for the Web Scraper API.")
    return username, password


def fetch_page(url: str, auth: tuple[str, str]) -> tuple[str, int, bytes]:
    try:
        reply = requests.post(
            API_URL,
            auth=auth,
            json={"source": "universal", "url": url},
            timeout=API_TIMEOUT_S,
            allow_redirects=False,
        )
    except (requests.RequestException, UnicodeError) as exc:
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
    try:
        return final_url, status, content.encode("utf-8")
    except UnicodeError:
        raise OxylabsError("Oxylabs API returned invalid page text.") from None


class OxylabsRoutingMiddleware:
    def __init__(self) -> None:
        self.use_oxylabs = True

    @classmethod
    def from_crawler(cls, crawler: Crawler) -> "OxylabsRoutingMiddleware":
        if crawler.spidercls.name not in crawler.settings.getlist("OXYLABS_SOURCES"):
            raise NotConfigured
        try:
            api_credentials()
        except OxylabsError:
            raise NotConfigured("Oxylabs credentials are empty.") from None
        return cls()

    def process_request(self, request: Request) -> None:
        # Redirects and retries inherit meta. Re-evaluate eligibility for every request.
        if request.meta.get("download_handler") == "oxylabs":
            request.meta.pop("download_handler")
        if not self.use_oxylabs:
            return

        url = urlsplit(request.url)
        if (
            request.method == "GET"
            and not request.body
            and url.scheme in {"http", "https"}
            and url.username is None
            and not request.meta.get("body_file")
            and "download_handler" not in request.meta
            and b"Authorization" not in request.headers
            and b"Cookie" not in request.headers
        ):
            # Playwright meta stays on the request: the named handler wins over the scheme's,
            # and once the handler is popped (the fallback) it is a browser request again.
            request.meta["download_handler"] = "oxylabs"

    def process_exception(self, request: Request, exception: Exception) -> Request | None:
        if request.meta.get("download_handler") != "oxylabs" or not isinstance(
            exception, (OxylabsError, NotSupported)
        ):
            return None

        self.disable(exception)
        # Re-enter the scheduler so the fallback follows the source's normal pacing.
        fallback = request.replace(dont_filter=True)
        fallback.meta.pop("download_handler")
        return fallback

    def disable(self, reason: Exception) -> None:
        if self.use_oxylabs:
            self.use_oxylabs = False
            logger.warning("Using the default downloader for this crawl. %s", reason)


class OxylabsDownloadHandler(BaseDownloadHandler):
    def __init__(self, crawler: Crawler) -> None:
        super().__init__(crawler)
        try:
            self.auth = api_credentials()
        except OxylabsError:
            # Oxylabs is optional: Scrapy skips a handler that is not configured, quietly.
            raise NotConfigured("Oxylabs credentials are empty.") from None

    async def download_request(self, request: Request) -> TextResponse:
        routing = self.crawler.get_downloader_middleware(OxylabsRoutingMiddleware)
        # A request can already be waiting in a download slot when a previous call fails.
        if routing is not None and not routing.use_oxylabs:
            raise OxylabsError("Oxylabs is disabled for this crawl.")

        try:
            async with asyncio.timeout(PROVIDER_TIMEOUT_S):
                url, status, body = await asyncio.to_thread(fetch_page, request.url, self.auth)
            return TextResponse(url=url, status=status, body=body, encoding="utf-8")
        except (OxylabsError, TimeoutError, ValueError) as exc:
            if isinstance(exc, TimeoutError):
                failure = OxylabsError("Oxylabs API request timed out.")
            elif isinstance(exc, ValueError):
                failure = OxylabsError("Oxylabs API returned an invalid response URL.")
            else:
                failure = exc
            if routing is not None:
                routing.disable(failure)
            raise failure from None


if __name__ == "__main__":
    try:
        _, status, body = fetch_page(SMOKE_TEST_URL, api_credentials())
        if status != 200 or b"Example Domain" not in body:
            raise OxylabsError(f"Unexpected response from the sample page (HTTP {status}).")
    except OxylabsError as exc:
        raise SystemExit(str(exc)) from None
    print(f"Oxylabs returned the example.com page (HTTP {status}).")
