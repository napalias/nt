"""eaukcionai.lt spider against saved pages (no network).

    bash scripts/wt.sh scrapers python -m unittest discover -s tests -p "test_spider_eaukcionai.py"

The fixtures are real pages, trimmed and redacted (tests/fixtures/README.md). No announced or
running lot of a house was on the site on 2026-12-05, so the house, the building-and-land lot
and the plot of the "Kiti aukcionai" kind are lots that had already finished: the tests that
read them as items turn their state label to "Vykstančios" first (`running`), and say so.
"""

import re
import unittest
from urllib.parse import parse_qs, urlsplit

from apps.listings.sources import get_source
from spider_helpers import (
    PLACEHOLDERS,
    collect_start,
    dumped,
    make_response,
    make_spider,
    read_fixture,
    run_pipelines,
    split_requests,
    walk_ends,
)

from realestate_spiders.spiders.listings.base import ListingSpider
from realestate_spiders.spiders.listings.eaukcionai import PAGE_SIZE, EaukcionaiSpider

# One list for both scans: announced and running auctions of real estate in Kretingos r. sav.
DISTRICT_URL = (
    "https://www.eaukcionai.lt/evs/pages/auctions.do?listType=1&page=0&estateType=1"
    "&municipality=127&stateType=PASKELBTA-IR-VYKSTA"
)
AD = "https://www.eaukcionai.lt/evs/pages/auction.do?id={}&number={}"
PLOT_SHARE_URL = AD.format(910701, 910702)
HOUSE_URL = AD.format(910401, 910402)
BUILDING_URL = AD.format(337492, 336747)
KITI_URL = AD.format(339020, 338688)
BUILDING_FIELDS = ("area_sqm", "rooms", "year_built", "total_floors", "building_type")

PLOT_SHARE = "eaukcionai_detail_plot_share.html"
HOUSE = "eaukcionai_detail_house.html"
BUILDING_AND_LAND = "eaukcionai_detail_building_and_land.html"
KITI_PLOT = "eaukcionai_detail_plot_kiti.html"


def spider(target=None, **kwargs) -> EaukcionaiSpider:
    return make_spider(EaukcionaiSpider, **({"target": target} if target else {}), **kwargs)


def parse_index(sp, fixture="eaukcionai_index_kretinga_running.html", page=1, markup=None):
    markup = markup if markup is not None else read_fixture(fixture)
    response = make_response(DISTRICT_URL, markup, index_url=DISTRICT_URL, page=page)
    return list(sp.parse_index(response))


def running(markup: str) -> str:
    """A finished lot's page as a running lot's: only the state label changes."""
    out = re.sub(r">(Įvykusios|Įvykęs)<", ">Vykstančios<", markup)
    assert out != markup
    return out


def items_of(markup: str, url: str, target: str, sp=None):
    sp = sp or spider(target)
    return sp, list(sp.parse_detail(make_response(url, markup)))


def one(markup: str, url: str, target: str):
    _, items = items_of(markup, url, target)
    assert len(items) == 1, items
    return items[0]


def plot_share():
    return one(read_fixture(PLOT_SHARE), PLOT_SHARE_URL, "plot")


def house():
    return one(running(read_fixture(HOUSE)), HOUSE_URL, "house")


def kiti_plot():
    return one(running(read_fixture(KITI_PLOT)), KITI_URL, "plot")


def house_and_land():
    """The Turto bankas lot (admin building, yard, a plot) with its building named as a house,
    so the lot is a house lot: a made-up name over real rows."""
    markup = running(read_fixture(BUILDING_AND_LAND)).replace(
        "Parduodamas turtas: Administracinis pastatas",
        "Parduodamas turtas: Gyvenamasis namas",
    )
    return one(markup, BUILDING_URL, "house")


def with_object(markup: str, *, name=None, subtype=None, first=True) -> str:
    """The first object block of a saved page under another name and/or "Turto potipis"."""
    heading = re.search(r"Parduodamas turtas: [^\n<]+", markup)
    sub = re.search(r"(Turto potipis:</span>\s*<span class=\"right\">\s*)([^\n<]+)", markup)
    if name:
        markup = markup.replace(heading[0], f"Parduodamas turtas: {name}", 1)
    if subtype:
        markup = markup.replace(sub[0], sub[1] + subtype, 1)
    return markup


