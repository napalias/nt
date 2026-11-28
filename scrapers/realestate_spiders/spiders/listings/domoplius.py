"""Domoplius.lt spider: plain HTTP, reading the JSON the site embeds in every page.

domoplius is an Inertia app. The server HTML carries the page's data as JSON in
`div#app[data-page]`, so no browser and no CSS scraping:

- index page: `props.properties` (20 cards: url, saleType, price, ...), `props.pagination`.
- listing page: `props.property` with the description, price, overview (area, plot, rooms,
  year), location (city, street, coordinates), details and images. It also carries a
  `contact` block; this spider never reads it, and `text.clean_lines` cuts the "call me" lines
  an agency writes into the description, so contact data cannot reach an item.

Reserved: `props.property.isReserved` (false on every saved page, 2026-11-15 and 2026-11-21) is
passed on as the mark "reserved" in `_status_marks`. How domoplius marks a sold ad was not seen
(its `status` was "active" everywhere, and no live check is made: decision D3), so nothing
here reads one.

Index pages are `<start url>?page=N` (page 1 is the bare URL); `props.pagination` says which
page of how many it is, and the walk is complete on the last (`is_last_page`). The walk,
registry args and stats are in `base.ListingSpider`. Start URL and args: the `domoplius` entry in
`apps/listings/sources.py`.

Two targets. `house` (the default) reads houses. `plot` walks `/skelbimai/sklypai/kretinga`
(same index JSON) and reads plot pages, whose `props.property` has `type: "sites"` and a
`details` block (size in ares and hectares, purpose, water, gas, sewer) instead of `overview`.

Usage:
    scrapy crawl domoplius
    scrapy crawl domoplius -a max_pages=1
    scrapy crawl domoplius -a target=plot
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from datetime import UTC, datetime

from scrapy.http import Response
from scrapy.settings.default_settings import DOWNLOAD_HANDLERS_BASE

from realestate_spiders.items import ListingItem
from realestate_spiders.lt_address import STREET_SUFFIXES
from realestate_spiders.spiders.listings import plots
from realestate_spiders.spiders.listings.base import (
    IndexLink,
    ListingSpider,
    numbered_page_is_last,
)
from realestate_spiders.spiders.listings.fields import plot_ares, price_reading
from realestate_spiders.spiders.listings.text import clean_lines

BUILDING_TYPE_MAP = {
    "mūrinis": "brick",
    "blokinis": "block",
    "medinis": "wooden",
    "monolitinis": "monolithic",
    "rąstinis": "log",
    "karkasinis": "frame",
}

# "Gyvenamojo namo dalis Kretingos r. sav., Kretingoje, Trakų g." -> kind + place. The place
# starts at the municipality and is what the geocoder understands.
TITLE_PLACE = re.compile(
    r"^(?P<kind>.+?)\s+(?P<place>\S+\s+(?:r\.|raj\.|rajono|m\.|miesto)\s*sav\..*)$"
)
ENERGY_CLASS = re.compile(r"^[A-G]\+{0,2}$")
# Rough box around Lithuania; a coordinate outside it is a bad value, not a location.
LT_LAT, LT_LON = (53.8, 56.6), (20.9, 26.9)
# `props.property.type` of a land plot (houses are "buildings").
PLOT_TYPE = "sites"
# A plot page's utility fields under `details`, and the label each gets in raw_data.
PLOT_UTILITY_FIELDS = (("waterSupply", "Vanduo"), ("gas", "Dujos"), ("sewerage", "Nuotekos"))


def embedded_json(response: Response) -> dict:
    """The page's `div#app[data-page]` props, or {} when absent or unreadable."""
    raw = response.css("div#app::attr(data-page)").get()
    if not raw:
        return {}
    try:
        return json.loads(raw).get("props") or {}
    except (ValueError, AttributeError):
        return {}


def status_marks(prop: dict) -> list[str]:
    """The portal's own reservation flag as a mark for the pipeline (availability.py)."""
    return ["reserved"] if prop.get("isReserved") is True else []


