"""eaukcionai.lt spider against saved pages (no network).

    bash scripts/wt.sh scrapers python -m unittest discover -s tests -p "test_spider_eaukcionai.py"

The fixtures are real pages, trimmed and redacted (tests/fixtures/README.md). No announced or
running lot of a house was on the site on 2026-12-05, so the house, the building-and-land lot
and the plot of the "Kiti aukcionai" kind are lots that had already finished: the tests that
read them as items turn their state label to "Vykstančios" first (`running`), and say so.
"""

import re
import unittest
from urllib.parse import parse_qs, urlsplit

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
from realestate_spiders.spiders.listings.eaukcionai import PAGE_SIZE, EaukcionaiSpider

# One list for both scans: announced and running auctions of real estate in Kretingos r. sav.
DISTRICT_URL = (
    "https://www.eaukcionai.lt/evs/pages/auctions.do?listType=1&page=0&estateType=1"
    "&municipality=127&stateType=PASKELBTA-IR-VYKSTA"
)
# The lists the other saved pages were drawn for: the held lots (state "Įvyko"), the empty one
# ("Paskelbta") and the national one (no municipality) the two pager pages come from.
HELD_URL = DISTRICT_URL.replace("PASKELBTA-IR-VYKSTA", "IVYKUSIOS")
EMPTY_URL = DISTRICT_URL.replace("PASKELBTA-IR-VYKSTA", "PASKELBTOS")
NATIONAL_URL = DISTRICT_URL.replace("&municipality=127", "")
AD = "https://www.eaukcionai.lt/evs/pages/auction.do?id={}&number={}"
PLOT_SHARE_URL = AD.format(910701, 910702)
HOUSE_URL = AD.format(910401, 910402)
BUILDING_URL = AD.format(337492, 336747)
KITI_URL = AD.format(339020, 338688)
BUILDING_FIELDS = ("area_sqm", "rooms", "year_built", "total_floors", "building_type")

PLOT_SHARE = "eaukcionai_detail_plot_share.html"
HOUSE = "eaukcionai_detail_house.html"
BUILDING_AND_LAND = "eaukcionai_detail_building_and_land.html"
KITI_PLOT = "eaukcionai_detail_plot_kiti.html"


def spider(target=None, **kwargs) -> EaukcionaiSpider:
    return make_spider(EaukcionaiSpider, **({"target": target} if target else {}), **kwargs)


def parse_index(
    sp, fixture="eaukcionai_index_kretinga_running.html", page=1, markup=None, url=DISTRICT_URL
):
    """One list page for the walk that starts at `url`: each saved list is read with the start
    URL it was drawn for (the page's own search form says which filters it shows)."""
    markup = markup if markup is not None else read_fixture(fixture)
    response = make_response(url, markup, index_url=url, page=page)
    return list(sp.parse_index(response))


CARD = re.compile(r"^\t\t<li>\s*<a\b.*?</div>\s*\n\t\t</li>", re.S | re.M)


def with_cards(markup: str, count: int) -> str:
    """The saved list with `count` result cards: the first card repeated under made-up ids (the
    saved pager pages keep 3 of their 20 cards)."""
    card = CARD.search(markup)[0]
    ids = re.search(r"id=(\d+)&number=(\d+)", card)
    cards = "".join(
        card.replace(ids[1], str(300000 + n)).replace(ids[2], str(400000 + n)) for n in range(count)
    )
    return re.sub(
        r'(<ul class="bid_list">).*?(\n</ul>\n)',
        lambda m: m[1] + cards + m[2],
        markup,
        count=1,
        flags=re.S,
    )


def with_selected(markup: str, select: str, value: str) -> str:
    """The saved list's search form with another option selected in the select `select`."""
    block = re.search(rf'<select id="{select}".*?</select>', markup, re.S)[0]
    changed = re.sub(r' selected="selected"', "", block)
    changed = changed.replace(f'<option value="{value}"', f'<option value="{value}" selected', 1)
    assert changed != block
    return markup.replace(block, changed)


def running(markup: str) -> str:
    """A finished lot's page as a running lot's: only the state label changes."""
    out = re.sub(r">(Įvykusios|Įvykęs)<", ">Vykstančios<", markup)
    assert out != markup
    return out


def items_of(markup: str, url: str, target: str, sp=None):
    sp = sp or spider(target)
    return sp, list(sp.parse_detail(make_response(url, markup)))


def one(markup: str, url: str, target: str):
    _, items = items_of(markup, url, target)
    assert len(items) == 1, items
    return items[0]


def plot_share():
    return one(read_fixture(PLOT_SHARE), PLOT_SHARE_URL, "plot")


def house():
    return one(running(read_fixture(HOUSE)), HOUSE_URL, "house")


def kiti_plot():
    return one(running(read_fixture(KITI_PLOT)), KITI_URL, "plot")


def house_and_land():
    """The Turto bankas lot (admin building, yard, a plot) with its building named as a house,
    so the lot is a house lot: a made-up name over real rows."""
    markup = running(read_fixture(BUILDING_AND_LAND)).replace(
        "Parduodamas turtas: Administracinis pastatas",
        "Parduodamas turtas: Gyvenamasis namas",
    )
    return one(markup, BUILDING_URL, "house")


def with_object(markup: str, *, name=None, subtype=None, first=True) -> str:
    """The first object block of a saved page under another name and/or "Turto potipis"."""
    heading = re.search(r"Parduodamas turtas: [^\n<]+", markup)
    sub = re.search(r"(Turto potipis:</span>\s*<span class=\"right\">\s*)([^\n<]+)", markup)
    if name:
        markup = markup.replace(heading[0], f"Parduodamas turtas: {name}", 1)
    if subtype:
        markup = markup.replace(sub[0], sub[1] + subtype, 1)
    return markup


def sold_area(markup: str, old: str, new: str) -> str:
    """The "Parduodamo turto dalies plotas" row of the first object, `old` read as `new`."""
    out = re.sub(
        r"(Parduodamo turto dalies plotas:</span>\s*<span class=\"right\">\s*)" + re.escape(old),
        lambda m: m[1] + new,
        markup,
        count=1,
    )
    assert out != markup
    return out


def with_second_land(markup: str, share: str, sold: str) -> str:
    """The running share lot with a second object of its kind: the first object's block again,
    with its own share and sold area ("34&#32;" is how the page writes "34 ")."""
    start = markup.index('<div class="product_desc">')
    end = markup.index("</main>")
    second = markup[start:end].replace(
        '<span class="right">1/6</span>', f'<span class="right">{share}</span>'
    )
    second = second.replace("17&#32;", f"{sold}&#32;")
    return markup[:end] + second + markup[end:]


