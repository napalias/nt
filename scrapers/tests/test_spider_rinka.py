"""Rinka spider against saved pages (no network).

    bash scripts/wt.sh scrapers python -m unittest discover -s tests -p "test_spider_rinka.py"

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
from realestate_spiders.spiders.listings.rinka import RinkaSpider

# The two city lists the scans walk: the town's (which poster-chosen "Kretinga" ads of the whole
# district sit in) and the district's own entry, "Kretingos r.".
CITY_URL = "https://www.rinka.lt/kretinga/nekilnojamojo-turto-skelbimai"
DISTRICT_URL = "https://www.rinka.lt/kretingos-r/nekilnojamojo-turto-skelbimai"
ADS = "https://www.rinka.lt/skelbimas/"
HOUSE_URL = ADS + "parduodamas-namas-kretingoje-id-5012387"
PLOT_URL = ADS + "sklypas-kretingoje-id-5079213"
BUILDING_FIELDS = ("area_sqm", "rooms", "year_built", "total_floors", "building_type")


def spider(target=None, **kwargs) -> RinkaSpider:
    return make_spider(RinkaSpider, **({"target": target} if target else {}), **kwargs)


def parse_index(sp, fixture="rinka_index_city_p1.html", page=1, index_url=CITY_URL, markup=None):
    markup = markup if markup is not None else read_fixture(fixture)
    response = make_response(index_url, markup, index_url=index_url, page=page)
    return list(sp.parse_index(response))


def detail_items(fixture: str, url: str, target: str, mutate=None):
    markup = read_fixture(fixture)
    if mutate:
        markup = mutate(markup)
    return list(spider(target).parse_detail(make_response(url, markup)))


def detail_item(fixture: str, url: str, target: str, mutate=None):
    items = detail_items(fixture, url, target, mutate)
    assert len(items) == 1, items
    return items[0]


def house():
    return detail_item("rinka_detail_house.html", HOUSE_URL, "house")


def house_part():
    url = ADS + "strategiskai-patogioje-kretingos-raj-dalyje-padvariu-km-id-5002459"
    return detail_item("rinka_detail_house_part.html", url, "house")


def cottage():
    url = ADS + "parduodamas-butaskotedzas-kretingos-raj-raguviskiu-k-lanko-g-id-5036526"
    return detail_item("rinka_detail_cottage.html", url, "house")


def plot():
    return detail_item("rinka_detail_plot.html", PLOT_URL, "plot")


def sodyba_plot():
    url = ADS + "isskirtine-sodyba-salia-misko-su-riesutmedziu-ir-levandu-sodais-id-4964881"
    return detail_item("rinka_detail_plot_sodyba.html", url, "plot")


class StartTest(unittest.TestCase):
    def test_uses_the_shared_base(self) -> None:
        self.assertTrue(issubclass(RinkaSpider, ListingSpider))

    def test_both_scans_walk_the_town_list_and_the_district_list(self) -> None:
        # Posters pick a city, and "Kretinga" and "Kretingos r." are two entries of the site's
        # list: the town's holds ads of villages in the district too, the district's holds the
        # rest. Both lists are mixed (flats, rentals, wanted ads): the ad page's own category
        # says what an ad is. Not one walk per category: most of those lists are empty, and a
        # scan with an empty walk is never complete.
        source = get_source("rinka")
        for target in ("house", "plot"):
            with self.subTest(target=target):
                sp = spider(target)
                self.assertEqual(sp.target, target)
                self.assertEqual([r.url for r in collect_start(sp)], [CITY_URL, DISTRICT_URL])
                self.assertEqual(source.target(target).start_urls, (CITY_URL, DISTRICT_URL))
        self.assertEqual(spider().target, "house")
        self.assertEqual(spider().region, "kretinga")
        self.assertEqual(spider(max_pages="1").max_pages, 1)

    def test_pages_are_a_page_parameter(self) -> None:
        sp = spider()
        self.assertEqual(sp.page_url(CITY_URL, 1), CITY_URL)
        self.assertEqual(sp.page_url(CITY_URL, 2), CITY_URL + "?page=2")

    def test_no_browser_is_started(self) -> None:
        handlers = RinkaSpider.custom_settings["DOWNLOAD_HANDLERS"]
        for scheme in ("http", "https"):
            self.assertNotIn("playwright", handlers[scheme].lower())

    def test_polite_settings(self) -> None:
        self.assertGreaterEqual(RinkaSpider.custom_settings["DOWNLOAD_DELAY"], 3)
        self.assertEqual(RinkaSpider.custom_settings["CONCURRENT_REQUESTS_PER_DOMAIN"], 1)
        self.assertGreaterEqual(get_source("rinka").delay_s, 3)


class IndexTest(unittest.TestCase):
    def test_every_card_of_the_list_gets_one_detail_request(self) -> None:
        sp = spider()
        details, _ = split_requests(sp, parse_index(sp))
        self.assertEqual(len(details), 12)
        self.assertTrue(details[0].url.endswith("-id-5083412"))
        self.assertIn(PLOT_URL, [r.url for r in details])
        self.assertEqual(sp.crawler.stats.get_value("nt/links_seen"), 12)

    def test_only_the_lists_own_cards_are_followed_not_the_newest_ads_block(self) -> None:
        # Every page repeats a "Naujausi skelbimai" block of ads from all categories, drawn with
        # the same card markup but outside the list.
        extra = (
            '<section class="listing-newest"><div class="listing-newest-grid">'
            '<div class="ad"><a itemprop="url" href="https://www.rinka.lt/skelbimas/'
            'kavaler-king-carlz-spaniel-id-5084872" class="title">x</a></div>'
            "</div></section>"
        )
        markup = read_fixture("rinka_index_city_p1.html").replace("</body>", extra + "</body>")
        sp = spider()
        details, _ = split_requests(sp, parse_index(sp, markup=markup))
        self.assertEqual(len(details), 12)
        self.assertNotIn("5084872", " ".join(r.url for r in details))

    def test_page_one_of_a_paged_list_asks_for_page_two(self) -> None:
        sp = spider()
        _, pages = split_requests(sp, parse_index(sp))
        self.assertEqual([r.url for r in pages], [CITY_URL + "?page=2"])
        self.assertEqual(pages[0].meta["page"], 2)
        self.assertEqual(walk_ends(sp), {})

    def test_the_last_page_is_the_active_one_with_no_later_page(self) -> None:
        sp = spider()
        requests = parse_index(sp, "rinka_index_city_p4.html", page=4)
        details, pages = split_requests(sp, requests)
        self.assertEqual(len(details), 7)
        self.assertEqual(pages, [])
        self.assertEqual(walk_ends(sp), {"ended": 1})

    def test_the_active_page_must_be_the_page_asked_for(self) -> None:
        sp = spider()
        parse_index(sp, "rinka_index_city_p4.html", page=3)
        self.assertNotIn("ended", walk_ends(sp))

    def test_page_one_served_again_for_page_two_is_not_complete(self) -> None:
        sp = spider()
        parse_index(sp)
        parse_index(sp, page=2)
        self.assertEqual(walk_ends(sp), {"failed": 1})

    def test_a_list_without_a_pager_ends_when_its_result_count_is_reached(self) -> None:
        # "Rasta 3 skelbimų" over three cards: the site draws no pager for a single page.
        sp = spider()
        details, pages = split_requests(
            sp, parse_index(sp, "rinka_index_district.html", index_url=DISTRICT_URL)
        )
        self.assertEqual(len(details), 3)
        self.assertEqual(pages, [])
        self.assertEqual(walk_ends(sp), {"ended": 1})

    def test_a_count_not_yet_reached_does_not_end_the_walk(self) -> None:
        markup = read_fixture("rinka_index_district.html").replace("Rasta 3", "Rasta 4")
        sp = spider()
        _, pages = split_requests(sp, parse_index(sp, markup=markup, index_url=DISTRICT_URL))
        self.assertEqual([r.meta["page"] for r in pages], [2])
        self.assertEqual(walk_ends(sp), {})

    def test_a_list_that_states_no_count_and_no_pager_says_nothing(self) -> None:
        # A redesign that drops both must not read as "one page".
        markup = re.sub(
            r"Rasta \d+ skelbim", "Randame skelbim", read_fixture("rinka_index_district.html")
        )
        sp = spider()
        _, pages = split_requests(sp, parse_index(sp, markup=markup, index_url=DISTRICT_URL))
        self.assertEqual([r.meta["page"] for r in pages], [2])
        self.assertEqual(walk_ends(sp), {})

    def test_a_count_over_the_cards_seen_so_far_is_not_the_end_of_a_paged_walk(self) -> None:
        # Page one of the town list says 43 and shows 12: no pager text may end it early.
        sp = spider()
        parse_index(sp)
        self.assertEqual(walk_ends(sp), {})

    def test_max_pages_stops_the_walk(self) -> None:
        sp = spider(max_pages="1")
        _, pages = split_requests(sp, parse_index(sp))
        self.assertEqual(pages, [])
        self.assertEqual(walk_ends(sp), {"cut": 1})

    def test_a_list_with_no_cards_ends_cleanly(self) -> None:
        for markup in (
            "<html><body>nothing</body></html>",
            '<html><body><div id="adsBlock"></div></body></html>',
        ):
            sp = spider()
            self.assertEqual(parse_index(sp, markup=markup), [])
            # No cards on the first page is never the site's word that the list ended.
            self.assertEqual(walk_ends(sp), {"empty": 1})

    def test_the_saved_empty_list_says_it_lists_none(self) -> None:
        # "Rasta 0 skelbimų" and "Skelbimų nerasta.": Kretingos r. > Parduodami namai, 2026-12-05.
        sp = spider()
        self.assertEqual(parse_index(sp, "rinka_index_empty.html", index_url=DISTRICT_URL), [])
        self.assertEqual(walk_ends(sp), {"empty": 1})
        self.assertEqual(sp.crawler.stats.get_value("nt/walks_none_listed"), 1)

    def test_a_list_with_ads_does_not_say_none(self) -> None:
        markup = read_fixture("rinka_index_city_p1.html")
        self.assertFalse(spider().site_says_none(make_response(CITY_URL, markup)))

    def test_a_page_that_is_not_the_empty_list_says_nothing(self) -> None:
        empty = read_fixture("rinka_index_empty.html")
        for markup in (
            "<html><body>nothing</body></html>",
            # the count alone, or the notice alone
            empty.replace("Skelbimų nerasta.", ""),
            re.sub(r"Rasta 0 skelbim", "Rasta 5 skelbim", empty),
            # a redesign: the notice reworded
            empty.replace("Skelbimų nerasta.", "Klaida"),
        ):
            sp = spider()
            self.assertEqual(parse_index(sp, markup=markup), [])
            self.assertIsNone(sp.crawler.stats.get_value("nt/walks_none_listed"))


def with_category(name: str):
    """A saved ad page under another category (the breadcrumb's category link)."""

    def mutate(markup: str) -> str:
        replaced, count = re.subn(
            r'(<a itemprop="item" href="[^"]*/nekilnojamojo-turto-skelbimai/[^"]+">\s*'
            r'<span itemprop="name">)[^<]+(</span>)',
            rf"\g<1>{name}\g<2>",
            markup,
            count=1,
        )
        assert count == 1
        return replaced

    return mutate


def with_subcategory(category: str, sub: str):
    """A saved ad page under a sub-category: the breadcrumb gets a fourth link, in the markup
    read on 2026-12-05 on a wanted ad ("Ieško nekilnojamojo turto" > "Perka garažus")."""

    def mutate(markup: str) -> str:
        fourth = (
            '<li itemprop="itemListElement" itemscope itemtype="http://schema.org/ListItem" >'
            '<a itemprop="item" href="https://www.rinka.lt/nekilnojamojo-turto-skelbimai/c/s">'
            f'<span itemprop="name">{sub}</span></a></li>'
        )
        replaced, count = re.subn(
            r'(<a itemprop="item" href="[^"]*/nekilnojamojo-turto-skelbimai/[^"]+">\s*'
            r'<span itemprop="name">)[^<]+(</span>\s*</a>\s*</li>)',
            lambda found: found.group(1) + category + found.group(2) + fourth,
            markup,
            count=1,
        )
        assert count == 1
        return replaced

    return mutate


def without_attribute(label: str):
    def mutate(markup: str) -> str:
        replaced, count = re.subn(
            rf"<dl>\s*<dt>{re.escape(label)}\s*:?</dt>\s*<dd>.*?</dd>\s*</dl>",
            "",
            markup,
            flags=re.S,
        )
        assert count == 1, label
        return replaced

    return mutate


def with_attribute(label: str, value: str):
    def mutate(markup: str) -> str:
        replaced, count = re.subn(
            rf"(<dt>{re.escape(label)}\s*:?</dt>\s*<dd>).*?(</dd>)",
            rf"\g<1>{value}\g<2>",
            markup,
            flags=re.S,
        )
        assert count == 1, label
        return replaced

    return mutate


class KindTest(unittest.TestCase):
    """Both scans walk the same lists; the ad page's own category and "Ką parduoda" decide.
    The words are the site's, read from ad pages on 2026-12-05 (namai, sklypai, butai, nuoma)
    and from the category menu of every list page."""

    def test_the_house_scan_takes_the_house_kinds(self) -> None:
        for kind in ("Namą", "Dalį namo", "Kotedžą"):
            with self.subTest(kind=kind):
                items = detail_items(
                    "rinka_detail_house.html",
                    HOUSE_URL,
                    "house",
                    with_attribute("Ką parduoda", kind),
                )
                self.assertEqual([i["property_type"] for i in items], ["house"])

    def test_the_site_sorts_a_cottage_flat_ad_by_its_own_word(self) -> None:
        # "Parduodamas Butas/Kotedžas ..." in the houses category says "Ką parduoda: Kotedžą".
        self.assertEqual(cottage()["property_type"], "house")

    def test_the_house_scan_skips_a_plot_page_without_a_word(self) -> None:
        sp = spider("house")
        markup = read_fixture("rinka_detail_plot.html")
        with self.assertNoLogs("rinka", "WARNING"):
            self.assertEqual(list(sp.parse_detail(make_response(PLOT_URL, markup))), [])
        self.assertEqual(sp.crawler.stats.get_value("nt/details_skipped"), 1)

    def test_the_plot_scan_skips_a_house_page_without_a_word(self) -> None:
        sp = spider("plot")
        markup = read_fixture("rinka_detail_house.html")
        with self.assertNoLogs("rinka", "WARNING"):
            self.assertEqual(list(sp.parse_detail(make_response(HOUSE_URL, markup))), [])
        self.assertEqual(sp.crawler.stats.get_value("nt/details_skipped"), 1)

    def test_a_homestead_ad_in_the_plots_category_is_a_plot_by_the_sites_word(self) -> None:
        # "IŠSKIRTINĖ SODYBA ŠALIA MIŠKO ..." is filed under Parduodami sklypai with a plot's
        # attributes (792 ares, a "menkavertis pastatas"): the site's own category decides.
        item = sodyba_plot()
        self.assertEqual(item["property_type"], "plot")
        self.assertIn("SODYBA", item["title"])
        sp = spider("house")
        url = ADS + "isskirtine-sodyba-id-4964881"
        markup = read_fixture("rinka_detail_plot_sodyba.html")
        self.assertEqual(list(sp.parse_detail(make_response(url, markup))), [])

    def test_flats_and_rentals_are_skipped_on_both_scans_without_a_word(self) -> None:
        for fixture, ad_id in (
            ("rinka_detail_flat.html", "5014243"),
            ("rinka_detail_rent.html", "5057965"),
        ):
            for target in ("house", "plot"):
                with self.subTest(fixture=fixture, target=target):
                    sp = spider(target)
                    markup = read_fixture(fixture)
                    with self.assertNoLogs("rinka", "WARNING"):
                        out = list(sp.parse_detail(make_response(f"{ADS}x-id-{ad_id}", markup)))
                    self.assertEqual(out, [])
                    self.assertEqual(sp.crawler.stats.get_value("nt/details_skipped"), 1)

    def test_every_other_category_of_the_menu_is_skipped_without_a_word(self) -> None:
        # The menu of every list page names them; none of them was read on an ad page.
        for name in (
            "Parduodami butai",
            "Butų nuoma",
            "Parduodami kambariai",
            "Kambarių nuoma",
            "Sklypų nuoma",
            "Namų nuoma",
            "Sodybų nuoma",
            "Parduodamos patalpos, pastatai",
            "Patalpų nuoma",
            "Parduodami garažai",
            "Garažų nuoma",
            "Naujos statybos projektai",
            "Trumpalaikė nuoma",
            "Nuoma poilsiavietėse, kurortuose",
            "Ieško nekilnojamojo turto",
            "Nuoma renginiams, pobūviams, vakareliams ir kt.",
            "Nekilnojamojo turto paslaugos",
        ):
            for target in ("house", "plot"):
                with self.subTest(category=name, target=target):
                    with self.assertNoLogs("rinka", "WARNING"):
                        items = detail_items(
                            "rinka_detail_house.html", HOUSE_URL, target, with_category(name)
                        )
                    self.assertEqual(items, [])

    def test_a_homestead_category_is_a_house_even_without_the_what_is_sold_row(self) -> None:
        # "Parduodamos sodybos" is the site's own word for a homestead; no ad of it was seen
        # (the list was empty), so what its attributes look like is not known.
        items = detail_items(
            "rinka_detail_house.html",
            HOUSE_URL,
            "house",
            lambda m: without_attribute("Ką parduoda")(with_category("Parduodamos sodybos")(m)),
        )
        self.assertEqual([i["property_type"] for i in items], ["house"])

    def test_a_sub_category_takes_its_categorys_word(self) -> None:
        # Read on a live ad on 2026-12-05: "Ieško nekilnojamojo turto" > "Perka garažus". The
        # wanted section's sub-categories are in no menu; the section's own word decides.
        for target in ("house", "plot"):
            with self.subTest(target=target):
                sp = spider(target)
                markup = with_subcategory("Ieško nekilnojamojo turto", "Perka garažus")(
                    read_fixture("rinka_detail_house.html")
                )
                with self.assertNoLogs("rinka", "WARNING"):
                    items = list(sp.parse_detail(make_response(HOUSE_URL, markup)))
                self.assertEqual(items, [])
                self.assertEqual(sp.crawler.stats.get_value("nt/details_skipped"), 1)

    def test_a_sale_categorys_sub_category_is_read_as_the_category(self) -> None:
        # No sale category showed a sub-category; if one does, the category's word still
        # decides and "Ką parduoda" still gates the kind.
        item = detail_item(
            "rinka_detail_house.html",
            HOUSE_URL,
            "house",
            with_subcategory("Parduodami namai", "Mūriniai namai"),
        )
        self.assertEqual(item["property_type"], "house")

    def test_an_unknown_category_with_a_sub_category_is_still_an_error(self) -> None:
        with self.assertLogs("rinka", "ERROR") as logs:
            items = detail_items(
                "rinka_detail_house.html", HOUSE_URL, "house", with_subcategory("Žemė", "Miškai")
            )
        self.assertEqual(items, [])
        self.assertIn("Miškai", logs.output[0])

    def test_a_category_the_spider_was_never_shown_is_an_error_not_a_guess(self) -> None:
        # An error makes the run partial on /scans, so the category gets added by a person.
        for target in ("house", "plot"):
            with self.subTest(target=target):
                with self.assertLogs("rinka", "ERROR") as logs:
                    items = detail_items(
                        "rinka_detail_house.html", HOUSE_URL, target, with_category("Žemė")
                    )
                self.assertEqual(items, [])
                self.assertIn("Žemė", logs.output[0])
                self.assertIn(HOUSE_URL, logs.output[0])

    def test_a_what_is_sold_word_never_shown_is_an_error_on_the_house_scan(self) -> None:
        with self.assertLogs("rinka", "ERROR") as logs:
            items = detail_items(
                "rinka_detail_house.html",
                HOUSE_URL,
                "house",
                with_attribute("Ką parduoda", "Vilą"),
            )
        self.assertEqual(items, [])
        self.assertIn("Vilą", logs.output[0])

    def test_a_house_category_ad_with_no_what_is_sold_row_is_an_error(self) -> None:
        with self.assertLogs("rinka", "ERROR"):
            items = detail_items(
                "rinka_detail_house.html", HOUSE_URL, "house", without_attribute("Ką parduoda")
            )
        self.assertEqual(items, [])

    def test_an_ad_page_with_no_category_is_an_error_too(self) -> None:
        for target in ("house", "plot"):
            with self.subTest(target=target):
                with self.assertLogs("rinka", "ERROR"):
                    items = detail_items(
                        "rinka_detail_house.html",
                        HOUSE_URL,
                        target,
                        lambda m: re.sub(
                            r"<li\s+itemprop=\"itemListElement\"[^>]*>\s*"
                            r"<a itemprop=\"item\" href=\"[^\"]*/parduodami-namai\">.*?</li>",
                            "",
                            m,
                            flags=re.S,
                        ),
                    )
                self.assertEqual(items, [])


class DistrictTest(unittest.TestCase):
    """The lists carry the poster's own choice of city, so the ad page's "Miestas / Rajonas"
    row decides whether an ad is in the scan area."""

    def test_a_plot_in_another_district_is_not_stored(self) -> None:
        # Posted under "Kretinga", a plot in Veiviržėnai, Klaipėdos r. sav.
        sp = spider("plot")
        url = ADS + "parduodamas-21a-sklypas-namu-valdos-klaipedos-r-veivirzenu-id-5042067"
        markup = read_fixture("rinka_detail_plot_klaipeda.html")
        with self.assertNoLogs("rinka", "WARNING"):
            self.assertEqual(list(sp.parse_detail(make_response(url, markup))), [])
        self.assertEqual(sp.crawler.stats.get_value("nt/details_skipped"), 1)

    def test_a_house_in_another_district_is_not_stored(self) -> None:
        items = detail_items(
            "rinka_detail_house.html",
            HOUSE_URL,
            "house",
            with_attribute("Miestas / Rajonas", "Palangos m. sav."),
        )
        self.assertEqual(items, [])

    def test_a_house_in_another_district_is_counted_as_a_skip(self) -> None:
        sp = spider("house")
        markup = with_attribute("Miestas / Rajonas", "Palangos m. sav.")(
            read_fixture("rinka_detail_house.html")
        )
        self.assertEqual(list(sp.parse_detail(make_response(HOUSE_URL, markup))), [])
        self.assertEqual(sp.crawler.stats.get_value("nt/details_skipped"), 1)

    def test_an_ad_naming_no_district_is_not_stored_is_an_error_and_is_not_counted(self) -> None:
        # Only Kretinga district ads are stored; one that cannot be placed is not guessed at.
        # A page with no "Miestas / Rajonas" row is a page that was not read (the label renamed,
        # say), not a skip on purpose: it must not look like one, or a scan that stored nothing
        # is recorded as an ok scan.
        sp = spider("house")
        markup = without_attribute("Miestas / Rajonas")(read_fixture("rinka_detail_house.html"))
        with self.assertLogs("rinka", "ERROR") as logs:
            items = list(sp.parse_detail(make_response(HOUSE_URL, markup)))
        self.assertEqual(items, [])
        self.assertIn(HOUSE_URL, logs.output[0])
        self.assertIsNone(sp.crawler.stats.get_value("nt/details_skipped"))

    def test_an_ad_posted_under_palanga_but_placed_in_the_district_is_kept(self) -> None:
        # Hand-edited page (the saved house page with its title, its breadcrumb and the poster's
        # city changed): "Parduodamas šalia Palangos" posted under "Palanga", the attribute rows
        # still say "Miestas / Rajonas: Kretingos r. sav.". The row decides, not the words.
        def mutate(markup: str) -> str:
            markup = markup.replace("Parduodamas Namas Kretingoje", "Parduodamas šalia Palangos")
            replaced, count = re.subn(r"Kretinga \|", "Palanga |", markup, count=1)
            assert count == 1
            return replaced

        item = detail_item("rinka_detail_house.html", HOUSE_URL, "house", mutate)
        self.assertEqual(item["title"], "Parduodamas šalia Palangos")
        self.assertEqual(item["municipality"], "Kretingos r. sav.")
        self.assertTrue(item["address"].endswith("Kretingos r. sav."))
        self.assertNotIn("Palang", item["address"])


def with_title(title: str):
    """A saved ad page whose heading (and breadcrumb) carry another title; hand-edited."""

    def mutate(markup: str) -> str:
        return markup.replace("Parduodamas Namas Kretingoje", title).replace(
            "Sklypas Kretingoje", title
        )

    return mutate


def with_description_opening(opening: str):
    """A saved ad page whose description opens with other words; hand-edited."""

    def mutate(markup: str) -> str:
        replaced, count = re.subn(
            r'(<p itemprop="description">)', rf"\g<1>{opening} ", markup, count=1
        )
        assert count == 1
        return replaced

    return mutate


class NotForSaleTest(unittest.TestCase):
    """A rental, a wanted or a swap ad filed under a sale category carries the sale category
    and "Ką parduoda" too, so only its words give it away. Both scans skip it and count the skip.
    The pages here are the saved ones edited by hand (title or description opening); no real
    page of the kind was saved."""

    HOUSE_SALE = ("rinka_detail_house.html", HOUSE_URL, "house")
    PLOT_SALE = ("rinka_detail_plot.html", PLOT_URL, "plot")

    def skipped(self, page, mutate) -> tuple[list, object]:
        fixture, url, target = page
        sp = spider(target)
        markup = mutate(read_fixture(fixture))
        items = list(sp.parse_detail(make_response(url, markup)))
        return items, sp.crawler.stats.get_value("nt/details_skipped")

    def test_wanted_titles_are_skipped_and_counted_on_both_scans(self) -> None:
        for page in (self.HOUSE_SALE, self.PLOT_SALE):
            for title in (
                "Ieškau namo Kretingoje",
                "Ieškome sklypo Kretingos rajone",
                "Ieško namo pirkti",
                "Pirktume namą",
                "Pirksiu sklypą",
                "Perku namą Kretingoje",
                "PERKU SKLYPĄ",
            ):
                with self.subTest(page=page[2], title=title):
                    items, skipped = self.skipped(page, with_title(title))
                    self.assertEqual(items, [])
                    self.assertEqual(skipped, 1)

    def test_rental_and_swap_titles_are_skipped_and_counted_on_both_scans(self) -> None:
        for page in (self.HOUSE_SALE, self.PLOT_SALE):
            for title in (
                "Išnuomoju namą Kretingoje",
                "Nuomojamas namas",
                "Ūkininkas ieško išsinuomoti žemės",
                "Keičiu namą į butą",
            ):
                with self.subTest(page=page[2], title=title):
                    items, skipped = self.skipped(page, with_title(title))
                    self.assertEqual(items, [])
                    self.assertEqual(skipped, 1)

    def test_a_wanted_opening_of_the_text_is_skipped_and_counted(self) -> None:
        for page in (self.HOUSE_SALE, self.PLOT_SALE):
            for opening in ("Ieškau namo.", "Ieškome sklypo.", "Perku namą.", "Pirktume namą."):
                with self.subTest(page=page[2], opening=opening):
                    items, skipped = self.skipped(page, with_description_opening(opening))
                    self.assertEqual(items, [])
                    self.assertEqual(skipped, 1)

    def test_a_wanted_word_far_down_the_text_is_not_the_opening(self) -> None:
        # Only the first 200 characters count: a sale text may say "ieškome" later on.
        later = "x " * 150 + "ieškome pirkėjo"
        item = detail_item(
            *self.HOUSE_SALE, lambda m: with_description_opening("Parduodamas namas. " + later)(m)
        )
        self.assertEqual(item["property_type"], "house")

    def test_a_sale_ad_whose_text_mentions_a_tenant_is_kept(self) -> None:
        # "nuom" is judged on the title only: a house for sale that is rented out today stays.
        for page in (self.HOUSE_SALE, self.PLOT_SALE):
            with self.subTest(page=page[2]):
                items, skipped = self.skipped(
                    page,
                    with_description_opening(
                        "Namas šiuo metu išnuomotas, nuomininkas moka nuomą, nuoma galima tęsti."
                    ),
                )
                self.assertEqual(len(items), 1)
                self.assertIsNone(skipped)

    def test_a_property_that_seeks_new_owners_or_a_buyer_is_a_sale(self) -> None:
        # A common sale cliché: what is sought is the buyer, not a property.
        for title in (
            "Jauki sodyba ieško naujų šeimininkų",
            "Namas ieško naujų savininkų",
            "Namas Kretingoje ieško pirkėjo",
            "SKLYPAS IEŠKO NAUJO ŠEIMININKO",
        ):
            with self.subTest(title=title):
                items, skipped = self.skipped(self.HOUSE_SALE, with_title(title))
                self.assertEqual(len(items), 1)
                self.assertIsNone(skipped)
        for opening in (
            "Ieškome naujų šeimininkų šiam jaukiam namui.",
            "Ieškome rimto pirkėjo.",
            "Namas ieško savo šeimininko.",
        ):
            with self.subTest(opening=opening):
                items, skipped = self.skipped(self.HOUSE_SALE, with_description_opening(opening))
                self.assertEqual(len(items), 1)
                self.assertIsNone(skipped)

    def test_a_wanted_ad_that_names_the_owner_it_would_buy_from_is_still_wanted(self) -> None:
        # "Ieškau savininko" (I look for an owner who sells) is a wanted ad's own phrase.
        for title in (
            "Ieškau namo iš savininko",
            "Ieškome sklypo tiesiai iš savininkų",
            "Ieškau savininko parduodamo namo",
            "Ieškau savininko, kuris parduotų sodybą",
            "Ieškome savininkų, parduodančių sklypus",
            "Ieškau tikro savininko (ne agentūros)",
            "Ieškau sodybos savininko",
            "Ieškome rimtų pardavėjų",
        ):
            with self.subTest(title=title):
                items, skipped = self.skipped(self.HOUSE_SALE, with_title(title))
                self.assertEqual(items, [])
                self.assertEqual(skipped, 1)

    def test_sale_titles_with_ordinary_words_are_kept(self) -> None:
        for title in ("Parduodamas namas statybai", "Parduodamas sklypas statybai Kretingoje"):
            with self.subTest(title=title):
                items, skipped = self.skipped(self.HOUSE_SALE, with_title(title))
                self.assertEqual(len(items), 1)
                self.assertIsNone(skipped)


class HouseTest(unittest.TestCase):
    def test_house_fields(self) -> None:
        item = house()
        self.assertEqual(item["source"], "rinka")
        self.assertEqual(item["source_id"], "5012387")
        self.assertEqual(item["url"], HOUSE_URL)
        self.assertEqual(item["title"], "Parduodamas Namas Kretingoje")
        self.assertEqual(item["property_type"], "house")
        self.assertEqual(item["listing_type"], "sale")
        self.assertEqual(item["price"], 89000)  # "Kaina: 89000,00 €"
        self.assertEqual(item["area_sqm"], 76)
        self.assertEqual(item["rooms"], 4)
        self.assertEqual(item["year_built"], 2023)
        self.assertEqual(item["plot_area_ares"], 6)  # "Žemės sklypas: 6", ares
        self.assertEqual(item["building_type"], "brick")
        self.assertEqual(item["heating_type"], "dujomis")

    def test_the_area_has_a_dot_for_its_decimal_mark(self) -> None:
        # The price says "89000,00", the area "86.74": the two fields use two marks.
        item = house_part()
        self.assertEqual(item["area_sqm"], 86.74)
        self.assertEqual(item["plot_area_ares"], 2)
        self.assertEqual(item["rooms"], 4)
        self.assertEqual(item["price"], 60000)

    def test_the_address_names_the_street_the_place_and_the_district(self) -> None:
        item = house()
        self.assertEqual(item["address"], "Sodžiaus g., Kretinga, Kretingos r. sav.")
        self.assertEqual(item["city"], "Kretinga")
        self.assertEqual(item["municipality"], "Kretingos r. sav.")

    def test_a_village_is_the_city_and_is_spelt_as_the_site_does(self) -> None:
        item = house_part()
        self.assertEqual(item["address"], "Sodų g., Padvariai, Kretingos r. sav.")
        self.assertEqual(item["city"], "Padvariai")
        self.assertEqual(cottage()["city"], "Raguviškiai")

    def test_a_dash_for_the_street_is_no_street(self) -> None:
        item = detail_item(
            "rinka_detail_house.html", HOUSE_URL, "house", with_attribute("Gatvė", "-")
        )
        self.assertEqual(item["address"], "Kretinga, Kretingos r. sav.")

    def test_the_posting_date_is_kept_in_raw_data(self) -> None:
        item = house()
        self.assertEqual(item["raw_data"]["posted"], "2023-06-21")
        self.assertEqual(plot()["raw_data"]["posted"], "2026-06-23")
        self.assertEqual(house_part()["raw_data"]["posted"], "2023-04-05")

    def test_raw_data_keeps_the_category_and_the_pages_own_facts(self) -> None:
        raw = house()["raw_data"]
        self.assertEqual(raw["category"], "Parduodami namai")
        self.assertEqual(raw["facts"]["Ką parduoda"], "Namą")
        self.assertEqual(raw["facts"]["Miestas / Rajonas"], "Kretingos r. sav.")
        self.assertEqual(raw["facts"]["Būklė"], "statomas")

    def test_photos_are_the_ads_own_unique_absolute_urls(self) -> None:
        photos = house()["photo_urls"]
        self.assertEqual(len(photos), 4)
        self.assertEqual(len(set(photos)), 4)
        self.assertTrue(all(u.startswith("https://www.rinka.lt/storage/") for u in photos))
        self.assertFalse(any("/img/default/" in u for u in photos))

    def test_the_description_is_the_listings_own_text(self) -> None:
        text = house()["description"]
        self.assertTrue(text.startswith("RAMIOJE, INTENSYVIAI AUGANČIOJE gyvenvietėje"))
        self.assertIn("BENDRA INFORMACIJA", text)
        self.assertIn("\n", text)  # the <br> breaks are line breaks

    def test_no_contact_data_reaches_the_item(self) -> None:
        for fixture in (
            "rinka_detail_house.html",
            "rinka_detail_house_part.html",
            "rinka_detail_plot.html",
            "rinka_detail_plot_sodyba.html",
        ):
            # The fixture really carries the redacted broker (box, phone, e-mail line), so this
            # test has teeth.
            self.assertIn("+370 600 00000", read_fixture(fixture))
        self.assertIn("Agentas Pavardenis", read_fixture("rinka_detail_house.html"))
        self.assertIn("agent@example.invalid", read_fixture("rinka_detail_house.html"))
        for item in (house(), house_part(), cottage(), plot(), sodyba_plot()):
            blob = dumped(item)
            for value in PLACEHOLDERS:
                self.assertNotIn(value, blob)
            self.assertNotRegex(blob, r"\+370|@|[Tt]el\.|Mob\.|El\. ?p\.|example\.invalid|ekspert")

    def test_the_item_passes_the_listing_pipelines(self) -> None:
        sp = spider("house")
        out = run_pipelines(sp, house())
        self.assertEqual(out["price"], 89000.0)
        self.assertEqual(out["currency"], "EUR")
        self.assertEqual(out["year_built"], 2023)
        self.assertEqual(out["property_type"], "house")
        self.assertEqual(out["area_sqm"], 76.0)

    def test_no_sold_or_reserved_mark_is_read(self) -> None:
        # The ad pages show no badge; "Prekė parduota" is only an option of the report form.
        self.assertNotIn("_status_marks", house())
        self.assertNotIn("_status_marks", plot())

    def test_page_without_a_listing_yields_nothing(self) -> None:
        for target in ("house", "plot"):
            response = make_response(HOUSE_URL, "<html><body>403</body></html>")
            self.assertEqual(list(spider(target).parse_detail(response)), [])
        # An index page is not an ad either.
        index = read_fixture("rinka_index_city_p1.html")
        self.assertEqual(list(spider("house").parse_detail(make_response(HOUSE_URL, index))), [])

    def test_the_price_the_site_does_not_state_is_the_words(self) -> None:
        markup = read_fixture("rinka_detail_house.html")
        markup = re.sub(r"Kaina:\s*89000,00\s*&euro;", "Kaina: Nenurodyta", markup)
        item = list(spider("house").parse_detail(make_response(HOUSE_URL, markup)))[0]
        self.assertEqual(item["price"], "Nenurodyta")

    def test_the_price_is_the_ads_not_the_similar_ads(self) -> None:
        # The ad page lists the same seller's other ads below ("Kiti vartotojo skelbimai") with
        # their own prices and cards of the same markup. This saved page keeps that block (the
        # first three of its cards: 75000, 90000 and 160000 euro); its own price is 89000.
        markup = read_fixture("rinka_detail_house_related.html")
        self.assertIn("Kiti vartotojo skelbimai", markup)
        self.assertIn("75000,00", markup)
        item = list(spider("house").parse_detail(make_response(HOUSE_URL, markup)))[0]
        self.assertEqual(item["price"], 89000)
        self.assertEqual(house()["price"], 89000)
        self.assertEqual(plot()["price"], 120000)
        # Nor are the other ads' pictures this ad's.
        self.assertEqual(item["photo_urls"], house()["photo_urls"])
        self.assertFalse(any("5014243" in url for url in item["photo_urls"]))


class PlotTest(unittest.TestCase):
    def test_plot_fields(self) -> None:
        item = plot()
        self.assertEqual(item["property_type"], "plot")
        self.assertEqual(item["listing_type"], "sale")
        self.assertEqual(item["source_id"], "5079213")
        self.assertEqual(item["url"], PLOT_URL)
        self.assertEqual(item["title"], "Sklypas Kretingoje")
        self.assertEqual(item["price"], 120000)
        self.assertEqual(item["plot_area_ares"], 30)  # "Sklypo plotas arais: 30"
        for field in BUILDING_FIELDS:
            self.assertIsNone(item.get(field), field)

    def test_the_plot_size_of_a_large_plot_is_in_ares(self) -> None:
        self.assertEqual(sodyba_plot()["plot_area_ares"], 792)

    def test_plot_address_names_the_district(self) -> None:
        item = plot()
        self.assertEqual(item["address"], "Kretinga, Kretingos r. sav.")
        self.assertEqual(item["city"], "Kretinga")
        self.assertEqual(item["municipality"], "Kretingos r. sav.")

    def test_plot_land_facts(self) -> None:
        raw = plot()["raw_data"]
        self.assertEqual(raw["land_purpose"], "gyvenamajai statybai")
        # Only the utilities field is read as the structured list: "Kitos ypatybės" holds
        # words like "vandens telkinys" that are not a utility.
        self.assertEqual(
            raw["features"],
            [
                "komunikacijos šalia",
                "elektra",
                "miesto vandentiekis",
                "miesto kanalizacija",
            ],
        )
        self.assertEqual(
            raw["utilities"], ["elektra", "miesto vandentiekis", "miesto kanalizacija"]
        )
        self.assertEqual(raw["category"], "Parduodami sklypai")

    def test_a_plot_page_without_the_utilities_field_has_no_structured_list(self) -> None:
        item = detail_item(
            "rinka_detail_plot.html",
            PLOT_URL,
            "plot",
            without_attribute("Komunikacijos, kanalizacija, vanduo"),
        )
        self.assertNotIn("utilities", item["raw_data"])
        self.assertNotIn("features", item["raw_data"])

    def test_plot_photos_and_description(self) -> None:
        item = plot()
        self.assertEqual(len(item["photo_urls"]), len(set(item["photo_urls"])))
        self.assertTrue(item["description"].startswith("Parduodamas 30 arų namų valdos sklypas"))

    def test_a_contact_line_of_a_plot_description_is_cut(self) -> None:
        # "Kreiptis+<number>" was the last line of the ad.
        self.assertNotIn("Kreiptis", plot()["description"])

    def test_the_plot_item_passes_the_listing_pipelines(self) -> None:
        out = run_pipelines(spider("plot"), plot())
        self.assertEqual(out["price"], 120000.0)
        self.assertEqual(out["currency"], "EUR")
        self.assertEqual(out["plot_area_ares"], 30.0)
        self.assertEqual(out["property_type"], "plot")
        text = dumped(out)
        for value in PLACEHOLDERS:
            self.assertNotIn(value, text)


if __name__ == "__main__":
    unittest.main()
