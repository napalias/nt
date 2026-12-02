# Scrapy settings for realestate_spiders project
#
# For simplicity, this file contains only settings considered important or
# commonly used. You can find more settings consulting the documentation:
#
#     https://docs.scrapy.org/en/latest/topics/settings.html

import os
from collections.abc import Mapping

BOT_NAME = "realestate_spiders"

SPIDER_MODULES = ["realestate_spiders.spiders"]
NEWSPIDER_MODULE = "realestate_spiders.spiders"

# robots.txt is not read (owner's decision, 2 Dec 2026). The pace below still holds.
ROBOTSTXT_OBEY = False
DOWNLOAD_DELAY = 3
# The delay is a minimum, so it is fixed: Scrapy's default would wait anywhere between half
# and one and a half times DOWNLOAD_DELAY (1.5 s on a 3 s source).
RANDOMIZE_DOWNLOAD_DELAY = False
CONCURRENT_REQUESTS_PER_DOMAIN = 1
CONCURRENT_REQUESTS = 4

# Logging
LOG_LEVEL = "INFO"

# HTTP cache — OFF by default: a cached index page or 403 would replay stale results into
# scheduled scans and corrupt "new items" counts. Opt in for dev iteration: SCRAPY_HTTPCACHE=1
HTTPCACHE_ENABLED = os.environ.get("SCRAPY_HTTPCACHE") == "1"
HTTPCACHE_DIR = "httpcache"
HTTPCACHE_EXPIRATION_SECS = 86400  # 24 hours

# Request fingerprinting
REQUEST_FINGERPRINTER_IMPLEMENTATION = "2.7"

# Async reactor for scrapy-playwright compatibility
TWISTED_REACTOR = "twisted.internet.asyncioreactor.AsyncioSelectorReactor"

# Export encoding
FEED_EXPORT_ENCODING = "utf-8"

# Realistic browser User-Agent
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)

# ---------------------------------------------------------------------------
# scrapy-playwright download handlers
# ---------------------------------------------------------------------------
DOWNLOAD_HANDLERS = {
    "http": "scrapy_playwright.handler.ScrapyPlaywrightDownloadHandler",
    "https": "scrapy_playwright.handler.ScrapyPlaywrightDownloadHandler",
}
DOWNLOAD_HANDLERS_BY_NAME = {
    "oxylabs": "realestate_spiders.oxylabs.OxylabsDownloadHandler",
}
# The only source fetched through Oxylabs, and only while OXYLABS_USERNAME and
# OXYLABS_PASSWORD are set (realestate_spiders/oxylabs.py); without them it fetches as before.
OXYLABS_SOURCES = ["aruodas"]

PLAYWRIGHT_BROWSER_TYPE = "chromium"


def browser_headed(environ: Mapping[str, str] = os.environ) -> bool:
    """BROWSER_HEADED=1 is set only in the live browser (docker-compose.yml `live_browser`):
    its crawls show on the virtual screen the owner watches on /activity. Everywhere else the
    browser stays headless. Only this changes: no flag, user agent or header is added."""
    return environ.get("BROWSER_HEADED") == "1"


BROWSER_HEADED = browser_headed()
PLAYWRIGHT_LAUNCH_OPTIONS = {"headless": not BROWSER_HEADED}

# ---------------------------------------------------------------------------
# Block detection: challenge/captcha/login pages (also HTTP 200 ones), 401/403/429 and
# robots-forbidden start URLs become nt/block/* stats, read into ScrapeRun by the recorder.
# 585: process_response runs from high to low order, so this sees decoded HTML (after
# HttpCompressionMiddleware, 590), a meta-refresh page before MetaRefreshMiddleware (580)
# follows it, and every 429 before RetryMiddleware (550) retries it.
# ---------------------------------------------------------------------------
DOWNLOADER_MIDDLEWARES = {
    # Select the handler after cookie processing, just before the download.
    "realestate_spiders.oxylabs.OxylabsRoutingMiddleware": 850,
    "realestate_spiders.middlewares.BlockDetectionMiddleware": 585,
    # Retries with exponential backoff in place of Scrapy's immediate ones (same slot, 550).
    "scrapy.downloadermiddlewares.retry.RetryMiddleware": None,
    "realestate_spiders.retry.BackoffRetryMiddleware": 550,
    # Before DownloadTimeoutMiddleware (350), which only fills in a missing timeout.
    "realestate_spiders.retry.FetchModeTimeoutMiddleware": 340,
}