class StartTest(unittest.TestCase):
    def test_uses_the_shared_base(self) -> None:
        self.assertTrue(issubclass(EaukcionaiSpider, ListingSpider))

    def test_both_scans_walk_the_one_district_list(self) -> None:
        # One list holds houses and plots, so one walk that ends by itself serves both scans;
        # the lot's own objects say which scan it belongs to.
        source = get_source("eaukcionai")
        for target in ("house", "plot"):
            with self.subTest(target=target):
                sp = spider(target)
                self.assertEqual(sp.target, target)
                self.assertEqual([r.url for r in collect_start(sp)], [DISTRICT_URL])
                self.assertEqual(source.target(target).start_urls, (DISTRICT_URL,))
        self.assertEqual(spider().target, "house")
        self.assertEqual(spider().region, "kretinga")
        self.assertEqual(spider(max_pages="1").max_pages, 1)

    def test_the_start_url_is_announced_and_running_real_estate_of_kretinga(self) -> None:
        for url in get_source("eaukcionai").start_urls:
            query = parse_qs(urlsplit(url).query)
            self.assertEqual(query["municipality"], ["127"])  # Kretingos r. sav.
            self.assertEqual(query["estateType"], ["1"])  # Nekilnojamas turtas
            # The site's own "Paskelbta ir Vyksta": never a finished auction.
            self.assertEqual(query["stateType"], ["PASKELBTA-IR-VYKSTA"])
            self.assertEqual(query["page"], ["0"])  # the site counts pages from 0

    def test_the_source_is_off_until_the_owner_decides_how_lots_are_shown(self) -> None:
        source = get_source("eaukcionai")
        self.assertTrue(source.built)
        self.assertFalse(source.enabled)
        self.assertIn("owner", source.note.lower())

    def test_pages_count_from_zero(self) -> None:
        sp = spider()
        self.assertEqual(sp.page_url(DISTRICT_URL, 1), DISTRICT_URL)
        self.assertEqual(sp.page_url(DISTRICT_URL, 2), DISTRICT_URL.replace("page=0", "page=1"))
        self.assertEqual(sp.page_url(DISTRICT_URL, 47), DISTRICT_URL.replace("page=0", "page=46"))

    def test_a_start_url_with_no_page_parameter_gets_one(self) -> None:
        url = DISTRICT_URL.replace("&page=0", "")
        self.assertIn("page=0", spider().page_url(url, 1))
        self.assertIn("page=2", spider().page_url(url, 3))

    def test_no_browser_is_started(self) -> None:
        handlers = EaukcionaiSpider.custom_settings["DOWNLOAD_HANDLERS"]
        for scheme in ("http", "https"):
            self.assertNotIn("playwright", handlers[scheme].lower())

    def test_polite_settings_for_a_government_site(self) -> None:
        self.assertGreaterEqual(EaukcionaiSpider.custom_settings["DOWNLOAD_DELAY"], 5)
        self.assertEqual(EaukcionaiSpider.custom_settings["CONCURRENT_REQUESTS_PER_DOMAIN"], 1)
        self.assertGreaterEqual(get_source("eaukcionai").delay_s, 5)


