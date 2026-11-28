"""The daily digest: new matching ads and price drops, sent once a day by e-mail and/or
Telegram (apps/listings/channels.py), never the same thing twice.

What goes in (per channel, since that channel's last successful digest; the very first one
looks back `DIGEST_FIRST_RUN_HOURS`):

- New ads: active, of a property first seen since then (`queries.property_first_seen`, the
  list's rule: a re-post on a second portal does not make an old property new), matching at
  least one active saved filter with
  `include_in_digest`. With no such filter at all: every new active ad that no disliked area
  hides. A filter with `hide_disliked=False` lets ads in a disliked area through.
- Price drops: active ads whose price went down since then and that match a digest filter or
  are the owner's favourites. A favourite in a disliked area stays out.
- One entry per property (`one_per_property`), with every source link (`sources_for`). Ads the
  owner excluded are left out, and so is every property he dismissed: set aside with "Slėpti",
  rejected, or beyond his home-distance limit (`queries.not_dismissed`, the list's rule). The
  owner's private notes are never read.
- A favourite for the price-drop line is a favourite on any listing of the property.
- A new ad that an instant alert already announced (apps/search/alerts.py) stays in the digest,
  marked "jau pranešta iškart": the digest stays a complete summary of the day, and the mark
  tells the owner he has seen it. It counts as new like any other.
- On top, a "Priminimai" section (apps/search/reminders.py): reminders that are due and
  viewings today and tomorrow. It is not "sent once": it reads the marks as they are, and a
  digest that has only reminders is still sent.
- Above it, "Skubūs pranešimai" when an instant alert never went out: per filter with the
  alert on, how many properties left the alert window since the last digest with no
  `InstantAlert` row (`alerts.missed`: every send failed, or the app was not running). Nothing
  else records a failed alert, so this is how the owner finds out; it is derived from the
  rows, needs no table, and the windows of consecutive digests tile, so each is said once. A
  digest with only this section is still sent.

Never twice: a `DigestItem` is written for each ad of a digest that a channel really delivered,
in the same step as that digest's `DigestLog` row. A new ad is sent once per channel (any
listing of its cluster counts), a price drop once per price. A failed channel writes a failed
`DigestLog` and no items, so its ads go out on the next run; the other channel is unaffected.

Arrived in part: Telegram posts a long digest in several parts (an ad is never split over two)
and can fail on a later one. The parts before it have arrived, so their ads get items and the
log is a failed one whose error begins with "išsiųsta tik dalis: K iš N skelbimų". A failed log
leaves the window open: the next run (the hourly catch-up) sends the rest, and only the rest,
as "(tęsinys)": without the reminders, which were at the top of what arrived, and within what
is left of the day's `DIGEST_MAX_ADS`. A part that Telegram took without answering (a read
timeout) counts as arrived, so it is never posted twice; the log's error says it was not
confirmed. If Telegram did drop it, its ads are missing from the digest, not from the list.

Once a day per channel: a "sent" or "empty" log from today (local time) ends the day for that
channel unless `force=True`. A digest that is cut by `DIGEST_MAX_ADS` does not carry the cut
ads over: the message says how many more there are, and the list in the app has them.
"""

from __future__ import annotations

import html as html_lib
import logging
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal
from urllib.parse import urlparse

from django.conf import settings
from django.db import connection, transaction
from django.db.models import F, QuerySet
from django.utils import timezone

from apps.listings import channels as channels_module
from apps.listings.models import Listing
from apps.personal.queries import (
    not_dismissed,
    one_per_property,
    property_first_seen,
    property_mark_q,
    sources_for,
    visible,
)
from apps.search import reminders as reminders_module
from apps.search.filters import apply_saved_search
from apps.search.models import DigestItem, DigestLog, InstantAlert, SavedSearch

logger = logging.getLogger(__name__)

