from datetime import timedelta

import pytest
from django.contrib.gis.geos import Point
from django.test import Client
from django.utils import timezone
from model_bakery import baker

from apps.listings.models import Listing, ScrapeRun
from apps.listings.scrape_runs import holds_active_ads, normalize_drop_reason, summarize_stats
from apps.listings.sources import SOURCES


class TestSummarizeStats:
    def test_normal_run_maps_counts(self):
        stats = {
            "finish_reason": "finished",
            "response_received_count": 22,
            "item_scraped_count": 20,
            "item_dropped_count": 2,
            "nt/items_new": 15,
            "nt/items_updated": 5,
            "log_count/ERROR": 1,
        }
        out = summarize_stats(stats)
        assert out["status"] == ScrapeRun.Status.PARTIAL  # saved, but logged an error (#8)
        assert out["pages_crawled"] == 22
        assert out["items_found"] == 22  # saved + dropped: everything the spider extracted
        assert out["items_saved"] == 20
        assert out["items_new"] == 15
        assert out["items_updated"] == 5
        assert out["items_dropped"] == 2
        assert out["errors"] == 1
        assert out["finish_reason"] == "finished"

    def test_forbidden_responses_with_nothing_saved_is_blocked(self):
        stats = {
            "finish_reason": "finished",
            "response_received_count": 1,
            "downloader/response_status_count/403": 1,
        }
        assert summarize_stats(stats)["status"] == ScrapeRun.Status.BLOCKED

    def test_no_items_is_empty(self):
        stats = {"finish_reason": "finished", "response_received_count": 0}
        assert summarize_stats(stats)["status"] == ScrapeRun.Status.EMPTY

    def test_abnormal_finish_is_failed(self):
        stats = {"finish_reason": "shutdown", "item_scraped_count": 3}
        assert summarize_stats(stats)["status"] == ScrapeRun.Status.FAILED


class TestSiteListsNone:
    """A first page the site itself says is empty ("Rasti: 0"), with no active ad of that
    source and type held, is an ok scan: pamario-nt's Kretinga plots list has been empty since
    21 Nov 2026 and showed the whole source as failing every day."""

    NONE = {
        "finish_reason": "finished",
        "response_received_count": 1,
        "nt/walks_started": 1,
        "nt/walks_empty": 1,
        "nt/walks_none_listed": 1,
    }

    def test_the_site_and_the_database_agreeing_on_nothing_is_ok(self):
        fields = summarize_stats({**self.NONE, "nt/none_listed_agreed": 1})
        assert fields["status"] == ScrapeRun.Status.OK
        assert fields["walk_complete"] is False  # an empty first page is never the natural end
        assert fields["walk_stats"]["none_listed"] == 1

    def test_the_sites_word_alone_stays_empty(self):
        # Ads are held (the recorder did not agree): gone, or the search URL drifted.
        assert summarize_stats(self.NONE)["status"] == ScrapeRun.Status.EMPTY

    def test_one_walk_of_two_saying_none_stays_empty(self):
        stats = {**self.NONE, "nt/walks_started": 2, "nt/walks_empty": 2}
        assert summarize_stats({**stats, "nt/none_listed_agreed": 1})["status"] == (
            ScrapeRun.Status.EMPTY
        )

    def test_an_error_keeps_it_empty(self):
        stats = {**self.NONE, "nt/none_listed_agreed": 1, "log_count/ERROR": 1}
        assert summarize_stats(stats)["status"] == ScrapeRun.Status.EMPTY

    def test_a_dropped_ad_keeps_it_empty(self):
        stats = {**self.NONE, "nt/none_listed_agreed": 1, "item_dropped_count": 1}
        assert summarize_stats(stats)["status"] == ScrapeRun.Status.EMPTY

    def test_a_block_still_wins(self):
        stats = {**self.NONE, "nt/none_listed_agreed": 1}
        stats["downloader/response_status_count/403"] = 1
        assert summarize_stats(stats)["status"] == ScrapeRun.Status.BLOCKED

    def test_a_crawl_that_did_not_finish_is_not_ok(self):
        stats = {**self.NONE, "nt/none_listed_agreed": 1, "finish_reason": "shutdown"}
        assert summarize_stats(stats)["status"] == ScrapeRun.Status.FAILED

    @pytest.mark.django_db
    def test_holds_active_ads_is_per_source_and_type(self):
        assert holds_active_ads("pamario-nt", "plot") is False
        baker.make(Listing, source="pamario-nt", property_type="house", location=Point(21.2, 55.9))
        baker.make(Listing, source="alginosnt", property_type="plot", location=Point(21.2, 55.9))
        baker.make(
            Listing,
            source="pamario-nt",
            property_type="plot",
            is_active=False,
            location=Point(21.2, 55.9),
        )
        assert holds_active_ads("pamario-nt", "plot") is False
        assert holds_active_ads("pamario-nt", "") is True  # a crawl with no target: any type
        baker.make(Listing, source="pamario-nt", property_type="plot", location=Point(21.2, 55.9))
        assert holds_active_ads("pamario-nt", "plot") is True


