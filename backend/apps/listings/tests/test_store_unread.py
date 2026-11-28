"""store.save_scraped and a field the sighting does not carry (rev-ingest F5).

The pipelines leave a field out of the field dict when the spider could not read it: a price
the parser rejected or the page did not give, an empty description, a number that is None,
empty photos, and so on (scrapers/tests/test_unread_fields.py). For a held row an absent field
is "not read this time": the stored value is kept and nothing is logged, no PriceChange and no
ListingChange, because a false row in either is permanent. A field that is present is the
seller's value, None included: a price the page says is withdrawn ("Kaina sutartinė") is still
recorded (test_store.TestPriceHistory.test_price_removed_and_back)."""

from decimal import Decimal

import pytest

from apps.listings.models import Listing, ListingChange
from apps.listings.store import save_scraped
from apps.listings.tests.test_store import fields, history

pytestmark = pytest.mark.django_db


def without(*names: str, **overrides):
    """A sighting that did not read `names`."""
    data = fields(**overrides)
    for name in names:
        data.pop(name, None)
    return data


def held_after_a_cut() -> Listing:
    """An ad first seen at 120 000 and cut to 110 000: the "price dropped" badge is on."""
    listing, _ = save_scraped(fields(), run_id=None)
    save_scraped(fields(price=110000, content_hash="hash-2"), run_id=None)
    listing.refresh_from_db()
    assert listing.previous_price == Decimal("120000.00")
    return listing


class TestPriceNotRead:
    def test_keeps_the_price_the_previous_price_and_the_history(self):
        listing = held_after_a_cut()
        changed_at = listing.price_changed_at

        _, outcome = save_scraped(without("price", price=110000, content_hash="h3"), run_id=None)

        assert outcome == "updated"  # the hash moved (the price was blank in it): a rewrite
        listing.refresh_from_db()
        assert listing.price == Decimal("110000.00")
        assert listing.previous_price == Decimal("120000.00")
        assert listing.price_changed_at == changed_at
        assert listing.price_per_sqm == Decimal("1100.00")
        assert history(listing) == [
            (None, Decimal("120000.00")),
            (Decimal("120000.00"), Decimal("110000.00")),
        ]
        assert not ListingChange.objects.filter(listing=listing).exists()

    def test_the_next_read_price_is_compared_with_the_kept_one(self):
        listing = held_after_a_cut()
        save_scraped(without("price", content_hash="h3"), run_id=None)

        save_scraped(fields(price=110000, content_hash="hash-2"), run_id=None)

        listing.refresh_from_db()
        assert listing.previous_price == Decimal("120000.00")  # the real cut's badge stays
        assert len(history(listing)) == 2

    def test_an_unchanged_sighting_without_a_price_is_unchanged(self):
        listing, _ = save_scraped(fields(), run_id=None)
        _, outcome = save_scraped(without("price"), run_id=None)
        assert outcome == "unchanged"
        listing.refresh_from_db()
        assert listing.price == Decimal("120000.00")

    def test_a_new_ad_without_a_price_has_none_and_no_history(self):
        listing, outcome = save_scraped(without("price"), run_id=None)
        assert outcome == "created"
        listing.refresh_from_db()
        assert listing.price is None
        assert history(listing) == []


class TestDescriptionNotRead:
    def test_keeps_the_portal_text_and_the_ai_cleaned_text(self):
        listing, _ = save_scraped(fields(), run_id=None)
        Listing.objects.filter(pk=listing.pk).update(
            description_clean="Švarus tekstas", description="Švarus tekstas"
        )

        save_scraped(without("description_raw", content_hash="hash-2"), run_id=None)

        listing.refresh_from_db()
        assert listing.description_raw == "Geras namas."
        assert listing.description == "Švarus tekstas"
        assert listing.description_clean == "Švarus tekstas"
        assert not ListingChange.objects.filter(listing=listing).exists()

    def test_a_new_ad_without_a_description_has_an_empty_one(self):
        listing, _ = save_scraped(without("description_raw"), run_id=None)
        listing.refresh_from_db()
        assert listing.description_raw == listing.description == ""


NOT_READ = {
    "area_sqm": Decimal("100.00"),
    "plot_area_ares": Decimal("8.50"),
    "rooms": 4,
    "floor": 1,
    "total_floors": 2,
    "year_built": 2024,
    "photo_urls": ["https://img.example.lt/1.jpg"],
    "land_purpose": "house_plot",
    "utilities": ["water", "electricity"],
    "cadastral_number": "5520-0001-0001",
    "energy_class": "A+",
    "heating_type": "Dujinis",
    "building_type": "brick",
    "city": "Kretinga",
    "municipality": "Kretingos r. sav.",
    "district": "Centras",
    "address_key": "kretinga|traku|5",
    "is_new_construction": True,
}


class TestOtherFieldsNotRead:
    @pytest.mark.parametrize("name", sorted(NOT_READ))
    def test_keeps_the_stored_value_and_logs_nothing(self, name):
        stored = NOT_READ[name]
        raw = {"land_purpose": "Namų valda", "features": ["Vandentiekis", "Elektra"]}
        listing, _ = save_scraped(fields(**{name: stored}, raw_data=raw), run_id=None)
        listing.refresh_from_db()
        assert getattr(listing, name) == stored

        _, outcome = save_scraped(without(name, content_hash="hash-2", raw_data={}), run_id=None)

        assert outcome == "updated"
        listing.refresh_from_db()
        assert getattr(listing, name) == stored
        assert not ListingChange.objects.filter(listing=listing).exists()
        assert len(history(listing)) == 1

    def test_a_present_value_is_still_the_sellers(self):
        listing, _ = save_scraped(fields(), run_id=None)
        save_scraped(fields(area_sqm=None, content_hash="hash-2"), run_id=None)
        listing.refresh_from_db()
        assert listing.area_sqm is None
        assert list(ListingChange.objects.values_list("field", "old_value", "new_value")) == [
            ("area_sqm", "100 m²", "")
        ]

    def test_the_location_is_required(self):
        with pytest.raises(ValueError, match="location"):
            save_scraped(without("location"), run_id=None)