NEW = DigestItem.Reason.NEW.value
PRICE_DROP = DigestItem.Reason.PRICE_DROP.value
FAVOURITE_LABEL = "Mėgstamas"
NBSP = " "
# How a DigestLog.error begins when the digest arrived only in part (the settings page shows
# it after "nepavyko: "). `send_digest` writes it and the next run reads it: that run sends
# the rest of the day's digest, without the reminders that were at the top of what arrived.
PARTIAL_PREFIX = "išsiųsta tik dalis"
# Telegram took the last part we count as arrived, but its answer never came.
UNCONFIRMED_NOTE = "Telegram nepatvirtino paskutinės dalies, laikoma išsiųsta"
# Held while a digest is built and sent, so the beat task, the hourly check and a manual run
# never send at the same moment (that would send twice).
_LOCK_KEY = 7_410_015


# --- Data ---------------------------------------------------------------------------------------


@dataclass
class Entry:
    """One property in a digest."""

    listing: Listing
    reason: str  # NEW or PRICE_DROP
    searches: list[SavedSearch] = field(default_factory=list)
    is_favourite: bool = False
    sources: list[Listing] = field(default_factory=list)
    old_price: Decimal | None = None  # the price before a cut made inside the window
    announced: bool = False  # a new ad that an instant alert already sent

    @property
    def matched_by(self) -> list[str]:
        names = [search.name for search in self.searches]
        return names + ([FAVOURITE_LABEL] if self.is_favourite else [])


@dataclass
class ChannelDigest:
    """The digest for one channel: what to send, already worded."""

    channel: str
    since: datetime
    entries: list[Entry]  # what is listed (after the cap)
    new_total: int  # counts before the cap
    drop_total: int
    more: int  # ads cut by the cap
    reminders: list[reminders_module.Reminder] = field(default_factory=list)
    # Per filter with the instant alert on, how many properties it never announced at once
    # (`alerts.missed`): only filters with at least one.
    missed_alerts: list[tuple[SavedSearch, int]] = field(default_factory=list)
    # True when today's digest on this channel already arrived in part: this one carries the
    # rest, without the reminders the first part had (see `send_digest`).
    continues: bool = False
    subject: str = ""
    text: str = ""
    html: str = ""
    # Where each entry ends in `text` (characters, just past its last line), filled by render.
    entry_ends: list[int] = field(default_factory=list)

    @property
    def missed_total(self) -> int:
        return sum(count for _, count in self.missed_alerts)

    @property
    def is_empty(self) -> bool:
        """Nothing to say: no ad, no reminder, no missed alert. A digest of reminders alone,
        or of missed alerts alone, is sent."""
        return not self.entries and not self.reminders and not self.missed_alerts

    def arrived(self, delivered: int) -> list[Entry]:
        """The entries that arrived whole when the first `delivered` characters of `text`
        did (channels.Delivery.delivered)."""
        return [e for e, end in zip(self.entries, self.entry_ends, strict=True) if end <= delivered]


@dataclass
class Digest:
    now: datetime
    channels: dict[str, ChannelDigest]


# --- Wording (Lithuanian) -----------------------------------------------------------------------


def _plural(n: int, one: str, few: str, many: str) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return one
    if 2 <= n % 10 <= 9 and not 11 <= n % 100 <= 19:
        return few
    return many


def summary_line(new: int, drops: int, reminders: int = 0, missed: int = 0) -> str:
    """ "3 nauji, 1 atpigęs, 2 priminimai, 1 nepraneštas iškart"."""
    parts = []
    if new:
        parts.append(f"{new} {_plural(new, 'naujas', 'nauji', 'naujų')}")
    if drops:
        parts.append(f"{drops} {_plural(drops, 'atpigęs', 'atpigę', 'atpigusių')}")
    if reminders:
        parts.append(f"{reminders} {_plural(reminders, 'priminimas', 'priminimai', 'priminimų')}")
    if missed:
        word = _plural(missed, "nepraneštas", "nepranešti", "nepranešta")
        parts.append(f"{missed} {word} iškart")
    return ", ".join(parts)


def missed_alert_lines(missed: list[tuple[SavedSearch, int]]) -> list[str]:
    """The plain-text section on alerts that never went out: a heading, one `• line` per
    filter with a link to its ads, and what may have caused it. Empty when nothing was."""
    if not missed:
        return []
    base = settings.APP_BASE_URL.rstrip("/")
    out = ["SKUBŪS PRANEŠIMAI"]
    for search, count in missed:
        ads = _plural(count, "skelbimas", "skelbimai", "skelbimų")
        verb = _plural(count, "nebuvo praneštas", "nebuvo pranešti", "nebuvo pranešta")
        out.append(
            f"• „{search.name}“: {count} {ads} {verb} iškart. "
            f"Sąraše: {base}/listings?saved={search.pk}"
        )
    out.append(
        "Galimos priežastys: nepavyko išsiųsti pranešimo (žr. nustatymus) arba programa tuo "
        "metu neveikė."
    )
    return out


