"""Tests for the listing pipelines: contact scrub, location precision, unchanged detection,
description raw/clean handling, and the permit item fields.

Run inside the scraper container (stdlib only, no pytest in that image):
    docker compose exec scraper_worker python -m unittest discover -s tests -v

The database is never touched: the Listing and permit models are mocked. All phone numbers
are fake.
"""

import json
import unittest
from unittest.mock import MagicMock, patch

import requests
from scrapy.exceptions import DropItem

from realestate_spiders.items import ListingItem, PermitItem

# The pipelines module sets Django up, so the backend modules come through it.
from realestate_spiders.pipelines import (
    RUN_ID_SETTING,
    DjangoWritePipeline,
    GeocodePipeline,
    NormalizePipeline,
    PermitMatchDeveloperPipeline,
    PermitMatchPlotPipeline,
    ScrubPipeline,
    ValidatePipeline,
    normalize,
    precision_from_nominatim,
)
from realestate_spiders.spiders.listings import fields

PHONE = "+370 600 00001"


class FakeStats:
    def __init__(self):
        self.values = {}

    def inc_value(self, key, count=1, **kw):
        self.values[key] = self.values.get(key, 0) + count

    def get_value(self, key, default=None):
        return self.values.get(key, default)


def make_spider():
    spider = MagicMock()
    spider.name = "domoplius"
    spider.crawler.stats = FakeStats()
    return spider


def make_item(**overrides):
    item = ListingItem(
        url="https://domoplius.lt/skelbimai/namas-123.html",
        source="domoplius",
        title="Namas Kretingoje",
        description="Geras namas. Kaina 120 000 EUR.",
        address="Kretinga",
        city="Kretinga",
        property_type="house",
        listing_type="sale",
        price="120000",
        area_sqm="100",
        latitude=55.88,
        longitude=21.24,
        scraped_at="2026-11-15T10:00:00+00:00",
        raw_data={"namo tipas": "Mūrinis"},
    )
    for key, value in overrides.items():
        item[key] = value
    return item


class ScrubPipelineTest(unittest.TestCase):
    def setUp(self):
        self.pipeline = ScrubPipeline()
        self.spider = make_spider()

    def test_contact_keys_removed_from_raw_data(self):
        item = make_item(
            raw_data={
                "price": "1",
                "contact": {"phone": PHONE},
                "seller": {"email": "a@example.lt"},
                "page": json.dumps({"phone": PHONE}),
            }
        )
        out = self.pipeline.process_item(item, self.spider)
        dumped = json.dumps(out["raw_data"], ensure_ascii=False)
        self.assertNotIn("contact", out["raw_data"])
        self.assertNotIn("seller", out["raw_data"])
        self.assertNotIn("+370", dumped)
        self.assertNotIn("@", dumped)
        self.assertEqual(out["raw_data"]["price"], "1")

    def test_phone_and_email_stripped_from_description_and_title(self):
        item = make_item(
            title=f"Namas {PHONE}",
            description=f"Gražus namas. Tel. {PHONE}, rašyti a@example.lt. Kaina 120 000 EUR.",
        )
        out = self.pipeline.process_item(item, self.spider)
        self.assertNotIn("370", out["title"])
        self.assertNotIn("370", out["description"])
        self.assertNotIn("@", out["description"])
        self.assertIn("Kaina 120 000 EUR", out["description"])

    def test_raw_data_size_capped(self):
        item = make_item(raw_data={"small": "ok", "huge": "x" * 80_000})
        out = self.pipeline.process_item(item, self.spider)
        self.assertLessEqual(len(json.dumps(out["raw_data"]).encode()), 20_000)
        self.assertEqual(out["raw_data"]["small"], "ok")
        self.assertNotIn("huge", out["raw_data"])

    def test_missing_raw_data_becomes_empty_dict(self):
        item = make_item()
        del item["raw_data"]
        out = self.pipeline.process_item(item, self.spider)
        self.assertEqual(out["raw_data"], {})

    def test_permit_items_pass_through(self):
        permit = PermitItem(permit_number="1", raw_data={"phone": PHONE})
        out = self.pipeline.process_item(permit, self.spider)
        self.assertIs(out, permit)
        self.assertEqual(out["raw_data"], {"phone": PHONE})