class IndexTest(unittest.TestCase):
    def test_every_card_gets_one_detail_request(self) -> None:
        sp = spider("plot")
        details, _ = split_requests(sp, parse_index(sp))
        self.assertEqual([r.url for r in details], [PLOT_SHARE_URL])
        self.assertEqual(sp.crawler.stats.get_value("nt/links_seen"), 1)

    def test_every_card_of_a_longer_list_is_read_whatever_its_photo(self) -> None:
        # Eight cards, one of them with no photo (its link carries a CSS class instead of an
        # image), the finished ones with extra registration rows: all eight are lots.
        sp = spider("house")
        details, _ = split_requests(
            sp, parse_index(sp, "eaukcionai_index_kretinga_held.html", url=HELD_URL)
        )
        self.assertEqual(len(details), 8)
        self.assertIn(AD.format(910501, 910502), [r.url for r in details])

    def test_a_list_below_a_full_page_with_no_pager_is_the_whole_list(self) -> None:
        # 1 and 8 cards, both saved with no pager: the site draws one only past a page.
        for fixture, url in (
            ("eaukcionai_index_kretinga_running.html", DISTRICT_URL),
            ("eaukcionai_index_kretinga_held.html", HELD_URL),
        ):
            with self.subTest(fixture=fixture):
                sp = spider("plot")
                _, pages = split_requests(sp, parse_index(sp, fixture, url=url))
                self.assertEqual(pages, [])
                self.assertEqual(walk_ends(sp), {"ended": 1})

    def test_a_full_page_with_no_pager_is_not_the_last(self) -> None:
        sp = spider("plot")
        markup = with_cards(read_fixture("eaukcionai_index_kretinga_running.html"), PAGE_SIZE)
        _, pages = split_requests(sp, parse_index(sp, markup=markup))
        self.assertEqual([r.meta["page"] for r in pages], [2])
        self.assertEqual(walk_ends(sp), {})

    def test_the_saved_empty_list_says_it_lists_none(self) -> None:
        sp = spider("house")
        self.assertEqual(parse_index(sp, "eaukcionai_index_empty.html", url=EMPTY_URL), [])
        self.assertEqual(walk_ends(sp), {"empty": 1})
        self.assertEqual(sp.crawler.stats.get_value("nt/walks_none_listed"), 1)

    def test_a_list_with_lots_does_not_say_none(self) -> None:
        markup = read_fixture("eaukcionai_index_kretinga_running.html")
        self.assertFalse(spider().site_says_none(make_response(DISTRICT_URL, markup)))

    def test_a_page_that_is_not_the_empty_list_says_nothing(self) -> None:
        empty = read_fixture("eaukcionai_index_empty.html")
        card_list = re.search(
            r'<ul class="bid_list">.*?\n</ul>\n',
            read_fixture("eaukcionai_index_kretinga_running.html"),
            re.S,
        )[0]
        for markup in (
            # another message in the same place
            empty.replace("Pagal nurodytus kriterijus rezultatų nerasta.", "Klaida"),
            # the message over a list that holds a card
            empty.replace("</form>", card_list + "</form>"),
        ):
            sp = spider("plot")
            parse_index(sp, markup=markup, url=EMPTY_URL)
            self.assertIsNone(sp.crawler.stats.get_value("nt/walks_none_listed"))
        # an empty first page, never a complete walk
        sp = spider("plot")
        parse_index(
            sp,
            markup=empty.replace("Pagal nurodytus kriterijus rezultatų nerasta.", "Klaida"),
            url=EMPTY_URL,
        )
        self.assertEqual(walk_ends(sp), {"empty": 1})

    def test_page_one_of_a_paged_list_asks_for_page_two(self) -> None:
        # The saved pager pages keep 3 of their 20 cards: a full page is made of them.
        sp = spider()
        markup = with_cards(read_fixture("eaukcionai_index_pager_first.html"), PAGE_SIZE)
        details, pages = split_requests(sp, parse_index(sp, markup=markup, url=NATIONAL_URL))
        self.assertEqual(len(details), PAGE_SIZE)
        self.assertEqual([r.url for r in pages], [NATIONAL_URL.replace("page=0", "page=1")])
        self.assertEqual(pages[0].meta["page"], 2)
        self.assertEqual(walk_ends(sp), {})

    def test_the_last_page_is_the_active_one_with_a_disabled_next(self) -> None:
        # Its own count (3 of 16 cards saved) is not checked: a last page is as long as it is.
        sp = spider()
        details, pages = split_requests(
            sp, parse_index(sp, "eaukcionai_index_pager_last.html", page=47, url=NATIONAL_URL)
        )
        self.assertEqual(len(details), 3)
        self.assertEqual(pages, [])
        self.assertEqual(walk_ends(sp), {"ended": 1})

    def test_the_active_page_must_be_the_page_asked_for(self) -> None:
        sp = spider()
        parse_index(sp, "eaukcionai_index_pager_last.html", page=46, url=NATIONAL_URL)
        self.assertNotIn("ended", walk_ends(sp))

    def test_an_enabled_next_link_is_not_the_last_page(self) -> None:
        markup = read_fixture("eaukcionai_index_pager_last.html").replace(
            '<li class="disabled">\n\t\t\t\t\t\t<a href="#" data-page="47"',
            '<li>\n\t\t\t\t\t\t<a href="#" data-page="47"',
        )
        self.assertIn('<li>\n\t\t\t\t\t\t<a href="#" data-page="47"', markup)
        sp = spider()
        parse_index(sp, page=47, markup=with_cards(markup, PAGE_SIZE), url=NATIONAL_URL)
        self.assertNotIn("ended", walk_ends(sp))

    def test_a_later_numbered_page_is_not_the_last_page(self) -> None:
        markup = read_fixture("eaukcionai_index_pager_last.html").replace(
            '<li class="disabled">\n\t\t\t\t\t\t<a href="#" data-page="47"',
            '<li><a href="#" data-page="48" class="paginationLink">49</a></li>\n'
            '<li class="disabled">\n\t\t\t\t\t\t<a href="#" data-page="47"',
        )
        sp = spider()
        parse_index(sp, page=47, markup=with_cards(markup, PAGE_SIZE), url=NATIONAL_URL)
        self.assertNotIn("ended", walk_ends(sp))

    def test_page_one_served_again_for_page_two_is_not_complete(self) -> None:
        sp = spider()
        markup = with_cards(read_fixture("eaukcionai_index_pager_first.html"), PAGE_SIZE)
        parse_index(sp, markup=markup, url=NATIONAL_URL)
        parse_index(sp, markup=markup, page=2, url=NATIONAL_URL)
        self.assertEqual(walk_ends(sp), {"failed": 1})

    def test_max_pages_stops_the_walk(self) -> None:
        sp = spider(max_pages="1")
        markup = with_cards(read_fixture("eaukcionai_index_pager_first.html"), PAGE_SIZE)
        _, pages = split_requests(sp, parse_index(sp, markup=markup, url=NATIONAL_URL))
        self.assertEqual(pages, [])
        self.assertEqual(walk_ends(sp), {"cut": 1})


class ListDrawnForTheFiltersTest(unittest.TestCase):
    """The start URL asks for announced and running real estate of Kretingos r. sav.; the list's
    own search form says what it was drawn for. A page drawn for anything else is not read (a
    list of another district would be walked to its end, every lot skipped and the held lots
    counted as missed), and its walk fails."""

    def failed_walk(self, fixture, url, markup=None, page=1):
        sp = spider("plot")
        with self.assertLogs("eaukcionai", "ERROR") as logs:
            requests = parse_index(sp, fixture, page=page, markup=markup, url=url)
        self.assertEqual(requests, [])  # no lot of the page is asked for, no later page
        self.assertEqual(walk_ends(sp), {"failed": 1})
        return logs.output[0]

    def test_the_saved_lists_show_the_filters_they_were_asked_for(self) -> None:
        for fixture, url in (
            ("eaukcionai_index_kretinga_running.html", DISTRICT_URL),
            ("eaukcionai_index_kretinga_held.html", HELD_URL),
            ("eaukcionai_index_empty.html", EMPTY_URL),
        ):
            with self.subTest(fixture=fixture), self.assertNoLogs("eaukcionai", "ERROR"):
                sp = spider("plot")
                parse_index(sp, fixture, url=url)
                self.assertNotIn("failed", walk_ends(sp))
        # the national list: no municipality asked for, none selected
        with self.assertNoLogs("eaukcionai", "ERROR"):
            sp = spider("plot")
            markup = with_cards(read_fixture("eaukcionai_index_pager_first.html"), PAGE_SIZE)
            parse_index(sp, markup=markup, url=NATIONAL_URL)
            self.assertNotIn("failed", walk_ends(sp))

    def test_a_list_of_another_district_fails_the_walk(self) -> None:
        markup = with_selected(
            read_fixture("eaukcionai_index_kretinga_running.html"), "municipality", "43"
        )
        message = self.failed_walk(None, DISTRICT_URL, markup)
        self.assertIn("municipality", message)
        self.assertIn(DISTRICT_URL, message)

    def test_a_list_for_no_district_fails_the_walk(self) -> None:
        markup = with_selected(
            read_fixture("eaukcionai_index_kretinga_running.html"), "municipality", ""
        )
        self.assertIn("municipality", self.failed_walk(None, DISTRICT_URL, markup))

    def test_a_national_list_read_for_the_district_fails_the_walk(self) -> None:
        markup = with_cards(read_fixture("eaukcionai_index_pager_first.html"), PAGE_SIZE)
        self.assertIn("municipality", self.failed_walk(None, DISTRICT_URL, markup))

    def test_a_list_of_finished_lots_fails_the_walk(self) -> None:
        # The held list read for the running start URL: its lots are not ours to keep alive.
        message = self.failed_walk("eaukcionai_index_kretinga_held.html", DISTRICT_URL)
        self.assertIn("stateType", message)

    def test_a_list_of_another_kind_of_property_fails_the_walk(self) -> None:
        markup = with_selected(
            read_fixture("eaukcionai_index_kretinga_running.html"), "estateType", "2"
        )
        self.assertIn("estateType", self.failed_walk(None, DISTRICT_URL, markup))

    def test_a_later_page_drawn_for_other_filters_fails_the_walk(self) -> None:
        sp = spider("plot")
        full = with_cards(read_fixture("eaukcionai_index_pager_first.html"), PAGE_SIZE)
        parse_index(sp, markup=full, url=NATIONAL_URL)
        other = with_selected(full, "municipality", "43")
        with self.assertLogs("eaukcionai", "ERROR"):
            parse_index(sp, markup=other, page=2, url=NATIONAL_URL)
        self.assertEqual(walk_ends(sp), {"failed": 1})

    def test_a_page_with_no_search_form_cannot_be_confirmed_and_fails_the_walk(self) -> None:
        message = self.failed_walk(None, DISTRICT_URL, "<html><body>nothing</body></html>")
        self.assertIn("search form", message)

    def test_the_check_reads_the_start_url_not_a_constant(self) -> None:
        # Another district asked for and drawn: no complaint.
        url = DISTRICT_URL.replace("municipality=127", "municipality=43")
        markup = with_selected(
            read_fixture("eaukcionai_index_kretinga_running.html"), "municipality", "43"
        )
        with self.assertNoLogs("eaukcionai", "ERROR"):
            parse_index(spider("plot"), markup=markup, url=url)


