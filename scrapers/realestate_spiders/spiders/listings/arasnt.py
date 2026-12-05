"""Aras NT (arasnt.lt): a Palanga agency's own site, plain HTML (a WordPress listing theme).

One list holds every ad of the agency, of every kind and place (17 on 2026-12-05, 4 of them in
Kretinga district: three plots and a commercial building; no house). Both scans walk it
(`/listings/skelbimai/`) and the ad page's own category word says what the object is: the house
scan keeps cottages, houses and homesteads, the plot scan keeps plots, flats and commercial
premises are skipped. A category the spider was never shown is logged as an error and skipped:
never a guess.

Why not the site's district filter (`/listing_location/kretingos-r/`): its location terms are
tagged by hand. On 2026-12-05 it listed 4 ads and missed "Parduodamas sklypas prie Vydmantų
karjero", which carries the term Vydmantai only; the term Kretinga held none while a plot in
Kretinga town sits under Kretingos r. The whole list is one page with a count of its own.

District. The list's cards carry their map data as url-encoded JSON in `div.listing-item[data-lmap]`
(`url`, `title`, `price`, `address`, `latitude`, `longitude`, `cat`, and `lstatus` when the ad has
a status label). Only a card whose `address` names "Kretingos rajono savivaldybė" is followed; the
rest are `IndexLink(follow=False)`, seen but not fetched. A card with no address at all (the
Vydmantai plot has none, on the card or the page) names no district and is not followed. The ad
page's own address line is checked again before an item exists.

End of the walk. `div.lresults-data` is the list's own result count (17; 0 on an empty list);
the walk ends when it has seen that many cards (`count_reached`). The pager box
(`div.listings-pagination-wrap`) is empty on every saved page. `/page/2/` served the same 17 cards
again on 2026-12-05, so a count above what a page holds ends the walk "failed" at the repeat, and
is never complete. An empty list: `div.no-results-search` ("Nėra skelbimų") with a count of 0
(`site_says_none`, from the saved empty page of the term Kretinga).

Ad page: `a.cat-opt` links above the heading: `a.cat-opt.status-opt` is the status label
("Pardavimas" on one old ad; the four ads of the district have none), the other is the category
("Sklypai", "Komercinės patalpos", "Kotedžas", "Butai"; "Namai" and "Sodybos" are in the site's
category list and not seen on a page). `h1.lhead-title` is the title; the address line is the
Google-maps link in `div.lhead-top-left` (the broker's phone and e-mail are links in the same row
and are not read); `.list-single-header-price` the price; `div.singleMap[data-lat, data-lng]` the
pin; `div.cus-field-item` rows ("Paskirtis" on plots, the only one seen) are the facts; the text
is `div.ldesc-block`. The plot size is in no field: it is a line of the text ("Sklypo plotas –
49,30 aro.", "Plotas – 2,17 ha"), read by its label, and an ad that gives none (three of four) has
none. On a house the same way: "Plotas: 125 kv. m" and "Aukštų skaičius: 1" (one cottage in
Klaipėda was the only house page seen). The agency's standing closing lines are cut, and the
broker's box (`div.contats-list`) is not read.

Usage:
    scrapy crawl arasnt
    scrapy crawl arasnt -a max_pages=1
    scrapy crawl arasnt -a target=plot
"""

from __future__ import annotations

import html
import json
import re
from collections.abc import Iterator
from datetime import UTC, datetime
from urllib.parse import unquote, urljoin

from apps.listings.sources import SCAN_AREA
from scrapy.http import Response
from scrapy.selector import Selector
from scrapy.settings.default_settings import DOWNLOAD_HANDLERS_BASE

from realestate_spiders.availability import mark_texts
from realestate_spiders.items import ListingItem
from realestate_spiders.lt_address import STREET_SUFFIXES
from realestate_spiders.spiders.listings import plots
from realestate_spiders.spiders.listings.base import IndexLink, ListingSpider
from realestate_spiders.spiders.listings.fields import (
    lt_point,
    number,
    plot_ares,
    price_reading,
    whole_number,
)
from realestate_spiders.spiders.listings.text import clean_lines

