"""The scan-side fields of round three in the scraper pipelines: `is_reserved` from
AvailabilityPipeline, `land_purpose` and `utilities` from NormalizePipeline (read from raw_data's
shared keys only), and all three handed to the store by DjangoWritePipeline. The saved plot pages
in tests/fixtures go through the real pipelines, so the codes below come from real page text.
No database: the store is patched."""

from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

from spider_helpers import make_response, make_spider, read_fixture, run_pipelines
from test_pipelines import make_item
from test_pipelines import make_spider as pipeline_spider
from test_spider_plots import (
    ALGINOS_PLOT,
    CAPITAL_PLOT,
    DOMOPLIUS_PLOT,
    MEGUVOS_PLOT,
    PAMARIO_PLOT,
    REALU_JOKUBAVAS,
    REALU_SEARCH,
    REALU_VYDMANTAI,
    SOLD_BADGE,
    one_item,
)

from realestate_spiders.pipelines import (
    AvailabilityPipeline,
    DjangoWritePipeline,
    NormalizePipeline,
)
from realestate_spiders.spiders.listings.alginosnt import AlginosntSpider
from realestate_spiders.spiders.listings.capital import CapitalSpider
from realestate_spiders.spiders.listings.domoplius import DomopliusSpider
from realestate_spiders.spiders.listings.meguvosbustas import MeguvosbustasSpider
from realestate_spiders.spiders.listings.pamario_nt import PamarioNtSpider
from realestate_spiders.spiders.listings.realu import RealuSpider


def normalized(item, spider=None):
    return NormalizePipeline().process_item(item, spider or pipeline_spider())


def realu_spider() -> RealuSpider:
    sp = make_spider(RealuSpider, target="plot")
    search = make_response(
        REALU_SEARCH, read_fixture("realu_search_page_sites.html"), index_url=REALU_SEARCH
    )
    list(sp.parse_search_page(search))
    return sp


class NormalizeLandFieldsTest(unittest.TestCase):
    def test_codes_from_the_shared_keys(self) -> None:
        item = normalized(
            make_item(
                property_type="plot",
                raw_data={
                    "land_purpose": "Namų valda",
                    "features": ["Elektra", "Asfaltuotas privažiavimas", "Tvora"],
                    "utilities": ["Elektra"],
                },
            )
        )
        self.assertEqual(item["land_purpose"], "house_plot")
        self.assertEqual(item["utilities"], ["electricity", "paved_road"])

    def test_nothing_stated_is_blank(self) -> None:
        item = normalized(make_item())
        self.assertEqual(item["land_purpose"], "")
        self.assertEqual(item["utilities"], [])

    def test_an_unknown_purpose_is_other(self) -> None:
        item = normalized(make_item(raw_data={"land_purpose": "Pagalbinio ūkio"}))
        self.assertEqual(item["land_purpose"], "other")

    def test_the_description_is_never_read(self) -> None:
        item = normalized(
            make_item(
                description="Namų valdos sklypas, elektra, vanduo, kanalizacija, asfaltas.",
                raw_data={"facts": {"Paskirtis": "Namų valda"}},
            )
        )
        self.assertEqual(item["land_purpose"], "")
        self.assertEqual(item["utilities"], [])

    def test_a_spiders_own_value_is_replaced(self) -> None:
        item = normalized(make_item(land_purpose="forest", utilities=["gas"], raw_data={}))
        self.assertEqual(item["land_purpose"], "")
        self.assertEqual(item["utilities"], [])

    def test_the_new_fields_do_not_change_the_hash(self) -> None:
        plain = normalized(make_item())["_content_hash"]
        plot = normalized(make_item(raw_data={"namo tipas": "Mūrinis", "features": ["Elektra"]}))
        self.assertEqual(plot["_content_hash"], plain)


class ReservedFlagTest(unittest.TestCase):
    def test_reserved_and_not_reserved(self) -> None:
        spider = pipeline_spider()
        reserved = AvailabilityPipeline().process_item(
            make_item(_status_marks=["Rezervuota"]), spider
        )
        self.assertIs(reserved["is_reserved"], True)
        for marks in ([], ["Aktyvus"], None):
            item = make_item() if marks is None else make_item(_status_marks=marks)
            out = AvailabilityPipeline().process_item(item, spider)
            self.assertIs(out["is_reserved"], False)

    def test_the_flag_agrees_with_raw_data(self) -> None:
        from apps.listings.normalize import reserved_from_raw

        spider = pipeline_spider()
        for marks in (["Objektas rezervuotas"], ["Aktyvus"], []):
            out = AvailabilityPipeline().process_item(make_item(_status_marks=marks), spider)
            self.assertEqual(out["is_reserved"], reserved_from_raw(out["raw_data"]))


