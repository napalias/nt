"""The daily digest (apps/search/digest.py) against real PostGIS rows: what goes in, never
twice, once a day, a failing channel, the wording. E-mail uses Django's test mail backend and
Telegram a mocked `requests.post`: nothing here reaches a network."""

from __future__ import annotations

import itertools
import logging
import smtplib
from contextlib import contextmanager
from datetime import datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
import requests
from django.contrib.gis.geos import Point
from django.core.mail import EmailMultiAlternatives
from model_bakery import baker

from apps.classifier.models import ListingCluster
from apps.listings import channels
from apps.listings.models import ExcludedListing, Listing
from apps.personal.models import DislikedLocation, ListingMark, UserSettings
from apps.search import digest
from apps.search.digest import send_digest, summary_line
from apps.search.models import DigestItem, DigestLog, InstantAlert, SavedSearch

pytestmark = pytest.mark.django_db

VILNIUS = ZoneInfo("Europe/Vilnius")
NOW = datetime(2026, 11, 21, 8, 30, tzinfo=VILNIUS)
HOUR = timedelta(hours=1)
DAY = timedelta(days=1)
TOKEN = "123456:ABC-secret-token-value"

LNG, LAT = 21.2420, 55.8835  # Kretinga
METRES_PER_DEGREE_LAT = 111_340
_counter = itertools.count(1)


def north(metres: float) -> Point:
    return Point(LNG, LAT + metres / METRES_PER_DEGREE_LAT, srid=4326)


def ad(*, seen: datetime = NOW - 2 * HOUR, **fields) -> Listing:
    """An active house for sale in Kretinga, first seen at `seen` (two hours before NOW)."""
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


def dropped(price: int, was: int, *, when: datetime = NOW - HOUR, **fields) -> Listing:
    """An old ad whose price was cut from `was` to `price` at `when`."""
    fields.setdefault("seen", NOW - 10 * DAY)
    return ad(price=Decimal(price), previous_price=Decimal(was), price_changed_at=when, **fields)


def favourite(listing: Listing, **fields) -> ListingMark:
    return ListingMark.objects.create(listing=listing, is_favourite=True, **fields)


def digest_filter(**fields) -> SavedSearch:
    fields.setdefault("name", "Paieška")
    return SavedSearch.objects.create(**fields)


def sent_ids(channel: str = "email", reason: str | None = None) -> set[int]:
    items = DigestItem.objects.filter(channel=channel)
    if reason:
        items = items.filter(reason=reason)
    return set(items.values_list("listing_id", flat=True))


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
def isolate(settings, monkeypatch, notify_recipient):
    """No channel is on unless a test turns it on; any real network call fails loudly."""
    settings.NOTIFY_EMAIL = ""
    settings.TELEGRAM_BOT_TOKEN = ""
    settings.TELEGRAM_CHAT_ID = ""
    settings.DIGEST_CHANNELS = []
    settings.EMAIL_HOST_PASSWORD = ""
    settings.DIGEST_MAX_ADS = 30
    settings.DIGEST_FIRST_RUN_HOURS = 24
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
def both(settings, email_only, post):
    settings.TELEGRAM_BOT_TOKEN = TOKEN
    settings.TELEGRAM_CHAT_ID = "424242"
    return post


# --- What goes in: new ads ---------------------------------------------------------------------


def test_without_filters_every_new_active_ad_goes_out(email_only):
    fresh = ad()
    ad(seen=NOW - 3 * DAY)  # seen before the look-back
    ad(is_active=False)
    excluded = ad()
    ExcludedListing.objects.create(listing=excluded)
    ad(seen=NOW - 30 * HOUR)  # outside the 24 h look-back of a first run
    inside = ad(seen=NOW - 23 * HOUR)

    result = send_digest(NOW)

    assert result["status"] == "sent"
    assert sent_ids() == {fresh.pk, inside.pk}


def test_without_filters_an_ad_in_a_disliked_area_stays_out(email_only):
    ad(location=north(5000))
    DislikedLocation.objects.create(location=north(5000), radius_m=500)
    kept = ad(location=north(0))

    send_digest(NOW)

    assert sent_ids() == {kept.pk}


def test_with_filters_only_matching_ads_go_out(email_only, mailoutbox):
    digest_filter(name="Pigūs", max_price=Decimal(100_000))
    cheap = ad(price=Decimal(90_000))
    ad(price=Decimal(500_000))
    ad(price=None)  # a price bound drops an unknown price

    send_digest(NOW)

    assert sent_ids() == {cheap.pk}
    item = DigestItem.objects.get()
    assert item.reason == "new" and item.price == Decimal(90_000)
    assert item.saved_search.name == "Pigūs"
    assert "Paieška: Pigūs" in mailoutbox[0].body


def test_an_ad_matching_two_filters_is_one_entry_naming_both(email_only, mailoutbox):
    digest_filter(name="Pirma", max_price=Decimal(100_000))
    digest_filter(name="Antra", property_types=["house"])
    ad(price=Decimal(90_000))

    send_digest(NOW)

    assert DigestItem.objects.count() == 1
    assert "Paieška: Pirma, Antra" in mailoutbox[0].body