# "49,30 aro", "2,17 ha": the comma is this site's decimal mark (read on two ad pages).
DECIMAL_MARK = ","
# The ad page's category link as the site writes it, lower case. "Sklypai", "Komercinės
# patalpos", "Kotedžas" and "Butai" were read on ad pages on 2026-12-05; "Namai" and "Sodybos"
# are in the site's own category list, and no ad of them was on the list, so they are expected
# headings, not seen.
HOUSE_KINDS = frozenset({"kotedžas", "namai", "sodybos"})
PLOT_KINDS = frozenset({"sklypai"})
OTHER_KINDS = frozenset({"butai", "komercinės patalpos"})
# The status labels of the site's own filter (NT veiksmas). Only "Pardavimas" was seen on an
# ad page (one flat); the other three are the filter's words, never seen on a page.
SALE_STATUSES = frozenset({"pardavimas"})
SOLD_STATUSES = frozenset({"parduota"})
RENTAL_STATUSES = frozenset({"nuoma", "trumpalaikė nuoma"})
# How an address names the district: "Kretingos rajono savivaldybė" (every address of the four
# ads), or the registry's own short form.
NAMES_DISTRICT = re.compile(r"kretingos\s+(?:rajono\s+savivaldyb|r\.\s*sav)", re.IGNORECASE)
# The agency's standing closing lines of every description, the same on every ad: not about the
# property. Matched per line.
BOILERPLATE = re.compile(
    r"svarstome visus protingus|patikėkite būsto pardavimą|rasime geriausią sprendimą"
    r"|daugiau nt skelbimų",
    re.IGNORECASE,
)
# "Sklypo plotas – 49,30 aro.", "Plotas: 125 kv. m": a line as "label, separator, value".
LABELLED_LINE = re.compile(r"^\s*(?P<label>[^:–—-]+?)\s*[:–—-]\s*(?P<value>\S.*)$")
POSTCODE = re.compile(r"\s+\d{5}$")
POST_ID = re.compile(r"breadcrumb-item-(\d+)")