class ShortPageTest(unittest.TestCase):
    """A list page that links a later page holds a full page of cards. One that holds fewer (or
    more) is a page cut short or broken: it yields no links and the walk fails, never a walk
    that goes on or ends complete on what was left."""

    def test_a_short_first_page_that_links_a_later_one_fails_the_walk(self) -> None:
        sp = spider("plot")
        saved = read_fixture("eaukcionai_index_pager_first.html")  # 3 cards of 20, pager of 47
        with self.assertLogs("eaukcionai", "ERROR") as logs:
            requests = parse_index(sp, markup=saved, url=NATIONAL_URL)
        self.assertEqual(requests, [])
        self.assertEqual(walk_ends(sp), {"failed": 1})
        self.assertIn("3 cards", logs.output[0])
        self.assertEqual(sp.crawler.stats.get_value("nt/links_seen"), None)

    def test_a_short_middle_page_fails_the_walk(self) -> None:
        sp = spider("plot")
        full = with_cards(read_fixture("eaukcionai_index_pager_first.html"), PAGE_SIZE)
        parse_index(sp, markup=full, url=NATIONAL_URL)
        short = with_cards(read_fixture("eaukcionai_index_pager_first.html"), PAGE_SIZE - 1)
        with self.assertLogs("eaukcionai", "ERROR"):
            requests = parse_index(sp, markup=short, page=2, url=NATIONAL_URL)
        self.assertEqual(requests, [])
        self.assertEqual(walk_ends(sp), {"failed": 1})

    def test_a_longer_page_than_the_site_draws_fails_the_walk_too(self) -> None:
        sp = spider("plot")
        long_page = with_cards(read_fixture("eaukcionai_index_pager_first.html"), PAGE_SIZE + 1)
        with self.assertLogs("eaukcionai", "ERROR"):
            self.assertEqual(parse_index(sp, markup=long_page, url=NATIONAL_URL), [])
        self.assertEqual(walk_ends(sp), {"failed": 1})

    def test_a_full_page_goes_on(self) -> None:
        sp = spider("plot")
        full = with_cards(read_fixture("eaukcionai_index_pager_first.html"), PAGE_SIZE)
        with self.assertNoLogs("eaukcionai", "ERROR"):
            parse_index(sp, markup=full, url=NATIONAL_URL)
        self.assertEqual(walk_ends(sp), {})

    def test_the_last_page_may_be_short(self) -> None:
        sp = spider("plot")
        with self.assertNoLogs("eaukcionai", "ERROR"):
            parse_index(sp, "eaukcionai_index_pager_last.html", page=47, url=NATIONAL_URL)
        self.assertEqual(walk_ends(sp), {"ended": 1})


