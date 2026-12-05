"""Naminta spider against saved pages (no network).

    bash scripts/wt.sh scrapers python -m unittest discover -s tests -p "test_spider_naminta.py"

The fixtures are real pages, trimmed and redacted (tests/fixtures/README.md).
"""

import re
import unittest
from urllib.parse import parse_qs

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
from realestate_spiders.spiders.listings.naminta import PAGE_SIZE, NamintaSpider

# The site filters by a POST form whose answer is kept in the session; the registry names that
# search by the form's fields in a URL, and the spider sends them as the form.
HOUSES_URL = "https://www.naminta.lt/lt/namai?select_tipe=11&select_savival=127"
PLOTS_URL = "https://www.naminta.lt/lt/zemes-sklypai?select_tipe=12&select_savival=127"
RESULTS = "https://www.naminta.lt/lt/paieskos-rezultatai"
ADS = "https://www.naminta.lt/lt/objektai/"
BUILDING_FIELDS = ("area_sqm", "rooms", "year_built", "total_floors", "building_type")


def spider(target=None, **kwargs) -> NamintaSpider:
    return make_spider(NamintaSpider, **({"target": target} if target else {}), **kwargs)


def parse_index(sp, fixture="naminta_index_houses_p1.html", page=1, index_url=HOUSES_URL):
    markup = fixture if fixture.lstrip().startswith("<") else read_fixture(fixture)
    response = make_response(f"{RESULTS}/psl={page}", markup, index_url=index_url, page=page)
    return list(sp.parse_index(response))


def echo(markup: str, area: str | None = None, kind: str | None = None) -> str:
    """A saved list page with another filter echo (what a lost session would show)."""
    if area is not None:
        markup = re.sub(r'var session_area="[^"]*"', f'var session_area="{area}"', markup)
    if kind is not None:
        markup = re.sub(r'nta_type_search = "[^"]*"', f'nta_type_search = "{kind}"', markup)
    return markup


def pager(active: int, last: int) -> str:
    """The pager as the site draws it: every page a link, the current one `object_page_active`,
    and a dead "..." link when the list is long."""
    link = RESULTS + "/psl={}"
    parts = []
    for n in range(1, last + 1):
        css = "object_page_active" if n == active else "object_page"
        parts.append(f'<a class="{css}" href="{link.format(n)}">{n}</a>')
    return '<div class="object_pages">' + " ".join(parts) + "</div>"


def with_pager(markup: str, active: int, last: int) -> str:
    return re.sub(r'<div class="object_pages">.*?</div>', pager(active, last), markup, flags=re.S)


def with_cards(markup: str, count: int) -> str:
    """A saved list page holding `count` cards: its own first, then copies of the first under
    other ad numbers. The trimmed fixtures keep 3 cards; a real page that links a later page has
    PAGE_SIZE."""
    cards = re.findall(r'<a class="second_menu2".*?</a>', markup, re.S)
    cards += [
        re.sub(r"/lt/objektai/\d+-", f"/lt/objektai/{60000 + n}-", cards[0])
        for n in range(count - len(cards))
    ]
    return re.sub(
        r'(?:<a class="second_menu2".*?</a>\s*)+',
        lambda _: "".join(cards[:count]),
        markup,
        count=1,
        flags=re.S,
    )


def without_pager(markup: str) -> str:
    return re.sub(r'<div class="object_pages">.*?</div>', "", markup, flags=re.S)


def without_footer(markup: str) -> str:
    """The page cut off after its cards: the closing markup the saved pages carry is gone."""
    cut = re.sub(r'<div class="main_table"><footer.*?</footer></div>', "", markup, flags=re.S)
    assert cut != markup
    return cut


def p1(fixture: str = "naminta_index_houses_p1.html") -> str:
    """Page 1 of a paged list as the site serves it: PAGE_SIZE cards and the pager."""
    return with_cards(read_fixture(fixture), PAGE_SIZE)


def full_page_without_pager() -> str:
    """PAGE_SIZE cards and no pager: a redesign that dropped the pager would look like this."""
    return without_pager(p1())


def echo_other(markup: str, name: str, value: str) -> str:
    """A saved list page with another value for one of the echoed session variables."""
    return re.sub(rf'var {name}="[^"]*"', f'var {name}="{value}"', markup)


def detail_item(fixture: str, ad_id: str, target: str):
    response = make_response(ADS + ad_id, read_fixture(fixture))
    items = list(spider(target).parse_detail(response))
    assert len(items) == 1, items
    return items[0]


def house():
    return detail_item("naminta_detail_house.html", "50721-namas-kretingsodis", "house")


