"""Vakaru Renta spider against saved pages (no network).

    bash scripts/wt.sh scrapers python -m unittest discover -s tests -p "test_spider_vakarurenta.py"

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
from realestate_spiders.spiders.listings.vakarurenta import PAGE_SIZE, VakarurentaSpider

# One search for both scans: every ad of the agency in Kretingos r. sav. (savivaldybe_id=20).
DISTRICT_URL = "https://vakarurenta.lt/nt?paieska=1&savivaldybe_id=20"
ADS = "https://vakarurenta.lt/nt/id/"
BUILDING_FIELDS = ("area_sqm", "rooms", "year_built", "total_floors", "building_type")


def spider(target=None, **kwargs) -> VakarurentaSpider:
    return make_spider(VakarurentaSpider, **({"target": target} if target else {}), **kwargs)


def parse_index(sp, markup=None, page=1, index_url=DISTRICT_URL):
    markup = markup or read_fixture("vakarurenta_index_kretingos_r.html")
    response = make_response(index_url, markup, index_url=index_url, page=page)
    return list(sp.parse_index(response))


def pager(active: int, last: int = 14) -> str:
    """The pager as the site draws it (Laravel): the arrows are links, or a disabled span at an
    end, and the current page is `li.active` with no link."""
    link = "https://vakarurenta.lt/nt?page={}"
    items = [
        f'<li><a href="{link.format(active - 1)}">&laquo;</a></li>'
        if active > 1
        else '<li class="disabled"><span>&laquo;</span></li>'
    ]
    for n in range(1, last + 1):
        items.append(
            f'<li class="active"><span>{n}</span></li>'
            if n == active
            else f'<li><a href="{link.format(n)}">{n}</a></li>'
        )
    items.append(
        f'<li><a href="{link.format(active + 1)}">&raquo;</a></li>'
        if active < last
        else '<li class="disabled"><span>&raquo;</span></li>'
    )
    return '<div class="pagination-wp"><ul class="pagination">' + "".join(items) + "</ul></div>"


def with_pager(active: int, last: int = 14) -> str:
    markup = read_fixture("vakarurenta_index_pager.html")
    return re.sub(
        r'<div class="pagination-wp">.*?</ul>\s*</div>',
        lambda _: pager(active, last),
        markup,
        flags=re.S,
    )


def full_page_without_pager() -> str:
    """A page of PAGE_SIZE cards and no pager: what a redesign that dropped the pager would
    look like on a long list."""
    markup = read_fixture("vakarurenta_index_kretingos_r.html")
    card = re.search(r'<div class="nt-item first">.*?</div>\n\t\t\t\t</div>', markup, re.S)[0]
    cards = "".join(card.replace("18415", str(18000 + n)) for n in range(PAGE_SIZE))
    return re.sub(
        r'(<div class="nt-items">).*?(\n\t\t</div>)',
        lambda m: m[1] + cards + m[2],
        markup,
        flags=re.S,
    )


def detail_item(fixture: str, ad_id: str, target: str):
    items = list(spider(target).parse_detail(make_response(ADS + ad_id, read_fixture(fixture))))
    assert len(items) == 1, items
    return items[0]


def sodyba():
    return detail_item("vakarurenta_detail_sodyba.html", "17303", "house")


def house():
    return detail_item("vakarurenta_detail_house.html", "18272", "house")


def plot():
    return detail_item("vakarurenta_detail_plot.html", "18415", "plot")


class StartTest(unittest.TestCase):
    def test_uses_the_shared_base(self) -> None:
        self.assertTrue(issubclass(VakarurentaSpider, ListingSpider))

    def test_both_scans_walk_the_one_district_search(self) -> None:
        # One walk that ends by itself for each scan, so removed ads can be told. A walk per
        # object kind ends "empty" for every kind the district has no ad of, for ever.
        source = get_source("vakarurenta")
        for target in ("house", "plot"):
            with self.subTest(target=target):
                sp = spider(target)
                self.assertEqual(sp.target, target)
                self.assertEqual([r.url for r in collect_start(sp)], [DISTRICT_URL])
                self.assertEqual(source.target(target).start_urls, (DISTRICT_URL,))
        self.assertEqual(spider().target, "house")
        self.assertEqual(spider().region, "kretinga")
        self.assertEqual(spider(max_pages="1").max_pages, 1)

    def test_every_start_url_is_the_kretinga_filter_with_paieska(self) -> None:
        # The ad pages name no district; the spider adds the scan area's, so every search
        # must be Kretingos r. sav. (id 20), and the site ignores the filter without paieska=1.
        for source_url in get_source("vakarurenta").start_urls:
            with self.subTest(url=source_url):
                self.assertIn("paieska=1", source_url)
                self.assertIn("savivaldybe_id=20", source_url)
                self.assertNotIn("objektas_tipas", source_url)

    def test_pages_are_added_to_the_filter_query(self) -> None:
        sp = spider()
        self.assertEqual(sp.page_url(DISTRICT_URL, 1), DISTRICT_URL)
        self.assertEqual(sp.page_url(DISTRICT_URL, 2), DISTRICT_URL + "&page=2")

    def test_no_browser_is_started(self) -> None:
        handlers = VakarurentaSpider.custom_settings["DOWNLOAD_HANDLERS"]
        for scheme in ("http", "https"):
            self.assertNotIn("playwright", handlers[scheme].lower())

    def test_polite_settings(self) -> None:
        self.assertGreaterEqual(VakarurentaSpider.custom_settings["DOWNLOAD_DELAY"], 3)
        self.assertEqual(VakarurentaSpider.custom_settings["CONCURRENT_REQUESTS_PER_DOMAIN"], 1)


class IndexTest(unittest.TestCase):
    def test_every_card_gets_one_detail_request(self) -> None:
        sp = spider("plot")
        details, _ = split_requests(sp, parse_index(sp))
        self.assertEqual([r.url for r in details], [ADS + "18415", ADS + "17303"])
        self.assertEqual(sp.crawler.stats.get_value("nt/links_seen"), 2)

    def test_a_list_without_a_pager_is_one_page_and_the_walk_ends(self) -> None:
        # Laravel draws no pager for a single page: all three saved short lists have none.
        sp = spider("plot")
        details, pages = split_requests(sp, parse_index(sp))
        self.assertEqual(len(details), 2)
        self.assertEqual(pages, [])
        self.assertEqual(walk_ends(sp), {"ended": 1})

    def test_a_list_with_no_cards_ends_cleanly(self) -> None:
        for markup in (
            "<html><body>nothing</body></html>",
            '<html><body><div class="nt-items"></div></body></html>',
        ):
            sp = spider("plot")
            self.assertEqual(parse_index(sp, markup), [])
            # No cards on the first page is never the site's word that the list ended.
            self.assertEqual(walk_ends(sp), {"empty": 1})

    def test_the_saved_empty_search_says_it_lists_none(self) -> None:
        # The search's results heading over an empty results box: the cottages of Kretingos r.
        # sav. on 2026-12-05. The site has no words for "nothing found".
        sp = spider("house")
        self.assertEqual(parse_index(sp, read_fixture("vakarurenta_index_empty.html")), [])
        self.assertEqual(walk_ends(sp), {"empty": 1})
        self.assertEqual(sp.crawler.stats.get_value("nt/walks_none_listed"), 1)

    def test_a_list_with_ads_does_not_say_none(self) -> None:
        markup = read_fixture("vakarurenta_index_kretingos_r.html")
        self.assertFalse(spider().site_says_none(make_response(DISTRICT_URL, markup)))

    def test_a_page_that_is_not_the_empty_search_says_nothing(self) -> None:
        empty = read_fixture("vakarurenta_index_empty.html")
        for markup in (
            "<html><body>nothing</body></html>",
            # the results box alone, without the search's own heading
            '<html><body><div class="nt-items"></div></body></html>',
            # a redesign: the box holds something the spider does not know as a card
            empty.replace('<div class="nt-items">', '<div class="nt-items"><article>x</article>'),
            # another heading over an empty box
            empty.replace("Paieškos rezultatai", "Klaida"),
        ):
            sp = spider("plot")
            self.assertEqual(parse_index(sp, markup), [])
            self.assertIsNone(sp.crawler.stats.get_value("nt/walks_none_listed"))

    def test_page_one_of_a_paged_list_asks_for_page_two(self) -> None:
        sp = spider()
        details, pages = split_requests(sp, parse_index(sp, with_pager(1), index_url=DISTRICT_URL))
        self.assertEqual(len(details), 3)
        self.assertEqual([r.url for r in pages], [DISTRICT_URL + "&page=2"])
        self.assertEqual(pages[0].meta["page"], 2)
        self.assertEqual(walk_ends(sp), {})

    def test_the_last_page_is_the_active_one_with_no_later_page(self) -> None:
        sp = spider()
        details, pages = split_requests(
            sp, parse_index(sp, with_pager(14), page=14, index_url=DISTRICT_URL)
        )
        self.assertEqual(len(details), 3)
        self.assertEqual(pages, [])
        self.assertEqual(walk_ends(sp), {"ended": 1})

    def test_the_active_page_must_be_the_page_asked_for(self) -> None:
        sp = spider()
        parse_index(sp, with_pager(14), page=13, index_url=DISTRICT_URL)
        self.assertNotIn("ended", walk_ends(sp))

    def test_page_one_served_again_for_page_two_is_not_complete(self) -> None:
        sp = spider()
        parse_index(sp, with_pager(1), index_url=DISTRICT_URL)
        parse_index(sp, with_pager(1), page=2, index_url=DISTRICT_URL)
        self.assertEqual(walk_ends(sp), {"failed": 1})

    def test_a_full_page_without_a_pager_is_not_the_last(self) -> None:
        # A redesign that drops the pager must not read as "one page": the walk goes on.
        sp = spider("plot")
        _, pages = split_requests(sp, parse_index(sp, full_page_without_pager()))
        self.assertEqual([r.meta["page"] for r in pages], [2])
        self.assertEqual(walk_ends(sp), {})

    def test_max_pages_stops_the_walk(self) -> None:
        sp = spider(max_pages="1")
        _, pages = split_requests(sp, parse_index(sp, with_pager(1), index_url=DISTRICT_URL))
        self.assertEqual(pages, [])
        self.assertEqual(walk_ends(sp), {"cut": 1})


def as_kind(kind: str | None, fixture: str = "vakarurenta_detail_sodyba.html") -> str:
    """A saved ad page under another kind heading (its `h2 > span`), or with none."""
    markup = read_fixture(fixture)
    heading = re.search(r"<h2><span>[^<]+</span></h2>", markup)
    assert heading, fixture
    return markup.replace(heading[0], f"<h2><span>{kind}</span></h2>" if kind else "")


def read_as(kind: str | None, target: str):
    sp = spider(target)
    return sp, list(sp.parse_detail(make_response(ADS + "17303", as_kind(kind))))


class KindTest(unittest.TestCase):
    """Both scans walk every ad of the district; the ad page's own heading says what it is.
    The headings are the site's own, read from one ad of each kind on 2026-12-04 and 05."""

    def test_the_house_scan_takes_the_house_kinds(self) -> None:
        for kind in ("Namas", "Sodyba", "Kotedžas"):
            with self.subTest(kind=kind):
                _, items = read_as(kind, "house")
                self.assertEqual([i["property_type"] for i in items], ["house"])
                self.assertTrue(items[0]["title"].startswith(kind))

    def test_the_two_house_kinds_the_agency_had_no_ad_of_are_taken_too(self) -> None:
        # "Sodai" and "Namų dalys" are in the site's search form; neither list had an ad.
        for kind in ("Sodas", "Namo dalis"):
            with self.subTest(kind=kind):
                _, items = read_as(kind, "house")
                self.assertEqual([i["property_type"] for i in items], ["house"])

    def test_the_house_scan_skips_what_is_not_a_house_without_a_word(self) -> None:
        for kind in ("Sklypas", "Butas", "Patalpa", "Bendrabutis"):
            with self.subTest(kind=kind), self.assertNoLogs("vakarurenta", "WARNING"):
                sp, items = read_as(kind, "house")
                self.assertEqual(items, [])
                self.assertEqual(sp.crawler.stats.get_value("nt/details_skipped"), 1)

    def test_the_plot_scan_takes_plots_only(self) -> None:
        _, items = read_as("Sklypas", "plot")
        self.assertEqual([i["property_type"] for i in items], ["plot"])
        for kind in ("Namas", "Sodyba", "Kotedžas", "Sodas", "Butas", "Patalpa", "Bendrabutis"):
            with self.subTest(kind=kind), self.assertNoLogs("vakarurenta", "WARNING"):
                sp, items = read_as(kind, "plot")
                self.assertEqual(items, [])
                self.assertEqual(sp.crawler.stats.get_value("nt/details_skipped"), 1)

    def test_a_kind_the_spider_was_never_shown_is_an_error_not_a_guess(self) -> None:
        # An error makes the run partial on /scans, so the kind gets added by a person.
        for target in ("house", "plot"):
            with self.subTest(target=target):
                with self.assertLogs("vakarurenta", "ERROR") as logs:
                    _, items = read_as("Garažas", target)
                self.assertEqual(items, [])
                self.assertIn("Garažas", logs.output[0])
                self.assertIn(ADS + "17303", logs.output[0])

    def test_an_ad_page_that_names_no_kind_is_an_error_too(self) -> None:
        for target in ("house", "plot"):
            with self.subTest(target=target):
                with self.assertLogs("vakarurenta", "ERROR"):
                    _, items = read_as(None, target)
                self.assertEqual(items, [])


