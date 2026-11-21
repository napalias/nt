"""The digest's "Priminimai" section (apps/search/reminders.py) and how the digest treats an ad
that an instant alert already announced. Mail uses Django's test backend and Telegram a mocked
`requests.post`: nothing here reaches a network."""

from __future__ import annotations

import itertools
from datetime import date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from django.contrib.gis.geos import Point
from model_bakery import baker

from apps.classifier.models import ListingCluster
from apps.listings import channels
from apps.listings.models import ExcludedListing, Listing
from apps.personal.models import ListingMark
from apps.search import reminders
from apps.search.digest import build_digest, send_digest
from apps.search.models import DigestItem, DigestLog, InstantAlert, SavedSearch

pytestmark = pytest.mark.django_db

VILNIUS = ZoneInfo("Europe/Vilnius")
NOW = datetime(2026, 11, 21, 8, 30, tzinfo=VILNIUS)
TODAY = date(2026, 11, 21)
DAY = timedelta(days=1)
HOUR = timedelta(hours=1)
_counter = itertools.count(1)


def ad(*, seen: datetime = NOW - 2 * HOUR, **fields) -> Listing:
    number = next(_counter)
    fields.setdefault("location", Point(21.2420, 55.8835, srid=4326))
    fields.setdefault("property_type", Listing.PropertyType.HOUSE)
    fields.setdefault("listing_type", Listing.ListingType.SALE)
    fields.setdefault("title", f"Namas Nr{number:04d}")
    fields.setdefault("source_url", f"https://www.aruodas.lt/skelbimai/{number}")
    fields.setdefault("is_active", True)
    listing = baker.make(Listing, **fields)
    Listing.objects.filter(pk=listing.pk).update(first_seen_at=seen)
    listing.refresh_from_db()
    return listing


def old_ad(**fields) -> Listing:
    """An ad seen long ago, so it is no news and only a reminder can bring it into a digest."""
    return ad(seen=NOW - 30 * DAY, **fields)


def mark(listing: Listing, **fields) -> ListingMark:
    return ListingMark.objects.create(listing=listing, **fields)


def at(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=VILNIUS)


@pytest.fixture(autouse=True)
def isolate(settings, monkeypatch):
    settings.NOTIFY_EMAIL = "me@example.test"
    settings.TELEGRAM_BOT_TOKEN = ""
    settings.TELEGRAM_CHAT_ID = ""
    settings.DIGEST_CHANNELS = []
    settings.EMAIL_HOST_PASSWORD = ""
    settings.DIGEST_MAX_ADS = 30
    settings.DIGEST_FIRST_RUN_HOURS = 24
    settings.APP_BASE_URL = "http://localhost:5173"
    settings.REMINDER_REPEAT_DAYS = 7
    settings.REMINDER_VIEWING_DAYS_AHEAD = 1
    settings.REMINDER_NOTE_CHARS = 80

    def no_network(*args, **kwargs):
        raise AssertionError("a test reached the network")

    monkeypatch.setattr(channels.requests, "post", no_network)


def body_of(mailoutbox) -> str:
    return mailoutbox[0].body.replace("\xa0", " ")


# --- Reminders ---------------------------------------------------------------------------------


def test_a_reminder_for_today_is_listed_at_the_top(mailoutbox):
    news = ad(title="Naujas namas")
    due = old_ad(title="Senas namas", city="Kretinga", price=Decimal(95_000))
    mark(due, remind_at=TODAY, note="Paskambinti savininkui")

    assert send_digest(NOW)["status"] == "sent"

    body = body_of(mailoutbox)
    assert "PRIMINIMAI" in body
    assert body.index("PRIMINIMAI") < body.index("NAUJAS · Naujas namas")
    assert (
        f"• Priminimas šiandien · Senas namas (Kretinga, 95 000 €) — „Paskambinti savininkui“"
        f" · http://localhost:5173/listings/{due.pk}"
    ) in body
    assert news.title in body
    assert mailoutbox[0].subject == "NT suvestinė 2026-11-21: 1 naujas, 1 priminimas"
    assert "<h3>Priminimai</h3>" in mailoutbox[0].alternatives[0][0]


def test_an_overdue_reminder_is_listed_with_its_age_and_says_how_long_it_repeats(mailoutbox):
    mark(old_ad(title="Vakar"), remind_at=TODAY - DAY)
    mark(old_ad(title="Prieš tris"), remind_at=TODAY - 3 * DAY)

    send_digest(NOW)

    body = body_of(mailoutbox)
    assert "Priminimas vakar · Vakar" in body
    assert "Priminimas prieš 3 d. · Prieš tris" in body
    assert "Priminimas kartojamas iki 7 d. po nurodytos dienos." in body
    # the oldest first
    assert body.index("Prieš tris") < body.index("· Vakar")


