"""NT Komanda spider against saved pages (no network).

    bash scripts/wt.sh scrapers python -m unittest discover -s tests -p "test_spider_ntkomanda.py"

The fixtures are real pages, trimmed and redacted (tests/fixtures/README.md).
"""

import re
import unittest
from contextlib import contextmanager
from unittest import mock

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
from realestate_spiders.spiders.listings import ntkomanda
from realestate_spiders.spiders.listings.base import ListingSpider
from realestate_spiders.spiders.listings.ntkomanda import NtkomandaSpider

HOUSES_URL = "https://ntkomanda.lt/paieska/namai-kotedzai"
PLOTS_URL = "https://ntkomanda.lt/paieska/sklypai"
DARBENAI = "https://ntkomanda.lt/nt/namai-kotedzai/parduodamas-namas-kretingos-raj-darbenuose"
SODO_NAMAS = "https://ntkomanda.lt/nt/namai-kotedzai/parduodamas-namas-su-zemes-skypu-palangoje"
NEMIRSETA = (
    "https://ntkomanda.lt/nt/sklypai/parduodamas-15-a-zemes-sklypas-su-statybos-leidimu-nemirsetoje"
)
BUILDING_FIELDS = ("area_sqm", "rooms", "year_built", "total_floors", "building_type")
# The saved ad pages of a house in Palanga and a plot in Palanga: real pages of the site, the
# only plot and sold-house pages there are (the district has one house and no plot today).
# Reading them takes the site's district gate opened to Palanga.
PALANGA = frozenset({*ntkomanda.DISTRICT_MUNICIPALITIES, "Palangos m. sav."})


def spider(target=None, **kwargs) -> NtkomandaSpider:
    return make_spider(NtkomandaSpider, **({"target": target} if target else {}), **kwargs)


def index_url(target: str) -> str:
    return HOUSES_URL if target == "house" else PLOTS_URL


def parse_index(sp, markup=None, page=1, target="house"):
    fixture = "ntkomanda_index_namai.html" if target == "house" else "ntkomanda_index_sklypai.html"
    response = make_response(
        index_url(target), markup or read_fixture(fixture), index_url=index_url(target), page=page
    )
    return list(sp.parse_index(response))


def with_count(markup: str, old: int, new: int) -> str:
    """The result count the page prints (twice), changed."""
    changed, n = re.subn(
        rf">{old}<!-- --> <!-- -->skelbimai", f">{new}<!-- --> <!-- -->skelbimai", markup
    )
    assert n == 2, n
    return changed


def with_city(markup: str, old: str, new: str) -> str:
    """A listing's `city` in the payload (a JSON string inside a JS string, so quotes escaped)."""
    changed = markup.replace(f'\\"city\\":\\"{old}\\"', f'\\"city\\":\\"{new}\\"')
    changed = changed.replace(f'"city":"{old}"', f'"city":"{new}"')
    assert changed != markup, old
    return changed


@contextmanager
def palanga_open():
    with mock.patch.object(ntkomanda, "DISTRICT_MUNICIPALITIES", PALANGA):
        yield


def detail_item(fixture: str, url: str, target: str, sp=None):
    sp = sp or spider(target)
    items = list(sp.parse_detail(make_response(url, read_fixture(fixture))))
    assert len(items) == 1, items
    return items[0]


def house():
    return detail_item("ntkomanda_detail_house.html", DARBENAI, "house")


def sold_house():
    with palanga_open():
        return detail_item("ntkomanda_detail_sold.html", SODO_NAMAS, "house")


def plot():
    with palanga_open():
        return detail_item("ntkomanda_detail_plot.html", NEMIRSETA, "plot")