class ContentHashTest(unittest.TestCase):
    def setUp(self):
        self.pipeline = NormalizePipeline()
        self.spider = make_spider()

    def _hash(self, **overrides):
        return self.pipeline.process_item(make_item(**overrides), self.spider)["_content_hash"]

    def test_same_content_same_hash(self):
        self.assertEqual(self._hash(), self._hash())

    def test_price_change_changes_hash(self):
        self.assertNotEqual(self._hash(), self._hash(price="110000"))

    def test_description_change_changes_hash(self):
        self.assertNotEqual(self._hash(), self._hash(description="Visai kitas tekstas"))

    def test_scraped_at_does_not_change_hash(self):
        self.assertEqual(self._hash(), self._hash(scraped_at="2026-11-16T10:00:00+00:00"))


class PrecisionFromNominatimTest(unittest.TestCase):
    def test_by_place_rank(self):
        self.assertEqual(precision_from_nominatim({"place_rank": 30}), "exact")
        self.assertEqual(precision_from_nominatim({"place_rank": 26}), "street")
        self.assertEqual(precision_from_nominatim({"place_rank": 27}), "street")
        self.assertEqual(precision_from_nominatim({"place_rank": 19}), "city")
        self.assertEqual(precision_from_nominatim({"place_rank": 16}), "city")

    def test_by_class_when_rank_missing(self):
        self.assertEqual(precision_from_nominatim({"class": "building", "type": "house"}), "exact")
        road = {"class": "highway", "type": "residential"}
        self.assertEqual(precision_from_nominatim(road), "street")
        self.assertEqual(precision_from_nominatim({"class": "place", "type": "village"}), "city")

    def test_unknown_is_city(self):
        self.assertEqual(precision_from_nominatim({}), "city")


class GeocodePrecisionTest(unittest.TestCase):
    def setUp(self):
        self.pipeline = GeocodePipeline()
        self.spider = make_spider()

    def test_source_coordinates_are_exact(self):
        out = self.pipeline.process_item(make_item(), self.spider)
        self.assertEqual(out["location_precision"], "exact")

    def _geocode(self, payload=None, error=None):
        item = make_item()
        del item["latitude"]
        del item["longitude"]
        response = MagicMock()
        response.json.return_value = payload if payload is not None else []
        with patch("realestate_spiders.pipelines.requests.get") as get:
            if error:
                get.side_effect = error
            else:
                get.return_value = response
            return self.pipeline.process_item(item, self.spider)

    def test_nominatim_street_hit(self):
        out = self._geocode([{"lat": "55.9", "lon": "21.2", "place_rank": 26}])
        self.assertEqual(out["location_precision"], "street")
        self.assertEqual(out["latitude"], 55.9)

    def test_nominatim_house_hit(self):
        out = self._geocode([{"lat": "55.9", "lon": "21.2", "place_rank": 30}])
        self.assertEqual(out["location_precision"], "exact")

    def test_nominatim_village_hit(self):
        out = self._geocode([{"lat": "55.9", "lon": "21.2", "place_rank": 19}])
        self.assertEqual(out["location_precision"], "city")

    def test_city_centre_fallback_is_city(self):
        out = self._geocode(error=requests.RequestException("down"))
        self.assertEqual(out["location_precision"], "city")
        self.assertEqual((out["latitude"], out["longitude"]), (55.8835, 21.2420))

    def test_no_result_falls_back_to_city(self):
        out = self._geocode([])
        self.assertEqual(out["location_precision"], "city")

    def test_unknown_place_still_dropped(self):
        item = make_item(address="Nežinomas kaimas", city="Nežinomas")
        del item["latitude"]
        del item["longitude"]
        with patch(
            "realestate_spiders.pipelines.requests.get",
            side_effect=requests.RequestException("down"),
        ):
            with self.assertRaises(DropItem):
                self.pipeline.process_item(item, self.spider)


def prepared_item(**overrides):
    """An item as it reaches DjangoWritePipeline."""
    spider = make_spider()
    item = ScrubPipeline().process_item(make_item(**overrides), spider)
    item = NormalizePipeline().process_item(item, spider)
    item["location_precision"] = "exact"
    return item


