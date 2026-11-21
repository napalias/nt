"""Sold and reserved ads: the badge vocabulary (realestate_spiders/availability.py), the
AvailabilityPipeline, how a sold drop fits the run record and the removed-ad step, and what each
spider whose marker is known passes on.

Run inside the scraper container (stdlib unittest, no pytest in that image):
    docker compose exec scraper_worker python -m unittest discover -s tests

The database is never touched: store.switch_off_sold is mocked, and so is the ScrapeRun table.
Saved pages come from tests/fixtures/ (see its README). Where a test edits a saved page to show a
marker no saved page shows, it says so.
"""

import html
import json
import re
import unittest
from unittest.mock import MagicMock, patch

from scrapy.exceptions import DropItem
from spider_helpers import (
    details_of,
    make_response,
    make_spider,
    read_fixture,
    run_pipelines,
)
from test_pipelines import make_item
from test_pipelines import make_spider as pipeline_spider

from realestate_spiders.availability import Availability, CardMarks, availability
from realestate_spiders.items import ListingItem
from realestate_spiders.pipelines import (
    RESERVED_STAT,
    SCREENED_STAT,
    SOLD_DROP_REASON,
    SOLD_STAT,
    SOLD_SWITCHED_OFF_STAT,
    AvailabilityPipeline,
    NormalizePipeline,
)
from realestate_spiders.spiders.listings.capital import CapitalSpider
from realestate_spiders.spiders.listings.domoplius import DomopliusSpider
from realestate_spiders.spiders.listings.pamario_nt import PamarioNtSpider
from realestate_spiders.spiders.listings.realu import RealuSpider
from realestate_spiders.spiders.listings.skelbiu import SkelbiuSpider

SWITCH_OFF = "realestate_spiders.pipelines.store.switch_off_sold"


def through_availability(item: ListingItem, spider=None, outcome: str = "switched_off"):
    """(item or None if dropped, the switch_off_sold mock, the spider) after the pipeline."""
    spider = spider or pipeline_spider()
    with patch(SWITCH_OFF, return_value=(MagicMock(pk=41), outcome)) as switch_off:
        try:
            return AvailabilityPipeline().process_item(item, spider), switch_off, spider
        except DropItem as drop:
            assert str(drop) == SOLD_DROP_REASON, drop
            return None, switch_off, spider


# --- the vocabulary ---------------------------------------------------------------------------
class VocabularyTest(unittest.TestCase):
    def test_sold_badges(self) -> None:
        for badge in ("Parduotas", "Parduota", "PARDUOTA", "parduotą", "Objektas parduotas"):
            self.assertIs(availability([badge]), Availability.SOLD, badge)

    def test_let_counts_as_sold(self) -> None:
        self.assertIs(availability(["Išnuomota"]), Availability.SOLD)

    def test_reserved_badges(self) -> None:
        for badge in ("Rezervuota", "Objektas rezervuotas", "REZERVUOTAS", "reserved"):
            self.assertIs(availability([badge]), Availability.RESERVED, badge)

    def test_sold_beats_reserved(self) -> None:
        self.assertIs(availability(["Rezervuota", "Parduota"]), Availability.SOLD)

    def test_for_sale_and_other_labels_say_nothing(self) -> None:
        for badge in ("Parduodamas", "Parduodama", "Neparduota", "Naujas", "Karštas", "Aktyvus"):
            self.assertIsNone(availability([badge]), badge)
        self.assertIsNone(availability([]))

    def test_a_sentence_is_not_a_badge(self) -> None:
        sentence = "Namas parduotas su visais baldais, jei pirkėjas pageidauja, ir garažu"
        self.assertIsNone(availability([sentence]))

    def test_non_texts_are_ignored(self) -> None:
        self.assertIsNone(availability([None, 1, {"x": "Parduota"}]))


class CardMarksTest(unittest.TestCase):
    def test_found_by_the_page_url_and_after_a_redirect(self) -> None:
        marks = CardMarks()
        marks.remember("https://x.lt/a", ["Rezervuota"])
        self.assertEqual(marks.marks_for(make_response("https://x.lt/a", "")), ["Rezervuota"])
        moved = make_response("https://x.lt/b", "", redirect_urls=["https://x.lt/a"])
        self.assertEqual(marks.marks_for(moved), ["Rezervuota"])
        self.assertEqual(marks.marks_for(make_response("https://x.lt/c", "")), [])


