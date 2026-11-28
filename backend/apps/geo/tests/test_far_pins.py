"""`regeocode_listings --far-pins`: listings pinned by a far geocode hit before the fallback
rule (apps/geo/geocoder.py, GEOCODE_FALLBACK_MAX_KM) existed are found and, without
--dry-run, moved. Nothing is deleted: not the listing, not the cache row."""

from io import StringIO
from unittest.mock import patch

import pytest
from django.contrib.gis.geos import Point
from django.core.management import CommandError, call_command
from django.utils import timezone
from model_bakery import baker

from apps.geo.geocoder import cache_key
from apps.geo.management.commands.regeocode_listings import recheck_far_pins
from apps.geo.models import GeocodeCache
from apps.geo.tests.test_fallback_distance import (
    ADDRESS,
    FAR,
    KRETINGA_DISTRICT,
    MUNICIPALITY,
    NEAR,
    nominatim,
    result,
)
from apps.listings.models import Listing

GET = "apps.geo.geocoder.requests.get"
FALLBACK_QUERY = "Žinių g., Stančiai"


def point(lat_lon: tuple[str, str]) -> Point:
    return Point(float(lat_lon[1]), float(lat_lon[0]), srid=4326)


def cached(query: str, lat_lon: tuple[str, str], precision: str = "street") -> None:
    GeocodeCache.objects.create(
        query=cache_key(query),
        found=True,
        location=point(lat_lon),
        precision=precision,
        checked_at=timezone.now(),
    )


def pinned(lat_lon: tuple[str, str], precision: str = "street", address: str = ADDRESS):
    return baker.make(
        Listing,
        address_raw=address,
        city="Kretinga",
        location=point(lat_lon),
        location_precision=precision,
        is_active=True,
    )


def coordinates(listing: Listing) -> tuple[float, float]:
    listing.refresh_from_db()
    return (listing.location.y, listing.location.x)


@pytest.mark.django_db
class TestFarPins:
    def setup_method(self):
        # The cache as the old code left it: the bare query matched a place near Kaunas.
        cached(FALLBACK_QUERY, FAR)
        cached(MUNICIPALITY, KRETINGA_DISTRICT, precision="city")

    def test_dry_run_counts_the_far_pin_and_writes_nothing(self):
        listing = pinned(FAR)

        with patch(GET, side_effect=nominatim({})):
            counts = recheck_far_pins(dry_run=True)

        assert counts == {"checked": 1, "far": 1, "moved": 0, "geocoder_down": 0}
        assert coordinates(listing) == pytest.approx((float(FAR[0]), float(FAR[1])))
        assert listing.location_precision == "street"

    def test_a_far_pin_moves_to_the_hit_the_rule_now_keeps(self):
        listing = pinned(FAR)
        answers = {"Stančiai": [result(*NEAR, rank=19, name="Stančiai")]}

        with patch(GET, side_effect=nominatim(answers)):
            counts = recheck_far_pins(dry_run=False)

        assert counts == {"checked": 1, "far": 1, "moved": 1, "geocoder_down": 0}
        assert coordinates(listing) == pytest.approx((float(NEAR[0]), float(NEAR[1])))
        assert listing.location_precision == "city"
        # The old answer stays in the cache; the rule refuses it on every read.
        assert GeocodeCache.objects.filter(query=cache_key(FALLBACK_QUERY), found=True).exists()

    def test_with_no_near_hit_the_pin_goes_to_the_municipality_as_approximate(self):
        listing = pinned(FAR)

        with patch(GET, side_effect=nominatim({})):
            recheck_far_pins(dry_run=False)

        assert coordinates(listing) == pytest.approx(
            (float(KRETINGA_DISTRICT[0]), float(KRETINGA_DISTRICT[1]))
        )
        # "city" is what the daily regeocode_listings job asks again.
        assert listing.location_precision == "city"

    def test_a_pin_near_the_municipality_is_left_alone(self):
        listing = pinned(NEAR)

        with patch(GET, side_effect=nominatim({})):
            counts = recheck_far_pins(dry_run=False)

        assert counts["far"] == 0
        assert coordinates(listing) == pytest.approx((float(NEAR[0]), float(NEAR[1])))

    def test_a_far_point_the_geocoder_did_not_make_is_left_alone(self):
        """The portal's own coordinates: no cached hit has this point, so it is not ours."""
        listing = pinned(("54.5000", "25.0000"), precision="exact")

        with patch(GET, side_effect=nominatim({})):
            counts = recheck_far_pins(dry_run=False)

        assert counts["far"] == 0
        assert coordinates(listing) == pytest.approx((54.5, 25.0))

    def test_an_inactive_listing_is_not_touched(self):
        listing = pinned(FAR)
        Listing.objects.filter(pk=listing.pk).update(is_active=False)

        with patch(GET, side_effect=nominatim({})):
            counts = recheck_far_pins(dry_run=False)

        assert counts["checked"] == 0
        assert coordinates(listing) == pytest.approx((float(FAR[0]), float(FAR[1])))

    def test_the_command_prints_the_counts(self):
        pinned(FAR)
        out = StringIO()

        with patch(GET, side_effect=nominatim({})):
            call_command("regeocode_listings", "--far-pins", "--dry-run", stdout=out)

        assert out.getvalue().strip() == (
            "far pins: checked 1, far 1, moved 0, geocoder down 0 (dry run, nothing written)"
        )

    def test_dry_run_alone_is_refused(self):
        with pytest.raises(CommandError, match="--far-pins"):
            call_command("regeocode_listings", "--dry-run", stdout=StringIO())
