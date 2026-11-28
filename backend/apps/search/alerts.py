"""Instant alerts: a new ad that matches a saved filter with `instant_alert` on is announced a
few minutes after the scan that found it, instead of waiting for the daily digest.

Run by beat every `INSTANT_ALERT_EVERY_MINUTES` (apps/search/tasks.py). For each such filter:

- Candidates: active ads the owner did not exclude, of properties he has not dismissed
  (`queries.not_dismissed`: "Slėpti", rejected, beyond his home-distance limit), whose
  property was first seen (`queries.property_first_seen`, the list's rule, so a re-post of an
  old property is not new) within the last `INSTANT_ALERT_WINDOW_HOURS` (so switching an
  alert on, or a long pause of the stack, never announces the backlog: older ads are left to
  the daily digest), that meet the filter through `apply_saved_search` (which also hides
  disliked areas when the filter says so), reach `alert_min_score` when one is set, and are
  the one entry of their property (`one_per_property`).
- Not twice: an ad is skipped when an `InstantAlert` row exists for this filter for it or for
  any listing of its cluster, so a property that later turns up on a second portal is not
  announced again. (Two copies on two portals that the duplicate check has not linked yet are
  two ads to this module; it cannot know better.)
- One message per filter and pass, at most `INSTANT_ALERT_MAX_ADS` ads, best keyword score
  first. Ads cut by the cap are not recorded, so the next pass sends them in a message of
  their own; nothing is lost and nothing is announced that was not shown.
- A flood is one message, not dozens: when more than `INSTANT_ALERT_FLOOD_AFTER` ads wait for
  one filter (the first scan of a new source), the message lists the best ones, says how many
  more there are and links to the list. The ads it did not list are recorded with empty
  `channels`, so they are never announced later and the digest does not call them announced.
- Sent through `channels.deliver` to every configured channel. An ad counts as delivered when
  at least one channel carried it whole; only then is its `InstantAlert` row written (in one
  step, with the channels that carried it). Telegram can fail on a later part of a long
  message: the ads before that part arrived and are recorded, the rest are not, so the next
  pass sends only those ("partial"). A failed send writes nothing, so the next pass tries
  again. A flood's unlisted ads are recorded only when the line that counts them arrived.

Safe to run twice at once: a Postgres advisory lock lets one run work and the other leave at
once ("busy"), and the unique (filter, ad) pair makes a lost race harmless. A delivery failure
or a crash in one filter is reported in the result and never raised, so one bad filter does not
stop the others and the Celery worker is never taken down.
"""

from __future__ import annotations

import html as html_lib
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta

from django.conf import settings
from django.db import connection, transaction
from django.utils import timezone

from apps.listings import channels as channels_module
from apps.listings.models import Listing
from apps.personal.queries import (
    not_dismissed,
    one_per_property,
    property_first_seen,
    sources_for,
)
from apps.search.digest import (
    NBSP,
    _domain,
    _entry_html,
    _hit_labels,
    _linkify,
    _money,
    _number,
    _plural,
    app_link,
    item_ends,
)
from apps.search.filters import apply_saved_search
from apps.search.models import InstantAlert, SavedSearch

logger = logging.getLogger(__name__)

# Held for a whole pass, so two runs never send the same ad twice. Digest uses 7_410_015.
_LOCK_KEY = 7_410_016


@dataclass
class Pick:
    """One property in an alert: the listing that stands for it and every portal's copy."""

    listing: Listing
    sources: list[Listing]


# --- Selection ----------------------------------------------------------------------------------


def alert_filters() -> list[SavedSearch]:
    """The saved filters whose alert is on: active and `instant_alert`, oldest first."""
    return list(SavedSearch.objects.filter(is_active=True, instant_alert=True).order_by("pk"))


def _window() -> timedelta:
    return timedelta(hours=settings.INSTANT_ALERT_WINDOW_HOURS)


def _select(search: SavedSearch, now: datetime) -> list[Pick]:
    """The properties to announce for `search` now, best keyword score first, newest first
    among equals. Not capped: the caller applies `INSTANT_ALERT_MAX_ADS`."""
    return _unannounced(search, start=now - _window())


def missed(search: SavedSearch, since: datetime, now: datetime) -> list[Pick]:
    """The properties `search` should have announced that left the alert window between
    `since` and `now` unannounced: they were never sent at once (every send failed, or the app
    was not running) and never will be. Derived from the rows alone; nothing is written.

    Two calls whose `since` is the other's `now` count each property at most once. Only ads
    first seen once the filter had its present form are judged (its `updated_at`, minus the
    window, which the first pass after an edit covers), so switching an alert on or changing
    the filter never counts the backlog as missed."""
    start = max(since, search.updated_at) - _window()
    end = now - _window()
    if start >= end:
        return []
    return _unannounced(search, start=start, end=end)