class StartTest(unittest.TestCase):
    def test_uses_the_shared_base(self) -> None:
        self.assertTrue(issubclass(EaukcionaiSpider, ListingSpider))

    def test_both_scans_walk_the_one_district_list(self) -> None:
        # One list holds houses and plots, so one walk that ends by itself serves both scans;
        # the lot's own objects say which scan it belongs to.
        source = get_source("eaukcionai")
        for target in ("house", "plot"):
            with self.subTest(target=target):
                sp = spider(target)
                self.assertEqual(sp.target, target)
                self.assertEqual([r.url for r in collect_start(sp)], [DISTRICT_URL])
                self.assertEqual(source.target(target).start_urls, (DISTRICT_URL,))
        self.assertEqual(spider().target, "house")
        self.assertEqual(spider().region, "kretinga")
        self.assertEqual(spider(max_pages="1").max_pages, 1)

    def test_the_start_url_is_announced_and_running_real_estate_of_kretinga(self) -> None:
        for url in get_source("eaukcionai").start_urls:
            query = parse_qs(urlsplit(url).query)
            self.assertEqual(query["municipality"], ["127"])  # Kretingos r. sav.
            self.assertEqual(query["estateType"], ["1"])  # Nekilnojamas turtas
            # The site's own "Paskelbta ir Vyksta": never a finished auction.
            self.assertEqual(query["stateType"], ["PASKELBTA-IR-VYKSTA"])
            self.assertEqual(query["page"], ["0"])  # the site counts pages from 0

    def test_the_source_is_off_until_the_owner_decides_how_lots_are_shown(self) -> None:
        source = get_source("eaukcionai")
        self.assertTrue(source.built)
        self.assertFalse(source.enabled)
        self.assertIn("owner", source.note.lower())

    def test_pages_count_from_zero(self) -> None:
        sp = spider()
        self.assertEqual(sp.page_url(DISTRICT_URL, 1), DISTRICT_URL)
        self.assertEqual(sp.page_url(DISTRICT_URL, 2), DISTRICT_URL.replace("page=0", "page=1"))
        self.assertEqual(sp.page_url(DISTRICT_URL, 47), DISTRICT_URL.replace("page=0", "page=46"))

    def test_a_start_url_with_no_page_parameter_gets_one(self) -> None:
        url = DISTRICT_URL.replace("&page=0", "")
        self.assertIn("page=0", spider().page_url(url, 1))
        self.assertIn("page=2", spider().page_url(url, 3))

    def test_no_browser_is_started(self) -> None:
        handlers = EaukcionaiSpider.custom_settings["DOWNLOAD_HANDLERS"]
        for scheme in ("http", "https"):
            self.assertNotIn("playwright", handlers[scheme].lower())

    def test_polite_settings_for_a_government_site(self) -> None:
        self.assertGreaterEqual(EaukcionaiSpider.custom_settings["DOWNLOAD_DELAY"], 5)
        self.assertEqual(EaukcionaiSpider.custom_settings["CONCURRENT_REQUESTS_PER_DOMAIN"], 1)
        self.assertGreaterEqual(get_source("eaukcionai").delay_s, 5)