def test_filters_that_are_off_or_not_for_the_digest_are_ignored(email_only):
    digest_filter(name="Ne suvestinei", max_price=Decimal(1), include_in_digest=False)
    digest_filter(name="Išjungta", max_price=Decimal(1), is_active=False)
    expensive = ad(price=Decimal(900_000))

    send_digest(NOW)

    # No digest filter at all: every new ad is wanted.
    assert sent_ids() == {expensive.pk}


def test_a_filter_hides_disliked_areas_unless_it_says_not_to(email_only):
    DislikedLocation.objects.create(location=north(5000), radius_m=500)
    digest_filter(name="Slepia", hide_disliked=True)
    ad(location=north(5000))
    send_digest(NOW)
    assert sent_ids() == set()

    SavedSearch.objects.update(hide_disliked=False)
    shown = ad(location=north(5000), seen=NOW + HOUR)
    send_digest(NOW + 2 * HOUR, force=True)
    assert shown.pk in sent_ids()


def test_a_cluster_is_one_entry_with_every_source_link(email_only, mailoutbox):
    first = ad(source="aruodas", source_url="https://www.aruodas.lt/skelbimai/55")
    second = ad(source="domoplius", source_url="https://domoplius.lt/skelbimai/77.html")
    cluster = baker.make(ListingCluster, canonical=first)
    cluster.listings.add(first, second)

    send_digest(NOW)

    assert sent_ids() == {first.pk}
    body = mailoutbox[0].body
    assert "aruodas.lt: https://www.aruodas.lt/skelbimai/55" in body
    assert "domoplius.lt: https://domoplius.lt/skelbimai/77.html" in body
    assert "1 naujas" in mailoutbox[0].subject


def test_a_second_source_of_a_known_property_is_not_news(email_only):
    known = ad(seen=NOW - 3 * DAY)
    newcomer = ad()
    cluster = baker.make(ListingCluster, canonical=known)
    cluster.listings.add(known, newcomer)

    assert send_digest(NOW)["status"] == "empty"


def test_a_re_post_that_represents_an_old_property_is_not_news(email_only):
    """The re-post has more photos, so it is the canonical one and stands for the property;
    the property was still first seen 60 days ago (the list's rule, `property_first_seen`)."""
    known = ad(source="domoplius", seen=NOW - 60 * DAY)
    repost = ad(source="skelbiu")
    cluster = baker.make(ListingCluster, canonical=repost)
    cluster.listings.add(known, repost)

    assert send_digest(NOW)["status"] == "empty"
    assert DigestItem.objects.count() == 0


# --- What goes in: price drops -----------------------------------------------------------------


def test_price_drops_need_a_filter_match_or_a_favourite(email_only, mailoutbox):
    digest_filter(name="Pigūs", max_price=Decimal(100_000))
    matching = dropped(90_000, 100_000)
    dropped(450_000, 500_000)  # no match, not a favourite
    loved = dropped(450_000, 500_000)
    favourite(loved)

    send_digest(NOW)

    assert sent_ids(reason="price_drop") == {matching.pk, loved.pk}
    body = mailoutbox[0].body
    assert "2 atpigę" in mailoutbox[0].subject
    assert f"(buvo 100{digest.NBSP}000{digest.NBSP}€)" in body


def test_without_filters_only_favourites_price_drops_go_out(email_only):
    dropped(90_000, 100_000)
    loved = dropped(90_000, 100_000)
    favourite(loved)

    send_digest(NOW)

    assert sent_ids() == {loved.pk}


def test_a_favourite_in_a_disliked_area_stays_out(email_only):
    DislikedLocation.objects.create(location=north(5000), radius_m=500)
    favourite(dropped(90_000, 100_000, location=north(5000)))

    assert send_digest(NOW)["status"] == "empty"


def test_old_cuts_rises_and_inactive_ads_are_not_price_drops(email_only):
    favourite(dropped(90_000, 100_000, when=NOW - 3 * DAY))  # before the look-back
    favourite(dropped(110_000, 100_000))  # a rise
    favourite(dropped(90_000, 100_000, is_active=False))

    assert send_digest(NOW)["status"] == "empty"


def test_a_cut_on_a_new_ad_shows_the_old_price_once(email_only, mailoutbox):
    cut = ad(price=Decimal(90_000), previous_price=Decimal(100_000), price_changed_at=NOW - HOUR)

    send_digest(NOW)

    assert sent_ids() == {cut.pk}
    assert DigestItem.objects.get().reason == "new"
    assert f"90{digest.NBSP}000{digest.NBSP}€ (buvo 100{digest.NBSP}000{digest.NBSP}€)" in (
        mailoutbox[0].body
    )


# --- Never twice -------------------------------------------------------------------------------


def test_the_next_day_sends_only_what_is_new_since(email_only, mailoutbox):
    first = ad()
    send_digest(NOW)

    later = ad(seen=NOW + 5 * HOUR)
    result = send_digest(NOW + DAY)

    assert result["status"] == "sent"
    assert sent_ids() == {first.pk, later.pk}
    assert DigestItem.objects.filter(listing=first).count() == 1
    assert "Namas" in mailoutbox[1].body and first.title not in mailoutbox[1].body


