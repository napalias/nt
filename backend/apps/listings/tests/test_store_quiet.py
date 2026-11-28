"""store.save_scraped and the scraped columns neither the content hash nor the change log cover
(rev-ingest F4): the quiet columns and the pin.

A sighting whose hash did not change still brings what the scrapers now read, or read better:
a cadastral number, an energy class, a better pin. Those reach the row (outcome "updated")
without a ListingChange or PriceChange row, because they are the parser's doing, not the
seller's. A pin never gets less precise for the same address (geocoder.is_better): a town
centre fallback while Nominatim is down does not replace a street hit."""

from decimal import Decimal

import pytest
from django.contrib.gis.geos import Point

from apps.listings.models import Listing, ListingChange, PriceChange
from apps.listings.store import QUIET_FIELDS, save_scraped
from apps.listings.tests.test_store import fields, history

pytestmark = pytest.mark.django_db

STREET = Point(21.2431, 55.8812, srid=4326)
TOWN_CENTRE = Point(21.2420, 55.8835, srid=4326)
HOUSE = Point(21.24321, 55.88123, srid=4326)

# column -> (what an earlier scan stored, what the scrapers read now)
READ_BETTER = {
    "floor": (None, 1),
    "total_floors": (None, 2),
    "building_type": ("", "brick"),
    "heating_type": ("", "Dujinis"),
    "energy_class": ("", "A+"),
    "is_new_construction": (False, True),
    "city": ("", "Kretinga"),
    "municipality": ("", "Kretingos r. sav."),
    "district": ("", "Centras"),
    "address_key": ("", "kretinga|traku|5"),
    "cadastral_number": ("", "5520-0001-0001"),
}


def nothing_logged(listing: Listing) -> bool:
    return (
        not ListingChange.objects.filter(listing=listing).exists()
        and PriceChange.objects.filter(listing=listing).count() == 1
    )


def test_every_quiet_column_is_covered_here():
    assert set(READ_BETTER) == set(QUIET_FIELDS)


class TestReadBetter:
    @pytest.mark.parametrize("name", sorted(READ_BETTER))
    def test_reaches_a_row_whose_hash_did_not_change(self, name):
        before, now = READ_BETTER[name]
        listing, _ = save_scraped(fields(**{name: before}), run_id=None)

        again, outcome = save_scraped(fields(**{name: now}), run_id=None)

        assert outcome == "updated"
        listing.refresh_from_db()
        assert getattr(listing, name) == now
        assert nothing_logged(listing)

    def test_the_ai_cleaned_text_and_the_owners_columns_are_kept(self):
        listing, _ = save_scraped(fields(), run_id=None)
        Listing.objects.filter(pk=listing.pk).update(
            description_clean="Švarus tekstas",
            description="Švarus tekstas",
            last_check_result=Listing.CheckResult.OK,
        )

        save_scraped(fields(cadastral_number="5520-0001-0001"), run_id=None)

        listing.refresh_from_db()
        assert listing.cadastral_number == "5520-0001-0001"
        assert listing.description == listing.description_clean == "Švarus tekstas"
        assert listing.last_check_result == Listing.CheckResult.OK
        assert listing.price == Decimal("120000.00")

    def test_the_same_reading_again_is_unchanged(self):
        save_scraped(fields(cadastral_number="5520-0001-0001", floor=1), run_id=None)
        _, outcome = save_scraped(fields(cadastral_number="5520-0001-0001", floor=1), run_id=None)
        assert outcome == "unchanged"


