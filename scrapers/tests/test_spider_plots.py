"""The land-plot target (T14) of the six plain-HTTP sources, against saved pages (no network).

    docker compose exec scraper_worker python -m unittest tests.test_spider_plots

Each source gets a plot index and a plot page saved on 2026-11-21, trimmed and redacted like the
house fixtures (tests/fixtures/README.md). The house tests of each spider stay as they were: the
house target is the default, so a bare `scrapy crawl <name>` is still the house scan.
"""

import unittest

from scrapy.http import Request, TextResponse
from spider_helpers import (
    PLACEHOLDERS,
    collect_start,
    dumped,
    make_response,
    make_spider,
    read_fixture,
    run_pipelines,
    split_requests,
)

from realestate_spiders.spiders.listings import plots
from realestate_spiders.spiders.listings.alginosnt import AlginosntSpider
from realestate_spiders.spiders.listings.capital import CapitalSpider
from realestate_spiders.spiders.listings.domoplius import DomopliusSpider
from realestate_spiders.spiders.listings.fields import plot_ares
from realestate_spiders.spiders.listings.meguvosbustas import MeguvosbustasSpider
from realestate_spiders.spiders.listings.pamario_nt import PamarioNtSpider
from realestate_spiders.spiders.listings.realu import RealuSpider

# Fields a plot item never carries: it has no building.
BUILDING_FIELDS = (
    "area_sqm",
    "rooms",
    "year_built",
    "total_floors",
    "floor",
    "building_type",
    "heating_type",
    "energy_class",
)
# The domoplius fixtures' own placeholders (tests/fixtures/README.md).
DOMOPLIUS_PLACEHOLDERS = ("REDACTED", "+370 600 00000", "redacted@example.invalid")


class PlotItemChecks(unittest.TestCase):
    """What every plot item must be, whatever the source."""

    def assert_plot_item(self, item) -> None:
        self.assertEqual(item["property_type"], "plot")
        self.assertEqual(item["listing_type"], "sale")
        for field in BUILDING_FIELDS:
            self.assertIsNone(item.get(field), field)
        self.assertTrue(item["source_id"])
        self.assertTrue(item["title"])
        self.assertTrue(item["address"])
        self.assertIsInstance(item["plot_area_ares"], float)
        self.assertTrue(item["photo_urls"])

    def assert_passes_pipelines(self, spider, item, placeholders=PLACEHOLDERS) -> None:
        out = run_pipelines(spider, item)  # Scrub, Validate (address etc. present), Normalize
        text = dumped(out)
        for value in placeholders:
            self.assertNotIn(value, text)
        self.assertEqual(out["currency"], "EUR")


def one_item(spider, url: str, markup: str):
    items = list(spider.parse_detail(make_response(url, markup)))
    assert len(items) == 1, items
    return items[0]


# --- domoplius ---------------------------------------------------------------------------
DOMOPLIUS_INDEX = "https://domoplius.lt/skelbimai/sklypai/kretinga"
DOMOPLIUS_PLOT = (
    "https://domoplius.lt/skelbimai/parduodamas-sklypas-kretingos-r-sav-kretingoje-sodziaus-g-"
    "8813536.html"
)