def test_an_ad_already_recorded_for_the_channel_is_not_sent_again(email_only):
    """Even when it sits inside the window (an old log): the items are the memory."""
    listing = ad()
    old = DigestLog.objects.create(
        channel="email", status="sent", created_at=NOW - 10 * DAY, listing_count=1
    )
    DigestItem.objects.create(digest=old, listing=listing, channel="email", reason="new")

    assert send_digest(NOW)["status"] == "empty"


def test_recorded_items_belong_to_their_own_channel(both):
    listing = ad()
    old = DigestLog.objects.create(
        channel="email", status="sent", created_at=NOW - 10 * DAY, listing_count=1
    )
    DigestItem.objects.create(digest=old, listing=listing, channel="email", reason="new")

    result = send_digest(NOW)

    assert result["channels"]["email"]["status"] == "empty"
    assert result["channels"]["telegram"]["status"] == "sent"
    assert sent_ids("telegram") == {listing.pk}


def test_a_known_property_with_a_new_representative_is_not_resent(email_only):
    known = ad(seen=NOW - 3 * DAY)
    old = DigestLog.objects.create(
        channel="email", status="sent", created_at=NOW - 3 * DAY, listing_count=1
    )
    DigestItem.objects.create(digest=old, listing=known, channel="email", reason="new")
    newcomer = ad()
    cluster = baker.make(ListingCluster, canonical=newcomer)  # the new ad takes over
    cluster.listings.add(known, newcomer)

    assert send_digest(NOW)["status"] == "empty"


def test_a_price_drop_is_sent_once_per_price(email_only):
    listing = dropped(90_000, 100_000)
    favourite(listing)

    send_digest(NOW)
    assert DigestItem.objects.get().price == Decimal(90_000)
    assert send_digest(NOW + DAY)["status"] == "empty"

    Listing.objects.filter(pk=listing.pk).update(
        price=Decimal(80_000), previous_price=Decimal(90_000), price_changed_at=NOW + DAY + HOUR
    )
    assert send_digest(NOW + 2 * DAY)["status"] == "sent"

    assert sorted(DigestItem.objects.values_list("price", flat=True)) == [
        Decimal(80_000),
        Decimal(90_000),
    ]


def test_the_price_rule_holds_even_with_an_old_log(email_only):
    """A drop whose price is already recorded is not resent; a new price is."""
    listing = dropped(80_000, 90_000)
    favourite(listing)
    old = DigestLog.objects.create(
        channel="email", status="sent", created_at=NOW - 10 * DAY, listing_count=1
    )
    DigestItem.objects.create(
        digest=old, listing=listing, channel="email", reason="price_drop", price=Decimal(80_000)
    )
    assert send_digest(NOW)["status"] == "empty"

    Listing.objects.filter(pk=listing.pk).update(
        price=Decimal(70_000),
        previous_price=Decimal(80_000),
        price_changed_at=NOW + timedelta(minutes=30),
    )
    assert send_digest(NOW + HOUR, force=True)["status"] == "sent"


# --- Once a day --------------------------------------------------------------------------------


def test_a_second_run_the_same_day_sends_nothing(email_only, mailoutbox):
    ad()
    send_digest(NOW)
    ad(seen=NOW + timedelta(minutes=30))  # arrives after the digest

    result = send_digest(NOW + HOUR)

    assert result["status"] == "skipped"
    assert result["channels"]["email"]["status"] == "skipped_today"
    assert len(mailoutbox) == 1
    assert DigestLog.objects.count() == 1


def test_force_sends_again_but_never_repeats_an_ad(email_only, mailoutbox):
    first = ad()
    send_digest(NOW)
    second = ad(seen=NOW + timedelta(minutes=30))

    result = send_digest(NOW + HOUR, force=True)

    assert result["status"] == "sent"
    assert len(mailoutbox) == 2
    assert sent_ids() == {first.pk, second.pk}
    assert DigestItem.objects.count() == 2


def test_the_day_is_the_local_day_not_the_utc_day(email_only, mailoutbox):
    late = datetime(2026, 11, 21, 23, 30, tzinfo=VILNIUS)  # 21:30 UTC
    ad(seen=late - 2 * HOUR)
    send_digest(late)
    ad(seen=late + timedelta(minutes=20))

    after_midnight = late + timedelta(minutes=40)  # 00:10 on the 22nd, still 22:10 UTC the 21st
    assert send_digest(late + timedelta(minutes=10))["status"] == "skipped"
    assert send_digest(after_midnight)["status"] == "sent"
    assert len(mailoutbox) == 2


def test_an_empty_digest_also_ends_the_day(email_only):
    assert send_digest(NOW)["status"] == "empty"
    ad(seen=NOW + HOUR)
    assert send_digest(NOW + 2 * HOUR)["status"] == "skipped"
    assert send_digest(NOW + DAY)["status"] == "sent"


# --- A failing channel -------------------------------------------------------------------------


