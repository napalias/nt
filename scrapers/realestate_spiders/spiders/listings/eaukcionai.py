"""E. varžytynės (eaukcionai.lt): the state's electronic auction portal (Registrų centras).

Bailiffs' and insolvency administrators' sales, Turto bankas, state land and municipal property
are all on one site, plain server-rendered HTML (Java, `/evs/pages/...`). A lot is not an ad: it
has a start price, an end time and is often a share of a property. How the app shows lots is the
owner's open decision, so the registry entry is off (`enabled=False`) and this spider only turns
a lot into an ordinary listing item the app can show, or not, with one switch:

- `price` is the start price ("Pradinė pardavimo kaina"), which for a share is the share's;
- the size (`plot_area_ares`, `area_sqm`) is then the share's too ("Parduodamo turto dalies
  plotas"), never the whole property's, or a lot would look like a bargain per hectare; the
  whole size stays in `raw_data["auction"]["whole_area"]` (`whole_plot_area` for the land of a
  house lot);
- the title starts with "Varžytynės: ";
- `raw_data["auction"]` holds `start_price`, `ends_at` (the page's own "Pabaigos data": a date
  and a time, no zone is stated, so `ends_at_zone` says it is Lithuanian local time, the
  portal's own), `number` (the lot's "Nr." as people say it; the ad's key is the page's `id`),
  `share` (only when a deciding object of the lot is a share: "1/6", or each one, "1/6, 1/3"),
  `organiser_kind` (the state label: "Antstolių varžytynės", "Turto banko aukcionai", "Kiti
  aukcionai"), each only when the page states it.

One list serves both scans. The list URL carries the portal's own filters: `estateType=1`
("Nekilnojamas turtas": plots, buildings, premises, other structures), `municipality=127`
("Kretingos r. sav.") and `stateType=PASKELBTA-IR-VYKSTA` (its option "Paskelbta ir Vyksta":
announced and running, never a finished auction). The site counts pages from 0 (`page=0`), 20
lots a page; the pager (`ul.pagination`, the current page `li.active a[data-page]`, the "Kitas
puslapis" link `li.disabled` on the last page) is drawn only when there is more than one page:
the saved lists of 1 and 8 cards have none. A list that finds nothing says so in a
`div.msg.error` ("Pagal nurodytus kriterijus rezultatų nerasta."), which `site_says_none` reads.
The list's own search form says what it was drawn for (the selected options of `estateType`,
`stateType` and `municipality`): a page drawn for other filters than the start URL's, or whose
form cannot be read, fails the walk (`parse_index`), and so does a page that links a later one
but holds other than a full page of cards: such a page is cut short or broken, and no lot of it
is read.
A walk per object kind would end "empty" on most days, and a scan with such a walk is never
complete, so both scans walk the one list and the lot's own objects decide.

Ad page (`/evs/pages/auction.do?id=<id>&number=<number>`): the lot's rows
(`div.load_block ul.list`: "Būsena" with a state label and the kind-of-organiser label,
"Pabaigos data", "Pradinė pardavimo kaina") and one `div.product_desc` per object sold: its
heading ("Parduodamas turtas: Gyvenamasis namas"), rows "Parduodama turto dalis" ("1/6"),
"Bendras turto plotas" ("102 a. (1,02 ha.)", "68,35 kv. m": the comma is the decimal mark),
"Turto potipis" ("Sklypai", "Pastatai", "Patalpos/Butai", "Kiti statiniai"), "Aprašymas" (HTML),
"Kadastrinis Nr.", "Adresas" ("Kretingos r. sav. Abakų k. Pavyzdžio g. 1"), and the lot's own text
"Apie objektą" (Turto bankas and "Kiti aukcionai" lots). A lot has one or several objects.

Which scan a lot belongs to is read from its objects, by `Turto potipis` and, for a building, by
its name:

- any residential house: a house lot (the land and yard structures of the lot ride along);
- otherwise any other building or premises (an administrative building, a flat): no scan's, so
  skipped;
- otherwise land only: a plot lot.

A subtype or a building name the spider was never shown is logged as an error and skipped:
never a guess (`HOUSE_NAMES`, `OTHER_BUILDINGS`). The names come from the saved ad pages and
from the cards of five list pages read on 2026-12-05; only "Gyvenamasis namas" and
"Administracinis pastatas" were read on an ad page. A state label that is not a known one is an
error too; a finished lot's page is skipped (the list filter keeps them out, this is the second
net).

Not read, on purpose: the owners ("Savininkai"), the executor's / organiser's box
(`div.additional_block`: name, phone, e-mail), "Turto apžiūra" and the agreements' row, which
carry people's names and contacts. Not on the page: a map pin (the map is an image), a sold or
reserved mark for a lot that is still running, a heating or utility list.

Usage:
    scrapy crawl eaukcionai
    scrapy crawl eaukcionai -a max_pages=1
    scrapy crawl eaukcionai -a target=plot
"""

