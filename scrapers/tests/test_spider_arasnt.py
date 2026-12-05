"""Aras NT spider against saved pages (no network).

    bash scripts/wt.sh scrapers python -m unittest discover -s tests -p "test_spider_arasnt.py"

The fixtures are real pages, trimmed and redacted (tests/fixtures/README.md). The site is the
Kretinga agency arasnt.lt (a WordPress listing theme); one list of every ad of the agency
(17 on 2026-12-05, 4 of them in Kretinga district), and the card's map data and the ad page say
where each ad is.
"""

import json
import re
import unittest
from urllib.parse import quote, unquote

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

from realestate_spiders.spiders.listings.arasnt import ArasntSpider
from realestate_spiders.spiders.listings.base import ListingSpider

ALL_URL = "https://arasnt.lt/listings/skelbimai/"
ADS = "https://arasnt.lt/skelbimai/"
# The four ads of the saved list whose own address names Kretingos rajono savivaldybė.
KRETINGA_ADS = {
    ADS + "parduodamas-4930-a-sklypas-kretingoje/",
    ADS + "parduodamos-300-kv-irengtos-patalpos-vydmantuose/",
    ADS + "salia-palangos-parduodami-namu-valdos-sklypai/",
    ADS + "salia-palangos-parduodami-sklypai/",
}
BUILDING_FIELDS = ("area_sqm", "rooms", "year_built", "total_floors", "building_type")
KRETINGA_ADDRESS = "Pamario g., Kretinga 97179, Kretingos rajono savivaldybė, Lietuva"


def spider(target=None, **kwargs) -> ArasntSpider:
    return make_spider(ArasntSpider, **({"target": target} if target else {}), **kwargs)


def parse_index(sp, markup=None, page=1, index_url=ALL_URL):
    markup = markup or read_fixture("arasnt_index_all.html")
    response = make_response(index_url, markup, index_url=index_url, page=page)
    return list(sp.parse_index(response))


def with_card_data(markup: str, post_id: str, **changes) -> str:
    """The saved list with one card's `data-lmap` (url-encoded JSON) changed."""
    pattern = re.compile(rf'(data-postid="{post_id}"\s+data-lmap=")([^"]*)(")')
    match = pattern.search(markup)
    assert match, post_id
    data = json.loads(unquote(match[2]))
    data.update(changes)
    encoded = quote(json.dumps(data, separators=(",", ":")), safe="")
    return markup[: match.start(2)] + encoded + markup[match.end(2) :]


def with_count(markup: str, count: int) -> str:
    return re.sub(
        r'(<div class="lresults-data"[^>]*>)\d+(</div>)', rf"\g<1>{count}\2", markup, count=1
    )


def detail(fixture: str, slug: str, target: str, edit=None):
    markup = read_fixture(fixture)
    if edit:
        markup = edit(markup)
    sp = spider(target)
    return sp, list(sp.parse_detail(make_response(ADS + slug + "/", markup)))


def one(fixture: str, slug: str, target: str, edit=None):
    _, items = detail(fixture, slug, target, edit)
    assert len(items) == 1, items
    return items[0]


def plot():
    return one("arasnt_detail_plot.html", "parduodamas-4930-a-sklypas-kretingoje", "plot")


def several():
    return one(
        "arasnt_detail_plots_several.html", "salia-palangos-parduodami-namu-valdos-sklypai", "plot"
    )


def kretinga_cottage(target="house"):
    """The one house-kind page saved (a cottage in Giruliai, Klaipėda) with a Kretinga address,
    to read what a house ad of the district would carry: the district has none today."""

    def edit(markup: str) -> str:
        old = "Palangos g. 15, Klaipėdos miesto savivaldybė 92282, Lietuva"
        assert old in markup
        return markup.replace(old, KRETINGA_ADDRESS)

    return detail("arasnt_detail_cottage_klaipeda.html", "kotedzas", target, edit)


def vydmantai_page(kind: str = "Sklypai", facts_block: bool = True):
    """An edit of the plot page with no address: a Vydmantai address as the site writes one is
    put in (so the page is one of the district), the category word can be changed, and the
    theme's facts block (`.lfact-title` / `.lfact-num`: "Plotas 217 arų") can be left out, which
    leaves the text line "Plotas – 2,17 ha" as the only size."""

    def edit(markup: str) -> str:
        row = '<div class="geodir-category-location dis-flex-wrap">'
        link = (
            '<a href="https://www.google.com/maps/search/?api=1&query=55.9,21.1" '
            'target="_blank"><i class="fas fa-map-marker-alt"></i>Karjero g. 1, Vydmantai '
            "97227, Kretingos rajono savivaldybė, Lietuva</a>"
        )
        assert row in markup
        markup = markup.replace(row, row + link, 1).replace(">Sklypai</a>", f">{kind}</a>", 1)
        if not facts_block:
            markup = re.sub(r'<h6 class="lfact-title">.*?</span>', "", markup, flags=re.S)
            assert "lfact-num" not in markup
        return markup

    return edit