def test_a_failing_channel_keeps_its_items_for_the_next_run(both, mailoutbox):
    listing = ad()
    both.answers = [Ok(500, {"ok": False, "description": "Internal error"})]

    result = send_digest(NOW)

    assert result["status"] == "partial"
    assert result["channels"]["email"]["status"] == "sent"
    assert result["channels"]["telegram"]["status"] == "failed"
    assert "Internal error" in result["channels"]["telegram"]["error"]
    assert DigestLog.objects.get(channel="email").status == "sent"
    failed = DigestLog.objects.get(channel="telegram")
    assert failed.status == "failed" and "Internal error" in failed.error
    assert sent_ids("email") == {listing.pk}
    assert sent_ids("telegram") == set()

    again = send_digest(NOW + HOUR)  # the hourly catch-up

    assert again["channels"]["email"]["status"] == "skipped_today"
    assert again["channels"]["telegram"]["status"] == "sent"
    assert sent_ids("telegram") == {listing.pk}
    assert len(mailoutbox) == 1  # e-mail never got it twice
    assert len(both.calls) == 2


def test_the_token_never_reaches_a_log_row_a_result_or_a_log_line(both, caplog):
    caplog.set_level(logging.DEBUG)
    ad()
    both.answers = [requests.ConnectionError(f"HTTPSConnectionPool: url /bot{TOKEN}/sendMessage")]

    result = send_digest(NOW)

    assert result["channels"]["telegram"]["status"] == "failed"
    assert TOKEN not in str(result)
    assert TOKEN not in DigestLog.objects.get(channel="telegram").error
    assert TOKEN not in caplog.text


def test_when_every_channel_fails_nothing_is_recorded(both, monkeypatch):
    ad()
    both.answers = [Ok(500, {"ok": False})]

    def smtp_down(self, fail_silently=False):
        raise smtplib.SMTPException("down")

    monkeypatch.setattr(EmailMultiAlternatives, "send", smtp_down)

    result = send_digest(NOW)

    assert result["status"] == "failed"
    assert DigestItem.objects.count() == 0
    assert set(DigestLog.objects.values_list("status", flat=True)) == {"failed"}


# --- A Telegram digest that arrives in part ----------------------------------------------------


@pytest.fixture
def telegram_only(settings, post):
    settings.TELEGRAM_BOT_TOKEN = TOKEN
    settings.TELEGRAM_CHAT_ID = "424242"
    return post


LONG_NAME = "Namai prie jūros " + "ir miško " * 20  # makes each entry ~450 characters


def many_ads(count: int) -> list[Listing]:
    """`count` new ads matching one filter with a long name: a digest of several parts."""
    digest_filter(name=LONG_NAME)
    return [ad(title=f"Skelbimas-{i:03d}") for i in range(count)]


def titles_in(texts: list[str]) -> set[str]:
    return {word for text in texts for word in text.split() if word.startswith("Skelbimas-")}


def test_a_failed_later_part_records_only_the_ads_that_arrived(telegram_only):
    listings = many_ads(30)
    telegram_only.answers = [Ok(), Ok(), Ok(500, {"ok": False, "description": "Internal"})]

    result = send_digest(NOW)

    assert len(telegram_only.texts) == 3  # nothing is tried after the failed part
    arrived = titles_in(telegram_only.texts[:2])
    recorded = {Listing.objects.get(pk=pk).title for pk in sent_ids("telegram")}
    assert recorded == arrived  # an entry is never split over two parts
    assert 0 < len(recorded) < len(listings)
    channel = result["channels"]["telegram"]
    assert channel["status"] == "failed"
    log = DigestLog.objects.get(channel="telegram")
    assert log.status == "failed"
    assert log.listing_count == len(recorded)
    assert log.error.startswith(f"išsiųsta tik dalis: {len(recorded)} iš 30 skelbimų")
    assert "Internal" in log.error and "part 3 of" in log.error
    assert channel["error"] == log.error


def test_the_retry_sends_only_the_rest_and_ends_the_day(telegram_only):
    many_ads(30)
    telegram_only.answers = [Ok(), Ok(), Ok(500, {"ok": False})]
    send_digest(NOW)
    first_try = list(telegram_only.texts)
    delivered_before = titles_in(first_try[:2])
    recorded_before = sent_ids("telegram")

    again = send_digest(NOW + HOUR)  # the hourly catch-up

    retry_texts = telegram_only.texts[len(first_try) :]
    assert again["channels"]["telegram"]["status"] == "sent"
    resent = titles_in(retry_texts)
    recorded_titles = {Listing.objects.get(pk=pk).title for pk in recorded_before}
    assert resent.isdisjoint(delivered_before)  # nothing that arrived is posted again
    assert len(sent_ids("telegram")) == 30  # and nothing is lost
    assert resent | recorded_titles == {f"Skelbimas-{i:03d}" for i in range(30)}
    assert "(tęsinys)" in retry_texts[0].split("\n")[0]
    assert send_digest(NOW + 2 * HOUR)["channels"]["telegram"]["status"] == "skipped_today"


def test_the_retry_keeps_the_day_within_the_cap(telegram_only, settings):
    """35 ads, a cap of 30: the first try lists 30 and counts 5. The retry lists only the
    listed ads that did not arrive, not the 5 that the cap left out."""
    listings = many_ads(35)
    cut = {listing.pk for listing in sorted(listings, key=lambda x: x.pk)[:5]}  # lowest ids
    telegram_only.answers = [Ok(), Ok(), Ok(500, {"ok": False})]
    send_digest(NOW)

    again = send_digest(NOW + HOUR)

    assert len(sent_ids("telegram")) == 30
    assert sent_ids("telegram").isdisjoint(cut)
    assert again["channels"]["telegram"]["more"] == 5


