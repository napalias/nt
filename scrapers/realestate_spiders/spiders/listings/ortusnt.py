"""Ortus NT (ortusnt.lt): a Klaipeda agency's own site, WordPress with the Houzez theme, plain HTML.

The site has no district search. What it has is a "state" (a place) on every ad and a list per
place at `/state/<slug>/`: `kretingos-m` (the town) and `kretingos-r` (the district's villages,
Lazdininkai among them). Both scans walk both lists (2 ads on 2026-12-05, both plots, one of them
marked sold), and the ad page's own "Objekto tipas" says what the object is: the house scan keeps
"Namai", "Sodybos" and "Namo dalis", the plot scan keeps "Sklypai", and "Butai" and "Patalpos" are
skipped. A type the spider was never shown is logged as an error and skipped: never a guess. On
2026-12-05 the site had no house in Kretinga district: the house path is read from two ad pages of
Klaipeda district (a "Namai" and a "Sodybos" ad); the tests move them to Kretinga to prove it.

Index page (`/state/<slug>/`, `/state/<slug>/page/N/`): 10 cards a page
(`div.listing-view div.item-listing-wrap`), the ad link in `h2.item-title a`, the card's own address
in `address.item-address` (Nominatim's: "..., Kretingos rajono savivaldybė, ..."; empty on some
ads). The page shows its result count ("22 Objektai", "1 Objektas" in `div.listing-tabs`). A pager
(`ul.pagination`, the current page `li.page-item.active`, a link for every other page) is drawn
only when there is more than one page: the three lists of one page saved on 2026-12-05 have none.
So a page is the last when its pager marks the page asked for as active with no later page, or,
with no pager, when the walk has reached the count. A card whose address names another district is
seen but not followed; one with no address is followed (the list is the district filter).

Ad page: `div.property-title-price-wrap h1` (title), `div.detail-wrap li` rows of
`<strong>Label:</strong> <span>value</span>` ("Kaina", "Objekto plotas" in square metres, "Sklypo
plotas" in ares, "Kambariai", "Statybos metai", "Objekto tipas", "Objekto būklė": the status, one or
more words such as "Naujas skelbimas, Parduodama" or "PARDUOTAS"), the description in
`#property-description-wrap`, the address in `div.page-title-wrap address.item-address` and the
"Apskritis/Šalis" row ("Lazdininkų k., Kretingos r."), the photos in `#lightbox-slider-js`, the map
pin in the script's `houzez_single_property_map` ("lat", "lng", "property_id"). The ad ends with
cards of other ads ("similar"), which carry their own status labels: only the ad's own header
labels (`div.property-labels-wrap`) and status row are read. The agent box (`div.agent-details`:
name, phone) is not read. The numbers are written with a comma for thousands in the price
("24,500€") and a dot for decimals ("83.69 m2", "5.81 a"), so DECIMAL_MARK is a dot; the
descriptions write decimals with a comma and are not read for numbers.

Usage:
    scrapy crawl ortusnt
    scrapy crawl ortusnt -a max_pages=1
    scrapy crawl ortusnt -a target=plot
"""

from __future__ import annotations

import html
import json
import re
from collections.abc import Iterator
from datetime import UTC, datetime
from urllib.parse import urlsplit, urlunsplit

from apps.listings.sources import SCAN_AREA
from scrapy.http import Response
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
    town_name,
    whole_number,
    year,
)
from realestate_spiders.spiders.listings.text import clean_lines