from __future__ import annotations

import html
import re
from collections.abc import Iterator
from datetime import UTC, datetime
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from apps.listings.sources import SCAN_AREA
from scrapy.http import Response
from scrapy.selector import Selector
from scrapy.settings.default_settings import DOWNLOAD_HANDLERS_BASE

from realestate_spiders.items import ListingItem
from realestate_spiders.spiders.listings import plots
from realestate_spiders.spiders.listings.base import IndexLink, ListingSpider, WalkEnd
from realestate_spiders.spiders.listings.fields import number, plot_ares, price_reading, town_name
from realestate_spiders.spiders.listings.text import clean_lines

# "32,30 Eur", "68,35 kv. m", "1,02 ha.": the comma is this site's decimal mark; thousands are
# written with a space ("157 312 Eur").
DECIMAL_MARK = ","
# Lots on a full list page (20 on page 1 of the 47-page national list, 2026-12-05).
PAGE_SIZE = 20
AD_ID = re.compile(r"[?&]id=(\d+)")
SCRIPT_ID = re.compile(r"auction\.id\s*=\s*(\d+)")
LOT_NUMBER = re.compile(r"Nr\.\s*(\d+)")
HEADING_PREFIX = "Parduodamas turtas:"
NO_RESULTS = "Pagal nurodytus kriterijus rezultatų nerasta."
# The selects of the list's search form that the start URL's filters are read back from.
LIST_FILTERS = ("estateType", "stateType", "municipality")
# "Pabaigos data" is a date and a time with no zone: the portal is Lithuanian, its clock too.
LOCAL_ZONE = "Europe/Vilnius"
# The auction source's own privacy rule: a bailiff's description may name the debtor (skolininkas),
# the owner (savininkas) or the creditor (išieškotojas) or give a personal code ("a.k.", or the 11
# digits of one, which start with 3 to 6). `clean_lines` cuts contacts only, so such a line is
# dropped whole before the text is stored.
PRIVATE_LINE = re.compile(r"skolinink|savinink|išieškotoj|a\.\s?k\.|\b[3-6]\d{10}\b", re.IGNORECASE)
# "Kretingos r. sav. Kretingos m. Tvenkinio g. 1": district, settlement with its kind, street.
SETTLEMENT = re.compile(r"^(?P<place>.+?\s(?:m|k|km|vs|mstl)\.)(?:\s+(?P<street>.+))?$")

# "Turto potipis" as the site writes it, lower case: the four of real estate (estateType=1).
LAND = "sklypai"
BUILDING = "pastatai"
PREMISES = "patalpos/butai"
STRUCTURES = "kiti statiniai"
SUBTYPES = frozenset({LAND, BUILDING, PREMISES, STRUCTURES})
# An object's name (the page's heading) under "Pastatai", lower case. "Gyvenamasis namas" was
# read on an ad page and "Gyvenamas namas" on one list card; the rest are the names on list
# cards of 2026-12-05 (and "Administracinis pastatas" on an ad page): none of them a home.
HOUSE_NAMES = frozenset({"gyvenamasis namas", "gyvenamas namas"})
OTHER_BUILDINGS = frozenset(
    {
        "administracinis pastatas",
        "atliekų saugykla",
        "cechas",
        "kruopų fasavimo cechas",
        "ūkinis pastatas",
        "garažas",
        "viralinė",
        "tvartas",
        "daržinė",
    }
)
# The lot's state label (`span.label-primary`), lower case. Only "Vykstančios" (running) and the
# two finished forms were read; the announced forms follow the pattern of "Įvykusios" /
# "Įvykęs" (varžytynės, aukcionas) and are expected, not seen, as are the other finished ones.
ACTIVE_STATES = frozenset({"vykstančios", "vykstantis", "paskelbtos", "paskelbtas"})
FINISHED_STATES = frozenset(
    {
        "įvykusios",
        "įvykęs",
        "neįvykusios",
        "neįvykęs",
        "baigtos",
        "baigtas",
        "atšauktos",
        "atšauktas",
    }
)