class DomopliusPlotTest(PlotItemChecks):
    def spider(self, **kwargs) -> DomopliusSpider:
        return make_spider(DomopliusSpider, target="plot", **kwargs)

    def item(self, markup=None):
        markup = markup or read_fixture("domoplius_detail_plot.html")
        return one_item(self.spider(), DOMOPLIUS_PLOT, markup)

    def test_starts_at_the_plots_list(self) -> None:
        sp = self.spider()
        self.assertEqual(sp.target, "plot")
        self.assertEqual([r.url for r in collect_start(sp)], [DOMOPLIUS_INDEX])
        self.assertEqual(sp.max_pages, 10)

    def test_index_follows_every_plot_and_asks_for_page_two(self) -> None:
        sp = self.spider()
        markup = read_fixture("domoplius_index_plots_kretinga_p1.html")
        response = make_response(DOMOPLIUS_INDEX, markup, index_url=DOMOPLIUS_INDEX, page=1)
        details, pages = split_requests(sp, list(sp.parse_index(response)))
        self.assertEqual(len(details), 20)  # 23 plots, 20 a page
        self.assertTrue(all("parduodamas-sklypas" in r.url for r in details))
        self.assertEqual([r.url for r in pages], [DOMOPLIUS_INDEX + "?page=2"])

    def test_plot_page_fields(self) -> None:
        item = self.item()
        self.assert_plot_item(item)
        self.assertEqual(item["source_id"], "8813536")
        self.assertEqual(item["title"], "Sklypas Kretingos r. sav., Kretingoje, Sodžiaus g.")
        self.assertEqual(item["price"], "7000.00")
        self.assertEqual(item["plot_area_ares"], 4.31)
        self.assertEqual(item["address"], "Kretingos r. sav., Kretingoje, Sodžiaus g.")
        self.assertEqual(item["city"], "Kretinga")
        self.assertEqual((item["latitude"], item["longitude"]), (55.8705077, 21.2480578))
        self.assertEqual(item["location_precision"], "street")
        self.assertEqual(len(item["photo_urls"]), 15)
        self.assertTrue(all("?" not in u for u in item["photo_urls"]))
        self.assertIn("4,31 aro", item["description"])
        raw = item["raw_data"]
        self.assertEqual(raw["land_purpose"], "Namų valda")
        # The page has the water/gas/sewer fields, all empty here: listed, none named.
        self.assertEqual(raw["features"], [])
        self.assertEqual(raw["utilities"], [])
        self.assertEqual(raw["price_per_are"], 1624.13)
        self.assert_passes_pipelines(self.spider(), item, DOMOPLIUS_PLACEHOLDERS)

    def test_filled_utility_fields_are_kept_as_labels(self) -> None:
        markup = read_fixture("domoplius_detail_plot.html")
        filled = markup.replace(
            "&quot;waterSupply&quot;:null", "&quot;waterSupply&quot;:&quot;Miesto&quot;"
        ).replace("&quot;gas&quot;:null", "&quot;gas&quot;:true")
        filled = filled.replace(
            "&quot;features&quot;:[]",
            "&quot;features&quot;:[&quot;Elektra&quot;,&quot;Tvora&quot;]",
        )
        raw = self.item(filled)["raw_data"]
        self.assertEqual(raw["features"], ["Vanduo: Miesto", "Dujos", "Elektra", "Tvora"])
        self.assertEqual(raw["utilities"], ["Vanduo: Miesto", "Dujos", "Elektra"])

    def test_size_falls_back_to_hectares(self) -> None:
        markup = read_fixture("domoplius_detail_plot.html").replace(
            "&quot;landSizeA&quot;:4.31", "&quot;landSizeA&quot;:null"
        )
        self.assertEqual(self.item(markup)["plot_area_ares"], 4.0)

    def test_a_building_page_on_the_plot_scan_is_skipped(self) -> None:
        sp = self.spider()
        markup = read_fixture("domoplius_detail_plot.html").replace(
            "&quot;type&quot;:&quot;sites&quot;", "&quot;type&quot;:&quot;buildings&quot;"
        )
        self.assertEqual(list(sp.parse_detail(make_response(DOMOPLIUS_PLOT, markup))), [])
        self.assertEqual(sp.crawler.stats.get_value("nt/details_skipped"), 1)

    def test_a_bare_crawl_is_still_the_house_scan(self) -> None:
        self.assertEqual(make_spider(DomopliusSpider).target, "house")


# --- realu -------------------------------------------------------------------------------
REALU_SEARCH = "https://www.realu.lt/nekilnojamasis-turtas/pirkti/sklypas/kretingos-r-sav"
REALU_ENDPOINT = "https://www.realu.lt/index.php?route=product/category/getEstates"
REALU_JOKUBAVAS = (
    "https://www.realu.lt/parduodamas-sklypas-jokubavo-k-kretingos-r-sav-17-a-ploto-realu113612"
)
REALU_VYDMANTAI = (
    "https://www.realu.lt/parduodamas-12-01-a-namu-valdos-sklypas-vydmantuose-silo-g-4-realu227384"
)


def realu_estates(sp, page: int = 1):
    body = read_fixture("realu_estates_sites_p1.json")
    request = Request(REALU_ENDPOINT, meta={"index_url": REALU_SEARCH, "page": page})
    response = TextResponse(REALU_ENDPOINT, body=body.encode(), encoding="utf-8", request=request)
    return list(sp.parse_index(response))