def _number(value: Decimal) -> str:
    """120.00 -> "120", 10.50 -> "10,5"."""
    return format(Decimal(value).normalize(), "f").replace(".", ",")


def _money(value: Decimal, currency: str = "EUR") -> str:
    value = Decimal(value).quantize(Decimal("0.01"))
    if value == value.to_integral_value():
        body = f"{int(value):,}".replace(",", NBSP)
    else:
        # 1,234.50 -> "1 234,50": thousands to a space, the decimal point to a comma
        body = f"{value:,.2f}".replace(",", NBSP).replace(".", ",")
    return f"{body}{NBSP}{'€' if currency == 'EUR' else currency}"


def _domain(url: str, fallback: str) -> str:
    host = urlparse(url or "").netloc.lower().removeprefix("www.")
    return host or fallback


def _hit_labels(hits: object) -> list[str]:
    """Names of the matched keyword rules. keyword_hits is a list of labels or of objects
    with a label/term; anything else is ignored."""
    labels: list[str] = []
    for hit in hits if isinstance(hits, list) else []:
        if isinstance(hit, str):
            labels.append(hit)
        elif isinstance(hit, dict):
            label = hit.get("label") or hit.get("term") or hit.get("name")
            if isinstance(label, str):
                labels.append(label)
    return [label for label in dict.fromkeys(labels) if label.strip()]


def app_link(listing: Listing) -> str:
    """The app's ad page (/listings/<id>). It was once `/listings?ad=<id>`, which the list page
    never read, so the link opened the plain list."""
    return f"{settings.APP_BASE_URL.rstrip('/')}/listings/{listing.pk}"


def _entry_lines(number: int, entry: Entry) -> list[str]:
    listing = entry.listing
    tag = "NAUJAS" if entry.reason == NEW else "ATPIGO"
    if entry.announced:
        tag += " (jau pranešta iškart)"
    lines = [f"{number}. {tag} · {(listing.title or 'Be pavadinimo').strip()[:140]}"]

    facts = []
    if listing.price is not None:
        price = _money(listing.price, listing.currency)
        if entry.old_price is not None:
            price += f" (buvo {_money(entry.old_price, listing.currency)})"
        facts.append(price)
    if listing.area_sqm:
        facts.append(f"{_number(listing.area_sqm)}{NBSP}m²")
    if listing.plot_area_ares:
        facts.append(f"sklypas {_number(listing.plot_area_ares)}{NBSP}a")
    if listing.city:
        facts.append(listing.city)
    if facts:
        lines.append("   " + " · ".join(facts))

    extras = []
    if entry.matched_by:
        extras.append("Paieška: " + ", ".join(entry.matched_by))
    hits = _hit_labels(listing.keyword_hits)
    if hits:
        extras.append("Raktažodžiai: " + ", ".join(hits))
    if extras:
        lines.append("   " + " · ".join(extras))

    lines.append(f"   Programėlėje: {app_link(listing)}")
    for source in entry.sources or [listing]:
        if source.is_active and source.source_url:
            lines.append(f"   {_domain(source.source_url, source.source)}: {source.source_url}")
    return lines


def item_ends(lines: list[str], last_lines: list[int], total: int) -> list[int]:
    """Where items end in a text built as "\\n".join(lines) (then right-stripped, plus "\\n",
    `total` characters long): for each item, given the index in `lines` just past its last
    line, the offset just past that line's newline. Compared with how much of the text a
    channel delivered, it tells which items arrived whole."""
    starts = [0]
    for line in lines:
        starts.append(starts[-1] + len(line) + 1)
    return [min(starts[index], total) for index in last_lines]


