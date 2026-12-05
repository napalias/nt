"""Savas Būstas (savasbustas.lt): a Šiauliai agency's own site, plain HTML (Laravel).

The district is a path: `/objektai/<category>/kretingos-rajone` lists the category's ads in
Kretingos r. sav. Counted on 2026-12-05: Namai pardavimui 1, Sodybos 2, Sodai 1, Sklypai 2 (the
house scan walks the first three lists, the plot scan the fourth). Houses are spread over the
three categories on purpose: an ad sits in one category only (the Daubėnai garden house was
seen once in each), so a list's removed ads are told by that list's own walk.

List page: 12 cards a page in `div.grid-3` (`a.card--vertical` to `/objektas/<slug>`), pages
`?page=N`. The page says where it is twice: "Rasta: N objektai" (`.results-bar__count`) and the
`numberOfItems` of its `ld+json` ItemList; they must agree, and the walk must have seen N
links, before a walk ends as complete. A pager (`.pagination__mobile-info`, "2 / 5") is drawn
only past one page (not on any district list); when it is there it must also name the page asked
for as the last. The unfiltered house list has 57 ads on 5 pages; its last page was never read,
so that format is tested on a page changed by hand. A list with nothing in it says "Rasta: 0
objektai" over "Nerasta objektų pagal pasirinktus filtrus." (read on the district's rentals list,
which was empty). A reserved or sold ad stays on the list with a `card--reserved` or
`card--sold` class and is followed like the rest.

Ad page: the badge over the heading (`.badge--type`) is the site's own category: "Namai
pardavimui", "Sodybos", "Sodai" and "Sklypai" were read on real pages. "Namai pardavimui" and
"Sodybos" are houses, "Sklypai" plots; "Sodai" holds garden houses, and under "Sodai" only the
type row "Tipas: Sodo namelis su sklypu" was seen, so that row decides there. "Tipas: Sodo
namas" was read too, but on the "Namai pardavimui" record of the same object, never under
"Sodai"; it is in the accepted set as the same kind of building, unproved in that category. A
garden ad of another type, or with none, is logged as an error and skipped: never a guess. The
other categories of the site's menu ("Butai pardavimui", "Patalpos pardavimui", "Garažai", "Namai
nuomai", ...) are skipped and counted; the badge text of those was not seen, only the menu's own
names.

Facts are `.specs-grid__item` label and value pairs (areas with a dot as the decimal mark:
"66.39 m²", "8.95 a"). The district is the last part of the address line under the heading
("Miško g. 76, Daubėnų k., Kretingos r."); a heading that says "Kretingos r." over another
district's address line is not read. The site's own id is "Skelbimo ID: N" and is the source id.
One object can be several records, each with its own id, address and price (Daubėnai three,
Kopų g. two): they are stored as they are and the app's dedup joins them. The map pin is a
`var lat`/`var lng` pair in the page's script; photos are the gallery's `data-images`. The
broker card (`.broker-card`, name, phone, e-mail) is never read, and the description's
closing lines (the agency's standing text and the broker's contact lines) are cut. A reserved ad
carries a `.listing-status-badge` ("Rezervuota") over its heading; its ld+json also says
`LimitedAvailability`. The badge of a sold ad was not seen on an ad page, only "Parduota" on a
list card; the same badge element is read.

Usage:
    scrapy crawl savasbustas
    scrapy crawl savasbustas -a max_pages=1
    scrapy crawl savasbustas -a target=plot
"""

from __future__ import annotations

import html
import json
import re
from collections.abc import Iterator
from datetime import UTC, datetime
from urllib.parse import urljoin

from apps.listings.sources import SCAN_AREA
from scrapy.http import Response
from scrapy.settings.default_settings import DOWNLOAD_HANDLERS_BASE

from realestate_spiders.items import ListingItem
from realestate_spiders.spiders.listings import plots
from realestate_spiders.spiders.listings.base import IndexLink, ListingSpider
from realestate_spiders.spiders.listings.fields import (
    BUILDING_TYPE_MAP,
    lt_point,
    number,
    plot_ares,
    price_reading,
    town_name,
    whole_number,
    year,
)
from realestate_spiders.spiders.listings.text import clean_lines

