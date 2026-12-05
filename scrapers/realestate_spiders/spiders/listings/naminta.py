"""Naminta (naminta.lt): a Klaipėda agency's own site, plain HTML (webmod platform).

The district filter is a POST form (`select_tipe`, `select_savival`), and the site keeps the
answer in the session: the form redirects to `/lt/paieskos-rezultatai`, and `/psl=N` of that
address is page N of the search of the cookie. The list cards name no district ("Namas,
Kretinga"), so walking the whole list and picking the district's cards by their address is not
possible; the search is the filter. A start URL in the registry therefore names the form's
fields (`select_tipe=11&select_savival=127`: "Namai" in "Kretingos r. sav."); page 1 is that
form posted, the later pages are GETs with the same cookie jar, one jar per walk.

Because a lost session shows another list (the whole site, say), every results page echoes the
filter it was drawn for in its own script (`var session_area="127"`, `nta_type_search = "11"`)
and the spider reads nothing from a page whose echo is not the walk's: an error, no links, the
walk fails or is empty and so never complete.

"Namai" (type 11) holds the homesteads and the garden houses too: the district's own sodybos (14)
and sodai (15) searches, 23 and 19 ads on 2026-12-05, were both found inside the 84 of type 11
(they are 14 and 15 of the same form, the site's own data-t2 count for the district is 84). The
plot scan is type 12 (47 plots).

Index page: 25 cards (`a.second_menu2`, the ad link in its `href`: `/lt/objektai/<id>-<slug>`), a
pager `div.object_pages` of numbered links (the current page `object_page_active`, a dead
"..." link when the list is long). A list of fewer than a page draws no pager at all (19 and 23
cards saved), so a first page of fewer than 25 cards with no pager is the whole list; a full page
with no pager says nothing and the walk goes on. A search that found nothing says "Objektų
nerasta" under the results heading (premises in the district, saved 2026-12-05).

Ad page: `h1.object_title` ("Kretinga, Laumės g. <span>Sklypas pardavimui</span>": the span is the
object kind, read for "Namas", "Sodyba", "Sklypas"); a two-column table of facts ("Skelbimo ID",
"Adresas", "Savivaldybė", "Plotas" in square metres, "Sklypo plotas" in ares, "Kambarių skaičius",
"Aukštų" (no colon), "Namo tipas", "Šildymas", "Būklė", "Pastatymo metai", "Sodų bendrija",
"Sklypo paskirtis" on plots); the price ("165000€") and the description. The decimal mark is the
dot ("8.6 a.", "1104.65 /a."). Not on the page: a map pin, a structured utility list, a sold or
reserved mark. The broker's box (name, phone, e-mail) and the "Panašūs skelbimai" strip are not
read. The ad's own "Savivaldybė" must be the scan area's, or the ad is not stored.

Usage:
    scrapy crawl naminta
    scrapy crawl naminta -a max_pages=1
    scrapy crawl naminta -a target=plot
"""

from __future__ import annotations

import html
import re
from collections.abc import Iterator
from datetime import UTC, datetime
from urllib.parse import parse_qsl, urljoin, urlsplit, urlunsplit

from apps.listings.sources import SCAN_AREA
from scrapy.http import FormRequest, Request, Response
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
    town_name,
    whole_number,
    year,
)
from realestate_spiders.spiders.listings.text import clean_lines

# "8.6 a.", "1755.32 €/m²": the dot is this site's decimal mark (every structured row is read
# from saved ad pages; none uses a comma).
DECIMAL_MARK = "."
SITE = "https://www.naminta.lt/"
# Where the form's answer is shown; page N is `/psl=N`.
RESULTS_URL = "https://www.naminta.lt/lt/paieskos-rezultatai"
# Cards on a full results page (25 on every page but the last of the saved searches).
PAGE_SIZE = 25
# The ad page's kind ("Namas pardavimui" with its tail cut), lower case, as read on 2026-12-05
# from the district's ads. Any other kind is logged as an error and skipped: never a guess.
HOUSE_KINDS = frozenset({"namas", "sodyba"})
PLOT_KINDS = frozenset({"sklypas"})
RESULTS_HEADING = "Paieškos rezultatai"
NOTHING_FOUND = "Objektų nerasta"
AD_LINK = re.compile(r"/lt/objektai/(\d+)-")
ECHO_AREA = re.compile(r'var\s+session_area\s*=\s*"([^"]*)"')
ECHO_TYPE = re.compile(r'nta_type_search\s*=\s*"([^"]*)"')
# The other filter variables the results page echoes: the district's own search has none set.
# The values are what every saved district page shows (houses, plots, a short list, an empty one).
ECHO_NARROWING = {"session_city": "", "session_street": "", "session_miesto_rajon": "0"}
# What the saved pages carry after the card list and the pager: the footer's copyright line. A page
# cut off in its cards has neither the pager nor this, so a short list without it ends nothing.
CLOSING_MARKUP = "footer#footer div.copyright"
FOR_SALE = re.compile(r"\s+pardavimui$", re.IGNORECASE)