class WritePipelineTest(unittest.TestCase):
    """The pipeline is thin: it builds Listing fields and hands them to store.save_scraped
    (tested against a real database in backend apps/listings/tests/test_store.py)."""

    def setUp(self):
        self.spider = make_spider()
        patcher = patch("realestate_spiders.pipelines.store.save_scraped")
        self.save = patcher.start()
        self.addCleanup(patcher.stop)
        self.save.return_value = (MagicMock(pk=1, title="Namas"), "created")

    def _fields(self):
        return self.save.call_args.args[0]

    def test_outcomes_are_counted_for_the_run_record(self):
        pipeline = DjangoWritePipeline()
        for outcome in ("created", "updated", "updated", "unchanged"):
            self.save.return_value = (MagicMock(pk=1, title="Namas"), outcome)
            pipeline.process_item(prepared_item(), self.spider)
        stats = self.spider.crawler.stats
        self.assertEqual(stats.get_value("nt/items_new"), 1)
        self.assertEqual(stats.get_value("nt/items_updated"), 2)
        self.assertEqual(stats.get_value("nt/items_unchanged"), 1)

    def test_fields_are_listing_columns(self):
        item = prepared_item()
        DjangoWritePipeline().process_item(item, self.spider)

        fields = self._fields()
        self.assertEqual(fields["source"], "domoplius")
        self.assertEqual(fields["source_id"], "123")
        self.assertEqual(fields["source_url"], item["url"])
        self.assertEqual(fields["content_hash"], item["_content_hash"])
        self.assertEqual(fields["description_raw"], item["description"])
        self.assertEqual(fields["price"], 120000.0)
        self.assertEqual(fields["address_raw"], "Kretinga")
        self.assertEqual(fields["address_key"], "kretinga||")
        self.assertEqual(fields["location_precision"], "exact")
        self.assertEqual((fields["location"].x, fields["location"].y), (21.24, 55.88))
        self.assertEqual(fields["scraped_at"].isoformat(), "2026-11-15T10:00:00+00:00")
        self.assertNotIn("description", fields)  # the store derives it from description_raw

    def test_run_id_comes_from_the_crawl_setting(self):
        crawler = MagicMock()
        crawler.settings.getint.return_value = 42
        pipeline = DjangoWritePipeline.from_crawler(crawler)
        crawler.settings.getint.assert_called_once_with(RUN_ID_SETTING, 0)

        pipeline.process_item(prepared_item(), self.spider)
        self.assertEqual(self.save.call_args.kwargs, {"run_id": 42})

    def test_hand_started_crawl_has_no_run(self):
        crawler = MagicMock()
        crawler.settings.getint.return_value = 0
        DjangoWritePipeline.from_crawler(crawler).process_item(prepared_item(), self.spider)
        self.assertEqual(self.save.call_args.kwargs, {"run_id": None})

    def test_raw_data_never_carries_contact_data_into_the_row(self):
        item = prepared_item(raw_data={"contact": {"phone": PHONE}, "k": "v"})
        DjangoWritePipeline().process_item(item, self.spider)
        self.assertEqual(self._fields()["raw_data"], {"k": "v"})

    def test_values_are_cut_to_their_columns(self):
        item = prepared_item(title="N" * 900, city="K" * 300)
        DjangoWritePipeline().process_item(item, self.spider)
        self.assertEqual(len(self._fields()["title"]), 500)
        self.assertEqual(len(self._fields()["city"]), 100)

    def test_other_items_pass_through(self):
        permit = PermitItem(permit_number="1")
        self.assertIs(DjangoWritePipeline().process_item(permit, self.spider), permit)
        self.save.assert_not_called()


def normalized(**overrides):
    spider = make_spider()
    item = NormalizePipeline().process_item(make_item(**overrides), spider)
    return item, spider.crawler.stats


