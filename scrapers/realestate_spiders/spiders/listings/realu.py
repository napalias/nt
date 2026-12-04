"""Realu.lt spider: plain HTTP, no browser. The list comes from the site's own search endpoint.

The listing page is server-rendered chrome with an empty results area; a script fills it by
POSTing the search form to `index.php?route=product/category/getEstates`, which answers JSON
(`total, per_page, current_page, last_page, view`, where `view` is the cards' HTML). This spider
makes the same two calls without a browser:

1. GET the registered start URL (`.../nekilnojamasis-turtas/pirkti/namas/kretingos-r-sav`) and
   read the search form on it (operation, estate type, municipality ids and slugs). The form
   is the source of truth for the area, so nothing about Kretinga is hard-coded here.
2. POST those fields with `page=N` to the endpoint; one card per house, linking to its page.

Then each house page is parsed for the description, plot area, year, heating and photos.
The page also carries a broker block (name, phone); this spider never reads it, so contact
data cannot reach an item.

A reserved object stays in the results with a "Rezervuota" sticker on its card and "Objektas
rezervuotas" over its own photos (`.estate-swiper .reserved-sticker`, seen 2026-11-21); the
latter goes into `_status_marks` with the page's "Statusas" row ("Aktyvus" on every saved page,
the reserved one too), and the pipeline decides: a reserved ad stays active and is recorded, a
sold one is dropped.

Pages are numbered by the form field `page`, not by the URL; the reply's `current_page` and
`last_page` say which page of how many it is, and the walk is complete on the last
(`is_last_page`). The walk, registry args and stats are in `base.ListingSpider`. Start URL
and args: the `realu` entry in `apps/listings/sources.py`.

robots.txt (checked 2026-11-16) has no rule for the endpoint or the listing pages.

Two targets. `house` (the default) is the above. `plot` starts at `.../pirkti/sklypas/<sav>`,
whose form says `estate_type=site`; it follows the cards typed "sklypas" and reads plot pages:
size from the "Plotas" row (in ares), purpose from "Sklypo paskirtis" or the title, and the
map pin (`#estate-location-meta-map`), which house pages are not read for.

Usage:
    scrapy crawl realu
    scrapy crawl realu -a max_pages=1
    scrapy crawl realu -a target=plot
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from datetime import UTC, datetime
from urllib.parse import urljoin

from scrapy import Selector
from scrapy.http import FormRequest, Request, Response
from scrapy.settings.default_settings import DOWNLOAD_HANDLERS_BASE

from realestate_spiders.availability import mark_texts
from realestate_spiders.items import ListingItem
from realestate_spiders.lt_address import STREET_SUFFIXES
from realestate_spiders.spiders.listings import plots
from realestate_spiders.spiders.listings.base import (
    IndexLink,
    ListingSpider,
    WalkEnd,
    numbered_page_is_last,
)
from realestate_spiders.spiders.listings.fields import (
    lt_point,
    number,
    plot_ares,
    price_reading,
    whole_number,
)
from realestate_spiders.spiders.listings.text import clean_lines

ENDPOINT_PATH = "/index.php?route=product/category/getEstates"

# Form fields the page's own script sends (defaults + slugs); we read them from the page.
FORM_FIELDS = (
    "op",
    "estate_type",
    "country_id",
    "abroad_city_id",
    "mls_municipality_id",
    "mls_city_id",
    "op_slug",
    "estate_type_slug",
    "municipality_slug",
    "country_slug",
    "abroad_city_slug",
)

BUILDING_TYPE_MAP = {
    "mūrinis": "brick",
    "blokinis": "block",
    "medinis": "wooden",
    "rąstinis": "log",
    "karkasinis": "frame",
    "monolitinis": "monolithic",
}
# Card type labels of things that are not houses (the search is already filtered to houses;
# this is the guard for a registry URL that drifts).
NOT_HOUSE = ("butas", "sklyp", "patalp", "garaž", "vieta")
# "Parduodamas namas Jokūbavo k., Kretingos r. sav., 66 m2 ploto, 2 aukštai": address is the
# part after the kind and before the size. Sizes use `m2`, `m²`, `m` or `kv.m` and a decimal
# comma or point.
TITLE_ADDRESS = re.compile(
    r"^Parduodam\w*\s+\w+\s+(?P<address>.+?)\s*,\s*\d[\d.,\s]*\s*(?:kv\.?\s*)?m\S{0,2}\s+ploto\b",
    re.IGNORECASE,
)
TITLE_PREFIX = re.compile(r"^Parduodam\w*\s+\w+\s+", re.IGNORECASE)
# The search form's estate type for each registry target.
ESTATE_TYPES = {"house": "house", plots.PROPERTY_TYPE: "site"}
# Card type label and "Objekto tipas" of a plot ("sklypas", "Sklypas").
PLOT_KIND = "sklyp"
# "Parduodamas žemės ūkio paskirties sklypas Laukžemės g., Medomiškių k., Kretingos r. sav.,
# 721 a ploto": the purpose is what stands before "sklypas", the address what follows it.
PLOT_TITLE = re.compile(
    r"^Parduodam\w*\s+(?P<purpose>.*?)\s*sklyp\w*\s+(?P<address>.+?)\s*,\s*\d[\d.,\s]*\s*"
    r"(?:a|ha|m\S{0,2})\s+ploto\b",
    re.IGNORECASE,
)
# "12,23 arų " in front of a title's purpose: a size, not a purpose.
TITLE_SIZE = re.compile(r"^[\d.,\s]+(?:a|ar\w*|ha)\b\s*", re.IGNORECASE)
# The reservation badge over the listing's own photos ("Objektas rezervuotas"; checked live on a
# reserved house, 2026-11-21). Scoped to the main gallery: the similar-ads cards lower on the
# page are the index's card template, whose own "Rezervuota" sticker is `.reserved-sticker` too.
# How realu marks a sold ad was not seen; the "Statusas" row goes along (`_status_marks`).
STATUS_BADGE = ".estate-swiper .reserved-sticker"
ESTATE_ID = re.compile(r"realu(\d+)/?$")
ENERGY_CLASS = re.compile(r"^[A-G]\+{0,2}$")
# "12.00 a", "66.00 m²", "1 007.48 €/m²", "1 250.00 €/a" on the saved pages: a space between
# thousands and a dot before the decimals, so ten hectares is "1 000.00 a".
DECIMAL_MARK = "."


def clean(text: str | None) -> str:
    return re.sub(r"\s+", " ", (text or "").replace("\xa0", " ")).strip()


def search_form(response: Response) -> dict[str, str]:
    """The fields of the page's search form that the results endpoint takes."""
    form: dict[str, str] = {}
    for name in FORM_FIELDS:
        selected = response.css(f'#filter-form select[name="{name}"] option[selected]::attr(value)')
        value = selected.get()
        if value is None:
            value = response.css(f'#filter-form input[name="{name}"]::attr(value)').get()
        if value is not None:
            form[name] = value
    return form


