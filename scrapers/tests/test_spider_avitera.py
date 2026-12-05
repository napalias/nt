"""Avitera spider against saved pages (no network).

    bash scripts/wt.sh scrapers python -m unittest discover -s tests -p "test_spider_avitera.py"

The fixtures are real pages, trimmed and redacted (tests/fixtures/README.md). The agency has
no Kretinga house ad on the list the fixtures were saved from, so the house tests read a real
house page of another district with its "Savivaldybė" row changed to Kretinga; the tests say so.
"""

import re
import unittest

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

from realestate_spiders.spiders.listings.avitera import PAGE_SIZE, AviteraSpider
from realestate_spiders.spiders.listings.base import ListingSpider

HOUSES_URL = "https://www.avitera.lt/lt/namai_klaipedoje"
GARDENS_URL = "https://www.avitera.lt/lt/sodai-sodybos"
PLOTS_URL = "https://www.avitera.lt/lt/sklypai-zeme/psl=1"
ADS = "https://www.avitera.lt/lt/nta/"
BUILDING_FIELDS = ("area_sqm", "rooms", "year_built", "total_floors", "building_type")
KRETINGA = "Kretingos r. sav."


def spider(target=None, **kwargs) -> AviteraSpider:
    return make_spider(AviteraSpider, **({"target": target} if target else {}), **kwargs)


def parse_index(sp, fixture, page=1, index_url=PLOTS_URL, markup=None):
    markup = markup or read_fixture(fixture)
    response = make_response(index_url, markup, index_url=index_url, page=page)
    return list(sp.parse_index(response))


def in_district(markup: str, was: str) -> str:
    """A saved ad page with its "Savivaldybė" row changed to Kretingos r. sav."""
    changed = markup.replace(f"<strong>{was}</strong>", f"<strong>{KRETINGA}</strong>")
    assert changed != markup, was
    return changed


def detail_items(fixture: str, ad: str, target: str, markup: str | None = None):
    markup = markup or read_fixture(fixture)
    return list(spider(target).parse_detail(make_response(ADS + ad, markup)))


def one(fixture: str, ad: str, target: str, markup: str | None = None):
    items = detail_items(fixture, ad, target, markup)
    assert len(items) == 1, items
    return items[0]


def plot():
    return one("avitera_detail_plot.html", "30683-sklypas-kiauleikiai-lazdynu-g", "plot")


def plot_with_features():
    return one("avitera_detail_plot_features.html", "28146-sklypas-kretinga-kastycio-g", "plot")


def plot_with_phone():
    """The Klaipeda-district plot ad, read as a Kretinga one: its description carries a
    "Daugiau informacijos tel. <number>" sentence."""
    markup = in_district(read_fixture("avitera_detail_plot_klaipedos_r.html"), "Klaipėdos r. sav.")
    return one("", "36995-sklypas-baukstininkai", "plot", markup)


def house():
    """A real house page of the Silute district (Katyciai), read as a Kretinga one."""
    markup = in_district(read_fixture("avitera_detail_house.html"), "Šilutės r. sav.")
    return one("", "34305-namas", "house", markup)


def new_house():
    """A real new-build house page of the Klaipeda district, read as a Kretinga one."""
    markup = in_district(read_fixture("avitera_detail_house_klaipedos_r.html"), "Klaipėdos r. sav.")
    return one("", "36937-namas-mazuriskiai-sv-valentino-g", "house", markup)


def full_page_without_pager() -> str:
    """A page of PAGE_SIZE cards and no pager: what a redesign that dropped the pager would
    look like on a long list."""
    markup = read_fixture("avitera_index_plots_p1.html")
    card = re.search(
        r'<div class="div_btn2_container" id="container_30683">.*?</span>\s*</div>', markup, re.S
    )[0]
    cards = "".join(
        card.replace("30683", str(40000 + n)).replace("-kiauleikiai-", f"-x{n}-")
        for n in range(PAGE_SIZE)
    )
    markup = re.sub(r'<div class="psltbldvi1">.*?</div></div>', "", markup, flags=re.S)
    return re.sub(
        r'(<div class="div_table1rink2">).*?(\n</div>)',
        lambda m: m[1] + cards + m[2],
        markup,
        count=1,
        flags=re.S,
    )


