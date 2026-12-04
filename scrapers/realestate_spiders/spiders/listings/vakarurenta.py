"""Vakaru Renta (vakarurenta.lt): a western-Lithuania agency's own site, plain HTML (Laravel).

The search is a GET form on `/nt`. It filters only when `paieska=1` is sent; without it every
ad of the agency comes back. `savivaldybe_id=20` is "Kretingos r. sav." and `objektas_tipas`
the kind of object (`butai`, `namai`, `kotedzai`, `sodybos`, `sodai`, `sklypai`, `namu_dalys`,
`patalpos`, `bendrabuciai`). A card does not say what the object is, so there is one walk per
kind (the registry lists them): the house target walks `namai`, `kotedzai`, `sodybos`, `sodai`
and `namu_dalys`, the plot target `sklypai`; flats, premises and hostels are not walked.

Index page: 25 cards a page (`div.nt-items > div.nt-item`), the ad link in `div.list-photo a`
(`/nt/id/<id>`), pages `&page=N`. The pager (`div.pagination-wp ul.pagination`, the current page
`li.active`) is drawn only when there is more than one page: the three short lists saved on
2026-12-04 (1, 2 and 14 cards) have none. So a first page of fewer than 25 cards with no pager
is the whole list; a full page with no pager says nothing (a pager redesign) and the walk
goes on.

Ad page: the same card template. `h2 > span` is the object kind ("Sodyba", "Sklypas", "Namas");
`div.list-info > p` rows are the description (the one row with no `<strong>`, `<br>` line
breaks) and facts, `<strong>Label</strong>: value` ("Vietovė", "Kaina", "Namo tipas", "Bendras
plotas" in square metres, "Sklypo plotas" in whole ares, "Metai", "Kambarių skaičius", "Aukštų
skaičius", "Paskirtis" on plots; "Naujos statybos" is a row with no value). Not on the page: a
district (the spider adds the scan area's, the search having been for it), a map pin, a
structured utility list, a heating row, a sold or reserved mark. A "REZERVUOJAMAS" in an ad's
first line is the seller's text, not a mark, and is not passed on. The broker's box
(`div.vadybininkas`: name, phone) is not read, and the agency's standing ad text at the end of
every description is cut here.

Usage:
    scrapy crawl vakarurenta
    scrapy crawl vakarurenta -a max_pages=1
    scrapy crawl vakarurenta -a target=plot
"""

from __future__ import annotations

import html
import re
from collections.abc import Iterator
from datetime import UTC, datetime
from urllib.parse import urljoin

from apps.listings.sources import SCAN_AREA
from scrapy.http import Response
from scrapy.selector import Selector
from scrapy.settings.default_settings import DOWNLOAD_HANDLERS_BASE

from realestate_spiders.items import ListingItem
from realestate_spiders.spiders.listings import plots
from realestate_spiders.spiders.listings.base import IndexLink, ListingSpider
from realestate_spiders.spiders.listings.fields import (
    BUILDING_TYPE_MAP,
    number,
    plot_ares,
    price_reading,
    whole_number,
    year,
)
from realestate_spiders.spiders.listings.text import clean_lines, with_sav

# "4,31 aro", "11,12 a", "2,47 ha" in the descriptions: the comma is this site's decimal mark
# (the structured rows are whole numbers: "247 a", "335", "€ 120000").
DECIMAL_MARK = ","
# Cards on a full index page (25 on page 1 of the 14-page unfiltered list, 2026-12-04).
PAGE_SIZE = 25
PAGE_PARAM = re.compile(r"[?&]page=(\d+)")
# "Sklypas" on a plot page (the `h2 > span`); the other kinds are "Namas", "Sodyba", ...
PLOT_KIND = "sklyp"
# The agency's standing text at the end of every description, the same on every ad: not about
# the property. Matched per line.
BOILERPLATE = re.compile(
    r"profesionalios nekilnojamojo|teikiame konsultacijas|bendradarbiaujame su bankais"
    r"|rengiame visus reikalingus|pirkimo atveju taikomas tarpininkavimo|susisiekite",
    re.IGNORECASE,
)
# "Kiauleikių k.", "Rubulių km.", "Kumponų vs.": the settlement without its kind.
SETTLEMENT_KIND = re.compile(r"\s+(?:km|k|vs)\.$")
AD_ID = re.compile(r"/nt/id/(\d+)")