def test_the_retry_does_not_repeat_the_reminders(telegram_only):
    many_ads(30)
    ListingMark.objects.create(
        listing=ad(seen=NOW - 10 * DAY, title="Priminti apie šitą"), remind_at=NOW.date()
    )
    telegram_only.answers = [Ok(), Ok(), Ok(500, {"ok": False})]
    send_digest(NOW)
    assert "PRIMINIMAI" in telegram_only.texts[0]
    calls_before = len(telegram_only.calls)

    send_digest(NOW + HOUR)

    retry_texts = telegram_only.texts[calls_before:]
    assert retry_texts and not any("PRIMINIMAI" in text for text in retry_texts)


def test_a_first_part_that_fails_is_a_plain_failure(telegram_only):
    many_ads(30)
    telegram_only.answers = [Ok(500, {"ok": False})]

    send_digest(NOW)

    log = DigestLog.objects.get(channel="telegram")
    assert log.status == "failed" and not log.error.startswith("išsiųsta tik dalis")
    assert sent_ids("telegram") == set()
    again = send_digest(NOW + HOUR)
    assert "(tęsinys)" not in telegram_only.texts[1]  # a whole digest, from the top
    assert again["channels"]["telegram"]["status"] == "sent"
    assert len(sent_ids("telegram")) == 30


def test_an_unconfirmed_part_counts_as_arrived(telegram_only):
    """Telegram took part 2 but its answer timed out. It is not posted again; its ads are
    recorded, and the record says the part was not confirmed."""
    many_ads(30)
    telegram_only.answers = [Ok(), requests.exceptions.ReadTimeout("read timed out")]
    send_digest(NOW)
    first_try = list(telegram_only.texts)
    in_part_two = titles_in(first_try[1:2])

    send_digest(NOW + HOUR)

    assert titles_in(telegram_only.texts[len(first_try) :]).isdisjoint(in_part_two)
    assert len(sent_ids("telegram")) == 30
    assert "nepatvirtino" in DigestLog.objects.filter(channel="telegram").last().error


def test_a_short_digest_whose_answer_timed_out_is_not_sent_again(telegram_only):
    listing = ad()
    telegram_only.answers = [requests.exceptions.ReadTimeout("read timed out")]

    result = send_digest(NOW)

    assert result["channels"]["telegram"]["status"] == "sent"
    log = DigestLog.objects.get(channel="telegram")
    assert log.status == "sent" and "nepatvirtino" in log.error
    assert sent_ids("telegram") == {listing.pk}
    assert send_digest(NOW + HOUR)["channels"]["telegram"]["status"] == "skipped_today"
    assert len(telegram_only.calls) == 1


def test_telegram_carries_the_digest(both, mailoutbox):
    ad(title="Namas prie miško")

    send_digest(NOW)

    assert len(both.calls) == 1
    assert "NAUJAS" in both.texts[0] and "Namas prie miško" in both.texts[0]
    assert both.calls[0]["json"]["disable_web_page_preview"] is True


# --- Nothing to send, no channel, dry run ------------------------------------------------------


def test_nothing_new_is_an_empty_log_and_no_message(email_only, mailoutbox):
    ad(seen=NOW - 5 * DAY)

    result = send_digest(NOW)

    assert result["status"] == "empty"
    assert mailoutbox == []
    log = DigestLog.objects.get()
    assert (log.channel, log.status, log.listing_count) == ("email", "empty", 0)
    assert log.created_at == NOW
    assert DigestItem.objects.count() == 0


def test_no_channel_configured_does_nothing():
    ad()

    result = send_digest(NOW)

    assert result["status"] == "no_channels"
    assert DigestLog.objects.count() == 0


def test_dry_run_builds_the_text_and_writes_nothing(email_only, mailoutbox):
    ad(title="Namas prie miško", price=Decimal(190_000))

    result = send_digest(NOW, dry_run=True)

    assert result["status"] == "dry_run" and result["dry_run"] is True
    assert "1 naujas" in result["preview"] and "Namas prie miško" in result["preview"]
    assert result["channels"]["email"]["status"] == "preview"
    assert result["channels"]["email"]["new"] == 1
    assert DigestLog.objects.count() == 0 and DigestItem.objects.count() == 0
    assert mailoutbox == []


def test_dry_run_ignores_the_day_limit_and_needs_no_channel():
    ad(seen=NOW - HOUR)

    result = send_digest(NOW, dry_run=True)  # no channel configured

    assert "NAUJAS" in result["preview"]
    assert DigestLog.objects.count() == 0


def test_dry_run_with_nothing_says_so(email_only):
    assert send_digest(NOW, dry_run=True)["preview"] == "Nėra ką siųsti."