class NormalizePipelineTest(unittest.TestCase):
    def test_numbers_become_the_one_schema(self):
        item, _ = normalized(
            price="1.250.000 €",
            area_sqm="134,5 m²",
            plot_area_ares="0,25 ha",
            rooms="3 kamb.",
            year_built="2024 m.",
            total_floors="2",
            currency="€",
        )
        self.assertEqual(item["price"], 1250000.0)
        self.assertEqual(item["area_sqm"], 134.5)
        self.assertEqual(item["plot_area_ares"], 25.0)
        self.assertEqual(item["rooms"], 3)
        self.assertEqual(item["year_built"], 2024)
        self.assertEqual(item["total_floors"], 2)
        self.assertEqual(item["currency"], "EUR")

    def test_bad_values_become_none_and_are_counted_but_the_ad_stays(self):
        item, stats = normalized(price="sutartinė", area_sqm="0", rooms="daug", year_built=1066)
        self.assertIsNone(item["price"])
        self.assertIsNone(item["area_sqm"])
        self.assertIsNone(item["rooms"])
        self.assertIsNone(item["year_built"])
        for field in ("price", "area_sqm", "rooms", "year_built"):
            self.assertEqual(stats.get_value(f"nt/normalize/{field}_rejected"), 1, field)

    def test_missing_values_are_not_rejections(self):
        item, stats = normalized(price=None)
        self.assertIsNone(item["price"])
        self.assertEqual(stats.values, {})

    def test_property_and_listing_types_become_choices(self):
        item, _ = normalized(property_type="Kotedžas", listing_type="Pardavimas")
        self.assertEqual((item["property_type"], item["listing_type"]), ("house", "sale"))

    def test_unknown_property_type_drops_the_ad_with_a_reason(self):
        spider = make_spider()
        with self.assertRaisesRegex(DropItem, "Unknown property type: garažas"):
            NormalizePipeline().process_item(make_item(property_type="garažas"), spider)
        self.assertEqual(spider.crawler.stats.get_value("nt/normalize/property_type_rejected"), 1)

    def test_unknown_listing_type_drops_the_ad(self):
        with self.assertRaisesRegex(DropItem, "Unknown listing type"):
            NormalizePipeline().process_item(make_item(listing_type="mainai"), make_spider())

    def test_url_is_canonical_and_the_id_stable(self):
        item, _ = normalized(url="https://domoplius.lt/skelbimai/namas-123.html?utm_source=fb#x")
        self.assertEqual(item["url"], "https://domoplius.lt/skelbimai/namas-123.html")
        self.assertEqual(item["source_id"], "123")

    def test_tracking_parameters_do_not_make_a_second_ad(self):
        a, _ = normalized(url="https://x.lt/skelbimas/namas-kretingoje?utm_campaign=1")
        b, _ = normalized(url="https://x.lt/skelbimas/namas-kretingoje?fbclid=2#foto")
        self.assertEqual(a["source_id"], b["source_id"])
        self.assertEqual(a["_content_hash"], b["_content_hash"])

    def test_spider_id_is_kept(self):
        item, _ = normalized(source_id="ID-77")
        self.assertEqual(item["source_id"], "ID-77")

    def test_photos_are_absolute_unique_and_counted(self):
        item, stats = normalized(
            photo_urls=["/foto/1.jpg", "https://img.lt/2.jpg", "/foto/1.jpg", "data:x", ""]
        )
        self.assertEqual(
            item["photo_urls"], ["https://domoplius.lt/foto/1.jpg", "https://img.lt/2.jpg"]
        )
        self.assertEqual(stats.get_value("nt/normalize/photo_urls_rejected"), 1)

    def test_missing_photos_become_an_empty_list(self):
        item, _ = normalized()
        self.assertEqual(item["photo_urls"], [])

    def test_coordinates_outside_lithuania_are_removed_for_the_geocoder(self):
        item, stats = normalized(latitude=0.0, longitude=0.0, location_precision="exact")
        for field in ("latitude", "longitude", "location_precision"):
            self.assertNotIn(field, item)
        self.assertEqual(stats.get_value("nt/normalize/coordinates_rejected"), 1)

    def test_string_coordinates_inside_lithuania_become_floats(self):
        item, _ = normalized(latitude="55.88", longitude="21.24")
        self.assertEqual((item["latitude"], item["longitude"]), (55.88, 21.24))

    def test_address_key_is_added(self):
        item, _ = normalized(address="Kretingos r. sav., Kretingoje, Trakų g. 5", city="")
        self.assertEqual(item["address_key"], "kretinga|traku|5")

    def test_item_contract_for_the_later_pipelines(self):
        item, _ = normalized()
        for field in ("latitude", "longitude", "_content_hash", "scraped_at", "address_key"):
            self.assertIn(field, item)
        del item["scraped_at"]
        again = NormalizePipeline().process_item(item, make_spider())
        self.assertTrue(again["scraped_at"])

    def test_lithuania_box_matches_the_spiders_box(self):
        self.assertEqual(normalize.LT_LAT, fields.LT_LAT)
        self.assertEqual(normalize.LT_LON, fields.LT_LON)

    def test_number_format_does_not_change_the_hash(self):
        a, _ = normalized(price="120000")
        b, _ = normalized(price=120000.0)
        c, _ = normalized(price="120 000 €")
        self.assertEqual(a["_content_hash"], b["_content_hash"])
        self.assertEqual(a["_content_hash"], c["_content_hash"])