# "66.39 m²", "8.95 a", "17 900 €": the dot is this site's decimal mark.
DECIMAL_MARK = "."
# "2 / 5": this page, all pages.
PAGER_LINE = re.compile(r"^\s*(\d+)\s*/\s*(\d+)\s*$")
EMPTY_LIST_WORDS = "Nerasta objektų pagal pasirinktus filtrus."
AD_LINK = "/objektas/"
LISTING_ID = re.compile(r"Skelbimo ID:\s*(\d+)")
# "Kretingos r.", "Kretingos raj.", "Kretingos r. sav.": a district as the address names it.
DISTRICT = re.compile(r"^(?P<name>\S.*?)\s+(?:r\.(?:\s*sav\.)?|raj\.|sav\.)$")
STREET = re.compile(r"\b(?:g|pr|al|skg|pl|kel)\.", re.IGNORECASE)
PIN_LAT = re.compile(r"var lat = (-?\d+(?:\.\d+)?);")
PIN_LNG = re.compile(r"var lng = (-?\d+(?:\.\d+)?);")
PLOT_SIZE_LABEL = re.compile(r"^Sklypo plotas(?: \((a|ha)\))?$")
# The badge over the heading, lower case. These four were read on real pages (2026-12-05).
HOUSE_CATEGORIES = frozenset({"namai pardavimui", "sodybos"})
PLOT_CATEGORIES = frozenset({"sklypai"})
GARDEN_CATEGORY = "sodai"
# The "Tipas" rows that make a "Sodai" ad a house: "sodo namelis su sklypu" was seen under
# "Sodai", "sodo namas" only under "Namai pardavimui" (see the module docstring).
GARDEN_HOUSE_TYPES = frozenset({"sodo namelis su sklypu", "sodo namas"})
# The menu's other categories, named as the badge names the ones above: expected, not seen.
OTHER_CATEGORIES = frozenset(
    {
        "butai pardavimui",
        "patalpos pardavimui",
        "garažai",
        "namai nuomai",
        "butai nuomai",
        "patalpos nuomai",
    }
)
# What a title says when the page has no "Tipas" row, by category.
DEFAULT_LABELS = {"namai pardavimui": "Namas", "sodybos": "Sodyba", "sklypai": "Sklypas"}
# The agency's own fixed standing phrases at the end of a description, the same on every ad: not
# about the property. Matched per line, so only phrases that are this agency's own belong here.
# Contacts, call-me's and job titles are not: `clean_lines` judges those by their sentence (a
# line is a whole paragraph on this site), and a second contact regex in a spider is forbidden.
BOILERPLATE = re.compile(
    r"savasbustas|intelektinė nuosavybė|norite parduoti|norite, kad"
    r"|nemokamai konsultuojame|net du kartus|fotosesijos"
    r"|^[\s.\-_=*]{4,}$",
    re.IGNORECASE,
)