class StartTest(unittest.TestCase):
    def test_uses_the_shared_base(self) -> None:
        self.assertTrue(issubclass(ArasntSpider, ListingSpider))

    def test_both_scans_walk_the_one_list_of_every_ad(self) -> None:
        # The district filter (/listing_location/kretingos-r/) is the agency's own hand tagging:
        # on 2026-12-05 it listed 4 ads and missed "prie Vydmantų karjero", which is tagged
        # Vydmantai only. The whole list is one page of 17, with its own count.
        source = get_source("arasnt")
        for target in ("house", "plot"):
            with self.subTest(target=target):
                sp = spider(target)
                self.assertEqual(sp.target, target)
                self.assertEqual([r.url for r in collect_start(sp)], [ALL_URL])
                self.assertEqual(source.target(target).start_urls, (ALL_URL,))
        self.assertEqual(spider().target, "house")
        self.assertEqual(spider().region, "kretinga")
        self.assertEqual(spider(max_pages="1").max_pages, 1)

    def test_the_source_is_registered_and_on_since_its_proving_crawl_was_read(self) -> None:
        source = get_source("arasnt")
        self.assertTrue(source.built)
        self.assertTrue(source.enabled)  # on since 2026-12-05

    def test_no_browser_is_started(self) -> None:
        handlers = ArasntSpider.custom_settings["DOWNLOAD_HANDLERS"]
        for scheme in ("http", "https"):
            self.assertNotIn("playwright", handlers[scheme].lower())

    def test_polite_settings(self) -> None:
        self.assertGreaterEqual(ArasntSpider.custom_settings["DOWNLOAD_DELAY"], 3)
        self.assertEqual(ArasntSpider.custom_settings["CONCURRENT_REQUESTS_PER_DOMAIN"], 1)