def _unannounced(
    search: SavedSearch, *, start: datetime, end: datetime | None = None
) -> list[Pick]:
    """The properties that meet `search` (and its score threshold), whose property was first
    seen in [start, end), and that no InstantAlert row for `search` covers."""
    # The property's first sighting, the list's rule: a re-post of an old property is not new.
    qs = (
        Listing.objects.filter(is_active=True, exclusion__isnull=True)
        .annotate(property_first_seen_at=property_first_seen())
        .filter(property_first_seen_at__gte=start)
    )
    if end is not None:
        qs = qs.filter(property_first_seen_at__lt=end)
    qs = apply_saved_search(not_dismissed(qs), search)
    if search.alert_min_score is not None:
        qs = qs.filter(keyword_score__gte=search.alert_min_score)
    listings = list(one_per_property(qs).order_by("-keyword_score", "-pk"))
    if not listings:
        return []

    members = sources_for(listings)
    member_ids = {member.pk for group in members.values() for member in group}
    done = set(
        InstantAlert.objects.filter(saved_search=search, listing_id__in=member_ids).values_list(
            "listing_id", flat=True
        )
    )
    return [
        Pick(listing=listing, sources=members[listing.pk])
        for listing in listings
        if not any(member.pk in done for member in members[listing.pk])
    ]


# --- Wording (Lithuanian) -----------------------------------------------------------------------


def _count_text(n: int) -> str:
    """ "naujas skelbimas", "3 nauji skelbimai", "12 naujų skelbimų"."""
    if n == 1:
        return "naujas skelbimas"
    return f"{n} {_plural(n, 'naujas', 'nauji', 'naujų')} " + _plural(
        n, "skelbimas", "skelbimai", "skelbimų"
    )


def _ad_lines(number: int, pick: Pick) -> list[str]:
    listing = pick.listing
    lines = [f"{number}. {(listing.title or 'Be pavadinimo').strip()[:140]}"]

    facts = []
    if listing.price is not None:
        facts.append(_money(listing.price, listing.currency))
    if listing.area_sqm:
        facts.append(f"{_number(listing.area_sqm)}{NBSP}m²")
    if listing.plot_area_ares:
        facts.append(f"sklypas {_number(listing.plot_area_ares)}{NBSP}a")
    place = listing.city or (listing.address_raw or "").strip()[:60]
    if place:
        facts.append(place)
    if facts:
        lines.append("   " + " · ".join(facts))

    hits = _hit_labels(listing.keyword_hits)
    if hits:
        lines.append("   Raktažodžiai: " + ", ".join(hits))

    lines.append(f"   Programėlėje: {app_link(listing)}")
    for source in pick.sources:
        if source.is_active and source.source_url:
            lines.append(f"   {_domain(source.source_url, source.source)}: {source.source_url}")
    return lines


@dataclass
class Message:
    """The one message for a filter, worded. `ends[i]` is where `shown[i]` ends in `text`, so
    a partial delivery tells which ads arrived; the whole message ends at len(text)."""

    subject: str
    text: str
    html: str
    ends: list[int]


def build_message(
    search: SavedSearch, shown: list[Pick], more: int, *, flood: bool = False
) -> Message:
    """The one message for `search`. `more` ads are not listed: they follow in the next
    message, or, in a flood, are only counted here."""
    headline = f"{_count_text(len(shown))} pagal „{search.name}“"
    subject = f"NT: {headline}"
    text_lines = [headline, ""]
    html_blocks = [f"<h2>{html_lib.escape(headline)}</h2>"]
    last_lines: list[int] = []
    for number, pick in enumerate(shown, start=1):
        lines = _ad_lines(number, pick)
        text_lines += lines
        last_lines.append(len(text_lines))
        text_lines.append("")
        html_blocks.append(_entry_html(lines))
    if more:
        link = f"{settings.APP_BASE_URL.rstrip('/')}/listings?saved={search.pk}"
        count = f"... ir dar {more} {_plural(more, 'skelbimas', 'skelbimai', 'skelbimų')}"
        if flood:
            more_line = f"{count}. Jų per daug atskiriems pranešimams, visi yra sąraše: {link}"
        else:
            more_line = f"{count} (netrukus kitame pranešime). Visi: {link}"
        text_lines.append(more_line)
        html_blocks.append(f"<p>{_linkify(more_line)}</p>")
    html = (
        '<html><body style="font-family:sans-serif;max-width:640px">'
        + "".join(html_blocks)
        + "</body></html>"
    )
    text = "\n".join(text_lines).rstrip() + "\n"
    return Message(subject, text, html, item_ends(text_lines, last_lines, len(text)))


# --- Sending ------------------------------------------------------------------------------------