def _words(text: str) -> str:
    return " ".join(text.split())


def _lines(markup: str) -> list[str]:
    """The text of a snippet of the page's HTML, one entry per paragraph or line break."""
    breaks = re.sub(r"</p>|<br\s*/?>", "\n", markup or "")
    text = html.unescape(re.sub(r"<[^>]+>", "", breaks))
    return [line.strip() for line in text.split("\n") if line.strip()]


class Obj:
    """One object sold in a lot (`div.product_desc`)."""

    def __init__(self, block: Selector) -> None:
        heading = _words(" ".join(block.css("h2 ::text").getall()))
        self.heading = heading
        self.for_sale = heading.startswith(HEADING_PREFIX)
        self.name = heading.removeprefix(HEADING_PREFIX).strip()
        self.rows: dict[str, str] = {}
        self.html: dict[str, str] = {}
        for row in block.css("ul.list > li"):
            label = _words(" ".join(row.xpath("./span[@class='left']//text()").getall()))
            value = row.xpath("./*[contains(@class, 'right')]")
            label = label.rstrip(":").strip()
            if label and value:
                self.rows[label] = _words(" ".join(value.xpath(".//text()").getall()))
                self.html[label] = value.get()
        self.subtype = self.rows.get("Turto potipis", "")
        self.photos = block.css("a.fancybox-gallery::attr(href)").getall()

    @property
    def share(self) -> str:
        """The share sold ("1/6"), only when it is one."""
        value = self.rows.get("Parduodama turto dalis", "").replace(" ", "")
        return "" if value in ("", "1/1") else value

    @property
    def whole_area(self) -> str:
        """The whole property's size as the page writes it ("102 a. (1,02 ha.)")."""
        return self.rows.get("Bendras turto plotas", "")

    @property
    def sold_area(self) -> str:
        """The size of the share sold ("17 a. (0,17 ha.)"); the whole's when nothing else."""
        return self.rows.get("Parduodamo turto dalies plotas", "")

    @property
    def address(self) -> str:
        return self.rows.get("Adresas", "")

    @property
    def description_lines(self) -> list[str]:
        return _lines(self.html.get("Aprašymas", ""))