class IndexTest(unittest.TestCase):
    def test_only_the_cards_that_name_the_district_get_a_detail_request(self) -> None:
        sp = spider("plot")
        details, pages = split_requests(sp, parse_index(sp))
        self.assertEqual({r.url for r in details}, KRETINGA_ADS)
        self.assertEqual(len(details), 4)
        self.assertEqual(pages, [])
        # Every card is a link seen (so a lifecycle pass does not call the others gone).
        self.assertEqual(sp.crawler.stats.get_value("nt/links_seen"), 17)
        self.assertEqual(sp.crawler.stats.get_value("nt/links_skipped"), 13)
        self.assertEqual(len(sp.index_link_urls), 17)

    def test_a_card_with_no_address_is_not_followed(self) -> None:
        # "prie Vydmantų karjero": the card and the page carry no address at all.
        sp = spider("plot")
        parse_index(sp)
        self.assertIn(ADS + "parduodamas-sklypas-prie-vydmantu-karjero/", sp.index_link_urls)
        details, _ = split_requests(sp, parse_index(spider("plot")))
        self.assertNotIn(
            ADS + "parduodamas-sklypas-prie-vydmantu-karjero/", {r.url for r in details}
        )

    def test_cards_in_other_districts_are_not_followed(self) -> None:
        sp = spider("house")
        details, _ = split_requests(sp, parse_index(sp))
        followed = {r.url for r in details}
        for slug in (
            "parduodamas-sklypas-vytauto-g-palangoje",  # Palanga
            "parduodamas-125-kv-kotedzas-giruliuose",  # Klaipėdos miesto savivaldybė
            "liepojoje-parduodamas-2-kambariu-butas-vos-10-min-iki-juros",  # Latvia
        ):
            self.assertNotIn(ADS + slug + "/", followed)

    def test_cards_that_name_the_district_in_the_short_forms_are_followed(self) -> None:
        for address in (
            "Pamario g., Kretinga 97179, Lietuva",
            "Pamario g., Kretinga 97179, Kretingos r., Lietuva",
            "Pamario g., Kretinga 97179, Kretingos raj., Lietuva",
            "Pamario g., Kretinga 97179, Kretingos m., Lietuva",
        ):
            with self.subTest(address=address):
                markup = with_card_data(
                    read_fixture("arasnt_index_all.html"), "16372", address=address
                )
                sp = spider("plot")
                details, _ = split_requests(sp, parse_index(sp, markup))
                self.assertIn(
                    ADS + "parduodamas-4930-a-sklypas-kretingoje/", {r.url for r in details}
                )

    def test_cards_that_write_the_district_as_rajonas_are_followed(self) -> None:
        for address in (
            "Kurmaičiai, Kretingos rajone",
            "Kretingos rajonas, Lietuva",
            "Kurmaičiai, Kretingos raj, Lietuva",
        ):
            with self.subTest(address=address):
                markup = with_card_data(
                    read_fixture("arasnt_index_all.html"), "16372", address=address
                )
                sp = spider("plot")
                # The saved list's Palanga card is warned about; this card must not be.
                with self.assertLogs("arasnt", "WARNING") as logs:
                    details, _ = split_requests(sp, parse_index(sp, markup))
                self.assertFalse(any("parduodamas-4930" in m for m in logs.output))
                self.assertIn(
                    ADS + "parduodamas-4930-a-sklypas-kretingoje/", {r.url for r in details}
                )

    def test_a_street_named_after_the_town_is_not_the_town(self) -> None:
        markup = with_card_data(
            read_fixture("arasnt_index_all.html"),
            "16372",
            address="Kretingos g. 52, Palanga 00151, Lietuva",
        )
        sp = spider("plot")
        with self.assertLogs("arasnt", "WARNING"):
            details, _ = split_requests(sp, parse_index(sp, markup))
        self.assertEqual(len(details), 3)
        self.assertNotIn(ADS + "parduodamas-4930-a-sklypas-kretingoje/", {r.url for r in details})

    def test_a_card_whose_address_names_no_municipality_is_warned_about(self) -> None:
        # "Vytauto g. 184, Palanga 00151, Lietuva" names no municipality: not followed, and the
        # miss is visible, so a changed way of writing an address does not go unseen.
        markup = with_card_data(
            read_fixture("arasnt_index_all.html"),
            "16372",
            address="Vytauto g. 184, Palanga 00151, Lietuva",
        )
        sp = spider("plot")
        with self.assertLogs("arasnt", "WARNING") as logs:
            parse_index(sp, markup)
        self.assertTrue(any("parduodamas-4930" in m for m in logs.output))
        self.assertTrue(any("municipality" in m for m in logs.output))

    def test_cards_that_name_another_municipality_are_not_warned_about(self) -> None:
        # Of the saved list's cards, the ones outside the district all name their municipality
        # or are warned about; a card that names one never is.
        markup = with_card_data(
            read_fixture("arasnt_index_all.html"),
            "16372",
            address="Pamario g., Kretinga 97179, Klaipėdos miesto savivaldybė, Lietuva",
        )
        sp = spider("plot")
        # The Palanga card of the saved list is warned about; this one, which names its
        # municipality, is not.
        with self.assertLogs("arasnt", "WARNING") as logs:
            parse_index(sp, markup)
        self.assertFalse(any("parduodamas-4930" in m for m in logs.output))

    def test_a_rental_card_is_not_followed(self) -> None:
        markup = with_card_data(
            read_fixture("arasnt_index_all.html"),
            "16372",
            lstatus='<div class="map-popup-status mp-cat color-bg">Nuoma</div>',
        )
        sp = spider("plot")
        details, _ = split_requests(sp, parse_index(sp, markup))
        self.assertEqual(len(details), 3)
        self.assertNotIn(ADS + "parduodamas-4930-a-sklypas-kretingoje/", {r.url for r in details})

    def test_a_card_for_sale_with_the_status_label_is_followed(self) -> None:
        markup = with_card_data(
            read_fixture("arasnt_index_all.html"),
            "16372",
            lstatus='<div class="map-popup-status mp-cat color-bg">Pardavimas</div>',
        )
        sp = spider("plot")
        details, _ = split_requests(sp, parse_index(sp, markup))
        self.assertEqual(len(details), 4)

    def test_a_card_whose_map_data_cannot_be_read_is_not_followed(self) -> None:
        markup = re.sub(
            r'(data-postid="16372"\s+data-lmap=")[^"]*"',
            r'\1%7Bnot%20json"',
            read_fixture("arasnt_index_all.html"),
        )
        sp = spider("plot")
        with self.assertLogs("arasnt", "WARNING"):
            details, _ = split_requests(sp, parse_index(sp, markup))
        self.assertEqual(len(details), 3)

    def test_the_walk_ends_when_the_pages_own_count_is_reached(self) -> None:
        # `div.lresults-data` says 17 and the page holds 17 cards.
        sp = spider("plot")
        parse_index(sp)
        self.assertEqual(walk_ends(sp), {"ended": 1})

    def test_a_count_not_reached_goes_on_to_the_next_page(self) -> None:
        sp = spider("plot")
        _, pages = split_requests(
            sp, parse_index(sp, with_count(read_fixture("arasnt_index_all.html"), 18))
        )
        self.assertEqual([r.meta["page"] for r in pages], [2])
        self.assertEqual(walk_ends(sp), {})

    def test_a_missing_or_zero_count_never_ends_the_walk(self) -> None:
        original = read_fixture("arasnt_index_all.html")
        no_count = re.sub(r'<div class="lresults-data"[^>]*>\d+</div>', "", original)
        for markup in (no_count, with_count(original, 0)):
            sp = spider("plot")
            parse_index(sp, markup)
            self.assertNotIn("ended", walk_ends(sp))

    def test_page_one_served_again_for_page_two_is_not_complete(self) -> None:
        # What the site does for /page/2/ on 2026-12-05: it serves the whole list again.
        sp = spider("plot")
        parse_index(sp, with_count(read_fixture("arasnt_index_all.html"), 18))
        parse_index(sp, with_count(read_fixture("arasnt_index_all.html"), 18), page=2)
        self.assertEqual(walk_ends(sp), {"failed": 1})

    def test_max_pages_stops_the_walk(self) -> None:
        sp = spider("plot", max_pages="1")
        _, pages = split_requests(
            sp, parse_index(sp, with_count(read_fixture("arasnt_index_all.html"), 18))
        )
        self.assertEqual(pages, [])
        self.assertEqual(walk_ends(sp), {"cut": 1})

    def test_a_list_with_no_cards_ends_cleanly(self) -> None:
        for markup in (
            "<html><body>nothing</body></html>",
            '<html><body><div id="listing-items"></div></body></html>',
        ):
            sp = spider("plot")
            self.assertEqual(parse_index(sp, markup), [])
            self.assertEqual(walk_ends(sp), {"empty": 1})
            self.assertIsNone(sp.crawler.stats.get_value("nt/walks_none_listed"))

    def test_the_saved_empty_list_says_it_lists_none(self) -> None:
        # A location with no ad (Kretinga town, 2026-12-05): "Nėra skelbimų" and a count of 0.
        sp = spider("house")
        self.assertEqual(parse_index(sp, read_fixture("arasnt_index_empty.html")), [])
        self.assertEqual(walk_ends(sp), {"empty": 1})
        self.assertEqual(sp.crawler.stats.get_value("nt/walks_none_listed"), 1)

    def test_a_list_with_ads_does_not_say_none(self) -> None:
        markup = read_fixture("arasnt_index_all.html")
        self.assertFalse(spider().site_says_none(make_response(ALL_URL, markup)))

    def test_a_page_that_is_not_the_empty_list_says_nothing(self) -> None:
        empty = read_fixture("arasnt_index_empty.html")
        for markup in (
            "<html><body>nothing</body></html>",
            # the words without the count
            re.sub(r'<div class="lresults-data"[^>]*>0</div>', "", empty),
            # a count of 3 over an empty box: the cards were not read
            empty.replace(">0</div>", ">3</div>"),
            # the count of 0 without the site's words
            empty.replace("no-results-search", "something-else"),
        ):
            sp = spider("plot")
            self.assertEqual(parse_index(sp, markup), [])
            self.assertIsNone(sp.crawler.stats.get_value("nt/walks_none_listed"))