class TestListsNoneOfOurs:
    """A list read to its end on which every ad was another place or kind, with no active ad
    of that source and type held, is an ok scan too. A small agency's whole list is walked and
    the district's ads picked out of it (ntkomanda's 11 plots on 5 Dec 2026: none in the
    district); "nothing of ours today" is not a broken scan and must not report one daily."""

    READ = {
        "finish_reason": "finished",
        "response_received_count": 3,
        "nt/walks_started": 1,
        "nt/walks_ended": 1,
        "nt/links_seen": 11,
        "nt/links_skipped": 9,  # cards that named another place: not followed
        "nt/details_skipped": 2,  # ad pages of another kind or place
        "nt/none_listed_agreed": 1,
    }

    def test_every_ad_turned_away_and_none_held_is_ok(self):
        fields = summarize_stats(self.READ)
        assert fields["status"] == ScrapeRun.Status.OK
        assert fields["walk_complete"] is True
        assert fields["links_seen"] == 11

    def test_without_the_recorders_word_it_stays_empty(self):
        # Ads are held (the recorder did not agree): gone, or the place filter broke.
        stats = {key: value for key, value in self.READ.items() if key != "nt/none_listed_agreed"}
        assert summarize_stats(stats)["status"] == ScrapeRun.Status.EMPTY

    def test_an_ad_page_nobody_accounted_for_keeps_it_empty(self):
        # Two ad pages were asked for and one was counted: the other failed or was lost.
        stats = {**self.READ, "nt/details_skipped": 1}
        assert summarize_stats(stats)["status"] == ScrapeRun.Status.EMPTY

    def test_a_cut_walk_keeps_it_empty(self):
        stats = {**self.READ, "nt/walks_ended": 0, "nt/walks_cut": 1}
        assert summarize_stats(stats)["status"] == ScrapeRun.Status.EMPTY

    def test_a_failed_walk_keeps_it_empty(self):
        stats = {**self.READ, "nt/walks_ended": 0, "nt/walks_failed": 1}
        assert summarize_stats(stats)["status"] == ScrapeRun.Status.EMPTY

    def test_an_empty_first_page_without_the_sites_word_keeps_it_empty(self):
        stats = {**self.READ, "nt/walks_started": 2, "nt/walks_empty": 1}
        assert summarize_stats(stats)["status"] == ScrapeRun.Status.EMPTY

    def test_one_list_read_and_one_the_site_calls_empty_is_ok(self):
        # avitera's house scan of 5 Dec 2026: one list held 7 ads of other places, the other
        # said "Objektų nerasta".
        stats = {**self.READ, "nt/walks_started": 2, "nt/walks_empty": 1}
        fields = summarize_stats({**stats, "nt/walks_none_listed": 1})
        assert fields["status"] == ScrapeRun.Status.OK
        assert fields["walk_complete"] is False  # an empty first page is never the natural end

    def test_a_walk_that_never_reported_an_end_keeps_it_empty(self):
        stats = {**self.READ, "nt/walks_started": 2}
        assert summarize_stats(stats)["status"] == ScrapeRun.Status.EMPTY

    def test_an_error_keeps_it_empty(self):
        # A kind the spider was never shown is logged as an error: a person looks.
        assert summarize_stats({**self.READ, "log_count/ERROR": 1})["status"] == (
            ScrapeRun.Status.EMPTY
        )

    def test_a_dropped_ad_keeps_it_empty(self):
        stats = {**self.READ, "nt/links_skipped": 10, "nt/details_skipped": 0}
        assert summarize_stats({**stats, "item_dropped_count": 1})["status"] == (
            ScrapeRun.Status.EMPTY
        )

    def test_no_ad_read_at_all_is_not_this_rule(self):
        stats = {**self.READ, "nt/links_seen": 0, "nt/links_skipped": 0, "nt/details_skipped": 0}
        assert summarize_stats(stats)["status"] == ScrapeRun.Status.EMPTY

    def test_a_block_still_wins(self):
        stats = {**self.READ, "downloader/response_status_count/403": 1}
        assert summarize_stats(stats)["status"] == ScrapeRun.Status.BLOCKED

    def test_a_crawl_that_did_not_finish_is_not_ok(self):
        assert summarize_stats({**self.READ, "finish_reason": "shutdown"})["status"] == (
            ScrapeRun.Status.FAILED
        )