class PlotLotTest(unittest.TestCase):
    """The one running lot of 2026-12-05: a 1/6 share of a plot, a bailiff's second auction."""

    def test_fields(self) -> None:
        item = plot_share()
        self.assertEqual(item["source"], "eaukcionai")
        self.assertEqual(item["source_id"], "910701")
        self.assertEqual(item["url"], PLOT_SHARE_URL)
        self.assertEqual(item["title"], "Varžytynės: Žemės sklypas 1/6 dalis, Gintarų k.")
        self.assertEqual(item["property_type"], "plot")
        self.assertEqual(item["listing_type"], "sale")
        self.assertEqual(item["price"], 323)  # the start price, "323 Eur"
        # the size of the share sold ("Parduodamo turto dalies plotas": 17 a.), not of the whole
        # plot (102 a.): the price is the share's, so the area must be too
        self.assertEqual(item["plot_area_ares"], 17)
        self.assertEqual(item["cadastral_number"], "0000/0000:000")
        for field in BUILDING_FIELDS:
            self.assertIsNone(item.get(field), field)

    def test_the_auction_facts_are_kept_as_the_page_states_them(self) -> None:
        self.assertEqual(
            plot_share()["raw_data"]["auction"],
            {
                "start_price": 323,
                "ends_at": "2026-12-21 12:26:59",
                "ends_at_zone": "Europe/Vilnius",
                "number": "910702",
                "share": "1/6",
                "whole_area": "102 a. (1,02 ha.)",  # the whole plot, as the page states it
                "organiser_kind": "Antstolių varžytynės",
            },
        )

    def test_the_end_time_is_noted_as_lithuanian_local_time(self) -> None:
        # The page states a date and a time and no zone; the portal is run in Lithuania.
        self.assertEqual(plot_share()["raw_data"]["auction"]["ends_at_zone"], "Europe/Vilnius")
        markup = re.sub(
            r"<li>\s*<span class=\"left\">\s*Pabaigos data:.*?</li>",
            "",
            read_fixture(PLOT_SHARE),
            flags=re.S,
        )
        _, items = items_of(markup, PLOT_SHARE_URL, "plot")
        self.assertNotIn("ends_at", items[0]["raw_data"]["auction"])
        self.assertNotIn("ends_at_zone", items[0]["raw_data"]["auction"])

    def test_the_address_names_the_place_and_the_district(self) -> None:
        item = plot_share()
        self.assertEqual(item["address"], "Gintarų k., Kretingos r. sav.")
        self.assertEqual(item["city"], "")  # "Gintarų k." is the genitive, not the village's name
        self.assertEqual(item["municipality"], "Kretingos r. sav.")

    def test_photos_are_the_lots_own_full_size_urls_once_each(self) -> None:
        photos = plot_share()["photo_urls"]
        self.assertEqual(
            photos,
            [
                f"https://www.eaukcionai.lt/evap-image/image/910701/{n}/hd"
                for n in (926234, 926235, 926236)
            ],
        )

    def test_description_is_the_objects_own_text(self) -> None:
        text = plot_share()["description"]
        self.assertTrue(text.startswith("Žemės sklypo kadastro numeris"))
        self.assertIn("Kelio servitutas", text)
        self.assertIn("\n", text)

    def test_no_map_pin_is_invented(self) -> None:
        # The map on the page is an image, there is no coordinate.
        item = plot_share()
        self.assertIsNone(item.get("latitude"))
        self.assertIsNone(item.get("longitude"))

    def test_the_item_passes_the_listing_pipelines(self) -> None:
        out = run_pipelines(spider("plot"), plot_share())
        self.assertEqual(out["price"], 323.0)
        self.assertEqual(out["currency"], "EUR")
        self.assertEqual(out["plot_area_ares"], 17.0)
        self.assertEqual(out["property_type"], "plot")

    def test_a_lot_with_no_share_names_none(self) -> None:
        item = kiti_plot()
        self.assertNotIn("share", item["raw_data"]["auction"])
        self.assertEqual(item["title"], "Varžytynės: Žemės sklypas, Knygnešių g. 1D, Kretingos m.")

    def test_the_kiti_aukcionai_lot(self) -> None:
        item = kiti_plot()
        self.assertEqual(item["source_id"], "339020")
        self.assertEqual(item["price"], 22642)
        self.assertEqual(item["plot_area_ares"], 16.2)
        self.assertEqual(item["cadastral_number"], "5634/0004:1316")
        self.assertEqual(item["address"], "Knygnešių g. 1D, Kretingos m., Kretingos r. sav.")
        self.assertEqual(
            item["raw_data"]["auction"],
            {
                "start_price": 22642,
                "ends_at": "2026-10-20 14:23:01",
                "ends_at_zone": "Europe/Vilnius",
                "number": "338688",
                "organiser_kind": "Kiti aukcionai",
            },
        )
        # the lot's own text is "Apie objektą"; the object row's description is empty
        self.assertIn("valstybinės žemės sklypas", item["description"])

    def test_a_house_lot_page_on_the_plot_scan_is_skipped(self) -> None:
        sp, items = items_of(running(read_fixture(HOUSE)), HOUSE_URL, "plot")
        self.assertEqual(items, [])
        self.assertEqual(sp.crawler.stats.get_value("nt/details_skipped"), 1)


class HouseLotTest(unittest.TestCase):
    def test_house_fields(self) -> None:
        item = house()
        self.assertEqual(item["source_id"], "910401")
        self.assertEqual(item["title"], "Varžytynės: Gyvenamasis namas, Pavyzdžio g. 1, Abakų k.")
        self.assertEqual(item["property_type"], "house")
        self.assertEqual(item["listing_type"], "sale")
        self.assertEqual(item["price"], 6400)
        self.assertEqual(item["area_sqm"], 68.35)  # "68,35 kv. m": the comma is the decimal mark
        self.assertEqual(item["address"], "Pavyzdžio g. 1, Abakų k., Kretingos r. sav.")
        self.assertEqual(item["city"], "")  # "Abakų k.": the genitive
        self.assertEqual(len(item["photo_urls"]), 6)
        self.assertIsNone(item.get("plot_area_ares"))
        self.assertEqual(
            item["raw_data"]["auction"],
            {
                "start_price": 6400,
                "ends_at": "2026-10-28 11:59:59",
                "ends_at_zone": "Europe/Vilnius",
                "number": "910402",
                "organiser_kind": "Antstolių varžytynės",
            },
        )

    def test_a_house_with_a_plot_in_the_lot_takes_the_plots_area_too(self) -> None:
        item = house_and_land()
        self.assertEqual(item["property_type"], "house")
        self.assertEqual(item["price"], 157312)
        self.assertEqual(item["area_sqm"], 228.98)
        self.assertEqual(item["plot_area_ares"], 5.98)
        self.assertEqual(item["address"], "Tvenkinio g. 1, Kretingos m., Kretingos r. sav.")
        self.assertEqual(item["raw_data"]["auction"]["organiser_kind"], "Turto banko aukcionai")
        # photos of every object of the lot, each once
        self.assertEqual(len(item["photo_urls"]), len(set(item["photo_urls"])))
        self.assertTrue(
            all(
                u.startswith("https://www.eaukcionai.lt/evap-image/image/337492/")
                for u in item["photo_urls"]
            )
        )

    def test_the_house_item_passes_the_listing_pipelines(self) -> None:
        out = run_pipelines(spider("house"), house())
        self.assertEqual(out["price"], 6400.0)
        self.assertEqual(out["currency"], "EUR")
        self.assertEqual(out["area_sqm"], 68.35)
        self.assertEqual(out["property_type"], "house")

    def test_the_title_always_starts_with_the_auction_marker(self) -> None:
        for item in (plot_share(), house(), kiti_plot(), house_and_land()):
            self.assertTrue(item["title"].startswith("Varžytynės: "), item["title"])


