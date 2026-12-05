"""RE/MAX Lithuania (remax.lt): the franchise's own site, server-rendered HTML.

The search is a GET form on `/paieska`; the district is a URL parameter (`region=16` is
"Kretingos r. sav.") and the kind of object is `type`: `house-sell` (every house kind, a
homestead too: its ad page says "Namas") and `land-sell`. Each scan walks its own district list
(2 houses and 6 plots on 2026-12-05).

List page: 12 cards a page (`div.items-list > div.list-item`), the ad link in
`a.list-item__link` (`/namai-pardavimui/<slug>-<id>`, `/sklypai/<slug>-<id>`; a second link to
the same ad ends in `#map`), pages `&page=N`. The page prints "Paieškos rezultatai: N". A
pager (`div.pagination`: `span.current`, `span.page` links, `span.next` and `span.last` while a
later page exists) is drawn only when there is more than one page: the district lists have
none. So a list ends by its own word in one of two ways: the pager marks the page asked for as
current and offers no later page, or there is no pager and the walk has seen as many ads as
the count line says. The site's empty list says "Skelbimų pagal Jūsų paieškos kriterijus
neradome" under a count of 0 (`site_says_none`).

Ad page: the heading is the address only, `<street> <settlement> <district>`, each part set
off by runs of spaces and any of the first two missing ("Želvių k.  Kretingos r. sav."); the
district is the part that ends "sav.". "Kretingos g." is a street, not the district, so the
district is never found by a substring. The kind is the first word of
`div.object-type-location` ("Namas", "Sklypai"; the breadcrumb says the same), the facts are
the cells of `table.object-atributes__table` (`Label <strong>value</strong>`: "Kambarių sk.",
"Statybos metai", "Plotas" in m² on a house and in ares on a plot, "Sklypo plotas"), the price
is `div.object-price` (the per-area price beside it carries the class `price-per-area`), the
text is `div.simple-content` up to its `<h4>Ypatumai</h4>`, after which come the features,
`;`-separated. The photos are the gallery's full-size links, the map pin is the static-map
slide's marker (`...|55.8282824,21.346011`). The broker's box (name, e-mail, phone button) and
the contact form are never read; a broker's name, phone and e-mail also stand at the end of
many descriptions and go out through `clean_lines`.

Seen on real pages (2026-12-05): "Namas" (also the one homestead of another district) and
"Sklypai". The site also sells flats, premises and garages (`type=apartment-sell`,
`premises-sell`, `garage-sell`), whose kind words were never seen, so they are not listed here
and would be logged as an error: never a guess. No page was seen with a sold or reserved mark.

Usage:
    scrapy crawl remax
    scrapy crawl remax -a max_pages=1
    scrapy crawl remax -a target=plot
"""

from __future__ import annotations

import html
import re
from collections.abc import Iterator
from datetime import UTC, datetime
from urllib.parse import urlsplit

from apps.listings.sources import SCAN_AREA
from scrapy.http import Response
from scrapy.settings.default_settings import DOWNLOAD_HANDLERS_BASE

from realestate_spiders.items import ListingItem
from realestate_spiders.spiders.listings import plots
from realestate_spiders.spiders.listings.base import IndexLink, ListingSpider
from realestate_spiders.spiders.listings.fields import (
    lt_point,
    number,
    plot_ares,
    price_reading,
    town_name,
    whole_number,
    year,
)
from realestate_spiders.spiders.listings.text import clean_lines

# "79.98 m²", "11.03 a", "54.38 a": the dot is this site's decimal mark (the per-area prices,
# which are never read, use a comma).
DECIMAL_MARK = "."
AD_ID = re.compile(r"-(\d+)/?$")
# "Kretingos r. sav.", "Marijampolės sav.", "Klaipėdos m. sav.": the heading's last part.
MUNICIPALITY = re.compile(r"(\S+(?:\s+[rm]\.)?\s+sav\.)\s*$")
# A part of the heading that names a street, as written ("Kretingos g."): anything else that
# stands alone before the district is the settlement ("Jokūbavo k.").
STREET = re.compile(r"\s(?:g|pr|al|skg|pl|tak|kel|aklg)\.$|(?:gatvė|prospektas|alėja)$", re.I)
# The kind words as the object-type line writes them, lower case. Both were read on real
# pages on 2026-12-05; no other kind word was ever shown.
HOUSE_KINDS = frozenset({"namas"})
PLOT_KINDS = frozenset({"sklypai"})
# Where the sale ads of each scan live (read on the saved district lists, 2026-12-05).
SALE_PATHS = {"house": "/namai-pardavimui/", "plot": "/sklypai/"}
# The static-map slide's marker: `markers=icon:<url>|<lat>,<lon>`.
PIN = re.compile(r"markers=[^|]*\|(-?\d+(?:\.\d+)?),(-?\d+(?:\.\d+)?)")
# What the site prints on a list that found nothing.
NOTHING_FOUND = "Skelbimų pagal Jūsų paieškos kriterijus neradome"
FEATURES_HEADING = re.compile(r"<h4>\s*Ypatumai\s*</h4>(.*)</div>\s*$", re.S)