# --- the pipeline -----------------------------------------------------------------------------
class UnmarkedTest(unittest.TestCase):
    def test_an_unmarked_item_passes_unchanged_without_the_field(self) -> None:
        item = make_item(_status_marks=[])
        before = {k: v for k, v in dict(item).items() if k != "_status_marks"}
        out, switch_off, _ = through_availability(item)
        self.assertEqual(dict(out), before)
        switch_off.assert_not_called()

    def test_an_item_without_the_field_passes(self) -> None:
        out, switch_off, _ = through_availability(make_item())
        self.assertNotIn("availability", out["raw_data"])
        switch_off.assert_not_called()

    def test_permit_items_pass_through(self) -> None:
        other = {"permit_number": "1"}
        self.assertIs(AvailabilityPipeline().process_item(other, pipeline_spider()), other)


class SoldTest(unittest.TestCase):
    def test_a_sold_ad_is_dropped_after_its_row_is_switched_off(self) -> None:
        item = make_item(url="https://domoplius.lt/skelbimai/namas-123.html?utm_source=x#top")
        item["_status_marks"] = ["Parduota"]
        out, switch_off, spider = through_availability(item)
        self.assertIsNone(out)  # never stored as for sale
        switch_off.assert_called_once_with(
            source="domoplius",
            source_id="123",  # the id NormalizePipeline would give it
            source_url="https://domoplius.lt/skelbimai/namas-123.html",
        )
        stats = spider.crawler.stats.values
        self.assertEqual(stats[SOLD_STAT], 1)
        self.assertEqual(stats[SOLD_SWITCHED_OFF_STAT], 1)
        # Counted with the screens' drops: a run is not partial for listing sold ads.
        self.assertEqual(stats[SCREENED_STAT], 1)
        # The URL the recorder will count as present is the stored, canonical one.
        self.assertEqual(item["url"], "https://domoplius.lt/skelbimai/namas-123.html")

    def test_the_identity_matches_what_the_write_pipeline_would_store(self) -> None:
        item = make_item(source_id="8816944", _status_marks=["Parduotas"])
        _, switch_off, _ = through_availability(item)
        self.assertEqual(switch_off.call_args.kwargs["source_id"], "8816944")

    def test_a_sold_ad_not_held_is_dropped_and_creates_nothing(self) -> None:
        item = make_item(_status_marks=["Parduotas"])
        out, switch_off, spider = through_availability(item, outcome="not_held")
        self.assertIsNone(out)
        switch_off.assert_called_once()  # the store looked; it created nothing (store tests)
        self.assertNotIn(SOLD_SWITCHED_OFF_STAT, spider.crawler.stats.values)
        self.assertEqual(spider.crawler.stats.values[SOLD_STAT], 1)

    def test_a_sold_ad_without_a_usable_url_is_dropped_without_a_lookup(self) -> None:
        item = make_item(url="not a url", _status_marks=["Parduota"])
        out, switch_off, _ = through_availability(item)
        self.assertIsNone(out)
        switch_off.assert_not_called()


class ReservedTest(unittest.TestCase):
    def test_a_reserved_ad_is_kept_active_and_the_fact_recorded(self) -> None:
        item = make_item(_status_marks=["Objektas rezervuotas"])
        out, switch_off, spider = through_availability(item)
        self.assertIsNotNone(out)
        self.assertNotIn("_status_marks", out)
        self.assertEqual(out["raw_data"]["availability"], "reserved")
        self.assertEqual(out["raw_data"]["availability_marks"], ["Objektas rezervuotas"])
        self.assertEqual(out["raw_data"]["namo tipas"], "Mūrinis")  # the rest is kept
        self.assertEqual(spider.crawler.stats.values[RESERVED_STAT], 1)
        switch_off.assert_not_called()

    def test_a_reservation_changes_the_hash_and_no_reservation_keeps_the_old_one(self) -> None:
        def hashed(marks):
            item, _, spider = through_availability(make_item(_status_marks=marks))
            return NormalizePipeline().process_item(item, spider)["_content_hash"]

        plain = NormalizePipeline().process_item(make_item(), pipeline_spider())
        self.assertEqual(hashed([]), plain["_content_hash"])  # unmarked ads: hash as before
        self.assertNotEqual(hashed(["Rezervuota"]), plain["_content_hash"])
        self.assertEqual(hashed(["Rezervuota"]), hashed(["Objektas rezervuotas"]))


