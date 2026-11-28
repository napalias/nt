"""Instant alerts (apps/search/alerts.py): which new ads are announced, what the message says,
and the delivery rules (a row only for a delivered message, never twice, never raising).

Telegram is a mocked `requests.post` and e-mail Django's test backend: nothing here reaches a
network."""

from __future__ import annotations

import itertools
from contextlib import contextmanager
from datetime import datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
import requests
from django.contrib.gis.geos import Point
from django.db import connection
from model_bakery import baker

from apps.classifier.models import ListingCluster
from apps.listings import channels
from apps.listings.models import ExcludedListing, Listing
from apps.personal.models import DislikedLocation, ListingMark, UserSettings
from apps.search import alerts, tasks
from apps.search.models import InstantAlert, SavedSearch
from config.celery import app as celery_app

pytestmark = pytest.mark.django_db

VILNIUS = ZoneInfo("Europe/Vilnius")
NOW = datetime(2026, 11, 21, 12, 0, tzinfo=VILNIUS)
MINUTE = timedelta(minutes=1)
HOUR = timedelta(hours=1)
LNG, LAT = 21.2420, 55.8835  # Kretinga
METRES_PER_DEGREE_LAT = 111_340
_counter = itertools.count(1)


def north(metres: float) -> Point:
    return Point(LNG, LAT + metres / METRES_PER_DEGREE_LAT, srid=4326)


def ad(*, seen: datetime = NOW - 10 * MINUTE, **fields) -> Listing:
    """An active house for sale in Kretinga, first seen at `seen` (ten minutes before NOW)."""
    number = next(_counter)
    fields.setdefault("location", north(0))
    fields.setdefault("property_type", Listing.PropertyType.HOUSE)
    fields.setdefault("listing_type", Listing.ListingType.SALE)
    fields.setdefault("title", f"Namas Nr{number:04d}")
    fields.setdefault("source_url", f"https://www.aruodas.lt/skelbimai/{number}")
    fields.setdefault("is_active", True)
    listing = baker.make(Listing, **fields)
    # first_seen_at is auto_now_add: the only way to set it is an update.
    Listing.objects.filter(pk=listing.pk).update(first_seen_at=seen)
    listing.refresh_from_db()
    return listing


def alert_filter(**fields) -> SavedSearch:
    fields.setdefault("name", "Namai")
    fields.setdefault("instant_alert", True)
    return SavedSearch.objects.create(**fields)


def announced(search: SavedSearch | None = None) -> set[int]:
    rows = InstantAlert.objects.all()
    if search is not None:
        rows = rows.filter(saved_search=search)
    return set(rows.values_list("listing_id", flat=True))


class FakePost:
    def __init__(self):
        self.calls: list[dict] = []
        self.answers: list[object] = []

    def __call__(self, url, **kwargs):
        self.calls.append({"url": url, **kwargs})
        answer = self.answers.pop(0) if self.answers else Ok()
        if isinstance(answer, Exception):
            raise answer
        return answer

    @property
    def texts(self) -> list[str]:
        return [call["json"]["text"] for call in self.calls]


class Ok:
    status_code = 200

    def __init__(self, status: int = 200, body: dict | None = None):
        self.status_code = status
        self._body = {"ok": True} if body is None else body

    def json(self):
        return self._body


@pytest.fixture(autouse=True)
def isolate(settings, monkeypatch):
    """No channel is on unless a test turns it on; any real network call fails loudly."""
    settings.NOTIFY_EMAIL = ""
    settings.TELEGRAM_BOT_TOKEN = ""
    settings.TELEGRAM_CHAT_ID = ""
    settings.DIGEST_CHANNELS = []
    settings.EMAIL_HOST_PASSWORD = ""
    settings.INSTANT_ALERT_WINDOW_HOURS = 6
    settings.INSTANT_ALERT_MAX_ADS = 5
    settings.INSTANT_ALERT_FLOOD_AFTER = 15
    settings.APP_BASE_URL = "http://localhost:5173"

    def no_network(*args, **kwargs):
        raise AssertionError("a test reached the network")

    monkeypatch.setattr(channels.requests, "post", no_network)


@pytest.fixture
def email_only(settings):
    settings.NOTIFY_EMAIL = "me@example.test"


