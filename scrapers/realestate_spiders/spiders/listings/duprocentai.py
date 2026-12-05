"""Du procentai (duprocentai.lt): a low-commission agency's own site, plain HTML (WordPress with the
Essential Real Estate plugin and Elementor).

The list is `/skelbimai/`, and `?state=<slug>` is its "Savivaldybė" filter: `state=kretingos-raj`
is "Kretingos r. sav." (one ad on 2026-12-05, of 251 on the whole site). Both scans walk that one
list, with no object-type filter, so a plot is in it too, and the ad page's own type terms say
what each ad is: the house scan keeps houses (also homesteads, garden houses, parts of a house,
semi-detached houses), the plot scan keeps plots, and flats, garages, premises and rentals are
skipped. A walk per type (`type=`) would end "empty" for every type the district has no ad of,
and a scan with such a walk is never complete, so its removed ads would never be told.

The state filter is the district filter, and it is not complete: 13 of the 49 cards on three
saved list pages carry no state at all, so an ad of Kretinga district filed without one is not
found through it. Not measured further (see scrapers/recon/SITES.md).

Index page: the results block `div.ere-archive-property`, its heading `NT skelbimai (N)` states
the count, 21 cards a page (`div.ere-item-wrap`, the ad link `/skelbimas/<slug>/`), pages are
`/skelbimai/page/N/?state=...` (the filter stays in the query). The pager
(`div.paging-navigation`, the current page `span.page-numbers.current`, the arrow to the next
`a.next`) is drawn only when there is more than one page: the list of the district has one
card and none. So a page is the last when its pager marks it as the current page with no next
link and no later number, or, with no pager, when the walk has seen as many cards as the
heading's count. A search that finds nothing says "(0)" and has a `div.item-not-found` notice
(`site_says_none`).

Ad page: an Elementor template. The container `div.elementor-location-single` carries the
site's own taxonomy as classes: `property-type-<slug>` (the kind: "Sodyba", "Namai
pardavimui", "Sklypas", "Butas", ... and the odd feature such as "Geoterminis šildymas"; an ad
can carry several), `property-state-<slug>` and `property-city-<slug>` (both missing on many
ads). The facts are rows of a label (`p`) and a value (`span.elementor-post-info__item`) in
`div.info-post-container` and `div.post-info-container-right`, drawn twice (desktop, mobile)
with different rows filled, so the first non-empty value of a label wins: "Plotas" in square
metres, "Sklypo plotas" in ares ("14.34 a": the decimal mark is a full stop), "Kambarių sk." or
"Kambariai", "Statybos metai", "Namo tipas" (a house's building material, a plot's land
purpose), "Ypatybės" (the feature terms). The price is `div.sale-price`. The map link
(`maps.google.com/maps?q=<street>, <place>`) is the address; the map embed is a Sydney default
unless the ad has a pin. The broker's signature closes the description and the broker's box
follows the content (an Elementor `loop-item` template): neither is read, and
the agency's standing text is cut here.

Usage:
    scrapy crawl duprocentai
    scrapy crawl duprocentai -a max_pages=1
    scrapy crawl duprocentai -a target=plot
"""

from __future__ import annotations

import html
import re
from collections.abc import Iterator
from datetime import UTC, datetime
from urllib.parse import parse_qs, urljoin, urlsplit, urlunsplit

from apps.listings.sources import SCAN_AREA
from scrapy.http import Response
from scrapy.selector import Selector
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