def render(digest: ChannelDigest, now: datetime) -> None:
    """Fill in subject, text, html and entry_ends of `digest` from its entries."""
    summary = summary_line(
        digest.new_total, digest.drop_total, len(digest.reminders), digest.missed_total
    )
    day = f"{timezone.localtime(now):%Y-%m-%d}"
    if digest.continues:
        day += " (tęsinys)"
    digest.subject = f"NT suvestinė {day}: {summary}"

    text_lines = [summary, ""]
    html_blocks = [f"<h2>{html_lib.escape(summary)}</h2>"]
    for section in (
        missed_alert_lines(digest.missed_alerts),
        reminders_module.section_lines(digest.reminders, now),
    ):
        if not section:
            continue
        text_lines += section + [""]
        heading, *rest = section
        html_blocks.append(
            f"<h3>{html_lib.escape(heading.capitalize())}</h3><p>"
            + "<br>".join(_linkify(row) for row in rest)
            + "</p>"
        )
    last_lines: list[int] = []
    for number, entry in enumerate(digest.entries, start=1):
        lines = _entry_lines(number, entry)
        text_lines += lines
        last_lines.append(len(text_lines))
        text_lines.append("")
        html_blocks.append(_entry_html(lines))
    if digest.more:
        total = len(digest.entries) + digest.more
        more_line = (
            f"... ir dar {digest.more} {_plural(digest.more, 'skelbimas', 'skelbimai', 'skelbimų')}"
            f" (iš viso {total}). Visi: {settings.APP_BASE_URL.rstrip('/')}/listings"
        )
        text_lines.append(more_line)
        html_blocks.append(f"<p>{_linkify(more_line)}</p>")
    digest.text = "\n".join(text_lines).rstrip() + "\n"
    digest.entry_ends = item_ends(text_lines, last_lines, len(digest.text))
    digest.html = (
        '<html><body style="font-family:sans-serif;max-width:640px">'
        + "".join(html_blocks)
        + "</body></html>"
    )


def _linkify(line: str) -> str:
    """Escape `line` and turn each http(s) URL in it into a link."""
    words = []
    for word in line.split(" "):
        escaped = html_lib.escape(word)
        if word.startswith(("http://", "https://")):
            escaped = f'<a href="{html_lib.escape(word, quote=True)}">{escaped}</a>'
        words.append(escaped)
    return " ".join(words)


def _entry_html(lines: list[str]) -> str:
    head, *rest = lines
    body = "<br>".join(_linkify(line.strip()) for line in rest)
    return f"<p><b>{html_lib.escape(head)}</b><br>{body}</p>"


# --- Selection ----------------------------------------------------------------------------------


def digest_filters() -> list[SavedSearch]:
    """The saved filters the digest uses: active and `include_in_digest`, oldest first."""
    return list(SavedSearch.objects.filter(is_active=True, include_in_digest=True).order_by("pk"))


def _since(channel: str, now: datetime) -> datetime:
    """The moment the channel's last successful digest was built ("empty" counts: it checked
    and found nothing), or the look-back of a first run."""
    last = (
        DigestLog.objects.filter(
            channel=channel, status__in=[DigestLog.Status.SENT, DigestLog.Status.EMPTY]
        )
        .order_by("-created_at")
        .first()
    )
    if last is not None:
        return last.created_at
    return now - timedelta(hours=settings.DIGEST_FIRST_RUN_HOURS)


def _matching(qs: QuerySet[Listing], filters: list[SavedSearch]) -> dict[int, list[SavedSearch]]:
    """listing id -> the digest filters it meets, one entry per property. With no digest
    filters at all every ad that no disliked area hides is wanted (empty list)."""
    found: dict[int, list[SavedSearch]] = {}
    if not filters:
        for pk in one_per_property(visible(qs)).values_list("pk", flat=True):
            found[pk] = []
        return found
    for search in filters:
        for pk in one_per_property(apply_saved_search(qs, search)).values_list("pk", flat=True):
            found.setdefault(pk, []).append(search)
    return found


def _cut_in_window(listing: Listing, since: datetime) -> bool:
    return (
        listing.price is not None
        and listing.previous_price is not None
        and listing.price < listing.previous_price
        and listing.price_changed_at is not None
        and listing.price_changed_at > since
    )


