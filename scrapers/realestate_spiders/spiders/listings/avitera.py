"""Avitera (avitera.lt): a Klaipeda-area agency's own site, plain HTML (a PHP CMS).

Lists (one per object group, all for sale): `/lt/namai_klaipedoje` (houses; 7 ads on 2026-12-05,
its sub-lists for cottages, parts of houses and Kretinga were empty and are covered by it),
`/lt/sodai-sodybos` (gardens and homesteads; "Objektų nerasta" on 2026-12-05) and
`/lt/sklypai-zeme/psl=1` (plots; 75 ads on 2 pages of 40). The house scan walks the first two,
the plot scan the third.

There is no district filter a start URL can carry. The search form (`Savivaldybė`) is a POST
whose answer is one mixed page of three groups, no pager, and no page link keeps it; and a list
card names no district (a street and the first words of the text, where the agency's own words
are not reliable: an ad that says "Klaipėdos r." sits in the district's own search results as
Kretinga). So every card is opened, and the ad page's own "Savivaldybė" row decides: only
`Kretingos r. sav.` is stored, every other ad is skipped and counted in `nt/details_skipped`.
That is about 85 requests, 3 s apart, a scan.

Pager: `div.psltbldvi1` holds `a.psl_numeris` links (`/lt/sklypai-zeme/psl=N`, the page number
is a path part, hence `page_url`), the current page is `a.psl_numeris_active`. The pager is not
drawn for one page (the houses list, the empty lists). So a first page of fewer than 40 cards
with no pager is the whole list; a full page with no pager says nothing and the walk goes on.

Empty list: `<p>Objektų nerasta</p>` directly in `div.div_table1rink2` (the gardens list, saved
on 2026-12-05): `site_says_none`.

Ad page `/lt/nta/<id>-<slug>`: `div.firsttbldiv1` holds four tables. The first has the heading
`<h3>Sklypas pardavimui</h3>` or `<h3>Namas pardavimui</h3>` (the only two read) and the facts,
one `tr` each with the label in `span.text5` and the value in `strong`: `Skelbimo ID` (the
agency's own), `Savivaldybė`, `Adresas` ("Kiauleikiai, Lazdynų g.": place, then street),
`Plotas` (m²), `Sklypo plotas` ("88.56 a."), `Sklypo paskirtis` (plots), `Komunikacijos` (a
yes/no, not a list), `Kambarių skaičius`, `Aukštų` (no colon), `Pastatymo metai`, `Namo tipas`,
`Šildymas`, `Būklė`, `Kaina` (the price in `strong`, the price per unit beside it in a `span`).
The decimal mark is the dot. The next tables are the description (sometimes a one-line note
above it) and the broker's name, phones and e-mail, which is the one with a `mailto:` link and
is never read. Photos: `a.skelbimas_photo` hrefs, relative to the page's `<base>`. No map pin and
no sold or reserved mark was seen on any saved page.

Usage:
    scrapy crawl avitera
    scrapy crawl avitera -a max_pages=1
    scrapy crawl avitera -a target=plot
"""

from __future__ import annotations

import html
import re
from collections.abc import Iterator
from datetime import UTC, datetime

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
from realestate_spiders.spiders.listings.text import clean_lines

# "88.56 a.", "9.7 a.", "120000 €", "0.8856 ha" in the descriptions: the dot is this site's
# decimal mark.
DECIMAL_MARK = "."
# Cards on a full index page (40 on page 1 of the plot list, 2026-12-05).
PAGE_SIZE = 40
# The pager is the last path part: "/lt/sklypai-zeme/psl=2".
PSL_PART = re.compile(r"/psl=\d+/?$")
PSL_LINK = re.compile(r"/psl=(\d+)")
AD_ID = re.compile(r"/lt/nta/(\d+)")
# The ad page's heading is the kind and the offer: "Namas pardavimui", "Sklypas pardavimui".
# Only these two were read (houses list and plots list, 2026-12-05); any other heading is an
# error, never a guess. The lists' sub-kinds (cottages, parts of houses, homesteads) had no ad.
OFFER = " pardavimui"
HOUSE_KINDS = frozenset({"namas"})
PLOT_KINDS = frozenset({"sklypas"})
# The one place the site says a list holds nothing.
NONE_FOUND = "Objektų nerasta"
# The "Savivaldybė" row's value for the scan area (read on 2026-12-05).
DISTRICT = SCAN_AREA.municipality