class KindAndStatusTest(unittest.TestCase):
    """Both scans walk the one list; the ad page's own category word says what the ad is."""

    def test_the_commercial_page_of_the_district_is_skipped_without_a_word(self) -> None:
        for target in ("house", "plot"):
            with self.subTest(target=target), self.assertNoLogs("arasnt", "WARNING"):
                sp, items = detail(
                    "arasnt_detail_commercial.html",
                    "parduodamos-300-kv-irengtos-patalpos-vydmantuose",
                    target,
                )
                self.assertEqual(items, [])
                self.assertEqual(sp.crawler.stats.get_value("nt/details_skipped"), 1)

    def test_a_plot_page_is_for_the_plot_scan_only(self) -> None:
        sp, items = detail(
            "arasnt_detail_plot.html", "parduodamas-4930-a-sklypas-kretingoje", "house"
        )
        self.assertEqual(items, [])
        self.assertEqual(sp.crawler.stats.get_value("nt/details_skipped"), 1)

    def test_the_house_kinds_are_taken_by_the_house_scan_only(self) -> None:
        # Kotedžas was seen on a page; Namai and Sodybos are in the site's category list.
        for kind in ("Kotedžas", "Namai", "Sodybos"):
            with self.subTest(kind=kind):
                sp, items = detail(
                    "arasnt_detail_cottage_klaipeda.html",
                    "kotedzas",
                    "house",
                    lambda m, k=kind: m.replace(">Kotedžas</a>", f">{k}</a>", 1).replace(
                        "Klaipėdos miesto savivaldybė 92282", "Kretingos rajono savivaldybė"
                    ),
                )
                self.assertEqual([i["property_type"] for i in items], ["house"])
        sp, items = kretinga_cottage("plot")
        self.assertEqual(items, [])
        self.assertEqual(sp.crawler.stats.get_value("nt/details_skipped"), 1)

    def test_the_other_kinds_of_the_site_are_skipped_without_a_word(self) -> None:
        for target in ("house", "plot"):
            with self.subTest(target=target), self.assertNoLogs("arasnt", "WARNING"):
                sp, items = detail(
                    "arasnt_detail_plot.html",
                    "x",
                    target,
                    lambda m: m.replace(">Sklypai</a>", ">Butai</a>", 1),
                )
                self.assertEqual(items, [])

    def test_a_kind_the_spider_was_never_shown_is_an_error_not_a_guess(self) -> None:
        for target in ("house", "plot"):
            with self.subTest(target=target):
                with self.assertLogs("arasnt", "ERROR") as logs:
                    _, items = detail(
                        "arasnt_detail_plot.html",
                        "x",
                        target,
                        lambda m: m.replace(">Sklypai</a>", ">Garažai</a>", 1),
                    )
                self.assertEqual(items, [])
                self.assertIn("Garažai", logs.output[0])

    def test_a_page_that_names_no_kind_is_an_error_too(self) -> None:
        with self.assertLogs("arasnt", "ERROR"):
            _, items = detail(
                "arasnt_detail_plot.html",
                "x",
                "plot",
                lambda m: re.sub(r'<a [^>]*class="cat-opt[^"]*">Sklypai</a>', "", m),
            )
        self.assertEqual(items, [])

    def test_a_rental_page_is_skipped_without_a_word(self) -> None:
        for status in ("Nuoma", "Trumpalaikė nuoma"):
            with self.subTest(status=status), self.assertNoLogs("arasnt", "WARNING"):
                sp, items = detail(
                    "arasnt_detail_plot.html", "x", "plot", lambda m, s=status: add_status(m, s)
                )
                self.assertEqual(items, [])
                self.assertEqual(sp.crawler.stats.get_value("nt/details_skipped"), 1)

    def test_a_status_the_spider_was_never_shown_is_an_error(self) -> None:
        with self.assertLogs("arasnt", "ERROR"):
            _, items = detail(
                "arasnt_detail_plot.html", "x", "plot", lambda m: add_status(m, "Aukcionas")
            )
        self.assertEqual(items, [])

    def test_the_sale_status_label_is_passed_on_and_means_for_sale(self) -> None:
        # The one ad of the site that carries a status label says "Pardavimas" (a flat in
        # Klaipėda, 2026-12-05); the four ads of the district carry none. Neither is sold.
        item = one("arasnt_detail_plot.html", "x", "plot", lambda m: add_status(m, "Pardavimas"))
        self.assertEqual(item["_status_marks"], ["Pardavimas"])
        self.assertNotIn("_status_marks", plot())

    def test_a_sold_status_label_goes_on_as_a_mark(self) -> None:
        item = one("arasnt_detail_plot.html", "x", "plot", lambda m: add_status(m, "Parduota"))
        self.assertEqual(item["_status_marks"], ["Parduota"])

    def test_the_saved_status_page_is_what_the_selector_reads(self) -> None:
        # The flat of Klaipėda carries the real "Pardavimas" link before its category.
        markup = read_fixture("arasnt_detail_flat_with_status.html")
        self.assertIn('class="cat-opt status-opt', markup)
        self.assertIn("Pardavimas", markup)