class ArasntSpider(ListingSpider):
    name = "arasnt"
    allowed_domains = ["arasnt.lt"]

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
        for card in response.css("#listing-items div.listing-item"):
            href = card.css("h3.title-sin_item a::attr(href)").get() or card.css(
                "a.listing-thumb-link::attr(href)"
            ).get("")
            if href:
                yield IndexLink(response.urljoin(href.strip()), follow=self._follow(card, href))

    def _follow(self, card: Selector, href: str) -> bool:
        """Whether the card's own map data puts the ad in the district and not up for rent. A
        card whose data cannot be read, or that gives no address, says nothing: not followed."""
        try:
            data = json.loads(unquote(card.attrib.get("data-lmap", "")))
        except ValueError:
            self.logger.warning("Unreadable map data on the card of %s", href)
            return False
        if not isinstance(data, dict):
            self.logger.warning("Unreadable map data on the card of %s", href)
            return False
        status = re.sub(r"<[^>]+>", "", str(data.get("lstatus") or "")).strip().lower()
        if status in RENTAL_STATUSES:
            return False
        return bool(NAMES_DISTRICT.search(str(data.get("address") or "")))

    def site_says_none(self, response: Response) -> bool:
        """The site's own "Nėra skelbimų" box and a result count of 0 over a list with no card.
        Either alone, or a box that holds a card, says nothing."""
        return (
            bool(response.css("#listing-items div.no-results-search"))
            and self._count(response) == 0
            and not response.css("#listing-items div.listing-item")
        )

    def is_last_page(self, response: Response) -> bool:
        """The list's own result count (`div.lresults-data`) is reached by the cards this walk
        has seen. Its pager box is empty on every saved page, so nothing else says "last"."""
        total = self._count(response)
        return bool(response.css("#listing-items div.listing-item")) and self.count_reached(
            response, total
        )

    @staticmethod
    def _count(response: Response) -> int | None:
        text = " ".join(response.css("div.lresults-data::text").getall()).strip()
        return int(text) if text.isdigit() else None

    # --- detail --------------------------------------------------------------------
    def parse_detail(self, response: Response):
        heading = response.css("h1.lhead-title")
        source_id = self._source_id(response)
        if not heading or not source_id:
            self.logger.warning("No listing on %s", response.url)
            return

        statuses = mark_texts(response.css("a.cat-opt.status-opt"))
        kinds = mark_texts(response.css("a.cat-opt:not(.status-opt)"))
        kind = kinds[0].lower() if len(kinds) == 1 else ""
        known = HOUSE_KINDS | PLOT_KINDS | OTHER_KINDS
        if kind not in known:
            # Never a guess. An error makes the run partial, so a person adds the kind.
            self.logger.error(
                "Unknown object kind %r on %s: add it to the kinds in arasnt.py",
                kinds,
                response.url,
            )
            return
        unknown_status = [s for s in statuses if s.lower() not in {*SALE_STATUSES, *SOLD_STATUSES}]
        if any(s.lower() in RENTAL_STATUSES for s in unknown_status):
            self._skip(response, f"a {statuses!r} ad")
            return
        if unknown_status:
            self.logger.error(
                "Unknown status %r on %s: add it to the statuses in arasnt.py",
                unknown_status,
                response.url,
            )
            return
        is_plot_page = self.target == plots.PROPERTY_TYPE
        if kind not in (PLOT_KINDS if is_plot_page else HOUSE_KINDS):
            self._skip(response, f"a {kind!r} page on the {self.target} scan")
            return

        address = self._page_address(response)
        if not NAMES_DISTRICT.search(address):
            self._skip(response, f"address {address!r} names no place in the district")
            return

        lines = self._lines(response)
        street, place = self._street_and_place(address)
        item = ListingItem(
            url=response.url,
            source=self.name,
            source_id=source_id,
            title=" ".join(heading.xpath("./text()").getall()).strip(),
            description=clean_lines(lines),
            price=price_reading(
                " ".join(response.css(".list-single-header-price::text").getall()),
                decimal_mark=DECIMAL_MARK,
            ),
            property_type=self.target,
            listing_type="sale",
            address=", ".join(part for part in (street, place, SCAN_AREA.municipality) if part),
            city=place,
            municipality=SCAN_AREA.municipality,
            photo_urls=self._photos(response),
            raw_data={"facts": self._facts(response), "kind": kind},
            scraped_at=datetime.now(UTC).isoformat(),
        )
        if statuses:
            item["_status_marks"] = statuses
        self._pin(response, item, street)

        sizes = self._labelled(lines)
        if is_plot_page:
            item["plot_area_ares"] = plot_ares(
                sizes.get("sklypo plotas") or sizes.get("plotas"), decimal_mark=DECIMAL_MARK
            )
            item["raw_data"].update(
                plots.land_facts(item["raw_data"]["facts"].get("Paskirtis"), None)
            )
        else:
            item["area_sqm"] = number(sizes.get("plotas"), decimal_mark=DECIMAL_MARK)
            item["plot_area_ares"] = plot_ares(
                sizes.get("sklypo plotas"), decimal_mark=DECIMAL_MARK
            )
            floors = whole_number(sizes.get("aukštų skaičius"))
            if floors:
                item["total_floors"] = floors
        yield item

    def _skip(self, response: Response, why: str) -> None:
        self.logger.info("Skipping %s: %s", response.url, why)
        self.crawler.stats.inc_value("nt/details_skipped")

    @staticmethod
    def _source_id(response: Response) -> str:
        match = POST_ID.search(response.css("span.breadcrumb-current::attr(class)").get(""))
        return (
            match.group(1) if match else response.css("input[name=listing_id]::attr(value)").get("")
        )

    @staticmethod
    def _page_address(response: Response) -> str:
        """The Google-maps link of the address row, whole: the broker's `tel:` and `mailto:`
        links sit in the same row and are not it."""
        link = response.css('div.lhead-top-left a[href*="google.com/maps"]')
        return " ".join(" ".join(link[:1].css("::text").getall()).split())

    @staticmethod
    def _street_and_place(address: str) -> tuple[str, str]:
        """`Pamario g., Kretinga 97179, Kretingos rajono savivaldybė, Lietuva` -> the street
        ("Pamario g.") and the settlement without its postcode ("Kretinga")."""
        parts = [p.strip() for p in address.split(",") if p.strip()]
        at = next((i for i, p in enumerate(parts) if NAMES_DISTRICT.search(p)), len(parts))
        before = parts[:at]
        if not before:
            return "", ""
        return ", ".join(before[:-1]), POSTCODE.sub("", before[-1])

    @staticmethod
    def _facts(response: Response) -> dict[str, str]:
        """The `Ypatybės` rows (a title and its content), whitespace collapsed."""
        facts: dict[str, str] = {}
        for row in response.css("div.cus-field-item"):
            title = " ".join(" ".join(row.css(".cus-field-title ::text").getall()).split())
            content = " ".join(" ".join(row.css(".cus-field-content ::text").getall()).split())
            if title:
                facts[title] = content
        return facts

    def _description(self, response: Response) -> str:
        """The description: the text block's lines through the one contact filter."""
        return clean_lines(self._lines(response))

    @staticmethod
    def _lines(response: Response) -> list[str]:
        """The text block as lines: `<br>` and the end of a paragraph are line breaks; the
        agency's standing closing lines and empty lines are dropped."""
        raw = response.css(".ldesc-block .lsingle-block-content").get() or ""
        text = html.unescape(re.sub(r"<[^>]+>", "", re.sub(r"<br\s*/?>|</p>", "\n", raw)))
        lines = [line.replace("\xa0", " ").strip() for line in text.split("\n")]
        return [line for line in lines if line and not BOILERPLATE.search(line)]

    @staticmethod
    def _labelled(lines: list[str]) -> dict[str, str]:
        """`label, separator, value` lines of the text by lower-case label, the first of each:
        "Sklypo plotas – 49,30 aro." -> {"sklypo plotas": "49,30 aro."}."""
        found: dict[str, str] = {}
        for line in lines:
            match = LABELLED_LINE.match(line)
            if match:
                found.setdefault(match["label"].lower(), match["value"])
        return found

    @staticmethod
    def _pin(response: Response, item: ListingItem, street: str) -> None:
        """The page's own map point, when it is a point in Lithuania."""
        box = response.css("div.singleMap")
        point = lt_point(box.attrib.get("data-lat"), box.attrib.get("data-lng")) if box else None
        if point:
            item["latitude"], item["longitude"] = point
            # Whether the agency placed the pin on the plot is not known: a street in the
            # address at least means it is not a village centre.
            has_street = any(word in STREET_SUFFIXES for word in street.lower().split())
            item["location_precision"] = "street" if has_street else "city"

    @staticmethod
    def _photos(response: Response) -> list[str]:
        """The gallery's full-size links, each once, in the page's order."""
        hrefs = response.css(".lphotos-block a.gal-link::attr(href)").getall()
        return [urljoin(response.url, h.strip()).replace(" ", "%20") for h in dict.fromkeys(hrefs)]
