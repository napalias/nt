"""Kampas.lt: a national portal whose ads are posted on the site itself, server-rendered (Nuxt).

Lists for the district, as counted on 2026-12-05: `/namai-kretingoje` (30 houses),
`/sodybos-kretingoje` (8 homesteads) and `/sklypai-kretingoje` (76 plots). The house scan
walks the first two, the plot scan the third. A homestead is on the house list too; the walk
follows an ad once.

List page: 18 cards a page in `div[data-testid="search-results-list"]`, one
`div[data-testid="listing-card-<id>"]` each, the ad link `/skelbimai/<slug>-<id>`, pages
`?page=N`. The page says where it is twice: "Rodoma: 19 - 30 iš 30 rezultatų"
(`[data-testid="search-results-count"]`) and "2 psl. iš 2". Both must agree, the page line
must name the page that was asked for, and the walk must have read as many ads as the count
says, before a walk ends as complete. A list of one page has both lines and no pager. Under
the results of a last page the site adds "Panašūs skelbimai" (similar ads) in a second
`search-results-list`: those are not the list's ads and are never followed. The site's empty
list was never seen, so nothing is claimed for it (`site_says_none` stays the default).

Ad page: the heading reads "<kind> pardavimui, <district>, <place>, <street> id:<id> ...".
Only an ad whose heading names Kretingos r. sav. is stored: the site writes a city municipality
with no "sav." ("Palanga, Vanagupės g."), so anything else is skipped and counted.
The kind decides: the house scan keeps houses, homesteads, cottages, garden houses and parts
of houses, the plot scan keeps plots, flats, premises and garages are skipped, and a kind the
spider was never shown is logged as an error and skipped: never a guess. Seen on real pages:
"Kotedžas", "Sodyba", "Sklypas"; the other kinds are the expected words, not yet seen.
The breadcrumb gives the place as an address writes it ("Padvarių k.", "Vilties g."), the
heading gives the town's own name ("Padvariai"). Facts are `Label: <strong>value</strong>`
rows under "Objekto informacija"; the price is `meta[itemprop="price"]`. The page's data block
(`#__NUXT_DATA__`, a flat array in which an object's values are indexes into the same array)
gives the map pin, the deal status and the feature list; an ad page without it still gives
the ad. Photos are the `photo` list of the page's `ld+json`; nothing else of that block is
read (it carries the seller's phone). The broker card is never read.

Seen on the first real crawl (2026-12-05, 21 houses and 18 plots): a large plot is given in
hectares ("Plotas ha", "Sklypo plotas (ha)"), a fact the seller left out reads "nenurodyta" or
"nenustatyta" (12 of 18 plots had no purpose, 9 of 21 houses no structure), and an ad with no
text reads "Nėra aprašymo". None of those is stored as a fact or a description.

Usage:
    scrapy crawl kampas
    scrapy crawl kampas -a max_pages=1
    scrapy crawl kampas -a target=plot
"""

from __future__ import annotations

import html
import json
import re
from collections.abc import Iterator
from datetime import UTC, datetime

from apps.listings.sources import SCAN_AREA
from scrapy.http import Response
from scrapy.selector import SelectorList
from scrapy.settings.default_settings import DOWNLOAD_HANDLERS_BASE

from realestate_spiders.items import ListingItem
from realestate_spiders.spiders.listings import plots
from realestate_spiders.spiders.listings.base import IndexLink, ListingSpider
from realestate_spiders.spiders.listings.fields import (
    BUILDING_TYPE_MAP,
    ENERGY_CLASS,
    lt_point,
    number,
    plot_ares,
    price_reading,
    whole_number,
    year,
)
from realestate_spiders.spiders.listings.text import clean_lines