def sodyba():
    return detail_item("naminta_detail_sodyba.html", "9189-sodyba", "house")


def plot():
    return detail_item("naminta_detail_plot.html", "46758-sklypas-lazdininkai", "plot")


def plot_street():
    return detail_item("naminta_detail_plot_street.html", "50774-sklypas-kretinga-laumes-g", "plot")


def plot_photo():
    return detail_item("naminta_detail_plot_photo.html", "13195-sklypas", "plot")


class StartTest(unittest.TestCase):
    def test_uses_the_shared_base(self) -> None:
        self.assertTrue(issubclass(NamintaSpider, ListingSpider))

    def test_the_registry_names_one_district_search_per_scan(self) -> None:
        source = get_source("naminta")
        self.assertEqual(source.target("house").start_urls, (HOUSES_URL,))
        self.assertEqual(source.target("plot").start_urls, (PLOTS_URL,))
        # 11 is "Namai", 12 "Žemės sklypai", 127 "Kretingos r. sav." in the site's own form.
        for target, kind in (("house", "11"), ("plot", "12")):
            query = parse_qs(source.target(target).start_urls[0].split("?", 1)[1])
            self.assertEqual(query, {"select_tipe": [kind], "select_savival": ["127"]})

    def test_page_one_is_the_search_form_posted(self) -> None:
        for target, start_url, kind in (("house", HOUSES_URL, "11"), ("plot", PLOTS_URL, "12")):
            with self.subTest(target=target):
                sp = spider(target)
                self.assertEqual(sp.target, target)
                (request,) = collect_start(sp)
                self.assertEqual(request.method, "POST")
                self.assertEqual(request.url, start_url.split("?")[0])
                self.assertEqual(
                    parse_qs(request.body.decode()),
                    {
                        "select_tipe": [kind],
                        "select_savival": ["127"],
                        "select_rajonas": ["0"],
                        "nta_search": ["ieškoti"],
                    },
                )
                self.assertEqual(request.meta["index_url"], start_url)
                self.assertEqual(request.meta["page"], 1)
                self.assertTrue(request.dont_filter)

    def test_later_pages_are_the_results_pages_of_the_same_session(self) -> None:
        sp = spider()
        request = sp._index_request(HOUSES_URL, 3)
        self.assertEqual(request.method, "GET")
        self.assertEqual(request.url, RESULTS + "/psl=3")
        self.assertEqual(request.meta["index_url"], HOUSES_URL)
        self.assertEqual(request.meta["page"], 3)
        # The filter lives in the session cookie: every request of a walk shares one jar, and
        # no two walks share one.
        first = collect_start(sp)[0]
        self.assertEqual(request.meta["cookiejar"], first.meta["cookiejar"])
        other = spider("plot")._index_request(PLOTS_URL, 1)
        self.assertNotEqual(other.meta["cookiejar"], first.meta["cookiejar"])

    def test_defaults_and_args(self) -> None:
        self.assertEqual(spider().target, "house")
        self.assertEqual(spider().region, "kretinga")
        self.assertEqual(spider(max_pages="1").max_pages, 1)

    def test_no_browser_is_started(self) -> None:
        handlers = NamintaSpider.custom_settings["DOWNLOAD_HANDLERS"]
        for scheme in ("http", "https"):
            self.assertNotIn("playwright", handlers[scheme].lower())

    def test_polite_settings(self) -> None:
        self.assertGreaterEqual(NamintaSpider.custom_settings["DOWNLOAD_DELAY"], 3)
        self.assertEqual(NamintaSpider.custom_settings["CONCURRENT_REQUESTS_PER_DOMAIN"], 1)

    def test_cookies_are_on(self) -> None:
        # The search is kept in the session: without the cookie every page is the whole site.
        self.assertIn("COOKIES_ENABLED", NamintaSpider.custom_settings)
        self.assertIs(NamintaSpider.custom_settings["COOKIES_ENABLED"], True)


