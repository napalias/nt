"""Du procentai spider against saved pages (no network).

    bash scripts/wt.sh scrapers python -m unittest discover -s tests -p "test_spider_duprocentai.py"

The fixtures are real pages, trimmed and redacted (tests/fixtures/README.md).
"""

import re
import unittest

from apps.listings.sources import get_source
from parsel import Selector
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

from realestate_spiders.spiders.listings import duprocentai as dup
from realestate_spiders.spiders.listings.base import ListingSpider
from realestate_spiders.spiders.listings.duprocentai import DuprocentaiSpider

# One list for both scans: the site's own district filter ("Savivaldybė" = Kretingos r. sav.),
# with no object-type filter, so a plot is in it too.
DISTRICT_URL = "https://duprocentai.lt/skelbimai/?state=kretingos-raj"
ADS = "https://duprocentai.lt/skelbimas/"
SODYBA_URL = ADS + "parduodama-autentiska-pajurio-stiliaus-sodyba-su-1-ha-namu-valdos-sklypu/"
PLOT_URL = ADS + "parduodamas-zemes-ukio-sklypas-kelmes-r-sav-bumbuliuku-k/"
BUILDING_FIELDS = ("area_sqm", "rooms", "year_built", "total_floors", "building_type")
SODYBA_TYPES = (
    "property-type-geoterminis-sildymas property-type-namai-pardavimui property-type-sodyba"
)


def spider(target=None, **kwargs) -> DuprocentaiSpider:
    return make_spider(DuprocentaiSpider, **({"target": target} if target else {}), **kwargs)


def parse_index(sp, fixture="duprocentai_index_kretingos_r.html", page=1, markup=None):
    markup = markup if markup is not None else read_fixture(fixture)
    response = make_response(DISTRICT_URL, markup, index_url=DISTRICT_URL, page=page)
    return list(sp.parse_index(response))


def without_pager(markup: str) -> str:
    return re.sub(r'<div class="paging-navigation.*?</div>\s*</div>', "", markup, flags=re.S)


def with_count(markup: str, count: int) -> str:
    return re.sub(r"<sub>\(\d+\)</sub>", f"<sub>({count})</sub>", markup)


def detail_item(fixture: str, url: str, target: str, markup: str | None = None):
    markup = markup if markup is not None else read_fixture(fixture)
    items = list(spider(target).parse_detail(make_response(url, markup)))
    assert len(items) == 1, items
    return items[0]


def cf_decode(hex_value: str) -> str:
    """Cloudflare's e-mail protection: the first byte is the key, each byte after it is a
    character XOR the key."""
    key = int(hex_value[:2], 16)
    return "".join(chr(int(hex_value[i : i + 2], 16) ^ key) for i in range(2, len(hex_value), 2))


def sodyba():
    return detail_item("duprocentai_detail_sodyba.html", SODYBA_URL, "house")


def plot():
    return detail_item("duprocentai_detail_plot.html", PLOT_URL, "plot")


class DocstringTest(unittest.TestCase):
    def test_the_docstring_names_the_pager_path_the_code_and_the_pages_use(self) -> None:
        self.assertIn("/skelbimai/page/N/", dup.__doc__)
        self.assertNotIn("/skelbimas/page/", dup.__doc__)
        # The same path the code builds (the list URL is /skelbimai/, an ad's is /skelbimas/).
        sp = spider("house")
        self.assertIn("/skelbimai/page/2/", sp.page_url(DISTRICT_URL, 2))


