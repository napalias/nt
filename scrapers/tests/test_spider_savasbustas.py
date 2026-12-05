"""Savas Būstas (savasbustas.lt) spider against saved pages (no network).

    bash scripts/wt.sh scrapers python -m unittest discover -s tests -p "test_spider_savasbustas.py"

The fixtures are real pages of 2026-12-05, trimmed and redacted (tests/fixtures/README.md).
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

from realestate_spiders.availability import Availability, availability
from realestate_spiders.spiders.listings.base import ListingSpider
from realestate_spiders.spiders.listings.savasbustas import SavasBustasSpider

BASE = "https://www.savasbustas.lt"
HOUSES = BASE + "/objektai/namai-pardavimui/kretingos-rajone"
HOMESTEADS = BASE + "/objektai/sodybos/kretingos-rajone"
GARDENS = BASE + "/objektai/sodai/kretingos-rajone"
PLOTS = BASE + "/objektai/sklypai/kretingos-rajone"
DAUBENAI = BASE + "/objektas/parduodamas-6639-m2-sodo-namas-su-9-aru-sklypu-salia-misko-daubenuose"
GARDEN_AD = DAUBENAI + "-kretingos-r"  # id 756, the "Sodai" list
HOUSE_AD = DAUBENAI + "-kretingos-r-1"  # id 132, the "Namai pardavimui" list
HOMESTEAD_AD = DAUBENAI + "-kretingos-r-2"  # id 130, the "Sodybos" list
SALANTAI_AD = BASE + "/objektas/parduodama-sodyba-kretingos-rajone-plateliu"  # id 117
PLOT_AD = BASE + "/objektas/parduodamas-895-a-sklypas-kretingos-rajone-kopu-g"  # id 174
PLOT_TWIN_AD = PLOT_AD + "-1"  # id 310
RESERVED_AD = (
    BASE + "/objektas/parduodamas-dvieju-aukstu-namas-su-erdviu-2527-aru-zemes-sklypu-"
    "berziniskes-g6-naisiu-k-siauliu-r"
)  # id 134, in Šiaulių r.
BUILDING_FIELDS = ("area_sqm", "rooms", "year_built", "total_floors", "building_type")


def spider(target=None, **kwargs) -> SavasBustasSpider:
    return make_spider(SavasBustasSpider, **({"target": target} if target else {}), **kwargs)


def parse_index(sp, fixture="savasbustas_index_namai.html", page=1, index_url=HOUSES, markup=None):
    markup = markup or read_fixture(fixture)
    response = make_response(index_url, markup, index_url=index_url, page=page)
    return list(sp.parse_index(response))


def detail_item(fixture: str, url: str, target: str, edit=None):
    markup = read_fixture(fixture)
    if edit:
        markup = edit(markup)
    items = list(spider(target).parse_detail(make_response(url, markup)))
    assert len(items) == 1, items
    return items[0]


def garden():
    return detail_item("savasbustas_detail_sodai.html", GARDEN_AD, "house")


def house():
    return detail_item("savasbustas_detail_namai.html", HOUSE_AD, "house")


def homestead():
    return detail_item("savasbustas_detail_sodyba.html", HOMESTEAD_AD, "house")


def salantai():
    return detail_item("savasbustas_detail_plateliai.html", SALANTAI_AD, "house")


def plot():
    return detail_item("savasbustas_detail_plot.html", PLOT_AD, "plot")


def with_description(inner: str, classes: str = "listing-description") -> str:
    """The sodai page with its description box replaced by `inner` (one `<div>` level)."""
    return re.sub(
        r'<div class="listing-description">.*?</div>',
        f'<div class="{classes}">{inner}</div>',
        read_fixture("savasbustas_detail_sodai.html"),
        count=1,
        flags=re.DOTALL,
    )


def description_of(markup: str) -> str:
    (item,) = spider("house").parse_detail(make_response(GARDEN_AD, markup))
    return item["description"]


def in_kretinga(markup: str) -> str:
    """The reserved page of a Šiaulių r. ad, moved to the scan's district."""
    return markup.replace("Šiaulių r.", "Kretingos r.")