class IndexTest(unittest.TestCase):
    def test_every_card_gets_one_detail_request(self) -> None:
        sp = spider()
        details, _ = split_requests(sp, parse_index(sp, p1()))
        self.assertEqual(
            [r.url for r in details][:3],
            [
                ADS + "50772-namas-kretinga",
                ADS + "50141-namas-darbenai",
                ADS + "50721-namas-kretingsodis",
            ],
        )
        self.assertEqual(len(details), PAGE_SIZE)
        self.assertEqual(sp.crawler.stats.get_value("nt/links_seen"), PAGE_SIZE)
        # The district was chosen by the search, so no card is left unfollowed.
        self.assertFalse(sp.crawler.stats.get_value("nt/links_skipped"))

    def test_page_one_of_a_paged_list_asks_for_page_two(self) -> None:
        sp = spider()
        details, pages = split_requests(sp, parse_index(sp, p1()))
        self.assertEqual(len(details), PAGE_SIZE)
        self.assertEqual([r.url for r in pages], [RESULTS + "/psl=2"])
        self.assertEqual(pages[0].meta["page"], 2)
        self.assertEqual(walk_ends(sp), {})

    def test_the_last_page_is_the_active_one_with_no_later_page(self) -> None:
        sp = spider()
        _, pages = split_requests(sp, parse_index(sp, "naminta_index_houses_last.html", page=4))
        self.assertEqual(pages, [])
        self.assertEqual(walk_ends(sp), {"ended": 1})

    def test_the_plots_last_page_ends_the_walk_too(self) -> None:
        sp = spider("plot")
        parse_index(sp, "naminta_index_plots_last.html", page=2, index_url=PLOTS_URL)
        self.assertEqual(walk_ends(sp), {"ended": 1})

    def test_a_long_pager_with_its_dots_still_marks_the_last_page(self) -> None:
        # The list of every house has 12 pages, drawn "1 2 3 4 ... 12" on page 1; the dots are
        # a dead link with no number.
        dots = '<a style="pointer-events: none;" class="object_page" href="">...</a>'
        markup = read_fixture("naminta_index_houses_last.html")
        long = re.sub(
            r'<div class="object_pages">.*?</div>',
            lambda _: pager(12, 12).replace(' <a class="object_page" href="', dots + '<a href="'),
            markup,
            flags=re.S,
        )
        sp = spider()
        parse_index(sp, long, page=12)
        self.assertEqual(walk_ends(sp), {"ended": 1})

    def test_the_active_page_must_be_the_page_asked_for(self) -> None:
        sp = spider()
        parse_index(sp, "naminta_index_houses_last.html", page=3)
        self.assertNotIn("ended", walk_ends(sp))

    def test_a_page_that_is_not_the_last_does_not_end_the_walk(self) -> None:
        sp = spider()
        markup = with_pager(p1("naminta_index_houses_last.html"), 3, 4)
        _, pages = split_requests(sp, parse_index(sp, markup, page=3))
        self.assertEqual([r.meta["page"] for r in pages], [4])
        self.assertEqual(walk_ends(sp), {})

    def test_page_one_served_again_for_page_two_is_not_complete(self) -> None:
        sp = spider()
        parse_index(sp, p1())
        parse_index(sp, p1(), page=2)
        self.assertEqual(walk_ends(sp), {"failed": 1})

    def test_a_short_list_has_no_pager_and_is_one_page(self) -> None:
        # A search with fewer than a page of results draws no pager (19 sodybos, saved).
        sp = spider()
        markup = echo(read_fixture("naminta_index_single.html"), kind="11")
        details, pages = split_requests(sp, parse_index(sp, markup))
        self.assertEqual(len(details), 3)
        self.assertEqual(pages, [])
        self.assertEqual(walk_ends(sp), {"ended": 1})

    def test_a_full_page_without_a_pager_is_not_the_last(self) -> None:
        # A redesign that drops the pager must not read as "one page": the walk goes on.
        sp = spider()
        _, pages = split_requests(sp, parse_index(sp, full_page_without_pager()))
        self.assertEqual([r.meta["page"] for r in pages], [2])
        self.assertEqual(walk_ends(sp), {})

    def test_a_later_page_without_a_pager_is_not_the_last(self) -> None:
        sp = spider()
        markup = echo(read_fixture("naminta_index_single.html"), kind="11")
        parse_index(sp, markup, page=2)
        self.assertNotIn("ended", walk_ends(sp))

    def test_max_pages_stops_the_walk(self) -> None:
        sp = spider(max_pages="1")
        _, pages = split_requests(sp, parse_index(sp, p1()))
        self.assertEqual(pages, [])
        self.assertEqual(walk_ends(sp), {"cut": 1})

    def test_a_middle_page_cut_short_fails_the_walk(self) -> None:
        # A page that links a later page holds PAGE_SIZE cards; 10 is the server cutting it
        # short, and its ads must not be taken for the whole page.
        sp = spider()
        markup = with_pager(with_cards(read_fixture("naminta_index_houses_p1.html"), 10), 2, 4)
        with self.assertLogs("naminta", "ERROR"):
            self.assertEqual(parse_index(sp, markup, page=2), [])
        self.assertEqual(walk_ends(sp), {"failed": 1})

    def test_a_first_page_cut_short_with_a_pager_is_not_complete(self) -> None:
        sp = spider()
        markup = with_cards(read_fixture("naminta_index_houses_p1.html"), 10)
        with self.assertLogs("naminta", "ERROR"):
            self.assertEqual(parse_index(sp, markup), [])
        self.assertNotIn("ended", walk_ends(sp))

    def test_a_short_page_without_pager_or_closing_markup_does_not_end_the_walk(self) -> None:
        # The pager and the footer are drawn after the cards: a page cut off in the cards has
        # neither, and looks like a short list. The saved short list ends only with its footer.
        short = echo(read_fixture("naminta_index_single.html"), kind="11")
        sp = spider()
        details, pages = split_requests(sp, parse_index(sp, short))
        self.assertEqual((len(details), pages), (3, []))
        self.assertEqual(walk_ends(sp), {"ended": 1})
        cut = with_cards(without_footer(short), 10)
        sp = spider()
        _, pages = split_requests(sp, parse_index(sp, cut))
        self.assertEqual([r.meta["page"] for r in pages], [2])
        self.assertEqual(walk_ends(sp), {})

    def test_the_saved_last_pages_hold_fewer_cards_and_still_end_the_walk(self) -> None:
        # The real last pages (9 and 22 cards) link no later page, so their count is free.
        for fixture, page, url, target in (
            ("naminta_index_houses_last.html", 4, HOUSES_URL, "house"),
            ("naminta_index_plots_last.html", 2, PLOTS_URL, "plot"),
        ):
            with self.subTest(fixture=fixture):
                sp = spider(target)
                markup = with_cards(read_fixture(fixture), 9)
                parse_index(sp, markup, page=page, index_url=url)
                self.assertEqual(walk_ends(sp), {"ended": 1})

    def test_a_list_with_no_cards_ends_cleanly(self) -> None:
        for markup in (
            "<html><body>nothing</body></html>",
            '<html><body><div class="ssd_container"></div></body></html>',
        ):
            sp = spider()
            self.assertEqual(parse_index(sp, markup), [])
            # No cards on the first page is never the site's word that the list ended.
            self.assertEqual(walk_ends(sp), {"empty": 1})

    def test_the_saved_empty_search_says_it_lists_none(self) -> None:
        # Premises in Kretingos r. sav. on 2026-12-05: "Objektų nerasta" under the results
        # heading, the filter echoed. Not the type this spider searches, so the echo is
        # edited to the houses'.
        sp = spider()
        markup = echo(read_fixture("naminta_index_empty.html"), kind="11")
        self.assertEqual(parse_index(sp, markup), [])
        self.assertEqual(walk_ends(sp), {"empty": 1})
        self.assertEqual(sp.crawler.stats.get_value("nt/walks_none_listed"), 1)

    def test_a_page_that_is_not_the_empty_search_says_nothing(self) -> None:
        empty = echo(read_fixture("naminta_index_empty.html"), kind="11")
        for markup in (
            "<html><body>nothing</body></html>",
            # the words alone, without the results heading
            empty.replace("Paieškos rezultatai", "Namai"),
            # the words in another place
            empty.replace("Objektų nerasta", "Klaida"),
            # the empty search of another filter (a session that was lost or moved)
            echo(empty, area=""),
            echo(empty, kind="12"),
        ):
            sp = spider()
            self.assertEqual(parse_index(sp, markup), [])
            self.assertIsNone(sp.crawler.stats.get_value("nt/walks_none_listed"))

    def test_a_list_with_ads_does_not_say_none(self) -> None:
        response = make_response(
            RESULTS, read_fixture("naminta_index_houses_p1.html"), index_url=HOUSES_URL, page=1
        )
        self.assertFalse(spider().site_says_none(response))


