"""store.save_scraped and the scan-side fields of round three: the reserved flag, land purpose
and utilities as first-class columns, the unchanged rule over the columns the content hash does
not cover, and the change log (ListingChange) against a real test database."""

from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

import pytest
from django.utils import timezone
from model_bakery import baker

from apps.listings import store
from apps.listings.models import Listing, ListingChange, PriceChange, ScrapeRun
from apps.listings.store import _text_excerpts, save_scraped
from apps.listings.tests.test_store import fields

pytestmark = pytest.mark.django_db


def scan(**overrides):
    """A sighting as the pipelines now build it: the three round-three fields included."""
    data = fields(is_reserved=False, land_purpose="", utilities=[])
    data.update(overrides)
    return data


def changes(listing):
    return list(
        ListingChange.objects.filter(listing=listing)
        .order_by("pk")
        .values_list("field", "old_value", "new_value")
    )


class TestContract:
    def test_the_three_fields_are_scraped_fields(self):
        assert {"is_reserved", "land_purpose", "utilities"} <= store.SCRAPED_FIELDS

    @pytest.mark.parametrize(
        "bad",
        [
            {"is_reserved": "yes"},
            {"is_reserved": 1},
            {"land_purpose": "Namų valda"},
            {"land_purpose": None},
            {"utilities": ["Elektra"]},
            {"utilities": "electricity"},
            {"utilities": None},
        ],
    )
    def test_values_outside_the_codes_are_refused(self, bad):
        with pytest.raises(ValueError):
            save_scraped(scan(**bad), run_id=None)
        assert not Listing.objects.exists()

    def test_the_new_columns_are_written_on_create(self):
        listing, outcome = save_scraped(
            scan(
                property_type="plot",
                is_reserved=True,
                land_purpose="house_plot",
                utilities=["electricity", "water"],
                raw_data={"availability": "reserved", "land_purpose": "Namų valda"},
            ),
            run_id=None,
        )
        assert outcome == "created"
        listing.refresh_from_db()
        assert listing.is_reserved is True
        assert listing.land_purpose == "house_plot"
        assert listing.utilities == ["electricity", "water"]

    def test_the_first_save_records_no_change(self):
        save_scraped(scan(), run_id=None)
        assert not ListingChange.objects.exists()

    def test_an_old_caller_without_the_fields_leaves_the_columns_alone(self):
        listing, _ = save_scraped(scan(is_reserved=True), run_id=None)
        _, outcome = save_scraped(fields(content_hash="hash-2", title="Kitas"), run_id=None)
        assert outcome == "updated"
        listing.refresh_from_db()
        assert listing.is_reserved is True


class TestReservation:
    """The pipeline hashes a reservation, so a real one starting or ending also changes the
    hash. These keep the hash fixed on purpose: the store alone must not keep a stale flag."""

    def test_a_reservation_starting_is_written_and_logged(self):
        run = baker.make(ScrapeRun, spider="domoplius", started_at=timezone.now())
        listing, _ = save_scraped(scan(), run_id=None)

        _, outcome = save_scraped(
            scan(is_reserved=True, raw_data={"availability": "reserved"}), run_id=run.pk
        )

        assert outcome == "updated"
        listing.refresh_from_db()
        assert listing.is_reserved is True
        assert changes(listing) == [("is_reserved", "ne", "taip")]
        assert ListingChange.objects.get().scrape_run == run

    def test_a_reservation_ending_is_written_and_logged(self):
        listing, _ = save_scraped(
            scan(is_reserved=True, raw_data={"availability": "reserved"}), run_id=None
        )

        _, outcome = save_scraped(scan(is_reserved=False, raw_data={}), run_id=None)

        assert outcome == "updated"
        listing.refresh_from_db()
        assert listing.is_reserved is False
        assert changes(listing) == [("is_reserved", "taip", "ne")]

    def test_a_reservation_that_goes_on_is_an_unchanged_sighting(self):
        reserved = scan(is_reserved=True, raw_data={"availability": "reserved"})
        listing, _ = save_scraped(reserved, run_id=None)
        _, outcome = save_scraped(reserved, run_id=None)
        assert outcome == "unchanged"
        listing.refresh_from_db()
        assert listing.is_reserved is True
        assert not ListingChange.objects.exists()

    def test_a_stale_column_is_fixed_without_a_change_row(self):
        # Stored reserved before the column existed: raw_data says so, the column does not.
        listing, _ = save_scraped(
            scan(is_reserved=True, raw_data={"availability": "reserved"}), run_id=None
        )
        Listing.objects.filter(pk=listing.pk).update(is_reserved=False)

        _, outcome = save_scraped(
            scan(is_reserved=True, raw_data={"availability": "reserved"}), run_id=None
        )

        assert outcome == "updated"
        listing.refresh_from_db()
        assert listing.is_reserved is True
        assert not ListingChange.objects.exists()  # the portal did not change: we caught up


