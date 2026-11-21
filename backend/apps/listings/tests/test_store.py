"""apps/listings/store.save_scraped against a real test database: create, unchanged, price
history (down, up, removed, appearing), reactivation, the description rules, and the columns
a scrape must never touch."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from io import StringIO

import pytest
from django.contrib.gis.geos import Point
from django.core.management import call_command
from django.utils import timezone
from model_bakery import baker

from apps.listings.models import Listing, PriceChange, ScrapeRun
from apps.listings.normalize import legacy_source_id, stable_source_id
from apps.listings.store import save_scraped
from apps.personal.models import ListingMark
from apps.personal.scoring import active_rules, score_text

pytestmark = pytest.mark.django_db

URL = "https://domoplius.lt/skelbimai/namas-kretingoje-123.html"
SCRAPED_AT = datetime(2026, 11, 20, 6, 0, tzinfo=UTC)


def fields(**overrides):
    """A field dict as DjangoWritePipeline builds it."""
    data = {
        "source": "domoplius",
        "source_id": "123",
        "source_url": URL,
        "content_hash": "hash-1",
        "title": "Namas Kretingoje",
        "description_raw": "Geras namas.",
        "property_type": "house",
        "listing_type": "sale",
        "price": 120000.0,
        "currency": "EUR",
        "area_sqm": 100.0,
        "plot_area_ares": 8.5,
        "rooms": 4,
        "floor": None,
        "total_floors": 2,
        "year_built": 2024,
        "building_type": "",
        "heating_type": "",
        "energy_class": "",
        "is_new_construction": True,
        "address_raw": "Kretingos r. sav., Kretingoje, Trakų g. 5",
        "address_key": "kretinga|traku|5",
        "city": "Kretinga",
        "municipality": "",
        "district": "",
        "location": Point(21.24, 55.88, srid=4326),
        "location_precision": "street",
        "cadastral_number": "",
        "photo_urls": ["https://img.example.lt/1.jpg"],
        "scraped_at": SCRAPED_AT,
        "raw_data": {"k": "v"},
    }
    data.update(overrides)
    return data


def history(listing):
    return list(
        PriceChange.objects.filter(listing=listing)
        .order_by("pk")
        .values_list("old_price", "new_price")
    )


class TestCreate:
    def test_new_ad_is_created_with_its_first_price(self):
        listing, outcome = save_scraped(fields(), run_id=None)

        assert outcome == "created"
        listing.refresh_from_db()
        assert listing.price == Decimal("120000.00")
        assert listing.area_sqm == Decimal("100.00")
        assert listing.plot_area_ares == Decimal("8.50")
        assert listing.price_per_sqm == Decimal("1200.00")
        assert listing.address_key == "kretinga|traku|5"
        assert listing.description == listing.description_raw == "Geras namas."
        assert listing.description_clean == ""
        assert listing.is_active and listing.missed_scans == 0
        assert listing.previous_price is None and listing.price_changed_at is None
        assert history(listing) == [(None, Decimal("120000.00"))]

    def test_first_price_is_credited_to_the_run(self):
        run = baker.make(ScrapeRun, spider="domoplius", started_at=timezone.now())
        listing, _ = save_scraped(fields(), run_id=run.pk)
        assert PriceChange.objects.get(listing=listing).scrape_run == run

    def test_unknown_run_id_is_ignored_not_fatal(self):
        listing, _ = save_scraped(fields(), run_id=987654)
        assert PriceChange.objects.get(listing=listing).scrape_run is None

    def test_ad_without_a_price_has_no_history(self):
        listing, outcome = save_scraped(fields(price=None), run_id=None)
        assert outcome == "created"
        assert history(listing) == []


class TestUnchanged:
    def test_same_content_only_records_the_sighting(self):
        listing, _ = save_scraped(fields(), run_id=None)
        Listing.objects.filter(pk=listing.pk).update(
            last_seen_at=timezone.now() - timedelta(days=3), missed_scans=2, title="edited"
        )
        later = SCRAPED_AT + timedelta(days=1)

        again, outcome = save_scraped(fields(scraped_at=later), run_id=None)

        assert outcome == "unchanged"
        assert again.pk == listing.pk
        again.refresh_from_db()
        assert again.scraped_at == later
        assert again.last_seen_at > timezone.now() - timedelta(minutes=1)
        assert again.missed_scans == 0
        assert again.title == "edited"  # nothing else was rewritten
        assert history(again) == [(None, Decimal("120000.00"))]

    def test_float_and_decimal_prices_are_one_price(self):
        save_scraped(fields(price=120000.0), run_id=None)
        _, outcome = save_scraped(fields(price=Decimal("120000.00")), run_id=None)
        assert outcome == "unchanged"
        assert PriceChange.objects.count() == 1


class TestPriceHistory:
    def test_price_down(self):
        run = baker.make(ScrapeRun, spider="domoplius", started_at=timezone.now())
        listing, _ = save_scraped(fields(), run_id=None)

        _, outcome = save_scraped(fields(price=110000, content_hash="hash-2"), run_id=run.pk)

        assert outcome == "updated"
        listing.refresh_from_db()
        assert listing.price == Decimal("110000.00")
        assert listing.previous_price == Decimal("120000.00")
        assert listing.price_changed_at is not None
        assert history(listing) == [
            (None, Decimal("120000.00")),
            (Decimal("120000.00"), Decimal("110000.00")),
        ]
        assert PriceChange.objects.order_by("pk").last().scrape_run == run

    def test_price_up(self):
        listing, _ = save_scraped(fields(), run_id=None)
        save_scraped(fields(price="125000.50", content_hash="hash-2"), run_id=None)
        listing.refresh_from_db()
        assert listing.price == Decimal("125000.50")
        assert listing.previous_price == Decimal("120000.00")
        assert history(listing)[-1] == (Decimal("120000.00"), Decimal("125000.50"))

    def test_price_removed_and_back(self):
        listing, _ = save_scraped(fields(), run_id=None)
        save_scraped(fields(price=None, content_hash="hash-2"), run_id=None)
        listing.refresh_from_db()
        assert listing.price is None
        assert listing.previous_price == Decimal("120000.00")

        save_scraped(fields(price=118000, content_hash="hash-3"), run_id=None)
        listing.refresh_from_db()
        assert listing.previous_price is None
        assert history(listing) == [
            (None, Decimal("120000.00")),
            (Decimal("120000.00"), None),
            (None, Decimal("118000.00")),
        ]

    def test_other_change_without_price_change_writes_no_history(self):
        listing, _ = save_scraped(fields(), run_id=None)
        _, outcome = save_scraped(fields(title="Naujas", content_hash="hash-2"), run_id=None)
        assert outcome == "updated"
        listing.refresh_from_db()
        assert listing.title == "Naujas"
        assert listing.previous_price is None
        assert len(history(listing)) == 1

    def test_history_is_never_rewritten(self):
        listing, _ = save_scraped(fields(), run_id=None)
        first = PriceChange.objects.get(listing=listing)
        save_scraped(fields(price=100000, content_hash="hash-2"), run_id=None)
        first.refresh_from_db()
        assert (first.old_price, first.new_price) == (None, Decimal("120000.00"))


class TestReactivation:
    def test_inactive_ad_that_comes_back_is_active_again(self):
        listing, _ = save_scraped(fields(), run_id=None)
        Listing.objects.filter(pk=listing.pk).update(
            is_active=False,
            missed_scans=3,
            inactive_since=timezone.now() - timedelta(days=2),
            inactive_reason=Listing.InactiveReason.NOT_SEEN,
        )

        again, outcome = save_scraped(fields(), run_id=None)

        assert outcome == "updated"  # a return is a change the owner sees
        again.refresh_from_db()
        assert again.is_active
        assert again.missed_scans == 0
        assert again.inactive_since is None
        assert again.inactive_reason == ""
        assert len(history(again)) == 1  # the price did not change


class TestDescription:
    def test_clean_text_survives_while_the_raw_text_is_unchanged(self):
        listing, _ = save_scraped(fields(), run_id=None)
        Listing.objects.filter(pk=listing.pk).update(
            description_clean="Švarus tekstas", description="Švarus tekstas"
        )
        save_scraped(fields(content_hash="hash-2", price=119000), run_id=None)
        listing.refresh_from_db()
        assert listing.description == "Švarus tekstas"
        assert listing.description_clean == "Švarus tekstas"
        assert listing.description_raw == "Geras namas."

    def test_clean_text_dropped_when_the_raw_text_changes(self):
        listing, _ = save_scraped(fields(), run_id=None)
        Listing.objects.filter(pk=listing.pk).update(
            description_clean="Švarus tekstas", description="Švarus tekstas"
        )
        save_scraped(
            fields(content_hash="hash-2", description_raw="Visai naujas aprašymas."), run_id=None
        )
        listing.refresh_from_db()
        assert listing.description == "Visai naujas aprašymas."
        assert listing.description_raw == "Visai naujas aprašymas."
        assert listing.description_clean == ""


class TestUntouched:
    def test_owner_marks_and_derived_columns_survive_an_update(self):
        listing, _ = save_scraped(fields(), run_id=None)
        mark = ListingMark.objects.create(listing=listing, is_favourite=True, note="Skambinti")
        checked = timezone.now() - timedelta(hours=5)
        Listing.objects.filter(pk=listing.pk).update(
            keyword_score=4.5,
            keyword_hits=["miškas"],
            last_checked_at=checked,
            last_check_result=Listing.CheckResult.OK,
        )

        save_scraped(fields(price=99000, content_hash="hash-2"), run_id=None)

        listing.refresh_from_db()
        mark.refresh_from_db()
        assert mark.is_favourite and mark.note == "Skambinti"
        # The store never writes the ranking columns. They are derived: when an update
        # rewrites the ad's text, the keyword-scoring signal (apps/personal/signals.py)
        # recomputes them from the rules, so the made-up 4.5 above does not survive.
        score, hits = score_text(listing.search_text, active_rules())
        assert listing.keyword_score == score
        assert listing.keyword_hits == hits
        assert listing.last_checked_at == checked
        assert listing.last_check_result == Listing.CheckResult.OK
        assert Listing.objects.count() == 1

    def test_first_seen_is_kept(self):
        listing, _ = save_scraped(fields(), run_id=None)
        first_seen = listing.first_seen_at
        save_scraped(fields(price=99000, content_hash="hash-2"), run_id=None)
        listing.refresh_from_db()
        assert listing.first_seen_at == first_seen


class TestContract:
    def test_unknown_field_is_refused(self):
        with pytest.raises(ValueError, match="may not write"):
            save_scraped(fields(keyword_score=10), run_id=None)
        assert Listing.objects.count() == 0

    def test_missing_required_field_is_refused(self):
        with pytest.raises(ValueError, match="missing required"):
            save_scraped(fields(source_id=""), run_id=None)

    def test_bad_price_is_refused(self):
        with pytest.raises(ValueError, match="Not a decimal"):
            save_scraped(fields(price="abc"), run_id=None)


class TestLegacyIds:
    def test_row_keyed_by_the_old_url_digest_is_moved_not_duplicated(self):
        url = "https://pamario-nt.lt/objektas/namas-kretingoje"
        old = baker.make_recipe(
            "listings.listing_recipe", source="pamario_nt", source_id=legacy_source_id(url)
        )
        new_id = stable_source_id("pamario_nt", url, None)

        listing, outcome = save_scraped(
            fields(source="pamario_nt", source_id=new_id, source_url=url), run_id=None
        )

        assert outcome == "updated"
        assert listing.pk == old.pk
        assert Listing.objects.count() == 1
        old.refresh_from_db()
        assert old.source_id == new_id


class TestBackfill:
    def run(self, *args):
        out = StringIO()
        call_command("backfill_listing_fields", *args, stdout=out)
        return out.getvalue()

    def test_fills_keys_and_first_prices_once(self):
        first_seen = timezone.now() - timedelta(days=30)
        old = baker.make_recipe(
            "listings.listing_recipe",
            address_raw="Kretingos r. sav., Kretingoje, Trakų g. 5",
            city="Kretinga",
            address_key="",
            price=150000,
        )
        Listing.objects.filter(pk=old.pk).update(first_seen_at=first_seen)
        keyed = baker.make_recipe("listings.listing_recipe", address_key="palanga||", price=None)
        with_history, _ = save_scraped(fields(), run_id=None)

        output = self.run()

        assert "Filled address_key on 1 listings." in output
        assert "Created 1 first price-history rows." in output
        old.refresh_from_db()
        keyed.refresh_from_db()
        assert old.address_key == "kretinga|traku|5"
        assert keyed.address_key == "palanga||"  # never rewritten
        change = PriceChange.objects.get(listing=old)
        assert (change.old_price, change.new_price) == (None, Decimal("150000.00"))
        assert change.changed_at == first_seen
        assert PriceChange.objects.filter(listing=with_history).count() == 1

        again = self.run()
        assert "Filled address_key on 0 listings." in again
        assert "Created 0 first price-history rows." in again
        assert PriceChange.objects.count() == 2
        assert Listing.objects.count() == 3

    def test_dry_run_writes_nothing(self):
        row = baker.make_recipe("listings.listing_recipe", address_key="", price=1000)
        output = self.run("--dry-run")
        assert "Would fill address_key on 1 listings." in output
        assert "Would create 1 first price-history rows." in output
        row.refresh_from_db()
        assert row.address_key == ""
        assert PriceChange.objects.count() == 0