class EaukcionaiSpider(ListingSpider):
    name = "eaukcionai"
    allowed_domains = ["eaukcionai.lt"]

    custom_settings = {
        # A government portal: well over the 3 s floor.
        "DOWNLOAD_DELAY": 5,
        "CONCURRENT_REQUESTS_PER_DOMAIN": 1,
        "DOWNLOAD_HANDLERS": {
            "http": DOWNLOAD_HANDLERS_BASE["http"],
            "https": DOWNLOAD_HANDLERS_BASE["https"],
        },
    }

    # --- index ---------------------------------------------------------------------
    def page_url(self, start_url: str, page: int) -> str:
        """The site counts pages from 0: our page 1 is `page=0`."""
        parts = urlsplit(start_url)
        asked = str(page - 1)
        query = [(k, asked if k == self.page_param else v) for k, v in parse_qsl(parts.query)]
        if not any(k == self.page_param for k, _ in query):
            query.append((self.page_param, asked))
        return urlunsplit(parts._replace(query=urlencode(query)))

    def index_links(self, response: Response) -> Iterator[IndexLink]:
        for card in response.css("ul.bid_list > li"):
            href = card.css("h2.no a::attr(href)").get() or card.css("a.foto::attr(href)").get("")
            if AD_ID.search(href or ""):
                yield IndexLink(response.urljoin(href.strip()))

    def site_says_none(self, response: Response) -> bool:
        """The list's own "Pagal nurodytus kriterijus rezultatų nerasta." over no card. A page
        that has any card, or says something else, says nothing."""
        if response.css("ul.bid_list > li"):
            return False
        messages = (
            _words(" ".join(m.css("::text").getall())) for m in response.css("div.msg.error")
        )
        return NO_RESULTS in messages

    def parse_index(self, response: Response):
        """The base walk, after two checks that a page is the list the walk asked for: its search
        form shows the filters of the start URL, and a page that links a later one is full. Both
        failures are errors that end the walk as failed, with no lot of the page asked for."""
        problem = self._list_problem(response)
        if problem:
            start_url = response.meta["index_url"]
            self.logger.error(
                "Page %s of %s is not read: %s", response.meta["page"], start_url, problem
            )
            self._end_walk(start_url, WalkEnd.FAILED)
            return
        yield from super().parse_index(response)

    def _list_problem(self, response: Response) -> str:
        asked = dict(parse_qsl(urlsplit(response.meta["index_url"]).query))
        for name in LIST_FILTERS:
            select = response.xpath(f"//select[@name='{name}']")
            if not select:
                return (
                    f"its search form shows no {name} (the start URL asks for {asked.get(name)!r})"
                )
            shown = select.xpath(".//option[@selected]/@value").getall()
            if not shown:  # a browser shows the first option of a select with none selected
                shown = select.xpath("(.//option)[1]/@value").getall()
            if shown != [asked.get(name, "")]:
                return f"drawn for {name} {shown}, the start URL asks for {asked.get(name, '')!r}"
        pager = response.css("ul.pagination")
        cards = len(response.css("ul.bid_list > li"))
        page = int(response.meta.get("page") or 1)
        if pager and self._links_later_page(pager[0], page) and cards != PAGE_SIZE:
            return f"it links a later page but holds {cards} cards, a full page holds {PAGE_SIZE}"
        return ""

    @staticmethod
    def _links_later_page(pager: Selector, page: int) -> bool:
        """Whether the pager names a page after `page`: an open "Kitas puslapis" link or a
        numbered link past it (`data-page` counts from 0)."""
        following = pager.xpath("./li[a[@aria-label='Kitas puslapis']]")
        if any("disabled" not in (li.xpath("./@class").get() or "") for li in following):
            return True
        later = pager.xpath(
            "./li[not(contains(@class, 'disabled'))][not(a[@aria-label='Kitas puslapis'])]"
            "/a/@data-page"
        ).getall()
        return any(n.isdigit() and int(n) > page - 1 for n in later)

    def is_last_page(self, response: Response) -> bool:
        """With a pager: the page asked for is the active one (`data-page` counts from 0), its
        "Kitas puslapis" link is disabled and no numbered link names a later page. Without one
        the site is saying there is a single page (it draws none then), but only on page 1 and
        only when the page is short: a full page with no pager says nothing."""
        page = int(response.meta.get("page") or 1)
        pager = response.css("ul.pagination")
        if not pager:
            cards = response.css("ul.bid_list > li")
            return page == 1 and 0 < len(cards) < PAGE_SIZE
        pager = pager[0]
        if pager.css("li.active a::attr(data-page)").get() != str(page - 1):
            return False
        following = pager.xpath("./li[a[@aria-label='Kitas puslapis']]")
        if len(following) != 1 or "disabled" not in (following.xpath("./@class").get() or ""):
            return False
        later = [
            int(n)
            for n in pager.xpath(
                "./li[not(contains(@class, 'disabled'))][not(a[@aria-label='Kitas puslapis'])]"
                "/a/@data-page"
            ).getall()
            if n.isdigit() and int(n) > page - 1
        ]
        return not later

    # --- detail --------------------------------------------------------------------
    def parse_detail(self, response: Response):
        lot = self._lot_rows(response)
        match = AD_ID.search(response.url) or SCRIPT_ID.search(response.text)
        objects = [Obj(block) for block in response.css("div.product_desc")]
        if not match or not (lot or objects):
            self.logger.warning("No lot on %s", response.url)
            return
        source_id = match.group(1)

        state = _words(" ".join(response.css("div.load_block span.label-primary::text").getall()))
        if state.lower() in FINISHED_STATES:
            self.logger.info("Skipping %s: a lot that is %r", response.url, state)
            self.crawler.stats.inc_value("nt/details_skipped")
            return
        if state.lower() not in ACTIVE_STATES:
            # Never a guess. An error makes the run partial, so a person adds the state.
            self.logger.error(
                "Unknown lot state %r on %s: add it to the states in eaukcionai.py",
                state,
                response.url,
            )
            return

        # Every object is "Parduodamas turtas: ...". Another heading is another kind of lot (a
        # lease of state land, priced at its rent, would read as a plot for sale at that price).
        not_for_sale = [obj.heading for obj in objects if not obj.for_sale]
        if not_for_sale:
            self.logger.error(
                "Object heading %r on %s does not start with %r: not a lot for sale, not read",
                not_for_sale[0],
                response.url,
                HEADING_PREFIX,
            )
            return

        kinds = [self._kind(obj, response.url) for obj in objects]
        if not objects or None in kinds:
            if not objects:
                self.logger.error("No object sold on %s", response.url)
            return
        if "house" in kinds:
            lot_kind = "house"
        elif "other" in kinds or "land" not in kinds:
            lot_kind = ""
        else:
            lot_kind = plots.PROPERTY_TYPE
        if lot_kind != self.target:
            self.logger.info(
                "Skipping %s: a %s lot on the %s scan",
                response.url,
                lot_kind or "other",
                self.target,
            )
            self.crawler.stats.inc_value("nt/details_skipped")
            return

        deciding_kind = "house" if lot_kind == "house" else "land"
        deciding = [obj for obj, kind in zip(objects, kinds, strict=True) if kind == deciding_kind]
        # The list is already filtered to the district, so an object with no address at all is a
        # page the spider cannot place: an error (a person looks), not a counted skip.
        unplaced = [obj for obj in deciding if not obj.address]
        for obj in unplaced:
            self.logger.error('No address ("Adresas") for the %r of %s', obj.name, response.url)
        here = [obj for obj in deciding if self._parts(obj.address)]
        if not here:
            if not unplaced:
                self.logger.info(
                    "Skipping %s: no object of the lot is in %s",
                    response.url,
                    SCAN_AREA.municipality,
                )
                self.crawler.stats.inc_value("nt/details_skipped")
            return
        main = here[0]
        street, place = self._parts(main.address)
        lands = [
            o for o, k in zip(objects, kinds, strict=True) if k == "land" and self._parts(o.address)
        ]

        start_price = price_reading(lot.get("Pradinė pardavimo kaina"), decimal_mark=DECIMAL_MARK)
        # The lot is a share lot if any object that decides it is a share; each share is named
        # once ("1/6", "1/6, 1/3").
        share = ", ".join(dict.fromkeys(o.share for o in here if o.share))
        auction: dict[str, object] = {}
        if isinstance(start_price, float):
            auction["start_price"] = start_price
        if lot.get("Pabaigos data"):
            auction["ends_at"] = lot["Pabaigos data"]
            auction["ends_at_zone"] = LOCAL_ZONE
        lot_number = LOT_NUMBER.search(" ".join(response.css("main > h2 ::text").getall()))
        if lot_number:
            auction["number"] = lot_number.group(1)
        if share:
            auction["share"] = share
        organiser = _words(
            " ".join(response.css("div.load_block span.label-default::text").getall())
        )
        if organiser:
            auction["organiser_kind"] = organiser

        name = f"{main.name} {share} dalis" if share else main.name
        item = ListingItem(
            url=response.url,
            source=self.name,
            source_id=source_id,
            title="Varžytynės: " + ", ".join(part for part in (name, street, place) if part),
            description=clean_lines(self._description(response, objects)),
            price=start_price,
            property_type=self.target,
            listing_type="sale",
            address=", ".join(p for p in (street, place, SCAN_AREA.municipality) if p),
            city=town_name(place),
            municipality=SCAN_AREA.municipality,
            photo_urls=self._photos(response, objects),
            raw_data={
                "auction": auction,
                "state": state,
                "objects": [
                    {
                        "name": o.name,
                        "subtype": o.subtype,
                        **({"share": o.share} if o.share else {}),
                    }
                    for o in objects
                ],
            },
            scraped_at=datetime.now(UTC).isoformat(),
        )
        cadastral = main.rows.get("Kadastrinis Nr.")
        if cadastral:
            item["cadastral_number"] = cadastral
        # The price is the start price of what is sold, a share included, so a size is the size
        # of that share ("Parduodamo turto dalies plotas"); the whole property's size is kept
        # in `auction` only (a 1/6 share of 102 a is 17 a, and it costs 323 Eur).
        if lot_kind == plots.PROPERTY_TYPE:
            if len(here) == 1:
                item["plot_area_ares"] = plot_ares(
                    self._sold_size(main, response.url), decimal_mark=DECIMAL_MARK
                )
                if main.share and main.whole_area:
                    auction["whole_area"] = main.whole_area
            yield item
            return

        item["area_sqm"] = number(self._sold_size(main, response.url), decimal_mark=DECIMAL_MARK)
        if main.share and main.whole_area:
            auction["whole_area"] = main.whole_area
        if len(lands) == 1:
            item["plot_area_ares"] = plot_ares(
                self._sold_size(lands[0], response.url), decimal_mark=DECIMAL_MARK
            )
            if lands[0].share and lands[0].whole_area:
                auction["whole_plot_area"] = lands[0].whole_area
        yield item

    def _sold_size(self, obj: Obj, url: str) -> str | None:
        """The size of what is sold of `obj`: the page's own "Parduodamo turto dalies plotas"
        for a share, and no size at all (a warning) when a share names none, never the whole
        property's. A whole property's size is the "Bendras turto plotas"."""
        if not obj.share:
            return obj.whole_area or obj.sold_area or None
        if not obj.sold_area:
            self.logger.warning(
                "The share %s of the %r on %s names no size of the share sold: no size stored",
                obj.share,
                obj.name,
                url,
            )
        return obj.sold_area or None

    def _kind(self, obj: Obj, url: str) -> str | None:
        """`house`, `land`, `other` (a building or premises that is not a home) or `ancillary`
        (yard structures), or None, with an error, for a subtype or a name never shown."""
        subtype = obj.subtype.lower()
        if subtype == LAND:
            return "land"
        if subtype == STRUCTURES:
            return "ancillary"
        if subtype == PREMISES:
            return "other"
        if subtype == BUILDING:
            name = obj.name.lower()
            if name in HOUSE_NAMES:
                return "house"
            if name in OTHER_BUILDINGS:
                return "other"
            self.logger.error(
                "Unknown building %r on %s: add it to the names in eaukcionai.py", obj.name, url
            )
            return None
        self.logger.error(
            "Unknown object subtype %r (%r) on %s: add it to the subtypes in eaukcionai.py",
            obj.subtype,
            obj.name,
            url,
        )
        return None

    @staticmethod
    def _lot_rows(response: Response) -> dict[str, str]:
        """The lot's own `label: value` rows (`div.load_block`)."""
        rows: dict[str, str] = {}
        for row in response.css("div.load_block ul.list > li"):
            label = _words(" ".join(row.xpath("./span[@class='left']//text()").getall()))
            value = row.xpath("./*[contains(@class, 'right')]//text()").getall()
            if label:
                rows[label.rstrip(":").strip()] = _words(" ".join(value))
        return rows

    @staticmethod
    def _parts(address: str) -> tuple[str, str] | None:
        """(street, settlement with its kind) of an address in the scan area's district, else
        None: "Kretingos r. sav. Abakų k. Pavyzdžio g. 1" -> ("Pavyzdžio g. 1", "Abakų k.")."""
        municipality = SCAN_AREA.municipality
        if not address.startswith(municipality):
            return None
        rest = address.removeprefix(municipality).strip()
        found = SETTLEMENT.match(rest)
        if found:
            return (found.group("street") or "", found.group("place"))
        return (rest, "")

    @staticmethod
    def _description(response: Response, objects: list[Obj]) -> list[str]:
        """The lot's own text ("Apie objektą"), then each object's description, without a line
        that names the debtor, the owner or a creditor, or gives a personal code."""
        about = response.xpath(
            "//ul[contains(@class, 'additional_info')]/li"
            "[span[@class='left'][contains(normalize-space(.), 'Apie objektą')]]"
            "/span[contains(@class, 'right')]"
        ).get()
        lines = _lines(about or "")
        for obj in objects:
            lines.extend(obj.description_lines)
        return [line for line in lines if not PRIVATE_LINE.search(line)]

    @staticmethod
    def _photos(response: Response, objects: list[Obj]) -> list[str]:
        """The full-size links of every object's gallery, each once."""
        hrefs = [href.strip() for obj in objects for href in obj.photos]
        return [response.urljoin(h).replace(" ", "%20") for h in dict.fromkeys(hrefs)]