class TestWalkComplete:
    """ScrapeRun.walk_complete from the ListingSpider walk stats (#4, removed ads)."""

    def _stats(self, finish_reason: str = "finished", **walks: int) -> dict:
        keys = {"started": "nt/walks_started", "ended": "nt/walks_ended", "cut": "nt/walks_cut"}
        keys |= {"failed": "nt/walks_failed", "empty": "nt/walks_empty"}
        return {"finish_reason": finish_reason, **{keys[k]: v for k, v in walks.items()}}

    def test_every_walk_ended_naturally_is_complete(self):
        assert summarize_stats(self._stats(started=2, ended=2))["walk_complete"] is True

    def test_a_spider_without_walk_stats_is_unknown(self):
        # aruodas and the gov spiders do not walk with ListingSpider.
        assert summarize_stats({"finish_reason": "finished"})["walk_complete"] is None

    @pytest.mark.parametrize(
        "walks",
        [
            {"started": 2, "ended": 1, "cut": 1},  # one walk stopped at max_pages
            {"started": 2, "ended": 1, "failed": 1},  # an index request failed
            {"started": 1, "empty": 1},  # the first page had no links at all
            {"started": 2, "ended": 1},  # one walk never reported an end
            {"started": 1, "ended": 1, "failed": 1},  # an end and a failure: not trusted
            {"started": 0},  # nothing to walk
        ],
    )
    def test_anything_short_of_every_natural_end_is_not_complete(self, walks):
        assert summarize_stats(self._stats(**walks))["walk_complete"] is False

    @pytest.mark.parametrize(
        "reason", ["shutdown", "closespider_timeout", "robotstxt_denied", "cancelled"]
    )
    def test_a_crawl_that_did_not_finish_is_not_complete(self, reason):
        assert summarize_stats(self._stats(reason, started=1, ended=1))["walk_complete"] is False

    @pytest.mark.django_db
    def test_the_value_fits_the_row(self):
        run = baker.make(ScrapeRun, started_at=timezone.now())
        fields = summarize_stats(self._stats(started=1, ended=1))
        ScrapeRun.objects.filter(pk=run.pk).update(**fields)
        run.refresh_from_db()
        assert run.walk_complete is True


class TestNormalizeDropReason:
    def test_strips_item_specific_detail(self):
        msg = "Cannot geocode and no fallback for: Klaipėdos r. sav., Stančiuose"
        assert normalize_drop_reason(msg) == "Cannot geocode and no fallback for"

    def test_keeps_single_word_detail(self):
        assert normalize_drop_reason("Missing required field: price") == (
            "Missing required field: price"
        )


def _run(spider: str, minutes_ago: int, **kw) -> ScrapeRun:
    started = timezone.now() - timedelta(minutes=minutes_ago)
    return baker.make(
        ScrapeRun,
        spider=spider,
        started_at=started,
        finished_at=started + timedelta(minutes=5),
        **kw,
    )