# --- the run record and the removed-ad step ---------------------------------------------------
class RunRecordTest(unittest.TestCase):
    def test_sold_drops_do_not_make_a_run_partial(self) -> None:
        from apps.listings.models import ScrapeRun
        from apps.listings.scrape_runs import summarize_stats

        stats = {
            "finish_reason": "finished",
            "item_scraped_count": 3,
            "item_dropped_count": 7,  # all of them sold
            SCREENED_STAT: 7,
        }
        self.assertEqual(summarize_stats(stats)["status"], ScrapeRun.Status.OK)

    def test_the_sold_ad_counts_as_present_for_the_removed_ad_step(self) -> None:
        from apps.listings.models import ScrapeRun
        from scrapy import Spider, signals
        from test_scrape_run_recorder import LIFECYCLE, _send, _wired

        item = make_item(url="https://domoplius.lt/skelbimai/namas-123.html?utm_source=x")
        item["_status_marks"] = ["Parduota"]
        _, _, _ = through_availability(item)  # drops it, leaving the canonical URL on it

        spider = Spider(name="domoplius", target="house")
        spider.index_link_urls = frozenset()
        crawler, _recorder, _ = _wired()
        with patch.object(ScrapeRun, "objects") as objects, patch(LIFECYCLE) as lifecycle:
            _send(crawler, signals.spider_opened, spider=spider)
            _send(
                crawler,
                signals.item_dropped,
                item=item,
                response=None,
                spider=spider,
                exception=DropItem(SOLD_DROP_REASON),
            )
            _send(crawler, signals.spider_closed, spider=spider, reason="finished", error=None)
        lifecycle.assert_called_once_with(
            objects.get.return_value,
            present_urls={"https://domoplius.lt/skelbimai/namas-123.html"},
        )


# --- per source -------------------------------------------------------------------------------
class SpiderMarksMixin:
    """A marked page: its item carries the marks and the pipeline lets no for-sale item out.
    An ordinary page: no marks, and the pipeline passes it untouched."""

    def assert_sold(self, item: ListingItem, marks: list[str]) -> None:
        self.assertEqual(item["_status_marks"], marks)
        out, switch_off, _ = through_availability(item)
        self.assertIsNone(out)
        switch_off.assert_called_once()

    def assert_reserved(self, item: ListingItem, marks: list[str]) -> None:
        self.assertEqual(item["_status_marks"], marks)
        out, switch_off, _ = through_availability(item)
        self.assertEqual(out["raw_data"]["availability"], "reserved")
        switch_off.assert_not_called()

    def assert_for_sale(self, item: ListingItem) -> None:
        self.assertIsNone(availability(item.get("_status_marks") or []))
        out, switch_off, spider = through_availability(item)
        self.assertNotIn("availability", out["raw_data"])
        switch_off.assert_not_called()
        run_pipelines(spider, out)  # still a valid for-sale item


PAMARIO_HOUSE = "https://www.pamario-nt.lt/lt/nta/37229-namas-kretinga"
PAMARIO_PLOT = "https://www.pamario-nt.lt/lt/nta/37262-sklypas-gargzdai-pasienio-g"
PAMARIO_BADGE = '<div class="btn_parduotas_vidus">Parduotas</div>'


class PamarioNtTest(SpiderMarksMixin, unittest.TestCase):
    def one(self, url: str, markup: str, **kwargs) -> ListingItem:
        (item,) = details_of(make_spider(PamarioNtSpider, **kwargs), make_response(url, markup))
        return item

    def test_a_plot_marked_sold_is_dropped(self) -> None:
        markup = read_fixture("pamario_nt_detail_plot_gargzdai.html")  # the saved sold plot
        self.assert_sold(self.one(PAMARIO_PLOT, markup, target="plot"), ["Parduotas"])

    def test_a_plot_without_the_badge_is_for_sale(self) -> None:
        markup = read_fixture("pamario_nt_detail_plot_gargzdai.html").replace(PAMARIO_BADGE, "")
        self.assert_for_sale(self.one(PAMARIO_PLOT, markup, target="plot"))

    def test_a_house_marked_sold_is_dropped(self) -> None:
        # The saved house is on sale; the badge is put where the shared object template has it
        # on the saved sold plot (right before the photos).
        markup = read_fixture("pamario_nt_detail_house.html")
        self.assertEqual(markup.count('<div id="product_slider">'), 1)
        sold = markup.replace(
            '<div id="product_slider">', PAMARIO_BADGE + '<div id="product_slider">'
        )
        self.assert_sold(self.one(PAMARIO_HOUSE, sold), ["Parduotas"])

    def test_the_saved_house_is_for_sale(self) -> None:
        self.assert_for_sale(self.one(PAMARIO_HOUSE, read_fixture("pamario_nt_detail_house.html")))