class IndexTest(unittest.TestCase):
    def test_every_card_gets_one_detail_request(self) -> None:
        sp = spider("plot")
        details, _ = split_requests(sp, parse_index(sp))
        self.assertEqual([r.url for r in details], [PLOT_SHARE_URL])
        self.assertEqual(sp.crawler.stats.get_value("nt/links_seen"), 1)

    def test_every_card_of_a_longer_list_is_read_whatever_its_photo(self) -> None:
        # Eight cards, one of them with no photo (its link carries a CSS class instead of an
        # image), the finished ones with extra registration rows: all eight are lots.
        sp = spider("house")
        details, _ = split_requests(sp, parse_index(sp, "eaukcionai_index_kretinga_held.html"))
        self.assertEqual(len(details), 8)
        self.assertIn(AD.format(910501, 910502), [r.url for r in details])

    def test_a_list_below_a_full_page_with_no_pager_is_the_whole_list(self) -> None:
        # 1 and 7 cards, both saved with no pager: the site draws one only past a page.
        for fixture in (
            "eaukcionai_index_kretinga_running.html",
            "eaukcionai_index_kretinga_held.html",
        ):
            with self.subTest(fixture=fixture):
                sp = spider("plot")
                _, pages = split_requests(sp, parse_index(sp, fixture))
                self.assertEqual(pages, [])
                self.assertEqual(walk_ends(sp), {"ended": 1})

    def test_a_full_page_with_no_pager_is_not_the_last(self) -> None:
        sp = spider("plot")
        markup = read_fixture("eaukcionai_index_kretinga_held.html")
        card = re.search(r"^\t\t<li>\s*<a\b.*?</div>\s*\n\t\t</li>", markup, re.S | re.M)[0]
        cards = "".join(card.replace("910101", str(300000 + n)) for n in range(PAGE_SIZE))
        markup = re.sub(
            r'(<ul class="bid_list">).*(</ul>)', lambda m: m[1] + cards + m[2], markup, flags=re.S
        )
        _, pages = split_requests(sp, parse_index(sp, markup=markup))
        self.assertEqual([r.meta["page"] for r in pages], [2])
        self.assertEqual(walk_ends(sp), {})

    def test_the_saved_empty_list_says_it_lists_none(self) -> None:
        sp = spider("house")
        self.assertEqual(parse_index(sp, "eaukcionai_index_empty.html"), [])
        self.assertEqual(walk_ends(sp), {"empty": 1})
        self.assertEqual(sp.crawler.stats.get_value("nt/walks_none_listed"), 1)

    def test_a_list_with_lots_does_not_say_none(self) -> None:
        markup = read_fixture("eaukcionai_index_kretinga_running.html")
        self.assertFalse(spider().site_says_none(make_response(DISTRICT_URL, markup)))

    def test_a_page_that_is_not_the_empty_list_says_nothing(self) -> None:
        empty = read_fixture("eaukcionai_index_empty.html")
        card_list = re.search(
            r'<ul class="bid_list">.*?</ul>\s*(?=</form>)',
            read_fixture("eaukcionai_index_kretinga_running.html"),
            re.S,
        )[0]
        for markup in (
            "<html><body>nothing</body></html>",
            # another message in the same place
            empty.replace("Pagal nurodytus kriterijus rezultatų nerasta.", "Klaida"),
            # the message over a list that holds a card
            empty.replace("</form>", card_list + "</form>"),
        ):
            sp = spider("plot")
            parse_index(sp, markup=markup)
            self.assertIsNone(sp.crawler.stats.get_value("nt/walks_none_listed"))
        # and the first two are an empty first page, never a complete walk
        for markup in ("<html><body>nothing</body></html>",):
            sp = spider("plot")
            parse_index(sp, markup=markup)
            self.assertEqual(walk_ends(sp), {"empty": 1})

    def test_page_one_of_a_paged_list_asks_for_page_two(self) -> None:
        sp = spider()
        details, pages = split_requests(sp, parse_index(sp, "eaukcionai_index_pager_first.html"))
        self.assertEqual(len(details), 3)
        self.assertEqual([r.url for r in pages], [DISTRICT_URL.replace("page=0", "page=1")])
        self.assertEqual(pages[0].meta["page"], 2)
        self.assertEqual(walk_ends(sp), {})

    def test_the_last_page_is_the_active_one_with_a_disabled_next(self) -> None:
        sp = spider()
        details, pages = split_requests(
            sp, parse_index(sp, "eaukcionai_index_pager_last.html", page=47)
        )
        self.assertEqual(len(details), 3)
        self.assertEqual(pages, [])
        self.assertEqual(walk_ends(sp), {"ended": 1})

    def test_the_active_page_must_be_the_page_asked_for(self) -> None:
        sp = spider()
        parse_index(sp, "eaukcionai_index_pager_last.html", page=46)
        self.assertNotIn("ended", walk_ends(sp))

    def test_an_enabled_next_link_is_not_the_last_page(self) -> None:
        markup = read_fixture("eaukcionai_index_pager_last.html").replace(
            '<li class="disabled">\n\t\t\t\t\t\t<a href="#" data-page="47"',
            '<li>\n\t\t\t\t\t\t<a href="#" data-page="47"',
        )
        self.assertIn('<li>\n\t\t\t\t\t\t<a href="#" data-page="47"', markup)
        sp = spider()
        parse_index(sp, page=47, markup=markup)
        self.assertNotIn("ended", walk_ends(sp))

    def test_a_later_numbered_page_is_not_the_last_page(self) -> None:
        markup = read_fixture("eaukcionai_index_pager_last.html").replace(
            'data-page="46" class="paginationLink">', 'data-page="46" class="paginationLink">'
        )
        markup = markup.replace(
            '<li class="disabled">\n\t\t\t\t\t\t<a href="#" data-page="47"',
            '<li><a href="#" data-page="48" class="paginationLink">49</a></li>\n'
            '<li class="disabled">\n\t\t\t\t\t\t<a href="#" data-page="47"',
        )
        sp = spider()
        parse_index(sp, page=47, markup=markup)
        self.assertNotIn("ended", walk_ends(sp))

    def test_page_one_served_again_for_page_two_is_not_complete(self) -> None:
        sp = spider()
        parse_index(sp, "eaukcionai_index_pager_first.html")
        parse_index(sp, "eaukcionai_index_pager_first.html", page=2)
        self.assertEqual(walk_ends(sp), {"failed": 1})

    def test_max_pages_stops_the_walk(self) -> None:
        sp = spider(max_pages="1")
        _, pages = split_requests(sp, parse_index(sp, "eaukcionai_index_pager_first.html"))
        self.assertEqual(pages, [])
        self.assertEqual(walk_ends(sp), {"cut": 1})