# "47,000€" (a comma groups thousands), "83.69 m2", "5.81 a" (a dot is the decimal): read from the
# structured rows of the saved ad pages. The descriptions use a comma ("83,69 m²") and are text.
DECIMAL_MARK = "."
# "Objekto tipas" as the site writes it (its search form's own words), lower case. "Sklypai",
# "Namai" and "Sodybos" were read on ad pages on 2026-12-05; "Namo dalis", "Butai" and "Patalpos"
# are the form's other options, not seen on an ad page.
HOUSE_KINDS = frozenset({"namai", "sodybos", "namo dalis"})
PLOT_KINDS = frozenset({"sklypai"})
OTHER_KINDS = frozenset({"butai", "patalpos"})
KRETINGOS_WORD = re.compile(r"kretingos\b", re.IGNORECASE)
RESULT_COUNT = re.compile(r"(\d+)\s+Objekt")
PAGE_IN_PATH = re.compile(r"/page/(\d+)/?")
PIN_VARIABLE = re.compile(r"houzez_single_property_map\s*=\s*(\{.*?\});", re.S)
# "Kretingos rajono savivaldybė", "Klaipėdos miesto savivaldybė" in Nominatim's address.
MUNICIPALITY_PART = re.compile(r"^(.+?)\s+savivaldybė$", re.IGNORECASE)
# The "Apskritis/Šalis" row: "Lazdininkų k., Kretingos r." ends with the district.
STATE_DISTRICT = re.compile(r"^(.+?)\s+(?:r|m|raj)\.(?:\s*sav\.)?$", re.IGNORECASE)
POSTAL_CODE = re.compile(r"^\d{4,5}$")
# The agency's standing pitch at the end of its descriptions: not about the property.
BOILERPLATE = re.compile(r"planuojate parduoti|mūsų partneriai taip pat gali", re.IGNORECASE)
STATUS_NEW_CONSTRUCTION = "naujos statybos"
# A word of the ad's own status that starts with "nuom" ("Nuomojama", "Nuomai") or with
# "išnuomoj" ("Išnuomojama": being let): a rental, not a sale. "Išnuomota" (let) is neither, so
# it stays what the availability words make it: sold.
RENTAL_WORD = re.compile(r"(?<!\w)(?:nuom|išnuomoj)", re.IGNORECASE)


def collapse(text: str) -> str:
    return " ".join(text.split())


def in_scan_area(district: str) -> bool:
    """Whether a district's name ("Kretingos rajono", "Kretingos r.", "Kretingos") is the scan
    area's: its first word is "Kretingos" exactly. "Kretingalės" (a village of Klaipeda district)
    and a bare "Kretinga" (the town) are not."""
    return bool(KRETINGOS_WORD.match(district.strip()))


def named_district(address: str, state: str) -> str | None:
    """The district an ad names, or None when it names none: the municipality part of the
    address ("Kretingos rajono savivaldybė") first, else the end of the "Apskritis/Šalis" row
    ("Lazdininkų k., Kretingos r."). The address is the geocoder's, the row is typed by hand."""
    for part in (p.strip() for p in address.split(",")):
        if match := MUNICIPALITY_PART.match(part):
            return match.group(1)
    last = state.split(",")[-1].strip()
    if match := STATE_DISTRICT.match(last):
        return match.group(1)
    return None