@pytest.fixture
def post(monkeypatch) -> FakePost:
    fake = FakePost()
    monkeypatch.setattr(channels.requests, "post", fake)
    return fake


@pytest.fixture
def telegram(settings, post):
    settings.TELEGRAM_BOT_TOKEN = "123456:ABC-secret-token-value"
    settings.TELEGRAM_CHAT_ID = "424242"
    return post


# --- Which ads are announced -------------------------------------------------------------------


def test_a_new_matching_ad_is_announced_and_recorded(email_only, mailoutbox):
    search = alert_filter(name="Pigūs", max_price=Decimal(100_000))
    cheap = ad(price=Decimal(90_000), title="Namas prie miško", city="Kretinga")

    result = alerts.run_instant_alerts(NOW)

    assert result["status"] == "sent"
    assert result["announced"] == 1
    assert announced(search) == {cheap.pk}
    row = InstantAlert.objects.get()
    assert row.channels == ["email"]
    assert row.sent_at == NOW
    assert len(mailoutbox) == 1
    assert "Namas prie miško" in mailoutbox[0].body


def test_an_ad_that_does_not_match_the_filter_stays_out(email_only):
    search = alert_filter(max_price=Decimal(100_000), property_types=["house"])
    ad(price=Decimal(500_000))  # too dear
    ad(price=None)  # a price bound drops an unknown price
    ad(price=Decimal(50_000), property_type=Listing.PropertyType.PLOT)
    wanted = ad(price=Decimal(50_000))

    alerts.run_instant_alerts(NOW)

    assert announced(search) == {wanted.pk}


def test_inactive_and_excluded_ads_stay_out(email_only):
    search = alert_filter()
    ad(is_active=False)
    excluded = ad()
    ExcludedListing.objects.create(listing=excluded)
    wanted = ad()

    alerts.run_instant_alerts(NOW)

    assert announced(search) == {wanted.pk}


def test_only_filters_with_the_alert_on_are_used(email_only):
    on = alert_filter(name="Įjungtas")
    alert_filter(name="Išjungtas", instant_alert=False)
    alert_filter(name="Neaktyvus", is_active=False)
    listing = ad()

    result = alerts.run_instant_alerts(NOW)

    assert set(result["filters"]) == {on.pk}
    assert announced() == {listing.pk}
    assert InstantAlert.objects.get().saved_search_id == on.pk


def test_a_disliked_area_hides_the_ad_when_the_filter_hides_them(email_only):
    DislikedLocation.objects.create(location=north(5000), radius_m=500)
    hiding = alert_filter(name="Slepia", hide_disliked=True)
    showing = alert_filter(name="Rodo", hide_disliked=False)
    inside = ad(location=north(5000))
    outside = ad(location=north(0))

    alerts.run_instant_alerts(NOW)

    assert announced(hiding) == {outside.pk}
    assert announced(showing) == {inside.pk, outside.pk}


def set_aside(listing: Listing, how: str) -> None:
    """Mark a listing the way the owner does: "Slėpti" (`hidden`) or the stage "Atmesta"."""
    if how == "hidden":
        ListingMark.objects.create(listing=listing, hidden_at=NOW - MINUTE)
    else:
        ListingMark.objects.create(listing=listing, stage=ListingMark.Stage.REJECTED)


def home(limit_m: int | None) -> None:
    """The owner's settings: a home point in Kretinga and a distance limit (or none)."""
    row = UserSettings.load()
    row.home_location = north(0)
    row.max_home_distance_m = limit_m
    row.save()


@pytest.mark.parametrize("how", ["hidden", "rejected"])
def test_a_property_the_owner_set_aside_is_not_announced(email_only, mailoutbox, how):
    search = alert_filter()
    gone = ad()
    set_aside(gone, how)
    kept = ad()

    alerts.run_instant_alerts(NOW)

    assert announced(search) == {kept.pk}
    assert gone.title not in mailoutbox[0].body
    assert not InstantAlert.objects.filter(listing=gone).exists()


@pytest.mark.parametrize("how", ["hidden", "rejected"])
def test_a_mark_on_another_portals_copy_sets_the_property_aside(email_only, mailoutbox, how):
    alert_filter()
    shown = ad(source="aruodas")
    twin = ad(source="domoplius")
    group = baker.make(ListingCluster, canonical=shown)
    group.listings.add(shown, twin)
    set_aside(twin, how)

    result = alerts.run_instant_alerts(NOW)

    assert result["status"] == "nothing"
    assert InstantAlert.objects.count() == 0
    assert mailoutbox == []