class VakarurentaSpider(ListingSpider):
    name = "vakarurenta"
    allowed_domains = ["vakarurenta.lt"]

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
        for card in response.css("div.nt-items div.nt-item"):
            href = card.css("div.list-photo a::attr(href)").get() or card.css(
                "p.more a::attr(href)"
            ).get("")
            if AD_ID.search(href or ""):
                yield IndexLink(response.urljoin(href.strip()))

    def is_last_page(self, response: Response) -> bool:
        """With a pager: the page asked for is the one marked `li.active` and no link names a
        later page. Without one the site is saying there is a single page (the pager is not
        drawn then), but only on page 1 and only when it is short: a full page with no pager
        is a redesign, and says nothing."""
        page = int(response.meta.get("page") or 1)
        pager = response.css("div.pagination-wp ul.pagination")
        if not pager:
            cards = response.css("div.nt-items div.nt-item")
            return page == 1 and 0 < len(cards) < PAGE_SIZE
        if pager.css("li.active ::text").get("").strip() != str(page):
            return False
        later = [
            int(match.group(1))
            for href in pager.css("a::attr(href)").getall()
            if (match := PAGE_PARAM.search(href))
        ]
        return not any(n > page for n in later)

    # --- detail --------------------------------------------------------------------
    def parse_detail(self, response: Response):
        cards = response.css("div.nt-items div.nt-item")
        # A list card carries a "Plačiau" link (`p.more`); the ad page's card does not.
        if len(cards) != 1 or cards.css("p.more"):
            self.logger.warning("No listing on %s", response.url)
            return
        info = cards.css("div.list-info")
        facts = self._facts(info)
        match = AD_ID.search(response.url)
        source_id = facts.get("Skelbimo ID") or (match.group(1) if match else "")
        if not source_id:
            self.logger.warning("No listing on %s", response.url)
            return

        kind = " ".join(response.css("div.main-block > h2 > span::text").getall()).strip()
        is_plot_page = kind.lower().startswith(PLOT_KIND)
        plot_scan = self.target == plots.PROPERTY_TYPE
        # The page decides, not the search that led here. A page that names no kind (a
        # template change) is taken as the scan's own.
        if kind and is_plot_page != plot_scan:
            self.logger.info(
                "Skipping %s: a %r page on the %s scan", response.url, kind, self.target
            )
            self.crawler.stats.inc_value("nt/details_skipped")
            return
        is_plot_page = plot_scan

        street = " ".join(info.xpath("./h3//text()").getall()).strip()
        place = facts.get("Vietovė", "")
        item = ListingItem(
            url=response.url,
            source=self.name,
            source_id=source_id,
            title=", ".join(part for part in (kind or self._default_kind(), street, place) if part),
            description=clean_lines(self._description_lines(info)),
            price=price_reading(facts.get("Kaina"), decimal_mark=DECIMAL_MARK),
            property_type=self.target,
            listing_type="sale",
            plot_area_ares=plot_ares(facts.get("Sklypo plotas"), decimal_mark=DECIMAL_MARK),
            address=self._address(street, place),
            city=SETTLEMENT_KIND.sub("", place),
            municipality=SCAN_AREA.municipality,
            photo_urls=self._photos(response),
            raw_data={"facts": facts, "kind": kind},
            scraped_at=datetime.now(UTC).isoformat(),
        )
        if is_plot_page:
            item["raw_data"].update(plots.land_facts(facts.get("Paskirtis"), None))
            yield item
            return

        item["area_sqm"] = number(facts.get("Bendras plotas"), decimal_mark=DECIMAL_MARK)
        item["rooms"] = whole_number(facts.get("Kambarių skaičius"))
        item["year_built"] = year(facts.get("Metai"))
        item["building_type"] = BUILDING_TYPE_MAP.get(facts.get("Namo tipas", "").lower(), "")
        floors = whole_number(facts.get("Aukštų skaičius"))
        if floors:
            item["total_floors"] = floors
        yield item

    def _default_kind(self) -> str:
        return "Sklypas" if self.target == plots.PROPERTY_TYPE else "Namas"

    @staticmethod
    def _facts(info: Selector) -> dict[str, str]:
        """The `<strong>Label</strong>: value` rows of the card. A row with no value
        ("Naujos statybos") is kept with "". The broker's box is a `div` inside `list-info`,
        not one of its `p` rows, so it is never read."""
        facts: dict[str, str] = {}
        for row in info.xpath("./p[strong]"):
            label = " ".join(row.xpath("./strong[1]//text()").getall()).strip().rstrip(":").strip()
            value = " ".join(row.xpath("./text()").getall()).strip().lstrip(":").strip()
            if label:
                facts[label] = value
        return facts

    @staticmethod
    def _description_lines(info: Selector) -> list[str]:
        """The description is the one row with no `<strong>`; its `<br>` are the line breaks.
        The agency's standing text is dropped line by line."""
        raw = info.xpath("./p[not(strong)]").get() or ""
        text = html.unescape(re.sub(r"<[^>]+>", "", re.sub(r"<br\s*/?>", "\n", raw)))
        return [line for line in text.split("\n") if not BOILERPLATE.search(line)]

    @staticmethod
    def _address(street: str, place: str) -> str:
        """`street, place, district` for the geocoder. The ad page names no district, the
        search was for the scan area's, so it is added."""
        municipality = SCAN_AREA.municipality
        parts = [part for part in (street, with_sav(place)) if part]
        if municipality not in parts:
            parts.append(municipality)
        return ", ".join(parts)

    @staticmethod
    def _photos(response: Response) -> list[str]:
        """The gallery's full-size links, each once (the first photo is on the page twice).
        A name with spaces is sent percent-encoded, as a browser would."""
        hrefs = response.css("div.nt-item a.fancybox::attr(href)").getall()
        return [urljoin(response.url, h.strip()).replace(" ", "%20") for h in dict.fromkeys(hrefs)]