class StartTest(unittest.TestCase):
    def test_uses_the_shared_base(self) -> None:
        self.assertTrue(issubclass(NtkomandaSpider, ListingSpider))

    def test_each_scan_walks_its_own_tab(self) -> None:
        source = get_source("ntkomanda")
        for target, url in (("house", HOUSES_URL), ("plot", PLOTS_URL)):
            with self.subTest(target=target):
                sp = spider(target)
                self.assertEqual(sp.target, target)
                self.assertEqual([r.url for r in collect_start(sp)], [url])
                self.assertEqual(source.target(target).start_urls, (url,))
        self.assertEqual(spider().target, "house")
        self.assertEqual(spider().region, "kretinga")
        self.assertEqual(spider(max_pages="1").max_pages, 1)

    def test_no_browser_is_started(self) -> None:
        handlers = NtkomandaSpider.custom_settings["DOWNLOAD_HANDLERS"]
        for scheme in ("http", "https"):
            self.assertNotIn("playwright", handlers[scheme].lower())

    def test_polite_settings(self) -> None:
        self.assertGreaterEqual(NtkomandaSpider.custom_settings["DOWNLOAD_DELAY"], 3)
        self.assertEqual(NtkomandaSpider.custom_settings["CONCURRENT_REQUESTS_PER_DOMAIN"], 1)