class HouseTest(unittest.TestCase):
    def test_sodyba_fields(self) -> None:
        item = sodyba()
        self.assertEqual(item["source"], "vakarurenta")
        self.assertEqual(item["source_id"], "17303")
        self.assertEqual(item["url"], ADS + "17303")
        self.assertEqual(item["title"], "Sodyba, Beržų g., Kiauleikių k.")
        self.assertEqual(item["property_type"], "house")
        self.assertEqual(item["listing_type"], "sale")
        self.assertEqual(item["price"], 120000)
        self.assertEqual(item["area_sqm"], 335)  # "Bendras plotas: 335", square metres
        self.assertEqual(item["plot_area_ares"], 247)  # "Sklypo plotas: 247 a"
        self.assertEqual(item["year_built"], 2007)
        self.assertEqual(item["total_floors"], 2)
        self.assertEqual(item["building_type"], "brick")
        self.assertIsNone(item.get("rooms"))  # the page has no rooms row

    def test_house_with_rooms_and_new_construction_row(self) -> None:
        item = house()
        self.assertEqual(item["source_id"], "18272")
        self.assertEqual(item["title"], "Namas, Piliavos g., Radailių k.")
        self.assertEqual(item["price"], 177000)
        self.assertEqual(item["rooms"], 3)
        self.assertEqual(item["total_floors"], 1)
        self.assertEqual(item["area_sqm"], 88)
        self.assertEqual(item["plot_area_ares"], 11)
        self.assertEqual(item["year_built"], 2026)
        # A row with a label and no value ("Naujos statybos") is kept as a fact.
        self.assertIn("Naujos statybos", item["raw_data"]["facts"])

    def test_the_address_names_the_place_and_the_district(self) -> None:
        item = sodyba()
        self.assertEqual(item["address"], "Beržų g., Kiauleikių k., Kretingos r. sav.")
        # "Kiauleikių k." is the genitive: no town is passed, the pipeline reads the village's
        # own name from the address.
        self.assertEqual(item["city"], "")
        self.assertEqual(run_pipelines(spider("house"), sodyba())["city"], "Kiauleikiai")
        self.assertEqual(item["municipality"], "Kretingos r. sav.")

    def test_address_without_a_street(self) -> None:
        markup = read_fixture("vakarurenta_detail_sodyba.html").replace("<h3>Beržų g.</h3>", "")
        (item,) = spider("house").parse_detail(make_response(ADS + "17303", markup))
        self.assertEqual(item["address"], "Kiauleikių k., Kretingos r. sav.")
        self.assertEqual(item["title"], "Sodyba, Kiauleikių k.")

    def test_a_town_keeps_its_name_as_the_city(self) -> None:
        markup = read_fixture("vakarurenta_detail_sodyba.html").replace(
            "Kiauleikių k.</p>", "Kretinga</p>"
        )
        (item,) = spider("house").parse_detail(make_response(ADS + "17303", markup))
        self.assertEqual(item["city"], "Kretinga")
        self.assertEqual(item["address"], "Beržų g., Kretinga, Kretingos r. sav.")

    def test_photos_are_the_ads_own_unique_absolute_urls(self) -> None:
        photos = sodyba()["photo_urls"]
        self.assertEqual(len(photos), 3)  # the first photo is on the page twice
        self.assertEqual(len(set(photos)), 3)
        self.assertTrue(
            all(u.startswith("https://vakarurenta.lt/nuotraukos/dideles/") for u in photos)
        )

    def test_a_photo_name_with_spaces_is_sent_percent_encoded(self) -> None:
        photos = house()["photo_urls"]
        self.assertIn(
            "https://vakarurenta.lt/nuotraukos/dideles/1789382445_planas%2090%20kv.m..jpg", photos
        )
        self.assertFalse(any(" " in u for u in photos))

    def test_description_is_the_listings_own_text(self) -> None:
        text = sodyba()["description"]
        self.assertTrue(text.startswith("Parduodama sodyba su statybos leidimu ir projektu"))
        self.assertIn("Sklype yra įvesta elektra", text)
        self.assertIn("\n", text)  # the <br> breaks are line breaks

    def test_the_agencys_standing_ad_text_is_not_the_description(self) -> None:
        for item in (sodyba(), house(), plot()):
            text = item["description"].lower()
            for phrase in (
                "profesionalios nekilnojamojo",
                "teikiame konsultacijas",
                "bendradarbiaujame su bankais",
                "susisiekite",
                "tarpininkavimo mokestis už suteiktas paslaugas",
            ):
                self.assertNotIn(phrase, text)

    def test_a_fact_of_the_ad_that_looks_like_the_standing_text_is_kept(self) -> None:
        self.assertIn("Nėra tarpininkavimo mokesčio pirkėjui", house()["description"])

    def test_no_contact_data_reaches_the_item(self) -> None:
        for fixture in (
            "vakarurenta_detail_sodyba.html",
            "vakarurenta_detail_house.html",
            "vakarurenta_detail_plot.html",
        ):
            # The fixture really carries the redacted broker box, so this test has teeth.
            self.assertIn("Agentas Pavardenis", read_fixture(fixture))
            self.assertIn("+370 600 00000", read_fixture(fixture))
        for item in (sodyba(), house(), plot()):
            blob = dumped(item)
            for value in PLACEHOLDERS:
                self.assertNotIn(value, blob)
            self.assertNotRegex(blob, r"\+370|@|tel[.:]|Brokeris")

    def test_the_item_passes_the_listing_pipelines(self) -> None:
        sp = spider("house")
        out = run_pipelines(sp, sodyba())
        self.assertEqual(out["price"], 120000.0)
        self.assertEqual(out["currency"], "EUR")
        self.assertEqual(out["year_built"], 2007)
        self.assertEqual(out["property_type"], "house")

    def test_no_sold_or_reserved_mark_is_read(self) -> None:
        # The site shows no badge: its one "reserved" ad (18272) says so in the description's
        # first line only, which is the seller's text and not a mark.
        item = house()
        self.assertIn("REZERVUOJAMAS", item["description"])
        self.assertNotIn("_status_marks", item)

    def test_a_plot_page_on_the_house_scan_is_skipped(self) -> None:
        sp = spider("house")
        markup = read_fixture("vakarurenta_detail_plot.html")
        self.assertEqual(list(sp.parse_detail(make_response(ADS + "18415", markup))), [])

    def test_page_without_a_listing_yields_nothing(self) -> None:
        for target in ("house", "plot"):
            response = make_response(ADS + "1", "<html><body>403</body></html>")
            self.assertEqual(list(spider(target).parse_detail(response)), [])
        # An index page is not an ad either: it has cards but no "Skelbimo ID" in an ad template.
        index = read_fixture("vakarurenta_index_kretingos_r.html")
        self.assertEqual(list(spider("house").parse_detail(make_response(ADS + "1", index))), [])


