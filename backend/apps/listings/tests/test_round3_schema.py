"""The schema the third round's features build on: the reservation and land fields of an ad
and the change log. Only the storage contract; who fills them is the scan side's business."""

from datetime import timedelta

import pytest
from django.contrib.admin.sites import site
from django.test import RequestFactory
from django.utils import timezone
from model_bakery import baker

from apps.listings.models import Listing, ListingChange, ScrapeRun

pytestmark = pytest.mark.django_db


class TestListingFields:
    def test_defaults_are_not_reserved_no_purpose_no_utilities(self):
        listing = baker.make(Listing)
        listing.refresh_from_db()

        assert listing.is_reserved is False
        assert listing.land_purpose == ""
        assert listing.utilities == []

    def test_land_purpose_values_and_labels(self):
        assert dict(Listing.LandPurpose.choices) == {
            "house_plot": "Namų valda",
            "agricultural": "Žemės ūkio",
            "forest": "Miškų ūkio",
            "recreational": "Rekreacinė",
            "commercial": "Komercinė",
            "other": "Kita",
        }

    def test_utility_codes_and_labels(self):
        assert dict(Listing.Utility.choices) == {
            "electricity": "Elektra",
            "water": "Vanduo",
            "sewage": "Kanalizacija",
            "gas": "Dujos",
            "paved_road": "Asfaltuotas privažiavimas",
        }

    def test_every_code_fits_its_column(self):
        field = Listing._meta.get_field("land_purpose")
        assert max(len(v) for v in Listing.LandPurpose.values) <= field.max_length

    def test_stores_and_reads_back(self):
        listing = baker.make(
            Listing, is_reserved=True, land_purpose="forest", utilities=["water", "gas"]
        )
        listing.refresh_from_db()

        assert listing.is_reserved is True
        assert listing.get_land_purpose_display() == "Miškų ūkio"
        assert listing.utilities == ["water", "gas"]


class TestListingChange:
    def test_newest_first_and_defaults(self):
        listing = baker.make(Listing)
        older = ListingChange.objects.create(
            listing=listing,
            field="description",
            old_value="a",
            new_value="b",
            changed_at=timezone.now() - timedelta(days=1),
        )
        newer = ListingChange.objects.create(listing=listing, field="photo_urls")

        assert list(listing.changes.all()) == [newer, older]
        assert newer.changed_at is not None
        assert newer.old_value == "" and newer.new_value == ""
        assert newer.scrape_run is None

    def test_a_scan_run_going_away_keeps_the_change(self):
        run = baker.make(ScrapeRun, started_at=timezone.now())
        change = ListingChange.objects.create(
            listing=baker.make(Listing), field="area_sqm", scrape_run=run
        )

        run.delete()

        change.refresh_from_db()
        assert change.scrape_run is None

    def test_points_at_the_listing_like_price_changes_do(self):
        fk = ListingChange._meta.get_field("listing")
        price_fk = Listing._meta.get_field("price_changes").field

        assert fk.remote_field.on_delete is price_fk.remote_field.on_delete

    def test_has_the_listing_and_date_index(self):
        indexed = [tuple(index.fields) for index in ListingChange._meta.indexes]

        assert ("listing", "-changed_at") in indexed

    def test_admin_is_read_only(self):
        admin = site._registry[ListingChange]
        request = RequestFactory().get("/admin/")
        change = ListingChange.objects.create(listing=baker.make(Listing), field="title")

        assert admin.has_add_permission(request) is False
        assert admin.has_change_permission(request, change) is False
        assert admin.has_delete_permission(request, change) is False