class FilterEchoTest(unittest.TestCase):
    """The results page echoes the filter it was drawn for (`session_area`, `nta_type_search`).
    A session that was lost shows another list, whose ads must never be followed."""

    def test_a_page_drawn_for_another_district_is_not_read(self) -> None:
        for area in ("", "115", "0"):
            with self.subTest(area=area):
                sp = spider()
                with self.assertLogs("naminta", "ERROR"):
                    out = parse_index(sp, echo(read_fixture("naminta_index_houses_p1.html"), area))
                self.assertEqual(out, [])
                self.assertEqual(walk_ends(sp), {"empty": 1})

    def test_a_session_that_holds_a_city_street_or_district_filter_is_not_read(self) -> None:
        # The saved district pages echo "", "" and "0"; another value is a narrower search.
        for name, value in (
            ("session_city", "1196"),
            ("session_street", "5"),
            ("session_miesto_rajon", "3"),
            ("session_miesto_rajon", ""),
        ):
            with self.subTest(name=name, value=value):
                sp = spider()
                markup = echo_other(read_fixture("naminta_index_houses_p1.html"), name, value)
                with self.assertLogs("naminta", "ERROR"):
                    self.assertEqual(parse_index(sp, markup), [])
                self.assertEqual(walk_ends(sp), {"empty": 1})
                response = make_response(RESULTS, markup, index_url=HOUSES_URL, page=1)
                self.assertFalse(sp.is_last_page(response))

    def test_the_saved_pages_all_echo_the_same_three_values(self) -> None:
        for fixture in (
            "naminta_index_houses_p1.html",
            "naminta_index_houses_last.html",
            "naminta_index_plots_p1.html",
            "naminta_index_plots_last.html",
            "naminta_index_single.html",
            "naminta_index_empty.html",
        ):
            markup = read_fixture(fixture)
            self.assertIn('var session_city="";', markup)
            self.assertIn('var session_street="";', markup)
            self.assertIn('var session_miesto_rajon="0";', markup)

    def test_a_page_drawn_for_another_kind_is_not_read(self) -> None:
        sp = spider()
        markup = echo(read_fixture("naminta_index_houses_p1.html"), kind="12")
        with self.assertLogs("naminta", "ERROR"):
            self.assertEqual(parse_index(sp, markup), [])

    def test_a_later_page_that_lost_the_filter_fails_the_walk(self) -> None:
        sp = spider()
        markup = echo(read_fixture("naminta_index_houses_last.html"), area="")
        with self.assertLogs("naminta", "ERROR"):
            self.assertEqual(parse_index(sp, markup, page=2), [])
        self.assertEqual(walk_ends(sp), {"failed": 1})

    def test_a_page_without_any_echo_is_not_read(self) -> None:
        sp = spider()
        markup = re.sub(r"var session_area=.*?;", "", read_fixture("naminta_index_houses_p1.html"))
        with self.assertLogs("naminta", "ERROR"):
            self.assertEqual(parse_index(sp, markup), [])

    def test_the_plot_scan_reads_the_plot_echo(self) -> None:
        sp = spider("plot")
        details, _ = split_requests(
            sp, parse_index(sp, p1("naminta_index_plots_p1.html"), index_url=PLOTS_URL)
        )
        self.assertEqual(len(details), PAGE_SIZE)