CAPITAL_INDEX = "https://www.capital.lt/lt/nekilnojamas-turtas/pirkti/kretingos-r-sav/namai"
CAPITAL_RESERVED = (
    "https://www.capital.lt/lt/parduodamas-namas-kastonu-2-oji-g-1-kveciu-k-20844-kvm-ploto-2-"
    "aukstai-p301869"
)
CAPITAL_HOUSE = (
    "https://www.capital.lt/lt/parduodamas-namas-teresieciu-g-21-kretingoje-12722-kvm-ploto-2-"
    "aukstai-p356897"
)


class CapitalTest(SpiderMarksMixin, unittest.TestCase):
    def walked(self, index_markup: str) -> CapitalSpider:
        spider = make_spider(CapitalSpider)
        response = make_response(CAPITAL_INDEX, index_markup, index_url=CAPITAL_INDEX, page=1)
        list(spider.parse_index(response))
        return spider

    def house_at(self, spider: CapitalSpider, url: str) -> ListingItem:
        page = make_response(url, read_fixture("capital_detail_house.html"))
        (item,) = details_of(spider, page)
        return item

    def test_a_reserved_card_makes_a_reserved_item(self) -> None:
        spider = self.walked(read_fixture("capital_index_kretinga.html"))
        # The saved house page stands in for the reserved house's page, which was not saved.
        self.assert_reserved(self.house_at(spider, CAPITAL_RESERVED), ["Rezervuota", "Aktyvus"])

    def test_a_card_whose_sold_label_is_active_makes_no_for_sale_item(self) -> None:
        # No sold card was saved: the reserved card's `active` class is moved to its "Parduota"
        # label, which every card carries.
        markup = read_fixture("capital_index_kretinga.html")
        card = re.search(r'id="item-301869">.*?</a>', markup, re.DOTALL)
        sold_card = (
            card.group()
            .replace("label-reserved active", "label-reserved ")
            .replace('label-sold ">Parduota', 'label-sold active">Parduota')
        )
        spider = self.walked(markup.replace(card.group(), sold_card))
        self.assert_sold(self.house_at(spider, CAPITAL_RESERVED), ["Parduota", "Aktyvus"])

    def test_an_ordinary_card_makes_a_for_sale_item(self) -> None:
        spider = self.walked(read_fixture("capital_index_kretinga.html"))
        item = self.house_at(spider, CAPITAL_HOUSE)
        self.assertEqual(item["_status_marks"], ["Aktyvus"])
        self.assert_for_sale(item)

    def test_only_the_reserved_card_is_remembered(self) -> None:
        spider = self.walked(read_fixture("capital_index_kretinga.html"))
        self.assertEqual(spider._card_marks._by_url, {CAPITAL_RESERVED: ["Rezervuota"]})


SKELBIU_INDEX = "https://www.skelbiu.lt/paieska/namai-kretingoje/"
SKELBIU_FLAT = (
    "https://www.skelbiu.lt/skelbimai/"
    "parduodamas-erdvus-ir-sviesus-3-kambariu-butas-kretingoje-86968032.html"
)
SKELBIU_HOUSE = (
    "https://www.skelbiu.lt/skelbimai/"
    "parduodamas-sodo-namas-su-ukiniu-pastatu-kumponuose-elniu-81518753.html"
)