class TestPin:
    def test_the_same_pin_read_back_is_unchanged(self):
        save_scraped(fields(location=HOUSE, location_precision="exact"), run_id=None)
        _, outcome = save_scraped(
            fields(location=Point(21.24321, 55.88123, srid=4326), location_precision="exact"),
            run_id=None,
        )
        assert outcome == "unchanged"

    def test_a_better_pin_moves_the_point_of_an_unchanged_ad(self):
        listing, _ = save_scraped(
            fields(location=TOWN_CENTRE, location_precision="city"), run_id=None
        )

        _, outcome = save_scraped(fields(location=STREET, location_precision="street"), run_id=None)

        assert outcome == "updated"
        listing.refresh_from_db()
        assert listing.location.coords == STREET.coords
        assert listing.location_precision == "street"
        assert nothing_logged(listing)

    def test_a_pin_of_the_same_precision_moves_too(self):
        listing, _ = save_scraped(fields(location=STREET, location_precision="street"), run_id=None)
        moved = Point(21.2440, 55.8820, srid=4326)

        _, outcome = save_scraped(fields(location=moved, location_precision="street"), run_id=None)

        assert outcome == "updated"
        listing.refresh_from_db()
        assert listing.location.coords == moved.coords

    def test_a_town_fallback_never_replaces_a_street_pin_of_an_unchanged_ad(self):
        listing, _ = save_scraped(fields(location=STREET, location_precision="street"), run_id=None)

        _, outcome = save_scraped(
            fields(location=TOWN_CENTRE, location_precision="city"), run_id=None
        )

        assert outcome == "unchanged"
        listing.refresh_from_db()
        assert listing.location.coords == STREET.coords
        assert listing.location_precision == "street"

    def test_a_town_fallback_never_replaces_a_street_pin_on_a_price_change(self):
        listing, _ = save_scraped(fields(location=STREET, location_precision="street"), run_id=None)

        _, outcome = save_scraped(
            fields(
                location=TOWN_CENTRE, location_precision="city", price=110000, content_hash="h2"
            ),
            run_id=None,
        )

        assert outcome == "updated"
        listing.refresh_from_db()
        assert listing.price == Decimal("110000.00")
        assert listing.location.coords == STREET.coords
        assert listing.location_precision == "street"
        assert len(history(listing)) == 2

    def test_a_new_address_takes_its_own_pin_even_a_less_precise_one(self):
        listing, _ = save_scraped(fields(location=STREET, location_precision="street"), run_id=None)
        darbenai = Point(21.2200, 56.0200, srid=4326)

        save_scraped(
            fields(
                location=darbenai,
                location_precision="city",
                address_raw="Kretingos r. sav., Darbėnai",
                address_key="darbenai||",
                content_hash="h2",
            ),
            run_id=None,
        )

        listing.refresh_from_db()
        assert listing.location.coords == darbenai.coords
        assert listing.location_precision == "city"

    def test_an_address_without_a_key_is_compared_by_its_text(self):
        listing, _ = save_scraped(
            fields(location=STREET, location_precision="street", address_key=""), run_id=None
        )

        save_scraped(
            fields(
                location=TOWN_CENTRE,
                location_precision="city",
                address_key="",
                address_raw="kretingos r. sav.,  Kretingoje, Trakų g. 5",
            ),
            run_id=None,
        )

        listing.refresh_from_db()
        assert listing.location.coords == STREET.coords

    def test_a_sighting_without_a_key_and_a_new_address_text_takes_its_pin(self):
        listing, _ = save_scraped(fields(location=STREET, location_precision="street"), run_id=None)
        data = fields(
            location=TOWN_CENTRE,
            location_precision="city",
            address_raw="Kretingos r. sav., Kretingoje, Vilniaus g. 3",
            content_hash="h2",
        )
        del data["address_key"]  # not read

        save_scraped(data, run_id=None)

        listing.refresh_from_db()
        assert listing.location.coords == TOWN_CENTRE.coords
        assert listing.address_key == "kretinga|traku|5"  # kept: not read

    def test_a_pin_of_unknown_precision_is_replaced_by_any_reading(self):
        listing, _ = save_scraped(fields(location=STREET, location_precision=""), run_id=None)
        save_scraped(fields(location=TOWN_CENTRE, location_precision="city"), run_id=None)
        listing.refresh_from_db()
        assert listing.location_precision == "city"