class StartTest(unittest.TestCase):
    def test_uses_the_shared_base(self) -> None:
        self.assertTrue(issubclass(SavasBustasSpider, ListingSpider))

    def test_houses_walk_three_district_lists_and_plots_the_fourth(self) -> None:
        source = get_source("savasbustas")
        self.assertEqual(
            [r.url for r in collect_start(spider("house"))], [HOUSES, HOMESTEADS, GARDENS]
        )
        self.assertEqual([r.url for r in collect_start(spider("plot"))], [PLOTS])
        self.assertEqual(source.target("house").start_urls, (HOUSES, HOMESTEADS, GARDENS))
        self.assertEqual(source.target("plot").start_urls, (PLOTS,))
        self.assertEqual(spider().target, "house")
        self.assertEqual(spider().region, "kretinga")
        self.assertEqual(spider(max_pages="1").max_pages, 1)

    def test_pages_are_added_as_page_param(self) -> None:
        sp = spider()
        self.assertEqual(sp.page_url(HOUSES, 1), HOUSES)
        self.assertEqual(sp.page_url(HOUSES, 2), HOUSES + "?page=2")

    def test_the_registry_entry_is_plain_polite_and_not_yet_on_the_schedule(self) -> None:
        source = get_source("savasbustas")
        self.assertEqual(source.label, "Savas būstas")
        self.assertEqual(source.fetch_mode.value, "plain")
        self.assertGreaterEqual(source.delay_s, 3)
        self.assertFalse(source.enabled)  # the lead switches it on after reading the proof
        self.assertEqual((source.schedule.hour, source.schedule.minute), (5, 25))
        # headroom over the one page every district list has (12 ads fit a page)
        self.assertGreaterEqual(int(source.spider_args["max_pages"]), 3)

    def test_no_browser_is_started(self) -> None:
        handlers = SavasBustasSpider.custom_settings["DOWNLOAD_HANDLERS"]
        for scheme in ("http", "https"):
            self.assertNotIn("playwright", handlers[scheme].lower())

    def test_polite_settings(self) -> None:
        self.assertGreaterEqual(SavasBustasSpider.custom_settings["DOWNLOAD_DELAY"], 3)
        self.assertEqual(SavasBustasSpider.custom_settings["CONCURRENT_REQUESTS_PER_DOMAIN"], 1)