def as_kind(kind: str | None, fixture: str = "naminta_detail_sodyba.html") -> str:
    """A saved ad page under another kind in its heading (`h1 > span`), or with none."""
    markup = read_fixture(fixture)
    heading = re.search(r"<span>[^<]*pardavimui</span>", markup)
    assert heading, fixture
    return markup.replace(heading[0], f"<span>{kind}</span>" if kind else "")


def read_as(kind: str | None, target: str, fixture: str = "naminta_detail_sodyba.html"):
    sp = spider(target)
    return sp, list(sp.parse_detail(make_response(ADS + "9189-sodyba", as_kind(kind, fixture))))


class KindTest(unittest.TestCase):
    """The ad page's own heading says what the object is. The headings are the site's own,
    read from one ad of each kind on 2026-12-05 ("Namas", "Sodyba", "Sklypas")."""

    def test_the_house_scan_takes_the_house_kinds(self) -> None:
        for kind in ("Namas pardavimui", "Sodyba pardavimui"):
            with self.subTest(kind=kind):
                _, items = read_as(kind, "house")
                self.assertEqual([i["property_type"] for i in items], ["house"])
                self.assertTrue(items[0]["title"].startswith(kind.split()[0]))

    def test_the_house_scan_skips_a_plot_without_a_word(self) -> None:
        with self.assertNoLogs("naminta", "WARNING"):
            sp, items = read_as("Sklypas pardavimui", "house")
        self.assertEqual(items, [])
        self.assertEqual(sp.crawler.stats.get_value("nt/details_skipped"), 1)

    def test_the_plot_scan_takes_plots_only(self) -> None:
        _, items = read_as("Sklypas pardavimui", "plot")
        self.assertEqual([i["property_type"] for i in items], ["plot"])
        for kind in ("Namas pardavimui", "Sodyba pardavimui"):
            with self.subTest(kind=kind), self.assertNoLogs("naminta", "WARNING"):
                sp, items = read_as(kind, "plot")
                self.assertEqual(items, [])
                self.assertEqual(sp.crawler.stats.get_value("nt/details_skipped"), 1)

    def test_a_kind_the_spider_was_never_shown_is_an_error_not_a_guess(self) -> None:
        # An error makes the run partial on /scans, so the kind gets added by a person.
        for target in ("house", "plot"):
            for kind in ("Butas pardavimui", "Kotedžas pardavimui", "Namas nuomai"):
                with self.subTest(target=target, kind=kind):
                    with self.assertLogs("naminta", "ERROR") as logs:
                        _, items = read_as(kind, target)
                    self.assertEqual(items, [])
                    self.assertIn(kind, logs.output[0])
                    self.assertIn(ADS + "9189-sodyba", logs.output[0])

    def test_an_ad_page_that_names_no_kind_is_an_error_too(self) -> None:
        for target in ("house", "plot"):
            with self.subTest(target=target):
                with self.assertLogs("naminta", "ERROR"):
                    _, items = read_as(None, target)
                self.assertEqual(items, [])