class RealuPlotTest(PlotItemChecks):
    def spider(self) -> RealuSpider:
        sp = make_spider(RealuSpider, target="plot")
        search = make_response(
            REALU_SEARCH, read_fixture("realu_search_page_sites.html"), index_url=REALU_SEARCH
        )
        self.first_page = list(sp.parse_search_page(search))
        return sp

    def test_reads_the_plot_search_form_and_posts_estate_type_site(self) -> None:
        sp = self.spider()
        self.assertEqual([r.url for r in collect_start(sp)], [REALU_SEARCH])
        (request,) = self.first_page
        form = dict(pair.split("=", 1) for pair in request.body.decode().split("&"))
        self.assertEqual(form["estate_type"], "site")
        self.assertEqual(form["estate_type_slug"], "sklypas")
        self.assertEqual(form["mls_municipality_id"], "127")
        self.assertEqual(form["page"], "1")

    def test_the_house_form_is_not_crawled_on_the_plot_scan(self) -> None:
        sp = make_spider(RealuSpider, target="plot")
        house_form = make_response(
            REALU_SEARCH, read_fixture("realu_search_page.html"), index_url=REALU_SEARCH
        )
        self.assertEqual(list(sp.parse_search_page(house_form)), [])

    def test_index_follows_the_plot_cards_and_asks_for_page_two(self) -> None:
        sp = self.spider()
        details, pages = split_requests(sp, realu_estates(sp))
        self.assertEqual(len(details), 8)
        self.assertTrue(all("sklypas" in r.url for r in details))
        self.assertEqual([r.meta["page"] for r in pages], [2])

    def test_the_house_scan_skips_plot_cards(self) -> None:
        sp = make_spider(RealuSpider)  # house
        sp._forms[REALU_SEARCH] = {}
        details, _ = split_requests(sp, realu_estates(sp))
        self.assertEqual(details, [])
        self.assertEqual(sp.crawler.stats.get_value("nt/links_skipped"), 8)

    def test_plot_page_with_the_purpose_in_its_own_row(self) -> None:
        sp = self.spider()
        item = one_item(sp, REALU_VYDMANTAI, read_fixture("realu_detail_site_vydmantai.html"))
        self.assert_plot_item(item)
        self.assertEqual(item["source_id"], "227384")
        self.assertEqual(item["price"], "27500")
        self.assertEqual(item["plot_area_ares"], 12.01)
        # The heading names only the village: the searched district is added for the geocoder.
        self.assertEqual(item["address"], "Šilo g., Vydmantų k., Kretingos r. sav.")
        self.assertEqual((item["latitude"], item["longitude"]), (55.9003369, 21.1532762))
        self.assertEqual(item["location_precision"], "street")
        self.assertEqual(item["raw_data"]["land_purpose"], "Namų valda")
        self.assertNotIn("utilities", item["raw_data"])  # no structured field on realu
        self.assertIn("KOMUNIKACIJOS", item["description"])
        self.assertEqual(len(item["photo_urls"]), 5)
        self.assert_passes_pipelines(sp, item)

    def test_plot_page_whose_title_gives_the_address(self) -> None:
        sp = self.spider()
        item = one_item(sp, REALU_JOKUBAVAS, read_fixture("realu_detail_site_jokubavas.html"))
        self.assert_plot_item(item)
        self.assertEqual(
            item["title"], "Parduodamas sklypas Jokūbavo k., Kretingos r. sav., 17 a ploto"
        )
        self.assertEqual(item["address"], "Jokūbavo k., Kretingos r. sav.")
        self.assertEqual(item["plot_area_ares"], 17.0)
        self.assertEqual(item["price"], "13600")
        self.assertEqual(item["location_precision"], "city")  # no street: the village's pin
        self.assertNotIn("land_purpose", item["raw_data"])  # neither the page nor the title says
        self.assertEqual(item["raw_data"]["price_per_are"], "800.00 €/a")
        self.assert_passes_pipelines(sp, item)

    def test_the_purpose_can_come_from_the_title(self) -> None:
        sp = self.spider()
        markup = read_fixture("realu_detail_site_jokubavas.html").replace(
            "Parduodamas  sklypas Jokūbavo", "Parduodamas žemės ūkio paskirties sklypas Jokūbavo"
        )
        item = one_item(sp, REALU_JOKUBAVAS, markup)
        self.assertEqual(item["raw_data"]["land_purpose"], "žemės ūkio paskirties")
        self.assertEqual(item["address"], "Jokūbavo k., Kretingos r. sav.")


