"""What a scan leaves behind for the owner to read later: the ads it dropped (URL, reason, title,
capped) and how each index walk ended, so a page cap that quietly switches off removed-ad
detection can be seen (apps/listings/scrape_runs.py, health.py, GET /api/scrapes/*)."""

from datetime import timedelta
from itertools import count

import pytest
from django.test import Client
from django.utils import timezone
from model_bakery import baker

from apps.listings import health
from apps.listings.models import ScrapeRun
from apps.listings.scrape_runs import DroppedItemLog, summarize_stats, walk_stats_from_stats

pytestmark = pytest.mark.django_db

_minutes = count(1)


def _walk(**kw: int) -> dict:
    """Crawl stats of a ListingSpider walk."""
    stats: dict = {"finish_reason": "finished", "item_scraped_count": 5}
    for key, value in kw.items():
        stats[f"nt/walks_{key}"] = value
    return stats


class TestWalkStats:
    def test_not_a_listing_walk_is_empty(self):
        assert walk_stats_from_stats({"finish_reason": "finished"}) == {}

    def test_counts_every_way_a_walk_can_end(self):
        stats = _walk(started=4, ended=1, cut=2, failed=1)
        assert walk_stats_from_stats(stats) == {
            "started": 4,
            "ended": 1,
            "cut": 2,
            "failed": 1,
            "empty": 0,
            "none_listed": 0,
        }

    def test_summarize_stats_carries_them(self):
        out = summarize_stats(_walk(started=1, cut=1))
        assert out["walk_stats"]["cut"] == 1
        assert out["walk_complete"] is False

    def test_summarize_stats_of_a_gov_crawl_has_none(self):
        assert summarize_stats({"finish_reason": "finished"})["walk_stats"] == {}


class TestDroppedItemLog:
    def test_keeps_url_reason_and_title(self):
        log = DroppedItemLog(cap=10)
        log.add("https://x.lt/a/1", "Cannot geocode listing for: Vilniaus g. 1", "Namas")
        assert log.fields() == {
            "dropped_items": [
                {
                    "url": "https://x.lt/a/1",
                    "reason": "Cannot geocode listing for",
                    "title": "Namas",
                }
            ],
            "dropped_items_cut": 0,
        }

    def test_stops_at_the_cap_and_counts_the_rest(self):
        log = DroppedItemLog(cap=2)
        for i in range(5):
            log.add(f"https://x.lt/a/{i}", "Missing required field: price", "")
        fields = log.fields()
        assert [d["url"] for d in fields["dropped_items"]] == [
            "https://x.lt/a/0",
            "https://x.lt/a/1",
        ]
        assert fields["dropped_items_cut"] == 3

    def test_an_ad_dropped_twice_in_one_run_is_listed_once(self):
        log = DroppedItemLog(cap=5)
        log.add("https://x.lt/a/1", "Missing required field: price", "")
        log.add("https://x.lt/a/1", "Missing required field: price", "")
        assert len(log.fields()["dropped_items"]) == 1
        assert log.fields()["dropped_items_cut"] == 0

    def test_a_cut_ad_dropped_again_is_not_counted_twice(self):
        log = DroppedItemLog(cap=1)
        log.add("https://x.lt/a/1", "r", "")
        log.add("https://x.lt/a/2", "r", "")
        log.add("https://x.lt/a/2", "r", "")
        assert log.fields()["dropped_items_cut"] == 1

    def test_an_item_without_a_url_is_not_kept(self):
        log = DroppedItemLog(cap=5)
        log.add("", "Missing required field: url", "Namas")
        assert log.fields() == {"dropped_items": [], "dropped_items_cut": 0}

    def test_no_contact_details_and_titles_are_clipped(self):
        log = DroppedItemLog(cap=5)
        log.add("https://x.lt/a/1", "r", "Namas, tel. +370 600 00001 " + "x" * 400)
        title = log.fields()["dropped_items"][0]["title"]
        assert "600" not in title
        assert len(title) <= DroppedItemLog.TITLE_MAX_LENGTH

    def test_a_missing_title_is_empty(self):
        log = DroppedItemLog(cap=5)
        log.add("https://x.lt/a/1", "r", None)
        assert log.fields()["dropped_items"][0]["title"] == ""

    def test_the_cap_comes_from_settings(self, settings):
        settings.SCAN_DROPPED_ITEMS_MAX = 1
        log = DroppedItemLog()
        log.add("https://x.lt/a/1", "r", "")
        log.add("https://x.lt/a/2", "r", "")
        assert log.fields()["dropped_items_cut"] == 1


def _run(spider: str = "domoplius", property_type: str = "house", cut: bool = False, **fields):
    """A finished scheduled run, each one later than the last."""
    started = timezone.now() - timedelta(days=1) + timedelta(minutes=next(_minutes))
    walk_stats = {
        "started": 1,
        "ended": 0 if cut else 1,
        "cut": 1 if cut else 0,
        "failed": 0,
        "empty": 0,
    }
    defaults = {
        "spider": spider,
        "status": ScrapeRun.Status.OK,
        "trigger": ScrapeRun.Trigger.BEAT,
        "property_type": property_type,
        "started_at": started,
        "finished_at": started + timedelta(seconds=30),
        "walk_stats": walk_stats,
        "walk_complete": not cut,
        "args": {"max_pages": "3"},
    }
    return baker.make(ScrapeRun, **{**defaults, **fields})