class SavasBustasSpider(ListingSpider):
    name = "savasbustas"
    allowed_domains = ["savasbustas.lt"]

    custom_settings = {
        "DOWNLOAD_DELAY": 3,
        "CONCURRENT_REQUESTS_PER_DOMAIN": 1,
        "DOWNLOAD_HANDLERS": {
            "http": DOWNLOAD_HANDLERS_BASE["http"],
            "https": DOWNLOAD_HANDLERS_BASE["https"],
        },
    }

    # --- index ---------------------------------------------------------------------
    def index_links(self, response: Response) -> Iterator[IndexLink]:
        cards = response.xpath(
            '//div[contains(concat(" ", normalize-space(@class), " "), " grid-3 ")]'
            '//a[contains(concat(" ", normalize-space(@class), " "), " card--vertical ")]'
        )
        for href in cards.xpath("@href").getall():
            if AD_LINK in href:
                yield IndexLink(response.urljoin(href.strip()))

    @staticmethod
    def _result_count(response: Response) -> int | None:
        """The "N" of "Rasta: N objektai"."""
        count = whole_number(response.css(".results-bar__count strong::text").get())
        return count if count is not None and count >= 0 else None

    @staticmethod
    def _listed_count(response: Response) -> int | None:
        """`numberOfItems` of the page's ItemList block (the list's whole count, not this
        page's items)."""
        for raw in response.css('script[type="application/ld+json"]::text').getall():
            try:
                block = json.loads(raw)
            except ValueError:
                continue
            if isinstance(block, dict) and block.get("@type") == "ItemList":
                count = block.get("numberOfItems")
                return count if type(count) is int else None
        return None

    def site_says_none(self, response: Response) -> bool:
        """ "Rasta: 0 objektai" with the site's empty-list sentence under it. The count alone
        says nothing (a page that changed its words)."""
        return self._result_count(response) == 0 and EMPTY_LIST_WORDS in " ".join(
            response.xpath("//body//text()").getall()
        )

    def is_last_page(self, response: Response) -> bool:
        """The page's count line and its ItemList agree on N and this walk has seen N links;
        when a pager is drawn it must name the page asked for as its last ("5 / 5"). A count
        that is not reached, a count the list's own block does not repeat, or a pager for another
        page is no evidence."""
        page = int(response.meta.get("page") or 1)
        total = self._result_count(response)
        if not total or self._listed_count(response) != total:
            return False
        pager = response.css(".pagination__mobile-info::text").re(PAGER_LINE)
        if pager and not (int(pager[0]) == int(pager[1]) == page):
            return False
        return self.count_reached(response, total)

    # --- detail --------------------------------------------------------------------
    def parse_detail(self, response: Response):
        heading = " ".join(response.css("h1.listing-header__title ::text").getall()).strip()
        listing_id = LISTING_ID.search(" ".join(response.css(".listing-meta__id::text").getall()))
        if not heading or not listing_id:
            self.logger.warning("No listing on %s", response.url)
            return
        facts = self._facts(response)
        category = " ".join(response.css(".listing-header__info .badge--type::text").getall())
        category = " ".join(category.split())

        kind = self._kind(category, facts)
        is_plot_page = self.target == plots.PROPERTY_TYPE
        if kind is None:
            # Never a guess. An error makes the run partial, so a person adds the kind.
            self.logger.error(
                "Unknown object kind %r (type %r) on %s: add it to the kinds in savasbustas.py",
                category,
                facts.get("Tipas", ""),
                response.url,
            )
            return
        if kind == "other" or (kind == "plot") != is_plot_page:
            self.logger.info(
                "Skipping %s: a %r page on the %s scan", response.url, category, self.target
            )
            self.crawler.stats.inc_value("nt/details_skipped")
            return

        parts = self._address_parts(response)
        district = DISTRICT.match(parts[-1]) if parts else None
        if not district:
            self.logger.error(
                "No district in the address %r on %s: the scan area cannot be told",
                ", ".join(parts),
                response.url,
            )
            return
        municipality = f"{district['name']} r. sav."
        if municipality != SCAN_AREA.municipality:
            self.logger.info("Skipping %s: it is in %s", response.url, municipality)
            self.crawler.stats.inc_value("nt/details_skipped")
            return
        place = parts[:-1]
        place_text = facts.get("Vietovė", "")
        features = self._features(response)

        item = ListingItem(
            url=response.url,
            source=self.name,
            source_id=listing_id.group(1),
            title=", ".join([self._label(category, facts), *place]),
            description=clean_lines(self._description_lines(response)),
            price=price_reading(
                " ".join(response.css(".listing-header__price::text").getall()),
                decimal_mark=DECIMAL_MARK,
            ),
            property_type=self.target,
            listing_type="sale",
            plot_area_ares=self._plot_size(facts),
            address=", ".join([*place, municipality]),
            city=town_name("" if DISTRICT.match(place_text) else place_text),
            municipality=municipality,
            photo_urls=self._photos(response),
            raw_data={
                "facts": facts,
                "category": category,
                "listing_id": listing_id.group(1),
                **self._published(response),
            },
            _status_marks=self._status_marks(response),
            scraped_at=datetime.now(UTC).isoformat(),
        )
        point = self._pin(response)
        if point:
            item["latitude"], item["longitude"] = point
            item["location_precision"] = (
                "street" if any(STREET.search(p) for p in place) else "city"
            )
        if is_plot_page:
            item["raw_data"].update(plots.land_facts(facts.get("Žemės paskirtis"), features))
            yield item
            return

        if features is not None:
            item["raw_data"]["features"] = features
        item["area_sqm"] = number(facts.get("Bendras plotas (m²)"), decimal_mark=DECIMAL_MARK)
        item["rooms"] = whole_number(facts.get("Kambarių sk."))
        item["year_built"] = year(facts.get("Statybos data"))
        item["building_type"] = BUILDING_TYPE_MAP.get(facts.get("Pastato tipas", "").lower(), "")
        item["heating_type"] = facts.get("Šildymas", "")
        floors = whole_number(facts.get("Namo aukštų sk."))
        if floors:
            item["total_floors"] = floors
        yield item

    @staticmethod
    def _kind(category: str, facts: dict[str, str]) -> str | None:
        """ "house", "plot" or "other" (a kind of the site we do not scan), or None for a kind
        the spider was never shown."""
        word = category.lower()
        if word in HOUSE_CATEGORIES:
            return "house"
        if word in PLOT_CATEGORIES:
            return "plot"
        if word == GARDEN_CATEGORY:
            return "house" if facts.get("Tipas", "").lower() in GARDEN_HOUSE_TYPES else None
        return "other" if word in OTHER_CATEGORIES else None

    @staticmethod
    def _label(category: str, facts: dict[str, str]) -> str:
        """The kind as the title names it: the page's own type row, else the category's word."""
        return facts.get("Tipas") or DEFAULT_LABELS.get(category.lower(), category)

    @staticmethod
    def _facts(response: Response) -> dict[str, str]:
        """Every label and value pair of the page's spec grids. A label that comes twice keeps
        its first value; a pair with no value is left out."""
        facts: dict[str, str] = {}
        for row in response.css(".specs-grid__item"):
            label = " ".join(row.css(".specs-grid__label ::text").getall()).strip()
            value = " ".join(" ".join(row.css(".specs-grid__value ::text").getall()).split())
            if label and value and label not in facts:
                facts[label] = value
        return facts

    @staticmethod
    def _address_parts(response: Response) -> list[str]:
        """The address line under the heading, split at its commas."""
        line = " ".join(" ".join(response.css(".listing-header__location ::text").getall()).split())
        return [part.strip() for part in line.split(",") if part.strip()]

    @staticmethod
    def _plot_size(facts: dict[str, str]) -> float | None:
        """The plot's size in ares; the unit in the row's label is the unit of a bare number."""
        for label, value in facts.items():
            match = PLOT_SIZE_LABEL.match(label)
            if match:
                return plot_ares(value, decimal_mark=DECIMAL_MARK, default_unit=match[1] or "a")
        return None

    @staticmethod
    def _pin(response: Response) -> tuple[float, float] | None:
        script = " ".join(response.xpath("//script/text()").getall())
        lat, lng = PIN_LAT.search(script), PIN_LNG.search(script)
        return lt_point(lat.group(1), lng.group(1)) if lat and lng else None

    @staticmethod
    def _features(response: Response) -> list[str] | None:
        """The ticked features ("Ypatybės ir įranga"); None when the page draws no such list."""
        if not response.css("ul.listing-features__list"):
            return None
        names = response.css("ul.listing-features__list .listing-features__label ::text").getall()
        return [name for name in (" ".join(n.split()) for n in names) if name]

    @staticmethod
    def _status_marks(response: Response) -> list[str]:
        """The badge under the category over the heading ("Rezervuota"). The similar ads and
        the gallery are never read."""
        marks = response.css(".listing-header__info .listing-status-badge ::text").getall()
        return [mark for mark in (" ".join(m.split()) for m in marks) if mark]

    @staticmethod
    def _published(response: Response) -> dict[str, str]:
        """The day the ad was posted, from the page's RealEstateListing block."""
        for raw in response.css('script[type="application/ld+json"]::text').getall():
            try:
                block = json.loads(raw)
            except ValueError:
                continue
            if isinstance(block, dict) and block.get("@type") == "RealEstateListing":
                posted = block.get("datePosted")
                if isinstance(posted, str) and len(posted) >= 10:
                    return {"published": posted[:10]}
        return {}

    @staticmethod
    def _description_lines(response: Response) -> list[str]:
        """The ad's text; its `<br>` and paragraph ends are the line breaks. The agency's
        standing text and the broker's lines are dropped line by line."""
        has_class = 'contains(concat(" ", normalize-space(@class), " "), " listing-description ")'
        raw = response.xpath(f"//div[{has_class}]").get() or ""
        text = html.unescape(re.sub(r"<[^>]+>", "", re.sub(r"<br\s*/?>|</p>", "\n", raw)))
        return [line.strip() for line in text.split("\n") if not BOILERPLATE.search(line)]

    @staticmethod
    def _photos(response: Response) -> list[str]:
        """The gallery's own photos, each once, as full-size URLs."""
        raw = response.css("#listing-gallery::attr(data-images)").get()
        try:
            photos = json.loads(raw) if raw else []
        except ValueError:
            return []
        urls = [
            urljoin(response.url, photo["url"])
            for photo in photos
            if isinstance(photo, dict) and isinstance(photo.get("url"), str)
        ]
        return list(dict.fromkeys(urls))
