"""Removed and sold ads (#4): apps/listings/lifecycle.apply_scan_result on a real database.

Every guard gets a test that it changes nothing, because the costly mistake is switching off
live ads after a scan that saw less than is there. Sightings are set directly on the rows
(the write pipeline that stamps them belongs to the scrapers).
"""

import itertools
from datetime import datetime, timedelta
from unittest.mock import MagicMock, patch

import pytest
from django.contrib.gis.geos import Point
from django.core.exceptions import ImproperlyConfigured
from django.utils import timezone
from model_bakery import baker

from apps.listings import tasks
from apps.listings.lifecycle import apply_scan_result
from apps.listings.models import Listing, ScrapeRun
from apps.listings.normalize import SOURCE_URL_MAX, stored_source_url
from apps.personal.models import ListingMark

_ids = itertools.count(1)
T0 = timezone.now() - timedelta(days=30)
NOT_SEEN = Listing.InactiveReason.NOT_SEEN


@pytest.fixture(autouse=True)
def no_telegram(settings):
    """A tripped guard tells the owner through apps.listings.channels: e-mail goes to Django's
    locmem outbox in tests, and Telegram is never configured, so nothing reaches the real bot
    even when the container's .env holds its token."""
    settings.TELEGRAM_BOT_TOKEN = ""
    settings.TELEGRAM_CHAT_ID = ""


def _day(n: float) -> datetime:
    return T0 + timedelta(days=n)


def _run(day: float = 10, **kwargs) -> ScrapeRun:
    """A run that may count misses (ok, complete, saved something, registry args), unless a
    test says otherwise. It lasts ten minutes."""
    started = kwargs.pop("started_at", _day(day))
    fields = {
        "spider": "domoplius",
        "property_type": "house",
        "status": ScrapeRun.Status.OK,
        "walk_complete": True,
        "items_saved": 5,
        "started_at": started,
        "finished_at": started + timedelta(minutes=10),
        "args": {"region": "kretinga", "max_pages": "10", "property_type": "namai"},
    }
    fields.update(kwargs)
    return baker.make(ScrapeRun, **fields)


def _ad(seen_day: float = 0, **kwargs) -> Listing:
    """An active house ad of domoplius last sighted on `seen_day`."""
    n = next(_ids)
    fields = {
        "source": "domoplius",
        "source_id": f"lc-{n}",
        "source_url": f"https://domoplius.lt/skelbimai/lc-{n}.html",
        "property_type": "house",
        "is_active": True,
        "last_seen_at": _day(seen_day),
        "location": Point(21.2420, 55.8835, srid=4326),
        "address_raw": "Kretinga",
    }
    fields.update(kwargs)
    return baker.make(Listing, **fields)


def _fresh(listing: Listing) -> Listing:
    return Listing.objects.get(pk=listing.pk)


def _seen_by(run: ScrapeRun, count: int) -> list[Listing]:
    """Ads the run itself sighted (keeps the unseen share low in tests about other things)."""
    return [_ad(last_seen_at=run.started_at + timedelta(minutes=1)) for _ in range(count)]


def _resight(ads: list[Listing], run: ScrapeRun) -> None:
    """What the write pipeline does for ads a run finds again."""
    Listing.objects.filter(pk__in=[ad.pk for ad in ads]).update(
        last_seen_at=run.started_at + timedelta(minutes=1), missed_scans=0
    )