class ValidatePipelineTest(unittest.TestCase):
    def test_missing_required_field(self):
        with self.assertRaisesRegex(DropItem, "Missing required field: title"):
            ValidatePipeline().process_item(make_item(title=""), make_spider())

    def test_url_must_be_http(self):
        with self.assertRaisesRegex(DropItem, "Not an http"):
            ValidatePipeline().process_item(make_item(url="/skelbimai/1.html"), make_spider())

    def test_good_item_passes(self):
        item = make_item()
        self.assertIs(ValidatePipeline().process_item(item, make_spider()), item)


class PermitItemTest(unittest.TestCase):
    def test_pipeline_internal_fields_are_declared(self):
        item = PermitItem(permit_number="1", source_url="https://example.lt/1")
        item["_plot_id"] = 5
        item["_plot_centroid"] = "POINT (21 55)"
        item["_applicant_id"] = 9
        self.assertEqual(item["_plot_id"], 5)
        self.assertEqual(item["_applicant_id"], 9)

    def test_match_plot_found_sets_fields(self):
        plot = MagicMock(id=11)
        plot.geometry.centroid = "CENTROID"
        with patch("apps.cadastre.models.CadastralPlot") as Plot:
            Plot.DoesNotExist = type("DoesNotExist", (Exception,), {})
            Plot.objects.get.return_value = plot
            item = PermitItem(permit_number="1", cadastral_number="4400-1")
            out = PermitMatchPlotPipeline().process_item(item, make_spider())
        self.assertEqual(out["_plot_id"], 11)
        self.assertEqual(out["_plot_centroid"], "CENTROID")

    def test_match_plot_missing_sets_none_without_keyerror(self):
        with patch("apps.cadastre.models.CadastralPlot") as Plot:
            Plot.DoesNotExist = type("DoesNotExist", (Exception,), {})
            Plot.objects.get.side_effect = Plot.DoesNotExist
            item = PermitItem(permit_number="1", cadastral_number="4400-1")
            out = PermitMatchPlotPipeline().process_item(item, make_spider())
        self.assertIsNone(out["_plot_id"])

    def test_match_developer_by_company_code(self):
        dev = MagicMock(id=3)
        with patch("apps.developers.models.Developer") as Dev:
            Dev.DoesNotExist = type("DoesNotExist", (Exception,), {})
            Dev.objects.get.return_value = dev
            item = PermitItem(permit_number="1", applicant_name="UAB Statyba 123456789")
            out = PermitMatchDeveloperPipeline().process_item(item, make_spider())
        self.assertEqual(out["_applicant_id"], 3)

    def test_match_developer_without_match_sets_none(self):
        with patch("apps.developers.models.Developer") as Dev:
            Dev.objects.filter.return_value.__getitem__.return_value = []
            item = PermitItem(permit_number="1", applicant_name="UAB Niekas")
            out = PermitMatchDeveloperPipeline().process_item(item, make_spider())
        self.assertIsNone(out["_applicant_id"])


if __name__ == "__main__":
    unittest.main()