class StartTest(unittest.TestCase):
    def test_uses_the_shared_base(self) -> None:
        self.assertTrue(issubclass(AviteraSpider, ListingSpider))

    def test_the_house_scan_walks_the_two_house_lists(self) -> None:
        sp = spider("house")
        self.assertEqual(sp.target, "house")
        self.assertEqual([r.url for r in collect_start(sp)], [HOUSES_URL, GARDENS_URL])
        self.assertEqual(spider().target, "house")
        self.assertEqual(spider().region, "kretinga")

    def test_the_plot_scan_walks_the_plot_list(self) -> None:
        sp = spider("plot")
        self.assertEqual(sp.target, "plot")
        self.assertEqual([r.url for r in collect_start(sp)], [PLOTS_URL])
        self.assertEqual(spider(max_pages="1").max_pages, 1)

    def test_the_registry_has_the_same_start_urls(self) -> None:
        source = get_source("avitera")
        self.assertEqual(source.target("house").start_urls, (HOUSES_URL, GARDENS_URL))
        self.assertEqual(source.target("plot").start_urls, (PLOTS_URL,))

    def test_the_pager_is_a_path_part_not_a_query(self) -> None:
        # `psl=N` is the last path segment ("/lt/sklypai-zeme/psl=2"); page 1 is the start URL
        # as registered, whether it carries `psl=1` or no pager part at all.
        sp = spider()
        self.assertEqual(sp.page_url(PLOTS_URL, 1), PLOTS_URL)
        self.assertEqual(sp.page_url(PLOTS_URL, 2), "https://www.avitera.lt/lt/sklypai-zeme/psl=2")
        self.assertEqual(
            sp.page_url(PLOTS_URL, 11), "https://www.avitera.lt/lt/sklypai-zeme/psl=11"
        )
        self.assertEqual(sp.page_url(HOUSES_URL, 1), HOUSES_URL)
        self.assertEqual(sp.page_url(HOUSES_URL, 2), HOUSES_URL + "/psl=2")

    def test_no_browser_is_started(self) -> None:
        handlers = AviteraSpider.custom_settings["DOWNLOAD_HANDLERS"]
        for scheme in ("http", "https"):
            self.assertNotIn("playwright", handlers[scheme].lower())

    def test_polite_settings(self) -> None:
        self.assertGreaterEqual(AviteraSpider.custom_settings["DOWNLOAD_DELAY"], 3)
        self.assertEqual(AviteraSpider.custom_settings["CONCURRENT_REQUESTS_PER_DOMAIN"], 1)