class StartTest(unittest.TestCase):
    def test_uses_the_shared_base(self) -> None:
        self.assertTrue(issubclass(DuprocentaiSpider, ListingSpider))

    def test_both_scans_walk_the_one_district_list(self) -> None:
        # One walk that ends by itself for each scan, so removed ads can be told. A walk per
        # object type would end "empty" for every type the district has no ad of, for ever.
        source = get_source("duprocentai")
        for target in ("house", "plot"):
            with self.subTest(target=target):
                sp = spider(target)
                self.assertEqual(sp.target, target)
                self.assertEqual([r.url for r in collect_start(sp)], [DISTRICT_URL])
                self.assertEqual(source.target(target).start_urls, (DISTRICT_URL,))
        self.assertEqual(spider().target, "house")
        self.assertEqual(spider().region, "kretinga")
        self.assertEqual(spider(max_pages="1").max_pages, 1)

    def test_every_start_url_is_the_kretinga_filter_only(self) -> None:
        # The ad pages name no district in words; the spider adds the scan area's, so every
        # list must be the district filter. No `type`: it would hide the other kind.
        for url in get_source("duprocentai").start_urls:
            with self.subTest(url=url):
                self.assertIn("state=kretingos-raj", url)
                self.assertNotIn("type=", url)

    def test_pages_are_a_path_segment_and_the_filter_stays_in_the_query(self) -> None:
        # The pager's own links: /skelbimai/page/2/?type=sklypas (read on 2026-12-05).
        sp = spider()
        self.assertEqual(sp.page_url(DISTRICT_URL, 1), DISTRICT_URL)
        self.assertEqual(
            sp.page_url(DISTRICT_URL, 2),
            "https://duprocentai.lt/skelbimai/page/2/?state=kretingos-raj",
        )

    def test_no_browser_is_started(self) -> None:
        handlers = DuprocentaiSpider.custom_settings["DOWNLOAD_HANDLERS"]
        for scheme in ("http", "https"):
            self.assertNotIn("playwright", handlers[scheme].lower())

    def test_polite_settings(self) -> None:
        self.assertGreaterEqual(DuprocentaiSpider.custom_settings["DOWNLOAD_DELAY"], 3)
        self.assertEqual(DuprocentaiSpider.custom_settings["CONCURRENT_REQUESTS_PER_DOMAIN"], 1)


