"""apps/listings/store.settle_sold on a real test database: one crawl's sold sightings are
switched off together when the crawl has finished, unless the mass-sold guard takes the marker
for broken (more than SOLD_GUARD_MAX_SHARE of the ads the crawl saw, at least
SOLD_GUARD_MIN_COUNT of them), in which case nothing changes. Also the run status the scrapers'
recorder gets for a tripped guard (scrape_runs.summarize_stats)."""

import logging

import pytest

from apps.listings.models import Listing, ScrapeRun
from apps.listings.scrape_runs import SCREENED_STAT, SOLD_DOUBTED_STAT, summarize_stats
from apps.listings.store import save_scraped, settle_sold, sold_guard_trips
from apps.listings.tests.test_store import fields

pytestmark = pytest.mark.django_db


def held_ads(count: int) -> list[dict[str, str]]:
    """`count` active ads in the database; their identities as the pipeline makes them."""
    identities = []
    for n in range(count):
        url = f"https://domoplius.lt/skelbimai/namas-{n}.html"
        save_scraped(fields(source_id=str(n), source_url=url, content_hash=f"h{n}"), run_id=None)
        identities.append({"source": "domoplius", "source_id": str(n), "source_url": url})
    return identities


def active() -> int:
    return Listing.objects.filter(is_active=True).count()


class TestApplied:
    def test_one_sold_of_twenty_is_switched_off(self):
        identities = held_ads(20)

        result = settle_sold(identities[:1], sold=1, seen=20)

        assert (result["applied"], result["reason"], result["switched_off"]) == (True, "applied", 1)
        row = Listing.objects.get(source_id="0")
        assert (row.is_active, row.inactive_reason) == (False, Listing.InactiveReason.STALE)
        assert active() == 19

    def test_a_small_source_with_one_sold_ad_of_two_works(self):
        identities = held_ads(2)

        result = settle_sold(identities[1:], sold=1, seen=2)

        assert result["applied"] is True
        assert active() == 1

    def test_outcomes_are_counted(self):
        identities = held_ads(3)
        settle_sold(identities[:1], sold=1, seen=10)  # already off on the second pass
        missing = {"source": "domoplius", "source_id": "x", "source_url": "https://x.lt/x"}

        result = settle_sold([identities[0], identities[1], missing], sold=3, seen=10)

        assert (result["switched_off"], result["already_inactive"], result["not_held"]) == (1, 1, 1)


class TestGuard:
    def test_fifteen_sold_of_twenty_switch_nothing_off(self, caplog):
        identities = held_ads(20)
        before = list(Listing.objects.order_by("pk").values())

        with caplog.at_level(logging.WARNING, logger="apps.listings.store"):
            result = settle_sold(identities[:15], sold=15, seen=20)

        assert (result["applied"], result["reason"]) == (False, "guard")
        assert list(Listing.objects.order_by("pk").values()) == before
        assert "15 of 20 ads marked sold" in caplog.text

    @pytest.mark.parametrize(
        ("sold", "seen", "trips"),
        [
            (2, 2, False),  # below the minimum count: the share is not judged
            (3, 6, False),  # exactly half is not more than half
            (3, 5, True),
            (10, 20, False),
            (11, 20, True),
            (3, 0, True),  # an impossible "seen" never hides a mass of sold ads
        ],
    )
    def test_the_default_rule(self, sold, seen, trips):
        assert sold_guard_trips(sold, seen) is trips

    def test_the_rule_reads_the_settings(self, settings):
        settings.SOLD_GUARD_MAX_SHARE = 0.9
        settings.SOLD_GUARD_MIN_COUNT = 1
        assert sold_guard_trips(15, 20) is False
        assert sold_guard_trips(19, 20) is True


class TestRunStatus:
    def stats(self) -> dict:
        return {"finish_reason": "finished", "item_scraped_count": 5, "item_dropped_count": 15}

    def test_a_tripped_guard_makes_the_run_partial(self):
        stats = {**self.stats(), SOLD_DOUBTED_STAT: 15}
        assert summarize_stats(stats)["status"] == ScrapeRun.Status.PARTIAL

    def test_even_when_the_drops_would_not_make_it_partial(self):
        stats = {**self.stats(), SCREENED_STAT: 15, SOLD_DOUBTED_STAT: 15}
        assert summarize_stats(stats)["status"] == ScrapeRun.Status.PARTIAL

    def test_applied_sold_drops_count_as_screened_and_the_run_is_ok(self):
        stats = {**self.stats(), SCREENED_STAT: 15}
        assert summarize_stats(stats)["status"] == ScrapeRun.Status.OK