# --- capital -----------------------------------------------------------------------------
CAPITAL_INDEX = "https://www.capital.lt/lt/nekilnojamas-turtas/pirkti/kretingos-r-sav/sklypai"
CAPITAL_PLOT = (
    "https://www.capital.lt/lt/parduodamas-1223-aru-sklypas-kluonaliu-k-kretingos-raj-p358389"
)


class CapitalPlotTest(PlotItemChecks):
    def spider(self) -> CapitalSpider:
        return make_spider(CapitalSpider, target="plot")

    def parse_index(self, sp):
        markup = read_fixture("capital_index_plots_kretinga.html")
        response = make_response(CAPITAL_INDEX, markup, index_url=CAPITAL_INDEX, page=1)
        return split_requests(sp, list(sp.parse_index(response)))

    def test_starts_at_the_plots_list(self) -> None:
        self.assertEqual([r.url for r in collect_start(self.spider())], [CAPITAL_INDEX])

    def test_every_card_on_the_plots_list_is_followed(self) -> None:
        sp = self.spider()
        details, pages = self.parse_index(sp)
        self.assertEqual(len(details), 14)
        # One plot card's slug says "namai"; the page decides, not the slug.
        self.assertTrue(any("namai" in r.url for r in details))
        self.assertEqual(pages, [])  # "Rezultatai (14)" and 14 cards: no ?page=2 (F7)

    def test_the_house_scan_follows_none_of_them(self) -> None:
        sp = make_spider(CapitalSpider)
        details, _ = self.parse_index(sp)
        self.assertEqual(details, [])

    def test_plot_page_fields(self) -> None:
        sp = self.spider()
        item = one_item(sp, CAPITAL_PLOT, read_fixture("capital_detail_plot.html"))
        self.assert_plot_item(item)
        self.assertEqual(item["source_id"], "358389")
        self.assertEqual(
            item["title"], "Parduodamas 12,23 arų sklypas Kluonalių k., Kretingos raj."
        )
        self.assertEqual(item["price"], "39900")
        self.assertEqual(item["plot_area_ares"], 12.23)
        self.assertEqual(item["address"], "Gudobelių g., Kretingos r. sav., Kretingos m.")
        self.assertEqual((item["latitude"], item["longitude"]), (55.8885, 21.2405))
        self.assertEqual(item["location_precision"], "street")
        self.assertEqual(item["raw_data"]["land_purpose"], "Namų valdos")
        self.assertEqual(len(item["photo_urls"]), 8)
        self.assertNotIn("Trumpa nuoroda", item["description"])
        self.assert_passes_pipelines(sp, item)

    def test_a_page_whose_type_is_not_a_plot_is_skipped(self) -> None:
        sp = self.spider()
        markup = read_fixture("capital_detail_plot.html").replace(
            '<td>Tipas</td><td colspan="3">Sklypas</td>', '<td>Tipas</td><td colspan="3">Namas</td>'
        )
        self.assertEqual(list(sp.parse_detail(make_response(CAPITAL_PLOT, markup))), [])
        self.assertEqual(sp.crawler.stats.get_value("nt/details_skipped"), 1)


# --- meguvosbustas -----------------------------------------------------------------------
MEGUVOS_INDEX = "https://meguvosbustas.lt/paieska"
MEGUVOS_PLOT = "https://meguvosbustas.lt/sklypai/Kretingos+r./21,68-aru-/628/"