class IndexTest(unittest.TestCase):
    def test_every_card_gets_one_detail_request(self) -> None:
        for fixture, url, ads in (
            ("savasbustas_index_namai.html", HOUSES, [HOUSE_AD]),
            ("savasbustas_index_sodybos.html", HOMESTEADS, [SALANTAI_AD, HOMESTEAD_AD]),
            ("savasbustas_index_sodai.html", GARDENS, [GARDEN_AD]),
            ("savasbustas_index_sklypai.html", PLOTS, [PLOT_TWIN_AD, PLOT_AD]),
        ):
            with self.subTest(list=url):
                sp = spider()
                details, pages = split_requests(sp, parse_index(sp, fixture, index_url=url))
                self.assertEqual(sorted(r.url for r in details), sorted(ads))
                self.assertEqual(pages, [])
                self.assertEqual(sp.crawler.stats.get_value("nt/links_seen"), len(ads))

    def test_a_district_list_of_one_page_ends_by_its_own_count(self) -> None:
        # "Rasta: 2 objektai", two cards, `numberOfItems: 2`, and no pager at all
        sp = spider()
        parse_index(sp, "savasbustas_index_sklypai.html", index_url=PLOTS)
        self.assertEqual(walk_ends(sp), {"ended": 1})

    def test_a_count_not_reached_is_not_the_last(self) -> None:
        markup = read_fixture("savasbustas_index_sklypai.html")
        markup = markup.replace("<strong>2</strong>", "<strong>3</strong>")
        markup = markup.replace('"numberOfItems":2', '"numberOfItems":3')
        sp = spider()
        details, pages = split_requests(sp, parse_index(sp, markup=markup, index_url=PLOTS))
        self.assertEqual(len(details), 2)
        self.assertEqual([r.url for r in pages], [PLOTS + "?page=2"])
        self.assertEqual(walk_ends(sp), {})

    def test_a_count_line_without_the_lists_own_count_is_not_enough(self) -> None:
        markup = read_fixture("savasbustas_index_sklypai.html").replace(
            '"numberOfItems":2', '"numberOfItems":5'
        )
        sp = spider()
        parse_index(sp, markup=markup, index_url=PLOTS)
        self.assertEqual(walk_ends(sp), {})
        markup = re.sub(r'"numberOfItems":2,?', "", read_fixture("savasbustas_index_sklypai.html"))
        sp = spider()
        parse_index(sp, markup=markup, index_url=PLOTS)
        self.assertEqual(walk_ends(sp), {})

    def test_no_count_line_is_no_evidence(self) -> None:
        markup = re.sub(
            r'<span class="results-bar__count">.*?</span>',
            "",
            read_fixture("savasbustas_index_sklypai.html"),
            flags=re.S,
        )
        sp = spider()
        parse_index(sp, markup=markup, index_url=PLOTS)
        self.assertEqual(walk_ends(sp), {})

    def test_the_unfiltered_first_page_is_one_of_five(self) -> None:
        # "Rasta: 57 objektai", three cards kept, the pager says "1 / 5"
        sp = spider()
        details, pages = split_requests(
            sp, parse_index(sp, "savasbustas_index_unfiltered_p1.html", index_url=BASE + "/x")
        )
        self.assertEqual(len(details), 3)
        self.assertEqual([r.url for r in pages], [BASE + "/x?page=2"])
        self.assertEqual(walk_ends(sp), {})

    def test_reserved_cards_are_followed_like_the_rest(self) -> None:
        sp = spider()
        details, _ = split_requests(
            sp,
            parse_index(sp, "savasbustas_index_unfiltered_p2.html", page=2, index_url=BASE + "/x"),
        )
        self.assertEqual(len(details), 3)
        self.assertIn(RESERVED_AD, [r.url for r in details])

    def test_a_pager_page_that_is_not_the_one_asked_for_does_not_end_the_walk(self) -> None:
        # the list is complete by count, but the pager says "1 / 2", not "2 / 2"
        markup = read_fixture("savasbustas_index_sklypai.html").replace(
            "</body>",
            '<nav class="pagination"><span class="pagination__mobile-info">1 / 2</span></nav>'
            "</body>",
        )
        sp = spider()
        parse_index(sp, markup=markup, index_url=PLOTS)
        self.assertEqual(walk_ends(sp), {})

    def test_a_pager_that_marks_the_asked_page_as_the_last_agrees_with_the_count(self) -> None:
        # a synthetic last page: the district list with the site's pager line "1 / 1"
        markup = read_fixture("savasbustas_index_sklypai.html").replace(
            "</body>",
            '<nav class="pagination"><span class="pagination__mobile-info">1 / 1</span></nav>'
            "</body>",
        )
        sp = spider()
        parse_index(sp, markup=markup, index_url=PLOTS)
        self.assertEqual(walk_ends(sp), {"ended": 1})

    def test_page_one_served_again_for_page_two_is_not_complete(self) -> None:
        sp = spider()
        parse_index(sp, "savasbustas_index_unfiltered_p1.html", index_url=BASE + "/x")
        parse_index(sp, "savasbustas_index_unfiltered_p1.html", page=2, index_url=BASE + "/x")
        self.assertEqual(walk_ends(sp), {"failed": 1})

    def test_an_empty_list_says_so_in_the_sites_words(self) -> None:
        # "Rasta: 0 objektai" over "Nerasta objektų pagal pasirinktus filtrus." (the rentals list
        # of the district, empty on 2026-12-05)
        sp = spider()
        self.assertEqual(parse_index(sp, "savasbustas_index_empty.html", index_url=HOUSES), [])
        self.assertEqual(walk_ends(sp), {"empty": 1})
        self.assertEqual(sp.crawler.stats.get_value("nt/walks_none_listed"), 1)

    def test_the_empty_lists_words_are_read_from_the_page_not_assumed(self) -> None:
        sp = spider()
        for markup in (
            "<html><body>nothing</body></html>",
            '<html><body><div class="grid grid-3"></div></body></html>',
            # a page that counts 0 but has not the empty-state words (a redesign)
            re.sub(r"Nerasta objektų[^<]*", "", read_fixture("savasbustas_index_empty.html")),
        ):
            with self.subTest(markup=markup[:60]):
                response = make_response(HOUSES, markup)
                self.assertFalse(sp.site_says_none(response))
        self.assertTrue(
            sp.site_says_none(make_response(HOUSES, read_fixture("savasbustas_index_empty.html")))
        )

    def test_a_page_with_no_cards_and_no_words_ends_empty_and_never_complete(self) -> None:
        sp = spider()
        self.assertEqual(parse_index(sp, markup="<html><body>x</body></html>"), [])
        self.assertEqual(walk_ends(sp), {"empty": 1})
        self.assertFalse(sp.crawler.stats.get_value("nt/walks_none_listed"))

    def test_max_pages_stops_the_walk(self) -> None:
        sp = spider(max_pages="1")
        _, pages = split_requests(
            sp, parse_index(sp, "savasbustas_index_unfiltered_p1.html", index_url=BASE + "/x")
        )
        self.assertEqual(pages, [])
        self.assertEqual(walk_ends(sp), {"cut": 1})