# "43.3 a", "7.5 a" on the cards and in the fact rows: the dot is this site's decimal mark.
DECIMAL_MARK = "."
# "Rodoma: 19 - 30 iš 30 rezultatų": first shown, last shown, all.
COUNT_LINE = re.compile(r"Rodoma:\s*([\d\s]+?)\s*-\s*([\d\s]+?)\s*iš\s*([\d\s]+?)\s*rezultat")
# "2 psl. iš 2": this page, all pages. The whole text of its element.
PAGE_LINE = re.compile(r"^\s*(\d+)\s*psl\.\s*iš\s*(\d+)\s*$")
# The heading of the block of similar ads the site puts under a last page's results.
SIMILAR_HEADING = "Panašūs skelbimai"
# "Kotedžas pardavimui,  Kretingos r. sav., Padvariai, Vilties g. id:1083885  4 kmb."
HEADING = re.compile(r"^(?P<kind>.+?)\s+pardavimui,\s*(?P<place>.*?)(?:\s+id:\s*\d+.*)?$")
AD_ID = re.compile(r"-(\d+)/?$")
# The heading's kind word, lower case. "Kotedžas", "Sodyba" and "Sklypas" were read on real
# pages on 2026-12-05; the rest are the words expected for the site's other kinds.
HOUSE_KINDS = frozenset({"namas", "sodyba", "kotedžas", "sodo namas", "namo dalis"})
PLOT_KINDS = frozenset({"sklypas"})
OTHER_KINDS = frozenset({"butas", "patalpa", "garažas"})
# "Konstrukcija": this site says "Plytinis" where others say "Mūrinis".
STRUCTURES = {**BUILDING_TYPE_MAP, "plytinis": "brick"}
# The site's words for a fact the seller did not give: such a row is not a fact.
NOT_STATED = frozenset({"nenurodyta", "nenustatyta"})
# What the site prints where an ad has no text.
NO_DESCRIPTION = "nėra aprašymo"
# The rows that give the plot's size, the most exact first, with the unit their label names.
PLOT_SIZE_ROWS = (
    ("Sklypo plotas (a)", "a"),
    ("Plotas a", "a"),
    ("Sklypo plotas (ha)", "ha"),
    ("Plotas ha", "ha"),
)
# Breadcrumb positions: 1 the section, 2 the district, 3 the settlement, 4 the street.
SETTLEMENT, STREET = 3, 4


