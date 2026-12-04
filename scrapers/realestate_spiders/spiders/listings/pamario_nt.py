"""Pamario NT (pamario-nt.lt): a Klaipeda agency with a Kretinga houses page. Plain HTML.

robots.txt asks for `Crawl-delay: 10`; the registry entry sets that delay and the spider's own
default matches it.

The Kretinga houses start URL (`/lt/kretinga/namai---`) is one object: when the category holds
a single listing the site redirects straight to its page (`/lt/nta/<id>-namas-kretinga`), so
the "index" response is already the detail page and `parse_index` reads it as one. With more
objects the page is a list of `a.paieska_nt_inline` cards (shape taken from the agency's
Klaipeda houses page, which has five); the list shows "Rasti: N objektai" and no page links
were seen, so a next page is requested only when N is more than the cards on the page. The
walk is complete when the redirect leads to a readable object page, or when it has seen N
objects; anything else (no count, a `?page=2` that brings nothing new) is not complete.

The agency keeps sold objects online under the same "pardavimui" heading, with a "Parduotas"
badge over the photos (`div.btn_parduotas_vidus`). The spider passes the badge text on in
`_status_marks`; the pipeline drops a sold object and switches off its stored row.

The detail page holds the broker's name, email and phone in a contact box. This spider does not
read it, and `clean_lines` drops the contact lines in the description.

Two targets. `house` (the default) is the above. `plot` starts at the site's own Kretinga >
Sklypai link (`/lt/kretinga/sklypai-`), which listed no object on 2026-11-21 ("Rasti: 0",
"Objektų nerasta"), so a scan finds nothing until the agency lists one. The plot page shape
(and the one-object redirect) was taken from a Gargzdai plot (`/lt/nta/37262-...`).

Usage:
    scrapy crawl pamario-nt
    scrapy crawl pamario-nt -a max_pages=1
    scrapy crawl pamario-nt -a target=plot
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import UTC, datetime
from urllib.parse import urlsplit

from scrapy.http import Response
from scrapy.settings.default_settings import DOWNLOAD_HANDLERS_BASE

from realestate_spiders.availability import mark_texts
from realestate_spiders.items import ListingItem
from realestate_spiders.spiders.listings import plots
from realestate_spiders.spiders.listings.base import IndexLink, ListingSpider, WalkEnd
from realestate_spiders.spiders.listings.fields import number, plot_ares, price_reading
from realestate_spiders.spiders.listings.text import clean_lines

# "Kaina: 83000€ (1693.88 €/m²)" on a saved page: the dot is this site's decimal mark.
DECIMAL_MARK = "."
# "Sklypas pardavimui": the heading of a plot page.
PLOT_KIND = "sklyp"
# The sold badge over the photos of an object page ("Parduotas"; saved Gargzdai plot page,
# 2026-11-21). House and plot pages are one template; the house page has no badge slot when
# the object is on sale, so an empty selection means "for sale".
STATUS_BADGE = "div.btn_parduotas_vidus"

BUILDING_TYPE_MAP = {
    "mūrinis": "brick",
    "blokinis": "block",
    "medinis": "wooden",
    "monolitinis": "monolithic",
    "rąstinis": "log",
    "karkasinis": "frame",
}
# The agency's closing paragraph, the same on every listing.
BOILERPLATE = re.compile(
    r"^_{5,}|pamario|skambu|skambin|objekto apžiūra|bendradarbiaujame|palankios paskolų"
    r"|juridiškai teisingai|daugiau pasiūlymų",
    re.IGNORECASE,
)


class PamarioNtSpider(ListingSpider):
    name = "pamario-nt"
    allowed_domains = ["pamario-nt.lt"]

    custom_settings = {
        "DOWNLOAD_DELAY": 10,  # robots.txt Crawl-delay
        "CONCURRENT_REQUESTS_PER_DOMAIN": 1,
        "DOWNLOAD_HANDLERS": {
            "http": DOWNLOAD_HANDLERS_BASE["http"],
            "https": DOWNLOAD_HANDLERS_BASE["https"],
        },
    }

    # --- index ---------------------------------------------------------------------
    def parse_index(self, response: Response):
        if self._is_detail(response):
            yield from self._parse_one_object(response)
            return
        yield from super().parse_index(response)

    def _parse_one_object(self, response: Response):
        """A category with one object redirects to it: this response is the listing, and the
        whole list. The walk ends here, complete, only when the site redirected the category
        and the page reads as an object page; anything else is not the end of a list."""
        start_url = response.meta["index_url"]
        readable = bool(response.css("span.obj_title"))
        if readable and response.url not in self._seen_links:
            self._seen_links.add(response.url)
            self.crawler.stats.inc_value("nt/links_seen")
        self.logger.info("Start URL redirected to one listing: %s", response.url)
        yield from self.parse_detail(response)
        if readable and response.meta.get("redirect_urls"):
            self._end_walk(start_url, WalkEnd.ENDED)
        else:
            self.logger.warning("Index %s answered %s, not an object list", start_url, response.url)
            self._end_walk(start_url, WalkEnd.FAILED)

    def index_links(self, response: Response) -> Iterator[IndexLink]:
        for href in response.css("a.paieska_nt_inline::attr(href)").getall():
            if "/lt/nta/" in href:
                yield IndexLink(response.urljoin(href))

    def is_last_page(self, response: Response) -> bool:
        """The count "Rasti: N objektai" (`span.paieska_filter_blue`; 5, with 5 cards, on the
        Klaipeda houses page): the list is complete once this walk has seen N objects. More objects
        than that asks for `?page=2`, a scheme never seen here; it then ends the walk only if
        it brings the rest. No count, nothing says it is the last."""
        total = number(response.css("span.paieska_filter_blue::text").get())
        if self.count_reached(response, total):
            return True
        if total:
            self.logger.warning(
                "%d of %d objects seen; the paging scheme is unverified",
                self.links_on_walk(response),
                int(total),
            )
        return False

    def site_says_none(self, response: Response) -> bool:
        """ "Rasti: 0 objektai": the count of a category with nothing in it (the Kretinga plots
        list as saved on 2026-11-21). A page without the count says nothing."""
        return number(response.css("span.paieska_filter_blue::text").get()) == 0

    @staticmethod
    def _is_detail(response: Response) -> bool:
        return urlsplit(response.url).path.startswith("/lt/nta/")

    # --- detail --------------------------------------------------------------------
    def parse_detail(self, response: Response):
        kind = " ".join(response.css("span.obj_title::text").getall()).strip()
        if not kind:
            self.logger.warning("No listing on %s", response.url)
            return
        if "pardavimui" not in kind.lower():  # "Namas nuomai" and the like
            self.logger.info("Not a sale ad (%r): %s", kind, response.url)
            return
        if self.target == plots.PROPERTY_TYPE:
            yield from self._parse_plot(response, kind)
            return

        facts = self._facts(response)
        place = facts.get("Adresas", "").strip(" ,")
        municipality = facts.get("Savivaldybė", "").strip()
        raw_description = response.css("div.obj-description").get() or ""
        lines = [
            re.sub(r"<[^>]+>", "", part)
            for part in re.split(r"<br\s*/?>", raw_description)
            if not BOILERPLATE.search(part)
        ]

        item = ListingItem(
            url=response.url,
            source=self.name,
            source_id=(response.css("span.obj_name_other_color::text").get() or "").strip(),
            title=f"{kind}, {place}" if place else kind,
            description=clean_lines(lines),
            price=self._price(response),
            property_type=self.target,
            listing_type="sale",
            area_sqm=number(facts.get("Plotas"), decimal_mark=DECIMAL_MARK),
            plot_area_ares=plot_ares(facts.get("Sklypo plotas"), decimal_mark=DECIMAL_MARK),
            rooms=number(facts.get("Kambarių skaičius")),
            year_built=number(facts.get("Pastatymo metai")),
            building_type=BUILDING_TYPE_MAP.get(facts.get("Namo tipas", "").strip().lower(), ""),
            heating_type=facts.get("Šildymas", ""),
            address=", ".join(part for part in (place, municipality) if part),
            city=place.split(",")[0].strip(),
            municipality=municipality,
            photo_urls=[
                response.urljoin(src)
                for src in response.css("#product_slider img::attr(src)").getall()
            ],
            raw_data={"facts": facts, "condition": facts.get("Būklė", "")},
            scraped_at=datetime.now(UTC).isoformat(),
            _status_marks=mark_texts(response.css(STATUS_BADGE)),
        )
        floors = number(facts.get("Aukštų"))
        if floors:
            item["total_floors"] = int(floors)
        if not item["source_id"]:
            match = re.search(r"/nta/(\d+)", response.url)
            item["source_id"] = match.group(1) if match else ""
        yield item

    # --- one plot page (target "plot") ----------------------------------------------------
    def _parse_plot(self, response: Response, kind: str):
        """A land plot ("Sklypas pardavimui"): "Sklypo plotas" ("13 a."), "Sklypo paskirtis"
        ("Namo statybai"), the address and the municipality. No structured utilities field and
        no map pin. The "Parduotas" badge goes into `_status_marks` like a house's."""
        if PLOT_KIND not in kind.lower():
            self.logger.info("Not a plot (%r), skipped: %s", kind, response.url)
            self.crawler.stats.inc_value("nt/details_skipped")
            return
        facts = self._facts(response)
        place = facts.get("Adresas", "").strip(" ,")
        municipality = facts.get("Savivaldybė", "").strip()
        raw_description = response.css("div.obj-description").get() or ""
        lines = [
            re.sub(r"<[^>]+>", "", part)
            for part in re.split(r"<br\s*/?>", raw_description)
            if not BOILERPLATE.search(part)
        ]
        item = ListingItem(
            url=response.url,
            source=self.name,
            source_id=(response.css("span.obj_name_other_color::text").get() or "").strip(),
            title=f"{kind}, {place}" if place else kind,
            description=clean_lines(lines),
            price=self._price(response),
            property_type=plots.PROPERTY_TYPE,
            listing_type="sale",
            plot_area_ares=plot_ares(facts.get("Sklypo plotas"), decimal_mark=DECIMAL_MARK),
            address=", ".join(part for part in (place, municipality) if part),
            city=place.split(",")[0].strip(),
            municipality=municipality,
            photo_urls=[
                response.urljoin(src)
                for src in response.css("#product_slider img::attr(src)").getall()
            ],
            raw_data={"facts": facts, **plots.land_facts(facts.get("Sklypo paskirtis"), None)},
            scraped_at=datetime.now(UTC).isoformat(),
            _status_marks=mark_texts(response.css(STATUS_BADGE)),
        )
        if not item["source_id"]:
            match = re.search(r"/nta/(\d+)", response.url)
            item["source_id"] = match.group(1) if match else ""
        yield item

    @staticmethod
    def _price(response: Response) -> float | str | None:
        """ "Kaina: 83000€ (1693.88 €/m²)": the first number is the price; words with no number
        in that place are handed on as they stand (`fields.price_reading`)."""
        text = " ".join(response.css("span.obj_price ::text").getall())
        return price_reading(text, decimal_mark=DECIMAL_MARK)

    @staticmethod
    def _facts(response: Response) -> dict[str, str]:
        """The object table: label and value cells alternate in one flat list of divs, after
        the two "Objektas" header cells."""
        cells = [
            " ".join(cell.css("::text").getall()).strip()
            for cell in response.css("div.obj-table-block > div")
        ]
        cells = cells[2:] if cells[:2] == ["Objektas", "Objektas"] else cells
        facts = {}
        for label, value in zip(cells[0::2], cells[1::2], strict=False):
            label = label.rstrip(":").strip()
            if label and value:
                facts[label] = value
        return facts