class IndexTest(unittest.TestCase):
    def test_the_one_card_of_the_district_gets_one_detail_request(self) -> None:
        sp = spider("house")
        details, pages = split_requests(sp, parse_index(sp))
        self.assertEqual([r.url for r in details], [SODYBA_URL])
        self.assertEqual(pages, [])
        self.assertEqual(sp.crawler.stats.get_value("nt/links_seen"), 1)

    def test_one_card_and_no_pager_ends_the_walk_on_the_pages_own_count(self) -> None:
        # The page says "NT skelbimai (1)" and draws no pager: the count is the evidence.
        markup = read_fixture("duprocentai_index_kretingos_r.html")
        self.assertIn("<sub>(1)</sub>", markup)
        self.assertNotIn("paging-navigation", markup)
        for target in ("house", "plot"):
            with self.subTest(target=target):
                sp = spider(target)
                parse_index(sp)
                self.assertEqual(walk_ends(sp), {"ended": 1})

    def test_a_count_that_is_not_reached_is_not_the_end(self) -> None:
        # The same card, but the page says 22 ads and has no pager (a redesign): go on.
        sp = spider()
        markup = with_count(read_fixture("duprocentai_index_kretingos_r.html"), 22)
        _, pages = split_requests(sp, parse_index(sp, markup=markup))
        self.assertEqual([r.meta["page"] for r in pages], [2])
        self.assertEqual(walk_ends(sp), {})

    def test_a_page_without_a_count_or_pager_says_nothing(self) -> None:
        sp = spider()
        markup = re.sub(
            r"\s*<sub>\(\d+\)</sub>", "", read_fixture("duprocentai_index_kretingos_r.html")
        )
        _, pages = split_requests(sp, parse_index(sp, markup=markup))
        self.assertEqual([r.meta["page"] for r in pages], [2])
        self.assertEqual(walk_ends(sp), {})

    def test_the_count_is_compared_with_the_links_of_the_whole_walk(self) -> None:
        # Page 1 of 49 (3 cards saved) is not the end by count; with the pager dropped the
        # walk goes on.
        sp = spider()
        _, pages = split_requests(
            sp, parse_index(sp, markup=without_pager(read_fixture("duprocentai_index_pager.html")))
        )
        self.assertEqual([r.meta["page"] for r in pages], [2])
        self.assertEqual(walk_ends(sp), {})

    def test_a_list_with_no_cards_ends_cleanly(self) -> None:
        for markup in (
            "<html><body>nothing</body></html>",
            '<html><body><div class="ere-archive-property"></div></body></html>',
        ):
            sp = spider("plot")
            self.assertEqual(parse_index(sp, markup=markup), [])
            # No cards on the first page is never the site's word that the list ended.
            self.assertEqual(walk_ends(sp), {"empty": 1})
            self.assertIsNone(sp.crawler.stats.get_value("nt/walks_none_listed"))

    def test_the_saved_empty_search_says_it_lists_none(self) -> None:
        # "(0)" and "nerastas nei vienas skelbimas": the Kretinga town search of 2026-12-05.
        sp = spider("house")
        self.assertEqual(parse_index(sp, "duprocentai_index_empty.html"), [])
        self.assertEqual(walk_ends(sp), {"empty": 1})
        self.assertEqual(sp.crawler.stats.get_value("nt/walks_none_listed"), 1)

    def test_a_list_with_ads_does_not_say_none(self) -> None:
        markup = read_fixture("duprocentai_index_kretingos_r.html")
        self.assertFalse(spider().site_says_none(make_response(DISTRICT_URL, markup)))

    def test_a_page_that_is_not_the_empty_search_says_nothing(self) -> None:
        empty = read_fixture("duprocentai_index_empty.html")
        for markup in (
            "<html><body>nothing</body></html>",
            # the notice alone, without the count
            re.sub(r"<sub>\(0\)</sub>", "", empty),
            # a count that is not zero over the notice
            with_count(empty, 3),
            # the count alone
            re.sub(r'<div class="item-not-found">.*?</div>', "", empty, flags=re.S),
            # a different notice
            empty.replace("nerastas nei vienas skelbimas", "įvyko klaida"),
        ):
            sp = spider("plot")
            self.assertEqual(parse_index(sp, markup=markup), [])
            self.assertIsNone(sp.crawler.stats.get_value("nt/walks_none_listed"))

    def test_page_one_of_a_paged_list_asks_for_page_two(self) -> None:
        sp = spider()
        details, pages = split_requests(sp, parse_index(sp, "duprocentai_index_pager.html"))
        self.assertEqual(len(details), 3)
        self.assertEqual(
            [r.url for r in pages],
            ["https://duprocentai.lt/skelbimai/page/2/?state=kretingos-raj"],
        )
        self.assertEqual(pages[0].meta["page"], 2)
        self.assertEqual(walk_ends(sp), {})

    def test_the_last_page_is_the_current_one_with_no_next_and_no_later_number(self) -> None:
        sp = spider()
        details, pages = split_requests(sp, parse_index(sp, "duprocentai_index_last.html", page=3))
        self.assertEqual(len(details), 2)
        self.assertEqual(pages, [])
        self.assertEqual(walk_ends(sp), {"ended": 1})

    def test_the_current_page_must_be_the_page_asked_for(self) -> None:
        sp = spider()
        parse_index(sp, "duprocentai_index_last.html", page=2)
        self.assertNotIn("ended", walk_ends(sp))

    def test_a_next_link_means_it_is_not_the_last(self) -> None:
        sp = spider()
        markup = read_fixture("duprocentai_index_last.html").replace(
            '<span aria-current="page" class="page-numbers current">3</span>',
            '<span aria-current="page" class="page-numbers current">3</span>'
            '<a class="next page-numbers" href="https://duprocentai.lt/skelbimai/page/4/">x</a>',
        )
        parse_index(sp, page=3, markup=markup)
        self.assertNotIn("ended", walk_ends(sp))

    def test_page_one_served_again_for_page_two_is_not_complete(self) -> None:
        sp = spider()
        parse_index(sp, "duprocentai_index_pager.html")
        parse_index(sp, "duprocentai_index_pager.html", page=2)
        self.assertEqual(walk_ends(sp), {"failed": 1})

    def test_max_pages_stops_the_walk(self) -> None:
        sp = spider(max_pages="1")
        _, pages = split_requests(sp, parse_index(sp, "duprocentai_index_pager.html"))
        self.assertEqual(pages, [])
        self.assertEqual(walk_ends(sp), {"cut": 1})

    def test_only_the_results_block_gives_links(self) -> None:
        # Other ads on the page (a carousel, a footer) are not the district's list.
        markup = read_fixture("duprocentai_index_empty.html").replace(
            "</body>",
            '<div class="ere-item-wrap"><a href="https://duprocentai.lt/skelbimas/x/">x</a></div>'
            "</body>",
        )
        sp = spider()
        self.assertEqual(parse_index(sp, markup=markup), [])
        self.assertEqual(walk_ends(sp), {"empty": 1})