def with_badge(badge: str, fixture: str = "savasbustas_detail_namai.html"):
    return lambda markup: markup.replace(
        '<span class="badge badge--type">Namai pardavimui</span>',
        f'<span class="badge badge--type">{badge}</span>',
    )


def read_as(badge: str, target: str, fixture="savasbustas_detail_namai.html", url=HOUSE_AD):
    sp = spider(target)
    markup = with_badge(badge)(read_fixture(fixture))
    return sp, list(sp.parse_detail(make_response(url, markup)))


class KindTest(unittest.TestCase):
    def test_the_house_scan_takes_the_house_categories(self) -> None:
        for badge in ("Namai pardavimui", "Sodybos"):
            with self.subTest(badge=badge):
                _, items = read_as(badge, "house")
                self.assertEqual([i["property_type"] for i in items], ["house"])

    def test_a_garden_ad_is_a_house_by_its_own_type_row(self) -> None:
        # "Sodai" holds gardens: the page's "Tipas" row says "Sodo namelis su sklypu"
        self.assertEqual(garden()["property_type"], "house")
        sp, items = read_as("Sodai", "house")  # the type row of this page is "Sodo namas"
        self.assertEqual([i["property_type"] for i in items], ["house"])

    def test_a_garden_ad_of_a_type_never_seen_is_an_error_not_a_guess(self) -> None:
        markup = read_fixture("savasbustas_detail_sodai.html").replace(
            "Sodo namelis su sklypu", "Sodo sklypas"
        )
        for target in ("house", "plot"):
            with self.subTest(target=target):
                sp = spider(target)
                with self.assertLogs("savasbustas", "ERROR") as logs:
                    items = list(sp.parse_detail(make_response(GARDEN_AD, markup)))
                self.assertEqual(items, [])
                self.assertIn("Sodo sklypas", logs.output[0])
                self.assertIsNone(sp.crawler.stats.get_value("nt/details_skipped"))

    def test_a_garden_ad_with_no_type_row_is_an_error_too(self) -> None:
        markup = re.sub(
            r'<span class="specs-grid__label">Tipas</span>\s*'
            r'<span class="specs-grid__value">[^<]*</span>',
            "",
            read_fixture("savasbustas_detail_sodai.html"),
        )
        sp = spider("house")
        with self.assertLogs("savasbustas", "ERROR"):
            self.assertEqual(list(sp.parse_detail(make_response(GARDEN_AD, markup))), [])

    def test_the_house_scan_skips_a_plot_without_a_word_and_counts_it(self) -> None:
        sp = spider("house")
        markup = read_fixture("savasbustas_detail_plot.html")
        with self.assertNoLogs("savasbustas", "WARNING"):
            self.assertEqual(list(sp.parse_detail(make_response(PLOT_AD, markup))), [])
        self.assertEqual(sp.crawler.stats.get_value("nt/details_skipped"), 1)

    def test_the_plot_scan_takes_plots_only_and_counts_the_rest(self) -> None:
        self.assertEqual(plot()["property_type"], "plot")
        for badge in ("Namai pardavimui", "Sodybos", "Sodai"):
            with self.subTest(badge=badge), self.assertNoLogs("savasbustas", "WARNING"):
                sp, items = read_as(badge, "plot")
                self.assertEqual(items, [])
                self.assertEqual(sp.crawler.stats.get_value("nt/details_skipped"), 1)

    def test_a_flat_a_garage_or_a_rental_is_skipped_and_counted(self) -> None:
        # the category names of the site's menu: expected, not seen on an ad page
        for badge in ("Butai pardavimui", "Patalpos pardavimui", "Garažai", "Namai nuomai"):
            for target in ("house", "plot"):
                with (
                    self.subTest(badge=badge, target=target),
                    self.assertNoLogs("savasbustas", "WARNING"),
                ):
                    sp, items = read_as(badge, target)
                    self.assertEqual(items, [])
                    self.assertEqual(sp.crawler.stats.get_value("nt/details_skipped"), 1)

    def test_a_category_the_spider_was_never_shown_is_an_error_not_a_guess(self) -> None:
        for target in ("house", "plot"):
            with self.subTest(target=target):
                with self.assertLogs("savasbustas", "ERROR") as logs:
                    sp, items = read_as("Kita", target)
                self.assertEqual(items, [])
                self.assertIn("Kita", logs.output[0])
                self.assertIsNone(sp.crawler.stats.get_value("nt/details_skipped"))