def test_the_repeat_note_only_appears_when_a_past_reminder_is_listed(mailoutbox):
    mark(old_ad(), remind_at=TODAY)

    send_digest(NOW)

    assert "kartojamas" not in body_of(mailoutbox)


def test_a_reminder_stops_after_the_repeat_days(mailoutbox, settings):
    settings.REMINDER_REPEAT_DAYS = 7
    last = old_ad(title="Dar rodomas")
    expired = old_ad(title="Nebe")
    mark(last, remind_at=TODAY - 7 * DAY)
    mark(expired, remind_at=TODAY - 8 * DAY)

    items = reminders.due(NOW)

    assert [i.listing.pk for i in items] == [last.pk]


def test_the_repeat_days_come_from_the_setting(settings):
    listing = old_ad()
    mark(listing, remind_at=TODAY - 3 * DAY)
    settings.REMINDER_REPEAT_DAYS = 2
    assert reminders.due(NOW) == []
    settings.REMINDER_REPEAT_DAYS = 3
    assert [i.listing.pk for i in reminders.due(NOW)] == [listing.pk]


def test_a_future_reminder_and_a_cleared_one_are_not_listed():
    mark(old_ad(), remind_at=TODAY + DAY)
    mark(old_ad(), remind_at=None, note="Tik pastaba")

    assert reminders.due(NOW) == []


def test_a_reminder_repeats_in_each_daily_digest_until_it_expires(mailoutbox, settings):
    settings.REMINDER_REPEAT_DAYS = 1
    mark(old_ad(title="Kartojasi"), remind_at=TODAY)

    assert send_digest(NOW)["status"] == "sent"
    assert send_digest(NOW + DAY)["status"] == "sent"  # overdue by a day: still listed
    assert send_digest(NOW + 2 * DAY)["status"] == "empty"  # past the repeat days

    assert len(mailoutbox) == 2
    assert "Priminimas vakar · Kartojasi" in body_of(mailoutbox[1:])


def test_a_digest_with_only_reminders_is_still_sent(mailoutbox):
    mark(old_ad(), remind_at=TODAY)
    mark(old_ad(), remind_at=TODAY - DAY)

    result = send_digest(NOW)

    assert result["status"] == "sent"
    assert result["channels"]["email"]["reminders"] == 2
    assert result["channels"]["email"]["listed"] == 0
    assert mailoutbox[0].subject == "NT suvestinė 2026-11-21: 2 priminimai"
    log = DigestLog.objects.get()
    assert log.status == "sent" and log.listing_count == 0
    assert DigestItem.objects.count() == 0  # reminders are a view, not something "sent once"


def test_without_anything_the_digest_is_still_empty():
    old_ad()

    assert send_digest(NOW)["status"] == "empty"


def test_reminders_go_to_every_channel(settings, monkeypatch, mailoutbox):
    from apps.search.tests.test_alerts import FakePost  # a tiny recorder, no fixtures imported

    fake = FakePost()
    monkeypatch.setattr(channels.requests, "post", fake)
    settings.TELEGRAM_BOT_TOKEN = "123456:ABC-secret-token-value"
    settings.TELEGRAM_CHAT_ID = "424242"
    mark(old_ad(title="Namas"), remind_at=TODAY)

    result = send_digest(NOW)

    assert result["status"] == "sent"
    assert "PRIMINIMAI" in mailoutbox[0].body
    assert "PRIMINIMAI" in fake.texts[0]


def test_the_dry_run_previews_the_section():
    mark(old_ad(title="Peržiūrai"), remind_at=TODAY)

    result = send_digest(NOW, dry_run=True)

    assert "PRIMINIMAI" in result["preview"]
    assert "Peržiūrai" in result["preview"]
    assert DigestLog.objects.count() == 0


def test_a_long_note_is_clipped_on_one_line(mailoutbox, settings):
    settings.REMINDER_NOTE_CHARS = 20
    mark(old_ad(), remind_at=TODAY, note="Labai ilga pastaba\nsu eilučių lūžiu ir dar daug žodžių")

    send_digest(NOW)

    line = next(row for row in body_of(mailoutbox).splitlines() if row.startswith("• "))
    assert "„Labai ilga pastaba…“" in line
    assert "\n" not in line