class SkelbiuTest(SpiderMarksMixin, unittest.TestCase):
    def walked(self) -> SkelbiuSpider:
        spider = make_spider(SkelbiuSpider)
        index = read_fixture("skelbiu_index_kretinga_p1.html")
        list(
            spider.parse_index(make_response(SKELBIU_INDEX, index, index_url=SKELBIU_INDEX, page=1))
        )
        return spider

    def test_the_reserved_card_is_remembered(self) -> None:
        self.assertEqual(self.walked()._card_marks._by_url, {SKELBIU_FLAT: ["Rezervuota"]})

    def test_a_reserved_card_makes_a_reserved_item(self) -> None:
        # The reserved card on the saved index is a flat, which a house scan only keeps for the
        # judge (Jev shadow or on); that path still builds the item.
        spider = self.walked()
        page = make_response(SKELBIU_FLAT, read_fixture("skelbiu_detail_flat.html"))
        with patch(
            "realestate_spiders.spiders.listings.base.ingest.screens_active", return_value=True
        ):
            (item,) = details_of(spider, page)
        self.assertIs(item["_house_ad_heuristic"], False)
        item.pop("_house_ad_heuristic")
        self.assert_reserved(item, ["Rezervuota"])

    def test_an_ordinary_card_makes_a_for_sale_item(self) -> None:
        spider = self.walked()
        page = make_response(SKELBIU_HOUSE, read_fixture("skelbiu_detail_house.html"))
        (item,) = details_of(spider, page)
        self.assertEqual(item["_status_marks"], [])
        item.pop("_house_ad_heuristic")
        self.assert_for_sale(item)


DOMOPLIUS_HOUSE = (
    "https://domoplius.lt/skelbimai/"
    "parduodamas-gyvenamasis-namas-kretingos-r-sav-kretingoje-8816944.html"
)


class DomopliusTest(SpiderMarksMixin, unittest.TestCase):
    def item(self, reserved: bool | None = None) -> ListingItem:
        markup = read_fixture("domoplius_detail_house.html")
        if reserved is not None:
            # Every saved page says false; this test sets the flag.
            match = re.search(r'data-page="([^"]*)"', markup)
            data = json.loads(html.unescape(match.group(1)))
            data["props"]["property"]["isReserved"] = reserved
            attr = html.escape(json.dumps(data, ensure_ascii=False), quote=True)
            markup = markup.replace(match.group(1), attr)
        (item,) = details_of(make_spider(DomopliusSpider), make_response(DOMOPLIUS_HOUSE, markup))
        return item

    def test_the_saved_page_is_for_sale(self) -> None:
        item = self.item()
        self.assertEqual(item["_status_marks"], [])
        self.assert_for_sale(item)

    def test_the_reserved_flag_makes_a_reserved_item(self) -> None:
        self.assert_reserved(self.item(reserved=True), ["reserved"])


REALU_RESERVED = (
    "https://www.realu.lt/parduodamas-namas-kastonu-2-oji-g-kveciu-k-kretingos-r-sav-208-44-m2-"
    "ploto-2-aukstai-realu158249"
)
REALU_HOUSE = (
    "https://www.realu.lt/parduodamas-namas-jokubavo-k-kretingos-r-sav-66-m2-ploto-2-aukstai-"
    "realu113233"
)
# A similar-ads card as the index prints a reserved one (realu index page, 2026-11-21).
REALU_SIMILAR_RESERVED = (
    '<div class="card-product card-swiper " data-estate-id="999998">'
    '<div class="buttons-bottom"><div class="left"><div class="reserved-sticker">'
    "<span>Rezervuota</span></div></div></div></div>"
)


class RealuTest(SpiderMarksMixin, unittest.TestCase):
    def one(self, url: str, markup: str) -> ListingItem:
        (item,) = details_of(make_spider(RealuSpider), make_response(url, markup))
        return item

    def test_a_reserved_house_makes_a_reserved_item(self) -> None:
        item = self.one(REALU_RESERVED, read_fixture("realu_detail_house_reserved.html"))
        self.assertEqual(item["source_id"], "158249")
        self.assertEqual(item["price"], "210000")
        self.assertEqual(item["raw_data"]["info"]["Statusas"], "Aktyvus")  # says nothing
        self.assert_reserved(item, ["Objektas rezervuotas"])

    def test_an_ordinary_house_is_for_sale(self) -> None:
        item = self.one(REALU_HOUSE, read_fixture("realu_detail_house.html"))
        self.assertEqual(item["_status_marks"], [])
        self.assert_for_sale(item)

    def test_a_reserved_similar_ad_does_not_mark_the_page(self) -> None:
        markup = read_fixture("realu_detail_house.html").replace(
            "</body>", REALU_SIMILAR_RESERVED + "</body>"
        )
        self.assertEqual(self.one(REALU_HOUSE, markup)["_status_marks"], [])


if __name__ == "__main__":
    unittest.main()