class TestLandFields:
    def plot(self, **overrides):
        data = {
            "property_type": "plot",
            "land_purpose": "house_plot",
            "utilities": ["electricity"],
            "raw_data": {
                "land_purpose": "Namų valda",
                "features": ["Elektra"],
                "utilities": ["Elektra"],
            },
        }
        data.update(overrides)
        return scan(**data)

    def test_a_purpose_change_is_logged_with_its_labels(self):
        listing, _ = save_scraped(self.plot(), run_id=None)
        _, outcome = save_scraped(
            self.plot(
                land_purpose="agricultural",
                raw_data={"land_purpose": "Žemės ūkio", "features": ["Elektra"]},
            ),
            run_id=None,
        )
        assert outcome == "updated"
        listing.refresh_from_db()
        assert listing.land_purpose == "agricultural"
        assert changes(listing) == [("land_purpose", "Namų valda", "Žemės ūkio")]

    def test_a_utility_added_is_logged_with_its_labels(self):
        listing, _ = save_scraped(self.plot(), run_id=None)
        _, outcome = save_scraped(
            self.plot(
                utilities=["electricity", "water"],
                raw_data={"land_purpose": "Namų valda", "features": ["Elektra", "Vanduo"]},
            ),
            run_id=None,
        )
        assert outcome == "updated"
        listing.refresh_from_db()
        assert listing.utilities == ["electricity", "water"]
        assert changes(listing) == [("utilities", "Elektra", "Elektra, Vanduo")]

    def test_the_order_of_utilities_is_not_a_change(self):
        data = self.plot(
            utilities=["water", "electricity"],
            raw_data={"land_purpose": "Namų valda", "features": ["Vanduo", "Elektra"]},
        )
        save_scraped(data, run_id=None)
        _, outcome = save_scraped({**data, "utilities": ["electricity", "water"]}, run_id=None)
        assert outcome == "unchanged"
        assert not ListingChange.objects.exists()

    def test_columns_never_filled_are_filled_without_a_change_row(self):
        # A row written before the columns existed and not backfilled: the stored raw_data
        # already says what the new sighting says.
        listing, _ = save_scraped(self.plot(), run_id=None)
        Listing.objects.filter(pk=listing.pk).update(land_purpose="", utilities=[])

        _, outcome = save_scraped(self.plot(), run_id=None)

        assert outcome == "updated"  # same hash, but the columns were behind
        listing.refresh_from_db()
        assert (listing.land_purpose, listing.utilities) == ("house_plot", ["electricity"])
        assert not ListingChange.objects.exists()

    def test_a_field_the_spider_did_not_read_before_is_not_a_change(self):
        listing, _ = save_scraped(
            self.plot(land_purpose="", utilities=[], raw_data={}), run_id=None
        )
        _, outcome = save_scraped(self.plot(), run_id=None)
        assert outcome == "updated"
        listing.refresh_from_db()
        assert listing.land_purpose == "house_plot"
        assert not ListingChange.objects.exists()

    def test_a_purpose_that_disappears_is_logged(self):
        listing, _ = save_scraped(self.plot(), run_id=None)
        save_scraped(self.plot(land_purpose="", raw_data={"features": ["Elektra"]}), run_id=None)
        assert changes(listing) == [("land_purpose", "Namų valda", "")]


