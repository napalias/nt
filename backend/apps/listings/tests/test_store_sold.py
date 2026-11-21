"""apps/listings/store.switch_off_sold against a real test database: an ad the portal now
marks sold is switched off at once ("stale", "Nebegalioja") and nothing else about it changes;
a sold ad the database does not hold creates nothing; an ad offered for sale again later comes
back on through the ordinary sighting path (save_scraped)."""

from datetime import timedelta

import pytest
from django.utils import timezone

from apps.listings.lifecycle import apply_scan_result
from apps.listings.models import Listing, PriceChange
from apps.listings.normalize import legacy_source_id
from apps.listings.store import save_scraped, switch_off_sold
from apps.listings.tests.test_lifecycle import _ad, _resight, _run
from apps.listings.tests.test_store import URL, fields
from apps.personal.models import DislikedLocation, ListingMark

pytestmark = pytest.mark.django_db


def sold(**overrides):
    """What AvailabilityPipeline passes for one sold ad."""
    identity = {"source": "domoplius", "source_id": "123", "source_url": URL}
    identity.update(overrides)
    return identity


def counts() -> dict[str, int]:
    return {
        "listings": Listing.objects.count(),
        "prices": PriceChange.objects.count(),
        "marks": ListingMark.objects.count(),
        "disliked": DislikedLocation.objects.count(),
    }


def snapshot(listing: Listing) -> dict:
    """Every column of the row except the three the switch-off writes."""
    row = Listing.objects.filter(pk=listing.pk).values().get()
    for name in ("is_active", "inactive_since", "inactive_reason"):
        row.pop(name)
    return row


class TestHeldAdSeenSold:
    def test_is_switched_off_with_the_stale_reason(self):
        listing, _ = save_scraped(fields(), run_id=None)
        before = timezone.now()

        row, outcome = switch_off_sold(**sold())

        assert outcome == "switched_off"
        listing.refresh_from_db()
        assert listing.is_active is False
        assert listing.inactive_reason == Listing.InactiveReason.STALE
        assert listing.get_inactive_reason_display() == "Nebegalioja"
        assert listing.inactive_since is not None and listing.inactive_since >= before
        assert row.pk == listing.pk and row.is_active is False

    def test_nothing_else_about_it_changes(self):
        listing, _ = save_scraped(fields(), run_id=None)
        save_scraped(fields(price=115000, content_hash="hash-2"), run_id=None)  # history: 2
        mark = ListingMark.objects.create(listing=listing, is_favourite=True, note="Skambinti")
        Listing.objects.filter(pk=listing.pk).update(
            missed_scans=1,
            last_checked_at=timezone.now() - timedelta(hours=3),
            last_check_result=Listing.CheckResult.OK,
        )
        listing.refresh_from_db()
        row_before, counts_before = snapshot(listing), counts()
        prices_before = list(PriceChange.objects.filter(listing=listing).values())

        switch_off_sold(**sold())

        assert snapshot(listing) == row_before  # last_seen_at, price, text, scores, checks
        assert counts() == counts_before  # nothing created, nothing deleted
        assert list(PriceChange.objects.filter(listing=listing).values()) == prices_before
        mark.refresh_from_db()
        assert mark.is_favourite and mark.note == "Skambinti"

    def test_a_row_keyed_by_the_old_url_digest_is_found(self):
        old_id = legacy_source_id(URL)
        listing, _ = save_scraped(fields(source_id=old_id), run_id=None)

        _, outcome = switch_off_sold(**sold())

        assert outcome == "switched_off"
        listing.refresh_from_db()
        assert listing.is_active is False
        assert listing.source_id == old_id  # not moved: only a for-sale sighting moves it

    def test_seen_sold_again_changes_nothing_more(self):
        listing, _ = save_scraped(fields(), run_id=None)
        switch_off_sold(**sold())
        listing.refresh_from_db()
        first = snapshot(listing), listing.inactive_since

        _, outcome = switch_off_sold(**sold())

        assert outcome == "already_inactive"
        listing.refresh_from_db()
        assert (snapshot(listing), listing.inactive_since) == first

    def test_an_ad_switched_off_for_another_reason_keeps_it(self):
        listing, _ = save_scraped(fields(), run_id=None)
        since = timezone.now() - timedelta(days=4)
        Listing.objects.filter(pk=listing.pk).update(
            is_active=False, inactive_since=since, inactive_reason=Listing.InactiveReason.MANUAL
        )

        _, outcome = switch_off_sold(**sold())

        assert outcome == "already_inactive"
        listing.refresh_from_db()
        assert (listing.inactive_reason, listing.inactive_since) == (
            Listing.InactiveReason.MANUAL,
            since,
        )

    def test_another_source_with_the_same_id_is_not_touched(self):
        listing, _ = save_scraped(fields(), run_id=None)

        _, outcome = switch_off_sold(**sold(source="skelbiu"))

        assert outcome == "not_held"
        listing.refresh_from_db()
        assert listing.is_active is True


