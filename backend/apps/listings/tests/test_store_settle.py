"""apps/listings/store.settle_sold on a real test database: one finished crawl's sold
sightings are switched off together, unless the mass-sold guard takes the marker for broken.

The guard measures the harm, not the feed: "at risk" are the sightings whose held row is active
now; the switch-offs are refused when at risk is at least SOLD_GUARD_MIN_COUNT and more than
SOLD_GUARD_MAX_SHARE of the source's active rows of the run's property type. Also the run status
the scrapers' recorder gets in each case (scrape_runs.summarize_stats)."""

import logging

import pytest

from apps.listings.models import Listing, ScrapeRun
from apps.listings.scrape_runs import SCREENED_STAT, SOLD_DOUBTED_STAT, summarize_stats
from apps.listings.store import save_scraped, settle_sold, sold_guard_trips
from apps.listings.tests.test_store import fields

pytestmark = pytest.mark.django_db

_next = iter(range(10_000))


def identity(n: int) -> dict[str, str]:
    url = f"https://domoplius.lt/skelbimai/namas-{n}.html"
    return {"source": "domoplius", "source_id": str(n), "source_url": url}


def held(count: int, *, active: bool = True, property_type: str = "house") -> list[dict]:
    """`count` rows in the database; their identities as the pipeline makes them."""
    made = []
    for _ in range(count):
        ident = identity(next(_next))
        save_scraped(
            fields(
                source_id=ident["source_id"],
                source_url=ident["source_url"],
                content_hash=f"h{ident['source_id']}",
                property_type=property_type,
            ),
            run_id=None,
        )
        if not active:
            Listing.objects.filter(source_id=ident["source_id"]).update(
                is_active=False, inactive_reason=Listing.InactiveReason.NOT_SEEN
            )
        made.append(ident)
    return made


def not_held(count: int) -> list[dict]:
    return [identity(next(_next)) for _ in range(count)]


def rows() -> list[dict]:
    return list(Listing.objects.order_by("pk").values())


def run_status(saved: int, dropped: int, **stats) -> str:
    return summarize_stats(
        {
            "finish_reason": "finished",
            "item_scraped_count": saved,
            "item_dropped_count": dropped,
            **stats,
        }
    )["status"]


class TestCases:
    def test_a_feed_of_mostly_long_sold_ads_none_of_them_active_is_an_ordinary_run(self):
        # (a) pamario-like: 20 ads in the feed, 16 marked sold; 4 for sale and held active,
        # the 16 sold ones not held (8) or held inactive (8).
        held(4)
        sold = not_held(8) + held(8, active=False)
        before = rows()

        result = settle_sold(sold, property_type="house")

        assert (result["applied"], result["at_risk"], result["active"]) == (True, 0, 4)
        assert (result["switched_off"], result["already_inactive"], result["not_held"]) == (
            0,
            8,
            8,
        )
        assert rows() == before
        # The recorder counts the 16 drops as screened: an ok run.
        assert run_status(4, 16, **{SCREENED_STAT: 16}) == ScrapeRun.Status.OK

    def test_a_broken_marker_on_twenty_active_rows_marking_fifteen_switches_nothing_off(
        self, caplog
    ):
        # (b)
        active = held(20)
        before = rows()

        with caplog.at_level(logging.WARNING, logger="apps.listings.store"):
            result = settle_sold(active[:15], property_type="house")

        assert (result["applied"], result["reason"]) == (False, "guard")
        assert (result["at_risk"], result["active"]) == (15, 20)
        assert rows() == before
        assert "15 of 20 active house ads of domoplius are marked sold" in caplog.text
        # The recorder sets the doubted stat: partial, however the drops are counted.
        assert run_status(5, 15, **{SOLD_DOUBTED_STAT: 15}) == ScrapeRun.Status.PARTIAL

    def test_a_broken_marker_on_a_source_we_hold_nothing_of_has_nothing_to_protect(self):
        # (c) Nothing is created, nothing is switched off, the drops count as screened.
        result = settle_sold(not_held(15), property_type="house")

        assert (result["applied"], result["at_risk"], result["not_held"]) == (True, 0, 15)
        assert Listing.objects.count() == 0
        # What the owner sees: "empty" when nothing was saved, else an ok run with a
        # "Sold on the portal" drop count on /scans.
        assert run_status(0, 15, **{SCREENED_STAT: 15}) == ScrapeRun.Status.EMPTY
        assert run_status(5, 15, **{SCREENED_STAT: 15}) == ScrapeRun.Status.OK

    def test_two_active_rows_one_sold_is_applied_below_the_minimum(self):
        # (d)
        active = held(2)

        result = settle_sold(active[:1], property_type="house")

        assert (result["applied"], result["switched_off"]) == (True, 1)
        assert Listing.objects.filter(is_active=True).count() == 1

    def test_six_active_rows_three_sold_is_applied_exactly_half(self):
        # (e)
        active = held(6)

        result = settle_sold(active[:3], property_type="house")

        assert (result["applied"], result["switched_off"]) == (True, 3)

    def test_five_active_rows_three_sold_is_refused(self):
        # (e)
        active = held(5)
        before = rows()

        result = settle_sold(active[:3], property_type="house")

        assert (result["applied"], result["at_risk"], result["active"]) == (False, 3, 5)
        assert rows() == before


class TestScope:
    def test_the_run_property_type_is_the_scope(self):
        # A house scan whose marker breaks: other types' rows do not dilute the share.
        held(20, property_type="plot")
        houses = held(4)

        assert settle_sold(houses[:3], property_type="house")["applied"] is False

    def test_without_a_property_type_the_whole_source_is_the_scope(self):
        held(20, property_type="plot")
        houses = held(4)

        result = settle_sold(houses[:3])

        assert (result["applied"], result["active"], result["switched_off"]) == (True, 24, 3)

    def test_another_source_does_not_count(self):
        save_scraped(
            fields(source="skelbiu", source_id="1", source_url="https://www.skelbiu.lt/1.html"),
            run_id=None,
        )
        active = held(5)

        assert settle_sold(active[:3], property_type="house")["active"] == 5


class TestRule:
    @pytest.mark.parametrize(
        ("at_risk", "active", "trips"),
        [
            (0, 0, False),
            (2, 2, False),  # below the minimum count: the share is not judged
            (3, 6, False),  # exactly half is not more than half
            (3, 5, True),
            (10, 20, False),
            (11, 20, True),
            (3, 0, True),  # more at risk than counted active never hides the harm
        ],
    )
    def test_the_default_rule(self, at_risk, active, trips):
        assert sold_guard_trips(at_risk, active) is trips

    def test_the_rule_reads_the_settings(self, settings):
        settings.SOLD_GUARD_MAX_SHARE = 0.9
        settings.SOLD_GUARD_MIN_COUNT = 1
        assert sold_guard_trips(15, 20) is False
        assert sold_guard_trips(19, 20) is True

    def test_an_empty_crawl_settles_nothing(self):
        result = settle_sold([], property_type="house")
        assert (result["applied"], result["sold"], result["switched_off"]) == (True, 0, 0)