class ShareTest(unittest.TestCase):
    """The start price is the price of the share sold, so the size must be the share's too
    ("Parduodamo turto dalies plotas"); the whole property's size stays in `raw_data`."""

    def test_a_share_of_a_house_takes_the_shares_area_and_keeps_the_whole(self) -> None:
        markup = running(read_fixture(HOUSE)).replace(
            '<span class="right">1/1</span>', '<span class="right">1/2</span>', 1
        )
        markup = sold_area(markup, "68,35", "34,18")
        item = one(markup, HOUSE_URL, "house")
        self.assertEqual(item["area_sqm"], 34.18)
        self.assertEqual(
            item["title"], "Varžytynės: Gyvenamasis namas 1/2 dalis, Pavyzdžio g. 1, Abakų k."
        )
        auction = item["raw_data"]["auction"]
        self.assertEqual(auction["share"], "1/2")
        self.assertEqual(auction["whole_area"], "68,35 kv. m")

    def test_a_whole_property_keeps_no_second_size(self) -> None:
        for item in (house(), kiti_plot()):
            self.assertNotIn("whole_area", item["raw_data"]["auction"])
            self.assertNotIn("share", item["raw_data"]["auction"])

    def test_a_share_with_no_sold_size_has_no_size_not_the_whole_ones(self) -> None:
        markup = re.sub(
            r"<li>\s*<span class=\"left\">\s*Parduodamo turto dalies plotas:</span>.*?</li>",
            "",
            read_fixture(PLOT_SHARE),
            flags=re.S,
            count=1,
        )
        with self.assertLogs("eaukcionai", "WARNING") as logs:
            item = one(markup, PLOT_SHARE_URL, "plot")
        self.assertIsNone(item.get("plot_area_ares"))
        self.assertEqual(item["price"], 323)
        self.assertIn("share", logs.output[0])
        self.assertIn(PLOT_SHARE_URL, logs.output[0])

    def test_two_objects_with_shares_mark_the_lot_as_one_with_every_share(self) -> None:
        markup = with_second_land(read_fixture(PLOT_SHARE), share="1/3", sold="34")
        item = one(markup, PLOT_SHARE_URL, "plot")
        self.assertEqual(item["raw_data"]["auction"]["share"], "1/6, 1/3")
        self.assertEqual(item["title"], "Varžytynės: Žemės sklypas 1/6, 1/3 dalis, Gintarų k.")
        # two objects decide the lot: one size would be a guess
        self.assertIsNone(item.get("plot_area_ares"))

    def test_the_same_share_on_two_objects_is_named_once(self) -> None:
        markup = with_second_land(read_fixture(PLOT_SHARE), share="1/6", sold="17")
        item = one(markup, PLOT_SHARE_URL, "plot")
        self.assertEqual(item["raw_data"]["auction"]["share"], "1/6")

    def test_one_whole_object_and_one_share_make_a_share_lot(self) -> None:
        both = with_second_land(read_fixture(PLOT_SHARE), share="1/3", sold="34")
        markup = both.replace('<span class="right">1/6</span>', '<span class="right">1/1</span>', 1)
        item = one(markup, PLOT_SHARE_URL, "plot")
        self.assertEqual(item["raw_data"]["auction"]["share"], "1/3")
        self.assertEqual(item["title"], "Varžytynės: Žemės sklypas 1/3 dalis, Gintarų k.")

    def test_two_whole_objects_make_no_share_lot(self) -> None:
        whole = read_fixture(PLOT_SHARE).replace(
            '<span class="right">1/6</span>', '<span class="right">1/1</span>'
        )
        markup = with_second_land(whole, share="1/1", sold="17")
        item = one(markup, PLOT_SHARE_URL, "plot")
        self.assertNotIn("share", item["raw_data"]["auction"])

    def test_a_house_lot_takes_the_land_shares_own_area_not_the_whole_plots(self) -> None:
        # The Turto bankas lot with its building named as a house; its plot (5,98 a) sold as a
        # share of a larger plot (166/3326 of 35,88 a: the share is 5,98 a).
        markup = running(read_fixture(BUILDING_AND_LAND)).replace(
            "Parduodamas turtas: Administracinis pastatas",
            "Parduodamas turtas: Gyvenamasis namas",
        )
        cut = markup.rindex('<div class="product_desc">')
        tail = markup[cut:].replace(
            '<span class="right">1/1</span>', '<span class="right">166/3326</span>', 1
        )
        tail = tail.replace("5,98&#32;", "35,88&#32;", 1)
        item = one(markup[:cut] + tail, BUILDING_URL, "house")
        self.assertEqual(item["plot_area_ares"], 5.98)  # was 35.88 with the whole plot's size
        self.assertEqual(item["area_sqm"], 228.98)
        auction = item["raw_data"]["auction"]
        self.assertTrue(auction["whole_plot_area"].startswith("35,88 a."), auction)
        # the house itself is no share: the lot is not marked as one
        self.assertNotIn("share", auction)
        self.assertNotIn("whole_area", auction)


class HeadingTest(unittest.TestCase):
    """Every object of a lot is "Parduodamas turtas: ...": a lease or any other kind of lot has
    another heading and is not a lot for sale (a state-land lease read as a plot priced at its
    rent)."""

    def test_an_object_heading_that_is_not_for_sale_is_an_error(self) -> None:
        for heading in ("Nuomojamas turtas: Žemės sklypas", "Žemės sklypas"):
            for target in ("house", "plot"):
                with self.subTest(heading=heading, target=target):
                    markup = read_fixture(PLOT_SHARE).replace(
                        "Parduodamas turtas: Žemės sklypas", heading
                    )
                    with self.assertLogs("eaukcionai", "ERROR") as logs:
                        _, items = items_of(markup, PLOT_SHARE_URL, target)
                    self.assertEqual(items, [])
                    self.assertIn(PLOT_SHARE_URL, logs.output[0])
                    self.assertIn("Parduodamas turtas:", logs.output[0])

    def test_one_object_with_another_heading_spoils_the_lot(self) -> None:
        # The building-and-land lot as a house lot, its last object (the plot) heading changed.
        markup = running(read_fixture(BUILDING_AND_LAND)).replace(
            "Parduodamas turtas: Administracinis pastatas",
            "Parduodamas turtas: Gyvenamasis namas",
        )
        cut = markup.rindex("Parduodamas turtas:")
        markup = markup[:cut] + "Nuomojamas turtas:" + markup[cut + len("Parduodamas turtas:") :]
        with self.assertLogs("eaukcionai", "ERROR"):
            _, items = items_of(markup, BUILDING_URL, "house")
        self.assertEqual(items, [])

    def test_every_saved_lot_has_the_prefix_so_nothing_is_lost(self) -> None:
        for item in (plot_share(), house(), kiti_plot(), house_and_land()):
            self.assertTrue(item["title"].startswith("Varžytynės: "))