class IndexTest(unittest.TestCase):
    """The list page carries every ad of the agency in its Next.js payload (the filter runs in
    the browser), so one request reads the whole tab; only the district's ads are followed."""

    def test_only_the_districts_ad_is_followed(self) -> None:
        sp = spider("house")
        details, pages = split_requests(sp, parse_index(sp))
        self.assertEqual([r.url for r in details], [DARBENAI])
        self.assertEqual(pages, [])
        # Five houses of the agency on the tab; flats and plots in the payload are not its ads.
        self.assertEqual(sp.crawler.stats.get_value("nt/links_seen"), 5)
        self.assertEqual(sp.crawler.stats.get_value("nt/links_skipped"), 4)

    def test_the_town_of_kretinga_is_the_district_too(self) -> None:
        # The site writes the town "Kretingos m. sav." and the rest "Kretingos raj. sav.".
        sp = spider("house")
        markup = with_city(
            read_fixture("ntkomanda_index_namai.html"), "Klaipėdos m. sav.", "Kretingos m. sav."
        )
        details, _ = split_requests(sp, parse_index(sp, markup))
        self.assertEqual(len(details), 2)
        self.assertTrue(details[0].url.endswith("sportininku-g"))

    def test_the_walk_ends_when_the_pages_own_count_is_reached(self) -> None:
        sp = spider("house")
        parse_index(sp)
        self.assertEqual(walk_ends(sp), {"ended": 1})

    def test_a_count_the_walk_did_not_reach_is_not_the_end(self) -> None:
        # The page says 6 ads, the payload holds 5: not the whole list, so the walk goes on.
        sp = spider("house")
        markup = with_count(read_fixture("ntkomanda_index_namai.html"), 5, 6)
        _, pages = split_requests(sp, parse_index(sp, markup))
        self.assertEqual(walk_ends(sp), {})
        self.assertEqual([r.meta["page"] for r in pages], [2])

    def test_a_payload_longer_than_the_count_is_not_the_end_either(self) -> None:
        sp = spider("house")
        parse_index(sp, with_count(read_fixture("ntkomanda_index_namai.html"), 5, 4))
        self.assertEqual(walk_ends(sp), {})

    def test_the_count_is_read_in_every_form_of_the_word(self) -> None:
        for text, expected in (
            ("11 skelbimai", 11),
            ("11 skelbimų", 11),
            ("61 skelbimas", 61),
            ("1<!-- --> <!-- -->skelbimas", 1),
        ):
            with self.subTest(text=text):
                response = make_response(HOUSES_URL, f"<html><body><p>{text}</p></body></html>")
                self.assertEqual(spider("house")._page_count(response), expected)

    def test_a_walk_ends_on_the_declined_count_too(self) -> None:
        sp = spider("house")
        markup = read_fixture("ntkomanda_index_namai.html").replace("skelbimai", "skelbimų")
        parse_index(sp, markup)
        self.assertEqual(walk_ends(sp), {"ended": 1})

    def test_a_count_after_other_words_is_not_a_count(self) -> None:
        response = make_response(HOUSES_URL, "<html><body><p>Rasta 11 skelbimų</p></body></html>")
        self.assertIsNone(spider("house")._page_count(response))

    def test_a_page_with_no_count_says_nothing(self) -> None:
        sp = spider("house")
        markup = read_fixture("ntkomanda_index_namai.html").replace("skelbimai", "ads")
        parse_index(sp, markup)
        self.assertEqual(walk_ends(sp), {})

    def test_two_different_counts_say_nothing(self) -> None:
        sp = spider("house")
        markup = read_fixture("ntkomanda_index_namai.html").replace(
            ">5<!-- --> <!-- -->skelbimai", ">6<!-- --> <!-- -->skelbimai", 1
        )
        parse_index(sp, markup)
        self.assertEqual(walk_ends(sp), {})

    def test_only_the_page_asked_for_can_end_the_walk(self) -> None:
        sp = spider("house")
        parse_index(sp, page=2)
        self.assertNotIn("ended", walk_ends(sp))

    def test_page_one_served_again_for_page_two_is_not_complete(self) -> None:
        sp = spider("house")
        with_wrong_count = with_count(read_fixture("ntkomanda_index_namai.html"), 5, 6)
        parse_index(sp, with_wrong_count)
        parse_index(sp, with_wrong_count, page=2)
        self.assertEqual(walk_ends(sp), {"failed": 1})

    def test_max_pages_stops_a_walk_that_did_not_end(self) -> None:
        sp = spider("house", max_pages="1")
        markup = with_count(read_fixture("ntkomanda_index_namai.html"), 5, 6)
        _, pages = split_requests(sp, parse_index(sp, markup))
        self.assertEqual(pages, [])
        self.assertEqual(walk_ends(sp), {"cut": 1})

    def test_the_plot_tab_without_a_district_plot_is_a_complete_walk(self) -> None:
        # No plot of the agency is in the district today: the walk still ends by the page's own
        # count (3 plots seen, "3 skelbimai"), it is no empty first page.
        sp = spider("plot")
        requests = parse_index(sp, target="plot")
        self.assertEqual(requests, [])
        self.assertEqual(walk_ends(sp), {"ended": 1})
        self.assertEqual(sp.crawler.stats.get_value("nt/links_seen"), 3)
        self.assertEqual(sp.crawler.stats.get_value("nt/links_skipped"), 3)

    def test_a_plot_in_the_district_is_followed(self) -> None:
        sp = spider("plot")
        markup = with_city(
            read_fixture("ntkomanda_index_sklypai.html"), "Palangos m. sav.", "Kretingos raj. sav."
        )
        details, _ = split_requests(sp, parse_index(sp, markup, target="plot"))
        self.assertEqual(len(details), 3)
        self.assertTrue(all("/nt/sklypai/" in r.url for r in details))

    def test_a_page_without_a_payload_is_an_empty_walk(self) -> None:
        for markup in (
            "<html><body>nothing</body></html>",
            '<html><body><script>self.__next_f.push([1,"3:[]\\n"])</script></body></html>',
            '<html><body><script>self.__next_f.push([1,"\\"listings\\":[{broken"])</script>'
            "</body></html>",
        ):
            sp = spider("house")
            self.assertEqual(parse_index(sp, markup), [])
            # Nothing read is never the site's word that the list ended.
            self.assertEqual(walk_ends(sp), {"empty": 1})
            self.assertFalse(sp.site_says_none(make_response(HOUSES_URL, markup)))

    def test_no_empty_page_was_ever_seen_so_none_is_not_claimed(self) -> None:
        sp = spider("house")
        response = make_response(HOUSES_URL, read_fixture("ntkomanda_index_namai.html"))
        self.assertFalse(sp.site_says_none(response))

    def test_a_card_with_no_slug_is_not_a_link(self) -> None:
        markup = read_fixture("ntkomanda_index_namai.html").replace(
            "parduodamas-namas-kretingos-raj-darbenuose", ""
        )
        sp = spider("house")
        details, _ = split_requests(sp, parse_index(sp, markup))
        self.assertEqual(details, [])

    def test_the_card_is_remembered_for_the_ad_page(self) -> None:
        sp = spider("house")
        parse_index(sp)
        item = detail_item("ntkomanda_detail_house.html", DARBENAI, "house", sp)
        self.assertEqual(item["total_floors"], 2)  # floorCount: on the list's payload only
        self.assertNotIn("latitude", item)  # this ad has no pin