class IndexTest(unittest.TestCase):
    def test_every_card_gets_one_detail_request(self) -> None:
        # The card names no district (only a street and the first words of the text), so every
        # card is opened and the ad page's own "Savivaldybė" row decides.
        sp = spider("plot")
        details, _ = split_requests(sp, parse_index(sp, "avitera_index_plots_p1.html"))
        self.assertEqual(
            [r.url.removeprefix(ADS) for r in details],
            [
                "36995-sklypas-baukstininkai",
                "30683-sklypas-kiauleikiai-lazdynu-g",
                "28146-sklypas-kretinga-kastycio-g",
                "30351-sklypas-saipiai",
                "35330-sklypas",
            ],
        )
        self.assertEqual(sp.crawler.stats.get_value("nt/links_seen"), 5)
        self.assertFalse(sp.crawler.stats.get_value("nt/links_skipped"))

    def test_page_one_of_a_paged_list_asks_for_page_two(self) -> None:
        sp = spider("plot")
        _, pages = split_requests(sp, parse_index(sp, "avitera_index_plots_p1.html"))
        self.assertEqual([r.url for r in pages], ["https://www.avitera.lt/lt/sklypai-zeme/psl=2"])
        self.assertEqual(pages[0].meta["page"], 2)
        self.assertEqual(pages[0].meta["index_url"], PLOTS_URL)
        self.assertEqual(walk_ends(sp), {})

    def test_the_last_page_is_the_active_one_with_no_later_page(self) -> None:
        sp = spider("plot")
        requests = parse_index(sp, "avitera_index_plots_p2.html", page=2)
        details, pages = split_requests(sp, requests)
        self.assertEqual(len(details), 3)
        self.assertEqual(pages, [])
        self.assertEqual(walk_ends(sp), {"ended": 1})

    def test_the_active_page_must_be_the_page_asked_for(self) -> None:
        # Page 2 of the pager served for a request for page 1 says nothing about the end.
        sp = spider("plot")
        parse_index(sp, "avitera_index_plots_p2.html", page=1)
        self.assertNotIn("ended", walk_ends(sp))

    def test_page_one_served_again_for_page_two_is_not_complete(self) -> None:
        sp = spider("plot")
        parse_index(sp, "avitera_index_plots_p1.html")
        parse_index(sp, "avitera_index_plots_p1.html", page=2)
        self.assertEqual(walk_ends(sp), {"failed": 1})

    def test_a_short_list_without_a_pager_is_one_page_and_the_walk_ends(self) -> None:
        # The site draws no pager for one page: the houses list (7 cards) has none.
        sp = spider("house")
        index_url = HOUSES_URL
        details, pages = split_requests(
            sp, parse_index(sp, "avitera_index_houses.html", index_url=index_url)
        )
        self.assertEqual(len(details), 7)
        self.assertEqual(pages, [])
        self.assertEqual(walk_ends(sp), {"ended": 1})

    def test_a_full_page_without_a_pager_is_not_the_last(self) -> None:
        # A redesign that drops the pager must not read as "one page": the walk goes on.
        sp = spider("plot")
        _, pages = split_requests(sp, parse_index(sp, "", markup=full_page_without_pager()))
        self.assertEqual([r.meta["page"] for r in pages], [2])
        self.assertEqual(walk_ends(sp), {})

    def test_a_list_with_no_cards_ends_cleanly(self) -> None:
        for markup in (
            "<html><body>nothing</body></html>",
            '<html><body><div class="div_table1rink2"></div></body></html>',
        ):
            sp = spider("plot")
            self.assertEqual(parse_index(sp, "", markup=markup), [])
            # No cards on the first page is never the site's word that the list ended.
            self.assertEqual(walk_ends(sp), {"empty": 1})
            self.assertIsNone(sp.crawler.stats.get_value("nt/walks_none_listed"))

    def test_the_saved_empty_list_says_it_lists_none(self) -> None:
        # "Objektų nerasta" (objects not found): the gardens and homesteads list on 2026-12-05.
        sp = spider("house")
        self.assertEqual(parse_index(sp, "avitera_index_empty.html", index_url=GARDENS_URL), [])
        self.assertEqual(walk_ends(sp), {"empty": 1})
        self.assertEqual(sp.crawler.stats.get_value("nt/walks_none_listed"), 1)

    def test_a_list_with_ads_does_not_say_none(self) -> None:
        markup = read_fixture("avitera_index_houses.html")
        self.assertFalse(spider().site_says_none(make_response(HOUSES_URL, markup)))

    def test_a_page_that_is_not_the_empty_list_says_nothing(self) -> None:
        empty = read_fixture("avitera_index_empty.html")
        for markup in (
            "<html><body>nothing</body></html>",
            empty.replace("Objektų nerasta", "Klaida"),
            # the words beside a card are not the site saying the list is empty
            empty.replace(
                "</p>",
                '</p><div class="div_btn2_container"><a class="div_btn2" '
                'href="/lt/nta/1-x"></a></div>',
            ),
        ):
            with self.subTest(markup=markup[-120:]):
                sp = spider("house")
                parse_index(sp, "", markup=markup, index_url=GARDENS_URL)
                self.assertIsNone(sp.crawler.stats.get_value("nt/walks_none_listed"))

    def test_max_pages_stops_the_walk(self) -> None:
        sp = spider("plot", max_pages="1")
        _, pages = split_requests(sp, parse_index(sp, "avitera_index_plots_p1.html"))
        self.assertEqual(pages, [])
        self.assertEqual(walk_ends(sp), {"cut": 1})


def as_kind(kind: str | None, fixture: str) -> str:
    """A saved ad page under another kind heading (its `h3`), or with none."""
    markup = read_fixture(fixture)
    heading = re.search(r"<h3>[^<]+</h3>", markup)
    assert heading, fixture
    return markup.replace(heading[0], f"<h3>{kind}</h3>" if kind else "")


