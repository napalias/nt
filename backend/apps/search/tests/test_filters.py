"""apps/search/filters.apply_saved_search: every condition a SavedSearch carries."""

from decimal import Decimal

import pytest
from django.contrib.gis.geos import Point
from model_bakery import baker

from apps.listings.models import Listing
from apps.personal.models import DislikedLocation, UserSettings
from apps.search.filters import apply_saved_search
from apps.search.models import SavedSearch

pytestmark = pytest.mark.django_db

LNG, LAT = 21.2420, 55.8835  # Kretinga
METRES_PER_DEGREE_LAT = 111_340


def north(metres: float) -> Point:
    return Point(LNG, LAT + metres / METRES_PER_DEGREE_LAT, srid=4326)


def listing(**fields) -> Listing:
    fields.setdefault("location", north(0))
    fields.setdefault("property_type", Listing.PropertyType.HOUSE)
    fields.setdefault("listing_type", Listing.ListingType.SALE)
    return baker.make(Listing, **fields)


def search(**fields) -> SavedSearch:
    """An unsaved filter with no conditions unless given (listing_type blank = any)."""
    fields.setdefault("listing_type", "")
    fields.setdefault("hide_disliked", False)
    return SavedSearch(name="test", **fields)


def applied(saved: SavedSearch) -> set[int]:
    return set(apply_saved_search(Listing.objects.all(), saved).values_list("pk", flat=True))


def test_an_empty_filter_keeps_everything():
    made = {listing().pk, listing(price=None, location=north(90_000)).pk}

    assert applied(search()) == made


class TestPointAndRadius:
    def test_radius_around_the_point(self):
        near = listing(location=north(1900))
        listing(location=north(2100))

        assert applied(search(lat=LAT, lng=LNG, radius_m=2000)) == {near.pk}

    @pytest.mark.parametrize("point", [{"lat": LAT}, {"lng": LNG}])
    def test_half_a_point_is_no_location_limit(self, point):
        made = {listing(location=north(50_000)).pk}

        assert applied(search(radius_m=10, **point)) == made


class TestBounds:
    @pytest.mark.parametrize(
        ("field", "low_name", "high_name"),
        [
            ("price", "min_price", "max_price"),
            ("area_sqm", "min_area_sqm", "max_area_sqm"),
            ("plot_area_ares", "min_plot_ares", "max_plot_ares"),
        ],
    )
    def test_min_and_max_are_inclusive_and_drop_unknown_values(self, field, low_name, high_name):
        low = listing(**{field: Decimal("10")})
        mid = listing(**{field: Decimal("20")})
        high = listing(**{field: Decimal("30")})
        unknown = listing(**{field: None})

        assert applied(search(**{low_name: Decimal("20")})) == {mid.pk, high.pk}
        assert applied(search(**{high_name: Decimal("20")})) == {low.pk, mid.pk}
        assert applied(search(**{low_name: Decimal("10"), high_name: Decimal("20")})) == {
            low.pk,
            mid.pk,
        }
        assert unknown.pk in applied(search())


def test_a_living_area_bound_does_not_judge_plots():
    big = listing(property_type=Listing.PropertyType.HOUSE, area_sqm=Decimal("140"))
    listing(property_type=Listing.PropertyType.HOUSE, area_sqm=Decimal("80"))
    listing(property_type=Listing.PropertyType.HOUSE, area_sqm=None)
    plot = listing(property_type=Listing.PropertyType.PLOT, area_sqm=None)

    assert applied(search(min_area_sqm=Decimal("100"))) == {big.pk, plot.pk}
    assert applied(search(min_area_sqm=Decimal("100"), property_types=["house"])) == {big.pk}
    assert plot.pk in applied(search(max_area_sqm=Decimal("100")))


def test_rooms_is_an_exact_match():
    three = listing(rooms=3)
    listing(rooms=4)
    listing(rooms=None)

    assert applied(search(rooms=3)) == {three.pk}


class TestPropertyType:
    def test_list_of_types(self):
        house = listing(property_type=Listing.PropertyType.HOUSE)
        plot = listing(property_type=Listing.PropertyType.PLOT)
        listing(property_type=Listing.PropertyType.FLAT)

        assert applied(search(property_types=["house", "plot"])) == {house.pk, plot.pk}

    def test_legacy_single_type_when_the_list_is_empty(self):
        flat = listing(property_type=Listing.PropertyType.FLAT)
        listing(property_type=Listing.PropertyType.HOUSE)

        assert applied(search(property_types=[], property_type="flat")) == {flat.pk}

    def test_the_list_wins_over_the_legacy_type(self):
        plot = listing(property_type=Listing.PropertyType.PLOT)
        listing(property_type=Listing.PropertyType.FLAT)

        assert applied(search(property_types=["plot"], property_type="flat")) == {plot.pk}


def test_listing_type_blank_is_any_set_is_exact():
    sale = listing(listing_type=Listing.ListingType.SALE)
    rent = listing(listing_type=Listing.ListingType.RENT)

    assert applied(search(listing_type="")) == {sale.pk, rent.pk}
    assert applied(search(listing_type="rent")) == {rent.pk}


def test_new_construction_none_is_any():
    new = listing(is_new_construction=True)
    old = listing(is_new_construction=False)

    assert applied(search(is_new_construction=None)) == {new.pk, old.pk}
    assert applied(search(is_new_construction=True)) == {new.pk}
    assert applied(search(is_new_construction=False)) == {old.pk}


def test_keywords_must_all_match():
    both = listing(title="Namas prie miško", description="Kieme šulinys")
    listing(title="Namas prie miško", description="")

    assert applied(search(keywords=["mišk", "šulin"])) == {both.pk}


class TestHomeDistance:
    def test_within_the_distance_of_the_home_point(self):
        row = UserSettings.load()
        row.home_location = north(0)
        row.save()
        near = listing(location=north(4000))
        listing(location=north(6000))

        assert applied(search(max_home_distance_m=5000)) == {near.pk}

    def test_ignored_while_no_home_point_is_set(self):
        made = {listing(location=north(60_000)).pk}

        assert applied(search(max_home_distance_m=5000)) == made


def test_hide_disliked():
    DislikedLocation.objects.create(location=north(0), radius_m=3000)
    hidden = listing(location=north(1000))
    shown = listing(location=north(5000))

    assert applied(search(hide_disliked=True)) == {shown.pk}
    assert applied(search(hide_disliked=False)) == {hidden.pk, shown.pk}


def test_is_active_is_left_to_the_caller():
    inactive = listing(is_active=False)

    assert inactive.pk in applied(search())


def test_conditions_combine():
    match = listing(price=Decimal("90000"), rooms=3, title="Namas prie miško")
    listing(price=Decimal("90000"), rooms=2, title="Namas prie miško")
    listing(price=Decimal("190000"), rooms=3, title="Namas prie miško")
    listing(price=Decimal("90000"), rooms=3, title="Butas")

    saved = search(max_price=Decimal("100000"), rooms=3, keywords=["misk"])

    assert applied(saved) == {match.pk}