def test_a_run_that_cannot_get_the_lock_sends_nothing(email_only, mailoutbox, monkeypatch):
    @contextmanager
    def busy():
        yield False

    monkeypatch.setattr(digest, "_lock", busy)
    ad()

    assert send_digest(NOW)["status"] == "busy"
    assert mailoutbox == [] and DigestLog.objects.count() == 0


# --- The wording -------------------------------------------------------------------------------


def test_the_message_is_short_lithuanian_and_complete(email_only, mailoutbox, settings):
    settings.APP_BASE_URL = "http://localhost:5173/"
    digest_filter(name="Namai Kretingoje", max_price=Decimal(300_000))
    best = ad(
        title="Namas prie miško",
        price=Decimal(185_000),
        area_sqm=Decimal("120.00"),
        plot_area_ares=Decimal("10.50"),
        city="Kretinga",
        keyword_score=3,
        keyword_hits=["miškas", "šulinys"],
        source_url="https://www.aruodas.lt/skelbimai/1",
    )
    ad(price=Decimal(150_000))
    ad(price=Decimal(160_000))
    dropped(90_000, 100_000, title="Atpigęs namas")

    send_digest(NOW)

    (message,) = mailoutbox
    assert message.subject == "NT suvestinė 2026-11-21: 3 nauji, 1 atpigęs"
    body = message.body
    assert body.startswith("3 nauji, 1 atpigęs")
    nb = digest.NBSP
    assert f"185{nb}000{nb}€ · 120{nb}m² · sklypas 10,5{nb}a · Kretinga" in body
    assert "Paieška: Namai Kretingoje · Raktažodžiai: miškas, šulinys" in body
    assert f"Programėlėje: http://localhost:5173/listings/{best.pk}" in body
    assert "aruodas.lt: https://www.aruodas.lt/skelbimai/1" in body
    assert "1. NAUJAS · Namas prie miško" in body  # the best keyword score is first
    assert "ATPIGO · Atpigęs namas" in body
    (html, kind) = message.alternatives[0]
    assert kind == "text/html"
    assert f'<a href="http://localhost:5173/listings/{best.pk}">' in html


def test_titles_are_escaped_in_the_html(email_only, mailoutbox):
    ad(title="A <b>&</b> B")

    send_digest(NOW)

    html = mailoutbox[0].alternatives[0][0]
    assert "A &lt;b&gt;&amp;&lt;/b&gt; B" in html
    assert "<b>&</b>" not in html


def test_private_notes_never_leave_the_machine(both, mailoutbox):
    listing = dropped(90_000, 100_000)
    favourite(listing, note="slapta pastaba: pardavėjas derasi")
    new = ad()
    ListingMark.objects.create(listing=new, note="mano privati nuomonė")

    send_digest(NOW)

    everything = mailoutbox[0].body + mailoutbox[0].alternatives[0][0] + " ".join(both.texts)
    assert "slapta pastaba" not in everything and "privati nuomonė" not in everything


def test_the_best_keyword_score_comes_first_and_the_cap_counts_the_rest(
    email_only, settings, mailoutbox
):
    settings.DIGEST_MAX_ADS = 2
    for score in (0, 5, 3, 1, 2):
        ad(title=f"Balas {score}", keyword_score=score)

    result = send_digest(NOW)

    body = mailoutbox[0].body
    assert result["channels"]["email"]["listed"] == 2
    assert result["channels"]["email"]["more"] == 3
    assert body.index("Balas 5") < body.index("Balas 3")
    assert "Balas 2" not in body
    assert "... ir dar 3 skelbimai (iš viso 5)" in body
    assert "5 nauji" in mailoutbox[0].subject
    assert len(sent_ids()) == 2  # only what was listed is recorded


@pytest.mark.parametrize(
    ("new", "drops", "expected"),
    [
        (1, 0, "1 naujas"),
        (2, 0, "2 nauji"),
        (9, 0, "9 nauji"),
        (10, 0, "10 naujų"),
        (11, 0, "11 naujų"),
        (21, 0, "21 naujas"),
        (3, 1, "3 nauji, 1 atpigęs"),
        (0, 2, "2 atpigę"),
        (0, 12, "12 atpigusių"),
    ],
)
def test_summary_line(new, drops, expected):
    assert summary_line(new, drops) == expected


@pytest.mark.parametrize(
    ("value", "currency", "expected"),
    [
        (Decimal(185_000), "EUR", f"185{digest.NBSP}000{digest.NBSP}€"),
        (Decimal("1234.5"), "EUR", f"1{digest.NBSP}234,50{digest.NBSP}€"),
        (Decimal(900), "USD", f"900{digest.NBSP}USD"),
    ],
)
def test_money(value, currency, expected):
    assert digest._money(value, currency) == expected


# --- What the owner set aside or put too far away is never announced ---------------------------


def set_aside(listing: Listing, how: str) -> ListingMark:
    """Mark a listing the way the owner does: "Slėpti" (`hidden`) or the stage "Atmesta"."""
    if how == "hidden":
        return ListingMark.objects.create(listing=listing, hidden_at=NOW - HOUR)
    return ListingMark.objects.create(listing=listing, stage=ListingMark.Stage.REJECTED)


def home(limit_m: int | None) -> None:
    """The owner's settings: a home point in Kretinga and a distance limit (or none)."""
    row = UserSettings.load()
    row.home_location = north(0)
    row.max_home_distance_m = limit_m
    row.save()


