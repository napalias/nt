"""Aruodas.lt spider — Lithuania's largest real estate portal.

Index pages are read by `ad_links` (the hrefs, not the row markup); an index page with no ad
links is saved to scrapers/recon/out/aruodas-empty-index-<time>.html (gitignored) for reading.

Usage:
    scrapy crawl aruodas                           # the registry's start URL and page cap
    scrapy crawl aruodas -a max_pages=1            # explicit args win over the registry

The start URL, `max_pages` and `property_type` come from the registry entry
(apps/listings/sources.py): Kretinga houses only, at most 3 index pages (#15). Later pages
are `<start URL>puslapis/N/`.

Fetched through the Oxylabs Web Scraper API (realestate_spiders/oxylabs.py, OXYLABS_SOURCES)
while OXYLABS_USERNAME and OXYLABS_PASSWORD are set; the registry schedules it only then.
Without them, or when the API fails mid-crawl, its requests go through Playwright as below,
where aruodas answers with a PerimeterX / HUMAN challenge (not Cloudflare). robots.txt is not
read (project setting).

It can scan through a persistent browser profile (BrowserSessionSpider, see
docs/BROWSER_SESSIONS.md) once the owner adds it to BROWSER_SESSION_SOURCES. Research
(scrapers/recon/ACCESS_OPTIONS.md): a solved PerimeterX session cookie lives about 5.5
minutes and is tied to the browser's user agent, so a solve only helps while the solved
browser itself does the fetching, soon after the solve.

No evasion: no user-agent rotation, no flag that hides automation, the browser's own
headers. Requests go through scrapy-playwright (Chromium) with networkidle waits, 5 s apart.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

import scrapy
from apps.listings.sources import get_source
from scrapy.http import HtmlResponse

from realestate_spiders.browser_session import BrowserSessionSpider
from realestate_spiders.items import ListingItem
from realestate_spiders.spiders.listings.fields import plot_ares
from realestate_spiders.spiders.listings.text import clean_lines

PROPERTY_TYPE_MAP: dict[str, str] = {
    "namai": "house",
    "butai": "flat",
}

BUILDING_TYPE_MAP: dict[str, str] = {
    "mūrinis": "brick",
    "blokinis": "block",
    "medinis": "wooden",
    "monolitinis": "monolithic",
    "rąstinis": "log",
    "karkasinis": "frame",
    "kita": "other",
}


# An ad page: one path segment ending in "-<kind>-<id>/" ("/namai-kretingoje-...-2-1234567/"),
# or the bare "/2-1234567/". Search, region and paging paths ("/namai/kretingoje/puslapis/2/")
# have more than one segment and never match.
AD_PATH = re.compile(r"^/(?:[a-z0-9-]+-)?\d-\d{5,}/?$")
AD_HOSTS = frozenset({"aruodas.lt", "www.aruodas.lt"})
# Where an index page with no ad links is kept (gitignored; ./scrapers is /app in the
# containers), so a changed layout or an unrecognised wall can be read instead of guessed.
EMPTY_INDEX_DIR = Path(__file__).resolve().parents[3] / "recon" / "out"


def ad_links(response: HtmlResponse) -> list[str]:
    """Every ad link on an index page, absolute, in page order, once each.

    Read from the hrefs alone, not from the result rows' markup: aruodas has moved its rows
    from a table (`tr.list-row`) to `div.list-row-v2`, and the old fallback pattern needed a
    "/" right before "-<kind>-<id>", which no ad URL has, so a changed layout found nothing."""
    links: list[str] = []
    for href in response.css("a::attr(href)").getall():
        parts = urlsplit(response.urljoin(href.strip()))
        if parts.scheme in {"http", "https"} and parts.hostname in AD_HOSTS:
            if AD_PATH.match(parts.path):
                links.append(f"https://www.aruodas.lt{parts.path.rstrip('/')}/")
    return list(dict.fromkeys(links))


def save_empty_index(response: HtmlResponse, directory: Path = EMPTY_INDEX_DIR) -> Path | None:
    """Keep the HTML of an index page that gave no ad links (one small file each time)."""
    try:
        directory.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
        path = directory / f"aruodas-empty-index-{stamp}.html"
        path.write_bytes(response.body)
        return path
    except OSError:
        return None


# A copy of the pages a crawl already fetched (never an extra request), to write the parser
# against the real markup: index pages and the first few ads of each crawl, one file per page
# (a later crawl overwrites the same ad's file). Gitignored, like EMPTY_INDEX_DIR.
SAMPLE_DIR = EMPTY_INDEX_DIR / "aruodas-pages"
SAMPLE_DETAILS = 5


def save_sample(response: HtmlResponse, name: str, directory: Path = SAMPLE_DIR) -> Path | None:
    """Keep the HTML of one fetched page as `<name>.html`."""
    try:
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"{re.sub(r'[^a-z0-9-]+', '-', name.lower())}.html"
        path.write_bytes(response.body)
        return path
    except OSError:
        return None


class AruodasSpider(BrowserSessionSpider, scrapy.Spider):
    """Crawls aruodas.lt house and flat listings for sale, in a real browser (Playwright)."""

    name = "aruodas"
    allowed_domains = ["aruodas.lt", "www.aruodas.lt"]

    custom_settings: dict = {
        "DOWNLOAD_DELAY": 5,
        "CONCURRENT_REQUESTS_PER_DOMAIN": 1,
        "PLAYWRIGHT_BROWSER_TYPE": "chromium",
        # PLAYWRIGHT_LAUNCH_OPTIONS is the project's: headless, headed in the live browser.
        # The browser's own user agent and headers, not Scrapy's.
        "PLAYWRIGHT_PROCESS_REQUEST_HEADERS": None,
        "PLAYWRIGHT_CONTEXTS": {
            "default": {
                "locale": "lt-LT",
                "timezone_id": "Europe/Vilnius",
                "viewport": {"width": 1920, "height": 1080},
            },
        },
    }

    def __init__(self, target: str | None = None, **kwargs):
        source = get_source(self.name)
        chosen = source.target(target or None)
        args = {**source.crawl_args(chosen, {}), **kwargs}  # explicit -a args win
        super().__init__(**args)
        self.start_url: str = chosen.start_urls[0]
        self.max_pages = int(getattr(self, "max_pages", 0) or 0)
        self.property_type: str = getattr(self, "property_type", "namai")
        self.current_page = 1
        self.samples_saved = 0

    def page_url(self, page: int) -> str:
        """Index page `page` of the registry's start URL: aruodas pages are `.../puslapis/N/`."""
        if page <= 1:
            return self.start_url
        return self.start_url.rstrip("/") + f"/puslapis/{page}/"

    def _playwright_meta(self) -> dict:
        """Common meta dict for all playwright requests."""
        return {
            "playwright": True,
            "playwright_include_page": False,
            "playwright_context": "default",
            "playwright_page_goto_kwargs": {
                "wait_until": "networkidle",
                "timeout": 60_000,
            },
        }

    async def start(self):  # Scrapy >=2.13 entry point; start_requests() is no longer called
        if self.property_type not in PROPERTY_TYPE_MAP:
            self.logger.error(
                "Unknown property_type=%s. Valid: %s",
                self.property_type,
                ", ".join(PROPERTY_TYPE_MAP),
            )
            return

        yield scrapy.Request(
            self.page_url(1),
            callback=self.parse_index,
            meta=self._playwright_meta(),
            dont_filter=True,
        )

    # ------------------------------------------------------------------
    # Index page
    # ------------------------------------------------------------------

    def parse_index(self, response: HtmlResponse):
        """Extract listing links from the search results page."""
        save_sample(response, f"index-page-{self.current_page}")
        listing_links = ad_links(response)

        self.logger.info(
            "Page %d: found %d listing links",
            self.current_page,
            len(listing_links),
        )

        if not listing_links:
            self.logger.info("No listings found on page %d, stopping", self.current_page)
            saved = save_empty_index(response)
            if saved:
                self.logger.warning(
                    "Index page with no ad links (title %r) saved to %s",
                    response.css("title::text").get("").strip()[:120],
                    saved,
                )
            return

        for url in listing_links:
            yield scrapy.Request(
                url,
                callback=self.parse_detail,
                meta=self._playwright_meta(),
            )

        # Next page
        self.current_page += 1
        if self.max_pages and self.current_page > self.max_pages:
            self.logger.info("Reached max_pages=%d, stopping", self.max_pages)
            return

        yield scrapy.Request(
            self.page_url(self.current_page),
            callback=self.parse_index,
            meta=self._playwright_meta(),
            dont_filter=True,
        )

    # ------------------------------------------------------------------
    # Detail page
    # ------------------------------------------------------------------

    def parse_detail(self, response: HtmlResponse):
        """Parse a single listing detail page and yield a ListingItem."""
        if self.samples_saved < SAMPLE_DETAILS:
            self.samples_saved += 1
            save_sample(response, "ad-" + (self._extract_source_id(response.url) or "x"))
        # --- Title ---
        title = response.css("h1.obj-header-text::text").get("").strip()
        if not title:
            title = response.css("h1::text").get("").strip()

        # --- Price ---
        price_text = self._extract_price(response)

        # --- Parameters table ---
        # Aruodas uses a dt/dd structure inside .obj-details or a table
        info_table = self._extract_info_table(response)

        # --- Description ---
        description = self._extract_description(response)

        # --- Photos ---
        photos = self._extract_photos(response)

        # --- Location ---
        address = self._get_field(info_table, ["adresas", "vieta", "vietovė"])
        city = self._get_field(info_table, ["miestas"])
        municipality = self._get_field(info_table, ["savivaldybė"])
        district = self._get_field(info_table, ["mikrorajonas", "rajonas"])

        # Fallback: address from breadcrumbs
        if not address:
            breadcrumbs = response.css(
                ".obj-header-text-left .obj-header-region::text, .breadcrumb a::text"
            ).getall()
            if breadcrumbs:
                address = ", ".join(b.strip() for b in breadcrumbs if b.strip())
        # Last: the heading, which on aruodas names the place first ("Kretinga, Vydmantų g.,
        # namas"); run 200 dropped all 19 ads it found for a missing address.
        if not address and title:
            address = title

        # --- Floor ---
        floor_text = self._get_field(info_table, ["aukštas", "floor"])
        floor_val, total_floors_val = self._parse_floor(floor_text)

        total_floors_direct = self._get_field(info_table, ["aukštų sk.", "aukštų skaičius"])
        if total_floors_direct:
            total_floors_val = total_floors_direct

        # --- Building type ---
        building_type_raw = self._get_field(
            info_table, ["namo tipas", "pastato tipas", "statybos tipas"]
        )
        building_type = BUILDING_TYPE_MAP.get(
            building_type_raw.lower() if building_type_raw else "", ""
        )

        # --- Heating & energy ---
        heating_raw = self._get_field(info_table, ["šildymas", "heating"])
        energy_raw = self._get_field(
            info_table, ["pastato energinio naudingumo klasė", "energijos klasė", "energy"]
        )

        # --- New construction detection ---
        search_text = (title + " " + description).lower()
        is_new = any(
            kw in search_text
            for kw in ["naujos statybos", "naujas namas", "nauja statyba", "naujai pastatytas"]
        )

        # --- Year built ---
        year_text = self._get_field(info_table, ["statybos metai", "metai", "year"])

        # --- Source ID ---
        # Aruodas URLs end with pattern like -N-XXXXX/ e.g. -1-3314435/
        source_id = self._extract_source_id(response.url)

        # --- Coordinates ---
        latitude, longitude = self._extract_coordinates(response)

        yield ListingItem(
            url=response.url,
            source="aruodas",
            source_id=source_id,
            title=title,
            description=description,
            price=price_text,
            property_type=PROPERTY_TYPE_MAP.get(self.property_type, "house"),
            listing_type="sale",
            area_sqm=self._get_field(
                info_table, ["plotas", "bendras plotas", "buto plotas", "namo plotas"]
            ),
            # No aruodas page is saved, so its decimal mark is not known: a "1,500"-style
            # size is None rather than a guess (see `fields`).
            plot_area_ares=plot_ares(self._get_field(info_table, ["sklypo plotas", "sklypas"])),
            rooms=self._get_field(info_table, ["kambarių sk.", "kambariai", "rooms"]),
            floor=floor_val,
            total_floors=total_floors_val,
            year_built=year_text,
            building_type=building_type,
            heating_type=heating_raw or "",
            energy_class=energy_raw or "",
            is_new_construction=is_new,
            address=address or "",
            city=city or "",
            municipality=municipality or "",
            district=district or "",
            latitude=latitude,
            longitude=longitude,
            photo_urls=photos,
            raw_data=info_table,
            scraped_at=datetime.now(UTC).isoformat(),
        )

    # ------------------------------------------------------------------
    # Extraction helpers
    # ------------------------------------------------------------------

    def _extract_price(self, response: HtmlResponse) -> str:
        """Extract the price text from the detail page."""
        # Primary: the main price element
        price = response.css(".price-eur span::text").get("")
        if not price:
            price = response.css(".price-eur::text").get("")
        if not price:
            price = response.css("[class*='price'] .price-eur::text").get("")
        if not price:
            # Fallback: any element with price-like content
            price = response.css(".obj-price .price-eur::text").get("")
        return price.strip()

    def _extract_info_table(self, response: HtmlResponse) -> dict[str, str]:
        """Extract key-value pairs from the property details section."""
        info: dict[str, str] = {}

        # Aruodas uses dt/dd pairs inside .obj-details
        for dt in response.css(".obj-details dt"):
            key = dt.css("::text").get("").strip().rstrip(":").lower()
            dd = dt.xpath("following-sibling::dd[1]")
            value = dd.css("::text").get("").strip()
            if key and value:
                info[key] = value

        # Fallback: table rows
        if not info:
            for row in response.css("table.obj-details tr, .obj-details tr"):
                key = row.css("td:first-child::text, th::text").get("").strip().rstrip(":")
                value = row.css("td:last-child::text, td:nth-child(2)::text").get("").strip()
                if key and value:
                    info[key.lower()] = value

        # Second fallback: div-based layout (Aruodas sometimes uses this)
        if not info:
            for row in response.css(".obj-details .obj-detail-line, .obj-details li"):
                key = row.css(".obj-detail-title::text, .title::text").get("").strip().rstrip(":")
                value = row.css(".obj-detail-value::text, .value::text").get("").strip()
                if key and value:
                    info[key.lower()] = value

        return info

    def _extract_description(self, response: HtmlResponse) -> str:
        """Extract the listing description text."""
        # Primary: the comment/description block
        desc_parts = response.css(
            "#collapsedText::text, #collapsedTextBlock::text, "
            ".obj-comment::text, .obj-comment p::text"
        ).getall()

        if not desc_parts:
            desc_parts = response.css(
                "[id*='collapsedText']::text, .description::text, .description p::text"
            ).getall()

        # The broker's signature lines are cut one text node at a time (CLAUDE.md rule 6).
        kept = clean_lines([part for part in desc_parts if part.strip()])
        return " ".join(kept.split("\n"))

    def _extract_photos(self, response: HtmlResponse) -> list[str]:
        """Extract photo URLs from the gallery."""
        photos: list[str] = []

        # Aruodas gallery images (full-size links or large thumbnails)
        gallery_imgs = response.css(
            ".obj-images img::attr(src), "
            ".obj-gallery img::attr(src), "
            ".gallery-list img::attr(src), "
            "[class*='gallery'] img::attr(data-src), "
            "[class*='gallery'] img::attr(src)"
        ).getall()
        photos.extend(gallery_imgs)

        # Also check for data-url or data-original attributes (lazy-loaded)
        lazy_imgs = response.css(
            ".obj-images img::attr(data-original), "
            ".obj-images img::attr(data-src), "
            ".obj-gallery img::attr(data-original)"
        ).getall()
        photos.extend(lazy_imgs)

        # Deduplicate, filter thumbnails, keep only full URLs
        seen: set[str] = set()
        clean: list[str] = []
        for url in photos:
            if not url or not url.startswith("http"):
                continue
            # Skip tiny thumbnails
            if "/thumb_" in url or "/small_" in url:
                continue
            if url not in seen:
                seen.add(url)
                clean.append(url)

        return clean

    def _extract_source_id(self, url: str) -> str:
        """Extract the listing ID from an aruodas URL.

        URL pattern: https://www.aruodas.lt/namai/vilniuje/...-N-XXXXX/
        We extract 'N-XXXXX' as the source_id.
        """
        match = re.search(r"-(\d+-\d+)/?$", url)
        if match:
            return match.group(1)
        # Fallback: just the last numeric segment
        match = re.search(r"-(\d+)/?$", url)
        if match:
            return match.group(1)
        return ""

    def _extract_coordinates(self, response: HtmlResponse) -> tuple[str, str]:
        """Try to extract lat/lng from the embedded map on the page."""
        # Aruodas embeds coordinates in JavaScript for the map
        body_text = response.text

        # Pattern: coordinates in JS variable or data attribute
        lat_match = re.search(r'"lat(?:itude)?"\s*:\s*([0-9]+\.[0-9]+)', body_text)
        lng_match = re.search(r'"(?:lng|lon(?:gitude)?)"\s*:\s*([0-9]+\.[0-9]+)', body_text)

        if lat_match and lng_match:
            return lat_match.group(1), lng_match.group(1)

        # Try data attributes on map element
        lat = response.css("[data-lat]::attr(data-lat)").get("")
        lng = response.css("[data-lng]::attr(data-lng), [data-lon]::attr(data-lon)").get("")
        if lat and lng:
            return lat, lng

        # Try map-related script content for LatLng constructor
        map_match = re.search(
            r"(?:LatLng|latlng)\s*\(\s*([0-9]+\.[0-9]+)\s*,\s*([0-9]+\.[0-9]+)\s*\)",
            body_text,
        )
        if map_match:
            return map_match.group(1), map_match.group(2)

        return "", ""

    def _get_field(self, info: dict[str, str], keys: list[str]) -> str:
        """Look up a value in the info dict by trying multiple key substrings."""
        for key in keys:
            for k, v in info.items():
                if key in k:
                    return v
        return ""

    def _parse_floor(self, text: str) -> tuple[str, str]:
        """Parse floor text like '3/5' into (floor, total_floors)."""
        if not text:
            return "", ""
        match = re.match(r"(\d+)\s*/\s*(\d+)", text)
        if match:
            return match.group(1), match.group(2)
        match = re.match(r"(\d+)", text)
        if match:
            return match.group(1), ""
        return "", ""