class MissingAddressTest(unittest.TestCase):
    """A deciding object with no "Adresas" is a page the spider cannot place: an error, not a
    quiet skip (the list is already filtered to the district, so it is no other district's)."""

    @staticmethod
    def without_address(markup: str) -> str:
        out = re.sub(
            r"<li>\s*<span class=\"left\">\s*Adresas:</span>.*?</li>", "", markup, flags=re.S
        )
        assert out != markup
        return out

    def test_a_deciding_object_with_no_address_is_an_error_and_not_counted(self) -> None:
        for target, page, url in (
            ("plot", read_fixture(PLOT_SHARE), PLOT_SHARE_URL),
            ("house", running(read_fixture(HOUSE)), HOUSE_URL),
        ):
            with self.subTest(target=target):
                markup = self.without_address(page)
                with self.assertLogs("eaukcionai", "ERROR") as logs:
                    sp, items = items_of(markup, url, target)
                self.assertEqual(items, [])
                self.assertIn(url, logs.output[0])
                self.assertIn("address", logs.output[0].lower())
                self.assertIsNone(sp.crawler.stats.get_value("nt/details_skipped"))

    def test_an_object_in_another_district_is_still_a_quiet_counted_skip(self) -> None:
        markup = running(read_fixture(HOUSE)).replace(
            "Kretingos r. sav. Abakų k.", "Klaipėdos r. sav. Abakų k."
        )
        with self.assertNoLogs("eaukcionai", "ERROR"):
            sp, items = items_of(markup, HOUSE_URL, "house")
        self.assertEqual(items, [])
        self.assertEqual(sp.crawler.stats.get_value("nt/details_skipped"), 1)

    def test_a_lot_with_another_object_that_has_an_address_is_read_and_the_error_logged(
        self,
    ) -> None:
        # the second object loses its address row, the first keeps it
        markup = with_second_land(read_fixture(PLOT_SHARE), share="1/3", sold="34")
        cut = markup.rindex('<div class="product_desc">')
        markup = markup[:cut] + self.without_address(markup[cut:])
        with self.assertLogs("eaukcionai", "ERROR") as logs:
            _, items = items_of(markup, PLOT_SHARE_URL, "plot")
        self.assertEqual(len(items), 1)
        self.assertIn(PLOT_SHARE_URL, logs.output[0])


class KindTest(unittest.TestCase):
    """What the lot's own objects say decides the scan; a name or a type never shown is an
    error, never a guess."""

    def test_the_building_and_land_lot_of_an_administrative_building_is_no_house(self) -> None:
        markup = running(read_fixture(BUILDING_AND_LAND))
        for target in ("house", "plot"):
            with self.subTest(target=target), self.assertNoLogs("eaukcionai", "WARNING"):
                sp, items = items_of(markup, BUILDING_URL, target)
                self.assertEqual(items, [])
                self.assertEqual(sp.crawler.stats.get_value("nt/details_skipped"), 1)

    def test_both_spellings_of_a_residential_house_are_houses(self) -> None:
        # "Gyvenamasis namas" is on the ad page; "Gyvenamas namas" is on one list card.
        for name in ("Gyvenamasis namas", "Gyvenamas namas"):
            with self.subTest(name=name):
                markup = with_object(running(read_fixture(HOUSE)), name=name)
                self.assertEqual(one(markup, HOUSE_URL, "house")["property_type"], "house")

    def test_known_non_house_buildings_are_skipped_without_a_word(self) -> None:
        for name in ("Administracinis pastatas", "Cechas", "Atliekų saugykla"):
            with self.subTest(name=name), self.assertNoLogs("eaukcionai", "WARNING"):
                markup = with_object(running(read_fixture(HOUSE)), name=name)
                for target in ("house", "plot"):
                    sp, items = items_of(markup, HOUSE_URL, target)
                    self.assertEqual(items, [])
                    self.assertEqual(sp.crawler.stats.get_value("nt/details_skipped"), 1)

    def test_premises_and_flats_are_skipped_without_a_word(self) -> None:
        markup = with_object(
            running(read_fixture(HOUSE)), name="Butas 3 kamb.", subtype="Patalpos/Butai"
        )
        for target in ("house", "plot"):
            with self.subTest(target=target), self.assertNoLogs("eaukcionai", "WARNING"):
                sp, items = items_of(markup, HOUSE_URL, target)
                self.assertEqual(items, [])
                self.assertEqual(sp.crawler.stats.get_value("nt/details_skipped"), 1)

    def test_a_building_name_never_shown_is_an_error_not_a_guess(self) -> None:
        markup = with_object(running(read_fixture(HOUSE)), name="Sodo namelis")
        for target in ("house", "plot"):
            with self.subTest(target=target):
                with self.assertLogs("eaukcionai", "ERROR") as logs:
                    _, items = items_of(markup, HOUSE_URL, target)
                self.assertEqual(items, [])
                self.assertIn("Sodo namelis", logs.output[0])
                self.assertIn(HOUSE_URL, logs.output[0])

    def test_a_subtype_never_shown_is_an_error_too(self) -> None:
        markup = with_object(running(read_fixture(HOUSE)), subtype="Transporto priemonės")
        for target in ("house", "plot"):
            with self.subTest(target=target):
                with self.assertLogs("eaukcionai", "ERROR") as logs:
                    _, items = items_of(markup, HOUSE_URL, target)
                self.assertEqual(items, [])
                self.assertIn("Transporto priemonės", logs.output[0])

    def test_a_page_with_no_object_is_an_error(self) -> None:
        markup = re.sub(
            r'<div class="product_desc">.*?(?=\n<script>)',
            "",
            running(read_fixture(HOUSE)),
            flags=re.S,
        )
        with self.assertLogs("eaukcionai", "ERROR"):
            _, items = items_of(markup, HOUSE_URL, "house")
        self.assertEqual(items, [])

    def test_a_lot_in_another_district_is_skipped_without_a_word(self) -> None:
        markup = running(read_fixture(HOUSE)).replace(
            "Kretingos r. sav. Abakų k.", "Klaipėdos r. sav. Abakų k."
        )
        with self.assertNoLogs("eaukcionai", "WARNING"):
            sp, items = items_of(markup, HOUSE_URL, "house")
        self.assertEqual(items, [])
        self.assertEqual(sp.crawler.stats.get_value("nt/details_skipped"), 1)