class KindTest(unittest.TestCase):
    """The ad page's own breadcrumb says what the object is: "Namai ir sodybos" or "Sklypai"."""

    @staticmethod
    def as_kind(markup: str, kind: str | None) -> str:
        crumb = re.search(
            r'(<nav[^>]*>.*?<a [^>]*href="/paieska/[^"]*">)([^<]+)(</a>)', markup, re.S
        )
        assert crumb
        if kind is None:
            return markup.replace(crumb[0], crumb[1] + crumb[3])
        return markup.replace(crumb[0], crumb[1] + kind + crumb[3])

    def read_as(self, kind, target):
        sp = spider(target)
        markup = self.as_kind(read_fixture("ntkomanda_detail_house.html"), kind)
        return sp, list(sp.parse_detail(make_response(DARBENAI, markup)))

    def test_the_house_scan_takes_the_house_kind(self) -> None:
        _, items = self.read_as("Namai ir sodybos", "house")
        self.assertEqual([i["property_type"] for i in items], ["house"])

    def test_the_plot_scan_skips_a_house_page_without_a_word(self) -> None:
        with self.assertNoLogs("ntkomanda", "WARNING"):
            sp, items = self.read_as("Namai ir sodybos", "plot")
        self.assertEqual(items, [])
        self.assertEqual(sp.crawler.stats.get_value("nt/details_skipped"), 1)

    def test_the_house_scan_skips_a_plot_page_without_a_word(self) -> None:
        sp = spider("house")
        with palanga_open(), self.assertNoLogs("ntkomanda", "WARNING"):
            items = list(
                sp.parse_detail(
                    make_response(NEMIRSETA, read_fixture("ntkomanda_detail_plot.html"))
                )
            )
        self.assertEqual(items, [])
        self.assertEqual(sp.crawler.stats.get_value("nt/details_skipped"), 1)

    def test_a_kind_the_spider_was_never_shown_is_an_error_not_a_guess(self) -> None:
        for kind in ("Butai", "Patalpos", None):
            for target in ("house", "plot"):
                with self.subTest(kind=kind, target=target):
                    with self.assertLogs("ntkomanda", "ERROR") as logs:
                        _, items = self.read_as(kind, target)
                    self.assertEqual(items, [])
                    self.assertIn(DARBENAI, logs.output[0])