def test_an_ad_beyond_the_distance_limit_is_not_announced(email_only, mailoutbox):
    home(15_000)
    search = alert_filter()
    near = ad(location=north(2_000))
    far = ad(location=north(40_000))

    alerts.run_instant_alerts(NOW)

    assert announced(search) == {near.pk}
    assert not InstantAlert.objects.filter(listing=far).exists()
    assert far.title not in mailoutbox[0].body


def test_without_a_home_point_the_distance_limit_is_ignored(email_only):
    row = UserSettings.load()
    row.home_location = None
    row.max_home_distance_m = 15_000
    row.save()
    search = alert_filter()
    far = ad(location=north(40_000))

    alerts.run_instant_alerts(NOW)

    assert announced(search) == {far.pk}


def test_without_a_limit_distance_does_not_matter(email_only):
    home(None)
    search = alert_filter()
    far = ad(location=north(40_000))

    alerts.run_instant_alerts(NOW)

    assert announced(search) == {far.pk}


def test_the_window_decides_what_is_new_enough(email_only, settings):
    settings.INSTANT_ALERT_WINDOW_HOURS = 6
    search = alert_filter()
    ad(seen=NOW - 6 * HOUR - MINUTE)  # just outside
    inside = ad(seen=NOW - 5 * HOUR - 59 * MINUTE)
    ad(seen=NOW - 3 * 24 * HOUR)  # a backlog ad that was there before the alert was switched on

    alerts.run_instant_alerts(NOW)

    assert announced(search) == {inside.pk}


def test_switching_an_alert_on_does_not_announce_old_ads(email_only):
    old = [ad(seen=NOW - 2 * 24 * HOUR) for _ in range(20)]
    search = alert_filter()

    result = alerts.run_instant_alerts(NOW)

    assert result["status"] == "nothing"
    assert announced(search) == set()
    assert InstantAlert.objects.count() == 0
    assert len(old) == 20


def test_the_score_threshold(email_only):
    search = alert_filter(alert_min_score=2.0)
    ad(keyword_score=1.5)
    at = ad(keyword_score=2.0)
    above = ad(keyword_score=4)

    alerts.run_instant_alerts(NOW)

    assert announced(search) == {at.pk, above.pk}


def test_no_threshold_means_every_score_and_a_negative_threshold_is_valid(email_only):
    plain = alert_filter(name="Be ribos")
    strict = alert_filter(name="Su riba", alert_min_score=-1.0)
    bad = ad(keyword_score=-3)
    fine = ad(keyword_score=-0.5)

    alerts.run_instant_alerts(NOW)

    assert announced(plain) == {bad.pk, fine.pk}
    assert announced(strict) == {fine.pk}


def test_a_property_on_two_portals_is_announced_once(email_only, mailoutbox):
    search = alert_filter()
    first = ad(source="aruodas", price=Decimal(90_000))
    second = ad(
        source="domoplius",
        source_url="https://domoplius.lt/skelbimai/9.html",
        price=Decimal(90_000),
    )
    cluster = baker.make(ListingCluster, canonical=first)
    cluster.listings.add(first, second)

    alerts.run_instant_alerts(NOW)

    assert len(announced(search)) == 1
    assert len(mailoutbox) == 1
    body = mailoutbox[0].body
    assert body.count("https://www.aruodas.lt/") == 1
    assert "domoplius" in body  # the other portal's link rides along with the one entry


def test_a_second_portal_joining_later_is_not_announced_again(email_only, mailoutbox):
    search = alert_filter()
    first = ad(source="aruodas")
    alerts.run_instant_alerts(NOW)
    assert announced(search) == {first.pk}

    second = ad(source="domoplius", seen=NOW + 4 * MINUTE)
    cluster = baker.make(ListingCluster, canonical=first)
    cluster.listings.add(first, second)
    result = alerts.run_instant_alerts(NOW + 5 * MINUTE)

    assert result["status"] == "nothing"
    assert announced(search) == {first.pk}
    assert len(mailoutbox) == 1