class DistrictTest(unittest.TestCase):
    def test_an_ad_of_another_district_is_skipped_and_counted(self) -> None:
        sp = spider("house")
        markup = read_fixture("savasbustas_detail_reserved.html")
        with self.assertNoLogs("savasbustas", "WARNING"):
            self.assertEqual(list(sp.parse_detail(make_response(RESERVED_AD, markup))), [])
        self.assertEqual(sp.crawler.stats.get_value("nt/details_skipped"), 1)

    def test_the_same_ad_in_the_scan_district_is_kept(self) -> None:
        item = detail_item("savasbustas_detail_reserved.html", RESERVED_AD, "house", in_kretinga)
        self.assertEqual(item["municipality"], "Kretingos r. sav.")

    def test_an_address_that_names_no_district_is_an_error_not_a_guess(self) -> None:
        markup = read_fixture("savasbustas_detail_namai.html").replace(
            "Miško g. 76, Daubėnų k., Kretingos r.", "Miško g. 76, Daubėnų k."
        )
        sp = spider("house")
        with self.assertLogs("savasbustas", "ERROR") as logs:
            self.assertEqual(list(sp.parse_detail(make_response(HOUSE_AD, markup))), [])
        self.assertIn("district", logs.output[0])
        self.assertIsNone(sp.crawler.stats.get_value("nt/details_skipped"))

    def test_a_district_word_in_the_title_alone_is_no_proof(self) -> None:
        # The heading says "KRETINGOS R." but the address line names another district.
        markup = read_fixture("savasbustas_detail_namai.html").replace(
            "Miško g. 76, Daubėnų k., Kretingos r.", "Miško g. 76, Daubėnų k., Plungės r."
        )
        sp = spider("house")
        self.assertEqual(list(sp.parse_detail(make_response(HOUSE_AD, markup))), [])
        self.assertEqual(sp.crawler.stats.get_value("nt/details_skipped"), 1)


