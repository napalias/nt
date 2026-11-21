"""The write path and removed-ad detection run against each other (items 1, 3 and 4).

apps/listings/store.save_scraped stamps a sighting; apps/listings/lifecycle.apply_scan_result
reads the sightings when the crawl closes. Each has its own tests on hand-set rows. Here a
crawl is played as it really runs: the run row first, every sighting through the store, then
the lifecycle step on the finished row.
"""

import io
from datetime import datetime, timedelta
from decimal import Decimal
from unittest.mock import patch

import pytest
from django.contrib.gis.geos import Point
from django.core import mail
from django.core.management import call_command
from django.utils import timezone
from model_bakery import baker

from apps.listings import attention
from apps.listings.lifecycle import apply_scan_result
from apps.listings.models import AttentionItem, Listing, PriceChange, ScrapeRun
from apps.listings.sources import get_source
from apps.listings.store import save_scraped
from apps.personal.models import ListingMark

pytestmark = pytest.mark.django_db

T0 = timezone.now() - timedelta(days=30)
ADS = ["a", "b", "c", "d", "e", "f"]


@pytest.fixture(autouse=True)
def no_telegram(settings):
    """A tripped guard tells the owner through apps.listings.channels: e-mail goes to Django's
    locmem outbox in tests, Telegram is never configured here."""
    settings.TELEGRAM_BOT_TOKEN = ""
    settings.TELEGRAM_CHAT_ID = ""
    settings.DIGEST_CHANNELS = []


def _fields(source_id: str, price: float = 120000.0) -> dict:
    """A field dict as DjangoWritePipeline builds it, for one domoplius house ad."""
    return {
        "source": "domoplius",
        "source_id": source_id,
        "source_url": f"https://domoplius.lt/skelbimai/namas-{source_id}.html",
        "content_hash": f"hash-{source_id}-{price}",
        "title": f"Namas {source_id}",
        "description_raw": "Namas.",
        "property_type": "house",
        "listing_type": "sale",
        "price": price,
        "currency": "EUR",
        "area_sqm": 100.0,
        "plot_area_ares": 8.5,
        "rooms": 4,
        "floor": None,
        "total_floors": 2,
        "year_built": 2010,
        "building_type": "",
        "heating_type": "",
        "energy_class": "",
        "is_new_construction": False,
        "address_raw": "Kretinga",
        "address_key": "",
        "city": "Kretinga",
        "municipality": "",
        "district": "",
        "location": Point(21.24, 55.88, srid=4326),
        "location_precision": "city",
        "cadastral_number": "",
        "photo_urls": [],
        "scraped_at": T0,
        "raw_data": {},
    }


def _crawl(day: int, sighted: dict[str, float] | list[str]) -> dict:
    """One complete domoplius house scan on `day` that sights the given ads (a dict gives each
    its price). Returns what the lifecycle step reported."""
    prices = sighted if isinstance(sighted, dict) else dict.fromkeys(sighted, 120000.0)
    started: datetime = T0 + timedelta(days=day)
    source = get_source("domoplius")
    run = baker.make(
        ScrapeRun,
        spider="domoplius",
        property_type="house",
        status=ScrapeRun.Status.RUNNING,
        started_at=started,
        args=source.crawl_args(source.target("house"), {}),
    )
    with patch("django.utils.timezone.now", return_value=started + timedelta(minutes=1)):
        for source_id, price in prices.items():
            save_scraped(_fields(source_id, price), run_id=run.pk)
    ScrapeRun.objects.filter(pk=run.pk).update(
        status=ScrapeRun.Status.OK,
        walk_complete=True,
        items_saved=len(prices),
        finished_at=started + timedelta(minutes=10),
    )
    with patch("django.utils.timezone.now", return_value=started + timedelta(minutes=10)):
        return apply_scan_result(run)


def _ad(source_id: str) -> Listing:
    return Listing.objects.get(source="domoplius", source_id=source_id)


def test_an_ad_missing_from_three_scans_is_switched_off_and_comes_back_on_a_sighting():
    assert _crawl(0, ADS)["applied"] is True
    mark = ListingMark.objects.create(listing=_ad("f"), is_favourite=True, note="Skambinti")
    still_there = ADS[:-1]

    _crawl(1, still_there)
    assert (_ad("f").missed_scans, _ad("f").is_active) == (1, True)
    _crawl(2, still_there)
    assert (_ad("f").missed_scans, _ad("f").is_active) == (2, True)
    result = _crawl(3, still_there)

    gone = _ad("f")
    assert result["deactivated"] == 1
    assert gone.is_active is False
    assert gone.inactive_reason == Listing.InactiveReason.NOT_SEEN
    assert gone.inactive_since == T0 + timedelta(days=3, minutes=10)
    assert Listing.objects.count() == len(ADS)  # switched off, never deleted
    for source_id in still_there:
        assert (_ad(source_id).missed_scans, _ad(source_id).is_active) == (0, True)

    # The ad is back on the portal, cheaper: the store makes it active again.
    _crawl(4, {**dict.fromkeys(still_there, 120000.0), "f": 99000.0})

    back = _ad("f")
    assert back.pk == gone.pk
    assert (back.is_active, back.missed_scans, back.inactive_since) == (True, 0, None)
    assert back.inactive_reason == ""
    assert (back.price, back.previous_price) == (Decimal("99000.00"), Decimal("120000.00"))
    assert PriceChange.objects.filter(listing=back).count() == 2  # first price, then the drop
    mark.refresh_from_db()
    assert mark.is_favourite and mark.note == "Skambinti"