@pytest.mark.parametrize("how", ["hidden", "rejected"])
def test_an_ad_set_aside_after_it_was_seen_is_not_announced_as_new(email_only, how):
    gone = ad()
    set_aside(gone, how)
    kept = ad()

    send_digest(NOW)

    assert sent_ids() == {kept.pk}


@pytest.mark.parametrize("how", ["hidden", "rejected"])
def test_a_property_set_aside_is_not_announced_as_cheaper_with_a_filter(email_only, how):
    digest_filter(name="Pigūs", max_price=Decimal(100_000))
    gone = dropped(90_000, 100_000)
    set_aside(gone, how)
    kept = dropped(90_000, 100_000)

    send_digest(NOW)

    assert sent_ids(reason="price_drop") == {kept.pk}


@pytest.mark.parametrize("how", ["hidden", "rejected"])
def test_a_favourite_set_aside_is_not_announced_as_cheaper(email_only, how):
    gone = dropped(90_000, 100_000)
    mark = set_aside(gone, how)
    mark.is_favourite = True
    mark.save()

    assert send_digest(NOW)["status"] == "empty"


@pytest.mark.parametrize("how", ["hidden", "rejected"])
def test_a_mark_on_another_listing_of_the_property_sets_it_aside(email_only, how):
    shown = ad()
    twin = ad(source="domoplius")
    group = baker.make(ListingCluster, canonical=shown)
    group.listings.add(shown, twin)
    set_aside(twin, how)  # the owner marked the other portal's copy

    assert send_digest(NOW)["status"] == "empty"


def test_a_cleared_mark_or_another_stage_does_not_set_a_property_aside(email_only):
    cleared = ad()
    ListingMark.objects.create(listing=cleared, stage="", hidden_at=None)
    viewed = ad()
    ListingMark.objects.create(listing=viewed, stage=ListingMark.Stage.VIEWED)

    send_digest(NOW)

    assert sent_ids() == {cleared.pk, viewed.pk}


def test_a_favourite_on_another_listing_of_the_property_counts_for_a_price_cut(email_only):
    shown = dropped(90_000, 100_000)
    twin = ad(seen=NOW - 10 * DAY, source="domoplius")
    group = baker.make(ListingCluster, canonical=shown)
    group.listings.add(shown, twin)
    favourite(twin)  # only the other portal's copy carries the heart

    send_digest(NOW)

    assert sent_ids(reason="price_drop") == {shown.pk}


def test_an_ad_beyond_the_distance_limit_is_not_announced(email_only):
    home(15_000)
    near = ad(location=north(2_000))
    ad(location=north(40_000))

    send_digest(NOW)

    assert sent_ids() == {near.pk}


def test_a_cut_beyond_the_distance_limit_is_not_announced(email_only):
    home(15_000)
    digest_filter(name="Pigūs", max_price=Decimal(100_000))
    near = dropped(90_000, 100_000, location=north(2_000))
    far = dropped(90_000, 100_000, location=north(40_000))
    favourite(far)

    send_digest(NOW)

    assert sent_ids(reason="price_drop") == {near.pk}


def test_without_a_home_point_the_distance_limit_is_ignored(email_only):
    row = UserSettings.load()
    row.home_location = None
    row.max_home_distance_m = 15_000
    row.save()
    far = ad(location=north(40_000))

    send_digest(NOW)

    assert sent_ids() == {far.pk}


def test_without_a_limit_distance_does_not_matter(email_only):
    home(None)
    far = ad(location=north(40_000))

    send_digest(NOW)

    assert sent_ids() == {far.pk}


# --- Instant alerts that never went out ---------------------------------------------------------


def alert_filter(*, on_since: datetime = NOW - 3 * DAY, **fields) -> SavedSearch:
    """A filter with "Pranešti iškart" on, last edited at `on_since`."""
    fields.setdefault("name", "Skubūs")
    search = SavedSearch.objects.create(instant_alert=True, **fields)
    SavedSearch.objects.filter(pk=search.pk).update(updated_at=on_since)
    search.refresh_from_db()
    return search


def alerted(listing: Listing, search: SavedSearch, via: list[str] | None = None) -> None:
    InstantAlert.objects.create(
        saved_search=search,
        listing=listing,
        sent_at=listing.first_seen_at,
        channels=["email"] if via is None else via,
    )


def test_the_digest_says_how_many_alerts_never_went_out(email_only, mailoutbox):
    """The alert window is 6 h. An ad that left it without an InstantAlert row was never
    announced at once (the sends failed, or the app was not running): the digest says so."""
    search = alert_filter()
    ad(seen=NOW - 10 * HOUR)  # left the window unannounced: missed
    ad(seen=NOW - 9 * HOUR)  # missed too
    alerted(ad(seen=NOW - 8 * HOUR), search)  # announced
    ad(seen=NOW - 2 * HOUR)  # still inside the window: may yet go out, not counted

    result = send_digest(NOW)

    assert result["status"] == "sent"
    message = mailoutbox[0]
    link = f"http://localhost:5173/listings?saved={search.pk}"
    assert "SKUBŪS PRANEŠIMAI" in message.body
    assert f"• „Skubūs“: 2 skelbimai nebuvo pranešti iškart. Sąraše: {link}" in message.body
    assert "Galimos priežastys:" in message.body
    assert "2 nepranešti iškart" in message.subject
    assert f'href="{link}"' in message.alternatives[0][0]