class PlotLotTest(unittest.TestCase):
    """The one running lot of 2026-12-05: a 1/6 share of a plot, a bailiff's second auction."""

    def test_fields(self) -> None:
        item = plot_share()
        self.assertEqual(item["source"], "eaukcionai")
        self.assertEqual(item["source_id"], "910701")
        self.assertEqual(item["url"], PLOT_SHARE_URL)
        self.assertEqual(item["title"], "Varžytynės: Žemės sklypas 1/6 dalis, Gintarų k.")
        self.assertEqual(item["property_type"], "plot")
        self.assertEqual(item["listing_type"], "sale")
        self.assertEqual(item["price"], 323)  # the start price, "323 Eur"
        self.assertEqual(item["plot_area_ares"], 102)  # the whole plot ("102 a."), not the share
        self.assertEqual(item["cadastral_number"], "0000/0000:000")
        for field in BUILDING_FIELDS:
            self.assertIsNone(item.get(field), field)

    def test_the_auction_facts_are_kept_as_the_page_states_them(self) -> None:
        self.assertEqual(
            plot_share()["raw_data"]["auction"],
            {
                "start_price": 323,
                "ends_at": "2026-12-21 12:26:59",
                "number": "910702",
                "share": "1/6",
                "organiser_kind": "Antstolių varžytynės",
            },
        )

    def test_the_address_names_the_place_and_the_district(self) -> None:
        item = plot_share()
        self.assertEqual(item["address"], "Gintarų k., Kretingos r. sav.")
        self.assertEqual(item["city"], "")  # "Gintarų k." is the genitive, not the village's name
        self.assertEqual(item["municipality"], "Kretingos r. sav.")

    def test_photos_are_the_lots_own_full_size_urls_once_each(self) -> None:
        photos = plot_share()["photo_urls"]
        self.assertEqual(
            photos,
            [
                f"https://www.eaukcionai.lt/evap-image/image/910701/{n}/hd"
                for n in (926234, 926235, 926236)
            ],
        )

    def test_description_is_the_objects_own_text(self) -> None:
        text = plot_share()["description"]
        self.assertTrue(text.startswith("Žemės sklypo kadastro numeris"))
        self.assertIn("Kelio servitutas", text)
        self.assertIn("\n", text)

    def test_no_map_pin_is_invented(self) -> None:
        # The map on the page is an image, there is no coordinate.
        item = plot_share()
        self.assertIsNone(item.get("latitude"))
        self.assertIsNone(item.get("longitude"))

    def test_the_item_passes_the_listing_pipelines(self) -> None:
        out = run_pipelines(spider("plot"), plot_share())
        self.assertEqual(out["price"], 323.0)
        self.assertEqual(out["currency"], "EUR")
        self.assertEqual(out["plot_area_ares"], 102.0)
        self.assertEqual(out["property_type"], "plot")

    def test_a_lot_with_no_share_names_none(self) -> None:
        item = kiti_plot()
        self.assertNotIn("share", item["raw_data"]["auction"])
        self.assertEqual(item["title"], "Varžytynės: Žemės sklypas, Knygnešių g. 1D, Kretingos m.")

    def test_the_kiti_aukcionai_lot(self) -> None:
        item = kiti_plot()
        self.assertEqual(item["source_id"], "339020")
        self.assertEqual(item["price"], 22642)
        self.assertEqual(item["plot_area_ares"], 16.2)
        self.assertEqual(item["cadastral_number"], "5634/0004:1316")
        self.assertEqual(item["address"], "Knygnešių g. 1D, Kretingos m., Kretingos r. sav.")
        self.assertEqual(
            item["raw_data"]["auction"],
            {
                "start_price": 22642,
                "ends_at": "2026-10-20 14:23:01",
                "number": "338688",
                "organiser_kind": "Kiti aukcionai",
            },
        )
        # the lot's own text is "Apie objektą"; the object row's description is empty
        self.assertIn("valstybinės žemės sklypas", item["description"])

    def test_a_house_lot_page_on_the_plot_scan_is_skipped(self) -> None:
        sp, items = items_of(running(read_fixture(HOUSE)), HOUSE_URL, "plot")
        self.assertEqual(items, [])
        self.assertEqual(sp.crawler.stats.get_value("nt/details_skipped"), 1)