def with_types(slugs: str, markup: str | None = None) -> str:
    """The sodyba page with another set of `property-type-*` classes: the site's own kind
    terms, the ones its search form offers (read on 2026-12-05)."""
    markup = markup or read_fixture("duprocentai_detail_sodyba.html")
    assert SODYBA_TYPES in markup
    classes = " ".join(f"property-type-{slug}" for slug in slugs.split())
    return markup.replace(SODYBA_TYPES, classes)


def read_as(slugs: str, target: str):
    sp = spider(target)
    return sp, list(sp.parse_detail(make_response(SODYBA_URL, with_types(slugs))))


HOUSE_SLUGS = ("namai-pardavimui", "sodyba", "sodo-namas", "namo-dalis", "sublokuotas-namas")
OTHER_SLUGS = ("butas", "garazai-pardavimui", "sandeliavimo-patalpos")
RENT_SLUGS = (
    "butai-nuomai",
    "trumpalaike-nuoma",
    "garazai-nuomai",
    "namas-gyvenamasis",
    "patalpos-nuomai",
)


def form_options() -> dict[str, str]:
    """The search form's "Objekto tipas" options (saved 5 Dec 2026): slug -> label."""
    page = Selector(text=read_fixture("duprocentai_search_form_types.html"))
    return {
        option.attrib["value"]: option.css("::text").get().strip()
        for option in page.css('select[name="type"] option')
    }


class KindTest(unittest.TestCase):
    """Both scans walk every ad of the district; the ad page's own type terms say what it is."""

    def test_the_search_forms_option_list_settles_which_terms_are_rent(self) -> None:
        # The form's own label says it: "namas-gyvenamasis" is "Namai nuomai" (houses for rent),
        # next to "butai-nuomai", "garazai-nuomai", "patalpos-nuomai" and the short-let
        # "trumpalaike-nuoma". Every other option is for sale or says no kind of ad.
        options = form_options()
        self.assertEqual(options["namas-gyvenamasis"], "Namai nuomai")
        rent = {slug for slug, label in options.items() if "nuoma" in label.lower()}
        self.assertEqual(rent, set(RENT_SLUGS))
        self.assertEqual(rent, set(dup.RENT_TERMS))

    def test_every_option_of_the_form_is_a_known_term_or_the_one_left_unknown(self) -> None:
        known = {
            *dup.HOUSE_TERMS,
            *dup.PLOT_TERMS,
            *dup.OTHER_TERMS,
            *dup.RENT_TERMS,
            *dup.FEATURE_TERMS,
        }
        self.assertEqual(set(form_options()) - known, {"namo-projektas"})

    def test_the_house_scan_takes_the_house_terms(self) -> None:
        for slug in HOUSE_SLUGS:
            with self.subTest(slug=slug):
                _, items = read_as(slug, "house")
                self.assertEqual([i["property_type"] for i in items], ["house"])

    def test_a_feature_term_beside_a_kind_term_is_ignored(self) -> None:
        # The saved sodyba carries "Geoterminis šildymas" among its type terms.
        _, items = read_as("geoterminis-sildymas sodyba", "house")
        self.assertEqual([i["property_type"] for i in items], ["house"])

    def test_the_house_scan_skips_what_is_not_a_house_without_a_word(self) -> None:
        for slug in ("sklypas", *OTHER_SLUGS, *RENT_SLUGS):
            with self.subTest(slug=slug), self.assertNoLogs("duprocentai", "WARNING"):
                sp, items = read_as(slug, "house")
                self.assertEqual(items, [])
                self.assertEqual(sp.crawler.stats.get_value("nt/details_skipped"), 1)

    def test_the_plot_scan_takes_plots_only(self) -> None:
        _, items = read_as("sklypas", "plot")
        self.assertEqual([i["property_type"] for i in items], ["plot"])
        for slug in (*HOUSE_SLUGS, *OTHER_SLUGS, *RENT_SLUGS):
            with self.subTest(slug=slug), self.assertNoLogs("duprocentai", "WARNING"):
                sp, items = read_as(slug, "plot")
                self.assertEqual(items, [])
                self.assertEqual(sp.crawler.stats.get_value("nt/details_skipped"), 1)

    def test_a_term_the_spider_was_never_shown_is_an_error_not_a_guess(self) -> None:
        # An error makes the run partial on /scans, so the term gets added by a person.
        for slugs in ("namo-projektas", "sodyba poilsio-namelis", "geoterminis-sildymas"):
            for target in ("house", "plot"):
                with self.subTest(slugs=slugs, target=target):
                    with self.assertLogs("duprocentai", "ERROR") as logs:
                        _, items = read_as(slugs, target)
                    self.assertEqual(items, [])
                    self.assertIn(SODYBA_URL, logs.output[0])

    def test_terms_of_different_kinds_on_one_ad_are_an_error_too(self) -> None:
        # Seen on the site: one ad (32408) carries butas, sandeliavimo-patalpos and sklypas.
        for slugs in (
            "butas sandeliavimo-patalpos sklypas",
            "sodyba sklypas",
            "sodyba namas-gyvenamasis",
        ):
            for target in ("house", "plot"):
                with self.subTest(slugs=slugs, target=target):
                    with self.assertLogs("duprocentai", "ERROR") as logs:
                        _, items = read_as(slugs, target)
                    self.assertEqual(items, [])
                    self.assertIn("more than one kind", logs.output[0])

    def test_an_ad_page_that_names_no_kind_is_an_error_too(self) -> None:
        markup = read_fixture("duprocentai_detail_sodyba.html").replace(SODYBA_TYPES, "")
        for target in ("house", "plot"):
            with self.subTest(target=target):
                with self.assertLogs("duprocentai", "ERROR"):
                    items = list(spider(target).parse_detail(make_response(SODYBA_URL, markup)))
                self.assertEqual(items, [])

    def test_an_ad_page_that_names_another_district_is_skipped(self) -> None:
        # The list is filtered by district; a page that says otherwise is not stored.
        markup = read_fixture("duprocentai_detail_sodyba.html").replace(
            "property-state-kretingos-raj", "property-state-klaipedos-r-sav"
        )
        sp = spider("house")
        with self.assertLogs("duprocentai", "WARNING"):
            items = list(sp.parse_detail(make_response(SODYBA_URL, markup)))
        self.assertEqual(items, [])