class WriteFieldsTest(unittest.TestCase):
    def setUp(self) -> None:
        patcher = patch("realestate_spiders.pipelines.store.save_scraped")
        self.save = patcher.start()
        self.addCleanup(patcher.stop)
        self.save.return_value = (MagicMock(pk=1, title="Namas"), "updated")

    def written(self, item) -> dict:
        spider = pipeline_spider()
        item = AvailabilityPipeline().process_item(item, spider)
        item = NormalizePipeline().process_item(item, spider)
        item["location_precision"] = "exact"
        DjangoWritePipeline().process_item(item, spider)
        return self.save.call_args.args[0]

    def test_a_reservation_starting_and_ending(self) -> None:
        start = self.written(make_item(_status_marks=["Rezervuota"]))
        self.assertIs(start["is_reserved"], True)
        self.assertEqual(start["raw_data"]["availability"], "reserved")
        end = self.written(make_item())
        self.assertIs(end["is_reserved"], False)  # always passed, so the store clears it
        self.assertNotIn("availability", end["raw_data"])
        self.assertNotEqual(start["content_hash"], end["content_hash"])

    def test_land_fields_are_passed_as_codes(self) -> None:
        fields = self.written(
            make_item(
                property_type="plot",
                raw_data={"land_purpose": "Namų valdos", "features": ["Vanduo: Miesto", "Dujos"]},
            )
        )
        self.assertEqual(fields["land_purpose"], "house_plot")
        self.assertEqual(fields["utilities"], ["water", "gas"])

    def test_an_item_that_skipped_the_pipelines_is_not_reserved_and_reads_no_land(self) -> None:
        item = normalized(make_item())
        del item["land_purpose"], item["utilities"]
        item["location_precision"] = "exact"
        DjangoWritePipeline().process_item(item, pipeline_spider())
        fields = self.save.call_args.args[0]
        self.assertIs(fields["is_reserved"], False)
        # Not read: left out, so the store keeps a held row's values (a new row: "" and []).
        self.assertNotIn("land_purpose", fields)
        self.assertNotIn("utilities", fields)


class SavedPlotPagesTest(unittest.TestCase):
    """Each source's saved plot page, through the spider and Scrub/Validate/Normalize."""

    def codes(self, spider, url: str, markup: str) -> tuple[str, list[str]]:
        out = run_pipelines(spider, one_item(spider, url, markup))
        return out["land_purpose"], out["utilities"]

    def test_domoplius(self) -> None:
        sp = make_spider(DomopliusSpider, target="plot")
        markup = read_fixture("domoplius_detail_plot.html")
        self.assertEqual(self.codes(sp, DOMOPLIUS_PLOT, markup), ("house_plot", []))
        filled = markup.replace(
            "&quot;waterSupply&quot;:null", "&quot;waterSupply&quot;:&quot;Miesto&quot;"
        ).replace("&quot;sewerage&quot;:null", "&quot;sewerage&quot;:&quot;Vietinė&quot;")
        self.assertEqual(
            self.codes(make_spider(DomopliusSpider, target="plot"), DOMOPLIUS_PLOT, filled),
            ("house_plot", ["water", "sewage"]),
        )

    def test_alginosnt(self) -> None:
        sp = make_spider(AlginosntSpider, target="plot")
        markup = read_fixture("alginosnt_detail_plot.html")
        self.assertEqual(
            self.codes(sp, ALGINOS_PLOT, markup),
            ("house_plot", ["electricity", "water", "paved_road"]),
        )

    def test_meguvosbustas(self) -> None:
        sp = make_spider(MeguvosbustasSpider, target="plot")
        markup = read_fixture("meguvosbustas_detail_plot.html")
        self.assertEqual(self.codes(sp, MEGUVOS_PLOT, markup), ("house_plot", []))

    def test_capital(self) -> None:
        sp = make_spider(CapitalSpider, target="plot")
        markup = read_fixture("capital_detail_plot.html")
        self.assertEqual(self.codes(sp, CAPITAL_PLOT, markup), ("house_plot", []))

    def test_pamario_nt(self) -> None:
        sp = make_spider(PamarioNtSpider, target="plot")
        markup = read_fixture("pamario_nt_detail_plot_gargzdai.html").replace(SOLD_BADGE, "")
        self.assertEqual(self.codes(sp, PAMARIO_PLOT, markup), ("house_plot", []))

    def test_realu(self) -> None:
        markup = read_fixture("realu_detail_site_vydmantai.html")
        self.assertEqual(self.codes(realu_spider(), REALU_VYDMANTAI, markup), ("house_plot", []))
        jokubavas = read_fixture("realu_detail_site_jokubavas.html")
        self.assertEqual(self.codes(realu_spider(), REALU_JOKUBAVAS, jokubavas), ("", []))
        farm = jokubavas.replace(
            "Parduodamas  sklypas Jokūbavo", "Parduodamas žemės ūkio paskirties sklypas Jokūbavo"
        )
        self.assertEqual(self.codes(realu_spider(), REALU_JOKUBAVAS, farm), ("agricultural", []))


if __name__ == "__main__":
    unittest.main()
