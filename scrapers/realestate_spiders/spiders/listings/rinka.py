"""Rinka (rinka.lt): a general classifieds site (Laravel), plain HTML. Its real-estate category
holds houses, plots, flats, rentals, premises and wanted ads together.

Where the scans look. A poster picks a city from the site's list of 101 places, and "Kretinga"
and "Kretingos r." are two entries of it: `/kretinga/...` holds 43 ads on 2026-12-05 (the town's
own and villages of the district; the list's `span.city` is only the poster's choice, so it is
not read) and `/kretingos-r/...` holds 3. Both are walked for both scans. The categories have
their own lists too (`.../parduodami-namai`, `parduodami-sklypai`, `parduodamos-sodybos`), but
they are not walked: three of the four house lists were empty that day, a walk that finds no ad
ends "empty", and a scan with such a walk is never complete, so its removed ads would never be
told. The two whole lists are never empty. The cost is that each scan opens the flats and rentals
too (about 46 ad pages a scan), and what each one is comes from the ad page.

What an ad is. The ad page's breadcrumb names its category in the site's own words: "Parduodami
namai" and "Parduodamos sodybos" (houses; "Ką parduoda" says "Namą", "Dalį namo" or "Kotedžą"),
"Parduodami sklypai" (plots). Every other category of the site's menu (flats, rentals, premises,
garages, wanted ads, services) is skipped without a word on both scans. A category or a "Ką
parduoda" the spider was never shown is logged as an error and skipped: never a guess. A
homestead filed under "Parduodami sklypai" (one was) is a plot by the site's own category.

The district. The ad page's "Miestas / Rajonas" row names the municipality ("Kretingos r.
sav."); only that value is stored, anything else (Palanga, Klaipėdos r. sav., ...) is skipped and
counted, and a page that names none is an error (not counted: it was not read). "Mikrorajonas /
Gyvenvietė" is the settlement and "Gatvė" the street ("-" when there is none).

Rentals and wanted ads are filed under sale categories too (with "Ką parduoda" filled in): both
scans skip an ad whose title holds a rent, wanted or swap word (`TITLE_NOT_FOR_SALE`) or whose
first 200 characters hold a wanted word (`TEXT_WANTED`). "nuom" is judged on the title only.

Old ads. The site keeps ads for years: the 46 on 2026-12-05 were posted between 2021-02 and
2026-10 and nothing on a page marks one expired. What the list shows is stored; the posting date
("Įkelta", on the ad page beside the city) is kept in `raw_data["posted"]` as an ISO date.

Pages. The list shows 12 ads a page (`?page=N`; `per_page` is offered by the site but not used).
The count "Rasta 43 skelbimų" is in the list header; a pager (`ul.pagging`, the current page
`li.active`) is drawn only when there is more than one page. The walk is complete on the page the
pager marks as current with no later page linked, or on a list with no pager whose count has been
reached (`is_last_page`). The block "Naujausi skelbimai" under the list uses the same card markup
and is not read (cards are taken from `#adsBlock`).

Ad page. Attribute rows (`div.attributesBlock dl`, `dt` label and `dd` value): houses carry
"Statybos metai", "Būklė", "Bendras plotas, m²" (a dot decimal: "86.74"), "Kambarių skaičius",
"Šildymas", "Komunikacijos, kanalizacija, vanduo", "Žemės sklypas" (whole ares), "Ką parduoda",
"Pastato tipas"; plots "Sklypo paskirtis", "Sklypo plotas arais", "Komunikacijos, kanalizacija,
vanduo" and "Kitos ypatybės". The price is "Kaina: 89000,00 €" (a comma decimal). Not on the page:
a map pin, a sold or reserved mark ("Prekė parduota" is only an option of the report form), a
structured floor count of a house. The seller's box (name, phone button) is not read, and the
descriptions often end with the agent's name, e-mail and phone, which `clean_lines` cuts.

Usage:
    scrapy crawl rinka
    scrapy crawl rinka -a max_pages=1
    scrapy crawl rinka -a target=plot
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
from realestate_spiders.spiders.listings.text import clean_lines, with_sav

# The site's two decimal marks, read from saved pages: the price is "89000,00 €", the areas of
# the attribute rows "86.74" (and whole ares).
PRICE_MARK = ","
AREA_MARK = "."
# A card's link ends in the ad's id: ".../skelbimas/parduodamas-namas-kretingoje-id-5012387".
AD_ID = re.compile(r"-id-(\d+)$")
# "Rasta 43 skelbimų" in the list header.
RESULT_COUNT = re.compile(r"Rasta\s+(\d+)\s+skelbim")
PAGE_PARAM = re.compile(r"[?&]page=(\d+)")
POSTED = re.compile(r"\b(\d{4}) (\d{2}) (\d{2})\b")
# Rentals, wanted ads and swaps filed under a sale category carry that category and "Ką parduoda"
# too, so only their words give them away. The title is judged for all of these ("nuom" there
# only: a house for sale that is rented out today says so in its text); the opening of the text
# for the wanted ones. Not kretingosskelbimai's NOT_FOR_SALE: it also cuts "statybai", a normal
# word in a plot ad.
TITLE_NOT_FOR_SALE = re.compile(
    r"nuom|išnuomoj|ieškom|ieškau|ieško|pirktum|pirksiu|\bperku\b|\bkeičiu",
    re.IGNORECASE,
)
TEXT_WANTED = re.compile(r"ieškom|ieškau|pirktum|pirksiu|\bperku\b", re.IGNORECASE)
# A seller's phrase: the property "seeks" a buyer, its new owners or its own owner ("Ieškome
# rimto pirkėjo", "Sodyba ieško naujų šeimininkų", "Namas ieško savo šeimininko"). An owner
# counts only after "nauj…" or "savo": "Ieškau savininko, kuris parduotų sodybą" and "Ieškau
# namo iš savininko" are a wanted ad's own words and stay wanted. Taken out of the title and the
# opening before the wanted words are looked for.
SEEKS_A_BUYER = re.compile(
    r"iešk\w*\s+(?:(?:nauj|ger|rimt|tikr)\w*\s+){0,2}pirkėj\w*"
    r"|iešk\w*\s+(?:sav\w*\s+)?nauj\w*\s+(?:šeiminink|savinink)\w*"
    r"|iešk\w*\s+savo\s+(?:šeiminink|savinink)\w*",
    re.IGNORECASE,
)
TEXT_OPENING = 200
# The list's notice over an empty list.
NOTHING_FOUND = "Skelbimų nerasta."

# The ad page's breadcrumb names the category; lower case. Read on ad pages on 2026-12-05:
# "Parduodami namai", "Parduodami sklypai", "Parduodami butai", "Butų nuoma".
HOUSE_CATEGORIES = frozenset({"parduodami namai", "parduodamos sodybos"})
PLOT_CATEGORIES = frozenset({"parduodami sklypai"})
# The other categories of the site's menu, on every list page; none was read on an ad page.
OTHER_CATEGORIES = frozenset(
    {
        "parduodami butai",
        "butų nuoma",
        "parduodami kambariai",
        "kambarių nuoma",
        "sklypų nuoma",
        "namų nuoma",
        "sodybų nuoma",
        "parduodamos patalpos, pastatai",
        "patalpų nuoma",
        "parduodami garažai",
        "garažų nuoma",
        "naujos statybos projektai",
        "trumpalaikė nuoma",
        "nuoma poilsiavietėse, kurortuose",
        "ieško nekilnojamojo turto",
        "nuoma renginiams, pobūviams, vakareliams ir kt.",
        "nekilnojamojo turto paslaugos",
    }
)
KNOWN_CATEGORIES = HOUSE_CATEGORIES | PLOT_CATEGORIES | OTHER_CATEGORIES
# "Ką parduoda" in the houses category, read on three ads ("Namą", "Dalį namo", "Kotedžą").
HOUSE_KINDS = frozenset({"namą", "dalį namo", "kotedžą"})
HOMESTEAD_CATEGORY = "parduodamos sodybos"


class RinkaSpider(ListingSpider):
    name = "rinka"
    allowed_domains = ["rinka.lt"]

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
        for href in response.css("#adsBlock div.ad a.title::attr(href)").getall():
            if AD_ID.search(href or ""):
                yield IndexLink(response.urljoin(href.strip()))

    @staticmethod
    def _result_count(response: Response) -> int | None:
        """The list header's "Rasta N skelbimų"."""
        header = " ".join(response.css("div.listControlBlock ::text").getall())
        match = RESULT_COUNT.search(header)
        return int(match.group(1)) if match else None

    def site_says_none(self, response: Response) -> bool:
        """ "Rasta 0 skelbimų" with the notice "Skelbimų nerasta." and no card: what the site
        serves for a list with no ad. Either alone, or a notice reworded, says nothing."""
        notice = " ".join(response.css("div.alert-info ::text").getall()).strip()
        return (
            self._result_count(response) == 0
            and notice == NOTHING_FOUND
            and not response.css("#adsBlock div.ad")
        )

    def is_last_page(self, response: Response) -> bool:
        """With a pager: the page asked for is the one marked `li.active` and no link names a
        later page. Without one the site draws a single page, and its list header's count says
        so: the walk has then seen as many ads as the count. A page with neither says nothing."""
        page = int(response.meta.get("page") or 1)
        pager = response.css("ul.pagging")
        if not pager:
            return self.count_reached(response, self._result_count(response))
        if pager.css("li.active span::text").get("").strip() != str(page):
            return False
        later = [
            int(match.group(1))
            for href in pager.css("a::attr(href)").getall()
            if (match := PAGE_PARAM.search(href))
        ]
        return not any(n > page for n in later) and not pager.css('a[rel="next"]')

    # --- detail --------------------------------------------------------------------
    def parse_detail(self, response: Response):
        block = response.css("#adFullBlock")
        title = " ".join(block.css("h1 ::text").getall()).strip()
        match = AD_ID.search(response.url)
        if not title or not match:
            self.logger.warning("No listing on %s", response.url)
            return
        source_id = match.group(1)

        category = self._category(response)
        facts = self._facts(block)
        is_plot_page = self.target == plots.PROPERTY_TYPE
        if not self._wanted(response, category, facts, is_plot_page):
            return
        description_lines = self._description_lines(block)
        if self._not_for_sale(title, description_lines):
            self.logger.info("Skipping %s: a rental, wanted or swap ad (%r)", response.url, title)
            self.crawler.stats.inc_value("nt/details_skipped")
            return
        district = facts.get("Miestas / Rajonas", "")
        if not district:
            # A page that names no district was not read (the label renamed, say): an error,
            # and not a counted skip, which would let a scan that stored nothing look ok.
            self.logger.error(
                "No 'Miestas / Rajonas' on %s: the ad page's attribute rows changed?", response.url
            )
            return
        if district != SCAN_AREA.municipality:
            self.logger.info("Skipping %s: district %r", response.url, district)
            self.crawler.stats.inc_value("nt/details_skipped")
            return

        street = facts.get("Gatvė", "").strip()
        street = "" if street in ("", "-") else street
        place = facts.get("Mikrorajonas / Gyvenvietė", "").strip()
        price_text = " ".join(block.xpath("./span[contains(@class, 'price')]/text()").getall())
        item = ListingItem(
            url=response.url,
            source=self.name,
            source_id=source_id,
            title=title,
            description=clean_lines(description_lines),
            price=price_reading(re.sub(r"^\s*Kaina:?", "", price_text), decimal_mark=PRICE_MARK),
            property_type=self.target,
            listing_type="sale",
            address=", ".join(
                part for part in (street, with_sav(place), SCAN_AREA.municipality) if part
            ),
            city=place,
            municipality=SCAN_AREA.municipality,
            photo_urls=self._photos(response),
            raw_data={
                "posted": self._posted(block),
                "category": category,
                "facts": facts,
            },
            scraped_at=datetime.now(UTC).isoformat(),
        )
        if is_plot_page:
            item["plot_area_ares"] = plot_ares(
                facts.get("Sklypo plotas arais"), decimal_mark=AREA_MARK
            )
            features = facts.get("Komunikacijos, kanalizacija, vanduo")
            item["raw_data"].update(
                plots.land_facts(
                    facts.get("Sklypo paskirtis"),
                    plots.split_features(features) if features is not None else None,
                )
            )
            yield item
            return

        item["area_sqm"] = number(facts.get("Bendras plotas, m²"), decimal_mark=AREA_MARK)
        item["plot_area_ares"] = plot_ares(facts.get("Žemės sklypas"), decimal_mark=AREA_MARK)
        item["rooms"] = whole_number(facts.get("Kambarių skaičius"))
        item["year_built"] = year(facts.get("Statybos metai"))
        item["building_type"] = BUILDING_TYPE_MAP.get(facts.get("Pastato tipas", "").lower(), "")
        item["heating_type"] = facts.get("Šildymas", "")
        yield item

    def _wanted(
        self, response: Response, category: str, facts: dict[str, str], is_plot_page: bool
    ) -> bool:
        """Whether this scan keeps the ad, by the category and "Ką parduoda" the page names.
        A skip of a kind the site's own words put elsewhere is silent (counted in
        `nt/details_skipped`); a word never shown is an error."""
        key = category.lower()
        if key in PLOT_CATEGORIES:
            return self._keep_or_skip(response, category, is_plot_page)
        if key in HOUSE_CATEGORIES:
            sold = facts.get("Ką parduoda", "")
            if sold.lower() not in HOUSE_KINDS and not (key == HOMESTEAD_CATEGORY and not sold):
                if not is_plot_page:
                    # Never a guess. An error makes the run partial, so a person adds the word.
                    self.logger.error(
                        "Unknown 'Ką parduoda' %r in %r on %s: add it to HOUSE_KINDS in rinka.py",
                        sold,
                        category,
                        response.url,
                    )
                    return False
            return self._keep_or_skip(response, category, not is_plot_page)
        if key in OTHER_CATEGORIES:
            return self._keep_or_skip(response, category, False)
        self.logger.error(
            "Unknown category %r on %s: add it to the categories in rinka.py",
            category,
            response.url,
        )
        return False

    @staticmethod
    def _not_for_sale(title: str, description_lines: list[str]) -> bool:
        """A rental, wanted or swap ad by its title, or a wanted ad by the opening of its text."""
        if TITLE_NOT_FOR_SALE.search(SEEKS_A_BUYER.sub(" ", title)):
            return True
        opening = " ".join(" ".join(description_lines).split())[:TEXT_OPENING]
        return bool(TEXT_WANTED.search(SEEKS_A_BUYER.sub(" ", opening)))

    def _keep_or_skip(self, response: Response, category: str, keep: bool) -> bool:
        if not keep:
            self.logger.info(
                "Skipping %s: category %r on the %s scan", response.url, category, self.target
            )
            self.crawler.stats.inc_value("nt/details_skipped")
        return keep

    @staticmethod
    def _category(response: Response) -> str:
        """The ad's category in the site's words: the first breadcrumb name the spider knows.
        A sub-category follows its category ("Ieško nekilnojamojo turto" > "Perka garažus",
        read on an ad on 2026-12-05) and is in no menu, so the category's word decides. A
        breadcrumb with no known name gives its last one, which is then reported as unknown."""
        names = [
            name.strip()
            for name in response.css(
                'ol.breadcrumb li[itemprop="itemListElement"] span[itemprop="name"]::text'
            ).getall()
        ]
        for name in names:
            if name.lower() in KNOWN_CATEGORIES:
                return name
        return names[-1] if names else ""

    @staticmethod
    def _facts(block: Selector) -> dict[str, str]:
        """The attribute rows: `<dt>Label:</dt><dd>value</dd>`, label without its colon."""
        facts: dict[str, str] = {}
        for row in block.css("div.attributesBlock dl"):
            label = " ".join(row.css("dt ::text").getall()).strip().rstrip(":").strip()
            value = " ".join(" ".join(row.css("dd ::text").getall()).split())
            if label:
                facts[label] = value
        return facts

    @staticmethod
    def _posted(block: Selector) -> str:
        """The posting date beside the city, "2023 06 21", as an ISO date; "" when absent."""
        match = POSTED.search(" ".join(block.css("div.infoBlock ::text").getall()))
        return "-".join(match.groups()) if match else ""

    @staticmethod
    def _description_lines(block: Selector) -> list[str]:
        raw = block.css('p[itemprop="description"]').get() or ""
        text = html.unescape(re.sub(r"<[^>]+>", "", re.sub(r"<br\s*/?>", "\n", raw)))
        return text.split("\n")

    @staticmethod
    def _photos(response: Response) -> list[str]:
        """The gallery's pictures, each once; the site's grey placeholder is not a photo."""
        urls = []
        for src in response.css(
            "#adFullBlock div.galleryBlock img::attr(src), "
            '#adFullBlock div.imageBlock img[itemprop="image"]::attr(src)'
        ).getall():
            url = response.urljoin(src.strip())
            if "/img/default/" not in url and url not in urls:
                urls.append(url)
        return urls