class NamintaSpider(ListingSpider):
    name = "naminta"
    allowed_domains = ["naminta.lt"]

    custom_settings = {
        "DOWNLOAD_DELAY": 3,
        "CONCURRENT_REQUESTS_PER_DOMAIN": 1,
        # The search lives in the session cookie.
        "COOKIES_ENABLED": True,
        "DOWNLOAD_HANDLERS": {
            "http": DOWNLOAD_HANDLERS_BASE["http"],
            "https": DOWNLOAD_HANDLERS_BASE["https"],
        },
    }

    # --- the search ------------------------------------------------------------------
    def _index_request(self, start_url: str, page: int) -> Request:
        """Page 1 is the search form posted (its fields are the start URL's query); the site
        answers with a redirect to the results page. Later pages are that page's `/psl=N`.
        Every request of one walk shares one cookie jar (the session holds the filter)."""
        meta = {"index_url": start_url, "page": page, "cookiejar": start_url}
        common = {
            "callback": self.parse_index,
            "errback": self._index_failed,
            "meta": meta,
            "dont_filter": True,
        }
        if page > 1:
            return Request(f"{RESULTS_URL}/psl={page}", **common)
        parts = urlsplit(start_url)
        form = {**dict(parse_qsl(parts.query)), "select_rajonas": "0", "nta_search": "ieškoti"}
        return FormRequest(urlunsplit(parts._replace(query="")), formdata=form, **common)

    @staticmethod
    def _wanted(response: Response) -> tuple[str, str]:
        """(district, kind) of the search this walk asked for, from its start URL's fields."""
        query = dict(parse_qsl(urlsplit(response.meta.get("index_url", "")).query))
        return query.get("select_savival", ""), query.get("select_tipe", "")

    def _filter_is_ours(self, response: Response) -> bool:
        """Whether the page says it was drawn for this walk's search, the whole district and
        nothing narrower (no city, street or quarter set in the session)."""
        area, kind = ECHO_AREA.search(response.text), ECHO_TYPE.search(response.text)
        if not (area and kind and (area[1], kind[1]) == self._wanted(response)):
            return False
        return all(
            (m := re.search(rf'var\s+{name}\s*=\s*"([^"]*)"', response.text)) and m[1] == value
            for name, value in ECHO_NARROWING.items()
        )

    @staticmethod
    def _later_pages(response: Response) -> bool:
        """Whether the pager links a page after the one asked for."""
        page = int(response.meta.get("page") or 1)
        numbers = response.css("div.object_pages a::text").getall()
        return any(int(t) > page for t in (n.strip() for n in numbers) if t.isdigit())

    # --- index ---------------------------------------------------------------------
    def index_links(self, response: Response) -> Iterator[IndexLink]:
        if not self._filter_is_ours(response):
            self.logger.error(
                "%s was not drawn for the search %s (a lost session shows another list): "
                "no link is followed",
                response.url,
                self._wanted(response),
            )
            return
        cards = response.css("div.main_container a.second_menu2")
        if self._later_pages(response) and len(cards) != PAGE_SIZE:
            # Every page but the last holds PAGE_SIZE cards: this one was cut short (a failed
            # render, say). Its cards are not taken for the page, and the walk fails.
            self.logger.error(
                "%s links a later page but holds %d cards, not %d: no link is followed",
                response.url,
                len(cards),
                PAGE_SIZE,
            )
            return
        for href in cards.css("::attr(href)").getall():
            if AD_LINK.search(href):
                yield IndexLink(response.urljoin(href.strip()))

    def site_says_none(self, response: Response) -> bool:
        """The results heading over "Objektų nerasta" and no card, on a page drawn for this
        walk's search (an empty list of another filter says nothing about this one)."""
        heading = " ".join(response.css("h1.main_container_list_title::text").getall()).strip()
        notice = [t.strip() for t in response.css("div.ssd_container > p::text").getall()]
        return (
            self._filter_is_ours(response)
            and heading == RESULTS_HEADING
            and notice == [NOTHING_FOUND]
            and not response.css("a.second_menu2")
        )

    def is_last_page(self, response: Response) -> bool:
        """With a pager: the page asked for is the one marked `object_page_active` and no link
        names a later page. Without one the site is saying there is a single page (a list of
        fewer than a page draws none), but only on page 1, only when it is short, and only when
        the page carries its closing markup (a page cut off in its cards looks the same): a full
        page with no pager is a redesign, and says nothing. Never on a page drawn for another
        search."""
        if not self._filter_is_ours(response):
            return False
        page = int(response.meta.get("page") or 1)
        pager = response.css("div.object_pages")
        if not pager:
            cards = response.css("a.second_menu2")
            return page == 1 and 0 < len(cards) < PAGE_SIZE and bool(response.css(CLOSING_MARKUP))
        if pager.css("a.object_page_active::text").get("").strip() != str(page):
            return False
        later = [
            int(text.strip()) for text in pager.css("a::text").getall() if text.strip().isdigit()
        ]
        return not any(n > page for n in later)

    # --- detail --------------------------------------------------------------------
    def parse_detail(self, response: Response):
        info = response.css("div.object_info_inline")
        table = info.css("table.object_info_table")
        if len(table) != 1:
            self.logger.warning("No listing on %s", response.url)
            return
        facts = self._facts(table)
        match = AD_LINK.search(response.url)
        source_id = facts.get("Skelbimo ID") or (match.group(1) if match else "")
        if not source_id:
            self.logger.warning("No listing on %s", response.url)
            return

        # The scan's own search found it, but the page names its kind and its district.
        heading = " ".join(response.css("h1.object_title span::text").getall()).strip()
        kind = FOR_SALE.sub("", heading)
        is_plot_page = self.target == plots.PROPERTY_TYPE
        if kind == heading or kind.lower() not in HOUSE_KINDS | PLOT_KINDS:
            # Not "<kind> pardavimui" (a rental, say) or a kind never shown: never a guess. An
            # error makes the run partial, so a person adds the kind.
            self.logger.error(
                "Unknown object kind %r on %s: add it to the kinds in naminta.py",
                heading,
                response.url,
            )
            return
        if kind.lower() not in (PLOT_KINDS if is_plot_page else HOUSE_KINDS):
            self.logger.info(
                "Skipping %s: a %r page on the %s scan", response.url, heading, self.target
            )
            self.crawler.stats.inc_value("nt/details_skipped")
            return
        district = facts.get("Savivaldybė", "")
        if not district.endswith(" sav."):
            # The search chose the district, so a row that is missing or written another way is
            # the page drifting, not an ad outside the scan. Not counted as a skip: counted skips
            # would let a scan with every ad turned away read as ok with nothing stored.
            self.logger.error(
                "No district in the form of %r on %s (got %r): the page changed",
                SCAN_AREA.municipality,
                response.url,
                district,
            )
            return
        if district != SCAN_AREA.municipality:
            self.logger.warning(
                "Skipping %s: its district is %r, not %r",
                response.url,
                facts.get("Savivaldybė"),
                SCAN_AREA.municipality,
            )
            self.crawler.stats.inc_value("nt/details_skipped")
            return

        parts = [p.strip() for p in facts.get("Adresas", "").split(",") if p.strip()]
        item = ListingItem(
            url=response.url,
            source=self.name,
            source_id=source_id,
            title=", ".join([kind, *parts]),
            description=clean_lines(self._description_lines(info)),
            price=price_reading(
                " ".join(info.css("span.object_price b::text").getall()),
                decimal_mark=DECIMAL_MARK,
            ),
            property_type=self.target,
            listing_type="sale",
            plot_area_ares=plot_ares(facts.get("Sklypo plotas"), decimal_mark=DECIMAL_MARK),
            address=", ".join([*parts, SCAN_AREA.municipality]),
            city=town_name(parts[0]) if parts else "",
            municipality=SCAN_AREA.municipality,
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
        floors = whole_number(facts.get("Aukštų"))
        if floors:
            item["total_floors"] = floors
        if facts.get("Šildymas"):
            item["heating_type"] = facts["Šildymas"]
        yield item

    @staticmethod
    def _facts(table: Selector) -> dict[str, str]:
        """The two-cell rows of the facts table: "Savivaldybė:" | "Kretingos r. sav.". The
        label of the floors row has no colon. Only this table is read: the broker's box and the
        similar-ads strip are other elements."""
        facts: dict[str, str] = {}
        for row in table.css("tr"):
            cells = row.css("td")
            if len(cells) != 2:
                continue
            label = " ".join(cells[0].xpath(".//text()").getall()).strip().rstrip(":").strip()
            value = " ".join(" ".join(cells[1].xpath(".//text()").getall()).split())
            if label:
                facts[label] = value
        return facts

    @staticmethod
    def _description_lines(info: Selector) -> list[str]:
        """The paragraph under "Aprašymas" (the first description title; the second one is the
        broker's box, which is not read). Its `<br>` are the line breaks."""
        raw = info.xpath('.//span[@class="object_description_title"][1]/following-sibling::p[1]')
        text = raw.get() or ""
        text = html.unescape(re.sub(r"<[^>]+>", "", re.sub(r"<br\s*/?>", "\n", text)))
        return text.split("\n")

    @staticmethod
    def _photos(response: Response) -> list[str]:
        """The gallery's links (the top photo is in it twice), each once. The links are
        relative to the site root (the page has a `<base>`)."""
        hrefs = response.css('div.object_info_inline2 a[data-lightbox="gallery"]::attr(href)')
        return [urljoin(SITE, h.strip()).replace(" ", "%20") for h in dict.fromkeys(hrefs.getall())]