def test_a_re_post_that_represents_an_old_property_is_not_announced(email_only, mailoutbox):
    """The new copy is the canonical one (more photos) of a property first seen two days ago:
    old news, by the same rule as the list's "Naujas"."""
    search = alert_filter()
    known = ad(source="domoplius", seen=NOW - 48 * HOUR)
    repost = ad(source="skelbiu", source_url="https://www.skelbiu.lt/skelbimai/1.html")
    cluster = baker.make(ListingCluster, canonical=repost)
    cluster.listings.add(known, repost)

    result = alerts.run_instant_alerts(NOW)

    assert result["status"] == "nothing"
    assert announced(search) == set()
    assert mailoutbox == []


def test_two_filters_each_announce_the_same_ad_once(email_only, mailoutbox):
    first = alert_filter(name="Pirma")
    second = alert_filter(name="Antra")
    listing = ad()

    alerts.run_instant_alerts(NOW)

    assert announced(first) == announced(second) == {listing.pk}
    assert len(mailoutbox) == 2
    assert sorted(m.subject for m in mailoutbox) == [
        "NT: naujas skelbimas pagal „Antra“",
        "NT: naujas skelbimas pagal „Pirma“",
    ]


# --- The message -------------------------------------------------------------------------------


def test_the_message_names_the_ad_with_both_links(email_only, mailoutbox, settings):
    settings.APP_BASE_URL = "http://nt.local:5173/"
    search = alert_filter(name="Sklypai prie jūros")
    listing = ad(
        title="Sodyba su dideliu sklypu",
        price=Decimal("120000"),
        area_sqm=Decimal("95"),
        plot_area_ares=Decimal("12.5"),
        city="Kretinga",
        source="aruodas",
        source_url="https://www.aruodas.lt/skelbimai/777",
    )

    alerts.run_instant_alerts(NOW)

    message = mailoutbox[0]
    assert message.subject == "NT: naujas skelbimas pagal „Sklypai prie jūros“"
    body = message.body.replace("\xa0", " ")
    assert "Sodyba su dideliu sklypu" in body
    assert "120 000 €" in body
    assert "95 m²" in body
    assert "sklypas 12,5 a" in body
    assert "Kretinga" in body
    assert f"Programėlėje: http://nt.local:5173/listings/{listing.pk}" in body
    assert "aruodas.lt: https://www.aruodas.lt/skelbimai/777" in body
    assert f'<a href="http://nt.local:5173/listings/{listing.pk}">' in message.alternatives[0][0]
    assert announced(search) == {listing.pk}


def test_the_subject_counts_the_ads(email_only, mailoutbox):
    alert_filter(name="Namai")
    for _ in range(3):
        ad()

    alerts.run_instant_alerts(NOW)

    assert mailoutbox[0].subject == "NT: 3 nauji skelbimai pagal „Namai“"


def test_the_best_scored_ads_come_first(email_only, mailoutbox):
    alert_filter()
    low = ad(keyword_score=0, title="Zzz žemas")
    high = ad(keyword_score=5, title="Aaa aukštas")

    alerts.run_instant_alerts(NOW)

    body = mailoutbox[0].body
    assert body.index(high.title) < body.index(low.title)


def test_the_cap_limits_one_message_and_the_rest_follow_on_the_next_pass(
    email_only, mailoutbox, settings
):
    settings.INSTANT_ALERT_MAX_ADS = 3
    search = alert_filter()
    listings = [ad(keyword_score=10 - n) for n in range(5)]

    first = alerts.run_instant_alerts(NOW)

    assert first["filters"][search.pk]["listed"] == 3
    assert first["filters"][search.pk]["more"] == 2
    assert announced(search) == {listings[0].pk, listings[1].pk, listings[2].pk}
    assert "ir dar 2 skelbimai" in mailoutbox[0].body
    assert f"http://localhost:5173/listings?saved={search.pk}" in mailoutbox[0].body

    second = alerts.run_instant_alerts(NOW + 5 * MINUTE)

    assert second["filters"][search.pk]["listed"] == 2
    assert second["filters"][search.pk]["more"] == 0
    assert announced(search) == {listing.pk for listing in listings}
    assert len(mailoutbox) == 2
    assert "ir dar" not in mailoutbox[1].body