def test_the_note_is_not_part_of_a_digest_without_a_reminder(mailoutbox):
    ad()
    mark(Listing.objects.get(), note="Slapta pastaba")

    send_digest(NOW)

    assert "Slapta pastaba" not in body_of(mailoutbox)


def test_an_inactive_ad_is_flagged_and_an_excluded_one_is_left_out():
    gone = old_ad(title="Parduotas", is_active=False)
    mark(gone, remind_at=TODAY)
    excluded = old_ad(title="Atmestas")
    ExcludedListing.objects.create(listing=excluded)
    mark(excluded, remind_at=TODAY)

    items = reminders.due(NOW)

    assert [i.listing.pk for i in items] == [gone.pk]
    assert "[skelbimas nebegalioja]" in reminders.line(items[0], NOW)


# --- Viewings ----------------------------------------------------------------------------------


def test_viewings_today_and_tomorrow_are_listed_with_the_time(mailoutbox):
    today = old_ad(title="Šiandien žiūrim")
    tomorrow = old_ad(title="Rytoj žiūrim")
    later = old_ad(title="Poryt")
    earlier = old_ad(title="Vakar buvo")
    mark(today, viewing_at=at(TODAY, 14, 30))
    mark(tomorrow, viewing_at=at(TODAY + DAY, 9, 5))
    mark(later, viewing_at=at(TODAY + 2 * DAY, 10))
    mark(earlier, viewing_at=at(TODAY - DAY, 10))

    send_digest(NOW)

    body = body_of(mailoutbox)
    assert "• Apžiūra šiandien 14:30 · Šiandien žiūrim" in body
    assert "• Apžiūra rytoj 09:05 · Rytoj žiūrim" in body
    assert "Poryt" not in body
    assert "Vakar buvo" not in body
    assert body.index("Šiandien žiūrim") < body.index("Rytoj žiūrim")
    assert mailoutbox[0].subject == "NT suvestinė 2026-11-21: 2 priminimai"


def test_a_viewing_later_today_and_one_that_began_this_morning_are_both_today():
    early = old_ad()
    late = old_ad()
    mark(early, viewing_at=at(TODAY, 0, 5))
    mark(late, viewing_at=at(TODAY, 23, 55))

    assert {i.listing.pk for i in reminders.due(NOW)} == {early.pk, late.pk}


def test_viewings_are_shown_in_local_time_whatever_the_stored_zone(mailoutbox):
    mark(old_ad(title="Vėlyvas"), viewing_at=datetime(2026, 11, 21, 21, 30, tzinfo=ZoneInfo("UTC")))

    send_digest(NOW)

    assert "Apžiūra šiandien 23:30 · Vėlyvas" in body_of(mailoutbox)


def test_a_property_with_a_viewing_and_a_reminder_is_one_line(mailoutbox):
    mark(old_ad(title="Abu"), viewing_at=at(TODAY, 12), remind_at=TODAY - DAY)

    send_digest(NOW)

    lines = [row for row in body_of(mailoutbox).splitlines() if row.startswith("• ")]
    assert len(lines) == 1
    assert lines[0].startswith("• Apžiūra šiandien 12:00, priminimas vakar · Abu")


def test_viewings_come_before_reminders():
    reminder = old_ad(title="Priminimas")
    viewing = old_ad(title="Apžiūra")
    mark(reminder, remind_at=TODAY - 5 * DAY)
    mark(viewing, viewing_at=at(TODAY + DAY, 9))

    assert [i.listing.pk for i in reminders.due(NOW)] == [viewing.pk, reminder.pk]


def test_the_days_ahead_come_from_the_setting(settings):
    mark(old_ad(), viewing_at=at(TODAY + 2 * DAY, 10))
    assert reminders.due(NOW) == []
    settings.REMINDER_VIEWING_DAYS_AHEAD = 2
    assert len(reminders.due(NOW)) == 1


# --- One line per property ---------------------------------------------------------------------


def test_a_property_on_two_portals_is_one_line(mailoutbox):
    first = old_ad(title="Namas aruodas", source="aruodas")
    second = old_ad(title="Namas domoplius", source="domoplius")
    cluster = baker.make(ListingCluster, canonical=first)
    cluster.listings.add(first, second)
    mark(first, remind_at=TODAY, note="Abu skelbimai")
    mark(second, remind_at=TODAY, note="Abu skelbimai")

    send_digest(NOW)

    lines = [row for row in body_of(mailoutbox).splitlines() if row.startswith("• ")]
    assert len(lines) == 1
    assert "Namas aruodas" in lines[0]


