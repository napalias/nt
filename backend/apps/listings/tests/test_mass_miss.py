"""A tripped mass-miss guard is never silent (apps/listings/lifecycle.py, attention.py).

The guard itself is tested in test_lifecycle.py. Here: it opens one needs-attention item with
the numbers, refreshes that item on the next tripped scan, closes it by itself once the scans
pass the guard again (queueing no scan), and an error in any of that never changes the step's
own result. Sightings are set on the rows directly; each step runs at its run's close, as the
scrapers' recorder calls it.
"""

import itertools
from datetime import datetime, timedelta
from unittest.mock import patch

import pytest
from django.contrib.gis.geos import Point
from django.core import mail
from django.db import connection
from django.utils import timezone
from model_bakery import baker

from apps.listings import attention
from apps.listings.lifecycle import apply_scan_result
from apps.listings.models import AttentionItem, Listing, ScrapeRun
from apps.listings.sources import get_source

pytestmark = pytest.mark.django_db

_ids = itertools.count(1)
T0 = timezone.now() - timedelta(days=30)
MASS_MISS = AttentionItem.Kind.MASS_MISS
OPEN = AttentionItem.Status.OPEN
RESOLVED = AttentionItem.Status.RESOLVED
HOUSE_URL = "https://domoplius.lt/skelbimai/namai-kotedzai-sodai/kretinga"


@pytest.fixture(autouse=True)
def email_only(settings):
    """Notifications reach Django's locmem outbox only, never the real Telegram bot."""
    settings.TELEGRAM_BOT_TOKEN = ""
    settings.TELEGRAM_CHAT_ID = ""
    settings.DIGEST_CHANNELS = []


@pytest.fixture
def houses_and_plots(settings):
    settings.SCAN_PROPERTY_TYPES = ["house", "plot"]


def _day(n: float) -> datetime:
    return T0 + timedelta(days=n)


def _run(day: float, property_type: str = "house", **kwargs) -> ScrapeRun:
    """A complete, healthy domoplius scan with the registry's args, ten minutes long."""
    source = get_source("domoplius")
    started = _day(day)
    fields = {
        "spider": "domoplius",
        "property_type": property_type,
        "status": ScrapeRun.Status.OK,
        "walk_complete": True,
        "items_saved": 5,
        "started_at": started,
        "finished_at": started + timedelta(minutes=10),
        "args": source.crawl_args(source.target(property_type), {}),
    }
    fields.update(kwargs)
    return baker.make(ScrapeRun, **fields)


def _ad(seen: datetime, property_type: str = "house") -> Listing:
    n = next(_ids)
    return baker.make(
        Listing,
        source="domoplius",
        source_id=f"mm-{n}",
        source_url=f"https://domoplius.lt/skelbimai/mm-{n}.html",
        property_type=property_type,
        is_active=True,
        last_seen_at=seen,
        location=Point(21.2420, 55.8835, srid=4326),
        address_raw="Kretinga",
    )


def _old_ads(count: int = 4, property_type: str = "house") -> list[Listing]:
    """Ads no scan of the Kretinga area will ever sight again."""
    return [_ad(_day(-200), property_type) for _ in range(count)]


def _seen_by(run: ScrapeRun, count: int) -> list[Listing]:
    return [_ad(run.started_at + timedelta(minutes=1), run.property_type) for _ in range(count)]


def _apply(run: ScrapeRun) -> dict:
    """The lifecycle step at the run's close, the clock where the recorder would read it."""
    with patch("django.utils.timezone.now", return_value=run.finished_at):
        return apply_scan_result(run)


def _trip(day: float, property_type: str = "house") -> dict:
    """A scan that sights two ads while the old ones stay unseen: the guard trips."""
    run = _run(day, property_type)
    _seen_by(run, 2)
    result = _apply(run)
    assert result["reason"] == "mass_miss"
    return result


def _pass(day: float, property_type: str = "house") -> dict:
    """A scan that sights every active ad of its scope: applied normally."""
    run = _run(day, property_type)
    Listing.objects.filter(source="domoplius", property_type=property_type, is_active=True).update(
        last_seen_at=run.started_at + timedelta(minutes=1)
    )
    result = _apply(run)
    assert result["applied"] is True
    return result