class HouseTest(unittest.TestCase):
    def test_garden_house_fields(self) -> None:
        item = garden()
        self.assertEqual(item["source"], "savasbustas")
        self.assertEqual(item["source_id"], "756")
        self.assertEqual(item["url"], GARDEN_AD)
        self.assertEqual(item["title"], "Sodo namelis su sklypu, Miško g. 76, Daubėnų k.")
        self.assertEqual(item["property_type"], "house")
        self.assertEqual(item["listing_type"], "sale")
        self.assertEqual(item["price"], 34500)
        self.assertEqual(item["area_sqm"], 66.39)  # this site's decimal mark is a dot
        self.assertEqual(item["rooms"], 3)
        self.assertEqual(item["total_floors"], 1)
        self.assertEqual(item["year_built"], 2018)
        self.assertEqual(item["building_type"], "frame")  # "Pastato tipas: Karkasinis"
        self.assertEqual(item["plot_area_ares"], 9)

    def test_the_homestead_with_a_street_less_address(self) -> None:
        item = salantai()
        self.assertEqual(item["source_id"], "117")
        self.assertEqual(item["title"], "Sodyba, Platelių")
        self.assertEqual(item["price"], 110000)
        self.assertEqual(item["area_sqm"], 120)
        self.assertEqual(item["rooms"], 5)
        self.assertEqual(item["year_built"], 1968)
        self.assertEqual(item["building_type"], "log")
        self.assertEqual(item["plot_area_ares"], 82)
        self.assertEqual(item["heating_type"], "Kietu kuru")
        self.assertEqual(item["address"], "Platelių, Kretingos r. sav.")

    def test_the_address_names_the_place_and_the_district(self) -> None:
        item = garden()
        self.assertEqual(item["address"], "Miško g. 76, Daubėnų k., Kretingos r. sav.")
        self.assertEqual(item["municipality"], "Kretingos r. sav.")

    def test_the_map_pin_is_read_from_the_page(self) -> None:
        item = garden()
        self.assertEqual(item["latitude"], 55.987993)
        self.assertEqual(item["longitude"], 21.253063)
        self.assertEqual(item["location_precision"], "street")
        # no street in the address: the pin is a place, not a street
        self.assertEqual(salantai()["location_precision"], "city")

    def test_a_pin_outside_lithuania_is_not_kept(self) -> None:
        item = detail_item(
            "savasbustas_detail_sodai.html",
            GARDEN_AD,
            "house",
            lambda m: m.replace("var lat = 55.987993;", "var lat = 5.987993;"),
        )
        self.assertNotIn("latitude", item)
        self.assertNotIn("longitude", item)
        self.assertNotIn("location_precision", item)

    def test_a_page_without_a_pin_still_gives_the_ad(self) -> None:
        item = detail_item(
            "savasbustas_detail_sodai.html",
            GARDEN_AD,
            "house",
            lambda m: re.sub(r"var (lat|lng) = [^;]*;", "", m),
        )
        self.assertEqual(item["price"], 34500)
        self.assertNotIn("latitude", item)

    def test_photos_are_the_ads_own_absolute_urls_each_once(self) -> None:
        photos = garden()["photo_urls"]
        self.assertEqual(len(photos), 4)
        self.assertEqual(len(set(photos)), 4)
        self.assertTrue(all(u.startswith(BASE + "/storage/listings/756/") for u in photos))
        self.assertNotIn("brokers", dumped(garden()))

    def test_description_is_the_ads_own_text_with_line_breaks(self) -> None:
        text = garden()["description"]
        self.assertTrue(text.startswith("Nuosavas kampelis gamtos apsuptyje"))
        self.assertIn("Sklypo plotas – 9 arai.", text)
        self.assertIn("\n", text)

    def test_the_agencys_standing_text_is_not_the_description(self) -> None:
        for item in (garden(), house(), homestead(), salantai(), plot()):
            text = item["description"]
            for phrase in (
                "savasbustas",
                "intelektinė nuosavybė",
                "NORITE PARDUOTI",
                "Norite, kad",
                "Skambinkite",
                "Nemokamai konsultuojame",
                "Net du kartus",
                "brokerė",
                "kreipkitės",
                "Sertifikuota",
            ):
                self.assertNotIn(phrase, text)
            self.assertNotRegex(text, r"\.{6,}")

    def test_a_content_paragraph_with_a_call_me_sentence_keeps_its_facts(self) -> None:
        # The site writes whole paragraphs as one `<p>`: a line is a paragraph. The spider no
        # longer judges call-me words by the line; clean_lines judges them by the sentence.
        text = description_of(
            with_description(
                "<p>Namas parduodamas su baldais, sklype yra šulinys. Dėl apžiūros kreipkitės.</p>"
                "<p>Sklypas aptvertas.</p>"
            )
        )
        self.assertIn("Namas parduodamas su baldais, sklype yra šulinys.", text)
        self.assertIn("Sklypas aptvertas.", text)

    def test_a_line_that_says_no_commission_is_kept_whole(self) -> None:
        line = "Kaina 17 900 Eur, pirkėjui komisinis netaikomas, sklypas aptvertas."
        self.assertIn(line, description_of(with_description(f"<p>{line}</p>")))

    def test_the_description_box_is_found_by_its_class_token(self) -> None:
        inner = "<p>Sklypas aptvertas, yra šulinys.</p>"
        self.assertIn(
            "Sklypas aptvertas",
            description_of(with_description(inner, "listing-description prose")),
        )
        self.assertIn(
            "Sklypas aptvertas",
            description_of(with_description(inner, "box  listing-description")),
        )
        # a class that only starts the same way is another box
        self.assertEqual(description_of(with_description(inner, "listing-description-wrapper")), "")

    def test_no_contact_data_reaches_the_item(self) -> None:
        fixtures = {
            "savasbustas_detail_sodai.html": garden,
            "savasbustas_detail_namai.html": house,
            "savasbustas_detail_sodyba.html": homestead,
            "savasbustas_detail_plateliai.html": salantai,
            "savasbustas_detail_plot.html": plot,
        }
        for name, read in fixtures.items():
            # The fixture really carries the placeholders, so this test has teeth.
            self.assertIn("Agentas Pavardenis", read_fixture(name), name)
            self.assertIn("+370 600 00000", read_fixture(name), name)
            self.assertIn("agent@example.invalid", read_fixture(name), name)
            blob = dumped(read())
            for value in PLACEHOLDERS:
                self.assertNotIn(value, blob, name)
            self.assertNotRegex(blob, r"\+370|@|tel[.:]|mob\.|el\. paštas|telephone", name)

    def test_a_village_written_with_its_kind_passes_no_town(self) -> None:
        # "Vietovė: Daubėnų k." is the genitive: no town is passed, and the pipeline reads the
        # village's own name from the address (as for remax's "Jokūbavo k.").
        def village(markup: str) -> str:
            self.assertIn(">Kretingos raj.<", markup)
            return markup.replace(">Kretingos raj.<", ">Daubėnų k.<")

        item = detail_item("savasbustas_detail_sodai.html", GARDEN_AD, "house", village)
        self.assertEqual(item["city"], "")
        self.assertEqual(run_pipelines(spider("house"), item)["city"], "Daubėnai")

    def test_a_bare_town_in_the_place_row_is_passed_on(self) -> None:
        self.assertEqual(plot()["city"], "Kretinga")

    def test_the_item_passes_the_listing_pipelines(self) -> None:
        out = run_pipelines(spider("house"), garden())
        self.assertEqual(out["price"], 34500.0)
        self.assertEqual(out["currency"], "EUR")
        self.assertEqual(out["year_built"], 2018)
        self.assertEqual(out["property_type"], "house")

    def test_a_house_page_with_no_price_gives_none_not_a_guess(self) -> None:
        item = detail_item(
            "savasbustas_detail_sodai.html",
            GARDEN_AD,
            "house",
            lambda m: re.sub(r'(listing-header__price">)[^<]*', r"\1", m),
        )
        self.assertIsNone(item.get("price"))

    def test_page_without_a_listing_yields_nothing(self) -> None:
        for target in ("house", "plot"):
            response = make_response(GARDEN_AD, "<html><body>Puslapis nerastas</body></html>")
            self.assertEqual(list(spider(target).parse_detail(response)), [])

    def test_the_raw_data_keeps_the_pages_fact_rows_and_the_category(self) -> None:
        raw = garden()["raw_data"]
        self.assertEqual(raw["category"], "Sodai")
        self.assertEqual(raw["facts"]["Žemės paskirtis"], "Sodininkų bendrija")
        self.assertEqual(raw["facts"]["Tipas"], "Sodo namelis su sklypu")
        self.assertEqual(raw["listing_id"], "756")
        self.assertEqual(raw["published"], "2026-11-11")
        self.assertIn("Šulinys", raw["features"])