class OrtusntSpider(ListingSpider):
    name = "ortusnt"
    allowed_domains = ["ortusnt.lt"]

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
        """Pages are a path: `/state/kretingos-r/page/2/`; page 1 is the list itself."""
        parts = urlsplit(start_url)
        base = PAGE_IN_PATH.sub("", parts.path).rstrip("/")
        path = f"{base}/page/{page}/" if page > 1 else f"{base}/"
        return urlunsplit(parts._replace(path=path, query=""))

    def index_links(self, response: Response) -> Iterator[IndexLink]:
        for card in response.css("div.listing-view div.item-listing-wrap"):
            href = card.css("h2.item-title a::attr(href)").get("").strip()
            if "/property/" not in href:
                continue
            address = collapse(" ".join(card.css("address.item-address ::text").getall()))
            district = named_district(address, "")
            yield IndexLink(
                response.urljoin(href), follow=district is None or in_scan_area(district)
            )

    def is_last_page(self, response: Response) -> bool:
        """With a pager: the page asked for is the one marked active and no link names a later
        page. Without one the site is saying there is a single page (it draws none then), and its
        own count says so: True when the walk has reached it. Neither: says nothing."""
        page = int(response.meta.get("page") or 1)
        pager = response.css("ul.pagination")
        if pager:
            if collapse(" ".join(pager.css("li.page-item.active a ::text").getall())) != str(page):
                return False
            later = [
                int(match.group(1))
                for href in pager.css("a.page-link::attr(href)").getall()
                if (match := PAGE_IN_PATH.search(href))
            ]
            return not any(n > page for n in later)
        count = RESULT_COUNT.search(
            collapse(" ".join(response.css("div.listing-tabs ::text").getall()))
        )
        return self.count_reached(response, int(count.group(1)) if count else None)

    # --- detail --------------------------------------------------------------------
    def parse_detail(self, response: Response):
        title = collapse(" ".join(response.css("div.property-title-price-wrap h1 ::text").getall()))
        rows = response.css("div.detail-wrap li")
        if not title or not rows:
            self.logger.warning("No listing on %s", response.url)
            return
        facts = self._facts(rows)
        pin = self._pin(response)
        source_id = pin.get("property_id") or response.css(
            "input[name=listing_id]::attr(value)"
        ).get("")
        if not source_id:
            self.logger.warning("No listing on %s", response.url)
            return

        # Both scans walk the same lists; the ad page's own type says whose it is.
        kinds = [k.strip().lower() for k in facts.get("Objekto tipas", "").split(",") if k.strip()]
        is_plot_page = self.target == plots.PROPERTY_TYPE
        wanted = PLOT_KINDS if is_plot_page else HOUSE_KINDS
        known = HOUSE_KINDS | PLOT_KINDS | OTHER_KINDS
        if (
            not kinds
            or not all(k in known for k in kinds)
            or (
                len({k in HOUSE_KINDS for k in kinds}) > 1
                or len({k in PLOT_KINDS for k in kinds}) > 1
            )
        ):
            # Never a guess. An error makes the run partial, so a person adds the kind.
            self.logger.error(
                "Unknown object type %r on %s: add it to the kinds in ortusnt.py",
                facts.get("Objekto tipas", ""),
                response.url,
            )
            return
        if not all(k in wanted for k in kinds):
            self.logger.info(
                "Skipping %s: a %r page on the %s scan", response.url, kinds[0], self.target
            )
            self.crawler.stats.inc_value("nt/details_skipped")
            return

        address = self._page_address(response)
        state = response.css("li.detail-state span::text").get("").strip()
        district = named_district(address, state)
        if district is not None and not in_scan_area(district):
            self.logger.info("Skipping %s: it names %r", response.url, district)
            self.crawler.stats.inc_value("nt/details_skipped")
            return

        marks = self._status_marks(response, facts)
        if any(RENTAL_WORD.search(mark) for mark in marks):
            # The agency also rents out: "listing_type" here is always "sale".
            self.logger.info("Skipping %s: a rental (%s)", response.url, ", ".join(marks))
            self.crawler.stats.inc_value("nt/details_skipped")
            return
        item = ListingItem(
            url=response.url,
            source=self.name,
            source_id=str(source_id),
            title=title,
            description=clean_lines(self._description_lines(response)),
            price=price_reading(facts.get("Kaina"), decimal_mark=DECIMAL_MARK),
            property_type=self.target,
            listing_type="sale",
            plot_area_ares=plot_ares(facts.get("Sklypo plotas"), decimal_mark=DECIMAL_MARK),
            address=self._address(address, response),
            city=self._city(address, state),
            municipality=SCAN_AREA.municipality,
            photo_urls=self._photos(response),
            raw_data={"facts": facts, "kind": facts.get("Objekto tipas", "")},
            scraped_at=datetime.now(UTC).isoformat(),
            _status_marks=marks,
        )
        point = lt_point(pin.get("lat"), pin.get("lng"))
        if point:
            item["latitude"], item["longitude"] = point
            # The pin is the agency's geocoding of the address: a street in the address means it
            # is not a village centre (as capital reads its pin).
            has_street = any(
                part.strip().lower().endswith(STREET_SUFFIXES) for part in address.split(",")
            )
            item["location_precision"] = "street" if has_street else "city"
        if is_plot_page:
            item["raw_data"].update(plots.land_facts(None, None))
            yield item
            return

        item["area_sqm"] = number(facts.get("Objekto plotas"), decimal_mark=DECIMAL_MARK)
        item["rooms"] = whole_number(facts.get("Kambariai"))
        item["year_built"] = year(facts.get("Statybos metai"))
        if any(collapse(m).lower() == STATUS_NEW_CONSTRUCTION for m in marks):
            item["is_new_construction"] = True
        yield item

    @staticmethod
    def _facts(rows) -> dict[str, str]:
        """The `<strong>Label:</strong> <span>value</span>` rows of the detail block."""
        facts: dict[str, str] = {}
        for row in rows:
            label = collapse(" ".join(row.css("strong ::text").getall())).rstrip(":").strip()
            value = collapse(" ".join(row.css("span ::text").getall()))
            if label:
                facts[label] = value
        return facts

    @staticmethod
    def _pin(response: Response) -> dict:
        """The script's `houzez_single_property_map` object: id, "lat" and "lng" (strings)."""
        found = PIN_VARIABLE.search(response.text)
        if not found:
            return {}
        try:
            data = json.loads(found.group(1))
        except ValueError:
            return {}
        return data if isinstance(data, dict) else {}

    @staticmethod
    def _page_address(response: Response) -> str:
        """The ad's own address under its title (a card of another ad lower down has its own)."""
        return collapse(
            " ".join(response.css("div.page-title-wrap address.item-address ::text").getall())
        )

    @staticmethod
    def _status_marks(response: Response, facts: dict[str, str]) -> list[str]:
        """The ad's own words for sold or reserved: the labels under its title and the words of
        its "Objekto būklė" row ("Naujas skelbimas, Parduodama", "PARDUOTAS"). The cards of
        other ads further down the page are not read."""
        marks = mark_texts(response.css("div.property-labels-wrap a.label-status"))
        marks += [
            part.strip() for part in facts.get("Objekto būklė", "").split(",") if part.strip()
        ]
        return list(dict.fromkeys(marks))

    @staticmethod
    def _description_lines(response: Response) -> list[str]:
        """The description block's paragraphs, list items and headings as lines; the `<br>` are
        line breaks. The agency's standing pitch is dropped line by line."""
        raw = response.css("#property-description-wrap div.block-content-wrap").get() or ""
        raw = re.sub(r"<br\s*/?>|</p>|</li>|</h\d>|</div>", "\n", raw)
        text = html.unescape(re.sub(r"<[^>]+>", "", raw))
        lines = (collapse(line) for line in text.split("\n"))
        return [line for line in lines if line and not BOILERPLATE.search(line)]

    @staticmethod
    def _address_parts(address: str) -> list[str]:
        return [p.strip() for p in address.split(",") if p.strip()]

    def _address(self, address: str, response: Response) -> str:
        """`street, place, district` for the geocoder: Nominatim's address without its county,
        postcode, country, ward and municipality words, then the scan area's own district. An ad
        with no address uses its "Adresas" and "Apskritis/Šalis" rows."""
        parts = self._address_parts(address)
        if not parts:
            parts = [
                collapse(" ".join(response.css(f"li.{row} span ::text").getall()))
                for row in ("detail-address", "detail-state")
            ]
            parts = [p.split(",")[0].strip() for p in parts if p]
        kept = [
            p
            for p in parts
            if not (
                p == "Lietuva"
                or p.lower().endswith(("apskritis", "seniūnija", "savivaldybė"))
                or POSTAL_CODE.match(p)
            )
        ]
        return ", ".join([*kept, SCAN_AREA.municipality])

    def _city(self, address: str, state: str) -> str:
        """The settlement: the part before the ward ("Lazdininkai, Darbėnų seniūnija"), else the
        first part of the "Apskritis/Šalis" row when it is a bare name. A part written with its
        kind ("Lazdininkų k.") is the genitive: "" then, and the pipeline reads the address.
        """
        parts = self._address_parts(address)
        for i, part in enumerate(parts):
            if part.lower().endswith("seniūnija") and i > 0:
                return parts[i - 1]
        first = state.split(",")[0].strip() if state else ""
        return town_name(first)

    @staticmethod
    def _photos(response: Response) -> list[str]:
        """The gallery's images (the lightbox), each once; the first slide is the cover."""
        srcs = response.css("#lightbox-slider-js img::attr(src)").getall()
        return [response.urljoin(src.strip()) for src in dict.fromkeys(srcs) if src.strip()]