def _item() -> AttentionItem:
    return AttentionItem.objects.get(spider="domoplius", kind=MASS_MISS)


class TestTheGuardOpensAnItem:
    def test_a_tripped_guard_opens_one_item_with_the_numbers_and_counts_nothing(self):
        old = _old_ads(4)
        run = _run(10)
        _seen_by(run, 2)

        result = _apply(run)

        assert (result["reason"], result["active"], result["unseen"]) == ("mass_miss", 6, 4)
        assert (result["counted"], result["deactivated"]) == (0, 0)
        item = _item()
        assert item.status == OPEN
        assert item.scrape_run == run
        assert item.url == HOUSE_URL
        assert f"#{run.pk}" in item.message
        assert "4 iš 6" in item.message
        assert "„Namas“" in item.message
        assert "50%" in item.message
        assert all(
            (ad.missed_scans, ad.is_active) == (0, True)
            for ad in Listing.objects.filter(pk__in=[a.pk for a in old])
        )

    def test_a_second_tripped_scan_refreshes_the_item_and_opens_none(self):
        _old_ads(4)
        _trip(10)
        first = _item()
        _old_ads(1)

        second_run = _run(11)
        Listing.objects.filter(last_seen_at__gte=_day(0)).update(
            last_seen_at=second_run.started_at + timedelta(minutes=1)
        )
        second = _apply(second_run)

        assert (second["reason"], second["active"], second["unseen"]) == ("mass_miss", 7, 5)
        assert AttentionItem.objects.count() == 1
        item = _item()
        assert item.pk == first.pk
        assert item.scrape_run == second_run
        assert item.last_seen_at > first.last_seen_at
        assert "5 iš 7" in item.message and f"#{second_run.pk}" in item.message
        assert len(mail.outbox) == 1  # the owner is told once per item
        assert not Listing.objects.filter(missed_scans__gt=0).exists()

    def test_a_scan_applied_normally_opens_no_item(self):
        _pass(10)
        assert not AttentionItem.objects.exists()

    def test_a_run_the_step_skips_opens_no_item(self):
        _old_ads(4)
        run = _run(10, walk_complete=False)
        _seen_by(run, 2)
        assert _apply(run)["reason"] == "walk_not_complete"
        assert not AttentionItem.objects.exists()

    def test_the_owner_is_told_through_the_delivery_channels(self):
        _old_ads(4)
        with patch("apps.listings.channels.send", return_value={"email": "sent"}) as send:
            _trip(10)
        send.assert_called_once()
        subject, text = send.call_args.args
        assert "Domoplius.lt" in subject
        assert "Nuskaitymas nerado daugumos skelbimų" in subject
        assert "4 iš 6" in text
        assert "retire_listings --source domoplius" in text

    def test_the_e_mail_names_the_command(self):
        _old_ads(4)
        _trip(10)
        assert len(mail.outbox) == 1
        body = mail.outbox[0].body
        assert "python manage.py retire_listings --source domoplius" in body
        assert HOUSE_URL in body


class TestWhatToDo:
    def test_three_numbered_steps_with_the_command_in_full(self):
        _old_ads(4)
        _trip(10)
        steps = attention.steps_for(_item())
        day = timezone.localdate(_day(10)).isoformat()
        command = (
            "docker compose exec backend python manage.py retire_listings --source domoplius "
            f"--property-type house --not-seen-since {day}"
        )
        assert steps.startswith("1. ")
        assert "\n2. " in steps and "\n3. " in steps
        assert HOUSE_URL in steps
        assert f"{command} --dry-run" in steps
        assert "be --dry-run" in steps
        assert "„Sutvarkyta, tęsti skenavimą“" in steps

    def test_the_api_shows_the_same_steps(self, client):
        _old_ads(4)
        _trip(10)
        [row] = client.get("/api/attention/").json()
        assert row["kind"] == "mass_miss"
        assert row["kind_label"] == "Nuskaitymas nerado daugumos skelbimų"
        assert row["what_to_do"] == attention.steps_for(_item())
        assert row["session_command"] is None

    def test_the_date_is_that_of_the_scan_three_complete_scans_back(self, settings):
        settings.INACTIVE_AFTER_MISSED_SCANS = 3
        for day in (6, 7):
            _run(day)
        _run(8, walk_complete=False)  # not a complete scan: not counted back
        _run(8.5, property_type="plot")  # another scope
        latest = _run(9)
        assert attention.retire_since(latest) == timezone.localdate(_day(6))

    def test_with_fewer_scans_the_oldest_one_gives_the_date(self, settings):
        settings.INACTIVE_AFTER_MISSED_SCANS = 3
        run = _run(9)
        assert attention.retire_since(run) == timezone.localdate(_day(9))

    def test_without_a_run_the_date_is_a_placeholder(self):
        steps = attention.what_to_do("domoplius", MASS_MISS, HOUSE_URL)
        assert "--source domoplius --not-seen-since METAI-MĖNUO-DIENA --dry-run" in steps