class HouseTest(unittest.TestCase):
    def test_sodyba_fields(self) -> None:
        item = sodyba()
        self.assertEqual(item["source"], "duprocentai")
        self.assertEqual(item["source_id"], "32051")
        self.assertEqual(item["url"], SODYBA_URL)
        self.assertEqual(
            item["title"],
            "Parduodama autentiška pajūrio stiliaus sodyba su 1 ha namų valdos sklypu.",
        )
        self.assertEqual(item["property_type"], "house")
        self.assertEqual(item["listing_type"], "sale")
        self.assertEqual(item["price"], 468000)  # "468000 €"
        self.assertEqual(item["area_sqm"], 135)  # "Plotas: 135 m²"
        self.assertEqual(item["plot_area_ares"], 100)  # "Sklypo plotas: 100 a"
        self.assertEqual(item["rooms"], 4)
        self.assertEqual(item["year_built"], 2014)
        self.assertEqual(item["building_type"], "wooden")  # "Namo tipas: Medinis"
        self.assertIsNone(item.get("total_floors"))  # "Aukštų sk." has no value on this page

    def test_the_address_is_the_pages_own_map_search_and_the_district(self) -> None:
        item = sodyba()
        self.assertEqual(item["address"], "Ilgoji g. 5, Laukžemės k., Kretingos r. sav.")
        # "Laukžemės k." is the genitive: no town is passed, the pipeline reads the village's
        # own name from the address.
        self.assertEqual(item["city"], "")
        self.assertEqual(run_pipelines(spider("house"), sodyba())["city"], "Laukžemė")
        self.assertEqual(item["municipality"], "Kretingos r. sav.")

    def test_the_address_without_the_map_link_is_the_place_and_the_district(self) -> None:
        markup = re.sub(
            r'<a [^>]*href="https://maps\.google\.com/maps\?q=[^"]*"',
            '<a href="#"',
            read_fixture("duprocentai_detail_sodyba.html"),
        )
        item = detail_item("", SODYBA_URL, "house", markup)
        self.assertEqual(item["address"], "Laukžemės k., Kretingos r. sav.")

    def test_the_default_map_pin_is_not_a_location(self) -> None:
        # The page's map embed is "-33.86857935037785,151.193244...": Sydney, the plugin's
        # default for an ad with no pin. lt_point turns it down.
        item = sodyba()
        self.assertIsNone(item.get("latitude"))
        self.assertIsNone(item.get("longitude"))

    def test_a_pin_inside_lithuania_is_taken(self) -> None:
        # Not seen on a real page (every saved page has the Sydney default): the same embed
        # with a point in Kretinga district.
        markup = read_fixture("duprocentai_detail_sodyba.html").replace(
            "-33.86857935037785%2C151.19324499999996", "55.88%2C21.25"
        )
        item = detail_item("", SODYBA_URL, "house", markup)
        self.assertEqual((item["latitude"], item["longitude"]), (55.88, 21.25))

    def test_photos_are_the_ads_own_unique_absolute_urls(self) -> None:
        photos = sodyba()["photo_urls"]
        self.assertGreater(len(photos), 3)
        self.assertEqual(len(photos), len(set(photos)))
        self.assertTrue(
            all(u.startswith("https://duprocentai.lt/wp-content/uploads/") for u in photos)
        )
        # The thumbnail strip is the same pictures: no `-150x150` or similar sizes.
        self.assertFalse(any(re.search(r"-\d+x\d+\.", u) for u in photos))

    def test_description_is_the_listings_own_text(self) -> None:
        text = sodyba()["description"]
        self.assertTrue(text.startswith("Išskirtinė pajūrio stiliaus sodyba su 1 ha namų valdos"))
        self.assertIn("Parduodama autentiška pajūrio stiliaus sodyba su net 1 ha", text)
        self.assertIn("-40 arų įžuvintas tvenkinys;", text)
        self.assertIn("\n", text)  # the <br> breaks are line breaks

    def test_the_agencys_standing_text_is_not_the_description(self) -> None:
        for item in (sodyba(), plot()):
            text = item["description"].lower()
            for phrase in ("du procentai", "duprocentai", "konsultacijas visais"):
                self.assertNotIn(phrase, text)

    def test_the_brokers_signature_is_not_the_description(self) -> None:
        text = sodyba()["description"]
        for phrase in ("Pareigos", "Pavyzdžio g. 1", "Miestas", "Mob.", "protected"):
            self.assertNotIn(phrase, text)

    def test_the_fixtures_carry_the_live_cloudflare_shape_for_the_placeholder(self) -> None:
        # What the live site serves (read from raw downloads, 5 Dec 2026): a link to
        # /cdn-cgi/l/email-protection, the address as hex in data-cfemail. Only the hex differs
        # from the site's: it encodes the placeholder. (The span-in-a-link shape the site also
        # serves, in a card's heading, lies outside the saved slice: the shapes test builds it.)
        for fixture in ("duprocentai_detail_sodyba.html", "duprocentai_detail_plot.html"):
            markup = read_fixture(fixture)
            self.assertIn('class="__cf_email__" data-cfemail="', markup)
            self.assertIn("/cdn-cgi/l/email-protection#", markup)
            self.assertNotIn("mailto:", markup)
            hexes = re.findall(r'data-cfemail="([0-9a-f]+)"', markup)
            self.assertTrue(hexes)
            for hex_value in hexes:
                self.assertEqual(cf_decode(hex_value), "agent@example.invalid")

    def test_no_line_of_the_signature_paragraph_reaches_the_description(self) -> None:
        # The paragraph is the live shape (name, job title, office address, phone, protected
        # address); the job title and the office address in it are made-up text.
        for fixture, url, target in (
            ("duprocentai_detail_sodyba.html", SODYBA_URL, "house"),
            ("duprocentai_detail_plot.html", PLOT_URL, "plot"),
        ):
            self.assertIn("Pavyzdžio g. 1, Miestas<br />", read_fixture(fixture))
            text = detail_item(fixture, url, target)["description"]
            for phrase in ("Agentas", "Pavardenis", "Pareigos", "Pavyzdžio", "Miestas", "El.p."):
                self.assertNotIn(phrase, text)

    def test_every_cloudflare_shape_drops_the_signature_paragraph(self) -> None:
        # Only the signature paragraph's address link is changed, to each shape Cloudflare
        # writes (and a tel: link); its phone line is taken out, so nothing but the link can
        # tell the paragraph apart from the text.
        markup = read_fixture("duprocentai_detail_sodyba.html")
        anchor = re.search(
            r'<a href="/cdn-cgi/l/email-protection" class="__cf_email__".*?</a>', markup
        )
        assert anchor, "the signature paragraph's Cloudflare link is in the fixture"
        hex_value = re.search(r'data-cfemail="([0-9a-f]+)"', anchor.group(0)).group(1)
        shown = "[email&#160;protected]"
        shapes = {
            "link with the hex in its href": (
                f'<a href="/cdn-cgi/l/email-protection#{hex_value}">{shown}</a>'
            ),
            "span with data-cfemail only": f'<span data-cfemail="{hex_value}">{shown}</span>',
            "link around the class span": (
                f'<a href="/cdn-cgi/l/email-protection#{hex_value}">'
                f'<span class="__cf_email__" data-cfemail="{hex_value}">{shown}</span></a>'
            ),
            "class span only": f'<span class="__cf_email__">{shown}</span>',
            "tel link": '<a href="tel:+37060000000">call</a>',
        }
        for name, replacement in shapes.items():
            with self.subTest(shape=name):
                edited = markup.replace(anchor.group(0), replacement).replace(
                    "Mob. +370 600 00000<br />\n", ""
                )
                text = detail_item("", SODYBA_URL, "house", edited)["description"]
                for phrase in ("Agentas", "Pareigos", "Pavyzdžio", "protected"):
                    self.assertNotIn(phrase, text)
                self.assertIn("-3 miegamieji;", text)  # the rest of the text stays

    def test_a_signature_with_no_link_is_cut_by_the_signature_filter(self) -> None:
        # The same signature block with its e-mail link gone: name, job title and "Mob." line.
        markup = read_fixture("duprocentai_detail_sodyba.html")
        anchor = re.search(
            r'<a href="/cdn-cgi/l/email-protection" class="__cf_email__".*?</a>', markup
        )
        assert anchor
        edited = markup.replace(anchor.group(0), "", 1)
        text = detail_item("", SODYBA_URL, "house", edited)["description"]
        for value in PLACEHOLDERS:
            self.assertNotIn(value, text)
        self.assertNotIn("Mob.", text)

    def test_bare_list_items_in_the_text_are_read_in_document_order(self) -> None:
        # HAND-EDITED page: the saved ads keep their text in <p> only, so a bare <ul> is put
        # into the sodyba's text, after its "NAMAS" paragraph, to prove list items are read.
        # An item that wraps a <p> is read once, through the <p>.
        markup = read_fixture("duprocentai_detail_sodyba.html")
        self.assertIn("<p>NAMAS</p>\n", markup)
        edited = markup.replace(
            "<p>NAMAS</p>\n",
            "<p>NAMAS</p>\n<ul><li>-rūsys po visu namu;</li><li>-nauja kanalizacija.</li>"
            "<li><p>-įvažiavimas iš asfalto.</p></li></ul>\n",
            1,
        )
        text = detail_item("", SODYBA_URL, "house", edited)["description"]
        for line in ("-rūsys po visu namu;", "-nauja kanalizacija.", "-įvažiavimas iš asfalto."):
            self.assertIn(line, text)
        self.assertEqual(text.count("-įvažiavimas iš asfalto."), 1)
        self.assertLess(text.index("NAMAS"), text.index("-rūsys po visu namu;"))
        self.assertLess(text.index("-nauja kanalizacija."), text.index("-statybos metai"))

    def test_no_contact_data_reaches_the_item(self) -> None:
        for fixture in ("duprocentai_detail_sodyba.html", "duprocentai_detail_plot.html"):
            # The fixtures really carry the redacted broker box, so this test has teeth.
            self.assertIn("Agentas Pavardenis", read_fixture(fixture))
            self.assertIn("data-cfemail=", read_fixture(fixture))
        self.assertIn("+370 600 00000", read_fixture("duprocentai_detail_sodyba.html"))
        for item in (sodyba(), plot()):
            blob = dumped(item)
            for value in PLACEHOLDERS:
                self.assertNotIn(value, blob)
            self.assertNotRegex(
                blob, r"\+370|@|tel[.:]|Tel\.Nr|mailto|cdn-cgi|cfemail|Pareigos|Pavyzdžio"
            )

    def test_raw_data_names_the_pages_district_and_terms_and_nothing_personal(self) -> None:
        raw = sodyba()["raw_data"]
        self.assertEqual(raw["state"], "kretingos-raj")
        self.assertEqual(raw["city_term"], "laukzemes-k")
        self.assertIn("sodyba", raw["kind_terms"])
        self.assertEqual(raw["facts"]["Statybos metai"], "2014")

    def test_the_item_passes_the_listing_pipelines(self) -> None:
        out = run_pipelines(spider("house"), sodyba())
        self.assertEqual(out["price"], 468000.0)
        self.assertEqual(out["currency"], "EUR")
        self.assertEqual(out["year_built"], 2014)
        self.assertEqual(out["property_type"], "house")

    def test_no_sold_or_reserved_mark_is_read(self) -> None:
        # No saved page of the site (3 list pages, 2 ad pages) shows a status badge.
        self.assertNotIn("_status_marks", sodyba())

    def test_a_plot_page_on_the_house_scan_is_skipped(self) -> None:
        sp = spider("house")
        markup = read_fixture("duprocentai_detail_plot.html")
        self.assertEqual(list(sp.parse_detail(make_response(PLOT_URL, markup))), [])

    def test_page_without_a_listing_yields_nothing(self) -> None:
        for target in ("house", "plot"):
            response = make_response(ADS + "1/", "<html><body>403</body></html>")
            self.assertEqual(list(spider(target).parse_detail(response)), [])
        # An index page is not an ad.
        index = read_fixture("duprocentai_index_kretingos_r.html")
        self.assertEqual(list(spider("house").parse_detail(make_response(ADS + "1/", index))), [])

    def test_a_price_in_words_is_passed_on_as_words(self) -> None:
        markup = read_fixture("duprocentai_detail_sodyba.html").replace(
            "468000 €", "Kaina sutartinė"
        )
        item = detail_item("", SODYBA_URL, "house", markup)
        self.assertEqual(item["price"], "Kaina sutartinė")