class TestChangeLog:
    @pytest.mark.parametrize(
        ("overrides", "row"),
        [
            (
                {"title": "Namas Kretingoje su pirtimi"},
                ("title", "Namas Kretingoje", "Namas Kretingoje su pirtimi"),
            ),
            ({"area_sqm": 120.5}, ("area_sqm", "100 m²", "120,5 m²")),
            ({"area_sqm": None}, ("area_sqm", "100 m²", "")),
            ({"plot_area_ares": 12.01}, ("plot_area_ares", "8,5 a", "12,01 a")),
            ({"rooms": 5}, ("rooms", "4", "5")),
            ({"rooms": None}, ("rooms", "4", "")),
            ({"year_built": 1998}, ("year_built", "2024", "1998")),
            (
                {"address_raw": "Kretingos r. sav., Kretingoje, Trakų g. 7"},
                (
                    "address_raw",
                    "Kretingos r. sav., Kretingoje, Trakų g. 5",
                    "Kretingos r. sav., Kretingoje, Trakų g. 7",
                ),
            ),
            (
                {"photo_urls": [f"https://img.example.lt/{n}.jpg" for n in range(8)]},
                ("photo_urls", "1", "8"),
            ),
            ({"property_type": "cottage"}, ("property_type", "Namas", "Sodyba")),
            (
                {"description_raw": "Geras namas. Naujas stogas."},
                ("description", "Geras namas.", "Geras namas. Naujas stogas."),
            ),
        ],
    )
    def test_one_row_per_changed_field_in_a_readable_format(self, overrides, row):
        listing, _ = save_scraped(scan(), run_id=None)
        _, outcome = save_scraped(scan(content_hash="hash-2", **overrides), run_id=None)
        assert outcome == "updated"
        assert changes(listing) == [row]

    def test_several_fields_make_several_rows_with_one_time_and_run(self):
        run = baker.make(ScrapeRun, spider="domoplius", started_at=timezone.now())
        listing, _ = save_scraped(scan(), run_id=None)
        save_scraped(
            scan(content_hash="hash-2", title="Kitas", rooms=6, year_built=2001), run_id=run.pk
        )
        rows = list(ListingChange.objects.filter(listing=listing))
        assert sorted(r.field for r in rows) == ["rooms", "title", "year_built"]
        assert {r.scrape_run_id for r in rows} == {run.pk}
        assert len({r.changed_at for r in rows}) == 1

    def test_the_price_is_not_in_the_change_log(self):
        listing, _ = save_scraped(scan(), run_id=None)
        save_scraped(scan(content_hash="hash-2", price=110000), run_id=None)
        assert PriceChange.objects.filter(listing=listing).count() == 2
        assert not ListingChange.objects.exists()

    def test_a_rescan_with_no_change_writes_nothing(self):
        listing, _ = save_scraped(scan(), run_id=None)
        for _ in range(2):
            _, outcome = save_scraped(scan(), run_id=None)
            assert outcome == "unchanged"
        assert not ListingChange.objects.exists()

    def test_formatting_only_is_not_a_change(self):
        listing, _ = save_scraped(scan(), run_id=None)
        _, outcome = save_scraped(
            scan(
                content_hash="hash-2",  # the hash sees the new spelling
                title="NAMAS  kretingoje",
                description_raw="Geras\n\n  namas .",
                address_raw="Kretingos r. sav. , Kretingoje,  Trakų g. 5",
                area_sqm="100.00",
            ),
            run_id=None,
        )
        assert outcome == "updated"
        assert not ListingChange.objects.exists()
        listing.refresh_from_db()
        assert listing.title == "NAMAS  kretingoje"  # the row still takes the portal's spelling

    def test_same_photo_count_with_new_urls_is_unchanged(self):
        save_scraped(scan(), run_id=None)
        _, outcome = save_scraped(scan(photo_urls=["https://cdn.example.lt/a.jpg"]), run_id=None)
        assert outcome == "unchanged"
        assert not ListingChange.objects.exists()

    def test_a_photo_count_change_alone_rewrites_the_row(self):
        listing, _ = save_scraped(scan(), run_id=None)
        photos = [f"https://img.example.lt/{n}.jpg" for n in range(5)]
        _, outcome = save_scraped(scan(photo_urls=photos), run_id=None)
        assert outcome == "updated"
        listing.refresh_from_db()
        assert listing.photo_urls == photos
        assert changes(listing) == [("photo_urls", "1", "5")]

    def test_a_build_year_change_alone_rewrites_the_row(self):
        listing, _ = save_scraped(scan(), run_id=None)
        _, outcome = save_scraped(scan(year_built=2020), run_id=None)
        assert outcome == "updated"
        assert changes(listing) == [("year_built", "2024", "2020")]

    def test_an_ad_that_comes_back_changed_is_logged(self):
        listing, _ = save_scraped(scan(), run_id=None)
        Listing.objects.filter(pk=listing.pk).update(
            is_active=False, inactive_since=timezone.now() - timedelta(days=3)
        )
        _, outcome = save_scraped(scan(title="Grįžęs namas"), run_id=None)
        assert outcome == "updated"
        assert changes(listing) == [("title", "Namas Kretingoje", "Grįžęs namas")]

    def test_the_rows_are_written_in_the_update_transaction(self):
        listing, _ = save_scraped(scan(), run_id=None)
        with (
            patch.object(ListingChange.objects, "bulk_create", side_effect=RuntimeError("db")),
            pytest.raises(RuntimeError),
        ):
            save_scraped(scan(content_hash="hash-2", title="Kitas"), run_id=None)
        listing.refresh_from_db()
        assert listing.title == "Namas Kretingoje"  # the update rolled back with the log
        assert listing.content_hash == "hash-1"

    def test_a_long_title_is_cut_to_the_cap(self, settings):
        settings.LISTING_CHANGE_TEXT_MAX = 50
        listing, _ = save_scraped(scan(), run_id=None)
        save_scraped(scan(content_hash="hash-2", title="Namas " * 40), run_id=None)
        (row,) = ListingChange.objects.filter(listing=listing)
        assert len(row.new_value) <= 50
        assert row.new_value.endswith("…")
        assert row.old_value == "Namas Kretingoje"


