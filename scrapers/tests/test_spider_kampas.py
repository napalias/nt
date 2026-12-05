"""Kampas.lt spider against saved pages (no network).

    bash scripts/wt.sh scrapers python -m unittest discover -s tests -p "test_spider_kampas.py"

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

from realestate_spiders.availability import Availability, availability
from realestate_spiders.spiders.listings.base import ListingSpider
from realestate_spiders.spiders.listings.kampas import KampasSpider

HOUSES = "https://www.kampas.lt/namai-kretingoje"
HOMESTEADS = "https://www.kampas.lt/sodybos-kretingoje"
PLOTS = "https://www.kampas.lt/sklypai-kretingoje"
ADS = "https://www.kampas.lt/skelbimai/"
HOUSE_AD = (
    ADS + "namas-kretingoje-padvariu-k-vilties-g-parduodami-modernus-a-klases-kotedzai-su-6-1083885"
)
SODYBA_AD = (
    ADS + "namas-kretingoje-klibiu-k-salantu-g-parduodama-sodyba-prie-upelio-su-44-aru-namu-1085565"
)
PLOT_AD = (
    ADS + "sklypas-kretingoje-jokubavo-k-zalioji-g-parduodamas-12-aru-kampinis-sklypas-1085200"
)
BUILDING_FIELDS = ("area_sqm", "rooms", "year_built", "total_floors", "building_type")


def spider(target=None, **kwargs) -> KampasSpider:
    return make_spider(KampasSpider, **({"target": target} if target else {}), **kwargs)


def parse_index(sp, fixture="kampas_index_namai_p1.html", page=1, index_url=HOUSES, markup=None):
    markup = markup or read_fixture(fixture)
    response = make_response(index_url, markup, index_url=index_url, page=page)
    return list(sp.parse_index(response))


def detail_item(fixture: str, url: str, target: str):
    items = list(spider(target).parse_detail(make_response(url, read_fixture(fixture))))
    assert len(items) == 1, items
    return items[0]


FIRST_LIST = '<div data-testid="search-results-list">'
PAGE_TWO = "kampas_index_namai_p2.html"
# A card the saved page was trimmed to: its id and its link, nothing else.
LINK_ONLY_CARD = re.compile(
    r'<div test-id="\d+" data-testid="listing-card-\d+"> <a href="[^"]*"> </a> </div>'
)


def page_one_in_full() -> str:
    """The saved page 1 holds 3 of its 18 cards. A walk ends only once it has read as many ads
    as the site counts, so the 15 cards left out are put back as link-only cards. Their ids
    are made up: the full page 1 was not saved."""
    cards = "".join(
        f'<div data-testid="listing-card-{9000000 + n}">'
        f'<a href="/skelbimai/namas-kretingoje-{9000000 + n}"></a></div>'
        for n in range(15)
    )
    markup = read_fixture("kampas_index_namai_p1.html")
    assert markup.count(FIRST_LIST) == 1
    return markup.replace(FIRST_LIST, FIRST_LIST + cards)


def house():
    return detail_item("kampas_detail_house.html", HOUSE_AD, "house")


def sodyba():
    return detail_item("kampas_detail_sodyba.html", SODYBA_AD, "house")


def plot():
    return detail_item("kampas_detail_plot.html", PLOT_AD, "plot")


class StartTest(unittest.TestCase):
    def test_uses_the_shared_base(self) -> None:
        self.assertTrue(issubclass(KampasSpider, ListingSpider))

    def test_houses_walk_the_house_and_homestead_lists_and_plots_the_plot_list(self) -> None:
        source = get_source("kampas")
        self.assertEqual([r.url for r in collect_start(spider("house"))], [HOUSES, HOMESTEADS])
        self.assertEqual([r.url for r in collect_start(spider("plot"))], [PLOTS])
        self.assertEqual(source.target("house").start_urls, (HOUSES, HOMESTEADS))
        self.assertEqual(source.target("plot").start_urls, (PLOTS,))
        self.assertEqual(spider().target, "house")
        self.assertEqual(spider().region, "kretinga")
        self.assertEqual(spider(max_pages="1").max_pages, 1)

    def test_pages_are_added_as_page_param(self) -> None:
        sp = spider()
        self.assertEqual(sp.page_url(HOUSES, 1), HOUSES)
        self.assertEqual(sp.page_url(HOUSES, 2), HOUSES + "?page=2")

    def test_the_registry_entry_is_plain_polite_and_on_the_schedule(self) -> None:
        source = get_source("kampas")
        self.assertEqual(source.fetch_mode.value, "plain")
        self.assertGreaterEqual(source.delay_s, 3)
        # switched on after the real crawls of 2026-12-05 (21 houses, 18 plots) were read
        self.assertTrue(source.enabled)
        # headroom over the 5 pages of plots seen on 2026-12-05
        self.assertGreaterEqual(int(source.spider_args["max_pages"]), 8)

    def test_no_browser_is_started(self) -> None:
        handlers = KampasSpider.custom_settings["DOWNLOAD_HANDLERS"]
        for scheme in ("http", "https"):
            self.assertNotIn("playwright", handlers[scheme].lower())

    def test_polite_settings(self) -> None:
        self.assertGreaterEqual(KampasSpider.custom_settings["DOWNLOAD_DELAY"], 3)
        self.assertEqual(KampasSpider.custom_settings["CONCURRENT_REQUESTS_PER_DOMAIN"], 1)


class IndexTest(unittest.TestCase):
    def test_every_result_card_gets_one_detail_request(self) -> None:
        sp = spider()
        details, pages = split_requests(sp, parse_index(sp))
        self.assertEqual(len(details), 3)
        self.assertTrue(all(r.url.startswith(ADS) for r in details))
        self.assertEqual(details[0].url, HOUSE_AD)
        self.assertEqual(sp.crawler.stats.get_value("nt/links_seen"), 3)
        self.assertEqual([r.url for r in pages], [HOUSES + "?page=2"])

    def test_page_one_of_two_is_not_the_last(self) -> None:
        sp = spider()
        parse_index(sp)
        self.assertEqual(walk_ends(sp), {})

    def test_the_last_page_says_so_twice_and_the_walk_ends(self) -> None:
        # "Rodoma: 19 - 30 iš 30 rezultatų" and "2 psl. iš 2", and the walk read 18 + 12 ads
        sp = spider()
        parse_index(sp, markup=page_one_in_full())
        details, pages = split_requests(sp, parse_index(sp, PAGE_TWO, page=2))
        self.assertEqual(len(details), 12)
        self.assertEqual(pages, [])
        self.assertEqual(walk_ends(sp), {"ended": 1})

    def test_the_last_pages_words_do_not_end_a_walk_that_read_too_few_ads(self) -> None:
        # The saved page 1 as it is, 3 of its 18 cards: 3 + 12 is not the 30 the site counts.
        # A walk that ended here as complete would count the 15 unread ads as removed.
        sp = spider()
        parse_index(sp)
        parse_index(sp, PAGE_TWO, page=2)
        self.assertNotIn("ended", walk_ends(sp))

    def test_a_last_page_whose_cards_were_not_read_is_not_a_complete_walk(self) -> None:
        # The similar-ads heading above the results (never seen): no card of the page is read.
        page = read_fixture(PAGE_TWO)
        heading = "<div><h2>Panašūs skelbimai</h2></div>"
        self.assertEqual(page.count(heading), 1)
        markup = page.replace(heading, "").replace(FIRST_LIST, heading + FIRST_LIST, 1)
        sp = spider()
        parse_index(sp, markup=page_one_in_full())
        details, _ = split_requests(sp, parse_index(sp, page=2, markup=markup))
        self.assertEqual(details, [])
        self.assertNotIn("ended", walk_ends(sp))

    def test_similar_ads_under_the_results_are_not_followed(self) -> None:
        sp = spider()
        details, _ = split_requests(sp, parse_index(sp, PAGE_TWO, page=2))
        similar = {"1083885", "1085565"}
        self.assertEqual(len(details), 12)
        self.assertFalse(any(r.url.rsplit("-", 1)[1] in similar for r in details))

    def test_a_single_page_list_ends_by_its_own_count(self) -> None:
        # "Rodoma: 1 - 8 iš 8 rezultatų", "1 psl. iš 1", no pager at all, and 8 ads read
        sp = spider()
        details, pages = split_requests(
            sp, parse_index(sp, "kampas_index_sodybos.html", index_url=HOMESTEADS)
        )
        self.assertEqual(len(details), 8)
        self.assertEqual(pages, [])
        self.assertEqual(walk_ends(sp), {"ended": 1})

    def test_a_single_page_list_that_read_too_few_ads_is_not_complete(self) -> None:
        markup, dropped = LINK_ONLY_CARD.subn("", read_fixture("kampas_index_sodybos.html"), 2)
        self.assertEqual(dropped, 2)
        sp = spider()
        parse_index(sp, index_url=HOMESTEADS, markup=markup)
        self.assertNotIn("ended", walk_ends(sp))

    def test_the_last_pages_words_for_another_page_do_not_end_the_walk(self) -> None:
        # The page asked for is 1; the page served says it is page 2 of 2. Its count is made
        # one this walk reaches, so only the page line stands in the way.
        markup = read_fixture(PAGE_TWO).replace("19 - 30 iš 30", "1 - 12 iš 12")
        sp = spider()
        parse_index(sp, page=1, markup=markup)
        self.assertEqual(walk_ends(sp), {})
        asked_for_page_two = spider()
        parse_index(asked_for_page_two, page=2, markup=markup)
        self.assertEqual(walk_ends(asked_for_page_two), {"ended": 1})

    def test_a_count_without_the_page_line_is_not_enough(self) -> None:
        markup = re.sub(r"<div>\d+ psl\. iš \d+</div>", "", read_fixture(PAGE_TWO))
        sp = spider()
        parse_index(sp, markup=page_one_in_full())
        parse_index(sp, page=2, markup=markup)
        self.assertEqual(walk_ends(sp), {})

    def test_a_count_that_is_not_reached_is_not_the_last(self) -> None:
        markup = read_fixture(PAGE_TWO).replace("19 - 30 iš 30", "19 - 30 iš 36")
        sp = spider()
        parse_index(sp, markup=page_one_in_full())
        parse_index(sp, page=2, markup=markup)
        self.assertEqual(walk_ends(sp), {})

    def test_a_count_with_a_thousands_space_is_one_number(self) -> None:
        # "iš 1 250" read as 1 would end the walk on its first 8 ads
        markup = read_fixture("kampas_index_sodybos.html").replace(
            "1 - 8 iš 8", "1 - 1 250 iš 1 250"
        )
        sp = spider()
        parse_index(sp, index_url=HOMESTEADS, markup=markup)
        self.assertNotIn("ended", walk_ends(sp))

    def test_a_count_of_zero_is_no_evidence(self) -> None:
        markup = read_fixture("kampas_index_sodybos.html").replace("1 - 8 iš 8", "0 - 0 iš 0")
        sp = spider()
        parse_index(sp, index_url=HOMESTEADS, markup=markup)
        self.assertNotIn("ended", walk_ends(sp))

    def test_page_one_served_again_for_page_two_is_not_complete(self) -> None:
        sp = spider()
        parse_index(sp)
        parse_index(sp, page=2)
        self.assertEqual(walk_ends(sp), {"failed": 1})

    def test_a_list_with_no_cards_ends_cleanly_and_is_never_complete(self) -> None:
        for markup in (
            "<html><body>nothing</body></html>",
            '<html><body><div data-testid="search-results-list"></div></body></html>',
        ):
            sp = spider()
            self.assertEqual(parse_index(sp, markup=markup), [])
            self.assertEqual(walk_ends(sp), {"empty": 1})

    def test_the_similar_ads_of_an_empty_list_are_not_its_results(self) -> None:
        # The site's empty list was never seen. If it shows "Panašūs skelbimai" with cards, those
        # are not the walk's links.
        page = read_fixture("kampas_index_namai_p2.html")
        similar = page[page.index("<div><h2>Panašūs skelbimai</h2></div>") :]
        markup = "<html><body>" + similar
        sp = spider()
        self.assertEqual(parse_index(sp, markup=markup), [])
        self.assertEqual(walk_ends(sp), {"empty": 1})

    def test_the_empty_list_has_no_known_words(self) -> None:
        # No real empty page was saved, so the default stands: nothing is claimed.
        sp = spider()
        response = make_response(HOUSES, "<html><body></body></html>")
        self.assertFalse(sp.site_says_none(response))

    def test_max_pages_stops_the_walk(self) -> None:
        sp = spider(max_pages="1")
        _, pages = split_requests(sp, parse_index(sp))
        self.assertEqual(pages, [])
        self.assertEqual(walk_ends(sp), {"cut": 1})


def as_kind(kind: str | None, fixture: str = "kampas_detail_house.html") -> str:
    markup = read_fixture(fixture)
    heading = re.search(r"(<h1>)([^<]*?) pardavimui,", markup)
    assert heading, fixture
    return markup.replace(heading[0], f"{heading[1]}{kind} pardavimui," if kind else "<h1>x,")


def read_as(kind: str | None, target: str):
    sp = spider(target)
    return sp, list(sp.parse_detail(make_response(HOUSE_AD, as_kind(kind))))


class KindTest(unittest.TestCase):
    def test_the_house_scan_takes_the_house_kinds(self) -> None:
        for kind in ("Namas", "Sodyba", "Kotedžas", "Sodo namas", "Namo dalis"):
            with self.subTest(kind=kind):
                _, items = read_as(kind, "house")
                self.assertEqual([i["property_type"] for i in items], ["house"])

    def test_the_house_scan_skips_what_is_not_a_house_without_a_word(self) -> None:
        for kind in ("Sklypas", "Butas", "Patalpa", "Garažas"):
            with self.subTest(kind=kind), self.assertNoLogs("kampas", "WARNING"):
                sp, items = read_as(kind, "house")
                self.assertEqual(items, [])
                self.assertEqual(sp.crawler.stats.get_value("nt/details_skipped"), 1)

    def test_the_plot_scan_takes_plots_only(self) -> None:
        items = list(
            spider("plot").parse_detail(
                make_response(PLOT_AD, read_fixture("kampas_detail_plot.html"))
            )
        )
        self.assertEqual([i["property_type"] for i in items], ["plot"])
        for kind in ("Namas", "Sodyba", "Kotedžas", "Butas"):
            with self.subTest(kind=kind), self.assertNoLogs("kampas", "WARNING"):
                sp, items = read_as(kind, "plot")
                self.assertEqual(items, [])
                self.assertEqual(sp.crawler.stats.get_value("nt/details_skipped"), 1)

    def test_a_kind_the_spider_was_never_shown_is_an_error_not_a_guess(self) -> None:
        for target in ("house", "plot"):
            with self.subTest(target=target):
                with self.assertLogs("kampas", "ERROR") as logs:
                    _, items = read_as("Dvaras", target)
                self.assertEqual(items, [])
                self.assertIn("Dvaras", logs.output[0])


class HouseTest(unittest.TestCase):
    def test_kotedzas_fields(self) -> None:
        item = house()
        self.assertEqual(item["source"], "kampas")
        self.assertEqual(item["source_id"], "1083885")
        self.assertEqual(item["url"], HOUSE_AD)
        self.assertEqual(item["title"], "Kotedžas, Vilties g., Padvarių k.")
        self.assertEqual(item["property_type"], "house")
        self.assertEqual(item["listing_type"], "sale")
        self.assertEqual(item["price"], 149900)
        self.assertEqual(item["area_sqm"], 85)
        self.assertEqual(item["rooms"], 4)
        self.assertEqual(item["total_floors"], 1)
        self.assertEqual(item["year_built"], 2026)
        self.assertEqual(item["building_type"], "brick")  # "Konstrukcija: Plytinis"
        self.assertEqual(item["plot_area_ares"], 6)

    def test_sodyba_fields_and_a_decimal_plot_size(self) -> None:
        item = sodyba()
        self.assertEqual(item["source_id"], "1085565")
        self.assertEqual(item["title"], "Sodyba, Salantų g., Klibių k.")
        self.assertEqual(item["price"], 72000)
        self.assertEqual(item["area_sqm"], 104)
        self.assertEqual(item["rooms"], 5)
        self.assertEqual(item["total_floors"], 2)
        self.assertEqual(item["year_built"], 1979)
        self.assertEqual(item["building_type"], "wooden")
        self.assertEqual(item["plot_area_ares"], 43.3)  # this site's decimal mark is a dot

    def test_the_address_names_the_place_and_the_district(self) -> None:
        item = house()
        self.assertEqual(item["address"], "Vilties g., Padvarių k., Kretingos r. sav.")
        self.assertEqual(item["city"], "Padvariai")
        self.assertEqual(item["municipality"], "Kretingos r. sav.")

    def test_the_map_pin_is_read_from_the_page_data(self) -> None:
        item = house()
        self.assertEqual(item["latitude"], 55.9133134)
        self.assertEqual(item["longitude"], 21.2783178)
        self.assertEqual(item["location_precision"], "street")

    def test_a_pin_outside_lithuania_is_not_kept(self) -> None:
        markup = read_fixture("kampas_detail_house.html").replace("55.9133134", "5.9133134")
        (item,) = spider("house").parse_detail(make_response(HOUSE_AD, markup))
        self.assertNotIn("latitude", item)
        self.assertNotIn("longitude", item)

    def test_a_page_without_the_data_block_still_gives_the_ad(self) -> None:
        markup = re.sub(
            r"<script type=\"application/json\".*?</script>",
            "",
            read_fixture("kampas_detail_house.html"),
            flags=re.S,
        )
        (item,) = spider("house").parse_detail(make_response(HOUSE_AD, markup))
        self.assertEqual(item["price"], 149900)
        self.assertNotIn("latitude", item)
        self.assertEqual(item["_status_marks"], [])

    def test_photos_are_the_ads_own_absolute_urls(self) -> None:
        photos = house()["photo_urls"]
        self.assertEqual(len(photos), 3)
        self.assertEqual(len(set(photos)), 3)
        self.assertTrue(all(u.startswith("https://i.kampas.lt/images/") for u in photos))

    def test_description_is_the_listings_own_text_with_line_breaks(self) -> None:
        text = house()["description"]
        self.assertTrue(text.startswith("PARDUODAMI MODERNŪS A++ KLASĖS KOTEDŽAI"))
        self.assertIn("Grindinis šildymas", text)
        self.assertIn("\n", text)

    def test_no_contact_data_reaches_the_item(self) -> None:
        for fixture in (
            "kampas_detail_house.html",
            "kampas_detail_sodyba.html",
            "kampas_detail_plot.html",
        ):
            # The fixture really carries the placeholders, so this test has teeth.
            self.assertIn("Agentas Pavardenis", read_fixture(fixture))
            self.assertIn("+370 600 00000", read_fixture(fixture))
        for item in (house(), sodyba(), plot()):
            blob = dumped(item)
            for value in PLACEHOLDERS:
                self.assertNotIn(value, blob)
            self.assertNotRegex(blob, r"\+370|@|tel[.:]|telephone")

    def test_the_item_passes_the_listing_pipelines(self) -> None:
        out = run_pipelines(spider("house"), house())
        self.assertEqual(out["price"], 149900.0)
        self.assertEqual(out["currency"], "EUR")
        self.assertEqual(out["year_built"], 2026)
        self.assertEqual(out["property_type"], "house")

    def test_a_house_page_with_no_price_gives_none_not_a_guess(self) -> None:
        markup = re.sub(
            r'<meta itemprop="price" value="\d+">', "", read_fixture("kampas_detail_house.html")
        )
        (item,) = spider("house").parse_detail(make_response(HOUSE_AD, markup))
        self.assertIsNone(item.get("price"))

    def test_a_plot_page_on_the_house_scan_is_skipped(self) -> None:
        sp = spider("house")
        markup = read_fixture("kampas_detail_plot.html")
        self.assertEqual(list(sp.parse_detail(make_response(PLOT_AD, markup))), [])

    def test_page_without_a_listing_yields_nothing(self) -> None:
        for target in ("house", "plot"):
            response = make_response(HOUSE_AD, "<html><body>Puslapis nerastas</body></html>")
            self.assertEqual(list(spider(target).parse_detail(response)), [])


class StatusTest(unittest.TestCase):
    def test_an_active_ad_carries_only_the_sites_own_active_words(self) -> None:
        item = house()
        self.assertEqual(item["_status_marks"], ["active"])
        self.assertIsNone(availability(item["_status_marks"]))

    def test_the_deal_status_goes_on_as_a_mark(self) -> None:
        # What the site writes for a reserved or sold ad was never seen: the value is passed on
        # as it stands and the availability vocabulary decides.
        markup = read_fixture("kampas_detail_house.html").replace(
            '"active","active",true', '"active","reserved",true'
        )
        (item,) = spider("house").parse_detail(make_response(HOUSE_AD, markup))
        self.assertEqual(availability(item["_status_marks"]), Availability.RESERVED)
        markup = markup.replace('"reserved"', '"sold"')
        (item,) = spider("house").parse_detail(make_response(HOUSE_AD, markup))
        self.assertEqual(availability(item["_status_marks"]), Availability.SOLD)


class PlotTest(unittest.TestCase):
    def test_plot_fields(self) -> None:
        item = plot()
        self.assertEqual(item["property_type"], "plot")
        self.assertEqual(item["listing_type"], "sale")
        self.assertEqual(item["source_id"], "1085200")
        self.assertEqual(item["url"], PLOT_AD)
        self.assertEqual(item["title"], "Sklypas, Žalioji g., Jokūbavo k.")
        self.assertEqual(item["price"], 8700)
        # "Sklypo plotas (a): 12"; the "Plotas a" row and the 1200 m² of the page data say the same
        self.assertEqual(item["plot_area_ares"], 12.0)
        self.assertEqual(item["raw_data"]["land_purpose"], "Kita")
        self.assertEqual(len(item["photo_urls"]), 3)
        for field in BUILDING_FIELDS:
            self.assertIsNone(item.get(field), field)

    def test_plot_utilities_come_from_the_feature_list(self) -> None:
        raw = plot()["raw_data"]
        self.assertIn("Elektra", raw["features"])
        self.assertIn("Elektra", raw["utilities"])
        self.assertNotIn("Kraštinis sklypas", raw["utilities"])

    def test_plot_address_names_the_district(self) -> None:
        item = plot()
        self.assertEqual(item["address"], "Žalioji g., Jokūbavo k., Kretingos r. sav.")
        self.assertEqual(item["city"], "Jokūbavas")
        self.assertEqual(item["municipality"], "Kretingos r. sav.")

    def test_the_plot_pin(self) -> None:
        item = plot()
        self.assertIsNotNone(item.get("latitude"))
        self.assertEqual(item["location_precision"], "street")

    def test_the_plot_item_passes_the_listing_pipelines(self) -> None:
        out = run_pipelines(spider("plot"), plot())
        self.assertEqual(out["price"], 8700.0)
        self.assertEqual(out["currency"], "EUR")
        self.assertEqual(out["plot_area_ares"], 12.0)
        self.assertEqual(out["property_type"], "plot")
        text = dumped(out)
        for value in PLACEHOLDERS:
            self.assertNotIn(value, text)

    def test_a_house_page_on_the_plot_scan_is_skipped(self) -> None:
        sp = spider("plot")
        markup = read_fixture("kampas_detail_house.html")
        self.assertEqual(list(sp.parse_detail(make_response(HOUSE_AD, markup))), [])


def changed(fixture: str, *swaps: tuple[str, str]) -> str:
    """A saved page with some of its markup replaced; every pattern must be on the page."""
    markup = read_fixture(fixture)
    for pattern, replacement in swaps:
        markup, count = re.subn(pattern, replacement, markup, flags=re.DOTALL)
        assert count == 1, (pattern, count)
    return markup


def read_changed(fixture: str, url: str, target: str, *swaps: tuple[str, str]):
    (item,) = spider(target).parse_detail(make_response(url, changed(fixture, *swaps)))
    return item


class DistrictTest(unittest.TestCase):
    """Only an ad whose own heading names Kretingos r. sav. is stored. A list can carry a
    promoted or a similar ad from elsewhere, and the site writes a city municipality with no
    "sav." at all ("Palanga", "Klaipėda, Baltija" on its national list)."""

    # the heading only: the same words are in the breadcrumb, the title and the data block
    PLACE = r"(<h1>[^<]*? pardavimui,\s+)Kretingos r\. sav\., Padvariai, Vilties g\."

    def read(self, place: str):
        sp = spider("house")
        markup = changed("kampas_detail_house.html", (self.PLACE, r"\g<1>" + place))
        return sp, list(sp.parse_detail(make_response(HOUSE_AD, markup)))

    def test_an_ad_from_elsewhere_is_skipped_and_counted(self) -> None:
        for place in (
            "Klaipėdos r. sav., Kretingalė, Liepų g.",
            "Palanga, Vanagupės g.",
            "Klaipėda, Baltija",
            "Šventoji",
        ):
            with self.subTest(place=place):
                sp, items = self.read(place)
                self.assertEqual(items, [])
                self.assertEqual(sp.crawler.stats.get_value("nt/details_skipped"), 1)

    def test_a_heading_that_names_no_place_is_skipped_and_counted(self) -> None:
        sp, items = self.read("")
        self.assertEqual(items, [])
        self.assertEqual(sp.crawler.stats.get_value("nt/details_skipped"), 1)

    def test_the_districts_own_town_is_kept(self) -> None:
        sp, items = self.read("Kretingos r. sav., Kretinga, Vilniaus g.")
        self.assertEqual([item["city"] for item in items], ["Kretinga"])
        self.assertEqual([item["municipality"] for item in items], ["Kretingos r. sav."])
        self.assertIsNone(sp.crawler.stats.get_value("nt/details_skipped"))


class PageDataTest(unittest.TestCase):
    def test_another_ads_record_is_not_this_ads_data(self) -> None:
        # The block also lists similar ads. A record with another id gives no pin and no status.
        item = read_changed(
            "kampas_detail_plot.html", PLOT_AD, "plot", (r'\},1085200,"sklypas', '},999,"sklypas')
        )
        self.assertNotIn("latitude", item)
        self.assertEqual(item["_status_marks"], [])
        self.assertEqual(item["source_id"], "1085200")

    def test_without_the_data_block_the_features_are_the_ones_the_page_draws(self) -> None:
        item = read_changed(
            "kampas_detail_plot.html",
            PLOT_AD,
            "plot",
            (r'<script type="application/json".*?</script>', ""),
        )
        self.assertEqual(item["raw_data"]["features"], plot()["raw_data"]["features"])
        self.assertIn("Elektra", item["raw_data"]["utilities"])

    def test_a_plot_with_no_feature_at_all_claims_nothing_about_utilities(self) -> None:
        # "No feature listed" is not "no utility": the seller may have ticked nothing.
        item = read_changed(
            "kampas_detail_plot.html",
            PLOT_AD,
            "plot",
            (r'"taxonomyTerms":24\}', '"taxonomyTerms":18}'),
            (r"<h3>Įrengta</h3>", "<h3>Kita</h3>"),
        )
        self.assertNotIn("features", item["raw_data"])
        self.assertNotIn("utilities", item["raw_data"])

    def test_the_ad_id_is_read_once(self) -> None:
        markup = read_fixture("kampas_detail_plot.html")
        tag = re.search(r'<[^>]*id="classified-id"[^>]*>[^<]*</[a-z]+>', markup)
        self.assertIsNotNone(tag)
        twice = markup.replace(tag[0], tag[0] + tag[0])
        (item,) = spider("plot").parse_detail(make_response(PLOT_AD, twice))
        self.assertEqual(item["source_id"], "1085200")

    def test_the_agencys_web_address_is_cut_before_the_ad_is_stored(self) -> None:
        self.assertIn("www.", read_fixture("kampas_detail_house.html"))
        out = run_pipelines(spider("house"), house())
        self.assertNotIn("www.", out["description"])


class SeenOnTheCrawlTest(unittest.TestCase):
    """What the proving crawl of 5 Dec 2026 stored and the saved pages do not show: sizes given
    in hectares, the site's words for "not stated" and for "no description", and two facts of
    a house (heating, energy class). The fact rows are the crawl's own labels and values; the
    markup around them is the saved pages'."""

    def test_a_plot_given_only_in_hectares_is_stored_in_ares(self) -> None:
        # ad 1078991: {"Plotas ha": "4.93", "Paskirtis": "Žemės ūkio"}, no "Sklypo plotas" row
        item = read_changed(
            "kampas_detail_plot.html",
            PLOT_AD,
            "plot",
            (r"Plotas a: <strong>12</strong>", "Plotas ha: <strong>4.93</strong>"),
            (r"<div> <i></i> <span>Sklypo plotas \(a\): <strong>12</strong> </span></div>", ""),
        )
        self.assertEqual(item["plot_area_ares"], 493.0)

    def test_a_house_plot_given_in_hectares_is_stored_in_ares(self) -> None:
        # ad 831330: {"Sklypo plotas (ha)": "1.06"}
        item = read_changed(
            "kampas_detail_house.html",
            HOUSE_AD,
            "house",
            (
                r"Sklypo plotas \(a\): <strong>6</strong>",
                "Sklypo plotas (ha): <strong>1.06</strong>",
            ),
        )
        self.assertEqual(item["plot_area_ares"], 106.0)

    def test_a_purpose_the_site_calls_not_stated_is_no_purpose(self) -> None:
        # 12 of the 18 plots of the crawl: "Paskirtis: nenurodyta"
        item = read_changed(
            "kampas_detail_plot.html",
            PLOT_AD,
            "plot",
            (r"Paskirtis: <strong>Kita</strong>", "Paskirtis: <strong>nenurodyta</strong>"),
        )
        self.assertNotIn("land_purpose", item["raw_data"])
        self.assertNotIn("Paskirtis", item["raw_data"]["facts"])

    def test_not_stated_values_are_not_facts(self) -> None:
        # the saved house page itself says "Šildymas: nenurodyta"
        item = house()
        self.assertNotIn("Šildymas", item["raw_data"]["facts"])
        self.assertEqual(item.get("heating_type", ""), "")
        self.assertNotIn("nenurodyta", dumped(item))

    def test_a_structure_the_site_could_not_tell_is_none(self) -> None:
        # 9 of the 21 houses of the crawl: "Konstrukcija: nenustatyta"
        item = read_changed(
            "kampas_detail_house.html",
            HOUSE_AD,
            "house",
            (
                r"Konstrukcija: <strong>Plytinis</strong>",
                "Konstrukcija: <strong>nenustatyta</strong>",
            ),
        )
        self.assertEqual(item.get("building_type", ""), "")
        self.assertNotIn("Konstrukcija", item["raw_data"]["facts"])

    def test_heating_and_energy_class_are_read_when_the_page_states_them(self) -> None:
        # ad 537791: {"Šildymas": "Dujinis", "Energetinė Klasė": "A"}
        item = read_changed(
            "kampas_detail_house.html",
            HOUSE_AD,
            "house",
            (
                r"<span>Šildymas: <strong>nenurodyta</strong> </span>",
                "<span>Šildymas: <strong>Dujinis</strong> </span></div> <div> <i></i> "
                "<span>Energetinė Klasė: <strong>A</strong> </span>",
            ),
        )
        self.assertEqual(item["heating_type"], "Dujinis")
        self.assertEqual(item["energy_class"], "A")

    def test_an_energy_class_that_is_no_class_is_not_stored(self) -> None:
        item = read_changed(
            "kampas_detail_house.html",
            HOUSE_AD,
            "house",
            (
                r"<span>Šildymas: <strong>nenurodyta</strong> </span>",
                "<span>Šildymas: <strong>nenurodyta</strong> </span></div> <div> <i></i> "
                "<span>Energetinė Klasė: <strong>Nėra</strong> </span>",
            ),
        )
        self.assertFalse(item.get("energy_class"))

    def test_no_energy_class_is_claimed_when_the_page_has_none(self) -> None:
        self.assertFalse(house().get("energy_class"))

    def test_the_sites_words_for_no_description_are_not_a_description(self) -> None:
        # ad 1069055 was stored with the description "Nėra aprašymo"
        item = read_changed(
            "kampas_detail_house.html",
            HOUSE_AD,
            "house",
            (r"(<h3>Aprašymas</h3> <div>).*?(</div>)", r"\1<p>Nėra aprašymo</p>\2"),
        )
        self.assertEqual(item["description"], "")


if __name__ == "__main__":
    unittest.main()