class NumbersTest(unittest.TestCase):
    """The site writes a full stop as its decimal mark: "14.34 a", "50.62 a" (read on 3 list
    pages, 2026-12-05)."""

    def test_a_plot_size_with_a_decimal_point(self) -> None:
        markup = read_fixture("duprocentai_detail_plot.html").replace("62 a", "14.34 a")
        self.assertEqual(detail_item("", PLOT_URL, "plot", markup)["plot_area_ares"], 14.34)

    def test_a_hectare_size_is_converted_to_ares(self) -> None:
        markup = read_fixture("duprocentai_detail_plot.html").replace("62 a", "1.2 ha")
        self.assertEqual(detail_item("", PLOT_URL, "plot", markup)["plot_area_ares"], 120)


class PlotTest(unittest.TestCase):
    def test_plot_fields(self) -> None:
        item = plot()
        self.assertEqual(item["property_type"], "plot")
        self.assertEqual(item["listing_type"], "sale")
        self.assertEqual(item["source_id"], "34002")
        self.assertEqual(item["url"], PLOT_URL)
        self.assertEqual(item["price"], 2670)
        self.assertEqual(item["plot_area_ares"], 62)
        self.assertEqual(item["raw_data"]["land_purpose"], "Žemės ūkio")
        self.assertEqual(item["raw_data"]["features"], ["Be pastatų", "Kraštinis sklypas"])
        self.assertEqual(item["raw_data"]["utilities"], [])
        self.assertGreaterEqual(len(item["photo_urls"]), 1)
        for field in BUILDING_FIELDS:
            self.assertIsNone(item.get(field), field)

    def test_plot_description(self) -> None:
        text = plot()["description"]
        self.assertIn("Parduodami 4 žemės ūkio sklypai", text)
        self.assertIn("SKLYPAI:", text)

    def test_a_plot_with_no_map_link_has_the_district_only(self) -> None:
        # Ad 34002 has no map link and no place on the page.
        item = plot()
        self.assertEqual(item["address"], "Kretingos r. sav.")
        self.assertEqual(item["city"], "")

    def test_the_plot_item_passes_the_listing_pipelines(self) -> None:
        out = run_pipelines(spider("plot"), plot())
        self.assertEqual(out["price"], 2670.0)
        self.assertEqual(out["currency"], "EUR")
        self.assertEqual(out["plot_area_ares"], 62.0)
        self.assertEqual(out["property_type"], "plot")
        text = dumped(out)
        for value in PLACEHOLDERS:
            self.assertNotIn(value, text)

    def test_a_house_page_on_the_plot_scan_is_skipped(self) -> None:
        sp = spider("plot")
        markup = read_fixture("duprocentai_detail_sodyba.html")
        self.assertEqual(list(sp.parse_detail(make_response(SODYBA_URL, markup))), [])


if __name__ == "__main__":
    unittest.main()
