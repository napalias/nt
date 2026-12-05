"""Ortus NT spider against saved pages (no network).

    bash scripts/wt.sh scrapers python -m unittest discover -s tests -p "test_spider_ortusnt.py"

The fixtures are real pages, trimmed and redacted (tests/fixtures/README.md). The agency has no
ad in Kretinga district that is a house, and the one plot for sale is the only ad of its kind, so
some tests rewrite a saved page (the district of the Klaipeda-district house, the kind heading):
each says so.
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
from realestate_spiders.spiders.listings.ortusnt import OrtusntSpider, in_scan_area

KRETINGOS_M = "https://www.ortusnt.lt/state/kretingos-m/"
KRETINGOS_R = "https://www.ortusnt.lt/state/kretingos-r/"
KLAIPEDOS_R = "https://www.ortusnt.lt/state/klaipedos-r/"
ADS = "https://www.ortusnt.lt/property/"
PLOT_URL = ADS + "zemes-ukio-paskirties-sklypas-lazdininku-k-sausdravu-g/"
SOLD_PLOT_URL = ADS + "parduodamas-6-aru-sklypas-kretingoje-sb-zemaitija-salia-tvenkinio/"
HOUSE_URL = ADS + "parduodamas-murinis-sodo-namas-su-nauju-stogu-ir-581-a-sklypu-dercekliuose/"
SODYBA_URL = ADS + "parduodama-sodyba-klaipedos-rajone/"
BUILDING_FIELDS = ("area_sqm", "rooms", "year_built", "total_floors", "building_type")


def spider(target=None, **kwargs) -> OrtusntSpider:
    return make_spider(OrtusntSpider, **({"target": target} if target else {}), **kwargs)


def parse_index(
    sp, fixture="ortusnt_index_kretingos_r.html", page=1, index_url=KRETINGOS_R, markup=None
):
    markup = markup or read_fixture(fixture)
    response = make_response(index_url, markup, index_url=index_url, page=page)
    return list(sp.parse_index(response))


def in_kretinga(markup: str) -> str:
    """The Klaipeda-district house and sodyba, moved to Kretinga district: the site names the
    district in the address ("... Klaipėdos rajono savivaldybė ...") and in its "Apskritis/Šalis"
    row ("Žiaukų k., Klaipėdos r.")."""
    return markup.replace("Klaipėdos rajono savivaldybė", "Kretingos rajono savivaldybė").replace(
        "Klaipėdos r.</span>", "Kretingos r.</span>"
    )


def as_kind(markup: str, kind: str | None) -> str:
    """A saved ad page under another "Objekto tipas", or with none."""
    row = re.search(r'(<li class="prop_type">.*?<span>)([^<]*)(</span>)', markup, re.S)
    assert row, "no prop_type row"
    if kind is None:
        return markup.replace(re.search(r'<li class="prop_type">.*?</li>', markup, re.S)[0], "")
    return markup.replace(row[0], f"{row[1]}{kind}{row[3]}")


def detail(url, fixture, target, markup=None):
    markup = markup if markup is not None else read_fixture(fixture)
    sp = spider(target)
    return sp, list(sp.parse_detail(make_response(url, markup)))


def one(url, fixture, target, markup=None):
    sp, items = detail(url, fixture, target, markup)
    assert len(items) == 1, items
    return items[0]


def plot():
    return one(PLOT_URL, "ortusnt_detail_plot.html", "plot")


def sold_plot():
    return one(SOLD_PLOT_URL, "ortusnt_detail_plot_sold.html", "plot")


def house():
    markup = in_kretinga(read_fixture("ortusnt_detail_house.html"))
    return one(HOUSE_URL, None, "house", markup)


def sodyba():
    markup = in_kretinga(read_fixture("ortusnt_detail_sodyba_sold.html"))
    return one(SODYBA_URL, None, "house", markup)


class StartTest(unittest.TestCase):
    def test_uses_the_shared_base(self) -> None:
        self.assertTrue(issubclass(OrtusntSpider, ListingSpider))

    def test_both_scans_walk_the_sites_own_kretinga_lists(self) -> None:
        # The site tags every ad with a place ("state"): Kretingos m. and Kretingos r. (which holds
        # the villages, Lazdininkai among them). One list holds houses and plots, so both scans
        # walk both lists and the ad page's own kind decides.
        source = get_source("ortusnt")
        for target in ("house", "plot"):
            with self.subTest(target=target):
                sp = spider(target)
                self.assertEqual(sp.target, target)
                self.assertEqual([r.url for r in collect_start(sp)], [KRETINGOS_M, KRETINGOS_R])
                self.assertEqual(source.target(target).start_urls, (KRETINGOS_M, KRETINGOS_R))
        self.assertEqual(spider().target, "house")
        self.assertEqual(spider().region, "kretinga")
        self.assertEqual(spider(max_pages="1").max_pages, 1)

    def test_pages_are_a_path_not_a_query(self) -> None:
        sp = spider()
        self.assertEqual(sp.page_url(KRETINGOS_R, 1), KRETINGOS_R)
        self.assertEqual(sp.page_url(KRETINGOS_R, 2), KRETINGOS_R + "page/2/")
        self.assertEqual(sp.page_url(KRETINGOS_R.rstrip("/"), 3), KRETINGOS_R + "page/3/")

    def test_no_browser_is_started(self) -> None:
        handlers = OrtusntSpider.custom_settings["DOWNLOAD_HANDLERS"]
        for scheme in ("http", "https"):
            self.assertNotIn("playwright", handlers[scheme].lower())

    def test_polite_settings(self) -> None:
        self.assertGreaterEqual(OrtusntSpider.custom_settings["DOWNLOAD_DELAY"], 3)
        self.assertEqual(OrtusntSpider.custom_settings["CONCURRENT_REQUESTS_PER_DOMAIN"], 1)


class IndexTest(unittest.TestCase):
    def test_every_card_gets_one_detail_request(self) -> None:
        sp = spider("plot")
        details, _ = split_requests(sp, parse_index(sp))
        self.assertEqual([r.url for r in details], [PLOT_URL])
        self.assertEqual(sp.crawler.stats.get_value("nt/links_seen"), 1)
        self.assertEqual(sp.crawler.stats.get_value("nt/links_skipped"), 0)

    def test_a_list_that_shows_its_count_and_has_no_pager_ends_the_walk(self) -> None:
        # "1 Objektas" and the one card: the count is reached. The site draws no pager for one
        # page (both Kretinga lists and Šilutė's, saved 2026-12-05, have none).
        for fixture, index_url, url in (
            ("ortusnt_index_kretingos_r.html", KRETINGOS_R, PLOT_URL),
            ("ortusnt_index_kretingos_m.html", KRETINGOS_M, SOLD_PLOT_URL),
        ):
            with self.subTest(fixture=fixture):
                sp = spider("plot")
                details, pages = split_requests(sp, parse_index(sp, fixture, index_url=index_url))
                self.assertEqual([r.url for r in details], [url])
                self.assertEqual(pages, [])
                self.assertEqual(walk_ends(sp), {"ended": 1})

    def test_a_count_not_yet_reached_asks_for_the_next_page(self) -> None:
        markup = read_fixture("ortusnt_index_kretingos_r.html").replace("1 Objektas", "2 Objektai")
        sp = spider("plot")
        _, pages = split_requests(sp, parse_index(sp, markup=markup))
        self.assertEqual([r.url for r in pages], [KRETINGOS_R + "page/2/"])
        self.assertEqual(pages[0].meta["page"], 2)
        self.assertEqual(walk_ends(sp), {})

    def test_a_page_with_neither_count_nor_pager_says_nothing(self) -> None:
        markup = re.sub(
            r'<div class="listing-tabs[^>]*>[^<]*</div>',
            "",
            read_fixture("ortusnt_index_kretingos_r.html"),
        )
        sp = spider("plot")
        _, pages = split_requests(sp, parse_index(sp, markup=markup))
        self.assertEqual(len(pages), 1)
        self.assertEqual(walk_ends(sp), {})

    def test_a_list_with_no_cards_is_an_empty_walk_never_a_complete_one(self) -> None:
        for markup in (
            "<html><body>nothing</body></html>",
            '<html><body><div class="listing-tabs flex-grow-1">0 Objektų</div>'
            '<div class="listing-view grid-view"></div></body></html>',
        ):
            sp = spider("plot")
            self.assertEqual(parse_index(sp, markup=markup), [])
            self.assertEqual(walk_ends(sp), {"empty": 1})
            # No empty list of the site was ever saved, so its words for "nothing" are unknown.
            self.assertIsNone(sp.crawler.stats.get_value("nt/walks_none_listed"))
            self.assertFalse(sp.site_says_none(make_response(KRETINGOS_R, markup)))

    def test_page_one_of_a_paged_list_asks_for_page_two(self) -> None:
        sp = spider()
        details, pages = split_requests(
            sp, parse_index(sp, "ortusnt_index_pager_p1.html", index_url=KLAIPEDOS_R)
        )
        self.assertEqual([r.url for r in pages], [KLAIPEDOS_R + "page/2/"])
        self.assertEqual(walk_ends(sp), {})
        # two cards have an empty address (followed), one names Klaipėdos rajono savivaldybė
        self.assertEqual(len(details), 2)

    def test_the_last_page_is_the_active_one_with_no_later_page(self) -> None:
        sp = spider()
        _, pages = split_requests(
            sp, parse_index(sp, "ortusnt_index_pager_p3.html", page=3, index_url=KLAIPEDOS_R)
        )
        self.assertEqual(pages, [])
        self.assertEqual(walk_ends(sp), {"ended": 1})

    def test_the_active_page_must_be_the_page_asked_for(self) -> None:
        sp = spider()
        parse_index(sp, "ortusnt_index_pager_p3.html", page=2, index_url=KLAIPEDOS_R)
        self.assertNotIn("ended", walk_ends(sp))

    def test_page_one_served_again_for_page_two_is_not_complete(self) -> None:
        sp = spider()
        parse_index(sp, "ortusnt_index_pager_p1.html", index_url=KLAIPEDOS_R)
        parse_index(sp, "ortusnt_index_pager_p1.html", page=2, index_url=KLAIPEDOS_R)
        self.assertEqual(walk_ends(sp), {"failed": 1})

    def test_max_pages_stops_the_walk(self) -> None:
        sp = spider(max_pages="1")
        _, pages = split_requests(
            sp, parse_index(sp, "ortusnt_index_pager_p1.html", index_url=KLAIPEDOS_R)
        )
        self.assertEqual(pages, [])
        self.assertEqual(walk_ends(sp), {"cut": 1})

    def test_a_card_in_another_district_is_seen_but_not_followed(self) -> None:
        # The lists are the site's own Kretinga filter, so this should not happen; the card's own
        # address is checked anyway.
        sp = spider()
        parse_index(sp, "ortusnt_index_pager_p1.html", index_url=KLAIPEDOS_R)
        self.assertEqual(sp.crawler.stats.get_value("nt/links_seen"), 3)
        self.assertEqual(sp.crawler.stats.get_value("nt/links_skipped"), 1)

    def test_a_card_with_no_address_is_followed(self) -> None:
        # Several of the agency's cards have an empty address: the list is the district filter.
        markup = re.sub(
            r'(<address class="item-address">)[^<]*(</address>)',
            r"\1\2",
            read_fixture("ortusnt_index_kretingos_r.html"),
        )
        sp = spider("plot")
        details, _ = split_requests(sp, parse_index(sp, markup=markup))
        self.assertEqual([r.url for r in details], [PLOT_URL])


class KindTest(unittest.TestCase):
    """Both scans walk the same lists; the ad page's own "Objekto tipas" says what it is. The
    site's filter offers Butai, Namai, Namo dalis, Patalpos, Sklypai and Sodybos; an ad page of
    Sklypai, Namai and Sodybos was read (2026-12-05)."""

    def read_as(self, kind, target):
        markup = as_kind(in_kretinga(read_fixture("ortusnt_detail_house.html")), kind)
        return detail(HOUSE_URL, None, target, markup)

    def test_the_house_scan_takes_the_house_kinds(self) -> None:
        for kind in ("Namai", "Sodybos", "Namo dalis"):
            with self.subTest(kind=kind):
                _, items = self.read_as(kind, "house")
                self.assertEqual([i["property_type"] for i in items], ["house"])

    def test_the_house_scan_skips_what_is_not_a_house_without_a_word(self) -> None:
        for kind in ("Sklypai", "Butai", "Patalpos"):
            with self.subTest(kind=kind), self.assertNoLogs("ortusnt", "WARNING"):
                sp, items = self.read_as(kind, "house")
                self.assertEqual(items, [])
                self.assertEqual(sp.crawler.stats.get_value("nt/details_skipped"), 1)

    def test_the_plot_scan_takes_plots_only(self) -> None:
        _, items = self.read_as("Sklypai", "plot")
        self.assertEqual([i["property_type"] for i in items], ["plot"])
        for kind in ("Namai", "Sodybos", "Namo dalis", "Butai", "Patalpos"):
            with self.subTest(kind=kind), self.assertNoLogs("ortusnt", "WARNING"):
                sp, items = self.read_as(kind, "plot")
                self.assertEqual(items, [])
                self.assertEqual(sp.crawler.stats.get_value("nt/details_skipped"), 1)

    def test_a_kind_the_spider_was_never_shown_is_an_error_not_a_guess(self) -> None:
        # An error makes the run partial on /scans, so a person adds the kind.
        for target in ("house", "plot"):
            with self.subTest(target=target):
                with self.assertLogs("ortusnt", "ERROR") as logs:
                    _, items = self.read_as("Garažai", target)
                self.assertEqual(items, [])
                self.assertIn("Garažai", logs.output[0])
                self.assertIn(HOUSE_URL, logs.output[0])

    def test_two_kinds_on_one_ad_that_do_not_agree_are_an_error(self) -> None:
        with self.assertLogs("ortusnt", "ERROR"):
            _, items = self.read_as("Namai, Sklypai", "house")
        self.assertEqual(items, [])

    def test_an_ad_page_that_names_no_kind_is_an_error_too(self) -> None:
        for target in ("house", "plot"):
            with self.subTest(target=target):
                with self.assertLogs("ortusnt", "ERROR"):
                    _, items = self.read_as(None, target)
                self.assertEqual(items, [])

    def test_the_type_row_decides_not_the_title(self) -> None:
        # The saved sodyba is headed "Parduodamas žemės ūkio paskirties sklypas ..." and typed
        # "Sodybos" (it has rooms and a build year): the type row is the site's own word.
        item = sodyba()
        self.assertTrue(item["title"].startswith("Parduodamas žemės ūkio paskirties sklypas"))
        self.assertEqual(item["property_type"], "house")
        _, items = detail(
            SODYBA_URL, None, "plot", in_kretinga(read_fixture("ortusnt_detail_sodyba_sold.html"))
        )
        self.assertEqual(items, [])


class DistrictTest(unittest.TestCase):
    def test_an_ad_in_another_district_is_skipped_with_no_word(self) -> None:
        for fixture, url, target in (
            ("ortusnt_detail_house.html", HOUSE_URL, "house"),
            ("ortusnt_detail_sodyba_sold.html", SODYBA_URL, "house"),
        ):
            with self.subTest(fixture=fixture), self.assertNoLogs("ortusnt", "WARNING"):
                sp, items = detail(url, fixture, target)
                self.assertEqual(items, [])
                self.assertEqual(sp.crawler.stats.get_value("nt/details_skipped"), 1)

    def test_an_empty_address_is_judged_by_the_apskritis_row(self) -> None:
        # The saved sodyba page has an empty address and "Žiaukų k., Klaipėdos r." in the row.
        markup = read_fixture("ortusnt_detail_sodyba_sold.html")
        self.assertIn("Žiaukų k., Klaipėdos r.", markup)
        self.assertEqual(detail(SODYBA_URL, None, "house", markup)[1], [])
        item = sodyba()
        self.assertEqual(item["city"], "")  # "Žiaukų k." is the genitive, not the village's name
        self.assertEqual(item["municipality"], "Kretingos r. sav.")

    def test_only_the_word_kretingos_is_the_scan_area(self) -> None:
        for name in ("Kretingos rajono", "Kretingos r.", "Kretingos", " kretingos r. sav."):
            with self.subTest(name=name):
                self.assertTrue(in_scan_area(name))
        # Kretingale is a village of Klaipeda district; "Kretinga" alone is not the district.
        for name in ("Kretingalės", "Kretingalės rajono", "Kretinga", "Klaipėdos rajono", ""):
            with self.subTest(name=name):
                self.assertFalse(in_scan_area(name))

    def test_a_district_that_only_starts_like_kretingos_is_skipped(self) -> None:
        # The saved house page, its district swapped by hand for a made-up "Kretingalės" one.
        markup = read_fixture("ortusnt_detail_house.html").replace(
            "Klaipėdos rajono savivaldybė", "Kretingalės rajono savivaldybė"
        )
        sp, items = detail(HOUSE_URL, None, "house", markup)
        self.assertEqual(items, [])
        self.assertEqual(sp.crawler.stats.get_value("nt/details_skipped"), 1)

    def test_a_card_in_kretingale_is_seen_but_not_followed(self) -> None:
        # The saved Kretinga district list, its card's district swapped by hand.
        markup = read_fixture("ortusnt_index_kretingos_r.html").replace(
            "Kretingos rajono savivaldybė", "Kretingalės rajono savivaldybė"
        )
        sp = spider("plot")
        details, _ = split_requests(sp, parse_index(sp, markup=markup))
        self.assertEqual(details, [])
        self.assertEqual(sp.crawler.stats.get_value("nt/links_skipped"), 1)

    def test_an_ad_naming_kretinga_district_is_taken(self) -> None:
        for item in (plot(), sold_plot(), house()):
            self.assertEqual(item["municipality"], "Kretingos r. sav.")


class PlotTest(unittest.TestCase):
    def test_plot_fields(self) -> None:
        item = plot()
        self.assertEqual(item["source"], "ortusnt")
        self.assertEqual(item["source_id"], "400")
        self.assertEqual(item["url"], PLOT_URL)
        self.assertEqual(item["title"], "Žemės ūkio paskirties sklypas Lazdininkų k., Sausdravų g.")
        self.assertEqual(item["property_type"], "plot")
        self.assertEqual(item["listing_type"], "sale")
        self.assertEqual(item["price"], 24500)  # "24,500€": a comma that groups thousands
        self.assertEqual(item["plot_area_ares"], 153.0)  # "153 a"
        for field in BUILDING_FIELDS:
            self.assertIsNone(item.get(field), field)
        self.assertEqual(item["raw_data"]["kind"], "Sklypai")
        self.assertEqual(item["raw_data"]["facts"]["Sklypo plotas"], "153 a")
        self.assertNotIn("utilities", item["raw_data"])  # no structured feature field

    def test_the_address_names_the_place_and_the_district(self) -> None:
        item = plot()
        self.assertEqual(item["address"], "Sausdravų g., Lazdininkai, Kretingos r. sav.")
        self.assertEqual(item["city"], "Lazdininkai")
        self.assertEqual(item["municipality"], "Kretingos r. sav.")

    def test_the_map_pin_is_read_and_checked(self) -> None:
        item = plot()
        self.assertEqual((item["latitude"], item["longitude"]), (55.9980856, 21.2029083))
        self.assertEqual(item["location_precision"], "street")  # "Sausdravų g."

    def test_a_pin_outside_lithuania_is_not_used(self) -> None:
        markup = read_fixture("ortusnt_detail_plot.html").replace(
            '"lat":"55.9980856"', '"lat":"0.5"'
        )
        item = one(PLOT_URL, None, "plot", markup)
        self.assertNotIn("latitude", item)
        self.assertNotIn("location_precision", item)

    def test_a_pin_on_an_address_with_no_street_is_a_city_pin(self) -> None:
        markup = read_fixture("ortusnt_detail_plot.html").replace("Sausdravų g., ", "")
        item = one(PLOT_URL, None, "plot", markup)
        self.assertEqual(item["location_precision"], "city")

    def test_photos_are_the_ads_own_unique_absolute_urls(self) -> None:
        photos = plot()["photo_urls"]
        self.assertEqual(len(photos), 2)
        self.assertEqual(len(set(photos)), 2)
        self.assertTrue(
            all(u.startswith("https://www.ortusnt.lt/wp-content/uploads/") for u in photos)
        )
        # the similar-ads card at the bottom of the page has its own thumbnail
        self.assertFalse(any("592x444" in u for u in photos))

    def test_the_description_is_the_listings_own_text(self) -> None:
        text = plot()["description"]
        self.assertTrue(text.startswith("Parduodamas 153a žemės ūkio paskirties"))
        self.assertIn("Darbėnų miestelio centras vos už 5km", text)
        self.assertIn("\n", text)

    def test_a_missing_listing_id_is_read_from_the_page_not_guessed(self) -> None:
        markup = re.sub(r'"property_id":"400",', "", read_fixture("ortusnt_detail_plot.html"))
        self.assertEqual(one(PLOT_URL, None, "plot", markup)["source_id"], "400")
        markup = re.sub(r'<input type="hidden" name="listing_id" value="400">', "", markup)
        with self.assertLogs("ortusnt", "WARNING"):
            self.assertEqual(detail(PLOT_URL, None, "plot", markup)[1], [])

    def test_the_item_passes_the_listing_pipelines(self) -> None:
        out = run_pipelines(spider("plot"), plot())
        self.assertEqual(out["price"], 24500.0)
        self.assertEqual(out["currency"], "EUR")
        self.assertEqual(out["plot_area_ares"], 153.0)
        self.assertEqual(out["property_type"], "plot")
        for value in PLACEHOLDERS:
            self.assertNotIn(value, dumped(out))

    def test_a_house_page_on_the_plot_scan_is_skipped(self) -> None:
        sp, items = detail(
            HOUSE_URL, None, "plot", in_kretinga(read_fixture("ortusnt_detail_house.html"))
        )
        self.assertEqual(items, [])

    def test_a_price_the_page_does_not_state_is_none(self) -> None:
        markup = re.sub(
            r"<li>\s*<strong>Kaina:</strong>.*?</li>",
            "",
            read_fixture("ortusnt_detail_plot.html"),
            flags=re.S,
        )
        self.assertIsNone(one(PLOT_URL, None, "plot", markup).get("price"))


class SoldTest(unittest.TestCase):
    def test_the_sold_plot_carries_the_sites_own_mark(self) -> None:
        item = sold_plot()
        self.assertIn("PARDUOTAS", item["_status_marks"])
        self.assertIs(availability(item["_status_marks"]), Availability.SOLD)
        self.assertEqual(item["price"], 16500)
        self.assertEqual(item["plot_area_ares"], 6.0)  # "6a "
        self.assertEqual(
            item["address"], "15, Žibučių g., SB „Žemaitija“, Kretinga, Kretingos r. sav."
        )
        self.assertEqual(item["city"], "Kretinga")

    def test_a_for_sale_ad_is_not_marked_by_the_sold_card_below_it(self) -> None:
        # The saved for-sale plot page ends with a similar-ads card marked PARDUOTAS.
        markup = read_fixture("ortusnt_detail_plot.html")
        self.assertIn("PARDUOTAS", markup)
        item = plot()
        self.assertIsNone(availability(item["_status_marks"]))
        self.assertNotIn("PARDUOTAS", dumped(item))

    def test_the_status_row_of_a_for_sale_house_is_not_a_sold_mark(self) -> None:
        item = house()
        self.assertEqual(item["_status_marks"], ["Naujas skelbimas", "Parduodama"])
        self.assertIsNone(availability(item["_status_marks"]))

    def test_a_reserved_mark_is_passed_on(self) -> None:
        markup = in_kretinga(read_fixture("ortusnt_detail_house.html")).replace(
            "<span>Naujas skelbimas, Parduodama</span>", "<span>REZERVUOTAS</span>"
        )
        item = one(HOUSE_URL, None, "house", markup)
        self.assertIs(availability(item["_status_marks"]), Availability.RESERVED)

    def test_the_sold_ad_is_sold_on_the_house_scan_too(self) -> None:
        self.assertIs(availability(sodyba()["_status_marks"]), Availability.SOLD)


class RentalTest(unittest.TestCase):
    """The agency also rents out. No rental ad was seen on the site (2026-12-05): the pages below
    are the saved for-sale house page EDITED BY HAND, its "Parduodama" label and status word
    swapped for a rental one, because the theme has a rent status and the site's own words are
    not known. Every word starting with "nuom" or "išnuomoj" (any case) is a rental;
    "Išnuomota" (let) is not one, it stays a sold mark."""

    def rental_page(self, word, where):
        base = in_kretinga(read_fixture("ortusnt_detail_house.html"))
        label = "                Parduodama\n            </a>"
        row = "<span>Naujas skelbimas, Parduodama</span>"
        self.assertIn(label, base)
        self.assertIn(row, base)
        if where in ("label", "both"):
            base = base.replace(label, f"                {word}\n            </a>", 1)
        if where in ("row", "both"):
            base = base.replace(row, f"<span>Naujas skelbimas, {word}</span>", 1)
        return base

    def test_a_rental_in_the_status_row_is_skipped_and_counted(self) -> None:
        for word in ("Nuomojama", "Nuomai", "NUOMOJAMA"):
            with self.subTest(word=word), self.assertNoLogs("ortusnt", "WARNING"):
                sp, items = detail(HOUSE_URL, None, "house", self.rental_page(word, "row"))
                self.assertEqual(items, [])
                self.assertEqual(sp.crawler.stats.get_value("nt/details_skipped"), 1)

    def test_a_property_being_let_is_a_rental_too(self) -> None:
        # "Išnuomojama" (being let) is the commonest rental word; "Išnuomota" (let) is not one.
        for word in ("Išnuomojama", "Išnuomojamas", "IŠNUOMOJAMA"):
            for where in ("row", "label"):
                with self.subTest(word=word, where=where), self.assertNoLogs("ortusnt", "WARNING"):
                    sp, items = detail(HOUSE_URL, None, "house", self.rental_page(word, where))
                    self.assertEqual(items, [])
                    self.assertEqual(sp.crawler.stats.get_value("nt/details_skipped"), 1)

    def test_a_rental_plot_is_skipped_on_the_plot_scan(self) -> None:
        # The saved for-sale plot page has an empty label block: a rental label put in by hand.
        base = read_fixture("ortusnt_detail_plot.html")
        marker = '<div class="property-labels-wrap">\n                </div>'
        self.assertIn(marker, base)
        label = '<a href="#" class="label-status label">Nuomojama</a>'
        markup = base.replace(marker, f'<div class="property-labels-wrap">{label}</div>', 1)
        sp, items = detail(PLOT_URL, None, "plot", markup)
        self.assertEqual(items, [])
        self.assertEqual(sp.crawler.stats.get_value("nt/details_skipped"), 1)
        self.assertEqual(len(detail(PLOT_URL, None, "plot", base)[1]), 1)

    def test_a_rental_in_a_header_label_is_skipped_and_counted(self) -> None:
        for word in ("Nuomojama", "nuomai"):
            with self.subTest(word=word), self.assertNoLogs("ortusnt", "WARNING"):
                sp, items = detail(HOUSE_URL, None, "house", self.rental_page(word, "label"))
                self.assertEqual(items, [])
                self.assertEqual(sp.crawler.stats.get_value("nt/details_skipped"), 1)

    def test_a_rental_is_skipped_once_not_twice(self) -> None:
        sp, items = detail(HOUSE_URL, None, "house", self.rental_page("Nuomojama", "both"))
        self.assertEqual(items, [])
        self.assertEqual(sp.crawler.stats.get_value("nt/details_skipped"), 1)

    def test_a_let_ad_is_still_a_sold_mark_not_a_skipped_rental(self) -> None:
        sp, items = detail(HOUSE_URL, None, "house", self.rental_page("Išnuomota", "row"))
        self.assertEqual(len(items), 1)
        self.assertIs(availability(items[0]["_status_marks"]), Availability.SOLD)
        self.assertIsNone(sp.crawler.stats.get_value("nt/details_skipped"))

    def test_the_for_sale_pages_are_untouched(self) -> None:
        self.assertEqual(house()["listing_type"], "sale")
        self.assertEqual(plot()["listing_type"], "sale")


class HouseTest(unittest.TestCase):
    def test_house_fields(self) -> None:
        item = house()
        self.assertEqual(item["source_id"], "19531")
        self.assertEqual(item["url"], HOUSE_URL)
        self.assertEqual(item["property_type"], "house")
        self.assertEqual(item["listing_type"], "sale")
        self.assertEqual(item["price"], 47000)
        self.assertEqual(item["area_sqm"], 83.69)  # "83.69 m2": a dot is this site's decimal
        self.assertEqual(item["plot_area_ares"], 5.81)  # "5.81 a"
        self.assertIsNone(item.get("rooms"))  # "Miegamasis: 2" is bedrooms, not rooms
        self.assertIsNone(item.get("year_built"))  # no "Statybos metai" row on this ad
        self.assertEqual(item["raw_data"]["kind"], "Namai")
        self.assertEqual((item["latitude"], item["longitude"]), (55.5817719, 21.2639024))

    def test_sodyba_with_rooms_and_a_build_year(self) -> None:
        item = sodyba()
        self.assertEqual(item["source_id"], "18285")
        self.assertEqual(item["price"], 49500)
        self.assertEqual(item["area_sqm"], 42)
        self.assertEqual(item["plot_area_ares"], 60)
        self.assertEqual(item["rooms"], 2)
        self.assertEqual(item["year_built"], 2023)

    def test_description_has_the_facts_and_not_the_agencys_pitch(self) -> None:
        text = house()["description"]
        self.assertIn("Sklypo plotas – 5,81 a.", text)
        self.assertIn("Statybos metai – 1998 m.", text)
        self.assertNotIn("Planuojate parduoti", text)
        self.assertNotIn("Mūsų partneriai", text)

    def test_the_new_construction_label_is_read(self) -> None:
        markup = in_kretinga(read_fixture("ortusnt_detail_house.html")).replace(
            "<span>Naujas skelbimas, Parduodama</span>", "<span>Naujos statybos, Parduodama</span>"
        )
        self.assertIs(one(HOUSE_URL, None, "house", markup)["is_new_construction"], True)
        self.assertNotIn("is_new_construction", house())

    def test_the_item_passes_the_listing_pipelines(self) -> None:
        out = run_pipelines(spider("house"), house())
        self.assertEqual(out["price"], 47000.0)
        self.assertEqual(out["area_sqm"], 83.69)


class NoContactTest(unittest.TestCase):
    ITEMS = (plot, sold_plot, house, sodyba)

    def test_the_fixtures_carry_the_redacted_agent_box_and_phone_lines(self) -> None:
        # So the next test has teeth: the pages do hold a contact where the spider must not look.
        for fixture in (
            "ortusnt_detail_plot.html",
            "ortusnt_detail_plot_sold.html",
            "ortusnt_detail_house.html",
            "ortusnt_detail_sodyba_sold.html",
        ):
            with self.subTest(fixture=fixture):
                markup = read_fixture(fixture)
                self.assertIn("Agentas Pavardenis", markup)
                self.assertIn("+370 600 00000", markup)
        self.assertIn("Skambinkite +370 600 00000", read_fixture("ortusnt_detail_plot.html"))
        self.assertIn("Tel. +370 600 00000", read_fixture("ortusnt_detail_house.html"))

    def test_no_contact_data_reaches_the_item(self) -> None:
        for make in self.ITEMS:
            with self.subTest(item=make.__name__):
                blob = dumped(make())
                for value in PLACEHOLDERS:
                    self.assertNotIn(value, blob)
                self.assertNotRegex(blob, r"\+370|@|tel[.:]|Tel\.|Skambinkite|Pavardenis|agent")

    def test_the_items_pass_the_scrub_with_no_contact_left(self) -> None:
        for make, target in ((plot, "plot"), (house, "house")):
            out = run_pipelines(spider(target), make())
            for value in PLACEHOLDERS:
                self.assertNotIn(value, dumped(out))


class PageWithoutListingTest(unittest.TestCase):
    def test_page_without_a_listing_yields_nothing(self) -> None:
        for target in ("house", "plot"):
            with self.assertLogs("ortusnt", "WARNING"):
                sp, items = detail(ADS + "x/", None, target, "<html><body>403</body></html>")
            self.assertEqual(items, [])

    def test_an_index_page_is_not_an_ad(self) -> None:
        with self.assertLogs("ortusnt", "WARNING"):
            _, items = detail(ADS + "x/", "ortusnt_index_kretingos_r.html", "plot")
        self.assertEqual(items, [])


if __name__ == "__main__":
    unittest.main()