class StateTest(unittest.TestCase):
    """Only announced and running auctions: the list filter says so, and a page that shows
    another state is not read as a lot either."""

    def test_a_finished_lot_is_not_read(self) -> None:
        for label in ("Įvykusios", "Įvykęs"):
            with self.subTest(label=label), self.assertNoLogs("eaukcionai", "WARNING"):
                markup = read_fixture(HOUSE).replace(">Įvykusios<", f">{label}<")
                sp, items = items_of(markup, HOUSE_URL, "house")
                self.assertEqual(items, [])
                self.assertEqual(sp.crawler.stats.get_value("nt/details_skipped"), 1)

    def test_the_saved_running_lot_is_read(self) -> None:
        self.assertIn(">Vykstančios<", read_fixture(PLOT_SHARE))
        self.assertEqual(len(items_of(read_fixture(PLOT_SHARE), PLOT_SHARE_URL, "plot")[1]), 1)

    def test_an_announced_lot_is_read(self) -> None:
        # The site's state words: "Paskelbtos" for varžytynės, "Paskelbtas" for an aukcionas
        # (by the pattern of "Įvykusios" / "Įvykęs"); no announced lot was on the site, so
        # these two are expected, not seen.
        for label in ("Paskelbtos", "Paskelbtas"):
            with self.subTest(label=label):
                markup = read_fixture(PLOT_SHARE).replace(">Vykstančios<", f">{label}<")
                self.assertEqual(len(items_of(markup, PLOT_SHARE_URL, "plot")[1]), 1)

    def test_a_state_never_shown_is_an_error_not_a_guess(self) -> None:
        markup = read_fixture(PLOT_SHARE).replace(">Vykstančios<", ">Sustabdytos<")
        with self.assertLogs("eaukcionai", "ERROR") as logs:
            _, items = items_of(markup, PLOT_SHARE_URL, "plot")
        self.assertEqual(items, [])
        self.assertIn("Sustabdytos", logs.output[0])

    def test_a_page_with_no_state_is_an_error(self) -> None:
        markup = re.sub(
            r'<span class="label label-primary">[^<]*</span>', "", read_fixture(PLOT_SHARE)
        )
        with self.assertLogs("eaukcionai", "ERROR"):
            _, items = items_of(markup, PLOT_SHARE_URL, "plot")
        self.assertEqual(items, [])

    def test_page_without_a_lot_yields_nothing(self) -> None:
        for target in ("house", "plot"):
            response = make_response(PLOT_SHARE_URL, "<html><body>403</body></html>")
            self.assertEqual(list(spider(target).parse_detail(response)), [])


class PrivacyTest(unittest.TestCase):
    FIXTURES = (PLOT_SHARE, HOUSE, BUILDING_AND_LAND, KITI_PLOT)

    def test_the_fixtures_carry_the_redacted_contacts_so_the_test_has_teeth(self) -> None:
        for fixture in self.FIXTURES:
            markup = read_fixture(fixture)
            with self.subTest(fixture=fixture):
                self.assertIn("Agentas Pavardenis", markup)
                self.assertIn("+370 600 00000", markup)
                self.assertIn("agent@example.invalid", markup)

    def test_no_contact_data_reaches_an_item(self) -> None:
        for item in (plot_share(), house(), kiti_plot(), house_and_land()):
            blob = dumped(item)
            for value in PLACEHOLDERS:
                self.assertNotIn(value, blob)
            self.assertNotRegex(blob, r"\+\s?370|@|tel\.|mob\.|Antstolis|Savinink")
            self.assertNotIn("example.invalid", blob)

    def test_no_owner_or_executor_is_stored_for_either_scan(self) -> None:
        # The owner row and the executor's box exist on every page and are never read.
        for item in (plot_share(), house()):
            self.assertNotIn("Pavardenis", dumped(item))

    # Made-up lines of the kind a bailiff may write into a description: the debtor, the owner
    # or a creditor by name, and a personal code.
    DEBTOR_LINES = (
        "Skolininkas Vardenis Pavardenis valdo sklypą nuosavybės teise.",
        "Sklypo savininkas: Vardenis Pavardenis.",
        "Išieškotojas: UAB Pavyzdys.",
        "Asmens kodas a.k. 30001010000.",
        "Gyventojas (a. k. 40001010000) gyvena kitur.",
        "Kodas 50001010000 nurodytas byloje.",
        "SKOLININKO turtas parduodamas varžytynėse.",
    )

    def test_a_line_that_names_the_debtor_is_dropped_so_it_never_reaches_the_database(self) -> None:
        # The auction source's own privacy rule: a bailiff's description may name the debtor or
        # carry a personal code, which `clean_lines` (contacts only) does not cut.
        extra = "\n".join(self.DEBTOR_LINES)
        markup = read_fixture(PLOT_SHARE).replace(
            "Daikto pagrindinė naudojimo paskirtis: žemės ūkio.",
            extra + "\nDaikto pagrindinė naudojimo paskirtis: žemės ūkio.",
        )
        self.assertIn("Skolininkas Vardenis", markup)
        text = one(markup, PLOT_SHARE_URL, "plot")["description"]
        for fragment in ("Vardenis", "Pavyzdys", "30001010000", "40001010000", "50001010000"):
            self.assertNotIn(fragment, text)
        self.assertNotRegex(text.lower(), r"skolinink|savinink|išieškotoj|a\.\s?k\.")
        # the lines around them stay
        self.assertIn("Daikto pagrindinė naudojimo paskirtis: žemės ūkio.", text)
        self.assertIn("Kelio servitutas", text)

    def test_the_lots_own_text_is_filtered_the_same_way(self) -> None:
        markup = read_fixture(KITI_PLOT).replace(
            "1. Aukcione parduodamas",
            "Skolininkas Vardenis Pavardenis.\n1. Aukcione parduodamas",
        )
        self.assertIn("Skolininkas Vardenis", markup)
        text = one(running(markup), KITI_URL, "plot")["description"]
        self.assertNotIn("Vardenis", text)
        self.assertIn("valstybinės žemės sklypas", text)

    def test_ordinary_numbers_and_words_stay(self) -> None:
        # A cadastral number, a 10-digit and a 12-digit number and "ha." / "kv. m" are no codes.
        keep = "Plotas 1.0200 ha., kadastro 0000/0000:000, Nr. 1234567890 ir 123456789012, kv. m."
        markup = read_fixture(PLOT_SHARE).replace(
            "Daikto pagrindinė naudojimo paskirtis: žemės ūkio.", keep
        )
        self.assertIn(keep, one(markup, PLOT_SHARE_URL, "plot")["description"])

    def test_the_organiser_is_kept_as_a_kind_never_a_name(self) -> None:
        kinds = {
            i["raw_data"]["auction"]["organiser_kind"]
            for i in (plot_share(), house(), kiti_plot(), house_and_land())
        }
        self.assertEqual(kinds, {"Antstolių varžytynės", "Kiti aukcionai", "Turto banko aukcionai"})


if __name__ == "__main__":
    unittest.main()