class TestDescriptionExcerpt:
    LONG = " ".join(f"žodis{n}" for n in range(200))

    def test_the_changed_part_is_kept_with_context(self, settings):
        settings.LISTING_CHANGE_TEXT_MAX = 120
        settings.LISTING_CHANGE_TEXT_CONTEXT = 20
        new = self.LONG.replace("žodis100", "NAUJAS STOGAS 2024")
        old_part, new_part = _text_excerpts(self.LONG, new)
        assert "žodis100" in old_part and "NAUJAS STOGAS 2024" not in old_part
        assert "NAUJAS STOGAS 2024" in new_part and "žodis100" not in new_part
        for part in (old_part, new_part):
            assert part.startswith("…") and part.endswith("…")
            assert len(part) <= 120
            assert "žodis0 " not in part  # the long common start is cut

    def test_each_side_is_capped(self, settings):
        settings.LISTING_CHANGE_TEXT_MAX = 60
        old_part, new_part = _text_excerpts("Trumpas.", self.LONG)
        assert old_part == "Trumpas."
        assert len(new_part) <= 60 and new_part.endswith("…")

    def test_a_text_added_from_nothing(self):
        assert _text_excerpts("", "Naujas aprašymas.") == ("", "Naujas aprašymas.")

    def test_a_cut_starts_at_a_word(self, settings):
        settings.LISTING_CHANGE_TEXT_CONTEXT = 10
        old = "Labai geras namas prie jūros su sodu"
        new = "Labai geras namas prie ežero su sodu"
        old_part, new_part = _text_excerpts(old, new)
        assert old_part == "…prie jūros su sodu"
        assert new_part == "…prie ežero su sodu"

    def test_the_stored_row_uses_the_excerpt(self, settings):
        settings.LISTING_CHANGE_TEXT_MAX = 100
        listing, _ = save_scraped(scan(description_raw=self.LONG), run_id=None)
        new = self.LONG.replace("žodis150", "pakeista")
        save_scraped(scan(content_hash="hash-2", description_raw=new), run_id=None)
        (row,) = ListingChange.objects.filter(listing=listing)
        assert row.field == "description"
        assert "žodis150" in row.old_value and "pakeista" in row.new_value
        assert max(len(row.old_value), len(row.new_value)) <= 100


def test_decimal_values_format_without_trailing_zeros():
    assert store._measure("m²")(Decimal("120.00")) == "120 m²"
    assert store._measure("a")(Decimal("12.50")) == "12,5 a"
    assert store._measure("a")(None) == ""