class HouseLotTest(unittest.TestCase):
    def test_house_fields(self) -> None:
        item = house()
        self.assertEqual(item["source_id"], "910401")
        self.assertEqual(item["title"], "Varžytynės: Gyvenamasis namas, Pavyzdžio g. 1, Abakų k.")
        self.assertEqual(item["property_type"], "house")
        self.assertEqual(item["listing_type"], "sale")
        self.assertEqual(item["price"], 6400)
        self.assertEqual(item["area_sqm"], 68.35)  # "68,35 kv. m": the comma is the decimal mark
        self.assertEqual(item["address"], "Pavyzdžio g. 1, Abakų k., Kretingos r. sav.")
        self.assertEqual(item["city"], "")  # "Abakų k.": the genitive
        self.assertEqual(len(item["photo_urls"]), 6)
        self.assertIsNone(item.get("plot_area_ares"))
        self.assertEqual(
            item["raw_data"]["auction"],
            {
                "start_price": 6400,
                "ends_at": "2026-10-28 11:59:59",
                "number": "910402",
                "organiser_kind": "Antstolių varžytynės",
            },
        )

    def test_a_house_with_a_plot_in_the_lot_takes_the_plots_area_too(self) -> None:
        item = house_and_land()
        self.assertEqual(item["property_type"], "house")
        self.assertEqual(item["price"], 157312)
        self.assertEqual(item["area_sqm"], 228.98)
        self.assertEqual(item["plot_area_ares"], 5.98)
        self.assertEqual(item["address"], "Tvenkinio g. 1, Kretingos m., Kretingos r. sav.")
        self.assertEqual(item["raw_data"]["auction"]["organiser_kind"], "Turto banko aukcionai")
        # photos of every object of the lot, each once
        self.assertEqual(len(item["photo_urls"]), len(set(item["photo_urls"])))
        self.assertTrue(
            all(
                u.startswith("https://www.eaukcionai.lt/evap-image/image/337492/")
                for u in item["photo_urls"]
            )
        )

    def test_the_house_item_passes_the_listing_pipelines(self) -> None:
        out = run_pipelines(spider("house"), house())
        self.assertEqual(out["price"], 6400.0)
        self.assertEqual(out["currency"], "EUR")
        self.assertEqual(out["area_sqm"], 68.35)
        self.assertEqual(out["property_type"], "house")

    def test_the_title_always_starts_with_the_auction_marker(self) -> None:
        for item in (plot_share(), house(), kiti_plot(), house_and_land()):
            self.assertTrue(item["title"].startswith("Varžytynės: "), item["title"])