@pytest.mark.django_db
class TestCountingMisses:
    def test_an_unseen_ad_gets_one_miss_and_a_seen_ad_none(self):
        run = _run()
        unseen, seen = _ad(seen_day=5), *_seen_by(run, 1)

        result = apply_scan_result(run)

        assert result["applied"] is True
        assert result["reason"] == "applied"
        assert (result["active"], result["unseen"], result["counted"]) == (2, 1, 1)
        assert _fresh(unseen).missed_scans == 1
        assert _fresh(unseen).is_active is True
        assert _fresh(seen).missed_scans == 0

    def test_a_sighting_at_the_very_start_of_the_run_counts_as_seen(self):
        run = _run()
        ad = _ad(last_seen_at=run.started_at)
        apply_scan_result(run)
        assert _fresh(ad).missed_scans == 0

    def test_the_third_complete_scan_in_a_row_switches_the_ad_off(self):
        ad = _ad(seen_day=0)
        steady = [_ad() for _ in range(3)]
        for day in (1, 2):
            run = _run(day=day)
            _resight(steady, run)
            apply_scan_result(run)
            assert (_fresh(ad).missed_scans, _fresh(ad).is_active) == (day, True)

        run = _run(day=3)
        _resight(steady, run)
        result = apply_scan_result(run)

        ad = _fresh(ad)
        assert ad.missed_scans == 3
        assert ad.is_active is False
        assert ad.inactive_reason == NOT_SEEN
        assert ad.inactive_since is not None
        assert abs(ad.inactive_since - timezone.now()) < timedelta(minutes=1)
        assert result["deactivated"] == 1

    def test_the_threshold_comes_from_settings(self, settings):
        settings.INACTIVE_AFTER_MISSED_SCANS = 1
        ad = _ad()
        run = _run()
        _seen_by(run, 2)
        apply_scan_result(run)
        assert _fresh(ad).is_active is False

    def test_only_the_misses_move(self):
        ad = _ad(
            seen_day=0,
            title="Namas",
            price=150_000,
            last_checked_at=_day(4),
            last_check_result=Listing.CheckResult.OK,
        )
        run = _run()
        apply_scan_result(run)
        after = _fresh(ad)
        assert after.missed_scans == 1
        assert (after.title, after.price, after.last_seen_at) == ("Namas", 150_000, _day(0))
        assert (after.last_checked_at, after.last_check_result) == (_day(4), "ok")
        assert after.inactive_since is None
        assert after.inactive_reason == ""

    def test_nothing_is_deleted_and_the_owners_marks_stay(self, settings):
        settings.INACTIVE_AFTER_MISSED_SCANS = 1
        ad = _ad()
        baker.make(ListingMark, listing=ad, is_favourite=True, note="Patiko kiemas")
        run = _run()
        _seen_by(run, 2)
        before = Listing.objects.count()

        apply_scan_result(run)

        assert Listing.objects.count() == before
        assert _fresh(ad).is_active is False
        mark = ListingMark.objects.get(listing=ad)
        assert (mark.is_favourite, mark.note) == (True, "Patiko kiemas")

    def test_inactive_ads_are_left_alone(self):
        gone = _ad(is_active=False, inactive_reason="gone", inactive_since=_day(2), missed_scans=0)
        manual = _ad(is_active=False, inactive_reason="manual", missed_scans=1)
        apply_scan_result(_run())
        assert (_fresh(gone).missed_scans, _fresh(gone).inactive_reason) == (0, "gone")
        assert _fresh(gone).inactive_since == _day(2)
        assert (_fresh(manual).missed_scans, _fresh(manual).inactive_reason) == (1, "manual")

    def test_scope_is_the_runs_source_and_property_type(self):
        other_source = _ad(source="skelbiu")
        flat = _ad(property_type="flat")
        run = _run()
        _seen_by(run, 2)
        apply_scan_result(run)
        assert _fresh(other_source).missed_scans == 0
        assert _fresh(flat).missed_scans == 0

    def test_an_ad_present_on_the_portal_but_not_saved_is_no_miss(self):
        dropped, listed, gone = _ad(), _ad(), _ad()
        run = _run()
        _seen_by(run, 3)

        result = apply_scan_result(run, present_urls=[dropped.source_url, listed.source_url, ""])

        assert (_fresh(dropped).missed_scans, _fresh(listed).missed_scans) == (0, 0)
        assert _fresh(gone).missed_scans == 1
        assert result["unseen"] == 1

    def test_a_present_link_in_another_form_than_the_stored_url_is_no_miss(self):
        """Index links and dropped items reach the step as found on the page; the stored
        source_url is canonical (no tracking parameters, no fragment, at most 500 characters).
        Both sides are compared in the stored form (ingest review F8)."""
        tracked = _ad()
        long_url = "https://domoplius.lt/skelbimai/" + "a" * 600 + ".html"
        clipped = _ad(source_url=long_url[:500])  # what the write pipeline stores
        gone = _ad()
        run = _run()
        _seen_by(run, 7)

        result = apply_scan_result(
            run,
            present_urls=[
                f"{tracked.source_url}?utm_source=fb&fbclid=x1#photos",
                long_url,
            ],
        )

        assert (_fresh(tracked).missed_scans, _fresh(clipped).missed_scans) == (0, 0)
        assert _fresh(gone).missed_scans == 1
        assert result["unseen"] == 1

    def test_the_stored_form_is_canonical_and_fits_the_column(self):
        assert SOURCE_URL_MAX == Listing._meta.get_field("source_url").max_length
        long_url = "https://domoplius.lt/" + "b" * 700
        assert stored_source_url(f"{long_url}?utm_medium=x#top") == long_url[:SOURCE_URL_MAX]
        assert stored_source_url("https://x.lt/a?id=7&utm_source=fb#y") == "https://x.lt/a?id=7"

    def test_a_row_stored_before_urls_were_canonical_still_matches_its_raw_link(self):
        legacy = _ad(source_url="https://domoplius.lt/skelbimai/lc-legacy.html?utm_source=x")
        run = _run()
        _seen_by(run, 3)

        apply_scan_result(run, present_urls=[legacy.source_url])

        assert _fresh(legacy).missed_scans == 0

    def test_a_sibling_targets_run_sighting_counts_as_seen(self):
        # Yesterday's house scan, then today a flat scan of the same source sighted a
        # house-typed ad, then today's house scan did not: it is still on the portal.
        _run(day=9)
        sighted_by_sibling = _ad(last_seen_at=_day(10) - timedelta(minutes=5))
        missing = _ad(last_seen_at=_day(9) + timedelta(minutes=2))  # only yesterday's scan
        run = _run(day=10)
        _seen_by(run, 3)

        apply_scan_result(run)

        assert _fresh(sighted_by_sibling).missed_scans == 0
        assert _fresh(missing).missed_scans == 1

    def test_the_result_says_what_was_done(self):
        run = _run()
        _ad()
        result = apply_scan_result(run)
        assert result["run_id"] == run.pk
        assert "1 misses counted" in result["detail"]


