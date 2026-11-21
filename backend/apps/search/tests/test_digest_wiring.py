"""The digest's wiring: beat entries, the retired 30-minute notifier, the Celery tasks, the
`send_digest` command and /api/digest/. No test reaches Telegram or an SMTP server."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from io import StringIO
from zoneinfo import ZoneInfo

import pytest
from celery.schedules import crontab
from celery.signals import beat_init
from django.contrib.gis.geos import Point
from django.core.management import call_command
from django.test import Client
from django_celery_beat.models import CrontabSchedule, PeriodicTask
from model_bakery import baker

from apps.listings import channels
from apps.listings.models import Listing
from apps.search import tasks
from apps.search.models import DigestItem, DigestLog
from config.celery import app as celery_app
from config.celery import prune_stale_scan_tasks

pytestmark = pytest.mark.django_db

TOKEN = "123456:ABC-secret-token-value"
CHAT = "424242"
NOW = datetime(2026, 11, 21, 8, 30, tzinfo=ZoneInfo("Europe/Vilnius"))
OLD_TASK = "apps.search.tasks.notify_saved_searches"


@pytest.fixture(autouse=True)
def isolate(settings, monkeypatch, notify_recipient):
    settings.NOTIFY_EMAIL = ""
    settings.TELEGRAM_BOT_TOKEN = ""
    settings.TELEGRAM_CHAT_ID = ""
    settings.DIGEST_CHANNELS = []
    settings.EMAIL_HOST_PASSWORD = ""
    settings.DIGEST_HOUR = 8
    settings.DIGEST_MAX_ADS = 30
    settings.APP_BASE_URL = "http://localhost:5173"

    def no_network(*args, **kwargs):
        raise AssertionError("a test reached the network")

    monkeypatch.setattr(channels.requests, "post", no_network)


@pytest.fixture
def email_only(settings):
    settings.NOTIFY_EMAIL = "me@example.test"


def new_ad(*, seen: datetime | None = None, **fields) -> Listing:
    """A house first seen just now, or at `seen` (first_seen_at is auto_now_add, so setting
    it takes an update)."""
    fields.setdefault("location", Point(21.2420, 55.8835, srid=4326))
    fields.setdefault("property_type", Listing.PropertyType.HOUSE)
    fields.setdefault("listing_type", Listing.ListingType.SALE)
    fields.setdefault("is_active", True)
    fields.setdefault("title", "Namas prie miško")
    listing = baker.make(Listing, **fields)
    if seen is not None:
        Listing.objects.filter(pk=listing.pk).update(first_seen_at=seen)
    return listing


# --- Beat schedule and the retired notifier ----------------------------------------------------


def test_the_digest_is_on_the_beat_schedule():
    schedule = celery_app.conf.beat_schedule
    daily = schedule["send-daily-digest"]
    assert daily["task"] == "apps.search.tasks.send_daily_digest"
    assert daily["schedule"] == crontab(hour=8, minute=0)  # DIGEST_HOUR default
    hourly = schedule["send-digest-if-due"]
    assert hourly["task"] == "apps.search.tasks.send_digest_if_due"
    assert hourly["schedule"] == crontab(minute=20)


def test_the_old_30_minute_notifier_is_gone():
    schedule = celery_app.conf.beat_schedule
    assert "notify-saved-searches" not in schedule
    assert OLD_TASK not in {entry["task"] for entry in schedule.values()}
    assert not hasattr(tasks, "notify_saved_searches")


def _periodic(name: str, task: str) -> PeriodicTask:
    cron, _ = CrontabSchedule.objects.get_or_create(minute="*/30", hour="*")
    return PeriodicTask.objects.create(name=name, task=task, crontab=cron)


def test_the_retired_beat_row_is_pruned_and_the_digest_rows_stay():
    _periodic("notify-saved-searches", OLD_TASK)
    _periodic("send-daily-digest", "apps.search.tasks.send_daily_digest")
    _periodic("send-digest-if-due", "apps.search.tasks.send_digest_if_due")
    _periodic("hand-made", "apps.classifier.tasks.cluster_listings")

    removed = prune_stale_scan_tasks(celery_app.conf.beat_schedule)

    assert removed == ["notify-saved-searches"]
    assert set(PeriodicTask.objects.values_list("name", flat=True)) == {
        "send-daily-digest",
        "send-digest-if-due",
        "hand-made",
    }


def test_the_retired_beat_row_is_pruned_when_beat_starts():
    _periodic("notify-saved-searches", OLD_TASK)

    beat_init.send(sender=None)

    assert not PeriodicTask.objects.filter(task=OLD_TASK).exists()


# --- Tasks -------------------------------------------------------------------------------------


def test_the_daily_task_sends_the_digest(email_only, mailoutbox):
    new_ad()

    result = tasks.send_daily_digest()

    assert result["status"] == "sent"
    assert len(mailoutbox) == 1
    assert tasks.send_daily_digest()["status"] == "skipped"  # once a day
    assert len(mailoutbox) == 1


def test_the_hourly_check_waits_for_the_digest_hour(email_only, settings, monkeypatch, mailoutbox):
    new_ad(seen=NOW - timedelta(hours=2))
    monkeypatch.setattr("apps.search.tasks.timezone.now", lambda: NOW)  # 08:30 local
    settings.DIGEST_HOUR = 9

    assert tasks.send_digest_if_due()["status"] == "too_early"
    assert mailoutbox == [] and DigestLog.objects.count() == 0


def test_the_hourly_check_catches_up_once_the_hour_has_passed(
    email_only, settings, monkeypatch, mailoutbox
):
    """The laptop was asleep at 08:00: at 08:20 the missing digest goes out, once."""
    new_ad(seen=NOW - timedelta(hours=2))
    monkeypatch.setattr("apps.search.tasks.timezone.now", lambda: NOW)
    settings.DIGEST_HOUR = 8

    assert tasks.send_digest_if_due()["status"] == "sent"
    assert tasks.send_digest_if_due()["status"] == "skipped"
    monkeypatch.setattr("apps.search.tasks.timezone.now", lambda: NOW + timedelta(hours=3))
    assert tasks.send_digest_if_due()["status"] == "skipped"
    assert len(mailoutbox) == 1


def test_task_results_are_json_safe(email_only):
    new_ad()
    json.dumps(tasks.send_daily_digest())  # the Celery result backend serialises to JSON


# --- Management command ------------------------------------------------------------------------


def run_command(*args: str) -> str:
    out = StringIO()
    call_command("send_digest", *args, stdout=out)
    return out.getvalue()


def test_command_dry_run_prints_the_preview_and_writes_nothing(email_only, mailoutbox):
    new_ad(title="Namas prie miško")

    output = run_command("--dry-run")

    assert "Status: dry_run" in output
    assert "email: preview (1 new, 0 price drops, 1 listed, 0 more)" in output
    assert "Namas prie miško" in output
    assert DigestLog.objects.count() == 0 and mailoutbox == []


def test_command_sends_and_reports_each_channel(email_only, mailoutbox):
    new_ad()

    output = run_command()

    assert "Status: sent" in output
    assert "email: sent (1 new, 0 price drops, 1 listed, 0 more)" in output
    assert len(mailoutbox) == 1
    assert "skipped_today" in run_command()
    assert "Status: empty" in run_command("--force")  # nothing new: never twice


def test_command_says_what_to_set_when_no_channel_is_configured():
    output = run_command()

    assert "Status: no_channels" in output
    assert "NOTIFY_EMAIL" in output and "TELEGRAM_BOT_TOKEN" in output


# --- API ---------------------------------------------------------------------------------------


@pytest.fixture
def client() -> Client:
    return Client()


def post_send(client: Client, **body) -> dict:
    response = client.post(
        "/api/digest/send", data=json.dumps(body), content_type="application/json"
    )
    assert response.status_code == 200, response.content
    return response.json()


def test_status_lists_channels_hour_and_recent_logs(client, email_only, settings):
    settings.TELEGRAM_BOT_TOKEN = TOKEN
    settings.TELEGRAM_CHAT_ID = CHAT
    settings.DIGEST_HOUR = 7
    DigestLog.objects.create(channel="email", status="sent", listing_count=3)

    response = client.get("/api/digest/status")

    assert response.status_code == 200
    body = response.json()
    assert body["channels"] == ["email", "telegram"]
    assert body["digest_hour"] == 7
    assert body["max_ads"] == 30
    (row,) = body["recent"]
    assert (row["channel"], row["status"], row["listing_count"]) == ("email", "sent", 3)


def test_status_shows_only_the_last_ten_newest_first(client, email_only):
    for number in range(12):
        DigestLog.objects.create(
            channel="email",
            status="empty",
            created_at=NOW + timedelta(hours=number),
            listing_count=number,
        )

    recent = client.get("/api/digest/status").json()["recent"]

    assert [row["listing_count"] for row in recent] == list(range(11, 1, -1))


def test_status_has_no_secrets_not_even_masked(client, email_only, settings):
    settings.TELEGRAM_BOT_TOKEN = TOKEN
    settings.TELEGRAM_CHAT_ID = CHAT
    settings.EMAIL_HOST_PASSWORD = "hunter2-very-secret"
    # An old row from before scrubbing existed, or a stray value: scrubbed on the way out.
    stray = f"url /bot{TOKEN}/sendMessage hunter2-very-secret"
    DigestLog.objects.create(channel="telegram", status="failed", error=stray)

    text = client.get("/api/digest/status").content.decode()

    for secret in (TOKEN, "123456", "ABC-secret", CHAT, "hunter2", "me@example.test"):
        assert secret not in text
    assert "/bot[hidden]/sendMessage" in text


def test_send_dry_run_returns_the_preview_and_writes_nothing(client, email_only, mailoutbox):
    new_ad(title="Namas prie miško")

    body = post_send(client, dry_run=True)

    assert body["status"] == "dry_run" and body["dry_run"] is True
    assert "Namas prie miško" in body["preview"]
    assert body["channels"]["email"] == {
        "status": "preview",
        "new": 1,
        "price_drops": 0,
        "listed": 1,
        "more": 0,
        "error": "",
    }
    assert DigestLog.objects.count() == 0 and mailoutbox == []


def test_send_sends_and_a_second_send_waits_unless_forced(client, email_only, mailoutbox):
    new_ad()

    first = post_send(client)
    second = post_send(client)
    forced = post_send(client, force=True)

    assert first["status"] == "sent" and first["preview"] == ""
    assert second["status"] == "skipped"
    assert forced["status"] == "empty"  # nothing new since the first one: never twice
    assert len(mailoutbox) == 1
    assert DigestItem.objects.count() == 1


def test_send_with_no_channel_says_so(client):
    assert post_send(client)["status"] == "no_channels"