class TestTheItemClosesByItself:
    def test_a_normally_applied_scan_closes_it_and_queues_no_scan(
        self, django_capture_on_commit_callbacks
    ):
        _old_ads(4)
        _trip(10)
        Listing.objects.filter(last_seen_at__lt=_day(0)).update(is_active=False)  # retired

        with (
            patch("apps.listings.tasks.run_spider.delay") as run_spider,
            patch("apps.listings.tasks.resume_after_attention.delay") as resume_task,
            django_capture_on_commit_callbacks(execute=True) as callbacks,
        ):
            run = _run(11)
            _seen_by(run, 2)
            Listing.objects.filter(is_active=True).update(
                last_seen_at=run.started_at + timedelta(minutes=1)
            )
            assert _apply(run)["applied"] is True

        item = _item()
        assert item.status == RESOLVED
        assert item.resolved_at == run.finished_at
        assert item.resume_requested_at is None
        assert f"#{run.pk}" in item.resolution_note
        assert "savaime" in item.resolution_note
        assert callbacks == []
        run_spider.assert_not_called()
        resume_task.assert_not_called()
        assert attention.resume(item.pk)["queued"] is False  # and resume refuses it too

    def test_a_new_trip_after_it_closed_opens_a_new_item(self):
        old = _old_ads(4)
        _trip(10)
        Listing.objects.filter(pk__in=[a.pk for a in old]).update(is_active=False)
        _pass(11)
        Listing.objects.filter(pk__in=[a.pk for a in old]).update(is_active=True)

        _trip(12)

        assert AttentionItem.objects.filter(kind=MASS_MISS).count() == 2
        assert AttentionItem.objects.filter(kind=MASS_MISS, status=OPEN).count() == 1

    def test_an_item_the_owner_closed_is_left_alone(self):
        _old_ads(4)
        _trip(10)
        attention.dismiss(_item(), "ne dabar")
        Listing.objects.filter(last_seen_at__lt=_day(0)).update(is_active=False)
        _pass(11)
        item = _item()
        assert (item.status, item.resolution_note) == (AttentionItem.Status.DISMISSED, "ne dabar")

    def test_a_scan_that_finished_before_the_last_trip_does_not_close_it(self):
        _old_ads(4)
        earlier = _run(9)
        _seen_by(earlier, 20)
        assert _apply(earlier)["applied"] is True
        _trip(10)

        assert _apply(earlier)["applied"] is True  # re-applied by hand after the trip

        assert _item().status == OPEN

    def test_another_source_does_not_close_it(self):
        _old_ads(4)
        _trip(10)
        other = baker.make(
            ScrapeRun,
            spider="alio",
            property_type="house",
            status=ScrapeRun.Status.OK,
            walk_complete=True,
            items_saved=5,
            started_at=_day(11),
            finished_at=_day(11) + timedelta(minutes=10),
            args={},
        )
        _apply(other)
        assert _item().status == OPEN