def lt_point(coordinates: object) -> tuple[float, float] | None:
    """(lat, lon) when the portal gave a usable point, else None."""
    if not isinstance(coordinates, dict):
        return None
    try:
        lat, lon = float(coordinates.get("lat")), float(coordinates.get("lon"))
    except (TypeError, ValueError):
        return None
    if LT_LAT[0] <= lat <= LT_LAT[1] and LT_LON[0] <= lon <= LT_LON[1]:
        return lat, lon
    return None


class DomopliusSpider(ListingSpider):
    name = "domoplius"
    allowed_domains = ["domoplius.lt"]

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

    def is_last_page(self, response: Response) -> bool:
        """`props.pagination` says "page `current_page` of `last_page`" (1 of 2 on both saved
        index pages, 2026-11-15 and 2026-11-21): the last page is the one where they meet. A
        page without the block, or one numbered other than asked, is not the last."""
        pagination = embedded_json(response).get("pagination")
        if not isinstance(pagination, dict):
            return False
        return numbered_page_is_last(
            pagination.get("current_page"), pagination.get("last_page"), response.meta["page"]
        )

    def index_links(self, response: Response) -> Iterator[IndexLink]:
        # The index mixes sales and rentals ("pardavimas ir nuoma"), and `?action_type=1` is
        # dropped by a redirect, so keep for-sale ads only, here. Counted as seen, not followed.
        for card in embedded_json(response).get("properties") or []:
            if card.get("url"):
                yield IndexLink(response.urljoin(card["url"]), card.get("saleType") == "sale")

    def parse_detail(self, response: Response):
        prop = embedded_json(response).get("property")
        if not prop:
            self.logger.warning("No embedded listing data on %s", response.url)
            return
        if self.target == plots.PROPERTY_TYPE:
            yield from self._parse_plot(prop, response)
            return

        overview = prop.get("overview") or {}
        details = prop.get("details") or {}
        location = prop.get("location") or {}
        price = prop.get("price")
        total = price.get("total") if isinstance(price, dict) else price
        price = price if isinstance(price, dict) else {}  # perSqM, perAra below
        stats = prop.get("stats") or {}

        address = self._address(prop.get("title") or "", location)
        item = ListingItem(
            url=response.url,
            source=self.name,
            source_id=str(prop.get("id") or ""),
            title=prop.get("title") or "",
            description=self._description(prop),
            price=price_reading(total),
            property_type=self.target,
            listing_type="sale",
            area_sqm=overview.get("size"),
            plot_area_ares=plot_ares(overview.get("landSize")),
            rooms=overview.get("rooms"),
            year_built=overview.get("yearBuilt"),
            total_floors=details.get("floors"),
            building_type=BUILDING_TYPE_MAP.get(
                str(details.get("constructionType") or "").lower(), ""
            ),
            heating_type=details.get("heatingType") or "",
            address=address,
            city=location.get("city") or "",
            photo_urls=[u.split("?")[0] for u in prop.get("images") or []],
            raw_data={
                "overview": overview,
                "details": details,
                "price_per_sqm": price.get("perSqM"),
                "listed_at": stats.get("addTime"),
                "edited_at": stats.get("editTime"),
            },
            scraped_at=datetime.now(UTC).isoformat(),
            _status_marks=status_marks(prop),
        )
        if ENERGY_CLASS.match(str(details.get("energyCertificate") or "")):
            item["energy_class"] = details["energyCertificate"]

        self._set_point(item, location, address)

        if not item["source_id"]:
            match = re.search(r"-(\d+)\.html", response.url)
            item["source_id"] = match.group(1) if match else ""
        yield item

    # --- one plot page (target "plot") -------------------------------------------------
    def _parse_plot(self, prop: dict, response: Response):
        """A land plot: `details` holds the size (landSizeA, or landSizeHa), the purpose
        ("Namų valda") and the water, gas and sewer fields; there is no `overview`."""
        if prop.get("type") != PLOT_TYPE:
            self.logger.info("Not a plot (%r), skipped: %s", prop.get("type"), response.url)
            self.crawler.stats.inc_value("nt/details_skipped")
            return
        details = prop.get("details") or {}
        location = prop.get("location") or {}
        price = prop.get("price")
        total = price.get("total") if isinstance(price, dict) else price
        price = price if isinstance(price, dict) else {}  # perSqM, perAra below
        stats = prop.get("stats") or {}
        # landSizeHa is rounded to two places (4.31 a is "0.04"): only a fallback.
        size = plot_ares(details.get("landSizeA"))
        if size is None and details.get("landSizeHa") is not None:
            size = plot_ares(details["landSizeHa"], default_unit="ha")

        address = self._address(prop.get("title") or "", location)
        item = ListingItem(
            url=response.url,
            source=self.name,
            source_id=str(prop.get("id") or ""),
            title=prop.get("title") or "",
            description=self._description(prop),
            price=price_reading(total),
            property_type=plots.PROPERTY_TYPE,
            listing_type="sale",
            plot_area_ares=size,
            address=address,
            city=location.get("city") or "",
            photo_urls=[u.split("?")[0] for u in prop.get("images") or []],
            raw_data={
                "details": details,
                "price_per_are": price.get("perAra"),
                "listed_at": stats.get("addTime"),
                "edited_at": stats.get("editTime"),
                **plots.land_facts(details.get("purpose"), self._plot_features(details)),
            },
            scraped_at=datetime.now(UTC).isoformat(),
            _status_marks=status_marks(prop),
        )
        self._set_point(item, location, address)
        if not item["source_id"]:
            match = re.search(r"-(\d+)\.html", response.url)
            item["source_id"] = match.group(1) if match else ""
        yield item

    @staticmethod
    def _description(prop: dict) -> str:
        """The seller's text without the agency's "call me" lines (CLAUDE.md rule 6).

        When nothing is cut the text is kept exactly as the portal sent it, so a stored ad's
        content hash (and its AI-cleaned text) does not change over whitespace alone."""
        text = (prop.get("description") or "").strip()
        kept = clean_lines(text.split("\n"))
        return text if kept.split() == text.split() else kept

    @staticmethod
    def _plot_features(details: dict) -> list[str]:
        """The plot's structured utility and feature fields as one list of labels.

        The water, gas and sewer fields were all null on the one plot checked (2026-11-21),
        so their filled-in shape is a guess: a text value is kept as "<label>: <text>", a true
        flag as the label, a list as its texts; `features` entries are kept as they are."""
        out: list[str] = []
        for key, label in PLOT_UTILITY_FIELDS:
            value = details.get(key)
            if isinstance(value, bool):
                if value:
                    out.append(label)
            elif isinstance(value, str) and value.strip():
                out.append(f"{label}: {value.strip()}")
            elif isinstance(value, list):
                out.extend(f"{label}: {v}" for v in value if isinstance(v, str) and v.strip())
        out.extend(f for f in details.get("features") or [] if isinstance(f, str) and f.strip())
        return out

    @staticmethod
    def _set_point(item: ListingItem, location: dict, address: str) -> None:
        """The portal's own pin, and how exact it is. With no street the pin is the town
        (about 450 m from Kretinga's centre on the saved house page), so say so rather than
        let the geocoder pipeline call it exact."""
        point = lt_point(location.get("coordinates"))
        if not point:
            return
        item["latitude"], item["longitude"] = point
        has_street = bool(location.get("street")) or any(
            part.strip().lower().endswith(STREET_SUFFIXES) for part in address.split(",")
        )
        item["location_precision"] = "street" if has_street else "city"

    def _address(self, title: str, location: dict) -> str:
        """Address for the geocoder: the title's place part, plus the street if it is only in
        the location block. Falls back to the location block when the title has no municipality."""
        match = TITLE_PLACE.match(title)
        if match:
            address = match["place"]
        else:
            address = ", ".join(
                part for part in (location.get("city"), location.get("microdistrict")) if part
            )
        street = location.get("street")
        if street and street.lower() not in address.lower():
            address = f"{address}, {street}" if address else street
        return address