class AviteraSpider(ListingSpider):
    name = "avitera"
    allowed_domains = ["avitera.lt"]

    custom_settings = {
        "DOWNLOAD_DELAY": 3,
        "CONCURRENT_REQUESTS_PER_DOMAIN": 1,
        "DOWNLOAD_HANDLERS": {
            "http": DOWNLOAD_HANDLERS_BASE["http"],
            "https": DOWNLOAD_HANDLERS_BASE["https"],
        },
    }

    # --- index ---------------------------------------------------------------------
    def page_url(self, start_url: str, page: int) -> str:
        """Page 1 is the start URL as registered; page N is `<list>/psl=N`."""
        if page <= 1:
            return start_url
        return f"{PSL_PART.sub('', start_url.rstrip('/'))}/psl={page}"

    def index_links(self, response: Response) -> Iterator[IndexLink]:
        # Every card is followed: it names no district, the ad page does.
        for href in response.css("div.div_btn2_container a.div_btn2::attr(href)").getall():
            if AD_ID.search(href or ""):
                yield IndexLink(response.urljoin(href.strip()))

    def site_says_none(self, response: Response) -> bool:
        """ "Objektų nerasta" in the list's box, with no card on the page. Any card makes the
        words no statement about the list."""
        if response.css("div.div_btn2_container"):
            return False
        texts = [t.strip() for t in response.css("div.div_table1rink2 > p::text").getall()]
        return NONE_FOUND in texts

    def is_last_page(self, response: Response) -> bool:
        """With a pager: the page asked for is the one marked `psl_numeris_active` and no link
        names a later page. Without one the site is saying there is a single page (the pager is
        not drawn then), but only on page 1 and only when it is short: a full page with no
        pager is a redesign, and says nothing."""
        page = int(response.meta.get("page") or 1)
        pager = response.css("div.psltbldvi1")
        if not pager:
            cards = response.css("div.div_btn2_container")
            return page == 1 and 0 < len(cards) < PAGE_SIZE
        if pager.css("a.psl_numeris_active::text").get("").strip() != str(page):
            return False
        later = [
            int(match.group(1))
            for href in pager.css("a::attr(href)").getall()
            if (match := PSL_LINK.search(href))
        ]
        return not any(n > page for n in later)

    # --- detail --------------------------------------------------------------------
    def parse_detail(self, response: Response):
        block = response.css("div.firsttbldiv1")
        tables = block.css("table")
        heading = " ".join(block.css("h3 ::text").getall()).strip()
        facts = self._facts(tables[0]) if tables else {}
        source_id = self._source_id(response, block)
        if not facts or not source_id:
            self.logger.warning("No listing on %s", response.url)
            return

        # The district first: an ad of another district is no concern of this scan, whatever
        # kind it is. A page with no district row cannot be judged and is never guessed at.
        district = facts.get("Savivaldybė")
        if not district:
            self.logger.error("No district row on %s: the page layout changed?", response.url)
            return
        if district != DISTRICT:
            self.logger.info("Skipping %s: %s", response.url, district)
            self.crawler.stats.inc_value("nt/details_skipped")
            return

        kind = heading.removesuffix(OFFER).strip() if heading.endswith(OFFER) else ""
        is_plot_page = self.target == plots.PROPERTY_TYPE
        if kind.lower() not in (PLOT_KINDS if is_plot_page else HOUSE_KINDS):
            if kind.lower() in HOUSE_KINDS | PLOT_KINDS:
                self.logger.info(
                    "Skipping %s: a %r page on the %s scan", response.url, kind, self.target
                )
                self.crawler.stats.inc_value("nt/details_skipped")
            else:
                # Never a guess. An error makes the run partial, so a person adds the kind.
                self.logger.error(
                    "Unknown object kind %r on %s: add it to the kinds in avitera.py",
                    heading,
                    response.url,
                )
            return

        place, street = self._place_and_street(facts.get("Adresas", ""))
        item = ListingItem(
            url=response.url,
            source=self.name,
            source_id=source_id,
            title=", ".join(part for part in (kind, street, place) if part),
            description=clean_lines(self._description_lines(tables)),
            price=price_reading(facts.get("Kaina"), decimal_mark=DECIMAL_MARK),
            property_type=self.target,
            listing_type="sale",
            plot_area_ares=plot_ares(facts.get("Sklypo plotas"), decimal_mark=DECIMAL_MARK),
            address=", ".join(part for part in (street, place, DISTRICT) if part),
            city=place,
            municipality=DISTRICT,
            photo_urls=self._photos(response),
            raw_data={"facts": facts, "kind": kind},
            scraped_at=datetime.now(UTC).isoformat(),
        )
        if is_plot_page:
            item["raw_data"].update(plots.land_facts(facts.get("Sklypo paskirtis"), None))
            yield item
            return

        item["area_sqm"] = number(facts.get("Plotas"), decimal_mark=DECIMAL_MARK)
        item["rooms"] = whole_number(facts.get("Kambarių skaičius"))
        item["year_built"] = year(facts.get("Pastatymo metai"))
        item["building_type"] = BUILDING_TYPE_MAP.get(facts.get("Namo tipas", "").lower(), "")
        item["heating_type"] = facts.get("Šildymas", "")
        item["raw_data"]["condition"] = facts.get("Būklė", "")
        floors = whole_number(facts.get("Aukštų"))
        if floors:
            item["total_floors"] = floors
        yield item

    @staticmethod
    def _source_id(response: Response, block: Selector) -> str:
        """The id in the ad's own URL; the page's "favourite" checkbox carries the same one."""
        match = AD_ID.search(response.url)
        if match:
            return match.group(1)
        return (block.css("input[type=checkbox]::attr(value)").get() or "").strip()

    @staticmethod
    def _facts(table: Selector) -> dict[str, str]:
        """`label: value` rows of the first table. The value is the `strong` text, so the
        price per unit beside the price is left out. A row with no value is dropped."""
        facts: dict[str, str] = {}
        for row in table.xpath(".//tr[td[2]]"):
            label = " ".join(row.xpath("./td[1]//text()").getall()).strip().rstrip(":").strip()
            value = " ".join(" ".join(row.xpath("./td[2]//strong//text()").getall()).split())
            if label and value:
                facts[label] = value
        return facts

    @staticmethod
    def _place_and_street(address: str) -> tuple[str, str]:
        """ "Kiauleikiai, Lazdynų g." -> ("Kiauleikiai", "Lazdynų g."); "Katyčiai, " -> the
        place alone."""
        parts = [part.strip() for part in address.split(",") if part.strip()]
        return (parts[0], ", ".join(parts[1:])) if parts else ("", "")

    @staticmethod
    def _description_lines(tables: list[Selector]) -> list[str]:
        """The paragraphs of every table after the facts, except the broker's (the one with a
        `mailto:` link: name, phones, e-mail). `<br>` are the line breaks."""
        lines: list[str] = []
        for table in tables[1:]:
            if table.css('a[href^="mailto:"]'):
                continue
            for paragraph in table.xpath(".//td/p").getall():
                text = html.unescape(re.sub(r"<[^>]+>", "", re.sub(r"<br\s*/?>", "\n", paragraph)))
                lines.extend(text.replace("\xa0", " ").split("\n"))
        return lines

    @staticmethod
    def _photos(response: Response) -> list[str]:
        """The gallery's full-size links, each once, relative to the page's `<base>`. A name
        with spaces is sent percent-encoded, as a browser would."""
        hrefs = response.css("a.skelbimas_photo::attr(href)").getall()
        return [response.urljoin(h.strip()).replace(" ", "%20") for h in dict.fromkeys(hrefs) if h]