class TestTwoPropertyTypesShareOneItem:
    def test_another_types_scan_alone_does_not_close_it(self, houses_and_plots):
        _old_ads(4)
        _trip(10)
        _pass(10.1, "plot")
        assert _item().status == OPEN

    def test_it_closes_once_both_types_pass_after_the_trip(self, houses_and_plots):
        _old_ads(4)
        _trip(10)
        _pass(10.1, "plot")
        Listing.objects.filter(last_seen_at__lt=_day(0)).update(is_active=False)
        _pass(11)
        assert _item().status == RESOLVED

    def test_a_pass_of_the_other_type_before_the_trip_does_not_count(self, houses_and_plots):
        _pass(9.9, "plot")
        _old_ads(4)
        _trip(10)
        Listing.objects.filter(last_seen_at__lt=_day(0)).update(is_active=False)

        _pass(11)
        assert _item().status == OPEN  # nothing says plots still pass since the trip

        _pass(11.1, "plot")
        assert _item().status == RESOLVED

    def test_while_the_other_type_still_trips_it_stays_open(self, houses_and_plots):
        old_houses = _old_ads(4, "house")
        _old_ads(4, "plot")
        _trip(10, "house")
        _trip(10.1, "plot")
        Listing.objects.filter(pk__in=[a.pk for a in old_houses]).update(is_active=False)

        _pass(11, "house")

        item = _item()
        assert item.status == OPEN
        assert "„Sklypas“" in item.message  # the last trip was the plot scan's
        assert AttentionItem.objects.count() == 1

    def test_a_scan_that_does_not_qualify_does_not_count_as_a_pass(self, houses_and_plots):
        _old_ads(4)
        _trip(10)
        _run(10.1, "plot", walk_complete=False)
        _run(10.2, "plot", args={"region": "vilnius"})
        Listing.objects.filter(last_seen_at__lt=_day(0)).update(is_active=False)
        _pass(11)
        assert _item().status == OPEN

    def test_an_unscheduled_type_that_tripped_last_must_pass_too(self, settings):
        settings.SCAN_PROPERTY_TYPES = ["house"]
        _old_ads(4, "plot")
        _trip(10, "plot")  # a hand-started plot scan
        _pass(11, "house")
        assert _item().status == OPEN


class TestErrorsNeverChangeTheResult:
    def test_an_error_opening_the_item_leaves_the_result_and_is_logged(self, caplog):
        _old_ads(4)
        run = _run(10)
        _seen_by(run, 2)
        with (
            patch.object(attention, "open_item", side_effect=RuntimeError("queue down")),
            caplog.at_level("WARNING", logger="apps.listings.lifecycle"),
        ):
            result = _apply(run)
        assert (result["reason"], result["active"], result["unseen"]) == ("mass_miss", 6, 4)
        assert "needs-attention queue was not updated" in caplog.text
        assert not AttentionItem.objects.exists()

    def test_a_database_error_in_the_queue_does_not_poison_the_transaction(self):
        _old_ads(4)
        run = _run(10)
        _seen_by(run, 2)

        def broken(*args, **kwargs):
            with connection.cursor() as cursor:
                cursor.execute("SELECT * FROM no_such_table_for_this_test")

        with patch.object(attention, "open_item", side_effect=broken):
            result = _apply(run)

        assert result["reason"] == "mass_miss"
        assert Listing.objects.count() == 6  # the test's transaction is still usable

    def test_an_error_closing_the_item_keeps_the_counted_misses(self):
        _old_ads(4)
        _trip(10)
        gone = _ad(_day(9))  # sighted before the trip, missing from the next scan
        Listing.objects.filter(last_seen_at__lt=_day(0)).update(is_active=False)
        run = _run(11)
        Listing.objects.filter(is_active=True).exclude(pk=gone.pk).update(
            last_seen_at=run.started_at + timedelta(minutes=1)
        )
        with patch.object(attention, "clear", side_effect=RuntimeError("queue down")):
            result = _apply(run)
        assert (result["applied"], result["counted"]) == (True, 1)
        assert Listing.objects.get(pk=gone.pk).missed_scans == 1
        assert _item().status == OPEN

    def test_a_bad_scan_setting_closes_nothing_and_breaks_nothing(self, settings):
        _old_ads(4)
        _trip(10)
        settings.SCAN_PROPERTY_TYPES = ["castle"]
        Listing.objects.filter(last_seen_at__lt=_day(0)).update(is_active=False)
        assert _pass(11)["applied"] is True
        assert _item().status == OPEN