def add_status(markup: str, status: str) -> str:
    """The ad page's own status link, put before the category link as the flat's page has it."""
    link = (
        '<a href="https://arasnt.lt/listing_status/x/" class="cat-opt status-opt '
        f'flex-items-center">{status}</a> '
    )
    category = re.search(r'<a [^>]*class="cat-opt flex-items-center">Sklypai</a>', markup)
    assert category
    return markup[: category.start()] + link + markup[category.start() :]


class PlotTest(unittest.TestCase):
    def test_plot_fields(self) -> None:
        item = plot()
        self.assertEqual(item["source"], "arasnt")
        self.assertEqual(item["source_id"], "16372")
        self.assertEqual(item["url"], ADS + "parduodamas-4930-a-sklypas-kretingoje/")
        self.assertEqual(item["title"], "Parduodamas 49,30 a. sklypas Kretingoje")
        self.assertEqual(item["property_type"], "plot")
        self.assertEqual(item["listing_type"], "sale")
        self.assertEqual(item["price"], 99800)
        # The size is in the description's own "Sklypo plotas – 49,30 aro." line, not a field.
        self.assertEqual(item["plot_area_ares"], 49.3)
        self.assertEqual(item["raw_data"]["land_purpose"], "Žemės ūkio")
        self.assertNotIn("utilities", item["raw_data"])
        for field in BUILDING_FIELDS:
            self.assertIsNone(item.get(field), field)
        self.assertNotIn("_status_marks", item)

    def test_the_address_names_the_place_and_the_district_without_postcode_and_country(
        self,
    ) -> None:
        item = plot()
        self.assertEqual(item["address"], "Pamario g., Kretinga, Kretingos r. sav.")
        self.assertEqual(item["city"], "Kretinga")
        self.assertEqual(item["municipality"], "Kretingos r. sav.")

    def test_the_pin_is_the_pages_own_map_point(self) -> None:
        item = plot()
        self.assertEqual((item["latitude"], item["longitude"]), (55.892457, 21.273767))
        self.assertEqual(item["location_precision"], "street")

    def test_a_pin_outside_lithuania_is_dropped(self) -> None:
        item = one(
            "arasnt_detail_plot.html",
            "x",
            "plot",
            lambda m: m.replace('data-lat="55.892457"', 'data-lat="10.5"'),
        )
        self.assertNotIn("latitude", item)
        self.assertNotIn("longitude", item)

    def test_a_plot_with_several_plots_and_no_size_has_no_size(self) -> None:
        item = several()
        self.assertEqual(item["source_id"], "16155")
        self.assertEqual(item["price"], 21500)
        self.assertIsNone(item.get("plot_area_ares"))
        self.assertEqual(item["raw_data"]["land_purpose"], "Namų valda")
        self.assertEqual(item["address"], "Kopų g. 5, Vydmantai, Kretingos r. sav.")
        self.assertEqual(item["city"], "Vydmantai")
        self.assertEqual(len(item["photo_urls"]), 3)

    def test_a_page_whose_address_cannot_be_read_is_an_error_and_not_counted(self) -> None:
        # The word "Vydmantai" is in its title and text only: no address row to read. A followed
        # card always named the district, so an empty address on a page means the page was not
        # read (a theme change), not an ad skipped on purpose: an error, never counted.
        for target, kind in (("plot", "Sklypai"), ("house", "Kotedžas")):
            with self.subTest(target=target):
                with self.assertLogs("arasnt", "ERROR") as logs:
                    sp, items = detail(
                        "arasnt_detail_plot_no_address.html",
                        "x",
                        target,
                        lambda m, k=kind: m.replace(">Sklypai</a>", f">{k}</a>", 1),
                    )
                self.assertEqual(items, [])
                self.assertIn("address", logs.output[0])
                self.assertIsNone(sp.crawler.stats.get_value("nt/details_skipped"))

    def test_a_page_whose_address_names_another_place_is_counted_as_skipped(self) -> None:
        # A street named after the town is not the town.
        with self.assertNoLogs("arasnt", "ERROR"):
            sp, items = detail(
                "arasnt_detail_plot.html",
                "x",
                "plot",
                lambda m: m.replace(KRETINGA_ADDRESS, "Kretingos g. 52, Palanga 00151, Lietuva"),
            )
        self.assertEqual(items, [])
        self.assertEqual(sp.crawler.stats.get_value("nt/details_skipped"), 1)

    def test_addresses_the_site_writes_without_the_full_municipality_are_read(self) -> None:
        for address in (
            "Pamario g., Kretinga 97179, Lietuva",
            "Pamario g., Kretinga 97179, Kretingos r., Lietuva",
            "Pamario g., Kretinga 97179, Kretingos raj., Lietuva",
            "Pamario g., Kretinga 97179, Kretingos m., Lietuva",
            "Pamario g., Kretinga 97179, Kretingos r. sav., Lietuva",
        ):
            with self.subTest(address=address):
                item = one(
                    "arasnt_detail_plot.html",
                    "x",
                    "plot",
                    lambda m, a=address: m.replace(KRETINGA_ADDRESS, a),
                )
                self.assertEqual(item["address"], "Pamario g., Kretinga, Kretingos r. sav.")
                self.assertEqual(item["city"], "Kretinga")

    def test_short_addresses_with_no_settlement_part_keep_the_street_as_the_street(self) -> None:
        # (address on the page, stored address, city passed on)
        cases = (
            (
                "Vilniaus g. 5, Kretingos m.",
                "Vilniaus g. 5, Kretinga, Kretingos r. sav.",
                "Kretinga",
            ),
            ("Vilniaus g. 5, Kretingos r.", "Vilniaus g. 5, Kretingos r. sav.", ""),
            # A place written with its kind is the genitive: no town is passed, the pipeline
            # reads the settlement's own name from the address.
            ("Kurmaičių k., Kretingos r.", "Kurmaičių k., Kretingos r. sav.", ""),
            ("Darbėnų mstl., Kretingos raj.", "Darbėnų mstl., Kretingos r. sav.", ""),
            (
                "Žemaičių g. 3, Kurmaičių k., Kretingos rajonas",
                "Žemaičių g. 3, Kurmaičių k., Kretingos r. sav.",
                "",
            ),
            ("Kurmaičiai, Kretingos rajone", "Kurmaičiai, Kretingos r. sav.", "Kurmaičiai"),
        )
        for address, stored, city in cases:
            with self.subTest(address=address):
                item = one(
                    "arasnt_detail_plot.html",
                    "x",
                    "plot",
                    lambda m, a=address: m.replace(KRETINGA_ADDRESS, a),
                )
                self.assertEqual(item["address"], stored)
                self.assertEqual(item["city"], city)

    def test_the_plot_size_is_read_from_the_themes_facts_block(self) -> None:
        # "Plotas 217 arų" in `.lfact-title` / `.lfact-num` on the saved page.
        item = one("arasnt_detail_plot_no_address.html", "x", "plot", vydmantai_page())
        self.assertEqual(item["plot_area_ares"], 217.0)
        self.assertEqual(item["price"], 198800)
        self.assertEqual(item["raw_data"]["facts"]["Plotas"], "217 arų")
        self.assertEqual(item["raw_data"]["facts"]["Elektra"], "Nėra")
        self.assertEqual(item["raw_data"]["land_purpose"], "Žemės ūkio")

    def test_the_facts_block_beats_the_text_line(self) -> None:
        def edit(markup: str) -> str:
            return vydmantai_page()(markup).replace("217 arų", "300 arų")

        item = one("arasnt_detail_plot_no_address.html", "x", "plot", edit)
        self.assertEqual(item["plot_area_ares"], 300.0)

    def test_without_a_facts_block_the_size_is_the_text_line_in_hectares(self) -> None:
        # "Plotas – 2,17 ha" is the line of the same page.
        item = one(
            "arasnt_detail_plot_no_address.html", "x", "plot", vydmantai_page(facts_block=False)
        )
        self.assertEqual(item["plot_area_ares"], 217.0)
        self.assertNotIn("Plotas", item["raw_data"]["facts"])

    def test_a_page_in_another_district_is_skipped(self) -> None:
        sp, items = detail("arasnt_detail_cottage_klaipeda.html", "kotedzas", "house")
        self.assertEqual(items, [])
        self.assertEqual(sp.crawler.stats.get_value("nt/details_skipped"), 1)

    def test_photos_are_the_ads_own_unique_absolute_urls(self) -> None:
        photos = plot()["photo_urls"]
        self.assertEqual(len(photos), 5)
        self.assertEqual(len(set(photos)), 5)
        self.assertTrue(all(u.startswith("https://arasnt.lt/wp-content/uploads/") for u in photos))
        self.assertFalse(any(" " in u for u in photos))

    def test_description_is_the_listings_own_text(self) -> None:
        text = plot()["description"]
        self.assertTrue(text.startswith("PARDUODAMAS 49,30 ARŲ SKLYPAS KRETINGOJE"))
        self.assertIn("Sklypo plotas – 49,30 aro.", text)
        self.assertIn("\n", text)  # the <br> breaks are line breaks

    def test_the_agencys_standing_ad_text_is_not_the_description(self) -> None:
        for item in (plot(), several()):
            text = item["description"].lower()
            for phrase in (
                "svarstome visus protingus",
                "patikėkite būsto pardavimą",
                "rasime geriausią sprendimą",
                "daugiau nt skelbimų",
            ):
                self.assertNotIn(phrase, text)

    def test_no_contact_data_reaches_the_item(self) -> None:
        for fixture in (
            "arasnt_detail_plot.html",
            "arasnt_detail_plots_several.html",
            "arasnt_detail_plot_no_address.html",
        ):
            # The fixture really carries the redacted broker box, so this test has teeth.
            markup = read_fixture(fixture)
            self.assertIn("Agentas Pavardenis", markup)
            self.assertIn("+370 600 00000", markup)
            self.assertIn("agent@example.invalid", markup)
        for item in (plot(), several()):
            blob = dumped(item)
            for value in PLACEHOLDERS:
                self.assertNotIn(value, blob)
            self.assertNotRegex(blob, r"\+370|@|tel[.:]|mailto|example\.invalid")

    def test_the_phone_and_mail_beside_the_address_are_not_the_address(self) -> None:
        # On some ads (the flat of Klaipėda) the address row also holds the broker's phone and
        # e-mail as links.
        def edit(markup: str) -> str:
            end = "Lietuva</a>"
            row = (
                ' <a href="tel:+370 600 00000"> <i class="fal fa-phone"></i>+370 600 00000</a>'
                '  <a href="mailto:agent@example.invalid"><i class="fal fa-envelope"></i>'
                "agent@example.invalid</a>"
            )
            return markup.replace(end, end + row, 1)

        item = one("arasnt_detail_plot.html", "x", "plot", edit)
        self.assertEqual(item["address"], "Pamario g., Kretinga, Kretingos r. sav.")
        self.assertNotRegex(dumped(item), r"\+370|@")

    def test_a_contact_line_in_the_description_is_cut(self) -> None:
        # The flat of Klaipėda has "Tel.:+370 ...(WhatsApp)" as a line of its text.
        def edit(markup: str) -> str:
            return markup.replace(
                "Svarstome visus", "Tel.:+370 600 00000(WhatsApp)<br />\nSvarstome visus", 1
            )

        item = one("arasnt_detail_plot.html", "x", "plot", edit)
        self.assertNotIn("+370", item["description"])
        self.assertNotIn("WhatsApp", item["description"])

    def test_the_item_passes_the_listing_pipelines(self) -> None:
        out = run_pipelines(spider("plot"), plot())
        self.assertEqual(out["price"], 99800.0)
        self.assertEqual(out["currency"], "EUR")
        self.assertEqual(out["plot_area_ares"], 49.3)
        self.assertEqual(out["property_type"], "plot")
        text = dumped(out)
        for value in PLACEHOLDERS:
            self.assertNotIn(value, text)

    def test_page_without_a_listing_yields_nothing(self) -> None:
        for target in ("house", "plot"):
            response = make_response(ADS + "x/", "<html><body>404</body></html>")
            self.assertEqual(list(spider(target).parse_detail(response)), [])
            index = make_response(ADS + "x/", read_fixture("arasnt_index_all.html"))
            self.assertEqual(list(spider(target).parse_detail(index)), [])


