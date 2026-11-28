"""`manage.py scrub_descriptions`: the broker's signature cut out of stored descriptions in place,
for the ads no scan sees again. No change-log row, the AI-cleaned text and the owner's layer
kept, nothing deleted, idempotent."""

from io import StringIO

import pytest
from django.contrib.gis.geos import Point
from django.core.management import call_command
from model_bakery import baker

from apps.listings.models import Listing, ListingChange
from apps.listings.store import save_scraped
from apps.listings.tests.test_store import fields
from apps.listings.tests.test_store_signature import (
    CLEAN,
    FACTS,
    ONE_LINE,
    SIGNED,
    SIGNED_ONE_LINE,
    rescan,
    rows,
)
from apps.personal.models import ListingMark

pytestmark = pytest.mark.django_db


def ad(source: str, description_raw: str, **extra) -> Listing:
    defaults = {
        "source": source,
        "location": Point(21.24, 55.88, srid=4326),
        "description_raw": description_raw,
        "description": extra.pop("description", description_raw),
        "content_hash": "hash-old",
        "is_active": False,
    }
    return baker.make(Listing, **{**defaults, **extra})


def run(*args: str) -> str:
    out = StringIO()
    call_command("scrub_descriptions", *args, stdout=out)
    return out.getvalue()


def test_dry_run_writes_nothing_and_names_the_sources():
    skelbiu = ad("skelbiu", SIGNED)
    realu = ad("realu", SIGNED_ONE_LINE)
    ad("alio", FACTS)

    out = run("--dry-run")

    assert "2 inactive ads would change." in out
    assert "  realu: 1" in out and "  skelbiu: 1" in out and "alio" not in out
    assert "Dry run: nothing was written." in out
    for listing, text in ((skelbiu, SIGNED), (realu, SIGNED_ONE_LINE)):
        listing.refresh_from_db()
        assert listing.description_raw == listing.description == text


def test_a_run_scrubs_in_place_and_keeps_the_owners_layer():
    cleaned = ad("skelbiu", SIGNED, description_clean=CLEAN, description=CLEAN)
    raw_only = ad("realu", SIGNED_ONE_LINE)
    mark = baker.make(ListingMark, listing=cleaned, is_favourite=True, note="Patiko kiemas")

    out = run()

    assert "2 inactive ads changed." in out
    cleaned.refresh_from_db()
    assert cleaned.description_raw == FACTS
    assert cleaned.description == cleaned.description_clean == CLEAN
    assert cleaned.content_hash == "hash-old"
    raw_only.refresh_from_db()
    assert raw_only.description_raw == raw_only.description == ONE_LINE
    assert "pliusas" not in raw_only.search_text  # what keyword filters match follows
    assert not ListingChange.objects.exists()
    mark.refresh_from_db()
    assert mark.is_favourite and mark.note == "Patiko kiemas"
    assert Listing.objects.count() == 2


def test_active_ads_only_with_all():
    active = ad("skelbiu", SIGNED, is_active=True)
    assert "0 inactive ads changed." in run()
    active.refresh_from_db()
    assert active.description_raw == SIGNED

    assert "1 ads changed." in run("--all")
    active.refresh_from_db()
    assert active.description_raw == FACTS


def test_a_second_run_changes_nothing():
    listing = ad("skelbiu", SIGNED)
    run()
    listing.refresh_from_db()
    after_first = (listing.description_raw, listing.description)

    assert "0 inactive ads changed." in run()
    listing.refresh_from_db()
    assert (listing.description_raw, listing.description) == after_first


def test_a_scrubbed_ad_that_comes_back_is_not_a_sellers_change():
    listing, _ = save_scraped(fields(description_raw=SIGNED), run_id=None)
    Listing.objects.filter(pk=listing.pk).update(
        is_active=False, description_clean=CLEAN, description=CLEAN
    )
    run()
    rescan(FACTS)
    assert rows(listing) == []
    listing.refresh_from_db()
    assert listing.is_active and listing.description_clean == CLEAN