class DistrictTest(unittest.TestCase):
    def test_an_ad_outside_the_district_is_not_stored_even_if_it_was_requested(self) -> None:
        # The list decides what is followed; the page's own address line is the second check.
        sp = spider("house")
        markup = read_fixture("ntkomanda_detail_sold.html")
        with self.assertNoLogs("ntkomanda", "WARNING"):
            self.assertEqual(list(sp.parse_detail(make_response(SODO_NAMAS, markup))), [])
        self.assertEqual(sp.crawler.stats.get_value("nt/details_skipped"), 1)

    def test_a_page_with_no_address_line_is_an_error_and_not_counted_as_skipped(self) -> None:
        # After a redesign every ad would otherwise be "skipped on purpose" and the scan would
        # be recorded ok with nothing stored.
        sp = spider("house")
        markup = re.sub(
            r"(</h1>)\s*<p.*?</p>",
            r"\1",
            read_fixture("ntkomanda_detail_house.html"),
            count=1,
            flags=re.S,
        )
        self.assertNotIn("Darbėnai</p>", markup)
        with self.assertLogs("ntkomanda", "ERROR") as logs:
            self.assertEqual(list(sp.parse_detail(make_response(DARBENAI, markup))), [])
        self.assertIn(DARBENAI, logs.output[0])
        self.assertFalse(sp.crawler.stats.get_value("nt/details_skipped"))

    def test_a_first_part_that_is_no_municipality_is_an_error_and_not_counted(self) -> None:
        sp = spider("house")
        markup = read_fixture("ntkomanda_detail_house.html").replace(
            "Kretingos raj. sav., Darbėnai</p>", "Kretingos raj., Darbėnai</p>"
        )
        with self.assertLogs("ntkomanda", "ERROR") as logs:
            self.assertEqual(list(sp.parse_detail(make_response(DARBENAI, markup))), [])
        self.assertIn(DARBENAI, logs.output[0])
        self.assertFalse(sp.crawler.stats.get_value("nt/details_skipped"))

    def test_the_district_names_are_the_sites_two_spellings(self) -> None:
        self.assertEqual(
            ntkomanda.DISTRICT_MUNICIPALITIES,
            frozenset({"Kretingos raj. sav.", "Kretingos m. sav."}),
        )