class PlotTest(unittest.TestCase):
    def test_plot_fields(self) -> None:
        item = plot()
        self.assertEqual(item["property_type"], "plot")
        self.assertEqual(item["listing_type"], "sale")
        self.assertEqual(item["source_id"], "18415")
        self.assertEqual(item["url"], ADS + "18415")
        self.assertEqual(item["title"], "Sklypas, Sodžiaus g., Kretinga")
        self.assertEqual(item["price"], 7000)
        # The structured row is a whole number of ares ("4 a"); the text says 4,31.
        self.assertEqual(item["plot_area_ares"], 4.0)
        self.assertEqual(item["raw_data"]["land_purpose"], "Namo statybai")
        self.assertNotIn("utilities", item["raw_data"])  # no structured feature field
        self.assertEqual(len(item["photo_urls"]), 3)
        for field in BUILDING_FIELDS:
            self.assertIsNone(item.get(field), field)

    def test_plot_address_names_the_district(self) -> None:
        item = plot()
        self.assertEqual(item["address"], "Sodžiaus g., Kretinga, Kretingos r. sav.")
        self.assertEqual(item["city"], "Kretinga")
        self.assertEqual(item["municipality"], "Kretingos r. sav.")

    def test_plot_description(self) -> None:
        text = plot()["description"]
        self.assertTrue(text.startswith("Parduodamas 4,31 aro žemės sklypas"))
        self.assertIn("Užstatymo tankis", text)

    def test_the_plot_item_passes_the_listing_pipelines(self) -> None:
        out = run_pipelines(spider("plot"), plot())
        self.assertEqual(out["price"], 7000.0)
        self.assertEqual(out["currency"], "EUR")
        self.assertEqual(out["plot_area_ares"], 4.0)
        self.assertEqual(out["property_type"], "plot")
        text = dumped(out)
        for value in PLACEHOLDERS:
            self.assertNotIn(value, text)

    def test_a_house_page_on_the_plot_scan_is_skipped(self) -> None:
        sp = spider("plot")
        markup = read_fixture("vakarurenta_detail_sodyba.html")
        self.assertEqual(list(sp.parse_detail(make_response(ADS + "17303", markup))), [])


if __name__ == "__main__":
    unittest.main()