# "14.34 a", "50.62 a" in the cards and ad pages: a full stop is this site's decimal mark.
DECIMAL_MARK = "."
# The text blocks of the description: paragraphs, and list items that hold no paragraph or list
# of their own (a wrapped one is read through its `<p>`), in document order.
BLOCKS = ".//p | .//li[not(.//p) and not(.//li)]"
# What marks a block as the broker's signature: a mail or phone link, or the address as the
# site's CDN serves it (a link to /cdn-cgi/l/email-protection, a `data-cfemail` hex, the class
# `__cf_email__`), on a link or on the span inside it.
CONTACT_LINKS = (
    'a[href^="mailto:"], a[href^="tel:"], a[href*="/cdn-cgi/l/email-protection"], '
    "[data-cfemail], .__cf_email__"
)
# The site's own "Savivaldybė" slug of Kretingos r. sav. (the `state=` of every start URL).
DISTRICT_STATE = "kretingos-raj"
# The site's type terms (the slugs of its search form's "Objekto tipas", read on 2026-12-05), by
# what they say the ad is. Only "sodyba" and "namai-pardavimui" (with the feature term
# "geoterminis-sildymas") and "sklypas" were read on ad pages; the others are the form's own
# words (saved in tests/fixtures/duprocentai_search_form_types.html: "namas-gyvenamasis" is
# labelled "Namai nuomai", so it is rent), and the ones whose meaning the form does not settle
# ("namo-projektas") are not here.
HOUSE_TERMS = frozenset(
    {"namai-pardavimui", "sodyba", "sodo-namas", "namo-dalis", "sublokuotas-namas"}
)
PLOT_TERMS = frozenset({"sklypas"})
OTHER_TERMS = frozenset({"butas", "garazai-pardavimui", "sandeliavimo-patalpos"})
RENT_TERMS = frozenset(
    {"butai-nuomai", "trumpalaike-nuoma", "garazai-nuomai", "namas-gyvenamasis", "patalpos-nuomai"}
)
# Terms of the same taxonomy that say nothing about the kind (seen on the saved homestead).
FEATURE_TERMS = frozenset({"geoterminis-sildymas"})
KIND_TERMS = {
    **dict.fromkeys(HOUSE_TERMS, "house"),
    **dict.fromkeys(PLOT_TERMS, "plot"),
    **dict.fromkeys(OTHER_TERMS, "other"),
    **dict.fromkeys(RENT_TERMS, "rent"),
}
NONE_NOTICE = "nerastas nei vienas skelbimas"
PAGE_IN_PATH = re.compile(r"/page/(\d+)/?")
AD_ID = re.compile(r"Skelbimo Nr\.\s*(\d+)")
# The agency's name in a line: its promo ("NT agentūra "DU PROCENTAI" 2% siūlo!"), its standing
# offer of consultations and its web address. Not about the property.
AGENCY = re.compile(r"du\s*procentai", re.IGNORECASE)