def _select(channel: str, now: datetime) -> tuple[datetime, list[Entry]]:
    since = _since(channel, now)
    filters = digest_filters()
    # What the owner dismissed (Slėpti, rejected, beyond the home-distance limit) is neither
    # new nor cheaper news, whatever the filters say: the same rule as the list.
    current = not_dismissed(Listing.objects.filter(is_active=True, exclusion__isnull=True))

    # New means the property is new, as in the list: a re-post on a second portal of a
    # property seen long ago is not news, even when the re-post stands for it.
    fresh = current.annotate(property_first_seen_at=property_first_seen()).filter(
        property_first_seen_at__gt=since
    )
    new_matches = _matching(fresh, filters)

    drops = current.filter(
        price__isnull=False,
        previous_price__isnull=False,
        price__lt=F("previous_price"),
        price_changed_at__gt=since,
    )
    drop_matches = _matching(drops, filters) if filters else {}
    favourite_ids = set(
        one_per_property(visible(drops.filter(property_mark_q(is_favourite=True)))).values_list(
            "pk", flat=True
        )
    )
    for pk in favourite_ids:
        drop_matches.setdefault(pk, [])

    wanted = set(new_matches) | set(drop_matches)
    if not wanted:
        return since, []

    listings = list(Listing.objects.filter(pk__in=wanted))
    sources = sources_for(listings)

    member_ids = {member.pk for members in sources.values() for member in members}
    sent_new: set[int] = set()
    sent_drop: set[tuple[int, Decimal | None]] = set()
    for listing_id, reason, price in DigestItem.objects.filter(
        channel=channel, listing_id__in=member_ids
    ).values_list("listing_id", "reason", "price"):
        if reason == NEW:
            sent_new.add(listing_id)
        else:
            sent_drop.add((listing_id, price))

    # Rows with empty `channels` were only counted in a flood message, not listed in it.
    alerted = set(
        InstantAlert.objects.filter(listing_id__in=member_ids)
        .exclude(channels=[])
        .values_list("listing_id", flat=True)
    )

    entries: list[Entry] = []
    for listing in listings:
        members = sources[listing.pk]
        reason = None
        if listing.pk in new_matches and not any(m.pk in sent_new for m in members):
            reason = NEW
        elif listing.pk in drop_matches and not any(
            (m.pk, listing.price) in sent_drop for m in members
        ):
            reason = PRICE_DROP
        if reason is None:
            continue
        searches = new_matches.get(listing.pk) if reason == NEW else drop_matches.get(listing.pk)
        entries.append(
            Entry(
                listing=listing,
                reason=reason,
                searches=list(searches or []),
                is_favourite=reason == PRICE_DROP and listing.pk in favourite_ids,
                sources=members,
                old_price=listing.previous_price if _cut_in_window(listing, since) else None,
                announced=reason == NEW and any(m.pk in alerted for m in members),
            )
        )

    # The best-scored ads first; new before cuts among equals; newest id first.
    entries.sort(
        key=lambda e: (-e.listing.keyword_score, e.reason != NEW, -e.listing.pk),
    )
    return since, entries


def build_digest(now: datetime | None = None, channels: Iterable[str] | None = None) -> Digest:
    """Work out, per channel, what would be sent now. Writes nothing.

    `channels` defaults to the configured ones; with none configured the preview is built as
    if for e-mail, so a dry run still shows the owner what a digest looks like."""
    now = now or timezone.now()
    names = list(channels) if channels is not None else channels_module.configured_channels()
    names = names or [channels_module.EMAIL]
    due_reminders = reminders_module.due(now)  # the same for every channel
    result: dict[str, ChannelDigest] = {}
    for name in names:
        since, entries = _select(name, now)
        new_total = sum(1 for e in entries if e.reason == NEW)
        drop_total = len(entries) - new_total
        cap = max(int(settings.DIGEST_MAX_ADS), 1)
        # Today's digest already arrived in part: this one is its rest. The reminders were at
        # the top of what arrived, and the day's digest still lists at most the cap.
        arrived_today = _arrived_in_part_today(name, since, now)
        continues = arrived_today is not None
        if arrived_today is not None:
            cap = max(cap - arrived_today, 0)
        shown = entries[:cap]
        digest = ChannelDigest(
            channel=name,
            since=since,
            entries=shown,
            new_total=new_total,
            drop_total=drop_total,
            more=len(entries) - len(shown),
            reminders=[] if continues else list(due_reminders),
            # The missed alerts that a digest's top already said are not said again.
            missed_alerts=_missed_alerts(_alerts_counted_until(name, since), now),
            continues=continues,
        )
        if not digest.is_empty:
            render(digest, now)
        result[name] = digest
    return Digest(now=now, channels=result)


