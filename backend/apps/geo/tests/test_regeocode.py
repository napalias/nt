from io import StringIO
from unittest.mock import MagicMock, patch

import pytest
import requests
from django.contrib.gis.geos import Point
from django.core.management import call_command
from model_bakery import baker

from apps.geo import tasks
from apps.geo.geocoder import GeocodeHit
from apps.geo.lt_address import clean_address
from apps.geo.management.commands.regeocode_listings import has_more_than_city, regeocode
from apps.geo.models import GeocodeCache
from apps.listings.models import Listing

GET = "apps.geo.geocoder.requests.get"
KRETINGA_CENTRE = Point(21.2420, 55.8835, srid=4326)
ADDRESS = "Kretingos r. sav., Stančiuose, Žinių g."


def answer(lat="55.91", lon="21.31", rank=26):
    response = MagicMock()
    response.json.return_value = [
        {"lat": lat, "lon": lon, "place_rank": rank, "display_name": "Žinių g., Stančiai"}
    ]
    return response


def make_listing(precision="city", address=ADDRESS, **kwargs):
    return baker.make(
        Listing,
        address_raw=address,
        city=kwargs.pop("city", "Kretinga"),
        location=KRETINGA_CENTRE,
        location_precision=precision,
        **kwargs,
    )


def snapshot(listing):
    """Every column but the two the job may write."""
    row = Listing.objects.filter(pk=listing.pk).values().get()
    row.pop("location")
    row.pop("location_precision")
    return row


class TestHasMoreThanCity:
    @pytest.mark.parametrize(
        ("address", "city", "expected"),
        [
            ("Kretinga", "Kretinga", False),
            ("kretinga", "Kretinga", False),
            ("Kretinga, Namai", "Kretinga", False),
            ("", "Kretinga", False),
            ("Kretinga, Vilniaus g.", "Kretinga", True),
            ("Klaipėdos r. sav., Stančiuose", "Klaipėda", True),
            ("Stančiuose", "", True),
        ],
    )
    def test_cases(self, address, city, expected):
        assert has_more_than_city(address, city) is expected

    def test_clean_address_drops_portal_category_parts(self):
        assert clean_address("Kretinga, Namai, Žinių g.") == "Kretinga, Žinių g."


@pytest.mark.django_db
class TestRegeocode:
    @patch(GET)
    def test_a_city_fallback_row_gets_the_better_point(self, get):
        listing = make_listing()
        before = snapshot(listing)
        get.return_value = answer(lat="55.91", lon="21.31", rank=26)

        counts = regeocode()

        assert counts == {"checked": 1, "improved": 1, "still_city": 0, "geocoder_down": 0}
        listing.refresh_from_db()
        assert listing.location_precision == "street"
        assert (listing.location.y, listing.location.x) == pytest.approx((55.91, 21.31))
        assert snapshot(listing) == before  # updated_at, prices, text: nothing else moved

    @patch(GET)
    def test_a_blank_precision_row_is_tried_too(self, get):
        listing = make_listing(precision="")
        get.return_value = answer(rank=30)

        regeocode()

        listing.refresh_from_db()
        assert listing.location_precision == "exact"

    @patch(GET)
    def test_a_city_hit_does_not_move_a_city_row(self, get):
        listing = make_listing()
        get.return_value = answer(lat="55.5", lon="21.5", rank=19)

        counts = regeocode()

        assert counts["improved"] == 0
        assert counts["still_city"] == 1
        listing.refresh_from_db()
        assert listing.location_precision == "city"
        assert (listing.location.y, listing.location.x) == pytest.approx((55.8835, 21.2420))

    @patch(GET)
    def test_a_city_hit_improves_a_blank_row(self, get):
        listing = make_listing(precision="")
        get.return_value = answer(lat="55.5", lon="21.5", rank=19)

        assert regeocode()["improved"] == 1

        listing.refresh_from_db()
        assert listing.location_precision == "city"

    @patch(GET)
    def test_precise_inactive_and_city_only_rows_are_left_alone(self, get):
        make_listing(precision="street")
        make_listing(precision="exact")
        make_listing(is_active=False)
        make_listing(address="Kretinga")
        get.return_value = answer()

        counts = regeocode()

        assert counts["checked"] == 0
        get.assert_not_called()

    @patch(GET)
    def test_not_found_leaves_the_row_and_a_second_run_costs_no_calls(self, get):
        listing = make_listing()
        empty = MagicMock()
        empty.json.return_value = []
        get.return_value = empty

        first = regeocode()
        calls_after_first = get.call_count
        second = regeocode()

        assert first["still_city"] == 1
        assert second["still_city"] == 1
        assert get.call_count == calls_after_first  # every miss was cached
        listing.refresh_from_db()
        assert listing.location_precision == "city"
        assert GeocodeCache.objects.filter(found=False).exists()

    @patch(GET)
    def test_an_outage_is_counted_and_changes_nothing(self, get):
        listing = make_listing()
        get.side_effect = requests.ConnectionError("refused")

        counts = regeocode()

        assert counts == {"checked": 1, "improved": 0, "still_city": 0, "geocoder_down": 1}
        listing.refresh_from_db()
        assert listing.location_precision == "city"
        assert GeocodeCache.objects.count() == 0

    @patch(GET)
    def test_the_limit_caps_the_batch(self, get):
        for _ in range(5):
            make_listing()
        get.return_value = answer()

        counts = regeocode(limit=2)

        assert counts["checked"] == 2
        assert Listing.objects.filter(location_precision="street").count() == 2

    @patch(GET)
    def test_the_default_limit_is_the_setting(self, get, settings):
        settings.REGEOCODE_BATCH_SIZE = 1
        make_listing()
        make_listing()
        get.return_value = answer()

        assert regeocode()["checked"] == 1

    def test_a_better_point_set_meanwhile_is_not_overwritten(self):
        listing = make_listing()
        better = Point(21.0, 55.0, srid=4326)

        def scan_writes_exact_point_first(queries):
            Listing.objects.filter(pk=listing.pk).update(
                location=better, location_precision="exact"
            )
            return GeocodeHit(55.9, 21.3, "street", "x", "q", from_cache=False)

        with patch(
            "apps.geo.management.commands.regeocode_listings.geocode",
            side_effect=scan_writes_exact_point_first,
        ):
            counts = regeocode()

        assert counts["improved"] == 0
        listing.refresh_from_db()
        assert listing.location_precision == "exact"
        assert listing.location.y == pytest.approx(55.0)

    @patch(GET)
    def test_the_command_prints_the_counts(self, get):
        make_listing()
        get.return_value = answer()
        out = StringIO()

        call_command("regeocode_listings", "--limit", "5", stdout=out)

        assert out.getvalue().strip() == ("checked 1, improved 1, still city 0, geocoder down 0")

    @patch(GET)
    def test_the_task_returns_the_counts(self, get):
        make_listing()
        get.return_value = answer()

        assert tasks.regeocode_listings(5) == {
            "checked": 1,
            "improved": 1,
            "still_city": 0,
            "geocoder_down": 0,
        }


def test_the_daily_beat_entry_points_at_the_task():
    from config.celery import OTHER_ENTRIES

    assert OTHER_ENTRIES["regeocode-listings"]["task"] == tasks.regeocode_listings.name
