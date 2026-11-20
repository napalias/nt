"""Listing.search_text stays the folded title + description + address + city on every write
path, and migration 0009 fills it for existing rows."""

import importlib
from decimal import Decimal

import pytest
from django.apps import apps as django_apps
from model_bakery import baker

from apps.listings.models import Listing, build_search_text

pytestmark = pytest.mark.django_db


def stored(listing: Listing) -> str:
    return Listing.objects.values_list("search_text", flat=True).get(pk=listing.pk)


def make(**fields) -> Listing:
    fields.setdefault("title", "Namas prie MIŠKO")
    fields.setdefault("description", "Šulinys kieme")
    fields.setdefault("address_raw", "Žalioji g. 5")
    fields.setdefault("city", "Kretinga")
    return baker.make(Listing, **fields)


def test_build_search_text_folds_all_four_fields():
    assert build_search_text("Namas  MIŠKE", "Šulinys", "Žalioji g.", "Kretinga") == (
        "namas miske sulinys zalioji g. kretinga"
    )
    assert build_search_text("", "", "", "") == ""


def test_create_fills_it():
    listing = make()

    assert stored(listing) == "namas prie misko sulinys kieme zalioji g. 5 kretinga"


@pytest.mark.parametrize("field", ["title", "description", "address_raw", "city"])
def test_save_with_update_fields_naming_a_source_field_rewrites_it(field):
    listing = make()
    setattr(listing, field, "Ąžuolas")

    listing.save(update_fields=[field])

    assert "azuolas" in stored(listing)


def test_save_with_unrelated_update_fields_leaves_it_alone():
    listing = make()
    Listing.objects.filter(pk=listing.pk).update(search_text="sentinel")
    listing.refresh_from_db()

    listing.price = Decimal("1000")
    listing.save(update_fields=["price"])

    assert stored(listing) == "sentinel"


def test_update_or_create_keeps_it_current():
    """The scrapers' write pipeline upserts with update_or_create(defaults=...), which saves
    with update_fields = the defaults' keys."""
    listing = make(source="domoplius", source_id="X-1")

    Listing.objects.update_or_create(
        source="domoplius", source_id="X-1", defaults={"title": "Sodyba prie ežero"}
    )

    assert "sodyba prie ezero" in stored(listing)


def test_price_per_sqm_follows_a_price_written_with_update_fields():
    listing = make(price=Decimal("100000"), area_sqm=Decimal("100"))
    listing.price = Decimal("150000")

    listing.save(update_fields=["price"])

    listing.refresh_from_db()
    assert listing.price_per_sqm == Decimal("1500.00")


def test_migration_backfill_fills_every_row_across_batches(monkeypatch):
    rows = [make(title=f"Namas Nr. {n}", description="Miškas") for n in range(3)]
    Listing.objects.update(search_text="")
    migration = importlib.import_module("apps.listings.migrations.0009_listing_search_text")
    monkeypatch.setattr(migration, "BATCH_SIZE", 2)  # one full batch and one partial

    migration.fill_search_text(django_apps, None)

    assert [stored(row) for row in rows] == [
        f"namas nr. {n} miskas zalioji g. 5 kretinga" for n in range(3)
    ]