def test_a_flood_is_one_message_and_nothing_follows(email_only, mailoutbox, settings):
    settings.INSTANT_ALERT_MAX_ADS = 3
    settings.INSTANT_ALERT_FLOOD_AFTER = 6
    search = alert_filter()
    listings = [ad(keyword_score=20 - n) for n in range(8)]

    first = alerts.run_instant_alerts(NOW)

    result = first["filters"][search.pk]
    assert (result["listed"], result["more"], result["flood"]) == (3, 5, True)
    assert announced(search) == {listing.pk for listing in listings}
    assert "ir dar 5 skelbimai. Jų per daug atskiriems pranešimams" in mailoutbox[0].body
    assert f"http://localhost:5173/listings?saved={search.pk}" in mailoutbox[0].body
    listed = InstantAlert.objects.exclude(channels=[]).values_list("listing_id", flat=True)
    assert set(listed) == {listings[0].pk, listings[1].pk, listings[2].pk}

    second = alerts.run_instant_alerts(NOW + 5 * MINUTE)

    assert second["filters"][search.pk]["status"] == "empty"
    assert len(mailoutbox) == 1


def test_at_the_flood_limit_the_rest_still_follow(email_only, mailoutbox, settings):
    settings.INSTANT_ALERT_MAX_ADS = 3
    settings.INSTANT_ALERT_FLOOD_AFTER = 6
    search = alert_filter()
    listings = [ad(keyword_score=20 - n) for n in range(6)]

    first = alerts.run_instant_alerts(NOW)

    assert first["filters"][search.pk]["flood"] is False
    assert len(announced(search)) == 3
    alerts.run_instant_alerts(NOW + 5 * MINUTE)
    assert announced(search) == {listing.pk for listing in listings}
    assert len(mailoutbox) == 2


def test_a_failed_flood_message_records_nothing(telegram, settings):
    settings.INSTANT_ALERT_MAX_ADS = 2
    settings.INSTANT_ALERT_FLOOD_AFTER = 3
    search = alert_filter()
    for n in range(5):
        ad(keyword_score=n)
    telegram.answers = [Ok(500, {"ok": False, "description": "down"})]

    result = alerts.run_instant_alerts(NOW)

    assert result["filters"][search.pk]["status"] == "failed"
    assert announced(search) == set()


def test_telegram_gets_the_text_with_the_app_link(telegram):
    alert_filter()
    listing = ad(title="Namas & sodas")

    alerts.run_instant_alerts(NOW)

    [text] = telegram.texts
    assert "Namas &amp; sodas" in text
    assert f"http://localhost:5173/listings/{listing.pk}" in text
    assert InstantAlert.objects.get().channels == ["telegram"]


# --- Delivery rules ----------------------------------------------------------------------------


def test_a_failed_send_writes_nothing_and_is_retried_next_pass(telegram):
    search = alert_filter()
    listing = ad()
    telegram.answers = [Ok(status=500, body={"ok": False, "description": "Bad Gateway"})]

    failed = alerts.run_instant_alerts(NOW)

    assert failed["status"] == "failed"
    assert failed["filters"][search.pk]["status"] == "failed"
    assert "Bad Gateway" in failed["filters"][search.pk]["error"]
    assert announced() == set()

    retried = alerts.run_instant_alerts(NOW + 5 * MINUTE)

    assert retried["status"] == "sent"
    assert announced(search) == {listing.pk}
    assert len(telegram.calls) == 2


def test_a_network_error_is_a_failure_not_an_exception(telegram):
    alert_filter()
    ad()
    telegram.answers = [requests.ConnectionError("no route")]

    result = alerts.run_instant_alerts(NOW)

    assert result["status"] == "failed"
    assert announced() == set()


def bulky_ad(number: int, **fields) -> Listing:
    """An ad whose keyword line is long (~1 400 characters), so five make several parts."""
    hits = [f"raktažodis-{number}-{k:02d} " + "ž" * 40 for k in range(25)]
    return ad(
        title=f"Skelbimas-{number:03d}", keyword_hits=hits, keyword_score=50 - number, **fields
    )


def titles_in(texts: list[str]) -> set[str]:
    return {word for text in texts for word in text.split() if word.startswith("Skelbimas-")}


