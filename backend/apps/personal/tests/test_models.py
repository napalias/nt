import pytest
from django.contrib.gis.geos import Point
from django.db.models import ProtectedError
from model_bakery import baker

from apps.listings.models import Listing
from apps.personal.models import DislikedLocation, ListingMark, UserSettings

pytestmark = pytest.mark.django_db


class TestUserSettings:
    def test_load_creates_the_single_row_once(self):
        first = UserSettings.load()
        second = UserSettings.load()

        assert first.pk == second.pk == UserSettings.SINGLETON_PK
        assert UserSettings.objects.count() == 1

    def test_a_second_instance_overwrites_the_same_row(self):
        UserSettings.load()

        UserSettings(default_dislike_radius_m=1500).save()

        assert UserSettings.objects.count() == 1
        assert UserSettings.load().default_dislike_radius_m == 1500

    def test_default_radius_comes_from_settings(self, settings):
        settings.DEFAULT_DISLIKE_RADIUS_M = 4200

        assert UserSettings.load().default_dislike_radius_m == 4200

    def test_no_home_point_and_no_distance_limit_by_default(self):
        loaded = UserSettings.load()

        assert loaded.home_location is None
        assert loaded.max_home_distance_m is None


class TestDislikedLocation:
    def test_radius_defaults_to_the_setting(self, settings, kretinga_point):
        settings.DEFAULT_DISLIKE_RADIUS_M = 2500

        place = DislikedLocation.objects.create(location=kretinga_point)

        assert place.radius_m == 2500
        assert place.is_active is True

    def test_survives_without_its_listing(self, kretinga_point):
        """The listing link is a note of where the entry came from, not a dependency."""
        place = DislikedLocation.objects.create(location=kretinga_point, listing=None)

        assert DislikedLocation.objects.get(pk=place.pk).listing is None


class TestListingMark:
    def test_a_marked_listing_cannot_be_deleted(self):
        listing = baker.make(Listing, location=Point(21.24, 55.88, srid=4326))
        ListingMark.objects.create(listing=listing, note="Geras sklypas, paskambinti")

        with pytest.raises(ProtectedError):
            listing.delete()

        assert ListingMark.objects.filter(listing=listing).exists()