class KindTest(unittest.TestCase):
    """What the lot's own objects say decides the scan; a name or a type never shown is an
    error, never a guess."""

    def test_the_building_and_land_lot_of_an_administrative_building_is_no_house(self) -> None:
        markup = running(read_fixture(BUILDING_AND_LAND))
        for target in ("house", "plot"):
            with self.subTest(target=target), self.assertNoLogs("eaukcionai", "WARNING"):
                sp, items = items_of(markup, BUILDING_URL, target)
                self.assertEqual(items, [])
                self.assertEqual(sp.crawler.stats.get_value("nt/details_skipped"), 1)

    def test_both_spellings_of_a_residential_house_are_houses(self) -> None:
        # "Gyvenamasis namas" is on the ad page; "Gyvenamas namas" is on one list card.
        for name in ("Gyvenamasis namas", "Gyvenamas namas"):
            with self.subTest(name=name):
                markup = with_object(running(read_fixture(HOUSE)), name=name)
                self.assertEqual(one(markup, HOUSE_URL, "house")["property_type"], "house")

    def test_known_non_house_buildings_are_skipped_without_a_word(self) -> None:
        for name in ("Administracinis pastatas", "Cechas", "Atliekų saugykla"):
            with self.subTest(name=name), self.assertNoLogs("eaukcionai", "WARNING"):
                markup = with_object(running(read_fixture(HOUSE)), name=name)
                for target in ("house", "plot"):
                    sp, items = items_of(markup, HOUSE_URL, target)
                    self.assertEqual(items, [])
                    self.assertEqual(sp.crawler.stats.get_value("nt/details_skipped"), 1)

    def test_premises_and_flats_are_skipped_without_a_word(self) -> None:
        markup = with_object(
            running(read_fixture(HOUSE)), name="Butas 3 kamb.", subtype="Patalpos/Butai"
        )
        for target in ("house", "plot"):
            with self.subTest(target=target), self.assertNoLogs("eaukcionai", "WARNING"):
                sp, items = items_of(markup, HOUSE_URL, target)
                self.assertEqual(items, [])
                self.assertEqual(sp.crawler.stats.get_value("nt/details_skipped"), 1)

    def test_a_building_name_never_shown_is_an_error_not_a_guess(self) -> None:
        markup = with_object(running(read_fixture(HOUSE)), name="Sodo namelis")
        for target in ("house", "plot"):
            with self.subTest(target=target):
                with self.assertLogs("eaukcionai", "ERROR") as logs:
                    _, items = items_of(markup, HOUSE_URL, target)
                self.assertEqual(items, [])
                self.assertIn("Sodo namelis", logs.output[0])
                self.assertIn(HOUSE_URL, logs.output[0])

    def test_a_subtype_never_shown_is_an_error_too(self) -> None:
        markup = with_object(running(read_fixture(HOUSE)), subtype="Transporto priemonės")
        for target in ("house", "plot"):
            with self.subTest(target=target):
                with self.assertLogs("eaukcionai", "ERROR") as logs:
                    _, items = items_of(markup, HOUSE_URL, target)
                self.assertEqual(items, [])
                self.assertIn("Transporto priemonės", logs.output[0])

    def test_a_page_with_no_object_is_an_error(self) -> None:
        markup = re.sub(
            r'<div class="product_desc">.*?(?=\n<script>)',
            "",
            running(read_fixture(HOUSE)),
            flags=re.S,
        )
        with self.assertLogs("eaukcionai", "ERROR"):
            _, items = items_of(markup, HOUSE_URL, "house")
        self.assertEqual(items, [])

    def test_a_lot_in_another_district_is_skipped_without_a_word(self) -> None:
        markup = running(read_fixture(HOUSE)).replace(
            "Kretingos r. sav. Abakų k.", "Klaipėdos r. sav. Abakų k."
        )
        with self.assertNoLogs("eaukcionai", "WARNING"):
            sp, items = items_of(markup, HOUSE_URL, "house")
        self.assertEqual(items, [])
        self.assertEqual(sp.crawler.stats.get_value("nt/details_skipped"), 1)