class DistrictTest(unittest.TestCase):
    @staticmethod
    def with_district(value: str | None) -> str:
        markup = read_fixture("naminta_detail_house.html")
        row = '<td class="object_info_table_td">Kretingos r. sav.</td>'
        assert row in markup
        if value is None:
            return re.sub(r"<tr[^>]*>\s*<td[^>]*>Savivaldybė:</td>.*?</tr>", "", markup, flags=re.S)
        return markup.replace(row, f'<td class="object_info_table_td">{value}</td>')

    def parse(self, markup: str):
        sp = spider()
        response = make_response(ADS + "50721-namas-kretingsodis", markup)
        return sp, list(sp.parse_detail(response))

    def test_an_ad_of_another_district_is_a_counted_skip(self) -> None:
        # A well-formed other district ("... sav."): counted so the run's numbers add up.
        markup = self.with_district("Klaipėdos r. sav.")
        self.assertIn("Klaipėdos r. sav.", markup)
        with self.assertLogs("naminta", "WARNING"):
            sp, items = self.parse(markup)
        self.assertEqual(items, [])
        self.assertEqual(sp.crawler.stats.get_value("nt/details_skipped"), 1)

    def test_a_missing_or_reworded_district_is_an_error_and_not_counted(self) -> None:
        # The search already chose the district, so a row that is gone or written another way
        # is the page drifting: every ad would be skipped and counted and the scan would read
        # ok with nothing stored. An error, no count, no item.
        for value in (None, "", "Kretingos rajonas", "Kretingos r."):
            with self.subTest(value=value):
                with self.assertLogs("naminta", "ERROR") as logs:
                    sp, items = self.parse(self.with_district(value))
                self.assertEqual(items, [])
                self.assertFalse(sp.crawler.stats.get_value("nt/details_skipped"))
                self.assertIn(ADS + "50721-namas-kretingsodis", logs.output[0])