class MeguvosbustasPlotTest(PlotItemChecks):
    def spider(self) -> MeguvosbustasSpider:
        return make_spider(MeguvosbustasSpider, target="plot")

    def test_index_follows_the_kretinga_plot_cards_only(self) -> None:
        sp = self.spider()
        self.assertEqual([r.url for r in collect_start(sp)], [MEGUVOS_INDEX])
        markup = read_fixture("meguvosbustas_index_p1.html")
        response = make_response(MEGUVOS_INDEX, markup, index_url=MEGUVOS_INDEX, page=1)
        details, pages = split_requests(sp, list(sp.parse_index(response)))
        self.assertEqual(
            sorted(r.url for r in details),
            [
                "https://meguvosbustas.lt/sklypai/Kretinga/9-aru-Knygnesiu-1B/630/",
                "https://meguvosbustas.lt/sklypai/Kretingos+r./147-32-aru-Klibiu-km-Mokyklos-g3b/632/",
                MEGUVOS_PLOT,
                "https://meguvosbustas.lt/sklypai/Kretingos+r./24-27-aru-Klibiu/641/",
            ],
        )  # not the Klaipeda district plot, not the houses or the flat
        self.assertEqual([r.url for r in pages], [MEGUVOS_INDEX + "/puslapis-2"])

    def test_plot_page_fields(self) -> None:
        sp = self.spider()
        item = one_item(sp, MEGUVOS_PLOT, read_fixture("meguvosbustas_detail_plot.html"))
        self.assert_plot_item(item)
        self.assertEqual(item["source_id"], "628")
        self.assertEqual(item["title"], "Sklypas Naujoji g. 5, Dupulčių km., Kretingos r.")
        self.assertEqual(item["price"], 30000.0)
        self.assertEqual(item["plot_area_ares"], 21.68)
        self.assertEqual(item["address"], "Naujoji g. 5, Dupulčių km., Kretingos r. sav.")
        self.assertEqual(item["city"], "Dupulčių")
        raw = item["raw_data"]
        self.assertEqual(raw["land_purpose"], "Mažaaukščių gyvenamųjų namų statybos")
        self.assertEqual(raw["features"], ["kadastriniai matavimai"])
        self.assertEqual(raw["utilities"], [])
        self.assertIn("KOMUNIKACIJOS", item["description"])
        self.assertNotIn("kreipkitės", item["description"])
        self.assertNotIn("latitude", item)  # no pin on this site
        self.assert_passes_pipelines(sp, item)


# --- pamario-nt --------------------------------------------------------------------------
PAMARIO_INDEX = "https://www.pamario-nt.lt/lt/kretinga/sklypai-"
PAMARIO_PLOT = "https://www.pamario-nt.lt/lt/nta/37262-sklypas-gargzdai-pasienio-g"
SOLD_BADGE = '<div class="btn_parduotas_vidus">Parduotas</div>'


class PamarioNtPlotTest(PlotItemChecks):
    def spider(self) -> PamarioNtSpider:
        return make_spider(PamarioNtSpider, target="plot")

    def unsold_markup(self) -> str:
        markup = read_fixture("pamario_nt_detail_plot_gargzdai.html")
        assert SOLD_BADGE in markup
        return markup.replace(SOLD_BADGE, "")

    def test_the_empty_kretinga_plots_list_ends_the_walk(self) -> None:
        sp = self.spider()
        self.assertEqual([r.url for r in collect_start(sp)], [PAMARIO_INDEX])
        markup = read_fixture("pamario_nt_index_kretinga_plots_empty.html")
        response = make_response(PAMARIO_INDEX, markup, index_url=PAMARIO_INDEX, page=1)
        self.assertEqual(list(sp.parse_index(response)), [])

    def test_a_one_object_list_redirects_to_the_plot_and_is_read_as_it(self) -> None:
        sp = self.spider()
        response = make_response(
            PAMARIO_PLOT, self.unsold_markup(), index_url=PAMARIO_INDEX, page=1
        )
        (item,) = list(sp.parse_index(response))
        self.assertEqual(item["source_id"], "37262")
        self.assertEqual(sp.crawler.stats.get_value("nt/links_seen"), 1)

    def test_plot_page_fields(self) -> None:
        sp = self.spider()
        item = one_item(sp, PAMARIO_PLOT, self.unsold_markup())
        self.assert_plot_item(item)
        self.assertEqual(item["title"], "Sklypas pardavimui, Gargždai, Pasienio g.")
        self.assertEqual(item["price"], 39000.0)
        self.assertEqual(item["plot_area_ares"], 13.0)
        self.assertEqual(item["address"], "Gargždai, Pasienio g., Klaipėdos r. sav.")
        self.assertEqual(item["city"], "Gargždai")
        self.assertEqual(item["municipality"], "Klaipėdos r. sav.")
        self.assertEqual(item["raw_data"]["land_purpose"], "Namo statybai")
        self.assertIn("13 arų", item["description"])
        self.assertNotIn("Pamario NT", item["description"])  # the agency's signature is cut
        self.assert_passes_pipelines(sp, item)

    def test_a_plot_marked_sold_carries_the_badge_for_the_pipeline(self) -> None:
        # The spider extracts; AvailabilityPipeline drops it and switches off a stored row
        # (tests/test_availability.py).
        sp = self.spider()
        markup = read_fixture("pamario_nt_detail_plot_gargzdai.html")
        (item,) = list(sp.parse_detail(make_response(PAMARIO_PLOT, markup)))
        self.assertEqual(item["_status_marks"], ["Parduotas"])
        self.assertIsNone(sp.crawler.stats.get_value("nt/details_skipped"))


