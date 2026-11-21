"""The "Priminimai" section at the top of the daily digest: what the owner asked to be
reminded of, and the viewings that are about to happen.

- A reminder (`ListingMark.remind_at`, a date) is listed from that day until
  `REMINDER_REPEAT_DAYS` days after it, once per daily digest. After that it is not repeated
  any more (the mark keeps the date; clearing or moving it is the owner's call). The section
  says so when it lists a reminder that is already past. A property whose stage is "rejected"
  gets no reminder (its date stays on the mark); a viewing booked for it is still listed.
- A viewing (`ListingMark.viewing_at`) is listed for today and `REMINDER_VIEWING_DAYS_AHEAD`
  days ahead (tomorrow), with its time (local time, Europe/Vilnius).
- One line per property, not per portal: the marks of a property's listings are folded into
  one (`personal.marks.fold_marks`, the same way the list and the ad page read them), and
  the property is shown once, as its representative listing. A property with both a viewing
  and a reminder is still one line. Ads the owner excluded are left out, like in the digest.
- The note is clipped to `REMINDER_NOTE_CHARS` characters on one line. Nothing is written:
  reminders are not "sent once", they are a view of the marks as they are at digest time.

Read-only over `apps/personal`: only its queries and its mark folding are used.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from django.conf import settings
from django.db.models import Q
from django.utils import timezone

from apps.listings.models import Listing
from apps.personal.marks import fold_marks
from apps.personal.models import ListingMark
from apps.personal.queries import one_per_property, sources_for

NBSP = " "


@dataclass
class Reminder:
    """One property in the section."""

    listing: Listing
    note: str
    remind_at: date | None = None  # set when a reminder is due (today or overdue)
    viewing_at: datetime | None = None  # local time; set when a viewing is today or tomorrow


# --- Selection ----------------------------------------------------------------------------------


def _local_midnight(day: date) -> datetime:
    return timezone.make_aware(datetime.combine(day, time.min))


def _clip(note: str, limit: int) -> str:
    one_line = " ".join((note or "").split())
    if len(one_line) <= limit:
        return one_line
    return one_line[: max(limit - 1, 1)].rstrip() + "…"


def due(now: datetime | None = None) -> list[Reminder]:
    """The properties to list now: viewings first (earliest first), then reminders (oldest
    date first), each property once."""
    now = now or timezone.now()
    today = timezone.localtime(now).date()
    first_day = today - timedelta(days=int(settings.REMINDER_REPEAT_DAYS))
    viewing_from = _local_midnight(today)
    viewing_to = _local_midnight(
        today + timedelta(days=int(settings.REMINDER_VIEWING_DAYS_AHEAD) + 1)
    )

    marked = ListingMark.objects.filter(
        Q(remind_at__gte=first_day, remind_at__lte=today)
        | Q(viewing_at__gte=viewing_from, viewing_at__lt=viewing_to)
    ).values_list("listing_id", flat=True)
    candidates = list(Listing.objects.filter(pk__in=list(marked)))
    if not candidates:
        return []

    # Every listing of every property that has a candidate mark, so the representative is
    # found even when the mark sits on another portal's copy.
    family = {m.pk for group in sources_for(candidates).values() for m in group}
    properties = list(
        one_per_property(Listing.objects.filter(pk__in=family, exclusion__isnull=True))
    )
    members = sources_for(properties)
    marks = {
        mark.listing_id: mark
        for mark in ListingMark.objects.filter(
            listing_id__in={m.pk for group in members.values() for m in group}
        )
    }

    found: list[Reminder] = []
    for listing in properties:
        folded = fold_marks(marks[m.pk] for m in members[listing.pk] if m.pk in marks)
        remind_at = folded.remind_at
        if remind_at is not None and not first_day <= remind_at <= today:
            remind_at = None
        if folded.stage == ListingMark.Stage.REJECTED:
            remind_at = None  # the owner said no; a viewing still booked is listed all the same
        viewing_at = folded.viewing_at
        if viewing_at is not None and not viewing_from <= viewing_at < viewing_to:
            viewing_at = None
        if remind_at is None and viewing_at is None:
            continue
        found.append(
            Reminder(
                listing=listing,
                note=_clip(folded.note, int(settings.REMINDER_NOTE_CHARS)),
                remind_at=remind_at,
                viewing_at=timezone.localtime(viewing_at) if viewing_at else None,
            )
        )

    found.sort(
        key=lambda r: (
            r.viewing_at is None,
            r.viewing_at.timestamp() if r.viewing_at else 0.0,
            r.remind_at or date.max,
            r.listing.pk,
        )
    )
    return found


# --- Wording (Lithuanian) -----------------------------------------------------------------------


def _day_word(day: date, today: date) -> str:
    gap = (day - today).days
    return {0: "šiandien", 1: "rytoj"}.get(gap, f"{day:%Y-%m-%d}")


def _past_word(day: date, today: date) -> str:
    gap = (today - day).days
    if gap == 0:
        return "šiandien"
    if gap == 1:
        return "vakar"
    return f"prieš {gap}{NBSP}d."


def _facts(listing: Listing) -> str:
    # Imported here: digest imports this module, so the helpers cannot be imported at the top.
    from apps.search.digest import _money

    facts = []
    if listing.city:
        facts.append(listing.city)
    if listing.price is not None:
        facts.append(_money(listing.price, listing.currency))
    return ", ".join(facts)


def line(item: Reminder, now: datetime) -> str:
    """One property on one line, e.g. `Apžiūra šiandien 14:30, priminimas vakar · Namas (Kretinga,
    120 000 €) — „paskambinti“ · http://.../listings/5`."""
    from apps.search.digest import app_link

    today = timezone.localtime(now).date()
    when = []
    if item.viewing_at is not None:
        day = item.viewing_at.date()
        when.append(f"Apžiūra {_day_word(day, today)} {item.viewing_at:%H:%M}")
    if item.remind_at is not None:
        when.append(f"{'priminimas' if when else 'Priminimas'} {_past_word(item.remind_at, today)}")

    listing = item.listing
    title = (listing.title or "Be pavadinimo").strip()[:100]
    parts = [", ".join(when), title]
    text = " · ".join(parts)
    facts = _facts(listing)
    if facts:
        text += f" ({facts})"
    if not listing.is_active:
        text += " [skelbimas nebegalioja]"
    if item.note:
        text += f" — „{item.note}“"
    return f"{text} · {app_link(listing)}"


def overdue_note(items: list[Reminder], now: datetime) -> str:
    """The sentence that says reminders are not repeated for ever; empty when no listed
    reminder is past its day."""
    today = timezone.localtime(now).date()
    if not any(i.remind_at is not None and i.remind_at < today for i in items):
        return ""
    days = int(settings.REMINDER_REPEAT_DAYS)
    return f"Priminimas kartojamas iki {days}{NBSP}d. po nurodytos dienos."


def section_lines(items: list[Reminder], now: datetime) -> list[str]:
    """The plain-text section: a heading, one `• line` per property and, when needed, the
    note about how long a reminder is repeated. Empty when there is nothing to list."""
    if not items:
        return []
    out = ["PRIMINIMAI"] + [f"• {line(item, now)}" for item in items]
    note = overdue_note(items, now)
    if note:
        out.append(note)
    return out