@pytest.mark.django_db
class TestScrapeRunsApi:
    def test_runs_listed_newest_first(self):
        _run("domoplius", 60, status=ScrapeRun.Status.OK, items_new=3)
        _run("aruodas", 10, status=ScrapeRun.Status.BLOCKED)
        data = Client().get("/api/scrapes/runs").json()
        assert [r["spider"] for r in data] == ["aruodas", "domoplius"]
        assert data[1]["items_new"] == 3
        assert data[0]["status"] == "blocked"

    def test_runs_filter_by_spider(self):
        _run("domoplius", 60)
        _run("aruodas", 10)
        data = Client().get("/api/scrapes/runs", {"spider": "domoplius"}).json()
        assert [r["spider"] for r in data] == ["domoplius"]

    def test_runs_limit_is_clamped_to_1_to_500(self):
        for minutes in range(1, 502):
            _run("domoplius", minutes)
        # A negative limit used to slice with a negative index and answer 500.
        assert len(Client().get("/api/scrapes/runs", {"limit": -5}).json()) == 1
        assert len(Client().get("/api/scrapes/runs", {"limit": 0}).json()) == 1
        assert len(Client().get("/api/scrapes/runs", {"limit": 10_000}).json()) == 500
        assert len(Client().get("/api/scrapes/runs", {"limit": 7}).json()) == 7

    def test_summary_has_every_spider_even_never_run(self):
        _run("domoplius", 60, status=ScrapeRun.Status.OK, items_new=4)
        _run("domoplius", 30, status=ScrapeRun.Status.EMPTY)
        baker.make(Listing, source="domoplius", location=Point(21.2, 55.9, srid=4326))
        data = {row["spider"]: row for row in Client().get("/api/scrapes/summary").json()}
        assert list(data) == [s.spider for s in SOURCES]  # every source, registry order
        assert data["domoplius"]["last_run"]["status"] == "empty"
        assert data["domoplius"]["last_ok_at"] is not None
        assert data["domoplius"]["listings_total"] == 1
        assert data["domoplius"]["new_7d"] == 1
        assert data["tpdris"]["last_run"] is None

    def test_summary_carries_registry_config(self):
        data = {row["spider"]: row for row in Client().get("/api/scrapes/summary").json()}
        unbuilt = data["ntseptynetas"]  # registered, no spider (site has no listings), never run
        assert unbuilt["state"] == "not_built"
        assert unbuilt["enabled"] is False
        assert unbuilt["label"] == "NT Septynetas"
        assert unbuilt["kind"] == "listing"
        assert unbuilt["last_run"] is None
        assert unbuilt["runs_7d"] == 0
        assert unbuilt["listings_total"] == 0
        assert data["rasknt"]["state"] == "needs_login"
        assert data["rasknt"]["enabled"] is False
        assert "login" in data["rasknt"]["note"].lower()
        assert data["realu"]["state"] == "scheduled"
        assert data["domoplius"]["state"] == "scheduled"
        assert data["domoplius"]["fetch_mode"] == "plain"
        assert data["domoplius"]["schedule"] == "0 6 * * *"
        assert data["domoplius"]["start_urls"]
        assert data["aruodas"]["state"] == "paused"
        assert data["aruodas"]["note"]
        assert data["pamario-nt"]["delay_s"] == 10
        assert data["tpdris"]["kind"] == "gov"
        assert data["tpdris"]["listings_total"] is None

    def test_new_listings_of_a_run(self):
        run = baker.make(
            ScrapeRun,
            spider="domoplius",
            started_at=timezone.now() - timedelta(minutes=1),
            finished_at=timezone.now() + timedelta(minutes=1),
        )
        baker.make(
            Listing, source="domoplius", title="Naujas namas", location=Point(21.2, 55.9, srid=4326)
        )
        baker.make(Listing, source="skelbiu", location=Point(21.2, 55.9, srid=4326))
        data = Client().get(f"/api/scrapes/runs/{run.id}/new").json()
        assert [d["title"] for d in data] == ["Naujas namas"]
        assert "source_url" in data[0]