# --- alginosnt ---------------------------------------------------------------------------
ALGINOS_INDEX = "https://alginosnt.lt/search?itemType=sklypas&region=25"
ALGINOS_PLOT = "https://alginosnt.lt/nekilnojamas-turtas/skelbimas/12701"


class AlginosntPlotTest(PlotItemChecks):
    def spider(self) -> AlginosntSpider:
        return make_spider(AlginosntSpider, target="plot")

    def test_index_follows_the_one_plot(self) -> None:
        sp = self.spider()
        self.assertEqual([r.url for r in collect_start(sp)], [ALGINOS_INDEX])
        markup = read_fixture("alginosnt_index_plots_kretingos_r.html")
        response = make_response(ALGINOS_INDEX, markup, index_url=ALGINOS_INDEX, page=1)
        details, pages = split_requests(sp, list(sp.parse_index(response)))
        self.assertEqual([r.url for r in details], [ALGINOS_PLOT])
        self.assertEqual(pages, [])  # empty pager: one page

    def test_plot_page_fields(self) -> None:
        sp = self.spider()
        item = one_item(sp, ALGINOS_PLOT, read_fixture("alginosnt_detail_plot.html"))
        self.assert_plot_item(item)
        self.assertEqual(item["source_id"], "12701")
        self.assertEqual(item["title"], "Sklypas, Rubulių k.")
        self.assertEqual(item["price"], 42000.0)
        self.assertEqual(item["plot_area_ares"], 38.0)
        self.assertEqual(item["address"], "Rubulių k., Kretingos r. sav.")
        self.assertEqual(item["municipality"], "Kretingos r. sav.")
        raw = item["raw_data"]
        self.assertEqual(raw["land_purpose"], "Namų valda")
        self.assertEqual(
            raw["features"],
            ["Elektra", "Vanduo", "Geodeziniai matavimai", "Asfaltuotas privažiavimas"],
        )
        self.assertEqual(raw["utilities"], ["Elektra", "Vanduo"])
        self.assertIn("namų valdos sklypas", item["description"])
        self.assert_passes_pipelines(sp, item)


# --- shared plot helpers -----------------------------------------------------------------
class PlotHelpersTest(unittest.TestCase):
    def test_plot_ares_reads_ares_hectares_and_square_metres(self) -> None:
        cases = {
            "17.00 a": 17.0,
            "13 a.": 13.0,
            "21,68 a": 21.68,
            "0,25 ha": 25.0,
            "0.1201 ha": 12.01,
            "1 200 m²": 12.0,
            "1500 m2": 15.0,
            "850 kv. m": 8.5,
            4.31: 4.31,
            "": None,
            None: None,
            True: None,
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(plot_ares(text), expected)

    def test_utilities_are_the_features_that_name_one(self) -> None:
        features = plots.split_features(
            "Elektra, Vanduo; Kanalizacija, Dujos, Geodeziniai matavimai"
        )
        self.assertEqual(
            plots.utilities_in(features), ["Elektra", "Vanduo", "Kanalizacija", "Dujos"]
        )

    def test_land_facts_keys(self) -> None:
        self.assertEqual(plots.land_facts(None, None), {})
        self.assertEqual(plots.land_facts(" Namų valda ", None), {"land_purpose": "Namų valda"})
        self.assertEqual(plots.land_facts("", ["Tvora"]), {"features": ["Tvora"], "utilities": []})


class EveryPlotTargetIsRegisteredTest(unittest.TestCase):
    def test_each_plot_spider_builds_from_the_registry_plot_target(self) -> None:
        for cls in (
            DomopliusSpider,
            RealuSpider,
            CapitalSpider,
            MeguvosbustasSpider,
            PamarioNtSpider,
            AlginosntSpider,
        ):
            with self.subTest(spider=cls.name):
                sp = make_spider(cls, target="plot")
                self.assertEqual(sp.target, "plot")
                self.assertEqual(sp.region, "kretinga")
                self.assertEqual(len(sp.start_urls), 1)
                self.assertTrue(sp.start_urls[0].startswith("https://"))


if __name__ == "__main__":
    unittest.main()