class TestCappedScans:
    def test_counts_the_latest_scans_cut_in_a_row(self, settings):
        settings.SCAN_CAP_WARN_AFTER = 2
        _run(cut=False)
        _run(cut=True)
        _run(cut=True)
        _run(cut=True)
        [entry] = health.capped_scans("domoplius")
        assert (entry["property_type"], entry["scans_in_row"], entry["max_pages"]) == (
            "house",
            3,
            3,
        )

    def test_a_complete_scan_ends_the_streak(self, settings):
        settings.SCAN_CAP_WARN_AFTER = 1
        _run(cut=True)
        _run(cut=True)
        _run(cut=False)
        assert health.capped_scans("domoplius") == []

    def test_below_the_warning_threshold_nothing_is_reported(self, settings):
        settings.SCAN_CAP_WARN_AFTER = 3
        _run(cut=True)
        _run(cut=True)
        assert health.capped_scans("domoplius") == []

    def test_each_property_type_counts_on_its_own(self, settings):
        settings.SCAN_CAP_WARN_AFTER = 2
        _run(property_type="house", cut=True)
        _run(property_type="flat", cut=False)
        _run(property_type="house", cut=True)
        _run(property_type="flat", cut=True)
        result = health.capped_scans("domoplius")
        assert [(e["property_type"], e["scans_in_row"]) for e in result] == [("house", 2)]

    def test_a_failed_scan_says_nothing_about_the_cap(self, settings):
        settings.SCAN_CAP_WARN_AFTER = 2
        _run(cut=True)
        _run(
            cut=False,
            status=ScrapeRun.Status.FAILED,
            walk_complete=False,
            walk_stats={"started": 1, "ended": 0, "cut": 0, "failed": 1, "empty": 0},
        )
        _run(cut=True)
        [entry] = health.capped_scans("domoplius")
        assert entry["scans_in_row"] == 2

    def test_a_hand_started_scan_is_ignored(self, settings):
        settings.SCAN_CAP_WARN_AFTER = 2
        _run(cut=True)
        _run(cut=False, trigger=ScrapeRun.Trigger.MANUAL)
        _run(cut=True)
        _run(cut=True, trigger=ScrapeRun.Trigger.MANUAL)
        [entry] = health.capped_scans("domoplius")
        assert entry["scans_in_row"] == 2

    def test_a_run_from_before_walk_stats_ends_the_streak(self, settings):
        settings.SCAN_CAP_WARN_AFTER = 1
        _run(cut=True, walk_stats={}, walk_complete=None)
        _run(cut=True)
        [entry] = health.capped_scans("domoplius")
        assert entry["scans_in_row"] == 1

    def test_a_running_scan_is_not_counted(self, settings):
        settings.SCAN_CAP_WARN_AFTER = 1
        _run(cut=True)
        _run(cut=True, status=ScrapeRun.Status.RUNNING, finished_at=None)
        [entry] = health.capped_scans("domoplius")
        assert entry["scans_in_row"] == 1

    def test_other_sources_do_not_leak_in(self, settings):
        settings.SCAN_CAP_WARN_AFTER = 1
        _run(spider="alio", cut=True)
        assert health.capped_scans("domoplius") == []

    def test_a_scan_without_a_property_type_still_counts(self, settings):
        settings.SCAN_CAP_WARN_AFTER = 1
        _run(property_type="", cut=True)
        [entry] = health.capped_scans("domoplius")
        assert entry["property_type"] == ""


class TestApi:
    def test_run_detail_lists_the_dropped_ads(self):
        run = _run(
            dropped_items=[
                {"url": "https://x.lt/a/1", "reason": "Cannot geocode", "title": "Namas"}
            ],
            dropped_items_cut=7,
        )
        body = Client().get(f"/api/scrapes/runs/{run.pk}").json()
        assert body["dropped_items"] == [
            {"url": "https://x.lt/a/1", "reason": "Cannot geocode", "title": "Namas"}
        ]
        assert body["dropped_items_cut"] == 7
        assert body["walk_stats"]["started"] == 1

    def test_the_run_list_stays_light(self):
        _run(dropped_items=[{"url": "https://x.lt/a/1", "reason": "r", "title": ""}])
        [row] = Client().get("/api/scrapes/runs").json()
        assert "dropped_items" not in row
        assert "dropped_items_cut" not in row

    def test_health_reports_the_cap(self, settings):
        settings.SCAN_CAP_WARN_AFTER = 2
        for _ in range(3):
            _run(spider="domoplius", cut=True)
        rows = {r["spider"]: r for r in Client().get("/api/scrapes/health").json()}
        assert rows["domoplius"]["capped"] == [
            {
                "property_type": "house",
                "scans_in_row": 3,
                "max_pages": 3,
                "last_scan_at": rows["domoplius"]["capped"][0]["last_scan_at"],
            }
        ]
        assert rows["alio"]["capped"] == []
