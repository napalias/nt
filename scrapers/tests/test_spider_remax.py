"""RE/MAX Lithuania (remax.lt) spider against saved pages (no network).

    bash scripts/wt.sh scrapers python -m unittest discover -s tests -p "test_spider_remax.py"

The fixtures are real pages, trimmed and redacted (tests/fixtures/README.md).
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

from realestate_spiders.spiders.listings.base import ListingSpider
from realestate_spiders.spiders.listings.remax import RemaxSpider

HOUSES = "https://remax.lt/paieska?type=house-sell&region=16"
PLOTS = "https://remax.lt/paieska?type=land-sell&region=16"
ALL_HOUSES = "https://remax.lt/paieska?type=house-sell"
HOUSE_AD = (
    "https://remax.lt/namai-pardavimui/parduodamas-namas-kretingos-g-jokubavas-96-kv-m-ploto-91004"
)
HOUSE_NO_TEXT_AD = (
    "https://remax.lt/namai-pardavimui/parduodamas-namas-drumulio-g-drumulis-307-kv-m-ploto-85776"
)
PAKRUOJO_AD = (
    "https://remax.lt/namai-pardavimui/parduodama-sodyba-pakruojo-rajone-megucioniu-kaime-104809"
)
PLOT_AD = "https://remax.lt/sklypai/parduodamas-sklypas-11-03-a-ploto-88936"
PLOT_NO_STREET_AD = "https://remax.lt/sklypai/parduodamas-sklypas-zelviai-100-a-ploto-85891"
BUILDING_FIELDS = ("area_sqm", "rooms", "year_built", "total_floors", "building_type")


def spider(target=None, **kwargs) -> RemaxSpider:
    return make_spider(RemaxSpider, **({"target": target} if target else {}), **kwargs)


def parse_index(
    sp, fixture="remax_index_house_kretinga.html", page=1, index_url=HOUSES, markup=None
):
    markup = markup or read_fixture(fixture)
    response = make_response(index_url, markup, index_url=index_url, page=page)
    return list(sp.parse_index(response))


def detail_item(fixture: str, url: str, target: str):
    items = list(spider(target).parse_detail(make_response(url, read_fixture(fixture))))
    assert len(items) == 1, items
    return items[0]


def house():
    return detail_item("remax_detail_house.html", HOUSE_AD, "house")


def house_no_text():
    return detail_item("remax_detail_house_no_text.html", HOUSE_NO_TEXT_AD, "house")


def plot():
    return detail_item("remax_detail_plot.html", PLOT_AD, "plot")


def plot_no_street():
    return detail_item("remax_detail_plot_no_street.html", PLOT_NO_STREET_AD, "plot")


class StartTest(unittest.TestCase):
    def test_uses_the_shared_base(self) -> None:
        self.assertTrue(issubclass(RemaxSpider, ListingSpider))

    def test_each_scan_walks_its_own_district_list(self) -> None:
        source = get_source("remax")
        self.assertEqual([r.url for r in collect_start(spider("house"))], [HOUSES])
        self.assertEqual([r.url for r in collect_start(spider("plot"))], [PLOTS])
        self.assertEqual(source.target("house").start_urls, (HOUSES,))
        self.assertEqual(source.target("plot").start_urls, (PLOTS,))
        self.assertEqual(spider().target, "house")
        self.assertEqual(spider().region, "kretinga")
        self.assertEqual(spider(max_pages="1").max_pages, 1)

    def test_pages_are_added_as_page_param(self) -> None:
        sp = spider()
        self.assertEqual(sp.page_url(HOUSES, 1), HOUSES)
        self.assertEqual(sp.page_url(HOUSES, 2), HOUSES + "&page=2")

    def test_the_registry_entry_is_plain_polite_and_has_headroom(self) -> None:
        source = get_source("remax")
        self.assertEqual(source.fetch_mode.value, "plain")
        self.assertGreaterEqual(source.delay_s, 3)
        # the district lists are one page each on 2026-12-05 (12 cards a page)
        self.assertGreaterEqual(int(source.spider_args["max_pages"]), 3)

    def test_no_browser_is_started(self) -> None:
        handlers = RemaxSpider.custom_settings["DOWNLOAD_HANDLERS"]
        for scheme in ("http", "https"):
            self.assertNotIn("playwright", handlers[scheme].lower())

    def test_polite_settings(self) -> None:
        self.assertGreaterEqual(RemaxSpider.custom_settings["DOWNLOAD_DELAY"], 3)
        self.assertEqual(RemaxSpider.custom_settings["CONCURRENT_REQUESTS_PER_DOMAIN"], 1)


class IndexTest(unittest.TestCase):
    def test_every_card_gets_one_detail_request_without_the_map_fragment(self) -> None:
        sp = spider()
        details, pages = split_requests(sp, parse_index(sp))
        self.assertEqual([r.url for r in details], [HOUSE_AD, HOUSE_NO_TEXT_AD])
        self.assertEqual(pages, [])
        self.assertEqual(sp.crawler.stats.get_value("nt/links_seen"), 2)

    def test_a_card_that_is_not_on_the_sale_path_is_seen_and_not_followed(self) -> None:
        # a rental house that the type filter let through: its link path is not the sale path
        rental = "/namai-nuomai/nuomojamas-namas-kretingos-g-jokubavas-96-kv-m-ploto-91004"
        markup = read_fixture("remax_index_house_kretinga.html").replace(
            "/namai-pardavimui/parduodamas-namas-kretingos-g-jokubavas-96-kv-m-ploto-91004",
            rental,
        )
        self.assertIn(rental, markup)
        sp = spider()
        # A path that is no sale path of this spider is not expected on a sale list: logged.
        with self.assertLogs("remax", "WARNING") as logs:
            details, _ = split_requests(sp, parse_index(sp, markup=markup))
        self.assertTrue(any(rental in m for m in logs.output))
        self.assertEqual([r.url for r in details], [HOUSE_NO_TEXT_AD])
        stats = sp.crawler.stats
        self.assertEqual(stats.get_value("nt/links_seen"), 2)
        self.assertEqual(stats.get_value("nt/links_skipped"), 1)

    def test_the_plot_scan_follows_only_the_plot_path(self) -> None:
        markup = read_fixture("remax_index_land_kretinga.html").replace(
            "/sklypai/parduodamas-sklypas-jokubavas-3-a-ploto-90440",
            "/sklypu-nuoma/nuomojamas-sklypas-jokubavas-3-a-ploto-90440",
        )
        sp = spider("plot")
        with self.assertLogs("remax", "WARNING") as logs:
            details, _ = split_requests(sp, parse_index(sp, index_url=PLOTS, markup=markup))
        self.assertTrue(any("/sklypu-nuoma/" in m for m in logs.output))
        self.assertEqual(len(details), 5)
        self.assertTrue(all(r.url.startswith("https://remax.lt/sklypai/") for r in details))
        self.assertEqual(sp.crawler.stats.get_value("nt/links_skipped"), 1)

    def test_house_cards_on_the_plot_scan_are_seen_and_not_followed(self) -> None:
        sp = spider("plot")
        # A house card is on a sale path the spider knows: not followed here, and not logged.
        with self.assertNoLogs("remax", "WARNING"):
            details, _ = split_requests(
                sp, parse_index(sp, "remax_index_house_kretinga.html", index_url=PLOTS)
            )
        self.assertEqual(details, [])
        self.assertEqual(sp.crawler.stats.get_value("nt/links_skipped"), 2)

    def test_a_list_with_no_pager_ends_when_its_own_count_is_reached(self) -> None:
        # "Paieškos rezultatai: 2" over two cards, no pager (as the district lists are)
        sp = spider()
        parse_index(sp)
        self.assertEqual(walk_ends(sp), {"ended": 1})

    def test_the_plot_list_ends_by_its_count_too(self) -> None:
        sp = spider("plot")
        details, pages = split_requests(
            sp, parse_index(sp, "remax_index_land_kretinga.html", index_url=PLOTS)
        )
        self.assertEqual(len(details), 6)
        self.assertTrue(all(r.url.startswith("https://remax.lt/sklypai/") for r in details))
        self.assertEqual(pages, [])
        self.assertEqual(walk_ends(sp), {"ended": 1})

    def test_a_count_not_yet_reached_is_not_the_last_page(self) -> None:
        markup = read_fixture("remax_index_house_kretinga.html").replace(
            "<strong>2</strong>", "<strong>3</strong>"
        )
        sp = spider()
        details, pages = split_requests(sp, parse_index(sp, markup=markup))
        self.assertEqual(walk_ends(sp), {})
        self.assertEqual([r.url for r in pages], [HOUSES + "&page=2"])

    def test_a_list_with_no_count_and_no_pager_says_nothing(self) -> None:
        markup = re.sub(
            r'<span class="fl search-results-label">.*?</span>',
            "",
            read_fixture("remax_index_house_kretinga.html"),
            flags=re.S,
        )
        sp = spider()
        parse_index(sp, markup=markup)
        self.assertEqual(walk_ends(sp), {})

    def test_page_one_of_a_pager_is_not_the_last(self) -> None:
        sp = spider()
        details, pages = split_requests(
            sp, parse_index(sp, "remax_index_house_all_p1.html", index_url=ALL_HOUSES)
        )
        self.assertEqual(len(details), 3)
        self.assertEqual([r.url for r in pages], [ALL_HOUSES + "&page=2"])
        self.assertEqual(walk_ends(sp), {})

    def test_the_last_page_is_the_one_the_pager_marks_with_no_next_link(self) -> None:
        # 99 results, 12 a page: page 9 holds 3; the pager has "current 9" and no ">" or ">>"
        sp = spider()
        details, pages = split_requests(
            sp, parse_index(sp, "remax_index_house_all_p9.html", page=9, index_url=ALL_HOUSES)
        )
        self.assertEqual(len(details), 3)
        self.assertEqual(pages, [])
        self.assertEqual(walk_ends(sp), {"ended": 1})

    def test_the_last_pages_pager_for_another_page_does_not_end_the_walk(self) -> None:
        # the page asked for is 4; the page served says it is page 9 (a later page served early)
        sp = spider()
        parse_index(sp, "remax_index_house_all_p9.html", page=4, index_url=ALL_HOUSES)
        self.assertEqual(walk_ends(sp), {})

    def test_a_pager_that_still_offers_a_next_page_is_not_the_last(self) -> None:
        markup = read_fixture("remax_index_house_all_p9.html").replace(
            '<span class="current">9</span>',
            '<span class="current">9</span>'
            '<span class="next"><a rel="next" href="/x">&gt;</a></span>',
        )
        sp = spider(max_pages="0")  # no cap, so only the page's own word can end the walk
        parse_index(sp, page=9, index_url=ALL_HOUSES, markup=markup)
        self.assertEqual(walk_ends(sp), {})

    def test_page_one_served_again_for_page_two_is_not_complete(self) -> None:
        sp = spider()
        parse_index(sp, "remax_index_house_all_p1.html", index_url=ALL_HOUSES)
        parse_index(sp, "remax_index_house_all_p1.html", page=2, index_url=ALL_HOUSES)
        self.assertEqual(walk_ends(sp), {"failed": 1})

    def test_the_empty_list_has_the_sites_own_words_and_ends_empty_never_complete(self) -> None:
        # "Paieškos rezultatai: 0" and "Skelbimų pagal Jūsų paieškos kriterijus neradome"
        sp = spider("plot")
        markup = read_fixture("remax_index_land_empty.html")
        response = make_response(PLOTS, markup, index_url=PLOTS, page=1)
        self.assertTrue(sp.site_says_none(response))
        self.assertEqual(list(sp.parse_index(response)), [])
        self.assertEqual(walk_ends(sp), {"empty": 1})
        self.assertEqual(sp.crawler.stats.get_value("nt/walks_none_listed"), 1)

    def test_a_page_the_spider_cannot_read_is_empty_but_does_not_claim_none(self) -> None:
        for markup in ("<html><body>nothing</body></html>", ""):
            sp = spider()
            response = make_response(HOUSES, markup or "<html></html>", index_url=HOUSES, page=1)
            self.assertFalse(sp.site_says_none(response))
            self.assertEqual(list(sp.parse_index(response)), [])
            self.assertEqual(walk_ends(sp), {"empty": 1})
            self.assertIsNone(sp.crawler.stats.get_value("nt/walks_none_listed"))

    def test_a_list_with_cards_is_never_none_even_with_a_zero_count(self) -> None:
        markup = read_fixture("remax_index_house_kretinga.html").replace(
            "<strong>2</strong>", "<strong>0</strong>"
        )
        response = make_response(HOUSES, markup, index_url=HOUSES, page=1)
        self.assertFalse(spider().site_says_none(response))

    def test_max_pages_stops_the_walk(self) -> None:
        sp = spider(max_pages="1")
        _, pages = split_requests(
            sp, parse_index(sp, "remax_index_house_all_p1.html", index_url=ALL_HOUSES)
        )
        self.assertEqual(pages, [])
        self.assertEqual(walk_ends(sp), {"cut": 1})


def with_kind(kind: str, fixture: str = "remax_detail_house.html") -> str:
    markup = read_fixture(fixture)
    found = re.search(r'(<div class="object-type-location">)\s*\w+', markup)
    assert found, fixture
    return markup.replace(found[0], f"{found[1]}{kind}")


def read_as(kind: str, target: str, fixture: str = "remax_detail_house.html"):
    sp = spider(target)
    return sp, list(sp.parse_detail(make_response(HOUSE_AD, with_kind(kind, fixture))))


class KindTest(unittest.TestCase):
    def test_the_house_scan_takes_namas(self) -> None:
        _, items = read_as("Namas", "house")
        self.assertEqual([i["property_type"] for i in items], ["house"])

    def test_the_plot_scan_takes_sklypai(self) -> None:
        _, items = read_as("Sklypai", "plot", "remax_detail_plot.html")
        self.assertEqual([i["property_type"] for i in items], ["plot"])

    def test_a_known_kind_on_the_other_scan_is_skipped_and_counted_once(self) -> None:
        for kind, target, fixture in (
            ("Sklypai", "house", "remax_detail_house.html"),
            ("Namas", "plot", "remax_detail_plot.html"),
        ):
            with self.subTest(kind=kind, target=target), self.assertNoLogs("remax", "WARNING"):
                sp, items = read_as(kind, target, fixture)
                self.assertEqual(items, [])
                self.assertEqual(sp.crawler.stats.get_value("nt/details_skipped"), 1)

    def test_a_kind_the_spider_was_never_shown_is_an_error_not_a_guess(self) -> None:
        for kind in ("Butas", "Patalpos", "Garažas", "Dvaras"):
            for target in ("house", "plot"):
                with self.subTest(kind=kind, target=target):
                    with self.assertLogs("remax", "ERROR") as logs:
                        sp, items = read_as(kind, target)
                    self.assertEqual(items, [])
                    self.assertIn(kind, logs.output[0])
                    self.assertIsNone(sp.crawler.stats.get_value("nt/details_skipped"))

    def test_an_ad_stored_is_not_counted_as_a_skip(self) -> None:
        sp = spider("house")
        list(sp.parse_detail(make_response(HOUSE_AD, read_fixture("remax_detail_house.html"))))
        self.assertIsNone(sp.crawler.stats.get_value("nt/details_skipped"))


class DistrictTest(unittest.TestCase):
    def test_an_ad_in_another_district_is_skipped_and_counted_once(self) -> None:
        sp = spider("house")
        markup = read_fixture("remax_detail_house_pakruojo.html")
        with self.assertNoLogs("remax", "WARNING"):
            items = list(sp.parse_detail(make_response(PAKRUOJO_AD, markup)))
        self.assertEqual(items, [])
        self.assertEqual(sp.crawler.stats.get_value("nt/details_skipped"), 1)

    def test_a_street_named_after_kretinga_is_not_the_district(self) -> None:
        # "Kretingos g." in another district: the district is the part that ends "sav."
        markup = read_fixture("remax_detail_house.html").replace(
            "Kretingos r. sav.", "Klaipėdos r. sav."
        )
        sp = spider("house")
        self.assertEqual(list(sp.parse_detail(make_response(HOUSE_AD, markup))), [])
        self.assertEqual(sp.crawler.stats.get_value("nt/details_skipped"), 1)

    def test_a_page_with_no_district_cannot_be_judged_and_is_not_a_skip(self) -> None:
        markup = read_fixture("remax_detail_house.html").replace("Kretingos r. sav.", "")
        sp = spider("house")
        with self.assertLogs("remax", "ERROR"):
            items = list(sp.parse_detail(make_response(HOUSE_AD, markup)))
        self.assertEqual(items, [])
        self.assertIsNone(sp.crawler.stats.get_value("nt/details_skipped"))


class HouseTest(unittest.TestCase):
    def test_fields(self) -> None:
        item = house()
        self.assertEqual(item["source"], "remax")
        self.assertEqual(item["source_id"], "91004")
        self.assertEqual(item["url"], HOUSE_AD)
        self.assertEqual(item["title"], "Namas, Kretingos g., Jokūbavo k.")
        self.assertEqual(item["property_type"], "house")
        self.assertEqual(item["listing_type"], "sale")
        self.assertEqual(item["price"], 140000)
        self.assertEqual(item["area_sqm"], 96)
        self.assertEqual(item["rooms"], 5)
        self.assertEqual(item["year_built"], 1960)
        self.assertEqual(item["plot_area_ares"], 31)

    def test_a_larger_house(self) -> None:
        item = house_no_text()
        self.assertEqual(item["source_id"], "85776")
        self.assertEqual(item["title"], "Namas, Drumulio g., Drumulio k.")
        self.assertEqual(item["price"], 345000)
        self.assertEqual(item["area_sqm"], 307)
        self.assertEqual(item["rooms"], 7)
        self.assertEqual(item["year_built"], 1993)
        self.assertEqual(item["plot_area_ares"], 60)

    def test_the_address_names_the_place_and_the_district(self) -> None:
        item = house()
        self.assertEqual(item["address"], "Kretingos g., Jokūbavo k., Kretingos r. sav.")
        # "Jokūbavo k." is the genitive: no town is passed, the pipeline reads the village's
        # own name from the address.
        self.assertEqual(item["city"], "")
        self.assertEqual(run_pipelines(spider("house"), house())["city"], "Jokūbavas")
        self.assertEqual(item["municipality"], "Kretingos r. sav.")

    def test_the_map_pin_is_read_from_the_static_map_slide(self) -> None:
        item = house()
        self.assertEqual(item["latitude"], 55.8282824)
        self.assertEqual(item["longitude"], 21.346011)
        self.assertEqual(item["location_precision"], "street")

    def test_a_pin_outside_lithuania_is_not_kept(self) -> None:
        markup = read_fixture("remax_detail_house.html").replace("55.8282824", "5.8282824")
        (item,) = spider("house").parse_detail(make_response(HOUSE_AD, markup))
        self.assertNotIn("latitude", item)
        self.assertNotIn("longitude", item)

    def test_a_page_without_a_map_slide_still_gives_the_ad(self) -> None:
        markup = re.sub(
            r'<a href="#"\s+data-map-slide="map".*?</a>',
            "",
            read_fixture("remax_detail_house.html"),
            flags=re.S,
        )
        (item,) = spider("house").parse_detail(make_response(HOUSE_AD, markup))
        self.assertEqual(item["price"], 140000)
        self.assertNotIn("latitude", item)

    def test_photos_are_the_ads_own_absolute_urls_each_once(self) -> None:
        photos = house()["photo_urls"]
        self.assertGreaterEqual(len(photos), 10)
        self.assertEqual(len(set(photos)), len(photos))
        self.assertTrue(all(u.startswith("https://cdn.topbroker.lt/s3/photos/") for u in photos))
        # the map slide and the broker's picture are not photos of the ad
        self.assertFalse(any("maps.googleapis" in u or "/s3/users/" in u for u in photos))

    def test_description_is_the_listings_own_text_with_line_breaks(self) -> None:
        text = house()["description"]
        self.assertTrue(text.startswith("KRETINGOS RAJ."))
        self.assertIn("Namo tipas – mūrinis", text)
        # one `<br />` is one line end, a doubled one is an empty line
        self.assertIn("Namo tipas – mūrinis;\n- Namo išorinė apdaila", text)
        self.assertIn("NAMO INŽINERIJA:\n\n- Vandentiekis", text.replace("\n \n", "\n\n"))
        # the feature list is not part of the text
        self.assertNotIn("Ypatumai", text)

    def test_a_page_with_no_text_has_an_empty_description(self) -> None:
        self.assertFalse(house_no_text().get("description"))

    def test_features_are_kept_in_raw_data_split_on_the_semicolons(self) -> None:
        features = house()["raw_data"]["features"]
        self.assertIn("Vandentiekis", features)
        self.assertIn("Elektra 3x380V", features)
        self.assertTrue(all(";" not in f and f == f.strip() for f in features))

    def test_the_kind_and_the_facts_are_kept_in_raw_data(self) -> None:
        raw = house()["raw_data"]
        self.assertEqual(raw["kind"], "Namas")
        self.assertEqual(raw["facts"]["Kambarių sk."], "5")

    def test_no_contact_data_reaches_the_item(self) -> None:
        for fixture in (
            "remax_detail_house.html",
            "remax_detail_house_no_text.html",
            "remax_detail_plot.html",
            "remax_detail_plot_no_street.html",
        ):
            # The fixture really carries the placeholders, so this test has teeth.
            self.assertIn("Agentas Pavardenis", read_fixture(fixture))
            self.assertIn("agent@example.invalid", read_fixture(fixture))
        for item in (house(), house_no_text(), plot(), plot_no_street()):
            blob = dumped(item)
            for value in PLACEHOLDERS:
                self.assertNotIn(value, blob)
            self.assertNotRegex(blob, r"\+370|@|[Tt]el\.|brokerė|brokeris|remax\.lt/brokeriai")

    def test_the_item_passes_the_listing_pipelines(self) -> None:
        out = run_pipelines(spider("house"), house())
        self.assertEqual(out["price"], 140000.0)
        self.assertEqual(out["currency"], "EUR")
        self.assertEqual(out["year_built"], 1960)
        self.assertEqual(out["property_type"], "house")

    def test_a_house_page_with_no_price_gives_none_not_a_guess(self) -> None:
        markup = read_fixture("remax_detail_house.html").replace(
            '<div class="object-price">140 000 €</div>', ""
        )
        (item,) = spider("house").parse_detail(make_response(HOUSE_AD, markup))
        self.assertIsNone(item.get("price"))

    def test_a_price_in_words_is_passed_on_as_words(self) -> None:
        markup = read_fixture("remax_detail_house.html").replace("140 000 €", "Kaina sutartinė")
        (item,) = spider("house").parse_detail(make_response(HOUSE_AD, markup))
        self.assertEqual(item["price"], "Kaina sutartinė")

    def test_the_per_area_price_is_not_the_price(self) -> None:
        self.assertNotEqual(house()["price"], 1458.33)

    def test_page_without_a_listing_yields_nothing(self) -> None:
        for target in ("house", "plot"):
            response = make_response(HOUSE_AD, "<html><body>Puslapis nerastas</body></html>")
            self.assertEqual(list(spider(target).parse_detail(response)), [])

    def test_no_status_mark_is_invented(self) -> None:
        # No page of the site was seen with a sold or reserved mark.
        self.assertFalse(house().get("_status_marks"))


class PlotTest(unittest.TestCase):
    def test_plot_fields(self) -> None:
        item = plot()
        self.assertEqual(item["property_type"], "plot")
        self.assertEqual(item["listing_type"], "sale")
        self.assertEqual(item["source_id"], "88936")
        self.assertEqual(item["url"], PLOT_AD)
        self.assertEqual(item["title"], "Sklypai, Metalo g., Kluonalių k.")
        self.assertEqual(item["price"], 24000)
        self.assertEqual(item["plot_area_ares"], 11.03)  # this site's decimal mark is a dot
        self.assertGreaterEqual(len(item["photo_urls"]), 1)
        for field in BUILDING_FIELDS:
            self.assertIsNone(item.get(field), field)

    def test_the_plot_features_and_no_utility_among_them(self) -> None:
        raw = plot()["raw_data"]
        self.assertEqual(raw["features"], ["Patogus privažiavimas", "Kraštinis sklypas"])
        self.assertEqual(raw["utilities"], [])

    def test_a_plot_with_no_feature_list_has_no_features_key(self) -> None:
        markup = re.sub(
            r"<h4>Ypatumai</h4>.*?(?=</div>)",
            "",
            read_fixture("remax_detail_plot.html"),
            flags=re.S,
        )
        (item,) = spider("plot").parse_detail(make_response(PLOT_AD, markup))
        self.assertNotIn("features", item["raw_data"])
        self.assertNotIn("utilities", item["raw_data"])

    def test_plot_address_names_the_district(self) -> None:
        item = plot()
        self.assertEqual(item["address"], "Metalo g., Kluonalių k., Kretingos r. sav.")
        self.assertEqual(item["city"], "")
        self.assertEqual(run_pipelines(spider("plot"), plot())["city"], "Kluonaliai")
        self.assertEqual(item["municipality"], "Kretingos r. sav.")

    def test_a_plot_with_no_street(self) -> None:
        item = plot_no_street()
        self.assertEqual(item["source_id"], "85891")
        self.assertEqual(item["title"], "Sklypai, Želvių k.")
        self.assertEqual(item["address"], "Želvių k., Kretingos r. sav.")
        self.assertEqual(item["city"], "")
        self.assertEqual(item["plot_area_ares"], 100)
        self.assertEqual(item["location_precision"], "city")

    def test_the_plot_pin(self) -> None:
        item = plot()
        self.assertEqual(item["latitude"], 55.859763489854)
        self.assertEqual(item["longitude"], 21.262905119802)

    def test_the_plot_item_passes_the_listing_pipelines(self) -> None:
        out = run_pipelines(spider("plot"), plot())
        self.assertEqual(out["property_type"], "plot")
        self.assertEqual(out["plot_area_ares"], 11.03)
        self.assertEqual(out["currency"], "EUR")

    def test_a_house_page_on_the_plot_scan_is_skipped(self) -> None:
        sp = spider("plot")
        markup = read_fixture("remax_detail_house.html")
        self.assertEqual(list(sp.parse_detail(make_response(HOUSE_AD, markup))), [])
        self.assertEqual(sp.crawler.stats.get_value("nt/details_skipped"), 1)


class PlaceTest(unittest.TestCase):
    """The heading reads "<street> <settlement> <district>", each part set off by runs of
    spaces; a part missing leaves the others where they are."""

    def read(self, heading: str):
        markup = re.sub(
            r"<h1 class=\"fl\">.*?</h1>",
            f'<h1 class="fl">{heading}</h1>',
            read_fixture("remax_detail_house.html"),
            flags=re.S,
        )
        sp = spider("house")
        (item,) = sp.parse_detail(make_response(HOUSE_AD, markup))
        return item

    def test_street_settlement_and_district(self) -> None:
        item = self.read("Kretingos g.      Jokūbavo k.      Kretingos r. sav.")
        self.assertEqual(item["address"], "Kretingos g., Jokūbavo k., Kretingos r. sav.")

    def test_a_street_alone_with_the_district(self) -> None:
        item = self.read("Vilniaus g.      Kretingos r. sav.")
        self.assertEqual(item["title"], "Namas, Vilniaus g.")
        self.assertEqual(item["address"], "Vilniaus g., Kretingos r. sav.")
        self.assertEqual(item["city"], "")

    def test_a_settlement_alone_with_the_district(self) -> None:
        item = self.read("      Želvių k.      Kretingos r. sav.")
        self.assertEqual(item["title"], "Namas, Želvių k.")
        self.assertEqual(item["city"], "")

    def test_only_the_district(self) -> None:
        item = self.read("      Kretingos r. sav.")
        self.assertEqual(item["address"], "Kretingos r. sav.")
        self.assertEqual(item["city"], "")


if __name__ == "__main__":
    unittest.main()
