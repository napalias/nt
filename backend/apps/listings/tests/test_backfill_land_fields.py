"""backfill_listing_fields for the round-three columns: is_reserved, land_purpose and utilities
filled from stored raw_data, idempotent, --dry-run counts, values already there never touched,
no ListingChange rows, nothing deleted."""

from datetime import timedelta
from io import StringIO

import pytest
from django.core.management import call_command
from django.utils import timezone
from model_bakery import baker

from apps.listings.models import Listing, ListingChange

pytestmark = pytest.mark.django_db

PLOT_RAW = {
    "land_purpose": "Namų valda",
    "features": ["Elektra", "Vanduo", "Geodeziniai matavimai", "Asfaltuotas privažiavimas"],
    "utilities": ["Elektra", "Vanduo"],
}


def run(*args) -> str:
    out = StringIO()
    call_command("backfill_listing_fields", *args, stdout=out)
    return out.getvalue()


def make(**fields) -> Listing:
    return baker.make_recipe("listings.listing_recipe", address_key="x||", **fields)


class TestBackfillLandFields:
    def test_fills_once_and_touches_nothing_else(self):
        seen = timezone.now() - timedelta(days=5)
        plot = make(property_type="plot", raw_data=PLOT_RAW)
        reserved = make(raw_data={"availability": "reserved", "availability_marks": ["Rez."]})
        Listing.objects.filter(pk__in=[plot.pk, reserved.pk]).update(last_seen_at=seen)

        output = run()

        assert "Filled is_reserved on 1 listings." in output
        assert "Filled land_purpose on 1 listings." in output
        assert "Filled utilities on 1 listings." in output
        plot.refresh_from_db()
        reserved.refresh_from_db()
        assert plot.land_purpose == "house_plot"
        assert plot.utilities == ["electricity", "water", "paved_road"]
        assert plot.is_reserved is False
        assert reserved.is_reserved is True
        assert reserved.land_purpose == "" and reserved.utilities == []
        assert plot.last_seen_at == seen and reserved.last_seen_at == seen
        assert not ListingChange.objects.exists()

        again = run()
        assert "Filled is_reserved on 0 listings." in again
        assert "Filled land_purpose on 0 listings." in again
        assert "Filled utilities on 0 listings." in again
        assert Listing.objects.count() == 2

    def test_values_already_there_are_never_rewritten(self):
        purpose = make(land_purpose="forest", raw_data={"land_purpose": "Namų valda"})
        utilities = make(utilities=["gas"], raw_data={"features": ["Elektra"]})
        flagged = make(is_reserved=True, raw_data={})

        output = run()

        assert "Filled land_purpose on 0 listings." in output
        assert "Filled utilities on 0 listings." in output
        assert "Filled is_reserved on 0 listings." in output
        for row in (purpose, utilities, flagged):
            row.refresh_from_db()
        assert purpose.land_purpose == "forest"
        assert utilities.utilities == ["gas"]
        assert flagged.is_reserved is True  # nothing is ever set back to False

    def test_rows_that_name_nothing_stay_blank(self):
        no_field = make(raw_data={"land_purpose": "  ", "description": "Elektra, vanduo"})
        none_named = make(raw_data={"features": ["Tvora"], "utilities": []})
        sold = make(raw_data={"availability": "sold"})

        output = run()

        assert "Filled land_purpose on 0 listings." in output
        assert "Filled utilities on 0 listings." in output
        assert "Filled is_reserved on 0 listings." in output
        for row in (no_field, none_named, sold):
            row.refresh_from_db()
            assert (row.land_purpose, row.utilities, row.is_reserved) == ("", [], False)

    def test_an_unknown_stated_purpose_is_other(self):
        row = make(raw_data={"land_purpose": "Pagalbinio ūkio"})
        run()
        row.refresh_from_db()
        assert row.land_purpose == "other"

    def test_dry_run_counts_and_writes_nothing(self):
        plot = make(property_type="plot", raw_data=PLOT_RAW)
        reserved = make(raw_data={"availability": "reserved"})

        output = run("--dry-run")

        assert "Would fill is_reserved on 1 listings." in output
        assert "Would fill land_purpose on 1 listings." in output
        assert "Would fill utilities on 1 listings." in output
        plot.refresh_from_db()
        reserved.refresh_from_db()
        assert (plot.land_purpose, plot.utilities) == ("", [])
        assert reserved.is_reserved is False

    def test_rows_with_the_same_value_are_filled_together(self):
        rows = [
            make(raw_data={"land_purpose": "Namų valdos", "utilities": ["Dujos"]}) for _ in range(3)
        ]
        output = run()
        assert "Filled land_purpose on 3 listings." in output
        assert "Filled utilities on 3 listings." in output
        assert set(
            Listing.objects.filter(pk__in=[r.pk for r in rows]).values_list(
                "land_purpose", flat=True
            )
        ) == {"house_plot"}