class HouseTest(unittest.TestCase):
    """No house of Kretinga district is for sale on the site (2026-12-05), so these read the
    cottage of Giruliai with a Kretinga address put in: what a house ad of the district would
    carry as far as one page shows."""

    def test_house_fields(self) -> None:
        _, items = kretinga_cottage()
        self.assertEqual(len(items), 1)
        item = items[0]
        self.assertEqual(item["property_type"], "house")
        self.assertEqual(item["listing_type"], "sale")
        self.assertEqual(item["price"], 435000)
        self.assertEqual(item["title"], "Parduodamas 125 kv. kotedžas Giruliuose")
        # "Plotas: 125 kv. m" is the living area, "Terasos plotas: 28 kv. m" is not.
        self.assertEqual(item["area_sqm"], 125)
        self.assertEqual(item["total_floors"], 1)
        self.assertIsNone(item.get("plot_area_ares"))
        self.assertEqual(item["address"], "Pamario g., Kretinga, Kretingos r. sav.")
        self.assertIn("Terasos plotas: 28 kv. m", item["description"])
        self.assertNotIn("land_purpose", item["raw_data"])

    def test_an_area_in_hectares_is_the_plot_not_the_living_area(self) -> None:
        # "Plotas – 2,17 ha" is a line of the saved page: it is the land.
        item = one(
            "arasnt_detail_plot_no_address.html",
            "x",
            "house",
            vydmantai_page(kind="Sodybos", facts_block=False),
        )
        self.assertIsNone(item.get("area_sqm"))
        self.assertEqual(item["plot_area_ares"], 217.0)

    def test_an_area_in_ares_of_the_facts_block_is_the_plot_not_the_living_area(self) -> None:
        item = one(
            "arasnt_detail_plot_no_address.html", "x", "house", vydmantai_page(kind="Sodybos")
        )
        self.assertIsNone(item.get("area_sqm"))
        self.assertEqual(item["plot_area_ares"], 217.0)

    def test_the_living_area_is_read_from_the_facts_block(self) -> None:
        # "Plotas (m²) 244", "Kambarių skaičius 4", "Statybos metai 2002", "Namo tipas Mūrinis"
        def edit(markup: str) -> str:
            old = "Molo G. 71, Klaipėda 92279, Klaipėdos apskritis, Lietuva"
            assert old in markup
            return markup.replace(old, KRETINGA_ADDRESS).replace(">Butai</a>", ">Kotedžas</a>", 1)

        item = one("arasnt_detail_flat_with_status.html", "x", "house", edit)
        self.assertEqual(item["area_sqm"], 244.0)
        self.assertEqual(item["rooms"], 4)
        self.assertEqual(item["year_built"], 2002)
        self.assertEqual(item["building_type"], "brick")
        self.assertEqual(item["heating_type"], "Dujinis")
        facts = item["raw_data"]["facts"]
        self.assertEqual(facts["Kambarių skaičius"], "4")
        self.assertEqual(facts["Statybos metai"], "2002")
        self.assertEqual(facts["Namo tipas"], "Mūrinis")
        self.assertEqual(facts["Plotas (m²)"], "244")

    def test_a_text_area_without_a_unit_is_not_guessed(self) -> None:
        def edit(markup: str) -> str:
            old = "Palangos g. 15, Klaipėdos miesto savivaldybė 92282, Lietuva"
            assert old in markup and "Plotas: 125 kv. m" in markup
            return markup.replace(old, KRETINGA_ADDRESS).replace("Plotas: 125 kv. m", "Plotas: 125")

        item = one("arasnt_detail_cottage_klaipeda.html", "kotedzas", "house", edit)
        self.assertIsNone(item.get("area_sqm"))

    def test_there_is_no_unused_description_helper(self) -> None:
        self.assertFalse(hasattr(ArasntSpider, "_description"))

    def test_the_house_item_passes_the_listing_pipelines(self) -> None:
        _, items = kretinga_cottage()
        out = run_pipelines(spider("house"), items[0])
        self.assertEqual(out["price"], 435000.0)
        self.assertEqual(out["area_sqm"], 125.0)
        self.assertEqual(out["property_type"], "house")


if __name__ == "__main__":
    unittest.main()