# ---------------------------------------------------------------------------
# Timeouts and retries (realestate_spiders/retry.py). Politeness above is unchanged: the
# retry waits are on top of DOWNLOAD_DELAY and never shorter than it.
# ---------------------------------------------------------------------------
# Per fetch mode: plain Scrapy HTTP, curl_cffi (browser TLS fingerprint), Playwright. The
# global DOWNLOAD_TIMEOUT is the fallback for anything the middleware does not set.
DOWNLOAD_TIMEOUT = 30
NT_DOWNLOAD_TIMEOUTS_S = {"plain": 30, "curl_cffi": 45, "playwright": 90}
# Playwright's own page.goto timeout (ms); a spider's playwright_page_goto_kwargs still win.
PLAYWRIGHT_DEFAULT_NAVIGATION_TIMEOUT = 60_000
# Three retries: 5 s, 15 s, 45 s (+ up to 20% jitter). Only what can clear by waiting:
# network errors and timeouts (Scrapy's RETRY_EXCEPTIONS), 408, 5xx, 429. Never 401/403.
RETRY_TIMES = 3
RETRY_HTTP_CODES = [408, 429, 500, 502, 503, 504, 522, 524]
NT_RETRY_BASE_S = 5
NT_RETRY_FACTOR = 3
NT_RETRY_MAX_S = 120
NT_RETRY_JITTER = 0.2
# 429: 60 s, 180 s, 540 s, at least what Retry-After asks; a Retry-After over 10 min gives up
# (the run-level retry in apps/listings/tasks.py comes back much later). The site's slot delay
# goes up to at most 30 s for the rest of the crawl.
NT_RETRY_429_BASE_S = 60
NT_RETRY_429_MAX_S = 600
NT_RETRY_AFTER_MAX_S = 600
NT_RATE_LIMIT_SLOT_DELAY_MAX_S = 30

# ---------------------------------------------------------------------------
# Item pipelines — added as they are implemented
# ---------------------------------------------------------------------------
ITEM_PIPELINES: dict[str, int] = {
    # Listing pipelines (skip non-ListingItem automatically)
    # Scrub first: no contact data may reach validation, hashing, logs or the database.
    "realestate_spiders.pipelines.ScrubPipeline": 50,
    # Sold ads are switched off and dropped, reserved ones flagged, before anything is judged.
    "realestate_spiders.pipelines.AvailabilityPipeline": 55,
    # Jev's screens (house ad, new build) next: before validation, so a non-house ad is
    # dropped for what it is. A no-op while JEV_MODE=off.
    "realestate_spiders.pipelines.JevScreenPipeline": 60,
    "realestate_spiders.pipelines.ValidatePipeline": 100,
    "realestate_spiders.pipelines.NormalizePipeline": 200,
    "realestate_spiders.pipelines.GeocodePipeline": 300,
    "realestate_spiders.pipelines.DjangoWritePipeline": 400,
    # Permit pipelines (skip non-PermitItem automatically)
    "realestate_spiders.pipelines.PermitValidatePipeline": 500,
    "realestate_spiders.pipelines.PermitMatchPlotPipeline": 600,
    "realestate_spiders.pipelines.PermitMatchDeveloperPipeline": 700,
    "realestate_spiders.pipelines.PermitWritePipeline": 800,
}

# ---------------------------------------------------------------------------
# Browser sessions and the CAPTCHA handler (T9, docs/BROWSER_SESSIONS.md)
# ---------------------------------------------------------------------------
# What a crawl does at a CAPTCHA, bot check or login wall (realestate_spiders/captcha.py):
# "human" opens a needs-attention item and stops the crawl; "noop" only records it.
CAPTCHA_HANDLER = os.environ.get("CAPTCHA_HANDLER", "human")
# Sources that scan through their persistent browser profile (realestate_spiders/
# browser_session.py). The spider must also mix in BrowserSessionSpider. Unset: aruodas, as
# in the backend's settings (base.py); set it empty for none.
BROWSER_SESSION_SOURCES = [
    s.strip()
    for s in os.environ.get("BROWSER_SESSION_SOURCES", "aruodas").split(",")
    if s.strip()
]
BROWSER_PROFILES_DIR = os.environ.get("BROWSER_PROFILES_DIR", "/profiles")
# Pacing on top of the source's delay (its floor), and hard page caps.
BROWSER_SESSION_EXTRA_WAIT_MIN_S = float(os.environ.get("BROWSER_SESSION_EXTRA_WAIT_MIN_S", "2"))
BROWSER_SESSION_EXTRA_WAIT_MAX_S = float(os.environ.get("BROWSER_SESSION_EXTRA_WAIT_MAX_S", "8"))
BROWSER_SESSION_MAX_PAGES = int(os.environ.get("BROWSER_SESSION_MAX_PAGES", "30"))
BROWSER_SESSION_MAX_PAGES_PER_DAY = int(os.environ.get("BROWSER_SESSION_MAX_PAGES_PER_DAY", "60"))
# How long a scan may hold the profile lock before the session browser may take it over.
BROWSER_SESSION_SCAN_HOLD_S = 7200
# A session crawl's persistent context: headed in the live browser, like every other crawl.
BROWSER_SESSION_HEADLESS = not BROWSER_HEADED

# Record each run (pages, found, new, updated, dropped) for the frontend /scans page.
EXTENSIONS = {
    "realestate_spiders.extensions.ScrapeRunRecorder": 500,
}