class IdentityTest(unittest.TestCase):
    def test_the_same_object_on_the_site_twice_keeps_each_ads_own_id(self) -> None:
        # The Daubėnai house is three records (756, 132, 130), the Kopų plot two (174, 310), each
        # under its own address and "Skelbimo ID". The app's dedup joins them; the spider does not.
        self.assertEqual(
            [garden()["source_id"], house()["source_id"], homestead()["source_id"]],
            ["756", "132", "130"],
        )
        twin = detail_item("savasbustas_detail_plot_twin.html", PLOT_TWIN_AD, "plot")
        self.assertEqual([plot()["source_id"], twin["source_id"]], ["174", "310"])
        self.assertEqual(twin["url"], PLOT_TWIN_AD)
        self.assertEqual(twin["price"], 19200)  # the twin's own price
        self.assertEqual(plot()["price"], 17900)

    def test_the_id_is_the_pages_not_the_address(self) -> None:
        markup = read_fixture("savasbustas_detail_sodai.html")
        item = list(spider("house").parse_detail(make_response(BASE + "/objektas/other", markup)))[
            0
        ]
        self.assertEqual(item["source_id"], "756")

    def test_a_page_with_no_id_of_its_own_is_not_stored(self) -> None:
        markup = re.sub(r"Skelbimo ID: \d+", "", read_fixture("savasbustas_detail_sodai.html"))
        sp = spider("house")
        with self.assertLogs("savasbustas", "WARNING"):
            self.assertEqual(list(sp.parse_detail(make_response(GARDEN_AD, markup))), [])