@pytest.mark.django_db
class TestRunsThatCountNothing:
    """Each of these must leave every ad exactly as it was."""

    @pytest.fixture
    def unseen(self):
        """An ad two earlier complete scans missed: one more counted miss would switch it off,
        so a guard that let a run through would show."""
        for day in (1, 2):
            _run(day=day)
        return _ad(seen_day=0, missed_scans=2)

    def _assert_untouched(self, result, unseen, reason):
        assert result["applied"] is False
        assert result["reason"] == reason
        assert result["counted"] == result["deactivated"] == 0
        ad = _fresh(unseen)
        assert (ad.missed_scans, ad.is_active, ad.inactive_reason) == (2, True, "")

    def test_unknown_source(self, unseen):
        result = apply_scan_result(_run(spider="nosuchsite"))
        self._assert_untouched(result, unseen, "unknown_source")

    def test_gov_source(self, unseen):
        result = apply_scan_result(_run(spider="tpdris", property_type=""))
        self._assert_untouched(result, unseen, "not_listing_source")

    @pytest.mark.parametrize(
        "status",
        [
            ScrapeRun.Status.PARTIAL,
            ScrapeRun.Status.BLOCKED,
            ScrapeRun.Status.FAILED,
            ScrapeRun.Status.EMPTY,
            ScrapeRun.Status.RUNNING,
        ],
    )
    def test_a_run_that_is_not_ok(self, unseen, status):
        self._assert_untouched(apply_scan_result(_run(status=status)), unseen, "status_not_ok")

    @pytest.mark.parametrize("walk_complete", [False, None])
    def test_a_walk_that_was_not_complete(self, unseen, walk_complete):
        result = apply_scan_result(_run(walk_complete=walk_complete))
        self._assert_untouched(result, unseen, "walk_not_complete")

    def test_no_property_type(self, unseen):
        result = apply_scan_result(_run(property_type=""))
        self._assert_untouched(result, unseen, "no_property_type")

    def test_nothing_saved(self, unseen):
        self._assert_untouched(apply_scan_result(_run(items_saved=0)), unseen, "nothing_saved")

    def test_a_property_type_the_source_does_not_scan(self, unseen):
        _ad(property_type="flat")
        result = apply_scan_result(_run(property_type="flat"))
        self._assert_untouched(result, unseen, "not_a_target")

    def test_a_manual_run_with_another_region(self, unseen):
        result = apply_scan_result(_run(args={"region": "klaipeda"}))
        self._assert_untouched(result, unseen, "args_differ_from_registry")
        assert "region" in result["detail"]

    def test_a_manual_run_with_an_unknown_arg(self, unseen):
        result = apply_scan_result(_run(args={"start_url": "https://domoplius.lt/kita"}))
        self._assert_untouched(result, unseen, "args_differ_from_registry")

    def test_another_page_cap_still_counts_when_the_walk_was_complete(self, unseen):
        run = _run(args={"max_pages": "1"})
        _seen_by(run, 3)
        assert apply_scan_result(run)["applied"] is True
        ad = _fresh(unseen)
        assert (ad.missed_scans, ad.is_active, ad.inactive_reason) == (3, False, NOT_SEEN)

    def test_a_run_with_no_args_recorded_counts(self, unseen):
        run = _run(args={})
        _seen_by(run, 3)
        assert apply_scan_result(run)["applied"] is True
        assert _fresh(unseen).missed_scans == 3

    def test_the_stored_row_decides_not_a_stale_instance(self, unseen):
        run = _run()
        ScrapeRun.objects.filter(pk=run.pk).update(status=ScrapeRun.Status.PARTIAL)
        self._assert_untouched(apply_scan_result(run), unseen, "status_not_ok")