class DistrictTest(unittest.TestCase):
    """The list has no district filter a start URL can carry, and a card names none: the ad
    page's own "Savivaldybė" row is the only evidence, so the scans open every card."""

    def test_a_kretinga_ad_becomes_an_item(self) -> None:
        self.assertEqual(plot()["municipality"], KRETINGA)

    def test_an_ad_of_another_district_is_skipped_without_a_word(self) -> None:
        cases = (
            ("avitera_detail_plot_klaipedos_r.html", "36995-sklypas-baukstininkai", "plot"),
            ("avitera_detail_house.html", "34305-namas", "house"),  # Silutes r. sav.
            ("avitera_detail_house_klaipedos_r.html", "36937-namas", "house"),
        )
        for fixture, ad, target in cases:
            with self.subTest(ad=ad), self.assertNoLogs("avitera", "WARNING"):
                sp = spider(target)
                response = make_response(ADS + ad, read_fixture(fixture))
                self.assertEqual(list(sp.parse_detail(response)), [])
                self.assertEqual(sp.crawler.stats.get_value("nt/details_skipped"), 1)

    def test_the_district_decides_before_the_kind(self) -> None:
        # A kind never seen in another district is no error: only Kretinga ads are judged.
        markup = as_kind("Butas pardavimui", "avitera_detail_plot_klaipedos_r.html")
        with self.assertNoLogs("avitera", "ERROR"):
            self.assertEqual(
                list(spider("plot").parse_detail(make_response(ADS + "1-butas", markup))), []
            )

    def test_an_ad_page_without_a_district_is_an_error_not_a_guess(self) -> None:
        # Text that says "Kretingos r." is not the site's own district row.
        markup = read_fixture("avitera_detail_plot.html").replace("Savivaldybė:", "Savivaldybe:")
        with self.assertLogs("avitera", "ERROR") as logs:
            items = list(spider("plot").parse_detail(make_response(ADS + "30683-x", markup)))
        self.assertEqual(items, [])
        self.assertIn(ADS + "30683-x", logs.output[0])

    def test_the_district_must_be_exactly_kretingos_r_sav(self) -> None:
        # "Kretingos r. sav." is the scan area's name; Klaipeda's "Kretingale" is not Kretinga.
        for district in ("Klaipėdos r. sav.", "Palangos m. sav.", "Kretingalė", ""):
            with self.subTest(district=district):
                markup = read_fixture("avitera_detail_plot.html").replace(
                    f"<strong>{KRETINGA}</strong>", f"<strong>{district}</strong>"
                )
                self.assertEqual(
                    list(spider("plot").parse_detail(make_response(ADS + "30683-x", markup))), []
                )


class KindTest(unittest.TestCase):
    """The ad page's own heading ("Sklypas pardavimui", "Namas pardavimui") says what the
    object is. Only the two headings read on real pages are known."""

    def read_as(self, kind, target, fixture="avitera_detail_plot.html"):
        markup = as_kind(kind, fixture)
        sp = spider(target)
        return sp, list(sp.parse_detail(make_response(ADS + "30683-x", markup)))

    def test_the_headings_read_on_real_pages_are_taken_by_their_scan(self) -> None:
        _, items = self.read_as("Sklypas pardavimui", "plot")
        self.assertEqual([i["property_type"] for i in items], ["plot"])
        _, items = self.read_as("Namas pardavimui", "house")
        self.assertEqual([i["property_type"] for i in items], ["house"])

    def test_a_scan_skips_the_other_scans_kind_without_a_word(self) -> None:
        for kind, target in (("Sklypas pardavimui", "house"), ("Namas pardavimui", "plot")):
            with self.subTest(kind=kind), self.assertNoLogs("avitera", "WARNING"):
                sp, items = self.read_as(kind, target)
                self.assertEqual(items, [])
                self.assertEqual(sp.crawler.stats.get_value("nt/details_skipped"), 1)

    def test_a_kind_the_spider_was_never_shown_is_an_error_not_a_guess(self) -> None:
        # An error makes the run partial on /scans, so a person adds the kind.
        for target in ("house", "plot"):
            for kind in ("Sodyba pardavimui", "Butas pardavimui", "Namas nuomai", "Sklypas"):
                with self.subTest(target=target, kind=kind):
                    with self.assertLogs("avitera", "ERROR") as logs:
                        _, items = self.read_as(kind, target)
                    self.assertEqual(items, [])
                    self.assertIn(kind, logs.output[0])
                    self.assertIn(ADS + "30683-x", logs.output[0])

    def test_an_ad_page_that_names_no_kind_is_an_error_too(self) -> None:
        for target in ("house", "plot"):
            with self.subTest(target=target), self.assertLogs("avitera", "ERROR"):
                _, items = self.read_as(None, target)
                self.assertEqual(items, [])

    def test_page_without_a_listing_yields_nothing(self) -> None:
        for target in ("house", "plot"):
            response = make_response(ADS + "1", "<html><body>403</body></html>")
            with self.assertLogs("avitera", "WARNING"):
                self.assertEqual(list(spider(target).parse_detail(response)), [])
        # An index page is not an ad either.
        index = read_fixture("avitera_index_houses.html")
        with self.assertLogs("avitera", "WARNING"):
            self.assertEqual(
                list(spider("house").parse_detail(make_response(ADS + "1", index))), []
            )