def test_the_missed_alerts_are_said_once(email_only, mailoutbox):
    alert_filter()
    ad(seen=NOW - 10 * HOUR)
    send_digest(NOW)
    ad(seen=NOW + 12 * HOUR)  # missed too, out of its window before tomorrow's digest

    send_digest(NOW + DAY)

    assert "SKUBŪS PRANEŠIMAI" in mailoutbox[0].body
    assert "1 skelbimas nebuvo praneštas iškart" in mailoutbox[1].body  # the new one only


def test_every_missed_alert_is_said_by_one_digest(email_only, mailoutbox):
    """The windows of two digests tile: an ad that left the alert window between them is
    counted by the second, even though it was first seen before the first."""
    alert_filter()
    ad(seen=NOW - 2 * HOUR)  # inside the window at the first digest: not counted yet

    send_digest(NOW)
    send_digest(NOW + DAY)

    assert "SKUBŪS" not in mailoutbox[0].body
    assert "1 skelbimas nebuvo praneštas iškart" in mailoutbox[1].body


def test_ads_from_before_the_alert_was_switched_on_are_not_missed(email_only, mailoutbox):
    alert_filter(on_since=NOW - HOUR)
    ad(seen=NOW - 10 * HOUR)  # older than the window when the alert was switched on

    send_digest(NOW)

    assert "SKUBŪS" not in mailoutbox[0].body


def test_an_ad_below_the_alert_score_is_not_missed(email_only, mailoutbox):
    alert_filter(alert_min_score=3)
    ad(seen=NOW - 10 * HOUR, keyword_score=1)

    send_digest(NOW)

    assert "SKUBŪS" not in mailoutbox[0].body


def test_a_flood_counted_ad_and_a_cluster_member_are_not_missed(email_only, mailoutbox):
    search = alert_filter()
    alerted(ad(seen=NOW - 10 * HOUR), search, via=[])  # counted in a flood message
    first = ad(seen=NOW - 9 * HOUR)
    alerted(first, search)
    second = ad(seen=NOW - 9 * HOUR)
    cluster = baker.make(ListingCluster, canonical=second)
    cluster.listings.add(first, second)

    send_digest(NOW)

    assert "SKUBŪS" not in mailoutbox[0].body


def test_the_rest_of_a_partial_digest_does_not_repeat_the_missed_alerts(telegram_only):
    many_ads(30)
    alert_filter()
    ad(seen=NOW - 10 * HOUR)  # missed: in the first part's head
    telegram_only.answers = [Ok(), Ok(), Ok(500, {"ok": False})]
    send_digest(NOW)
    assert "SKUBŪS PRANEŠIMAI" in telegram_only.texts[0]
    before = len(telegram_only.calls)

    send_digest(NOW + HOUR)

    retry_texts = telegram_only.texts[before:]
    assert retry_texts and not any("SKUBŪS" in text for text in retry_texts)


def test_a_partial_digest_yesterday_is_not_continued_today_but_its_alerts_are_not_recounted(
    telegram_only,
):
    """Yesterday's digest arrived in part and every retry failed. Today's is a whole digest
    (reminders and all), but the missed alerts that yesterday's first part reported are not
    counted again."""
    assert send_digest(NOW - 2 * DAY)["status"] == "empty"  # the last success
    many_ads(30)
    alert_filter(max_price=Decimal(100_000))  # the bulk ads have no price
    ad(seen=NOW - 10 * HOUR, price=Decimal(90_000))  # missed: said in yesterday's first part
    ListingMark.objects.create(listing=ad(seen=NOW - 10 * DAY), remind_at=NOW.date())
    telegram_only.answers = [Ok(), Ok(), Ok(500, {"ok": False})] + [Ok(500, {"ok": False})] * 15
    send_digest(NOW)
    assert "SKUBŪS PRANEŠIMAI" in telegram_only.texts[0]
    for hour in range(1, 15):
        send_digest(NOW + hour * HOUR)
    telegram_only.answers = []
    before = len(telegram_only.calls)

    send_digest(NOW + DAY)

    today = telegram_only.texts[before:]
    assert "(tęsinys)" not in today[0]
    assert "PRIMINIMAI" in today[0]
    assert not any("SKUBŪS" in text for text in today)


def test_missed_alerts_alone_make_a_digest(email_only, mailoutbox):
    """The alert filter is not in the digest, so the missed ad is not listed; the owner still
    hears that it was not announced."""
    alert_filter(include_in_digest=False)
    digest_filter(name="Kita", max_price=Decimal(1))  # matches nothing
    ad(seen=NOW - 10 * HOUR, price=Decimal(90_000))

    result = send_digest(NOW)

    assert result["status"] == "sent"
    assert result["channels"]["email"]["listed"] == 0
    assert "1 skelbimas nebuvo praneštas iškart" in mailoutbox[0].body