class HouseTest(unittest.TestCase):
    def test_house_fields(self) -> None:
        item = house()
        self.assertEqual(item["source"], "naminta")
        self.assertEqual(item["source_id"], "50721")
        self.assertEqual(item["url"], ADS + "50721-namas-kretingsodis")
        self.assertEqual(item["title"], "Namas, Kretingsodis")
        self.assertEqual(item["property_type"], "house")
        self.assertEqual(item["listing_type"], "sale")
        self.assertEqual(item["price"], 65000)  # "65000€"
        self.assertEqual(item["area_sqm"], 57)  # "Plotas: 57 m²"
        self.assertEqual(item["plot_area_ares"], 6.12)  # "Sklypo plotas: 6.12 a."
        self.assertEqual(item["rooms"], 3)
        self.assertEqual(item["total_floors"], 2)  # the row is "Aukštų" with no colon
        self.assertEqual(item["year_built"], 1993)
        self.assertEqual(item["building_type"], "brick")
        self.assertEqual(item["heating_type"], "Kietu kuru")

    def test_the_other_rows_stay_in_raw_data(self) -> None:
        facts = house()["raw_data"]["facts"]
        self.assertEqual(facts["Būklė"], "Tvarkingas")
        self.assertEqual(facts["Sodų bendrija"], "s/b Akmena")
        self.assertEqual(facts["Savivaldybė"], "Kretingos r. sav.")
        self.assertEqual(house()["raw_data"]["kind"], "Namas")

    def test_sodyba_fields(self) -> None:
        item = sodyba()
        self.assertEqual(item["source_id"], "9189")
        self.assertEqual(item["title"], "Sodyba, Genčai")
        self.assertEqual(item["property_type"], "house")
        self.assertEqual(item["price"], 20000)
        self.assertEqual(item["area_sqm"], 40)
        self.assertEqual(item["plot_area_ares"], 125)
        self.assertEqual(item["rooms"], 2)
        self.assertEqual(item["total_floors"], 2)
        self.assertEqual(item["building_type"], "wooden")
        # The page has no year and no heating row: nothing is made up.
        self.assertIsNone(item.get("year_built"))
        self.assertIsNone(item.get("heating_type"))

    def test_the_address_names_the_place_and_the_district(self) -> None:
        item = house()
        self.assertEqual(item["address"], "Kretingsodis, Kretingos r. sav.")
        self.assertEqual(item["city"], "Kretingsodis")
        self.assertEqual(item["municipality"], "Kretingos r. sav.")
        self.assertEqual(sodyba()["city"], "Genčai")
        self.assertEqual(sodyba()["address"], "Genčai, Kretingos r. sav.")

    def test_a_village_written_with_its_kind_is_not_passed_as_the_town(self) -> None:
        # One ad of the proving crawl read "Rūdaičių k.": the genitive, with its marker. No
        # town is passed then, and the pipeline reads the village's own name from the address.
        markup = read_fixture("naminta_detail_house.html")
        row = '<td class="object_info_table_td">Kretingsodis,  </td>'
        self.assertEqual(markup.count(row), 1)
        response = make_response(
            ADS + "50721-namas-kretingsodis",
            markup.replace(row, '<td class="object_info_table_td">Rūdaičių k.,  </td>'),
        )
        (item,) = spider("house").parse_detail(response)
        self.assertEqual(item["address"], "Rūdaičių k., Kretingos r. sav.")
        self.assertEqual(item["city"], "")
        self.assertEqual(run_pipelines(spider("house"), item)["city"], "Rūdaičiai")

    def test_photos_are_the_ads_own_unique_absolute_urls(self) -> None:
        photos = house()["photo_urls"]
        self.assertEqual(
            len(photos), 18
        )  # the gallery's 19 links (the first twice), not the similar ads
        self.assertEqual(len(set(photos)), 18)
        self.assertEqual(
            photos[0],
            "https://www.naminta.lt/images_mod/namai/kretingos-r-sav-kretingsodzio-k-tuju-g-4756354.jpg",
        )
        self.assertTrue(all(u.startswith("https://www.naminta.lt/images") for u in photos))
        self.assertEqual(len(sodyba()["photo_urls"]), 8)
        self.assertTrue(sodyba()["photo_urls"][0].startswith("https://www.naminta.lt/images/"))

    def test_the_similar_ads_strip_is_not_read(self) -> None:
        # The page ends with "Panašūs skelbimai": three other ads, a flat among them.
        markup = read_fixture("naminta_detail_house.html")
        self.assertIn("Panašūs skelbimai", markup)
        self.assertIn("butas-klaipeda", markup)
        item = house()
        self.assertNotIn("butas", dumped(item).lower())
        self.assertNotIn("sulupes", dumped(item).lower())

    def test_description_is_the_listings_own_text(self) -> None:
        text = house()["description"]
        self.assertTrue(text.startswith("Parduodamas pilnai įrengtas mūrinis sodo namas"))
        self.assertIn("\n", text)  # the <br> breaks are line breaks
        self.assertNotIn("<br", text)
        self.assertNotIn("Susisiekti dėl objekto", text)
        self.assertTrue(sodyba()["description"].startswith("Kretingos r. Genčių k."))

    def test_no_contact_data_reaches_the_item(self) -> None:
        for fixture in (
            "naminta_detail_house.html",
            "naminta_detail_sodyba.html",
            "naminta_detail_plot.html",
            "naminta_detail_plot_street.html",
            "naminta_detail_plot_photo.html",
        ):
            # The fixture really carries the redacted broker box, so this test has teeth.
            self.assertIn("Agentas Pavardenis", read_fixture(fixture))
            self.assertIn("+370 600 00000", read_fixture(fixture))
            self.assertIn("agent@example.invalid", read_fixture(fixture))
        for item in (house(), sodyba(), plot(), plot_street(), plot_photo()):
            blob = dumped(item)
            for value in PLACEHOLDERS:
                self.assertNotIn(value, blob)
            self.assertNotRegex(blob, r"\+370|@|tel[.:]|Vadybinink")

    def test_a_phone_written_in_the_description_is_cut(self) -> None:
        markup = read_fixture("naminta_detail_sodyba.html").replace(
            "šalia upelis", "šalia upelis.<br>Skambinkite tel. 8 600 12345 Jonui Jonaitičiui"
        )
        (item,) = spider("house").parse_detail(make_response(ADS + "9189-sodyba", markup))
        self.assertNotRegex(item["description"], r"8 600|12345|Jonaitič")

    def test_the_item_passes_the_listing_pipelines(self) -> None:
        out = run_pipelines(spider("house"), house())
        self.assertEqual(out["price"], 65000.0)
        self.assertEqual(out["currency"], "EUR")
        self.assertEqual(out["year_built"], 1993)
        self.assertEqual(out["property_type"], "house")
        for value in PLACEHOLDERS:
            self.assertNotIn(value, dumped(out))

    def test_no_sold_or_reserved_mark_is_read(self) -> None:
        # None of the 131 saved cards and none of the saved ad pages shows a badge.
        for item in (house(), sodyba(), plot()):
            self.assertNotIn("_status_marks", item)

    def test_a_price_in_words_is_passed_on_as_words(self) -> None:
        markup = read_fixture("naminta_detail_house.html").replace("65000€", "sutartinė")
        (item,) = spider("house").parse_detail(make_response(ADS + "50721-x", markup))
        self.assertEqual(item["price"], "sutartinė")

    def test_a_plot_page_on_the_house_scan_is_skipped(self) -> None:
        sp = spider("house")
        markup = read_fixture("naminta_detail_plot.html")
        self.assertEqual(list(sp.parse_detail(make_response(ADS + "46758-x", markup))), [])

    def test_page_without_a_listing_yields_nothing(self) -> None:
        for target in ("house", "plot"):
            with self.subTest(target=target):
                response = make_response(ADS + "1", "<html><body>403</body></html>")
                self.assertEqual(list(spider(target).parse_detail(response)), [])
        index = read_fixture("naminta_index_houses_p1.html")
        self.assertEqual(list(spider("house").parse_detail(make_response(ADS + "1", index))), [])


