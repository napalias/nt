"""The write path and removed-ad detection run against each other (items 1, 3 and 4).

apps/listings/store.save_scraped stamps a sighting; apps/listings/lifecycle.apply_scan_result
reads the sightings when the crawl closes. Each has its own tests on hand-set rows. Here a
crawl is played as it really runs: the run row first, every sighting through the store, then
the lifecycle step on the finished row.
"""

from datetime import datetime, timedelta
from decimal import Decimal
from unittest.mock import patch

import pytest
from django.contrib.gis.geos import Point
from django.utils import timezone
from model_bakery import baker

from apps.listings.lifecycle import apply_scan_result
from apps.listings.models import Listing, PriceChange, ScrapeRun
from apps.listings.sources import get_source
from apps.listings.store import save_scraped
from apps.personal.models import ListingMark

pytestmark = pytest.mark.django_db

T0 = timezone.now() - timedelta(days=30)
ADS = ["a", "b", "c", "d", "e", "f"]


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
