"""NT Komanda (ntkomanda.lt): a Klaipeda-region agency's own site, a Next.js app on Vercel.

The lists filter in the browser. Every list page (`/paieska/namai-kotedzai`, `/paieska/sklypai`,
`/paieska` for flats) is server-rendered with the first 20 cards of its tab, and its Next.js
payload (`self.__next_f.push([1,"..."])`, a JS string that holds the RSC stream) carries
`"listings":[...]`: every ad of the agency, all three kinds, whatever the tab (357 on
2026-12-05: 283 flats, 63 houses, 11 plots). There is no district parameter and no JSON endpoint
the page calls; the payload is the data. So each scan makes one request for its tab's page,
reads the payload, keeps the ads whose `type` is the tab's, and follows only those in Kretinga
district: their `city` is "Kretingos raj. sav." (villages) or "Kretingos m. sav." (the town).
The others are yielded as links that are not followed (seen, not fetched).

The walk ends by the page's own count: the tab prints "63 skelbimai" (twice), the number of
its ads sold ones included, and the payload held that many of the tab's ads. A count that is
missing, repeated with two values, or not equal to what was read says nothing (the walk then
asks for `?page=2`, gets the same page and is marked failed: never complete). The site has no
pager; the 20 cards of the page are a client-side window on the payload.

Ad page (`/nt/namai-kotedzai/<slug>`, `/nt/sklypai/<slug>`): the breadcrumb's second link is
the object kind ("Namai ir sodybos", "Sklypai"); `h1` the title and the next `p` the address
line ("Kretingos raj. sav., Darbėnai": municipality, then a settlement and/or a street; in the
town a neighbourhood: "Kretingos m. sav., Centras, Savanorių g."); fact boxes are `div`s with
two `div`s, value first and label second ("6" / "Kambariai", "139.8 m²" / "Plotas", "39 a" /
"Sklypas", "1980" / "Statybos metai", "Kietu kuru" / "Šildymas", "Gyvenamieji namai" / "Namo
tipas", "Įrengtas" / "Būklė", plots: "Namų statybai" / "Paskirtis"); the description is the
`div` after `h2` "Aprašymas"; the price is the `p` after "Kaina" in the `aside`. A sold or
reserved ad wears a badge ("Parduotas", "Rezervuotas") in the photo gallery, and the list says
the same in the card's `status`. Photos are next/image links (`/_next/image?url=<source>`):
the source URL is read from the `url` parameter, only in the gallery (the "similar ads" strip
carries other ads' photos). Not on the page: a map pin (the payload has one on some ads),
floors (payload `floorCount`), a district, an energy class. The broker's box is not read, and
the agency's standing sentences are cut from the description.

The decimal mark is a dot ("139.8 m²", "6.5 a").

Usage:
    scrapy crawl ntkomanda
    scrapy crawl ntkomanda -a target=plot
"""

from __future__ import annotations

import html
import json
import re
from collections.abc import Iterator
from datetime import UTC, datetime
from urllib.parse import parse_qs, urlsplit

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
    whole_number,
    year,
)
from realestate_spiders.spiders.listings.text import clean_lines

DECIMAL_MARK = "."
# The two names the site gives Kretinga district: the town and the rest. The ad page's address
# line starts with one of them (the list's `city` is the same string).
DISTRICT_MUNICIPALITIES = frozenset({"Kretingos raj. sav.", "Kretingos m. sav."})
TOWN = "Kretingos m. sav."
# The list tab each scan reads (the payload's `type`) and where that type's ads live.
TAB_TYPES = {"house": "namai", plots.PROPERTY_TYPE: "sklypai"}
AD_FOLDERS = {"namai": "namai-kotedzai", "sklypai": "sklypai"}
# The breadcrumb's second link on an ad page, lower case, read from one ad of each kind on
# 2026-12-05. The agency's flats ("Butai") were never opened: such a heading is an error.
HOUSE_KINDS = frozenset({"namai ir sodybos"})
PLOT_KINDS = frozenset({"sklypai"})
# Sentences the agency puts under every description, the same on all ads: not about the
# property. Matched per line.
BOILERPLATE = re.compile(
    r"^pirkėjams nt\b|sudomino objektas|aprodysime|padėsime sutvarkyti|susisiekite"
    r"|skambinkite dėl bet kokios",
    re.IGNORECASE,
)
# A part of the address line that is a street, not a settlement or a neighbourhood.
STREET = re.compile(
    r"(?:\b(?:g|pr|al|skg|kel|tak|pl)\.|\b(?:gatvė|takas|kelias|alėja|prospektas))$", re.I
)
PUSH = re.compile(r'self\.__next_f\.push\(\[1,("(?:[^"\\]|\\.)*")\]\)')
COUNT = re.compile(r"(\d+)\s*skelbim(?:ai|ų|as)\b")
FACT_LABELS = frozenset(
    {
        "Kambariai",
        "Plotas",
        "Sklypas",
        "Statybos metai",
        "Šildymas",
        "Namo tipas",
        "Būklė",
        "Paskirtis",
    }
)