class PlotTest(unittest.TestCase):
    def test_plot_fields(self) -> None:
        item = plot()
        self.assertEqual(item["source"], "avitera")
        self.assertEqual(item["source_id"], "30683")
        self.assertEqual(item["url"], ADS + "30683-sklypas-kiauleikiai-lazdynu-g")
        self.assertEqual(item["title"], "Sklypas, Lazdynų g., Kiauleikiai")
        self.assertEqual(item["property_type"], "plot")
        self.assertEqual(item["listing_type"], "sale")
        self.assertEqual(item["price"], 120000)  # "120000 €", the €/a. figure beside it ignored
        self.assertEqual(item["plot_area_ares"], 88.56)  # "88.56 a."
        self.assertEqual(item["raw_data"]["land_purpose"], "Kita")
        self.assertNotIn("utilities", item["raw_data"])  # "Komunikacijos: Nėra" is not a list
        self.assertEqual(item["raw_data"]["facts"]["Komunikacijos"], "Nėra")
        for field in BUILDING_FIELDS:
            self.assertIsNone(item.get(field), field)

    def test_plot_address_names_the_place_and_the_district(self) -> None:
        item = plot()
        self.assertEqual(item["address"], "Lazdynų g., Kiauleikiai, Kretingos r. sav.")
        self.assertEqual(item["city"], "Kiauleikiai")
        self.assertEqual(item["municipality"], KRETINGA)

    def test_a_town_plot(self) -> None:
        item = plot_with_features()
        self.assertEqual(item["source_id"], "28146")
        self.assertEqual(item["title"], "Sklypas, Kastyčio g., Kretinga")
        self.assertEqual(item["price"], 11640)
        self.assertEqual(item["plot_area_ares"], 9.7)  # "9.7 a."
        self.assertEqual(item["raw_data"]["land_purpose"], "Namo statybai")
        self.assertEqual(item["address"], "Kastyčio g., Kretinga, Kretingos r. sav.")
        self.assertEqual(item["city"], "Kretinga")

    def test_an_address_without_a_street(self) -> None:
        markup = in_district(
            read_fixture("avitera_detail_plot_klaipedos_r.html"), "Klaipėdos r. sav."
        )
        item = one("", "36995-sklypas-baukstininkai", "plot", markup)
        self.assertEqual(item["address"], "Baukštininkai, Kretingos r. sav.")
        self.assertEqual(item["title"], "Sklypas, Baukštininkai")
        self.assertEqual(item["plot_area_ares"], 612)

    def test_the_description_is_the_listings_own_text(self) -> None:
        text = plot()["description"]
        self.assertTrue(text.startswith("Kretingos r., Vydmantai, Kiauleikių k. Lazdynų"))
        self.assertIn("Sklypo užstatymo intensivumas", text)
        self.assertIn("\n", text)  # the <br> breaks are line breaks

    def test_the_short_line_above_the_description_is_kept(self) -> None:
        # The ad's own one-line feature note sits in a table of its own, before the text.
        text = plot_with_features()["description"]
        self.assertTrue(text.startswith("Geras privažiavimas, yra elektra"))
        self.assertIn("GERAS PASIULYMAS Kretingoje", text)

    def test_photos_are_the_ads_own_unique_absolute_urls(self) -> None:
        photos = plot()["photo_urls"]
        self.assertEqual(len(photos), 9)
        self.assertEqual(len(set(photos)), 9)
        self.assertTrue(
            all(u.startswith("https://www.avitera.lt/images_mod/sklypai/") for u in photos)
        )
        self.assertFalse(any(" " in u or u.endswith("_2.jpg") for u in photos))  # full size

    def test_the_item_passes_the_listing_pipelines(self) -> None:
        out = run_pipelines(spider("plot"), plot())
        self.assertEqual(out["price"], 120000.0)
        self.assertEqual(out["currency"], "EUR")
        self.assertEqual(out["plot_area_ares"], 88.56)
        self.assertEqual(out["property_type"], "plot")
        for value in PLACEHOLDERS:
            self.assertNotIn(value, dumped(out))

    def test_no_sold_or_reserved_mark_is_read(self) -> None:
        # No badge was seen on any saved list or ad page, so none is invented.
        self.assertNotIn("_status_marks", plot())

    def test_a_house_page_on_the_plot_scan_is_skipped(self) -> None:
        markup = in_district(read_fixture("avitera_detail_house.html"), "Šilutės r. sav.")
        self.assertEqual(detail_items("", "34305-namas", "plot", markup), [])