class HouseTest(unittest.TestCase):
    def test_house_fields(self) -> None:
        item = house()
        self.assertEqual(item["source"], "ntkomanda")
        self.assertEqual(item["source_id"], "100091")
        self.assertEqual(item["url"], DARBENAI)
        self.assertEqual(item["title"], "Parduodamas namas Kretingos raj., Darbėnuose")
        self.assertEqual(item["property_type"], "house")
        self.assertEqual(item["listing_type"], "sale")
        self.assertEqual(item["price"], 89900)
        self.assertEqual(item["area_sqm"], 139.8)  # "139.8 m²": this site's decimal mark is a dot
        self.assertEqual(item["plot_area_ares"], 39)  # "39 a"
        self.assertEqual(item["rooms"], 6)
        self.assertEqual(item["year_built"], 1980)
        self.assertEqual(item["heating_type"], "Kietu kuru")

    def test_the_address_names_the_settlement_and_the_district(self) -> None:
        item = house()
        self.assertEqual(item["address"], "Darbėnai, Kretingos r. sav.")
        self.assertEqual(item["city"], "Darbėnai")
        self.assertEqual(item["municipality"], "Kretingos r. sav.")

    def test_a_town_ad_is_in_kretinga_with_its_street(self) -> None:
        markup = read_fixture("ntkomanda_detail_house.html").replace(
            "Kretingos raj. sav., Darbėnai</p>", "Kretingos m. sav., Centras, Savanorių g.</p>"
        )
        (item,) = spider("house").parse_detail(make_response(DARBENAI, markup))
        self.assertEqual(item["city"], "Kretinga")
        self.assertEqual(item["address"], "Savanorių g., Kretinga, Kretingos r. sav.")
        self.assertEqual(item["municipality"], "Kretingos r. sav.")

    def test_a_village_ad_with_a_street_and_a_trailing_comma(self) -> None:
        markup = read_fixture("ntkomanda_detail_house.html").replace(
            "Kretingos raj. sav., Darbėnai</p>", "Kretingos raj. sav., Kartena, Mokyklos g.,</p>"
        )
        (item,) = spider("house").parse_detail(make_response(DARBENAI, markup))
        self.assertEqual(item["address"], "Mokyklos g., Kartena, Kretingos r. sav.")
        self.assertEqual(item["city"], "Kartena")

    def test_photos_are_the_ads_own_unique_direct_urls(self) -> None:
        photos = house()["photo_urls"]
        self.assertEqual(len(photos), 3)  # the first photo is on the page several times
        self.assertEqual(len(set(photos)), 3)
        for url in photos:
            self.assertRegex(
                url,
                r"^https://rmdttnwbcrepcczedsaz\.supabase\.co/storage/v1/object/public/photos/"
                r"100091/[\w-]+/large\.jpg$",
            )

    def test_photos_of_the_similar_ads_are_not_the_ads(self) -> None:
        markup = read_fixture("ntkomanda_detail_house.html")
        self.assertIn("photos%2F1338%2F", markup)  # the fixture has the "Panašūs objektai" strip
        self.assertFalse(any("/1338/" in u for u in house()["photo_urls"]))

    def test_description_is_the_listings_own_text(self) -> None:
        text = house()["description"]
        self.assertTrue(text.startswith("Parduodamas gyvenamasis namas Darbėnuose, Kretingos raj."))
        self.assertIn("Šildymas kietu kuru", text)
        self.assertIn("Privažiavimas asfaltuotu keliu", text)
        self.assertIn("\n", text)

    def test_the_agencys_standing_text_is_not_the_description(self) -> None:
        for item in (house(), sold_house(), plot()):
            text = item["description"].lower()
            for phrase in (
                "pirkėjams nt",
                "sudomino objektas",
                "aprodysime",
                "padėsime sutvarkyti",
                "susisiekite",
                "skambinkite",
            ):
                self.assertNotIn(phrase, text)

    def test_bare_list_items_of_the_description_are_read_in_page_order(self) -> None:
        # Some ads put their facts in `<li>` with no `<p>` inside; those lines were lost.
        lines = plot()["description"].split("\n")
        for fact in ("15 arų;", "elektra prie sklypo;", "yra privažiavimas;"):
            self.assertIn(fact, lines)
        self.assertLess(lines.index("15 arų;"), lines.index("elektra prie sklypo;"))
        self.assertLess(lines.index("elektra prie sklypo;"), lines.index("yra privažiavimas;"))
        # a list item that holds a paragraph is read once, through the paragraph
        house_lines = house()["description"].split("\n")
        self.assertEqual(house_lines.count("Namas 1980 metų statybos;"), 1)
        sold_text = sold_house()["description"]
        self.assertIn("Sklype įrengtas šulinys.", sold_text)

    def test_a_fact_of_the_ad_that_reads_like_the_standing_text_is_kept(self) -> None:
        self.assertIn("Domina įvairūs pasiūlymai", house()["description"])

    def test_no_contact_data_reaches_the_item(self) -> None:
        fixtures = (
            "ntkomanda_detail_house.html",
            "ntkomanda_detail_sold.html",
            "ntkomanda_detail_plot.html",
        )
        for fixture in fixtures:
            # The fixture really carries the redacted broker box, so this test has teeth.
            self.assertIn("Agentas Pavardenis", read_fixture(fixture))
            self.assertIn("+370 600 00000", read_fixture(fixture))
        for item in (house(), sold_house(), plot()):
            blob = dumped(item)
            for value in PLACEHOLDERS:
                self.assertNotIn(value, blob)
            self.assertNotRegex(blob, r"\+370|@|tel[.:]|Brokeris|Skambinti|broker")

    def test_the_item_passes_the_listing_pipelines(self) -> None:
        out = run_pipelines(spider("house"), house())
        self.assertEqual(out["price"], 89900.0)
        self.assertEqual(out["currency"], "EUR")
        self.assertEqual(out["year_built"], 1980)
        self.assertEqual(out["property_type"], "house")

    def test_page_without_a_listing_yields_nothing(self) -> None:
        for target in ("house", "plot"):
            response = make_response(DARBENAI, "<html><body>404</body></html>")
            self.assertEqual(list(spider(target).parse_detail(response)), [])

    def test_a_page_without_an_id_is_not_guessed_at(self) -> None:
        markup = re.sub(
            r"Objekto ID: <!-- -->\d+", "Objekto ID: ", read_fixture("ntkomanda_detail_house.html")
        )
        with self.assertLogs("ntkomanda", "WARNING"):
            self.assertEqual(
                list(spider("house").parse_detail(make_response(DARBENAI, markup))), []
            )