def test_an_alert_that_arrives_in_part_records_only_the_ads_that_arrived(telegram):
    search = alert_filter()
    listings = [bulky_ad(n) for n in range(5)]
    telegram.answers = [Ok(), Ok(500, {"ok": False, "description": "Internal"})]

    result = alerts.run_instant_alerts(NOW)

    arrived = titles_in(telegram.texts[:1])
    recorded = {Listing.objects.get(pk=pk).title for pk in announced(search)}
    assert 0 < len(recorded) < len(listings)
    assert recorded == arrived
    outcome = result["filters"][search.pk]
    assert outcome["status"] == "partial" and "Internal" in outcome["error"]
    assert outcome["listed"] == len(recorded)
    assert result["status"] == "partial"


def test_the_next_pass_sends_only_the_rest_of_a_partial_alert(telegram):
    search = alert_filter()
    listings = [bulky_ad(n) for n in range(5)]
    telegram.answers = [Ok(), Ok(500, {"ok": False})]
    alerts.run_instant_alerts(NOW)
    first_try = list(telegram.texts)

    again = alerts.run_instant_alerts(NOW + 5 * MINUTE)

    assert again["filters"][search.pk]["status"] == "sent"
    assert titles_in(telegram.texts[len(first_try) :]).isdisjoint(titles_in(first_try[:1]))
    assert announced(search) == {listing.pk for listing in listings}


def test_with_two_channels_each_row_names_the_channels_that_carried_it(
    settings, telegram, mailoutbox
):
    settings.NOTIFY_EMAIL = "me@example.test"
    search = alert_filter()
    for n in range(5):
        bulky_ad(n)
    telegram.answers = [Ok(), Ok(500, {"ok": False})]

    result = alerts.run_instant_alerts(NOW)

    in_telegram = titles_in(telegram.texts[:1])
    rows = InstantAlert.objects.filter(saved_search=search).select_related("listing")
    assert len(rows) == 5  # e-mail carried all of them
    for row in rows:
        expected = ["email", "telegram"] if row.listing.title in in_telegram else ["email"]
        assert row.channels == expected
    assert result["filters"][search.pk]["status"] == "sent"


def test_a_flood_that_arrives_in_part_does_not_record_the_unlisted_rest(telegram, settings):
    """The flood's "... ir dar N" line was in the part that failed: the owner was never told
    about the rest, so they are not recorded as counted."""
    settings.INSTANT_ALERT_FLOOD_AFTER = 6
    search = alert_filter()
    listings = [bulky_ad(n) for n in range(9)]
    telegram.answers = [Ok(), Ok(500, {"ok": False})]

    result = alerts.run_instant_alerts(NOW)

    assert result["filters"][search.pk]["flood"] is True
    assert 0 < len(announced(search)) < 5
    assert announced(search) <= {listing.pk for listing in listings[:5]}
    assert not InstantAlert.objects.filter(channels=[]).exists()


def test_one_channel_answering_is_enough_to_record(settings, telegram, mailoutbox):
    settings.NOTIFY_EMAIL = "me@example.test"
    telegram.answers = [requests.ConnectionError("down")]
    alert_filter()
    listing = ad()

    result = alerts.run_instant_alerts(NOW)

    assert result["status"] == "sent"
    row = InstantAlert.objects.get(listing=listing)
    assert row.channels == ["email"]
    assert len(mailoutbox) == 1


def test_the_token_never_reaches_the_result(telegram, settings):
    alert_filter()
    ad()
    telegram.answers = [
        requests.ConnectionError(f"https://api.telegram.org/bot{settings.TELEGRAM_BOT_TOKEN}/x")
    ]

    result = alerts.run_instant_alerts(NOW)

    assert settings.TELEGRAM_BOT_TOKEN not in str(result)


def test_with_no_channel_nothing_is_sent_or_recorded_and_the_result_says_so():
    alert_filter()
    ad()

    result = alerts.run_instant_alerts(NOW)

    assert result["status"] == "no_channels"
    assert "no notification channel" in result["detail"]
    assert "NOTIFY_EMAIL" in result["detail"]
    assert result["announced"] == 0
    assert announced() == set()


def test_with_no_alert_filter_it_does_nothing(email_only, mailoutbox):
    alert_filter(instant_alert=False)
    ad()

    result = alerts.run_instant_alerts(NOW)

    assert result["status"] == "no_filters"
    assert mailoutbox == []