def test_a_sighting_between_misses_starts_the_count_again():
    _crawl(0, ADS)
    without_f = ADS[:-1]

    _crawl(1, without_f)
    _crawl(2, without_f)
    assert _ad("f").missed_scans == 2
    _crawl(3, ADS)  # seen again before the third miss
    assert _ad("f").missed_scans == 0
    _crawl(4, without_f)
    _crawl(5, without_f)

    flickering = _ad("f")
    assert (flickering.missed_scans, flickering.is_active) == (2, True)


def test_a_repeated_lifecycle_step_counts_a_scan_once():
    _crawl(0, ADS)
    _crawl(1, ADS[:-1])
    run = ScrapeRun.objects.order_by("started_at").last()

    again = apply_scan_result(run)

    assert again["counted"] == 0
    assert _ad("f").missed_scans == 1


def test_old_rows_no_scan_sights_trip_the_guard_until_the_owner_retires_them(
    django_capture_on_commit_callbacks,
):
    """The rehearsal on the owner's data: rows from an early, wider search keep every complete
    scan's guard tripping. The owner hears of it, retires them, and the scans count again."""
    long_ago = T0 - timedelta(days=200)
    old_ids = [f"old-{n}" for n in range(20)]
    with patch("django.utils.timezone.now", return_value=long_ago):
        for source_id in old_ids:
            old = {**_fields(source_id), "city": "Vilnius", "address_raw": "Vilnius"}
            save_scraped({**old, "scraped_at": long_ago}, run_id=None)
    kept = ListingMark.objects.create(listing=_ad("old-3"), is_favourite=True, note="Įdomus")

    # Scan 1 sights the six Kretinga ads only: 20 of 26 unseen, the guard trips, loudly.
    first = _crawl(0, ADS)
    assert (first["reason"], first["active"], first["unseen"]) == ("mass_miss", 26, 20)
    item = AttentionItem.objects.get(spider="domoplius", kind=AttentionItem.Kind.MASS_MISS)
    assert item.status == AttentionItem.Status.OPEN
    assert "20 iš 26" in item.message
    assert len(mail.outbox) == 1
    assert not Listing.objects.filter(missed_scans__gt=0).exists()
    assert Listing.objects.filter(is_active=True).count() == 26

    # The owner follows the item's steps: the command it names, with its date.
    since = attention.retire_since(item.scrape_run)
    command = attention.retire_command("domoplius", since, "house")
    assert command in attention.steps_for(item)
    call_command(
        "retire_listings",
        "--source",
        "domoplius",
        "--property-type",
        "house",
        "--not-seen-since",
        since.isoformat(),
        stdout=io.StringIO(),
    )
    retired = Listing.objects.filter(source_id__in=old_ids)
    assert set(retired.values_list("is_active", "inactive_reason")) == {(False, "manual")}
    assert all(_ad(source_id).is_active for source_id in ADS)

    # Scan 2 is applied normally and closes the item by itself, queueing no scan.
    with (
        patch("apps.listings.tasks.run_spider.delay") as run_spider,
        patch("apps.listings.tasks.resume_after_attention.delay") as resume,
        django_capture_on_commit_callbacks(execute=True) as callbacks,
    ):
        second = _crawl(1, ADS)
    assert second["applied"] is True
    item.refresh_from_db()
    assert item.status == AttentionItem.Status.RESOLVED
    assert item.resume_requested_at is None
    assert "savaime" in item.resolution_note
    run_spider.assert_not_called()
    resume.assert_not_called()
    assert callbacks == []

    # An ad of the scanned area that goes missing is switched off after three scans, as before.
    still_there = ADS[:-1]
    _crawl(2, still_there)
    _crawl(3, still_there)
    third = _crawl(4, still_there)
    assert third["deactivated"] == 1
    assert (_ad("f").is_active, _ad("f").inactive_reason) == (False, "not_seen")
    assert AttentionItem.objects.count() == 1  # no new item: the guard never tripped again

    # A retired ad a scan sights again is active again, its favourite and note intact.
    _crawl(5, [*still_there, "old-3"])
    back = _ad("old-3")
    assert (back.is_active, back.inactive_reason, back.inactive_since) == (True, "", None)
    kept.refresh_from_db()
    assert kept.is_favourite and kept.note == "Įdomus"
    assert Listing.objects.count() == 26  # switched off and on, never deleted