class StatusTest(unittest.TestCase):
    def test_the_reserved_mark_is_passed_on(self) -> None:
        item = house()
        self.assertEqual(availability(item["_status_marks"]), Availability.RESERVED)
        self.assertEqual(item["_status_marks"], ["Rezervuotas"])  # the page prints it twice

    def test_the_sold_mark_is_passed_on(self) -> None:
        item = sold_house()
        self.assertEqual(availability(item["_status_marks"]), Availability.SOLD)

    def test_the_lists_own_status_goes_along(self) -> None:
        sp = spider("house")
        parse_index(sp)
        # The list says "rezervuotas" for the ad; the page says "Rezervuotas": same fact, both kept.
        item = detail_item("ntkomanda_detail_house.html", DARBENAI, "house", sp)
        self.assertEqual(availability(item["_status_marks"]), Availability.RESERVED)
        self.assertIn("rezervuotas", item["_status_marks"])

    def test_an_ad_with_no_mark_has_none(self) -> None:
        markup = read_fixture("ntkomanda_detail_house.html").replace("Rezervuotas", "")
        (item,) = spider("house").parse_detail(make_response(DARBENAI, markup))
        self.assertEqual(item["_status_marks"], [])

    def test_a_sold_ad_is_dropped_by_the_pipeline(self) -> None:
        from scrapy.exceptions import DropItem

        from realestate_spiders.pipelines import AvailabilityPipeline

        with self.assertRaises(DropItem):
            AvailabilityPipeline().process_item(sold_house(), spider("house"))


class PinTest(unittest.TestCase):
    """The ad page has no map; the list's payload has a pin on some ads (not on the district's
    one house). Read from a card made by hand, since no ad of the district has one."""

    def item_with_pin(self, lat, lng):
        sp = spider("house")
        sp._cards[DARBENAI] = {"lat": lat, "lng": lng}
        return detail_item("ntkomanda_detail_house.html", DARBENAI, "house", sp)

    def test_a_pin_inside_lithuania_is_kept(self) -> None:
        item = self.item_with_pin(55.6659892, 21.192367)
        self.assertEqual((item["latitude"], item["longitude"]), (55.6659892, 21.192367))

    def test_a_pin_outside_lithuania_is_not(self) -> None:
        item = self.item_with_pin(0, 0)
        self.assertNotIn("latitude", item)


class PlotTest(unittest.TestCase):
    def test_plot_fields(self) -> None:
        item = plot()
        self.assertEqual(item["property_type"], "plot")
        self.assertEqual(item["listing_type"], "sale")
        self.assertEqual(item["source_id"], "1430")
        self.assertEqual(item["url"], NEMIRSETA)
        self.assertEqual(
            item["title"], "Parduodamas 15 a. žemės sklypas su statybos leidimu, Nemirsetoje"
        )
        self.assertEqual(item["price"], 215000)
        self.assertEqual(item["plot_area_ares"], 15)
        self.assertEqual(item["raw_data"]["land_purpose"], "Namų statybai")
        self.assertNotIn("utilities", item["raw_data"])  # no structured feature field
        for field in BUILDING_FIELDS:
            self.assertIsNone(item.get(field), field)
        self.assertEqual(len(item["photo_urls"]), 3)

    def test_the_plot_item_passes_the_listing_pipelines(self) -> None:
        out = run_pipelines(spider("plot"), plot())
        self.assertEqual(out["price"], 215000.0)
        self.assertEqual(out["plot_area_ares"], 15.0)
        self.assertEqual(out["property_type"], "plot")

    def test_a_house_page_on_the_plot_scan_is_skipped(self) -> None:
        sp = spider("plot")
        markup = read_fixture("ntkomanda_detail_house.html")
        self.assertEqual(list(sp.parse_detail(make_response(DARBENAI, markup))), [])


if __name__ == "__main__":
    unittest.main()
