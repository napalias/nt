"""The columns and tables added for the improvements run (migration 0008)."""

from datetime import timedelta

import pytest
from django.contrib.gis.geos import Point
from django.db import IntegrityError, transaction
from django.utils import timezone
from model_bakery import baker

from apps.classifier.models import DedupPair
from apps.listings.models import AttentionItem, Listing, PriceChange, ScrapeRun, SourceState

pytestmark = pytest.mark.django_db


def _listing(**kwargs) -> Listing:
    return baker.make(Listing, location=Point(21.2420, 55.8835, srid=4326), **kwargs)


class TestLastSeenAt:
    def test_saving_a_listing_does_not_move_last_seen_at(self):
        """An admin edit or a cleanup is not a sighting on the portal (it was auto_now)."""
        seen = timezone.now() - timedelta(days=5)
        listing = _listing(last_seen_at=seen)

        listing.title = "Pataisytas pavadinimas"
        listing.save()

        listing.refresh_from_db()
        assert listing.last_seen_at == seen

    def test_a_new_listing_is_seen_now(self):
        before = timezone.now()

        listing = _listing()

        assert listing.last_seen_at >= before


class TestListingDefaults:
    def test_lifecycle_and_ranking_fields_start_neutral(self):
        listing = _listing()

        assert listing.missed_scans == 0
        assert listing.inactive_since is None
        assert listing.inactive_reason == ""
        assert listing.previous_price is None
        assert listing.price_changed_at is None
        assert listing.keyword_score == 0
        assert listing.keyword_hits == []
        assert listing.address_key == ""


class TestPriceChange:
    def test_history_is_newest_first(self):
        listing = _listing(price=200_000)
        now = timezone.now()
        PriceChange.objects.create(
            listing=listing, old_price=None, new_price=210_000, changed_at=now - timedelta(days=9)
        )
        PriceChange.objects.create(
            listing=listing, old_price=210_000, new_price=200_000, changed_at=now
        )

        prices = [change.new_price for change in listing.price_changes.all()]

        assert prices == [200_000, 210_000]


class TestScrapeRunDefaults:
    def test_a_run_is_a_first_attempt_with_unknown_walk(self):
        run = baker.make(ScrapeRun, spider="domoplius", started_at=timezone.now())

        assert run.attempt == 1
        assert run.retry_of is None
        assert run.walk_complete is None
        assert run.property_type == ""


class TestSourceState:
    def test_one_row_per_source(self):
        SourceState.objects.create(spider="domoplius")

        with pytest.raises(IntegrityError), transaction.atomic():
            SourceState.objects.create(spider="domoplius")

    def test_starts_unknown_with_no_session(self):
        state = SourceState.objects.create(spider="realu")

        assert state.health == SourceState.Health.UNKNOWN
        assert state.session_status == SourceState.Session.NONE
        assert state.consecutive_failures == 0


class TestAttentionItem:
    def test_only_one_open_item_per_source_and_kind(self):
        AttentionItem.objects.create(spider="aruodas", kind=AttentionItem.Kind.CAPTCHA)

        with pytest.raises(IntegrityError), transaction.atomic():
            AttentionItem.objects.create(spider="aruodas", kind=AttentionItem.Kind.CAPTCHA)

    def test_a_closed_item_does_not_block_a_new_one(self):
        AttentionItem.objects.create(
            spider="aruodas",
            kind=AttentionItem.Kind.CAPTCHA,
            status=AttentionItem.Status.RESOLVED,
        )

        again = AttentionItem.objects.create(spider="aruodas", kind=AttentionItem.Kind.CAPTCHA)

        assert again.status == AttentionItem.Status.OPEN

    def test_other_kinds_of_the_same_source_may_be_open_together(self):
        AttentionItem.objects.create(spider="aruodas", kind=AttentionItem.Kind.CAPTCHA)

        AttentionItem.objects.create(spider="aruodas", kind=AttentionItem.Kind.LOGIN)

        assert AttentionItem.objects.filter(spider="aruodas").count() == 2


class TestDedupPair:
    def test_a_pair_is_stored_once(self):
        a, b = _listing(), _listing()
        DedupPair.objects.create(
            listing_a=a, listing_b=b, content_key="k1", decision="same", decided_by="fuzzy"
        )

        with pytest.raises(IntegrityError), transaction.atomic():
            DedupPair.objects.create(
                listing_a=a, listing_b=b, content_key="k2", decision="different", decided_by="ai"
            )

    def test_the_lower_id_must_come_first(self):
        a, b = _listing(), _listing()

        with pytest.raises(IntegrityError), transaction.atomic():
            DedupPair.objects.create(
                listing_a=b, listing_b=a, content_key="k", decision="same", decided_by="manual"
            )