class KampasSpider(ListingSpider):
    name = "kampas"
    allowed_domains = ["kampas.lt"]

    custom_settings = {
        "DOWNLOAD_DELAY": 3,
        "CONCURRENT_REQUESTS_PER_DOMAIN": 1,
        "DOWNLOAD_HANDLERS": {
            "http": DOWNLOAD_HANDLERS_BASE["http"],
            "https": DOWNLOAD_HANDLERS_BASE["https"],
        },
    }

    # --- index ---------------------------------------------------------------------
    @staticmethod
    def _result_cards(response: Response) -> SelectorList:
        """The cards of the list itself: never those of the "Panašūs skelbimai" block."""
        lists = response.xpath(
            '//div[@data-testid="search-results-list"]'
            f'[not(preceding::h2[contains(normalize-space(), "{SIMILAR_HEADING}")])]'
        )
        return lists.xpath('.//div[starts-with(@data-testid, "listing-card-")]')

    def index_links(self, response: Response) -> Iterator[IndexLink]:
        for card in self._result_cards(response):
            href = (card.xpath('.//a[contains(@href, "/skelbimai/")]/@href').get() or "").strip()
            if AD_ID.search(href):
                yield IndexLink(response.urljoin(href))

    def is_last_page(self, response: Response) -> bool:
        """The page line names the page asked for as the last ("2 psl. iš 2") and the count line
        says the last ad shown is the last there is ("19 - 30 iš 30"), and this walk has read
        that many ads. One line without the other, a page line for another page, or a count
        not yet reached is no evidence. The site's two lines alone are not enough: a last page
        whose cards were not read would end the walk as complete, and the unread ads would be
        counted as removed."""
        page = int(response.meta.get("page") or 1)
        page_line = response.xpath("//div/text()").re(PAGE_LINE)
        count_line = response.css('[data-testid="search-results-count"]::text').re(COUNT_LINE)
        if len(page_line) < 2 or len(count_line) < 3:
            return False
        shown_page, pages = int(page_line[0]), int(page_line[1])
        last_shown, total = whole_number(count_line[1]), whole_number(count_line[2])
        return (
            shown_page == page == pages
            and last_shown == total
            and self.count_reached(response, total)
        )

    # --- detail --------------------------------------------------------------------
    def parse_detail(self, response: Response):
        heading = HEADING.match(" ".join(response.xpath("string(//h1)").get("").split()))
        url_id = AD_ID.search(response.url)
        source_id = (response.css("#classified-id::text").get() or "").strip() or (
            url_id.group(1) if url_id else ""
        )
        if not heading or not source_id:
            self.logger.warning("No listing on %s", response.url)
            return

        # Both scans can reach every kind of ad; the page's own heading says whose it is.
        kind = heading["kind"].strip()
        is_plot_page = self.target == plots.PROPERTY_TYPE
        if kind.lower() not in (PLOT_KINDS if is_plot_page else HOUSE_KINDS):
            if kind.lower() in HOUSE_KINDS | PLOT_KINDS | OTHER_KINDS:
                self.logger.info(
                    "Skipping %s: a %r page on the %s scan", response.url, kind, self.target
                )
                self.crawler.stats.inc_value("nt/details_skipped")
            else:
                # Never a guess. An error makes the run partial, so a person adds the kind.
                self.logger.error(
                    "Unknown object kind %r on %s: add it to the kinds in kampas.py",
                    kind,
                    response.url,
                )
            return

        # "Kretingos r. sav., Padvariai, Vilties g.": the district, the town's own name.
        # Only the district's own name passes. The site writes a city municipality with no
        # "sav." at all ("Palanga, Vanagupės g.", "Klaipėda, Baltija"), so "not another
        # district" would let those in; a list can carry a promoted or a similar ad from there.
        named = [part.strip() for part in heading["place"].split(",") if part.strip()]
        municipality = SCAN_AREA.municipality
        if not named or named[0] != municipality:
            self.logger.info(
                "Skipping %s: its heading names %r, not %s",
                response.url,
                heading["place"],
                municipality,
            )
            self.crawler.stats.inc_value("nt/details_skipped")
            return
        crumbs = self._breadcrumb(response)
        settlement, street = crumbs.get(SETTLEMENT, ""), crumbs.get(STREET, "")
        facts = self._facts(response)
        data = self._page_data(response, source_id)

        item = ListingItem(
            url=response.url,
            source=self.name,
            source_id=source_id,
            title=", ".join(part for part in (kind, street, settlement) if part),
            description=clean_lines(self._description_lines(response)),
            price=price_reading(
                response.css('meta[itemprop="price"]::attr(value)').get(),
                decimal_mark=DECIMAL_MARK,
            ),
            property_type=self.target,
            listing_type="sale",
            plot_area_ares=self._plot_size(facts),
            address=", ".join(part for part in (street, settlement, municipality) if part),
            city=named[1] if len(named) > 1 else "",
            municipality=municipality,
            photo_urls=self._photos(response),
            raw_data={"facts": facts, "kind": kind, **self._dates(response)},
            _status_marks=[data["deal_status"]] if data.get("deal_status") else [],
            scraped_at=datetime.now(UTC).isoformat(),
        )
        point = lt_point(data.get("lat"), data.get("lng"))
        if point:
            item["latitude"], item["longitude"] = point
            item["location_precision"] = "street" if street else "city"
        if is_plot_page:
            # No feature named anywhere is "not known", never "no utility": the seller may have
            # ticked nothing. The same page must mean the same with and without its data block.
            features = data.get("features") or self._listed_features(response) or None
            item["raw_data"].update(plots.land_facts(facts.get("Paskirtis"), features))
            yield item
            return

        item["area_sqm"] = number(facts.get("Plotas m²"), decimal_mark=DECIMAL_MARK)
        item["rooms"] = whole_number(facts.get("Kambariai"))
        item["year_built"] = year(facts.get("Statybų metai"))
        item["building_type"] = STRUCTURES.get(facts.get("Konstrukcija", "").lower(), "")
        item["heating_type"] = facts.get("Šildymas", "")
        if ENERGY_CLASS.match(facts.get("Energetinė Klasė", "")):
            item["energy_class"] = facts["Energetinė Klasė"]
        floors = whole_number(facts.get("Aukštų skaičius"))
        if floors:
            item["total_floors"] = floors
        yield item

    @staticmethod
    def _breadcrumb(response: Response) -> dict[int, str]:
        """Breadcrumb names by their own position number."""
        names: dict[int, str] = {}
        for entry in response.css('nav[itemtype*="BreadcrumbList"] [itemprop="itemListElement"]'):
            position = whole_number(entry.css('meta[itemprop="position"]::attr(content)').get())
            name = " ".join(" ".join(entry.css('[itemprop="name"] ::text').getall()).split())
            if position and name:
                names[position] = name
        return names

    @staticmethod
    def _facts(response: Response) -> dict[str, str]:
        """The `Label: <strong>value</strong>` rows under "Objekto informacija". A label that
        comes twice ("€/a") keeps its first value; a row the site fills with "not stated" is
        left out."""
        facts: dict[str, str] = {}
        block = response.xpath(
            '//h2[normalize-space()="Objekto informacija"]/following-sibling::div[1]'
        )
        for row in block.xpath(".//span[strong]"):
            label = " ".join(" ".join(row.xpath("./text()").getall()).split()).rstrip(":").strip()
            value = " ".join(" ".join(row.xpath("./strong//text()").getall()).split())
            if label and label not in facts and value.lower() not in NOT_STATED:
                facts[label] = value
        return facts

    @staticmethod
    def _plot_size(facts: dict[str, str]) -> float | None:
        """The plot's size in ares, from the first size row the page has; its label's unit is
        the unit of the bare number in it."""
        for label, unit in PLOT_SIZE_ROWS:
            size = plot_ares(facts.get(label), decimal_mark=DECIMAL_MARK, default_unit=unit)
            if size is not None:
                return size
        return None

    @staticmethod
    def _dates(response: Response) -> dict[str, str]:
        """ "Publikuota" and "Redaguota", as the page writes them (2026-11-21)."""
        dates: dict[str, str] = {}
        for key, label in (("published", "Publikuota"), ("edited", "Redaguota")):
            value = response.xpath(
                f'//span[starts-with(normalize-space(), "{label}")]/strong/text()'
            ).get()
            if value and value.strip():
                dates[key] = value.strip()
        return dates

    @staticmethod
    def _page_data(response: Response, source_id: str) -> dict[str, object]:
        """The ad's record in the page's data block: the deal status, the map pin and the
        feature names. Every value of an object in that block is an index into the block's own
        array. The block also lists similar ads, so only the record with this ad's own id is
        read. An unreadable or missing block, or one without that record, gives {}: the ad is
        still read from the page."""
        raw = response.css("script#__NUXT_DATA__::text").get()
        try:
            data = json.loads(raw) if raw else None
        except ValueError:
            return {}
        if not isinstance(data, list):
            return {}

        def at(index: object) -> object:
            if isinstance(index, bool) or not isinstance(index, int):
                return None
            return data[index] if 0 <= index < len(data) else None

        def opened(value: object) -> dict[str, object]:
            return {k: at(v) for k, v in value.items()} if isinstance(value, dict) else {}

        for entry in data:
            if not (isinstance(entry, dict) and "dealStatus" in entry and "details" in entry):
                continue
            record = opened(entry)
            if str(record.get("id")) != source_id:
                continue
            pin = opened(opened(record.get("details")).get("coordinates"))
            terms = record.get("taxonomyTerms")
            terms = [opened(at(index)) for index in terms] if isinstance(terms, list) else []
            deal = record.get("dealStatus")
            return {
                "deal_status": deal.strip() if isinstance(deal, str) else "",
                "lat": pin.get("lat"),
                "lng": pin.get("lng"),
                "features": [
                    term["name"].strip()
                    for term in terms
                    if term.get("taxonomySlug") == "features" and isinstance(term.get("name"), str)
                ],
            }
        return {}

    @staticmethod
    def _listed_features(response: Response) -> list[str] | None:
        """The feature list as the page draws it ("Įrengta"), for a page with no data block.
        None when the page draws no such list."""
        if not response.xpath('//h3[normalize-space()="Įrengta"]'):
            return None
        names = response.xpath(
            '//h3[normalize-space()="Įrengta"]/following-sibling::div/span[not(strong)]'
        )
        cleaned = (" ".join(" ".join(name.xpath(".//text()").getall()).split()) for name in names)
        return [name for name in cleaned if name]

    @staticmethod
    def _description_lines(response: Response) -> list[str]:
        """The text under "Aprašymas"; its `<br>` and paragraph ends are the line breaks. The
        site's own "Nėra aprašymo" is no text."""
        raw = (
            response.xpath('//h3[normalize-space()="Aprašymas"]/following-sibling::div[1]').get()
            or ""
        )
        text = html.unescape(re.sub(r"<[^>]+>", "", re.sub(r"<br\s*/?>|</p>", "\n", raw)))
        if " ".join(text.split()).lower() == NO_DESCRIPTION:
            return []
        return [line.strip() for line in text.split("\n")]

    @staticmethod
    def _photos(response: Response) -> list[str]:
        """The ad's own photos, each once: the `photo` list of the page's `ld+json`. Nothing
        else of that block is read."""
        urls: list[str] = []
        for raw in response.css('script[type="application/ld+json"]::text').getall():
            try:
                block = json.loads(raw)
            except ValueError:
                continue
            photos = block.get("photo") if isinstance(block, dict) else None
            for photo in photos if isinstance(photos, list) else []:
                url = photo.get("url") if isinstance(photo, dict) else None
                if isinstance(url, str) and url.startswith("http"):
                    urls.append(url)
        return list(dict.fromkeys(urls))
