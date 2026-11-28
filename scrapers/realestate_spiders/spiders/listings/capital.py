"""Capital.lt spider: plain HTTP, server-rendered pages.

The houses page for the district (`.../nekilnojamas-turtas/pirkti/kretingos-r-sav/namai`) lists
every result on one page: `a.realty-item` cards, each linking to the house's own page ("rezultatai
(12)" in the page header, no pager). The walk is complete once it has seen as many cards as that
count (`is_last_page`), so no request goes to `?page=2`. A district that outgrew one page would
need a paging scheme nobody has seen here: the walk then tries `?page=2` (empty on 2026-11-16),
stops there and is not complete, so removed-ad detection waits rather than guess.

A house page has a facts table (`tr.realty-info-line`, plus a header/cell row for area, floors,
rooms, heating), the description, and a `gallery = [...]` JSON with the photos. It also carries a
broker block (name, phone, email) and the description may end with a signature; this spider
never reads the broker block, `text.clean_lines` cuts the signature lines from the description,
and the scrub pipeline removes any phone left in the text.

Sold and reserved: each card carries the site's status labels, and the one that applies is
`.realty-label.active` ("Rezervuota" on a reserved card; "Parduota" and "Išnuomota" share the
`label-sold` class). No saved house page shows a badge (none of them is reserved; capital is
not fetched by agents, decision D6), so the card's labels are kept for the page
(`availability.CardMarks`) and go into `_status_marks` with the page's "Statusas" fact; the
pipeline decides what they mean.

Terms: capital.lt declares `Content-Signal: ai-train=no, use=reference` in robots.txt. The text
here is input to judging (Jev), never training or fine-tuning data.

Start URL and args: the `capital` entry in `apps/listings/sources.py`.

Two targets. `house` (the default) is the above. `plot` starts at `.../kretingos-r-sav/sklypai`
(14 plots on one page on 2026-11-21). Plot card slugs do not say "sklypas" reliably, so every
card there is followed and a page counts only when its facts say "Tipas: Sklypas".

Usage:
    scrapy crawl capital
    scrapy crawl capital -a max_pages=1
    scrapy crawl capital -a target=plot
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from datetime import UTC, datetime

from scrapy.http import Response
from scrapy.settings.default_settings import DOWNLOAD_HANDLERS_BASE

from realestate_spiders.availability import CardMarks, mark_texts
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

# Substring of the building-type text -> Listing building type.
BUILDING_TYPES = (
    ("mūr", "brick"),
    ("blok", "block"),
    ("medin", "wooden"),
    ("rąst", "log"),
    ("karkas", "frame"),
    ("monolit", "monolithic"),
)
SOURCE_ID = re.compile(r"-p(\d+)$")
GALLERY = re.compile(r"\bgallery\s*=\s*(\[.*?\])\s*;", re.DOTALL)
# "Kaina: 129,000 €", "(1,061.20 € / m²)", "12.23 a", "127.22 m²" on the saved pages: a comma
# between thousands and a dot before the decimals, so ten hectares is "1,000 a".
DECIMAL_MARK = "."
ENERGY_CLASS = re.compile(r"^[A-G]\+{0,2}$")
# A house sale page: ".../lt/parduodamas-namas-<slug>-p<id>".
HOUSE_PATH = "/lt/parduodamas-namas-"
# "Tipas: Sklypas" on a plot page.
PLOT_KIND = "sklyp"
# A card's status labels: every card carries all of them ("Naujas", "Karštas", "Parduota",
# "Išnuomota", "Rezervuota") and the ones that apply have `active` (a reserved house and two
# reserved plots on the saved index pages, with `realty-status-reserved` on the card). No sold
# card was saved: that "Parduota" turns active the same way is read from the template, not seen.
CARD_STATUS = ".realty-label.active"
# The page's map script: `var point = {lat: 55.8885, lng: 21.2405};`.
MAP_POINT = re.compile(r"\bvar\s+point\s*=\s*\{\s*lat:\s*(?P<lat>[\d.]+),\s*lng:\s*(?P<lng>[\d.]+)")


def clean(text: str | None) -> str:
    return re.sub(r"\s+", " ", (text or "").replace("\xa0", " ")).strip()


class CapitalSpider(ListingSpider):
    name = "capital"
    allowed_domains = ["capital.lt"]

    # The result count (is_last_page below) ends a walk on the page that reaches it. On the
    # live site on 28 Nov it did not: the plots walk saw 15 cards, the count never confirmed
    # them, page 2 brought nothing new and the walk ended "failed", so every capital scan
    # would have been "not complete" and its removed ads never detected (the day before, by
    # the old rule, the same walk was complete). Until a saved page of that live list shows
    # why the count did not match, the end is also inferred, as before (base.ListingSpider).
    infers_last_page = True

    custom_settings = {
        "DOWNLOAD_DELAY": 3,
        "CONCURRENT_REQUESTS_PER_DOMAIN": 1,
        # Server-rendered pages: use Scrapy's own HTTP handler so no browser is started.
        "DOWNLOAD_HANDLERS": {
            "http": DOWNLOAD_HANDLERS_BASE["http"],
            "https": DOWNLOAD_HANDLERS_BASE["https"],
        },
    }

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._card_marks = CardMarks()

    def is_last_page(self, response: Response) -> bool:
        """The page header's result count ("rezultatai (12)" on the houses page, "Rezultatai
        (14)" on the plots page, each with exactly that many cards): the list is complete once
        this walk has seen that many cards. Without the count nothing says it is the last."""
        count = " ".join(response.css(".results-count ::text").getall())
        return self.count_reached(response, number(count, decimal_mark=DECIMAL_MARK))

    def index_links(self, response: Response) -> Iterator[IndexLink]:
        for card in response.css("a.realty-item[href]"):
            url = response.urljoin(card.attrib["href"])
            self._card_marks.remember(url, mark_texts(card.css(CARD_STATUS)))
            if self.target == plots.PROPERTY_TYPE:
                # Plot slugs vary ("parduodamas-1223-aru-sklypas-...", one even says "namai"):
                # follow every listing on the plots page and let the page's "Tipas" decide.
                yield IndexLink(url, bool(SOURCE_ID.search(url.split("?")[0])))
                continue
            # Counted as seen, not followed, when it is not a for-sale house page.
            yield IndexLink(url, HOUSE_PATH in url)

    def parse_detail(self, response: Response):
        title = clean(response.css("h1.realty-title::text").get())
        id_match = SOURCE_ID.search(response.url.split("?")[0])
        if not title or not id_match:
            self.logger.warning("Not a listing page: %s", response.url)
            return

        facts = {
            clean(row.css("td:nth-child(1)::text").get()): clean(
                " ".join(row.css("td:nth-child(2) ::text").getall())
            )
            for row in response.css("table.realty-main-info tr.realty-info-line")
        }
        if facts.get("Pardavimas ar nuoma", "Pardavimas").lower() != "pardavimas":
            self.logger.info("Not a sale ad, skipped: %s", response.url)
            return

        # The header row names the columns of the one summary row below it.
        headers = [
            clean(th) for th in response.css("table.realty-main-info thead th ::text").getall()
        ]
        cells = [
            clean(" ".join(td.css("::text").getall()))
            for td in response.css("table.realty-main-info tr.realty-main-info-top td")
        ]
        summary = dict(zip(headers, cells, strict=False))
        if self.target == plots.PROPERTY_TYPE:
            yield from self._parse_plot(response, title, id_match.group(1), facts, summary)
            return

        building_text = facts.get("Statinio tipas", "").lower()
        item = ListingItem(
            url=response.url.split("?")[0],
            source=self.name,
            source_id=id_match.group(1),
            title=title,
            description=self._description(response),
            price=price_reading(
                response.css(".realty-price-info strong::text").get(), decimal_mark=DECIMAL_MARK
            ),
            property_type=self.target,
            listing_type="sale",
            area_sqm=number(summary.get("Plotas"), decimal_mark=DECIMAL_MARK),
            rooms=whole_number(summary.get("Kambariai")),
            total_floors=whole_number(summary.get("Aukštai")),
            year_built=facts.get("Statybos metai") or None,
            building_type=next((v for k, v in BUILDING_TYPES if k in building_text), ""),
            heating_type=summary.get("Šildymas", ""),
            address=facts.get("Adresas", ""),
            photo_urls=self._photos(response),
            raw_data={
                "facts": facts,
                "summary": summary,
                "price_per_sqm": clean(
                    " ".join(response.css(".realty-price-info-square ::text").getall())
                ),
            },
            scraped_at=datetime.now(UTC).isoformat(),
            _status_marks=self._status_marks(response, facts),
        )
        for label, value in facts.items():
            if "energ" in label.lower() and ENERGY_CLASS.match(value):
                item["energy_class"] = value
        yield item

    # --- one plot page (target "plot") ----------------------------------------------------
    def _parse_plot(
        self, response: Response, title: str, source_id: str, facts: dict, summary: dict
    ):
        """A land plot: the facts table says "Tipas: Sklypas" and "Paskirtis: Namų valdos", the
        summary row's "Plotas" is the size ("12.23 a"), and a `var point = {lat, lng}` script
        holds the map pin (house pages are not read for it). No structured utilities field."""
        kind = facts.get("Tipas", "").lower()
        if PLOT_KIND not in kind:
            self.logger.info("Not a plot (%r), skipped: %s", kind, response.url)
            self.crawler.stats.inc_value("nt/details_skipped")
            return
        address = facts.get("Adresas", "")
        item = ListingItem(
            url=response.url.split("?")[0],
            source=self.name,
            source_id=source_id,
            title=title,
            description=self._description(response),
            price=price_reading(
                response.css(".realty-price-info strong::text").get(), decimal_mark=DECIMAL_MARK
            ),
            property_type=plots.PROPERTY_TYPE,
            listing_type="sale",
            plot_area_ares=plot_ares(
                summary.get("Plotas") or facts.get("Plotas"), decimal_mark=DECIMAL_MARK
            ),
            address=address,
            photo_urls=self._photos(response),
            raw_data={
                "facts": facts,
                "price_per_are": clean(
                    " ".join(response.css(".realty-price-info-square ::text").getall())
                ),
                **plots.land_facts(facts.get("Paskirtis"), None),
            },
            scraped_at=datetime.now(UTC).isoformat(),
            _status_marks=self._status_marks(response, facts),
        )
        pin = MAP_POINT.search(response.text)
        point = lt_point(pin["lat"], pin["lng"]) if pin else None
        if point:
            item["latitude"], item["longitude"] = point
            # Whether the agency placed the pin on the plot is not known; a street in the
            # address at least means it is not a village centre.
            has_street = any(
                part.strip().lower().endswith(STREET_SUFFIXES) for part in address.split(",")
            )
            item["location_precision"] = "street" if has_street else "city"
        yield item

    def _status_marks(self, response: Response, facts: dict) -> list[str]:
        """The card's active status labels, and the page's own "Statusas" fact ("Aktyvus" on
        every saved page; what it says for a sold or reserved object was not seen)."""
        status = facts.get("Statusas", "")
        return [*self._card_marks.marks_for(response), *([status] if status else [])]

    @staticmethod
    def _description(response: Response) -> str:
        # Direct text nodes only: the block also holds a "short link" anchor and view counters.
        lines = [clean(t) for t in response.css("div.realty-description::text").getall()]
        lines = [line for line in lines if line and not line.startswith("Trumpa nuoroda")]
        return clean_lines(lines)

    @staticmethod
    def _photos(response: Response) -> list[str]:
        match = GALLERY.search(response.text)
        if not match:
            return []
        try:
            gallery = json.loads(match.group(1))
        except ValueError:
            return []
        urls = [
            g.get("src") for g in gallery if isinstance(g, dict) and g.get("record_type") == "photo"
        ]
        return [u for u in urls if isinstance(u, str) and u.startswith("http")]