def test_running_twice_sends_once(email_only, mailoutbox):
    search = alert_filter()
    listing = ad()

    first = alerts.run_instant_alerts(NOW)
    second = alerts.run_instant_alerts(NOW)

    assert first["status"] == "sent"
    assert second["status"] == "nothing"
    assert len(mailoutbox) == 1
    assert announced(search) == {listing.pk}


def test_a_run_that_finds_the_lock_taken_sends_nothing(email_only, mailoutbox, monkeypatch):
    alert_filter()
    ad()

    @contextmanager
    def taken():
        yield False

    monkeypatch.setattr(alerts, "_lock", taken)

    result = alerts.run_instant_alerts(NOW)

    assert result["status"] == "busy"
    assert mailoutbox == []
    assert announced() == set()


def _try_lock_elsewhere() -> bool:
    """Ask for the alert lock from a second database session."""
    other = connection.copy()
    try:
        with other.cursor() as cursor:
            cursor.execute("SELECT pg_try_advisory_lock(%s)", [alerts._LOCK_KEY])
            return bool(cursor.fetchone()[0])
    finally:
        other.close()


def test_the_lock_is_exclusive_between_database_sessions():
    with alerts._lock() as first:
        assert first is True
        assert _try_lock_elsewhere() is False
    assert _try_lock_elsewhere() is True  # released when the first run ended


def test_a_pair_already_recorded_by_another_run_is_not_sent_again(email_only, mailoutbox):
    search = alert_filter()
    listing = ad()
    InstantAlert.objects.create(saved_search=search, listing=listing, channels=["email"])

    result = alerts.run_instant_alerts(NOW)

    assert result["status"] == "nothing"
    assert mailoutbox == []
    assert InstantAlert.objects.count() == 1


def test_a_record_race_does_not_raise(email_only, monkeypatch):
    """Two runs that both selected an ad: the second one's insert meets the unique pair and
    is ignored instead of failing."""
    search = alert_filter()
    listing = ad()
    real = alerts._select

    def select_then_lose_the_race(*args, **kwargs):
        chosen = real(*args, **kwargs)
        InstantAlert.objects.create(saved_search=search, listing=listing, channels=["email"])
        return chosen

    monkeypatch.setattr(alerts, "_select", select_then_lose_the_race)

    result = alerts.run_instant_alerts(NOW)

    assert result["status"] in {"sent", "nothing"}
    assert InstantAlert.objects.count() == 1


def test_a_crash_in_one_filter_does_not_stop_the_others(email_only, monkeypatch, mailoutbox):
    broken = alert_filter(name="Sugedęs")
    fine = alert_filter(name="Geras")
    listing = ad()
    real = alerts._select

    def select(search, *args, **kwargs):
        if search.pk == broken.pk:
            raise RuntimeError("boom")
        return real(search, *args, **kwargs)

    monkeypatch.setattr(alerts, "_select", select)

    result = alerts.run_instant_alerts(NOW)

    assert result["filters"][broken.pk]["status"] == "failed"
    assert result["filters"][fine.pk]["status"] == "sent"
    assert announced(fine) == {listing.pk}
    assert result["status"] == "partial"


def test_the_sender_raising_is_caught(email_only, monkeypatch):
    alert_filter()
    ad()

    def explode(*args, **kwargs):
        raise RuntimeError("the channel module broke")

    monkeypatch.setattr(channels, "deliver", explode)

    result = alerts.run_instant_alerts(NOW)

    assert result["status"] == "failed"
    assert announced() == set()


# --- Wiring ------------------------------------------------------------------------------------


def test_the_task_returns_the_result_and_never_raises(email_only, monkeypatch, mailoutbox):
    alert_filter()
    ad()

    assert tasks.send_instant_alerts()["status"] in {"sent", "nothing"}

    def crash(*args, **kwargs):
        raise RuntimeError("everything is on fire")

    monkeypatch.setattr(alerts, "run_instant_alerts", crash)

    result = tasks.send_instant_alerts()
    assert result["status"] == "error"
    assert "everything is on fire" in result["detail"]


def test_it_is_on_the_beat_schedule_every_few_minutes():
    entry = celery_app.conf.beat_schedule["send-instant-alerts"]

    assert entry["task"] == "apps.search.tasks.send_instant_alerts"
    assert entry["schedule"] == timedelta(minutes=5)  # INSTANT_ALERT_EVERY_MINUTES default