class NtkomandaSpider(ListingSpider):
    name = "ntkomanda"
    allowed_domains = ["ntkomanda.lt"]

    custom_settings = {
        "DOWNLOAD_DELAY": 3,
        "CONCURRENT_REQUESTS_PER_DOMAIN": 1,
        "DOWNLOAD_HANDLERS": {
            "http": DOWNLOAD_HANDLERS_BASE["http"],
            "https": DOWNLOAD_HANDLERS_BASE["https"],
        },
    }

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        # The payload's entry of each followed ad, by ad URL: its pin, floors and status are
        # not on the ad page.
        self._cards: dict[str, dict] = {}

    # --- index ---------------------------------------------------------------------
    @staticmethod
    def _listings(response: Response) -> list[dict]:
        """The payload's `listings`: every ad of the agency. [] when the page carries none, or
        what is there cannot be read."""
        try:
            text = "".join(json.loads(chunk) for chunk in PUSH.findall(response.text))
            start = text.index('"listings":[') + len('"listings":')
            found, _ = json.JSONDecoder().raw_decode(text, start)
        except ValueError:
            return []
        return [card for card in found if isinstance(card, dict)] if isinstance(found, list) else []

    def index_links(self, response: Response) -> Iterator[IndexLink]:
        tab = TAB_TYPES[self.target]
        for card in self._listings(response):
            slug = card.get("slug")
            if card.get("type") != tab or not isinstance(slug, str) or not slug.strip():
                continue
            url = response.urljoin(f"/nt/{AD_FOLDERS[tab]}/{slug.strip()}")
            in_district = card.get("city") in DISTRICT_MUNICIPALITIES
            if in_district:
                self._cards[url] = card
            yield IndexLink(url, follow=in_district)

    @staticmethod
    def _page_count(response: Response) -> int | None:
        """The "63 skelbimai" the tab prints, when everything that says so says the same."""
        counts = set()
        for element in response.xpath("//p|//span"):
            text = " ".join(element.xpath("string(.)").get("").split())
            if match := COUNT.fullmatch(text):
                counts.add(int(match.group(1)))
        return counts.pop() if len(counts) == 1 else None

    def is_last_page(self, response: Response) -> bool:
        """The list is one page: its payload holds the whole tab. It says so when its own
        printed count equals the ads of the tab read from the payload, on the page asked for."""
        if int(response.meta.get("page") or 1) != 1:
            return False
        total = self._page_count(response)
        return bool(total and total > 0 and self.links_on_walk(response) == total)

    # --- detail --------------------------------------------------------------------
    def parse_detail(self, response: Response):
        title = " ".join(response.css("h1 ::text").getall()).strip()
        source_id = "".join(
            re.findall(
                r"\d+",
                " ".join(response.xpath("//span[contains(., 'Objekto ID')]//text()").getall()),
            )
        )
        if not title or not source_id:
            self.logger.warning("No listing on %s", response.url)
            return

        crumbs = response.css('nav[aria-label="Naršymo kelias"] a')
        kind = " ".join(crumbs[1].css("::text").getall()).strip() if len(crumbs) > 1 else ""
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
                    "Unknown object kind %r on %s: add it to the kinds in ntkomanda.py",
                    kind,
                    response.url,
                )
            return

        parts = self._address_parts(response)
        if not parts or not parts[0].endswith(" sav."):
            # Not a line the spider knows: after a redesign every ad would be "skipped on
            # purpose" and a scan that stores nothing would be recorded ok. An error, not counted.
            self.logger.error(
                "No municipality in the address line of %s (%r): the page changed?",
                response.url,
                parts[:1],
            )
            return
        if parts[0] not in DISTRICT_MUNICIPALITIES:
            # The list already followed only the district's ads; this is the page's own word.
            self.logger.info("Skipping %s: not in the district (%s)", response.url, parts[0])
            self.crawler.stats.inc_value("nt/details_skipped")
            return
        street, settlement = self._place(parts)

        facts = self._facts(response)
        card = self._cards.get(response.url, {})
        item = ListingItem(
            url=response.url,
            source=self.name,
            source_id=source_id,
            title=title,
            description=clean_lines(self._description_lines(response)),
            price=price_reading(self._price(response), decimal_mark=DECIMAL_MARK),
            property_type=self.target,
            listing_type="sale",
            plot_area_ares=plot_ares(facts.get("Sklypas"), decimal_mark=DECIMAL_MARK),
            address=", ".join(p for p in (street, settlement, SCAN_AREA.municipality) if p),
            city=settlement,
            municipality=SCAN_AREA.municipality,
            photo_urls=self._photos(response),
            raw_data={"facts": facts, "kind": kind, "address_parts": parts},
            scraped_at=datetime.now(UTC).isoformat(),
            _status_marks=self._status_marks(response, card),
        )
        if point := lt_point(card.get("lat"), card.get("lng")):
            item["latitude"], item["longitude"] = point
        if is_plot_page:
            item["raw_data"].update(plots.land_facts(facts.get("Paskirtis"), None))
            yield item
            return

        item["area_sqm"] = number(facts.get("Plotas"), decimal_mark=DECIMAL_MARK)
        item["rooms"] = whole_number(facts.get("Kambariai"))
        item["year_built"] = year(facts.get("Statybos metai"))
        item["heating_type"] = facts.get("Šildymas", "")
        floors = whole_number(card.get("floorCount"))
        if floors:
            item["total_floors"] = floors
        yield item

    @staticmethod
    def _address_parts(response: Response) -> list[str]:
        """The line under the title, split at its commas: "Kretingos raj. sav., Darbėnai"."""
        line = " ".join(response.xpath("//h1/following-sibling::p[1]//text()").getall())
        return [part for part in (p.strip(" —-") for p in line.split(",")) if part]

    @staticmethod
    def _place(parts: list[str]) -> tuple[str, str]:
        """(street, settlement) from the address parts after the municipality. The town's
        second part is a neighbourhood ("Centras"), so its settlement is Kretinga itself; in
        the rest it is the village or town ("Darbėnai"); a part ending "g." is a street."""
        rest = parts[1:]
        street = next((p for p in rest if STREET.search(p)), "")
        others = [p for p in rest if p != street]
        if parts[0] == TOWN:
            return street, "Kretinga"
        return street, others[0] if others else ""

    @staticmethod
    def _facts(response: Response) -> dict[str, str]:
        """The fact boxes above the description: two `div`s, value then label."""
        facts: dict[str, str] = {}
        boxes = response.xpath(
            "//h2[normalize-space()='Aprašymas']/preceding::div[count(div)=2 and not(div/*)]"
        )
        for box in boxes:
            value, label = (
                " ".join(d.xpath("string(.)").get("").split()) for d in box.xpath("./div")
            )
            if label in FACT_LABELS and value:
                facts[label] = value
        return facts

    @staticmethod
    def _price(response: Response) -> str:
        return " ".join(
            response.xpath(
                "//aside//p[normalize-space()='Kaina']/following-sibling::p[1]//text()"
            ).getall()
        ).strip()

    @staticmethod
    def _description_lines(response: Response) -> list[str]:
        """The description's paragraphs and bare list items (page order), `<br>` as line
        breaks; the agency's standing sentences are dropped line by line."""
        lines: list[str] = []
        block = response.xpath("//h2[normalize-space()='Aprašymas']/following-sibling::div[1]")
        for paragraph in block.xpath(".//p | .//li[not(.//p)]"):
            raw = re.sub(r"<br\s*/?>", "\n", paragraph.get())
            text = html.unescape(re.sub(r"<[^>]+>", "", raw))
            lines.extend(line.strip() for line in text.split("\n") if line.strip())
        return [line for line in lines if not BOILERPLATE.search(line)]

    @staticmethod
    def _photos(response: Response) -> list[str]:
        """The gallery's source photos, each once, from the next/image links (`?url=<source>`).
        Only the gallery: the "similar ads" strip below holds other ads' photos."""
        urls: list[str] = []
        for src in response.css('div[role="group"] img::attr(src)').getall():
            wrapped = parse_qs(urlsplit(src).query).get("url")
            url = wrapped[0] if wrapped else response.urljoin(src)
            if url.startswith("http") and url not in urls:
                urls.append(url)
        return urls

    @staticmethod
    def _status_marks(response: Response, card: dict) -> list[str]:
        """The badge texts of the gallery ("Rezervuotas", "Parduotas"; the counter "1 / 30" is
        no mark) and the list's own `status` for the ad."""
        marks: list[str] = []
        for span in response.css('div[role="group"] span'):
            text = " ".join(" ".join(span.css("::text").getall()).split())
            if text and not re.search(r"\d", text) and text not in marks:
                marks.append(text)
        status = card.get("status")
        if isinstance(status, str) and status.strip() and status not in marks:
            marks.append(status.strip())
        return marks