class RealuSpider(ListingSpider):
    name = "realu"
    allowed_domains = ["realu.lt"]

    custom_settings = {
        "DOWNLOAD_DELAY": 3,
        "CONCURRENT_REQUESTS_PER_DOMAIN": 1,
        # The project default routes requests through the browser-rendering download handler.
        # This site needs none of it: use Scrapy's own HTTP handler so no browser is started.
        "DOWNLOAD_HANDLERS": {
            "http": DOWNLOAD_HANDLERS_BASE["http"],
            "https": DOWNLOAD_HANDLERS_BASE["https"],
        },
    }

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._forms: dict[str, dict[str, str]] = {}  # start URL -> search form fields
        self._area_name = ""  # "Kretingos r. sav.", from the search form

    # --- the walk: GET the search page once, then POST the results endpoint per page ---------
    async def start(self):
        for url in self.start_urls:
            yield Request(url, callback=self.parse_search_page, meta={"index_url": url})

    def parse_search_page(self, response: Response):
        start_url = response.meta["index_url"]
        form = search_form(response)
        estate_type = ESTATE_TYPES[self.target]
        if form.get("op") != "sale" or form.get("estate_type") != estate_type:
            self.logger.error(
                "%s is not a %s-for-sale search (op=%r, estate_type=%r); not crawling it",
                start_url,
                estate_type,
                form.get("op"),
                form.get("estate_type"),
            )
            self._end_walk(start_url, WalkEnd.FAILED)
            return
        # The district's name, for plot pages whose heading names only the village.
        self._area_name = clean(
            response.css('#filter-form input[name="mls_municipality_id"]::attr(data-name)').get()
        )
        # The page's own defaults for the two list controls, so the results match the page.
        self._forms[start_url] = {**form, "sort": "default", "limit": "32"}
        yield self._index_request(start_url, 1)

    def _index_request(self, start_url: str, page: int) -> Request:
        return FormRequest(
            urljoin(start_url, ENDPOINT_PATH),
            formdata={**self._forms[start_url], "page": str(page)},
            callback=self.parse_index,
            headers={"X-Requested-With": "XMLHttpRequest", "Referer": start_url},
            meta={"index_url": start_url, "page": page},
        )

    def is_last_page(self, response: Response) -> bool:
        """The endpoint says "page `current_page` of `last_page`" (1 of 4 on both saved
        replies): the last page is the one where they meet. A reply that is not that JSON (an
        HTML error page), or one numbered other than asked, is not the last."""
        payload = self._payload(response)
        return numbered_page_is_last(
            payload.get("current_page"), payload.get("last_page"), response.meta["page"]
        )

    @staticmethod
    def _payload(response: Response) -> dict:
        """The endpoint's JSON object, or {} when the reply is not one."""
        try:
            payload = json.loads(response.text)
        except (ValueError, AttributeError):
            return {}
        return payload if isinstance(payload, dict) else {}

    def index_links(self, response: Response) -> Iterator[IndexLink]:
        payload = self._payload(response)
        if not payload:
            self.logger.warning("Results endpoint did not return JSON: %s", response.url)
            return
        view = payload.get("view") or ""
        if not isinstance(view, str):
            self.logger.warning("Results endpoint sent no card list: %s", response.url)
            return
        for card in Selector(text=view).css("div.card-product[data-estate-id]"):
            href = card.css("a.info::attr(href)").get()
            if not href:
                continue
            kind = clean(" ".join(card.css("a.info .type::text").getall())).lower()
            if self.target == plots.PROPERTY_TYPE:
                wanted = href.startswith("/parduodam") and PLOT_KIND in kind
            else:
                wanted = href.startswith("/parduodam") and not any(
                    word in kind for word in NOT_HOUSE
                )
            yield IndexLink(response.urljoin(href), wanted)

    # --- one house page -------------------------------------------------------------------
    def parse_detail(self, response: Response):
        title = clean(response.css('meta[property="og:title"]::attr(content)').get()) or clean(
            " ".join(response.css("h1.title ::text").getall())
        )
        id_match = ESTATE_ID.search(response.url.split("?")[0])
        if not title or not id_match:
            self.logger.warning("Not a listing page: %s", response.url)
            return

        meta = {
            clean(row.css(".dt::text").get()): clean(" ".join(row.css(".dd ::text").getall()))
            for row in response.css(".bottom .meta .dl")
        }
        info = {
            clean(row.css("strong::text").get()): clean(" ".join(row.css("span ::text").getall()))
            for row in response.css("#accordion-1 .accordion-body > div")
        }
        if info.get("Pardavimas ar nuoma", "Pardavimas").lower() != "pardavimas":
            self.logger.info("Not a sale ad, skipped: %s", response.url)
            return
        if self.target == plots.PROPERTY_TYPE:
            yield from self._parse_plot(response, title, id_match.group(1), meta, info)
            return

        plot = plot_ares(meta.get("Sklypo plotas"), decimal_mark=DECIMAL_MARK)
        item = ListingItem(
            url=response.url.split("?")[0],
            source=self.name,
            source_id=id_match.group(1),
            title=title,
            description=self._description(response),
            price=price_reading(
                response.css("h1.title .price::text").get(), decimal_mark=DECIMAL_MARK
            ),
            property_type=self.target,
            listing_type="sale",
            area_sqm=number(meta.get("Plotas"), decimal_mark=DECIMAL_MARK),
            plot_area_ares=plot,
            rooms=whole_number(meta.get("Kambariai")),
            year_built=info.get("Statybos metai") or None,
            total_floors=whole_number(meta.get("Aukštai")),
            building_type=BUILDING_TYPE_MAP.get(info.get("Namo tipas", "").lower(), ""),
            heating_type=info.get("Šildymas", ""),
            address=self._address(title, response),
            photo_urls=self._photos(response, id_match.group(1)),
            raw_data={
                "meta": meta,
                "info": info,
                "price_per_sqm": clean(response.css("h1.title .area::text").get()),
            },
            scraped_at=datetime.now(UTC).isoformat(),
            _status_marks=self._status_marks(response, info),
        )
        for label, value in info.items():
            if "energ" in label.lower() and ENERGY_CLASS.match(value):
                item["energy_class"] = value
        self._take_pin(item, response)
        yield item

    # --- one plot page (target "plot") ----------------------------------------------------
    def _parse_plot(self, response: Response, title: str, estate_id: str, meta: dict, info: dict):
        """A land plot: the one meta row "Plotas" is the plot's size ("17.00 a"); the purpose is
        the "Sklypo paskirtis" row when there is one, else the word before "sklypas" in a title
        like "Parduodamas žemės ūkio paskirties sklypas ...". No structured utilities field."""
        kind = info.get("Objekto tipas", "Sklypas").lower()
        if PLOT_KIND not in kind:
            self.logger.info("Not a plot (%r), skipped: %s", kind, response.url)
            self.crawler.stats.inc_value("nt/details_skipped")
            return
        match = PLOT_TITLE.match(title)
        purpose = info.get("Sklypo paskirtis") or (
            TITLE_SIZE.sub("", match["purpose"]) if match else ""
        )
        address = self._plot_address(match, response)
        item = ListingItem(
            url=response.url.split("?")[0],
            source=self.name,
            source_id=estate_id,
            title=title,
            description=self._description(response),
            price=price_reading(
                response.css("h1.title .price::text").get(), decimal_mark=DECIMAL_MARK
            ),
            property_type=plots.PROPERTY_TYPE,
            listing_type="sale",
            plot_area_ares=plot_ares(
                meta.get("Sklypo plotas") or meta.get("Plotas"), decimal_mark=DECIMAL_MARK
            ),
            address=address,
            photo_urls=self._photos(response, estate_id),
            raw_data={
                "meta": meta,
                "info": info,
                "price_per_are": clean(response.css("h1.title .area::text").get()),
                **plots.land_facts(purpose, None),
            },
            scraped_at=datetime.now(UTC).isoformat(),
            _status_marks=self._status_marks(response, info),
        )
        self._take_pin(item, response)
        yield item

    @staticmethod
    def _take_pin(item: ListingItem, response: Response) -> None:
        """The pin of the page's map box, on house and plot pages alike. An ad with no street
        has it on the village, not on the building or the plot."""
        map_box = response.css("#estate-location-meta-map")
        point = lt_point(map_box.attrib.get("data-latitude"), map_box.attrib.get("data-longitude"))
        if not point:
            return
        item["latitude"], item["longitude"] = point
        has_street = any(
            part.strip().lower().endswith(STREET_SUFFIXES) for part in item["address"].split(",")
        )
        item["location_precision"] = "street" if has_street else "city"

    def _plot_address(self, match: re.Match | None, response: Response) -> str:
        """The place from the title ("Jokūbavo k., Kretingos r. sav."), else the heading's
        place ("Šilo g., Vydmantų k.") with the searched district added, so the geocoder does
        not guess which Vydmantai."""
        if match:
            return match["address"]
        place = self._heading_place(response)
        if self._area_name and "sav." not in place:
            place = ", ".join(part for part in (place, self._area_name) if part)
        return place

    @staticmethod
    def _heading_place(response: Response) -> str:
        """The place in the page heading ("Elnių tak., Kumponų vs."), without the "show on the
        map" link that stands beside it."""
        return clean(" ".join(response.css("h1.title .address > span:first-child ::text").getall()))

    @staticmethod
    def _status_marks(response: Response, info: dict[str, str]) -> list[str]:
        """The reservation badge over the photos, and the page's own "Statusas" row, as
        capital passes its own: the pipeline decides what they mean. "Aktyvus" is the only
        value on the saved pages (the reserved house too) and means nothing to it; what the
        row says for a sold or reserved object was not seen."""
        status = info.get("Statusas", "")
        return [*mark_texts(response.css(STATUS_BADGE)), *([status] if status else [])]

    @staticmethod
    def _description(response: Response) -> str:
        # The text is hard-wrapped into one <p> per source line: the broker's signature lines
        # are cut one by one (CLAUDE.md rule 6), then the rest is joined with spaces.
        parts = [clean(p) for p in response.css("#accordion-3 .height-limit p ::text").getall()]
        return clean(" ".join(clean_lines(parts).split("\n")))

    def _address(self, title: str, response: Response) -> str:
        """The place from a title the portal wrote ("Jokūbavo k., Kretingos r. sav."), else the
        heading's place: a title the seller wrote ("PARDUODAMAS SODO NAMAS ... KUMPONUOSE, ELNIŲ
        TAK. 5") is not an address, and asked of the geocoder it dropped the ad at every scan.
        The searched district is added to a place that names none, as for plots."""
        match = TITLE_ADDRESS.match(title)
        place = match["address"] if match else self._heading_place(response)
        if not place and TITLE_PREFIX.match(title):
            place = TITLE_PREFIX.sub("", title)
        if place and self._area_name and "sav." not in place:
            place = f"{place}, {self._area_name}"
        return place

    @staticmethod
    def _photos(response: Response, estate_id: str) -> list[str]:
        """Full-width photo URLs of this listing, in page order, without the page's other
        estates (the 'similar' carousels)."""
        pattern = re.compile(rf"https://[^\"' ]+/estate_{estate_id}/[^\"' ]+?-cw\.(?:jpg|webp)")
        seen: dict[str, None] = {}
        for url in pattern.findall(response.text):
            seen.setdefault(url, None)
        return list(seen)