@contextmanager
def _lock() -> Iterator[bool]:
    """A Postgres advisory lock for the whole pass. Yields False when another run holds it."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_try_advisory_lock(%s)", [_LOCK_KEY])
        got = bool(cursor.fetchone()[0])
    try:
        yield got
    finally:
        if got:
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_advisory_unlock(%s)", [_LOCK_KEY])


def _filter_result(
    status: str, *, matched=0, listed=0, more=0, flood=False, channels=(), error=""
) -> dict:
    return {
        "status": status,
        "matched": matched,
        "listed": listed,
        "more": more,
        "flood": flood,
        "channels": list(channels),
        "error": channels_module.scrub(error),
    }


def _alert_one(search: SavedSearch, names: list[str], now: datetime) -> dict:
    """One filter's pass: select, send, record. Never raises for a delivery failure."""
    picks = _select(search, now)
    if not picks:
        return _filter_result("empty")
    cap = max(int(settings.INSTANT_ALERT_MAX_ADS), 1)
    shown, rest = picks[:cap], picks[cap:]
    flood = len(picks) > max(int(settings.INSTANT_ALERT_FLOOD_AFTER), cap)
    message = build_message(search, shown, len(rest), flood=flood)

    deliveries = channels_module.deliver(
        message.subject, message.text, html=message.html, channels=names
    )
    problems = "; ".join(
        f"{name}: {delivery.outcome}" for name, delivery in deliveries.items() if delivery.error
    )
    # Per ad, the channels that carried it whole. Telegram can fail on a later part of a long
    # message; the ads before that part arrived there and are recorded, the others are not.
    carried = [
        [name for name in names if deliveries[name].delivered >= end] for end in message.ends
    ]
    arrived = [(pick, via) for pick, via in zip(shown, carried, strict=True) if via]
    if not arrived:
        logger.warning(
            "Instant alert for %s not delivered: %s", search.pk, channels_module.scrub(problems)
        )
        return _filter_result("failed", matched=len(picks), error=problems)

    rows = [
        InstantAlert(saved_search=search, listing=pick.listing, sent_at=now, channels=via)
        for pick, via in arrived
    ]
    whole = any(delivery.delivered >= len(message.text) for delivery in deliveries.values())
    if flood and whole:
        # Counted in the message, not listed: recorded so they never follow one by one. Only
        # when the line that counts them arrived somewhere.
        rows += [
            InstantAlert(saved_search=search, listing=pick.listing, sent_at=now, channels=[])
            for pick in rest
        ]
    with transaction.atomic():
        # A lost race on the unique (filter, ad) pair is harmless.
        InstantAlert.objects.bulk_create(rows, ignore_conflicts=True)
    complete = len(arrived) == len(shown)
    if not complete:
        logger.warning(
            "Instant alert for %s arrived in part (%s of %s ads): %s",
            search.pk,
            len(arrived),
            len(shown),
            channels_module.scrub(problems),
        )
    return _filter_result(
        "sent" if complete else "partial",
        matched=len(picks),
        listed=len(arrived),
        more=len(picks) - len(arrived),
        flood=flood,
        channels=[name for name in names if any(name in via for _, via in arrived)],
        error="" if complete else problems,
    )


def _overall(results: dict[int, dict]) -> str:
    statuses = {result["status"] for result in results.values()}
    if "partial" in statuses:
        return "partial"
    if "failed" in statuses:
        return "partial" if "sent" in statuses else "failed"
    return "sent" if "sent" in statuses else "nothing"


def run_instant_alerts(now: datetime | None = None) -> dict:
    """Announce the new matching ads of every filter with the alert on, once each.

    Returns {"status", "detail", "announced", "filters": {filter id: {status, matched, listed,
    more, flood, channels, error}}}. A filter's status is sent, empty, partial (some of its ads
    arrived, the rest follow next pass) or failed. Status: sent, nothing (no new ad), partial
    or failed (a send did not go through; it is retried next pass), no_filters, no_channels
    (nothing is sent or recorded) or busy (another run is working). Never raises."""
    now = now or timezone.now()
    try:
        filters = alert_filters()
        if not filters:
            return _result("no_filters", "no saved filter has the instant alert on")
        names = channels_module.configured_channels()
        if not names:
            return _result(
                "no_channels",
                "no notification channel is configured (set NOTIFY_EMAIL, or "
                "TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID); nothing was sent or recorded",
            )
        with _lock() as got:
            if not got:
                return _result("busy", "another run holds the alert lock")
            results: dict[int, dict] = {}
            for search in filters:
                try:
                    results[search.pk] = _alert_one(search, names, now)
                except Exception as exc:  # one filter must not stop the others
                    logger.exception("Instant alert for filter %s crashed", search.pk)
                    results[search.pk] = _filter_result(
                        "failed", error=f"{type(exc).__name__}: {exc}"
                    )
        return {
            "status": _overall(results),
            "detail": "",
            "announced": sum(r["listed"] for r in results.values()),
            "filters": results,
        }
    except Exception as exc:  # the worker must survive anything
        logger.exception("Instant alerts failed")
        return _result("failed", channels_module.scrub(f"{type(exc).__name__}: {exc}"))


def _result(status: str, detail: str) -> dict:
    return {"status": status, "detail": detail, "announced": 0, "filters": {}}
