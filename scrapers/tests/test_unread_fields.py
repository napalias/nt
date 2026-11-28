"""A field the spider could not read is left out of what the store gets (rev-ingest F5).

The store keeps a held row's value for a field the sighting does not carry and logs nothing
for it (backend apps/listings/tests/test_store_unread.py). So the pipelines must leave out
what was not read, and pass only what was: a price the parser rejected or the page did not
give is left out, so it never writes a price-history row; "Kaina sutartinė" is the page saying
there is no price, so it is passed as None and recorded as the seller's change.

The saved pages show what each spider emits when its price selector misses: None, the same
as for a page whose price is "Kaina sutartinė" (most spiders read the price with `number()`),
so only the text, where a spider passes it, can tell the two apart.

Run inside the scraper image (stdlib unittest): bash scripts/wt.sh scrapers python -m unittest
tests.test_unread_fields. No network, no database.
"""

import unittest
from unittest.mock import MagicMock, patch

from spider_helpers import run_pipelines
from test_pipelines import make_item, make_spider
from test_spider_alio import detail_item as alio_item
from test_spider_capital import detail_item as capital_item
from test_spider_kretingosskelbimai import detail_item as kretingosskelbimai_item
from test_spider_pamario_nt import detail_item as pamario_item
from test_spider_pamario_nt import detail_markup as pamario_markup
from test_spider_realu import detail_item as realu_item
from test_spider_skelbiu import detail_item as skelbiu_item

from realestate_spiders.pipelines import DjangoWritePipeline, NormalizePipeline, ScrubPipeline

# Always handed to the store: identity, the hashed text, the pin, the sighting, the reserved
# flag (a reservation that ends is the missing badge).
ALWAYS = {
    "source",
    "source_id",
    "source_url",
    "content_hash",
    "title",
    "property_type",
    "listing_type",
    "currency",
    "address_raw",
    "location",
    "location_precision",
    "is_reserved",
    "scraped_at",
    "raw_data",
}


def normalized(**overrides):
    spider = make_spider()
    item = ScrubPipeline().process_item(make_item(**overrides), spider)
    return NormalizePipeline().process_item(item, spider), spider.crawler.stats


def write_fields(item) -> dict:
    """What DjangoWritePipeline hands the store for a normalized item (pinned, as after
    GeocodePipeline)."""
    item.setdefault("latitude", 55.88)
    item.setdefault("longitude", 21.24)
    item.setdefault("location_precision", "street")
    with patch("realestate_spiders.pipelines.store.save_scraped") as save:
        save.return_value = (MagicMock(pk=1, title="Namas"), "updated")
        DjangoWritePipeline().process_item(item, make_spider())
    return save.call_args.args[0]


class PriceTest(unittest.TestCase):
    def test_a_price_the_parser_rejects_is_left_out_and_counted(self) -> None:
        for raw in ("kaina keisis", "5 €", "999999999 €"):
            item, stats = normalized(price=raw)
            self.assertNotIn("price", item, raw)
            self.assertNotIn("price", write_fields(item), raw)
            self.assertEqual(stats.get_value("nt/normalize/price_rejected"), 1, raw)

    def test_a_price_the_spider_did_not_give_is_left_out(self) -> None:
        for raw in (None, ""):
            item, stats = normalized(price=raw)
            self.assertNotIn("price", write_fields(item), raw)
            self.assertIsNone(stats.get_value("nt/normalize/price_rejected"), raw)
        item, _ = normalized()
        del item["price"]
        self.assertNotIn("price", write_fields(item))

    def test_a_negotiable_price_is_the_page_saying_there_is_none(self) -> None:
        for raw in ("Kaina sutartinė", "Sutartinė kaina", "kaina: SUTARTINE"):
            item, stats = normalized(price=raw)
            self.assertIsNone(item["price"], raw)
            fields = write_fields(item)
            self.assertIn("price", fields, raw)
            self.assertIsNone(fields["price"], raw)
            self.assertIsNone(stats.get_value("nt/normalize/price_rejected"), raw)

    def test_a_read_price_is_passed(self) -> None:
        item, _ = normalized(price="120 000 €")
        self.assertEqual(write_fields(item)["price"], 120000.0)

    def test_the_content_hash_is_what_it_was(self) -> None:
        # Before this change every one of these hashed with a blank price.
        hashes = {
            normalized(price=raw)[0]["_content_hash"]
            for raw in (None, "", "kaina keisis", "Kaina sutartinė")
        }
        self.assertEqual(len(hashes), 1)