class StatusTest(unittest.TestCase):
    def test_an_ad_with_no_badge_carries_no_marks(self) -> None:
        item = garden()
        self.assertEqual(item["_status_marks"], [])
        self.assertIsNone(availability(item["_status_marks"]))

    def test_the_reserved_badge_goes_on_as_a_mark(self) -> None:
        item = detail_item("savasbustas_detail_reserved.html", RESERVED_AD, "house", in_kretinga)
        self.assertEqual(item["_status_marks"], ["Rezervuota"])
        self.assertEqual(availability(item["_status_marks"]), Availability.RESERVED)

    def test_a_sold_badge_is_read_the_same_way(self) -> None:
        # The ad page's badge for a sold ad was never seen; the list shows "Parduota" in the
        # same `card__status` place, and the badge element is the reserved one's.
        item = detail_item(
            "savasbustas_detail_reserved.html",
            RESERVED_AD,
            "house",
            lambda m: in_kretinga(m).replace(
                '<span class="badge listing-status-badge">Rezervuota</span>',
                '<span class="badge listing-status-badge">Parduota</span>',
            ),
        )
        self.assertEqual(availability(item["_status_marks"]), Availability.SOLD)

    def test_the_similar_ads_block_is_not_the_ads_status(self) -> None:
        # The page carries a sold card among its similar ads ("Parduota") under the header.
        markup = in_kretinga(read_fixture("savasbustas_detail_reserved.html"))
        self.assertIn('card__status card__status--sold">Parduota<', markup)
        item = detail_item(
            "savasbustas_detail_reserved.html",
            RESERVED_AD,
            "house",
            lambda m: in_kretinga(m).replace(
                '<span class="badge listing-status-badge">Rezervuota</span>', ""
            ),
        )
        self.assertEqual(item["_status_marks"], [])


class PlotTest(unittest.TestCase):
    def test_plot_fields(self) -> None:
        item = plot()
        self.assertEqual(item["property_type"], "plot")
        self.assertEqual(item["listing_type"], "sale")
        self.assertEqual(item["source_id"], "174")
        self.assertEqual(item["url"], PLOT_AD)
        self.assertEqual(item["title"], "Sklypas, Kopų g.")
        self.assertEqual(item["price"], 17900)
        self.assertEqual(item["plot_area_ares"], 8.95)
        self.assertEqual(item["city"], "Kretinga")  # the page's own "Vietovė"
        self.assertEqual(item["address"], "Kopų g., Kretingos r. sav.")
        self.assertEqual(item["raw_data"]["land_purpose"], "Namų valda")
        self.assertEqual(item["latitude"], 55.914452)
        self.assertEqual(item["longitude"], 21.1170664)
        for field in BUILDING_FIELDS:
            self.assertNotIn(field, item)
        self.assertEqual(len(item["photo_urls"]), 4)

    def test_a_plot_page_without_a_feature_list_claims_no_utilities(self) -> None:
        # "no utilities key" means the page has no structured field to ask
        raw = plot()["raw_data"]
        self.assertNotIn("utilities", raw)
        self.assertNotIn("features", raw)

    def test_a_plot_page_with_a_feature_list_names_the_utilities(self) -> None:
        markup = read_fixture("savasbustas_detail_plot.html").replace(
            "</div>\n<aside",
            '<ul class="listing-features__list"><li class="listing-features__item">'
            '<span class="listing-features__label">Elektra</span></li>'
            '<li class="listing-features__item"><span class="listing-features__label">'
            "Geras privažiavimas</span></li></ul></div>\n<aside",
            1,
        )
        item = list(spider("plot").parse_detail(make_response(PLOT_AD, markup)))[0]
        self.assertEqual(item["raw_data"]["features"], ["Elektra", "Geras privažiavimas"])
        self.assertEqual(item["raw_data"]["utilities"], ["Elektra"])

    def test_hectares_are_ares_times_a_hundred(self) -> None:
        markup = (
            read_fixture("savasbustas_detail_plot.html")
            .replace("Sklypo plotas (a)", "Sklypo plotas (ha)")
            .replace("8.95 a", "1.25 ha")
        )
        item = list(spider("plot").parse_detail(make_response(PLOT_AD, markup)))[0]
        self.assertEqual(item["plot_area_ares"], 125)

    def test_the_item_passes_the_listing_pipelines(self) -> None:
        out = run_pipelines(spider("plot"), plot())
        self.assertEqual(out["price"], 17900.0)
        self.assertEqual(out["property_type"], "plot")


if __name__ == "__main__":
    unittest.main()