class TestSoldAdNotHeld:
    def test_creates_nothing(self):
        save_scraped(fields(source_id="999", source_url=URL.replace("123", "999")), run_id=None)
        before = counts()

        row, outcome = switch_off_sold(**sold())

        assert (row, outcome) == (None, "not_held")
        assert counts() == before
        assert not Listing.objects.filter(source_id="123").exists()


class TestForSaleAgain:
    def test_a_later_for_sale_sighting_switches_it_back_on(self):
        listing, _ = save_scraped(fields(), run_id=None)
        mark = ListingMark.objects.create(listing=listing, note="Patiko")
        switch_off_sold(**sold())

        again, outcome = save_scraped(fields(), run_id=None)

        assert outcome == "updated"  # a return is a change the owner sees
        again.refresh_from_db()
        assert again.pk == listing.pk
        assert again.is_active is True
        assert (again.inactive_since, again.inactive_reason, again.missed_scans) == (None, "", 0)
        assert PriceChange.objects.filter(listing=again).count() == 1  # same price, no entry
        mark.refresh_from_db()
        assert mark.note == "Patiko"
        assert Listing.objects.count() == 1


class TestRemovedAdDetection:
    """The scrapers drop a sold item after switching its row off, and the recorder counts the
    dropped item's URL as present. Neither that scan nor a later one may touch the row."""

    @pytest.fixture(autouse=True)
    def no_telegram(self, settings):
        settings.TELEGRAM_BOT_TOKEN = ""
        settings.TELEGRAM_CHAT_ID = ""

    def test_a_sold_ad_is_no_miss_in_its_scan_nor_in_later_ones(self):
        held = _ad(seen_day=0)
        _, outcome = switch_off_sold(
            source=held.source, source_id=held.source_id, source_url=held.source_url
        )
        assert outcome == "switched_off"
        held.refresh_from_db()
        switched_off = snapshot(held), held.inactive_since, held.inactive_reason

        steady = [_ad() for _ in range(4)]
        for day in (10, 11, 12, 13):  # past INACTIVE_AFTER_MISSED_SCANS complete scans
            run = _run(day=day)
            _resight(steady, run)
            present = {held.source_url} if day == 10 else set()  # the scan that saw it sold
            result = apply_scan_result(run, present_urls=present)
            assert result["applied"] is True
            assert result["unseen"] == 0  # only active ads are in scope

        held.refresh_from_db()
        assert (snapshot(held), held.inactive_since, held.inactive_reason) == switched_off
        assert held.inactive_reason == Listing.InactiveReason.STALE


class TestContract:
    @pytest.mark.parametrize("missing", ["source", "source_id", "source_url"])
    def test_an_incomplete_identity_is_refused(self, missing):
        with pytest.raises(ValueError):
            switch_off_sold(**sold(**{missing: ""}))