# --- Sending ------------------------------------------------------------------------------------


def _day_start(now: datetime) -> datetime:
    return timezone.localtime(now).replace(hour=0, minute=0, second=0, microsecond=0)


def _partial_logs(channel: str, since: datetime) -> QuerySet[DigestLog]:
    """The digests on `channel` that arrived only in part since its last success (`since`)."""
    return DigestLog.objects.filter(
        channel=channel,
        status=DigestLog.Status.FAILED,
        error__startswith=PARTIAL_PREFIX,
        created_at__gt=since,
    )


def _arrived_in_part_today(channel: str, since: datetime, now: datetime) -> int | None:
    """None when today's digest on `channel` has not arrived in part; else how many of its
    ads did arrive (they are recorded, so they are not selected again). A digest that arrived
    in part on an earlier day is not continued: today's is a whole one."""
    today = _partial_logs(channel, since).filter(created_at__gte=_day_start(now))
    if not today.exists():
        return None
    return DigestItem.objects.filter(digest__in=today).count()


def _alerts_counted_until(channel: str, since: datetime) -> datetime:
    """Up to when the missed alerts have been reported on `channel`: the last success, or a
    later digest that arrived in part (its top, which says them, arrived)."""
    latest = _partial_logs(channel, since).order_by("-created_at").first()
    return latest.created_at if latest is not None else since


def _missed_alerts(since: datetime, now: datetime) -> list[tuple[SavedSearch, int]]:
    """Per filter with the instant alert on, how many properties left its alert window
    between `since` and `now` without being announced (`alerts.missed`)."""
    # Imported here: apps.search.alerts imports this module's wording helpers.
    from apps.search import alerts

    found = []
    for search in alerts.alert_filters():
        count = len(alerts.missed(search, since, now))
        if count:
            found.append((search, count))
    return found


def _done_today(channel: str, now: datetime) -> bool:
    return DigestLog.objects.filter(
        channel=channel,
        status__in=[DigestLog.Status.SENT, DigestLog.Status.EMPTY],
        created_at__gte=_day_start(now),
    ).exists()


@contextmanager
def _lock() -> Iterator[bool]:
    """A Postgres advisory lock for the whole send. Yields False when another run holds it."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_try_advisory_lock(%s)", [_LOCK_KEY])
        got = bool(cursor.fetchone()[0])
    try:
        yield got
    finally:
        if got:
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_advisory_unlock(%s)", [_LOCK_KEY])


def _record(
    digest: ChannelDigest,
    now: datetime,
    status: str,
    error: str = "",
    arrived: list[Entry] | None = None,
) -> DigestLog:
    """Write the DigestLog row and an item for each entry in `arrived`, in one step. `arrived`
    is what the owner got: every entry of a sent digest, or those that arrived whole of one
    that arrived in part (a failed log whose error begins with PARTIAL_PREFIX); its length is
    the log's count. None means nothing arrived: the count is what was tried."""
    with transaction.atomic():
        log = DigestLog.objects.create(
            channel=digest.channel,
            status=status,
            created_at=now,
            listing_count=len(digest.entries if arrived is None else arrived),
            error=channels_module.scrub(error)[:1000],
        )
        if arrived:
            DigestItem.objects.bulk_create(
                DigestItem(
                    digest=log,
                    listing=entry.listing,
                    channel=digest.channel,
                    reason=entry.reason,
                    price=entry.listing.price,
                    saved_search=entry.searches[0] if entry.searches else None,
                    created_at=now,
                )
                for entry in arrived
            )
    return log