class PlotTest(unittest.TestCase):
    def test_plot_fields(self) -> None:
        item = plot()
        self.assertEqual(item["property_type"], "plot")
        self.assertEqual(item["listing_type"], "sale")
        self.assertEqual(item["source_id"], "46758")
        self.assertEqual(item["url"], ADS + "46758-sklypas-lazdininkai")
        self.assertEqual(item["title"], "Sklypas, Lazdininkai")
        self.assertEqual(item["price"], 10000)
        self.assertEqual(item["plot_area_ares"], 11)
        self.assertEqual(item["raw_data"]["land_purpose"], "Namo statybai")
        self.assertNotIn("utilities", item["raw_data"])  # no structured feature field
        self.assertEqual(item["photo_urls"], [])  # this ad has no photo
        for field in BUILDING_FIELDS:
            self.assertIsNone(item.get(field), field)

    def test_decimal_ares_use_the_dot(self) -> None:
        # "8.6 a." and "(1104.65 /a.)": this site's decimal mark is the dot.
        item = plot_street()
        self.assertEqual(item["plot_area_ares"], 8.6)
        self.assertEqual(item["price"], 9500)

    def test_a_street_is_part_of_the_address(self) -> None:
        item = plot_street()
        self.assertEqual(item["title"], "Sklypas, Kretinga, Laumės g.")
        self.assertEqual(item["address"], "Kretinga, Laumės g., Kretingos r. sav.")
        self.assertEqual(item["city"], "Kretinga")

    def test_plot_with_a_photo_and_an_agricultural_purpose(self) -> None:
        item = plot_photo()
        self.assertEqual(item["plot_area_ares"], 150)
        self.assertEqual(item["raw_data"]["land_purpose"], "Žemės ūkiui")
        self.assertEqual(
            item["photo_urls"], ["https://www.naminta.lt/images/img531557638920_2.jpg"]
        )

    def test_plot_address_names_the_district(self) -> None:
        item = plot()
        self.assertEqual(item["address"], "Lazdininkai, Kretingos r. sav.")
        self.assertEqual(item["municipality"], "Kretingos r. sav.")

    def test_the_plot_item_passes_the_listing_pipelines(self) -> None:
        out = run_pipelines(spider("plot"), plot_street())
        self.assertEqual(out["price"], 9500.0)
        self.assertEqual(out["currency"], "EUR")
        self.assertEqual(out["plot_area_ares"], 8.6)
        self.assertEqual(out["property_type"], "plot")
        for value in PLACEHOLDERS:
            self.assertNotIn(value, dumped(out))

    def test_a_house_page_on_the_plot_scan_is_skipped(self) -> None:
        sp = spider("plot")
        markup = read_fixture("naminta_detail_sodyba.html")
        self.assertEqual(list(sp.parse_detail(make_response(ADS + "9189-sodyba", markup))), [])


if __name__ == "__main__":
    unittest.main()