def _words(text: str) -> str:
    return " ".join(text.split())


class RemaxSpider(ListingSpider):
    name = "remax"
    allowed_domains = ["remax.lt"]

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
        # Sale or rent rests on the list's `type=` filter alone, and a house page says "Namas"
        # either way. The link path is the one other sale marker: a card off this scan's sale
        # path is seen and counted but not followed. One on no sale path this spider knows (a
        # rental, or a path the site renamed) is not expected on a sale list: it is logged, so
        # a renamed path does not go unseen.
        sale_path = SALE_PATHS[self.target]
        known_paths = tuple(SALE_PATHS.values())
        for card in response.css("div.items-list > div.list-item"):
            href = (card.css("a.list-item__link::attr(href)").get() or "").split("#")[0].strip()
            ad_path = urlsplit(href).path
            if not AD_ID.search(ad_path):
                continue
            if not ad_path.startswith(known_paths):
                self.logger.warning(
                    "The card %s on %s is on no sale path this spider knows: not followed",
                    href,
                    response.url,
                )
            yield IndexLink(response.urljoin(href), follow=ad_path.startswith(sale_path))

    @staticmethod
    def _result_count(response: Response) -> int | None:
        """The "Paieškos rezultatai: N" number."""
        return whole_number(response.css("span.search-results-label strong::text").get())

    def site_says_none(self, response: Response) -> bool:
        """A count of 0 and the site's own sentence in the list's place."""
        sentence = _words(" ".join(response.css("div.items-list p::text").getall()))
        return self._result_count(response) == 0 and sentence == NOTHING_FOUND

    def is_last_page(self, response: Response) -> bool:
        """With a pager: the page asked for is the one marked `span.current` and no `next` or
        `last` link is offered. Without one the site draws a single page (the pager is not
        drawn then), and the walk is at its end when it has seen as many ads as the page's
        count says. Neither is evidence on its own when the other is missing or disagrees."""
        page = int(response.meta.get("page") or 1)
        pager = response.css("div.pagination")
        if pager:
            current = _words(" ".join(pager.css("span.current::text").getall()))
            return current == str(page) and not pager.css("span.next, span.last")
        return self.count_reached(response, self._result_count(response))

    # --- detail --------------------------------------------------------------------
    def parse_detail(self, response: Response):
        kind_line = _words(" ".join(response.css("div.object-type-location::text").getall()))
        kind = kind_line.split(":", 1)[0].strip()
        heading = " ".join(response.xpath("string(//h1)").get("").split("\n")).strip()
        url_id = AD_ID.search(urlsplit(response.url).path)
        if not kind or not heading or not url_id:
            self.logger.warning("No listing on %s", response.url)
            return

        # The district first: an ad of another district is no concern of this scan, whatever
        # kind it is. A page with no district cannot be judged and is never guessed at.
        found = MUNICIPALITY.search(heading)
        if not found:
            self.logger.error("No district in the heading of %s: the layout changed?", response.url)
            return
        municipality = _words(found[1])
        if municipality != SCAN_AREA.municipality:
            self.logger.info("Skipping %s: it is in %s", response.url, municipality)
            self.crawler.stats.inc_value("nt/details_skipped")
            return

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
                    "Unknown object kind %r on %s: add it to the kinds in remax.py",
                    kind,
                    response.url,
                )
            return

        street, settlement = self._place(heading[: found.start()])
        facts = self._facts(response)
        description, features = self._text_and_features(response)

        item = ListingItem(
            url=response.url,
            source=self.name,
            source_id=url_id.group(1),
            title=", ".join(part for part in (kind, street, settlement) if part),
            description=clean_lines(description),
            price=price_reading(
                response.css("div.main-content div.object-price:not(.price-per-area)::text").get(),
                decimal_mark=DECIMAL_MARK,
            ),
            property_type=self.target,
            listing_type="sale",
            plot_area_ares=self._plot_size(facts, is_plot_page),
            address=", ".join(part for part in (street, settlement, municipality) if part),
            city=town_name(settlement),
            municipality=municipality,
            photo_urls=self._photos(response),
            raw_data={"facts": facts, "kind": kind},
            scraped_at=datetime.now(UTC).isoformat(),
        )
        point = self._pin(response)
        if point:
            item["latitude"], item["longitude"] = point
            item["location_precision"] = "street" if street else "city"
        if is_plot_page:
            item["raw_data"].update(plots.land_facts(None, features))
            yield item
            return

        if features is not None:
            item["raw_data"]["features"] = features
        item["area_sqm"] = number(facts.get("Plotas"), decimal_mark=DECIMAL_MARK)
        item["rooms"] = whole_number(facts.get("Kambarių sk."))
        item["year_built"] = year(facts.get("Statybos metai"))
        yield item

    @staticmethod
    def _place(head: str) -> tuple[str, str]:
        """(street, settlement) from the heading's parts before the district: parts are set off
        by runs of spaces; one part alone is a street when it is written like one."""
        parts = [_words(part) for part in re.split(r"\s{2,}", head.strip()) if part.strip()]
        if len(parts) >= 2:
            return parts[0], parts[1]
        if parts and STREET.search(parts[0]):
            return parts[0], ""
        return "", parts[0] if parts else ""

    @staticmethod
    def _facts(response: Response) -> dict[str, str]:
        """The `Label <strong>value</strong>` cells of the attribute table. The first value of a
        label stands; a cell with no value is left out."""
        facts: dict[str, str] = {}
        for cell in response.css("table.object-atributes__table td"):
            label = _words(" ".join(cell.xpath("./text()").getall())).rstrip(":").strip()
            value = _words(" ".join(cell.xpath("./strong//text()").getall()))
            if label and value and label not in facts:
                facts[label] = value
        return facts

    @staticmethod
    def _plot_size(facts: dict[str, str], is_plot_page: bool) -> float | None:
        """A plot's own size is "Plotas" (ares); a house's plot is "Sklypo plotas". Both are in
        ares unless the cell names another unit."""
        text = facts.get("Plotas") if is_plot_page else facts.get("Sklypo plotas")
        return plot_ares(text, decimal_mark=DECIMAL_MARK, default_unit="a")

    @staticmethod
    def _text_and_features(response: Response) -> tuple[list[str], list[str] | None]:
        """The description's lines, and the feature list under "Ypatumai" (None when the page
        has no such heading). `<br>` and paragraph ends are the line breaks."""
        raw = (
            response.xpath(
                '//div[contains(@class, "main-content")]'
                '//div[contains(concat(" ", normalize-space(@class), " "), " simple-content ")]'
            ).get()
            or ""
        )

        def plain(markup: str) -> str:
            # The page's own line ends are layout (a `<br />` is followed by one): only the
            # `<br>` and `</p>` make lines.
            markup = re.sub(r"\s*\n\s*", " ", markup)
            return html.unescape(re.sub(r"<[^>]+>", "", re.sub(r"<br\s*/?>|</p>", "\n", markup)))

        match = FEATURES_HEADING.search(raw)
        features = plots.split_features(plain(match[1])) if match else None
        text = plain(raw.split("<h4", 1)[0])
        return [line.strip() for line in text.split("\n")], features

    @staticmethod
    def _photos(response: Response) -> list[str]:
        """The gallery's full-size links, each once. The map slide's link is `#`."""
        hrefs = response.css(
            'div.detailed-object__media a[data-fancybox][href^="http"]::attr(href)'
        ).getall()
        return list(dict.fromkeys(h.strip() for h in hrefs))

    @staticmethod
    def _pin(response: Response) -> tuple[float, float] | None:
        """The marker of the static-map slide, when it lies inside Lithuania."""
        style = response.css("div.detailed-object__media a[data-map-slide] div::attr(style)").get()
        match = PIN.search(style or "")
        return lt_point(match[1], match[2]) if match else None