@pytest.mark.django_db
class TestMassMissGuard:
    def test_most_ads_unseen_is_taken_for_a_broken_scan(self, caplog):
        run = _run()
        unseen = [_ad() for _ in range(4)]
        _seen_by(run, 2)

        with caplog.at_level("WARNING", logger="apps.listings.lifecycle"):
            result = apply_scan_result(run)

        assert result["applied"] is False
        assert result["reason"] == "mass_miss"
        assert (result["active"], result["unseen"]) == (6, 4)
        assert all(_fresh(ad).missed_scans == 0 for ad in unseen)
        assert "4 of 6" in caplog.text

    def test_a_redesign_never_switches_a_source_off(self, settings):
        settings.INACTIVE_AFTER_MISSED_SCANS = 1
        ads = [_ad(missed_scans=0) for _ in range(10)]
        run = _run()
        _seen_by(run, 1)  # the scan "worked" and saved one ad
        assert apply_scan_result(run)["reason"] == "mass_miss"
        assert Listing.objects.filter(pk__in=[a.pk for a in ads], is_active=True).count() == 10

    def test_exactly_the_share_is_still_counted(self):
        run = _run()
        unseen = [_ad() for _ in range(3)]
        _seen_by(run, 3)
        assert apply_scan_result(run)["applied"] is True
        assert all(_fresh(ad).missed_scans == 1 for ad in unseen)

    def test_below_the_minimum_count_the_share_is_not_judged(self):
        # A small agency: two of its three houses sold. Two unseen ads are below the minimum.
        run = _run()
        sold, also_sold = _ad(), _ad()
        _seen_by(run, 1)
        assert apply_scan_result(run)["applied"] is True
        assert (_fresh(sold).missed_scans, _fresh(also_sold).missed_scans) == (1, 1)

    def test_the_share_and_minimum_come_from_settings(self, settings):
        settings.LIFECYCLE_MAX_MISSED_SHARE = 0.25
        settings.LIFECYCLE_MASS_MISS_MIN_COUNT = 1
        run = _run()
        _ad()
        _seen_by(run, 2)  # 1 of 3 unseen: above a quarter
        assert apply_scan_result(run)["reason"] == "mass_miss"

    def test_present_ads_are_not_part_of_the_share(self):
        run = _run()
        present = [_ad() for _ in range(4)]
        missing = _ad()
        _seen_by(run, 2)
        result = apply_scan_result(run, present_urls={ad.source_url for ad in present})
        assert result["applied"] is True
        assert _fresh(missing).missed_scans == 1


@pytest.mark.django_db
class TestIdempotency:
    def test_applying_the_same_run_twice_counts_one_miss(self):
        ad = _ad()
        run = _run()
        _seen_by(run, 3)
        first, second = apply_scan_result(run), apply_scan_result(run)
        assert (first["counted"], second["counted"]) == (1, 0)
        assert _fresh(ad).missed_scans == 1

    def test_a_repeat_does_not_move_the_switch_off_time(self, settings):
        settings.INACTIVE_AFTER_MISSED_SCANS = 1
        ad = _ad()
        run = _run()
        _seen_by(run, 3)
        apply_scan_result(run)
        switched_off_at = _fresh(ad).inactive_since
        assert apply_scan_result(run)["deactivated"] == 0
        assert _fresh(ad).inactive_since == switched_off_at

    def test_reapplying_an_older_run_never_lowers_or_raises_the_count(self):
        ad = _ad()
        steady = [_ad() for _ in range(3)]
        runs = [_run(day=day) for day in (1, 2)]
        for run in runs:
            _resight(steady, run)
            apply_scan_result(run)
        assert _fresh(ad).missed_scans == 2
        apply_scan_result(runs[0])
        apply_scan_result(runs[1])
        assert _fresh(ad).missed_scans == 2

    def test_a_repeat_never_counts_more_misses_than_scans_without_the_ad(self):
        # The documented gap: the ad was present but dropped on day 1 (no miss then). Repeats
        # of day 2 may count day 1 once, but never beyond the two complete scans without it.
        ad = _ad()
        steady = [_ad() for _ in range(3)]
        day1, day2 = _run(day=1), _run(day=2)
        _resight(steady, day2)  # sighted by both runs, last on day 2
        apply_scan_result(day1, present_urls={ad.source_url})
        apply_scan_result(day2)
        assert _fresh(ad).missed_scans == 1
        for _ in range(3):
            apply_scan_result(day2)
        assert _fresh(ad).missed_scans == 2

    def test_a_sighting_starts_the_bound_afresh(self):
        # Missed on day 1, found again on day 2 (the write pipeline resets the count), missed
        # on day 3: the day-1 scan no longer backs a miss, so repeats of day 3 count one.
        ad = _ad()
        steady = [_ad() for _ in range(3)]
        day1, day2, day3 = _run(day=1), _run(day=2), _run(day=3)
        _resight(steady, day1)
        apply_scan_result(day1)
        assert _fresh(ad).missed_scans == 1
        _resight([*steady, ad], day2)
        apply_scan_result(day2)
        assert _fresh(ad).missed_scans == 0
        _resight(steady, day3)
        apply_scan_result(day3)
        apply_scan_result(day3)
        assert _fresh(ad).missed_scans == 1