def _settle(digest: ChannelDigest, delivery: channels_module.Delivery, now: datetime) -> dict:
    """Record what one channel's delivery really did and say so in the channel's result.

    - All of the text arrived: sent, every entry recorded. When Telegram never confirmed the
      last part, the log's error says so; it is still sent, so it is never posted twice.
    - Part of it arrived (Telegram failed on a later part): a failed log whose error begins
      with PARTIAL_PREFIX, and items for the entries that arrived whole. A failed log keeps
      the window open, so the next run (the hourly catch-up) sends the rest and only the rest.
    - Nothing arrived: a failed log and no items, as before."""
    if delivery.delivered >= len(digest.text):
        note = f"{UNCONFIRMED_NOTE}: {delivery.error}" if delivery.error else ""
        _record(digest, now, DigestLog.Status.SENT, note, arrived=digest.entries)
        return _channel_result(digest, "sent", note)
    if delivery.delivered > 0:
        arrived = digest.arrived(delivery.delivered)
        total = len(digest.entries)
        error = (
            f"{PARTIAL_PREFIX}: {len(arrived)} iš {total} "
            f"{_plural(total, 'skelbimo', 'skelbimų', 'skelbimų')}, likę bus išsiųsti kitu "
            f"bandymu. "
        )
        if delivery.unconfirmed:
            error += f"{UNCONFIRMED_NOTE}. "
        error += delivery.error
        _record(digest, now, DigestLog.Status.FAILED, error, arrived=arrived)
    else:
        error = delivery.error
        _record(digest, now, DigestLog.Status.FAILED, error)
    logger.warning("Digest to %s failed: %s", digest.channel, channels_module.scrub(error))
    return _channel_result(digest, "failed", error)


def _channel_result(digest: ChannelDigest, status: str, error: str = "") -> dict:
    return {
        "status": status,
        "new": digest.new_total,
        "price_drops": digest.drop_total,
        "listed": len(digest.entries),
        "more": digest.more,
        "reminders": len(digest.reminders),
        "error": channels_module.scrub(error),
    }


def _overall(results: dict[str, dict]) -> str:
    statuses = {r["status"] for r in results.values()}
    if not results:
        return "no_channels"
    if statuses == {"skipped_today"}:
        return "skipped"
    if "failed" in statuses:
        return "partial" if "sent" in statuses else "failed"
    return "sent" if "sent" in statuses else "empty"


def send_digest(now: datetime | None = None, *, dry_run: bool = False, force: bool = False) -> dict:
    """Build today's digest and deliver it on every configured channel.

    Returns {"status", "dry_run", "channels": {name: {status, new, price_drops, listed, more,
    error}}, "preview"}. Channel status: sent, empty, failed, skipped_today (already done
    today and not `force`), or "preview" in a dry run. Overall status: sent, empty, partial,
    failed, skipped, busy or no_channels. `dry_run` writes nothing and ignores the day limit.
    `force` ignores the day limit only: nothing is ever sent twice."""
    now = now or timezone.now()

    if dry_run:
        digest = build_digest(now)
        results = {name: _channel_result(d, "preview") for name, d in digest.channels.items()}
        first = next((d for d in digest.channels.values() if not d.is_empty), None)
        return {
            "status": "dry_run",
            "dry_run": True,
            "channels": results,
            "preview": f"{first.subject}\n\n{first.text}" if first else "Nėra ką siųsti.",
        }

    configured = channels_module.configured_channels()
    if not configured:
        return {"status": "no_channels", "dry_run": False, "channels": {}, "preview": ""}

    with _lock() as got:
        if not got:
            return {"status": "busy", "dry_run": False, "channels": {}, "preview": ""}
        results: dict[str, dict] = {}
        due = []
        for name in configured:
            if not force and _done_today(name, now):
                results[name] = {
                    "status": "skipped_today",
                    "new": 0,
                    "price_drops": 0,
                    "listed": 0,
                    "more": 0,
                    "reminders": 0,
                    "error": "",
                }
            else:
                due.append(name)

        digest = build_digest(now, channels=due)
        for name in due:
            channel_digest = digest.channels[name]
            if channel_digest.is_empty:
                _record(channel_digest, now, DigestLog.Status.EMPTY)
                results[name] = _channel_result(channel_digest, "empty")
                continue
            delivery = channels_module.deliver(
                channel_digest.subject,
                channel_digest.text,
                html=channel_digest.html,
                channels=[name],
            )[name]
            results[name] = _settle(channel_digest, delivery, now)

    return {
        "status": _overall(results),
        "dry_run": False,
        "channels": {name: results[name] for name in configured if name in results},
        "preview": "",
    }