def test_a_mark_on_the_other_portals_copy_still_gives_the_property_a_line():
    first = old_ad(title="Atstovas", source="aruodas")
    second = old_ad(title="Kopija", source="domoplius")
    cluster = baker.make(ListingCluster, canonical=first)
    cluster.listings.add(first, second)
    mark(second, remind_at=TODAY, note="Pastaba ant kopijos")  # the representative has no mark

    items = reminders.due(NOW)

    assert [i.listing.pk for i in items] == [first.pk]
    assert items[0].note == "Pastaba ant kopijos"


def test_the_latest_written_mark_of_a_property_decides_its_reminder():
    first = old_ad(source="aruodas")
    second = old_ad(source="domoplius")
    cluster = baker.make(ListingCluster, canonical=first)
    cluster.listings.add(first, second)
    mark(first, remind_at=TODAY - 2 * DAY)
    newer = mark(second, remind_at=TODAY + 3 * DAY)  # moved into the future last

    assert newer.updated_at is not None
    assert reminders.due(NOW) == []


def test_a_rejected_property_gets_no_reminder_but_keeps_a_booked_viewing():
    rejected = old_ad(title="Atmestas")
    mark(rejected, remind_at=TODAY, stage=ListingMark.Stage.REJECTED)
    booked = old_ad(title="Atmestas, bet apžiūra liko")
    mark(
        booked,
        remind_at=TODAY,
        viewing_at=at(TODAY + DAY, 10),
        stage=ListingMark.Stage.REJECTED,
    )

    items = reminders.due(NOW)

    assert [i.listing.pk for i in items] == [booked.pk]
    assert items[0].remind_at is None
    assert items[0].viewing_at is not None


# --- An ad that an instant alert already announced ---------------------------------------------


def test_an_announced_ad_stays_in_the_digest_marked_as_announced(mailoutbox):
    search = SavedSearch.objects.create(name="Namai", instant_alert=True)
    announced = ad(title="Jau pranešėm")
    fresh = ad(title="Dar ne")
    InstantAlert.objects.create(saved_search=search, listing=announced, channels=["email"])

    result = send_digest(NOW)

    assert result["channels"]["email"]["new"] == 2
    body = body_of(mailoutbox)
    assert "NAUJAS (jau pranešta iškart) · Jau pranešėm" in body
    assert "NAUJAS · Dar ne" in body
    assert {i.listing_id for i in DigestItem.objects.all()} == {announced.pk, fresh.pk}


def test_an_ad_only_counted_in_a_flood_message_is_not_marked_as_announced(mailoutbox):
    search = SavedSearch.objects.create(name="Namai", instant_alert=True)
    counted = ad(title="Tik suskaičiuotas")
    InstantAlert.objects.create(saved_search=search, listing=counted, channels=[])

    send_digest(NOW)

    body = body_of(mailoutbox)
    assert "NAUJAS · Tik suskaičiuotas" in body
    assert "jau pranešta" not in body


def test_an_announcement_of_another_portals_copy_counts_too(mailoutbox):
    search = SavedSearch.objects.create(name="Namai", instant_alert=True)
    first = ad(title="Aruodas", source="aruodas")
    second = ad(title="Domoplius", source="domoplius")
    cluster = baker.make(ListingCluster, canonical=first)
    cluster.listings.add(first, second)
    InstantAlert.objects.create(saved_search=search, listing=second, channels=["email"])

    send_digest(NOW)

    assert "NAUJAS (jau pranešta iškart) · Aruodas" in body_of(mailoutbox)


def test_a_price_drop_is_not_marked_as_announced(mailoutbox):
    search = SavedSearch.objects.create(name="Namai", instant_alert=True)
    listing = ad(
        seen=NOW - 10 * DAY,
        price=Decimal(90_000),
        previous_price=Decimal(100_000),
        price_changed_at=NOW - HOUR,
    )
    InstantAlert.objects.create(saved_search=search, listing=listing, channels=["email"])

    send_digest(NOW)

    body = body_of(mailoutbox)
    assert "ATPIGO · " in body
    assert "jau pranešta" not in body


def test_build_digest_carries_the_flag_on_the_entry():
    search = SavedSearch.objects.create(name="Namai", instant_alert=True)
    listing = ad()
    InstantAlert.objects.create(saved_search=search, listing=listing, channels=["email"])

    [entry] = build_digest(NOW).channels["email"].entries

    assert entry.announced is True