@pytest.mark.django_db
class TestRetriesAndManualRuns:
    def test_a_failed_attempt_counts_nothing_and_its_retry_counts_once(self):
        ad = _ad()
        failed = _run(day=10, status=ScrapeRun.Status.FAILED, walk_complete=False)
        retry = _run(started_at=_day(10) + timedelta(minutes=30), attempt=2, retry_of=failed)
        _seen_by(retry, 3)
        assert apply_scan_result(failed)["applied"] is False
        assert apply_scan_result(retry)["counted"] == 1
        assert _fresh(ad).missed_scans == 1

    def test_an_ad_only_the_failed_attempt_saw_is_missed_by_the_retry_once(self):
        # The failed attempt's sighting is real (the pipeline reset the ad), but the complete
        # retry did not find it: one miss, backed by the retry alone.
        failed = _run(day=10, status=ScrapeRun.Status.FAILED, walk_complete=False)
        sighted = _ad(last_seen_at=failed.started_at + timedelta(minutes=2))
        retry = _run(started_at=_day(10) + timedelta(minutes=30), attempt=2, retry_of=failed)
        _seen_by(retry, 3)
        apply_scan_result(retry)
        apply_scan_result(retry)
        assert _fresh(sighted).missed_scans == 1

    def test_a_manual_run_counts_like_a_scheduled_one_when_it_qualifies(self):
        ad = _ad()
        run = _run(trigger=ScrapeRun.Trigger.MANUAL, args={"target": "house"})
        _seen_by(run, 3)
        assert apply_scan_result(run)["applied"] is True
        assert _fresh(ad).missed_scans == 1


@pytest.mark.django_db
class TestConfiguration:
    @pytest.mark.parametrize(
        "name, value",
        [
            ("INACTIVE_AFTER_MISSED_SCANS", 0),
            ("LIFECYCLE_MAX_MISSED_SHARE", 0),
            ("LIFECYCLE_MAX_MISSED_SHARE", 1.5),
            ("LIFECYCLE_MASS_MISS_MIN_COUNT", -1),
        ],
    )
    def test_a_bad_setting_fails_before_anything_is_written(self, settings, name, value):
        setattr(settings, name, value)
        ad = _ad()
        with pytest.raises(ImproperlyConfigured):
            apply_scan_result(_run())
        assert _fresh(ad).missed_scans == 0


class _Clock:
    def monotonic(self) -> float:
        return 0.0

    def sleep(self, seconds: float) -> None:
        pass


@pytest.mark.django_db
class TestValidityCheckerReason:
    """check_listing_validity switches an ad off with the reason the page gave."""

    def _check(self, status: int, text: str) -> Listing:
        ad = _ad()
        reply = MagicMock(status_code=status, text=text, url=ad.source_url)
        with (
            patch.object(tasks, "time", _Clock()),
            patch("apps.listings.tasks.requests.get", return_value=reply),
        ):
            tasks.check_listing_validity(batch_size=1)
        return _fresh(ad)

    def test_a_404_is_gone(self):
        ad = self._check(404, "")
        assert (ad.is_active, ad.inactive_reason) == (False, Listing.InactiveReason.GONE)
        assert ad.inactive_since == ad.last_checked_at

    def test_a_removal_notice_is_stale(self):
        ad = self._check(200, "<html><body>Šis skelbimas nebepasiekiamas</body></html>")
        assert (ad.is_active, ad.inactive_reason) == (False, Listing.InactiveReason.STALE)
        assert ad.inactive_since is not None

    def test_a_live_ad_gets_no_reason(self):
        ad = self._check(200, "<html><head><title>Namas</title></head><body>Namas</body></html>")
        assert (ad.is_active, ad.inactive_reason, ad.inactive_since) == (True, "", None)