class OtherFieldsTest(unittest.TestCase):
    def test_numbers_not_read_are_left_out(self) -> None:
        item, _ = normalized(
            area_sqm="0", plot_area_ares=None, rooms="daug", year_built=1066, floor=None
        )
        fields = write_fields(item)
        for name in ("area_sqm", "plot_area_ares", "rooms", "year_built", "floor", "total_floors"):
            self.assertNotIn(name, fields)

    def test_numbers_read_are_passed(self) -> None:
        item, _ = normalized(area_sqm="134,5 m²", rooms="3", floor="1", total_floors="2")
        fields = write_fields(item)
        self.assertEqual(
            (fields["area_sqm"], fields["rooms"], fields["floor"], fields["total_floors"]),
            (134.5, 3, 1, 2),
        )

    def test_an_empty_description_is_left_out(self) -> None:
        for raw in ("", "   ", None):
            item, _ = normalized(description=raw)
            self.assertNotIn("description_raw", write_fields(item), raw)
        item, _ = normalized(description="Geras namas.")
        self.assertEqual(write_fields(item)["description_raw"], "Geras namas.")

    def test_blank_texts_and_no_photos_are_left_out(self) -> None:
        names = (
            "building_type",
            "heating_type",
            "energy_class",
            "cadastral_number",
            "municipality",
            "district",
        )
        item, _ = normalized(**dict.fromkeys(names, ""), photo_urls=[])
        fields = write_fields(item)
        for name in [*names, "photo_urls", "land_purpose", "utilities", "is_new_construction"]:
            self.assertNotIn(name, fields)
        self.assertTrue(ALWAYS <= set(fields), ALWAYS - set(fields))

    def test_texts_read_are_passed(self) -> None:
        item, _ = normalized(
            building_type="brick",
            heating_type="Dujinis",
            energy_class="A+",
            cadastral_number="5520-0001-0001",
            municipality="Kretingos r. sav.",
            district="Centras",
            photo_urls=["https://img.lt/1.jpg"],
        )
        fields = write_fields(item)
        self.assertEqual(fields["energy_class"], "A+")
        self.assertEqual(fields["cadastral_number"], "5520-0001-0001")
        self.assertEqual(fields["photo_urls"], ["https://img.lt/1.jpg"])

    def test_a_city_and_key_that_cannot_be_told_are_left_out(self) -> None:
        item, _ = normalized(address="Kretinga", city="")
        item["city"], item["address_key"] = "", ""
        fields = write_fields(item)
        self.assertNotIn("city", fields)
        self.assertNotIn("address_key", fields)

    def test_utilities_are_passed_only_when_the_page_had_the_field(self) -> None:
        item, _ = normalized(raw_data={"features": ["Vandentiekis"]})
        self.assertEqual(write_fields(item)["utilities"], ["water"])
        item, _ = normalized(raw_data={"features": []})
        self.assertEqual(write_fields(item)["utilities"], [])
        item, _ = normalized(raw_data={"k": "v"})
        self.assertNotIn("utilities", write_fields(item))

    def test_a_land_purpose_is_passed_only_when_read(self) -> None:
        item, _ = normalized(raw_data={"land_purpose": "Namų valda"})
        self.assertEqual(write_fields(item)["land_purpose"], "house_plot")

    def test_the_new_build_flag_is_passed_only_when_set(self) -> None:
        item, _ = normalized()
        self.assertNotIn("is_new_construction", write_fields(item))
        for flag in (True, False):
            item, _ = normalized(is_new_construction=flag)
            self.assertIs(write_fields(item)["is_new_construction"], flag)

    def test_the_reserved_flag_is_always_passed(self) -> None:
        item, _ = normalized()
        self.assertIs(write_fields(item)["is_reserved"], False)


def renamed(old: str, new: str):
    """A markup change that makes one selector miss."""

    def edit(markup: str) -> str:
        assert old in markup, old
        return markup.replace(old, new)

    return edit


def through_pipelines(item) -> dict:
    return write_fields(run_pipelines(make_spider(), item))


class SavedPagesTest(unittest.TestCase):
    """Each spider's saved page with its price selector made to miss."""

    def test_a_missed_price_selector_never_reaches_the_store(self) -> None:
        def alio(markup: str) -> str:
            markup = renamed('name="og:price"', 'name="og:other"')(markup)
            return renamed("av2-price__main", "av2-price__other")(markup)

        missed = {
            "skelbiu": skelbiu_item(edit=renamed('class="price"', 'class="price-new"')),
            "realu": realu_item(mutate=renamed('class="price"', 'class="price-new"')),
            "capital": capital_item(
                mutate=renamed('class="realty-price-info"', 'class="realty-price"')
            ),
            "kretingosskelbimai": kretingosskelbimai_item(
                mutate=renamed('<span class="price">', '<span class="price-new">')
            ),
            "pamario_nt": pamario_item(
                renamed('class="obj_price"', 'class="obj-price"')(pamario_markup())
            ),
            "alio": alio_item(edit=alio),
        }
        for name, item in missed.items():
            self.assertIsNone(item.get("price"), name)  # what the spider emits on a miss
            self.assertNotIn("price", through_pipelines(item), name)

    def test_the_saved_prices_still_reach_the_store(self) -> None:
        read = {
            "skelbiu": skelbiu_item(),
            "realu": realu_item(),
            "capital": capital_item(),
            "kretingosskelbimai": kretingosskelbimai_item(),
            "pamario_nt": pamario_item(),
            "alio": alio_item(),
        }
        for name, item in read.items():
            self.assertGreater(through_pipelines(item)["price"], 1000, name)

    def test_a_missed_description_selector_never_blanks_the_stored_text(self) -> None:
        item = skelbiu_item(edit=renamed('<div class="description">', '<div class="about">'))
        self.assertEqual(item.get("description") or "", "")
        self.assertNotIn("description_raw", through_pipelines(item))


if __name__ == "__main__":
    unittest.main()