class HouseTest(unittest.TestCase):
    def test_house_fields(self) -> None:
        item = house()
        self.assertEqual(item["source"], "avitera")
        self.assertEqual(item["source_id"], "34305")
        self.assertEqual(item["url"], ADS + "34305-namas")
        self.assertEqual(item["title"], "Namas, Katyčiai")
        self.assertEqual(item["property_type"], "house")
        self.assertEqual(item["listing_type"], "sale")
        self.assertEqual(item["price"], 40000)
        self.assertEqual(item["area_sqm"], 92)  # "Plotas: 92 m²"
        self.assertEqual(item["plot_area_ares"], 40)  # "Sklypo plotas: 40 a."
        self.assertEqual(item["rooms"], 5)
        self.assertEqual(item["total_floors"], 2)  # the "Aukštų" row has no colon
        self.assertEqual(item["building_type"], "log")
        self.assertEqual(item["heating_type"], "Kietu kuru")
        self.assertIsNone(item.get("year_built"))  # the page has no year row
        self.assertEqual(item["address"], "Katyčiai, Kretingos r. sav.")
        self.assertEqual(item["city"], "Katyčiai")

    def test_a_new_house_has_its_year_and_condition(self) -> None:
        item = new_house()
        self.assertEqual(item["source_id"], "36937")
        self.assertEqual(item["price"], 199000)
        self.assertEqual(item["year_built"], 2026)  # "Pastatymo metai"
        self.assertEqual(item["building_type"], "brick")
        self.assertEqual(item["heating_type"], "Dujinis")
        self.assertEqual(item["raw_data"]["condition"], "Dalinė apdaila")
        self.assertEqual(item["rooms"], 4)
        self.assertEqual(item["total_floors"], 1)
        self.assertTrue(item["description"].startswith("Nauja statyba\n"))

    def test_house_photos(self) -> None:
        photos = house()["photo_urls"]
        self.assertEqual(len(photos), 15)
        self.assertEqual(len(set(photos)), 15)
        self.assertTrue(
            all(u.startswith("https://www.avitera.lt/images_mod/namai/") for u in photos)
        )

    def test_the_item_passes_the_listing_pipelines(self) -> None:
        out = run_pipelines(spider("house"), house())
        self.assertEqual(out["price"], 40000.0)
        self.assertEqual(out["area_sqm"], 92.0)
        self.assertEqual(out["property_type"], "house")

    def test_a_plot_page_on_the_house_scan_is_skipped(self) -> None:
        self.assertEqual(detail_items("avitera_detail_plot.html", "30683-x", "house"), [])


class ContactTest(unittest.TestCase):
    def test_no_contact_data_reaches_the_item(self) -> None:
        for fixture in (
            "avitera_detail_plot.html",
            "avitera_detail_plot_features.html",
            "avitera_detail_plot_klaipedos_r.html",
            "avitera_detail_house.html",
            "avitera_detail_house_klaipedos_r.html",
        ):
            # The fixture really carries the redacted broker table, so this test has teeth.
            self.assertIn("Agentas Pavardenis", read_fixture(fixture))
            self.assertIn("+370 600 00000", read_fixture(fixture))
        for item in (plot(), plot_with_features(), plot_with_phone(), house(), new_house()):
            blob = dumped(item)
            for value in PLACEHOLDERS:
                self.assertNotIn(value, blob)
            self.assertNotRegex(blob, r"\+370|@|tel[.:]|mailto")

    def test_a_contact_sentence_in_the_description_is_cut(self) -> None:
        # "... Daugiau informacijos tel.+370 600 00000" ends the real description of this ad.
        self.assertIn("tel.+370 600 00000", read_fixture("avitera_detail_plot_klaipedos_r.html"))
        text = plot_with_phone()["description"]
        self.assertIn("Bendras sklypų plotas 6.12 ha", text)
        self.assertNotIn("370", text)
        self.assertNotIn("tel", text.lower())


if __name__ == "__main__":
    unittest.main()