class DuprocentaiSpider(ListingSpider):
    name = "duprocentai"
    allowed_domains = ["duprocentai.lt"]

    custom_settings = {
        "DOWNLOAD_DELAY": 3,
        "CONCURRENT_REQUESTS_PER_DOMAIN": 1,
        "DOWNLOAD_HANDLERS": {
            "http": DOWNLOAD_HANDLERS_BASE["http"],
            "https": DOWNLOAD_HANDLERS_BASE["https"],
        },
    }

    def page_url(self, start_url: str, page: int) -> str:
        """`/skelbimai/page/N/?state=...`: the page number is a path segment, and page 1 is the
        start URL itself."""
        parts = urlsplit(start_url)
        path = PAGE_IN_PATH.sub("", parts.path).rstrip("/") + "/"
        if page > 1:
            path += f"page/{page}/"
        return urlunsplit(parts._replace(path=path))

    # --- index ---------------------------------------------------------------------
    def index_links(self, response: Response) -> Iterator[IndexLink]:
        for card in response.css("div.ere-archive-property div.ere-item-wrap"):
            href = card.css('a[href*="/skelbimas/"]::attr(href)').get("").strip()
            if href:
                yield IndexLink(response.urljoin(href))

    @staticmethod
    def _count(response: Response) -> int | None:
        """The result count the list's heading states: "NT skelbimai (1)"."""
        heading = " ".join(response.css("div.ere-archive-property h2 sub::text").getall())
        match = re.fullmatch(r"\s*\((\d+)\)\s*", heading)
        return int(match.group(1)) if match else None

    def site_says_none(self, response: Response) -> bool:
        """A count of 0 and the site's notice that no ad was found, on a page with no card."""
        notice = " ".join(
            response.css("div.ere-archive-property div.item-not-found ::text").getall()
        )
        return (
            self._count(response) == 0
            and NONE_NOTICE in " ".join(notice.lower().split())
            and not response.css("div.ere-archive-property div.ere-item-wrap")
        )

    def is_last_page(self, response: Response) -> bool:
        """With a pager: the page asked for is the one marked current, with no next arrow and
        no later number. Without one the site is saying there is a single page (it draws none
        then), and the evidence is the heading's count, reached by the cards of the walk."""
        page = int(response.meta.get("page") or 1)
        pager = response.css("div.paging-navigation")
        if not pager:
            return self.count_reached(response, self._count(response))
        if pager.css("span.page-numbers.current::text").get("").strip() != str(page):
            return False
        if pager.css("a.next"):
            return False
        later = [
            int(match.group(1))
            for href in pager.css("a.page-numbers::attr(href)").getall()
            if (match := PAGE_IN_PATH.search(href))
        ]
        return not any(n > page for n in later)

    # --- detail --------------------------------------------------------------------
    def parse_detail(self, response: Response):
        page = response.css("div.elementor-location-single")
        match = AD_ID.search(" ".join(page.css("::text").getall()))
        if len(page) != 1 or not match:
            self.logger.warning("No listing on %s", response.url)
            return
        source_id = match.group(1)

        classes = (page.attrib.get("class") or "").split()
        terms = [
            c.removeprefix("property-type-") for c in classes if c.startswith("property-type-")
        ]
        states = [
            c.removeprefix("property-state-") for c in classes if c.startswith("property-state-")
        ]
        cities = [
            c.removeprefix("property-city-") for c in classes if c.startswith("property-city-")
        ]
        if states and DISTRICT_STATE not in states:
            # The list is filtered by district; a page that says another one is not stored.
            self.logger.warning("Skipping %s: the page's state is %s", response.url, states)
            self.crawler.stats.inc_value("nt/details_skipped")
            return

        kind = self._kind(response.url, terms)
        if kind is None:
            return
        is_plot_page = self.target == plots.PROPERTY_TYPE
        if kind != (plots.PROPERTY_TYPE if is_plot_page else "house"):
            self.logger.info("Skipping %s: a %r ad on the %s scan", response.url, kind, self.target)
            self.crawler.stats.inc_value("nt/details_skipped")
            return

        facts = self._facts(page)
        place = " ".join(
            page.css("div.skelbimai-links .elementor-post-info__terms-list-item::text")
            .get("")
            .split()
        )
        item = ListingItem(
            url=response.url,
            source=self.name,
            source_id=source_id,
            title=" ".join(page.css(".post-title h1::text").get("").split()),
            description=self._description(page),
            price=price_reading(
                " ".join(
                    page.css("div.sale-price span.elementor-post-info__item::text").get("").split()
                ),
                decimal_mark=DECIMAL_MARK,
            ),
            property_type=self.target,
            listing_type="sale",
            plot_area_ares=plot_ares(facts.get("Sklypo plotas"), decimal_mark=DECIMAL_MARK),
            address=self._address(response, place),
            city=town_name(place),
            municipality=SCAN_AREA.municipality,
            photo_urls=self._photos(response),
            raw_data={
                "facts": facts,
                "kind_terms": terms,
                "state": states[0] if states else "",
                "city_term": cities[0] if cities else "",
            },
            scraped_at=datetime.now(UTC).isoformat(),
        )
        point = self._pin(response)
        if point:
            item["latitude"], item["longitude"] = point
        if is_plot_page:
            features = self._features(page)
            item["raw_data"].update(plots.land_facts(facts.get("Namo tipas"), features))
            yield item
            return

        item["area_sqm"] = number(facts.get("Plotas"), decimal_mark=DECIMAL_MARK)
        item["rooms"] = whole_number(facts.get("Kambarių sk.") or facts.get("Kambariai"))
        item["year_built"] = year(facts.get("Statybos metai"))
        item["building_type"] = BUILDING_TYPE_MAP.get(facts.get("Namo tipas", "").lower(), "")
        floors = whole_number(facts.get("Aukštų sk."))
        if floors:
            item["total_floors"] = floors
        yield item

    def _kind(self, url: str, terms: list[str]) -> str | None:
        """ "house", "plot", "other" or "rent" from the ad's own type terms, or None after an
        error: no kind term, a term never seen, or terms of two kinds. Never a guess; an error
        makes the run partial on /scans, so a person adds the term."""
        unknown = [t for t in terms if t not in KIND_TERMS and t not in FEATURE_TERMS]
        if unknown:
            self.logger.error(
                "Unknown type term %s on %s: add it to the terms in duprocentai.py", unknown, url
            )
            return None
        kinds = {KIND_TERMS[t] for t in terms if t in KIND_TERMS}
        if len(kinds) > 1:
            self.logger.error("Terms of more than one kind %s on %s", terms, url)
            return None
        if not kinds:
            self.logger.error("No type term on %s (the page names %s)", url, terms)
            return None
        return kinds.pop()

    @staticmethod
    def _facts(page: Selector) -> dict[str, str]:
        """The label/value rows of the page. They are drawn twice with different rows filled,
        so the first non-empty value of a label stands; a label with no value anywhere is
        kept with ""."""
        facts: dict[str, str] = {}
        boxes = page.css("div.info-post-container, div.post-info-container-right")
        for box in boxes:
            label = " ".join(box.css(".elementor-widget-text-editor p::text").getall()).strip()
            if not label:
                continue
            values = []
            for value in box.css("span.elementor-post-info__item"):
                terms = value.css(".elementor-post-info__terms-list-item::text").getall()
                text = ", ".join(t.strip() for t in terms) or " ".join(value.css("::text").getall())
                values.append(" ".join(text.split()))
            facts[label] = facts.get(label) or ", ".join(v for v in values if v)
        return facts

    @staticmethod
    def _features(page: Selector) -> list[str] | None:
        """The "Ypatybės" terms (features), each once; None when the page has no such widget."""
        widgets = page.css("div.remove-commas")
        if not widgets:
            return None
        terms = widgets[0].css(".elementor-post-info__terms-list-item::text").getall()
        return [t.strip() for t in dict.fromkeys(terms) if t.strip()]

    @staticmethod
    def _description(page: Selector) -> str:
        """The description widget's paragraphs and bare list items, in document order, as lines
        (`<br>` is a line break). A block with a mail, phone or Cloudflare-protected address
        link is the broker's signature and goes whole; a line naming the agency goes;
        `clean_lines` cuts what contact data is left."""
        widget = page.css("div.elementor-widget-theme-post-content")[:1]
        lines: list[str] = []
        for block in widget.xpath(BLOCKS):
            if block.css(CONTACT_LINKS):
                continue
            raw = re.sub(r"<br\s*/?>", "\n", block.get())
            text = html.unescape(re.sub(r"<[^>]+>", "", raw))
            lines += [
                line.strip()
                for line in text.split("\n")
                if line.strip() and not AGENCY.search(line)
            ]
        return clean_lines(lines)

    @staticmethod
    def _address(response: Response, place: str) -> str:
        """`street, place, district` for the geocoder. The ad page's map link is the street and
        the place ("Ilgoji g. 5, Laukžemės k."); without one the place alone. The page names
        no district in words, the list was the scan area's, so it is added."""
        href = response.css('a[href*="maps.google.com/maps?q="]::attr(href)').get("")
        located = (parse_qs(urlsplit(href).query).get("q") or [""])[0].strip() or place
        parts = [located] if located else []
        if SCAN_AREA.municipality not in parts:
            parts.append(SCAN_AREA.municipality)
        return ", ".join(parts)

    @staticmethod
    def _pin(response: Response) -> tuple[float, float] | None:
        """The map embed's `q=lat,lon`. An ad with no pin shows the plugin's default point
        (Sydney), which `lt_point` turns down."""
        src = response.css('iframe[src*="google.com/maps/embed"]::attr(src)').get("")
        found = (parse_qs(urlsplit(html.unescape(src)).query).get("q") or [""])[0]
        lat, _, lon = found.partition(",")
        return lt_point(lat, lon)

    @staticmethod
    def _photos(response: Response) -> list[str]:
        """The gallery's full-size links, each once (the thumbnail strip is the same pictures
        and has no links)."""
        hrefs = response.css("div.swiper-skelb a.swiper-slide::attr(href)").getall()
        return [urljoin(response.url, h.strip()) for h in dict.fromkeys(hrefs) if h.strip()]