class StateTest(unittest.TestCase):
    """Only announced and running auctions: the list filter says so, and a page that shows
    another state is not read as a lot either."""

    def test_a_finished_lot_is_not_read(self) -> None:
        for label in ("Įvykusios", "Įvykęs"):
            with self.subTest(label=label), self.assertNoLogs("eaukcionai", "WARNING"):
                markup = read_fixture(HOUSE).replace(">Įvykusios<", f">{label}<")
                sp, items = items_of(markup, HOUSE_URL, "house")
                self.assertEqual(items, [])
                self.assertEqual(sp.crawler.stats.get_value("nt/details_skipped"), 1)

    def test_the_saved_running_lot_is_read(self) -> None:
        self.assertIn(">Vykstančios<", read_fixture(PLOT_SHARE))
        self.assertEqual(len(items_of(read_fixture(PLOT_SHARE), PLOT_SHARE_URL, "plot")[1]), 1)

    def test_an_announced_lot_is_read(self) -> None:
        # The site's state words: "Paskelbtos" for varžytynės, "Paskelbtas" for an aukcionas
        # (by the pattern of "Įvykusios" / "Įvykęs"); no announced lot was on the site, so
        # these two are expected, not seen.
        for label in ("Paskelbtos", "Paskelbtas"):
            with self.subTest(label=label):
                markup = read_fixture(PLOT_SHARE).replace(">Vykstančios<", f">{label}<")
                self.assertEqual(len(items_of(markup, PLOT_SHARE_URL, "plot")[1]), 1)

    def test_a_state_never_shown_is_an_error_not_a_guess(self) -> None:
        markup = read_fixture(PLOT_SHARE).replace(">Vykstančios<", ">Sustabdytos<")
        with self.assertLogs("eaukcionai", "ERROR") as logs:
            _, items = items_of(markup, PLOT_SHARE_URL, "plot")
        self.assertEqual(items, [])
        self.assertIn("Sustabdytos", logs.output[0])

    def test_a_page_with_no_state_is_an_error(self) -> None:
        markup = re.sub(
            r'<span class="label label-primary">[^<]*</span>', "", read_fixture(PLOT_SHARE)
        )
        with self.assertLogs("eaukcionai", "ERROR"):
            _, items = items_of(markup, PLOT_SHARE_URL, "plot")
        self.assertEqual(items, [])

    def test_page_without_a_lot_yields_nothing(self) -> None:
        for target in ("house", "plot"):
            response = make_response(PLOT_SHARE_URL, "<html><body>403</body></html>")
            self.assertEqual(list(spider(target).parse_detail(response)), [])


class PrivacyTest(unittest.TestCase):
    FIXTURES = (PLOT_SHARE, HOUSE, BUILDING_AND_LAND, KITI_PLOT)

    def test_the_fixtures_carry_the_redacted_contacts_so_the_test_has_teeth(self) -> None:
        for fixture in self.FIXTURES:
            markup = read_fixture(fixture)
            with self.subTest(fixture=fixture):
                self.assertIn("Agentas Pavardenis", markup)
                self.assertIn("+370 600 00000", markup)
                self.assertIn("agent@example.invalid", markup)

    def test_no_contact_data_reaches_an_item(self) -> None:
        for item in (plot_share(), house(), kiti_plot(), house_and_land()):
            blob = dumped(item)
            for value in PLACEHOLDERS:
                self.assertNotIn(value, blob)
            self.assertNotRegex(blob, r"\+\s?370|@|tel\.|mob\.|Antstolis|Savinink")
            self.assertNotIn("example.invalid", blob)

    def test_no_owner_or_executor_is_stored_for_either_scan(self) -> None:
        # The owner row and the executor's box exist on every page and are never read.
        for item in (plot_share(), house()):
            self.assertNotIn("Pavardenis", dumped(item))

    def test_the_organiser_is_kept_as_a_kind_never_a_name(self) -> None:
        kinds = {
            i["raw_data"]["auction"]["organiser_kind"]
            for i in (plot_share(), house(), kiti_plot(), house_and_land())
        }
        self.assertEqual(kinds, {"Antstolių varžytynės", "Kiti aukcionai", "Turto banko aukcionai"})


if __name__ == "__main__":
    unittest.main()
