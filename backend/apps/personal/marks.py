"""How a property's marks are read from the marks of its listings.

A property (one feed row) can be several listings, one per portal, each with its own
ListingMark row. Writes go to all of them (services.apply_mark_to_property), and when dedup
joins listings marked apart it gives them all the folded mark at once
(services.reconcile_property_marks), so they agree: the feed's SQL filters read a mark on
any listing, the card reads the fold. `fold_marks` decides what the property's mark is, the
same way for the feed rows, for that reconciling and for the write path, which compares a new
stage with the property's current one."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from apps.personal.models import ListingMark


@dataclass(frozen=True)
class PropertyMark:
    is_favourite: bool = False
    seen_at: datetime | None = None
    note: str = ""
    stage: str = ""
    stage_changed_at: datetime | None = None
    viewing_at: datetime | None = None
    remind_at: date | None = None
    hidden_at: datetime | None = None


def _written_key(mark: ListingMark) -> tuple:
    # updated_at is set on every saved row; pk breaks a tie between two rows of one write.
    return (mark.updated_at, mark.pk or 0)


def _latest_value(marks: list[ListingMark], field: str) -> Any:
    """The value of `field` on the most recently written mark that has one, else None. A
    clear reaches every listing of the property, so "none has one" is the cleared state."""
    with_value = [m for m in marks if getattr(m, field) is not None]
    if not with_value:
        return None
    return getattr(max(with_value, key=_written_key), field)


NOTE_SEPARATOR = "\n\n"


def _note_key(mark: ListingMark) -> tuple:
    # Newest edit first; a note never stamped (older rows) after every stamped one.
    stamp = mark.note_updated_at
    return (stamp is not None, stamp.timestamp() if stamp is not None else 0.0)


def fold_notes(marks: Iterable[ListingMark]) -> str:
    """Every distinct non-empty note of the property, newest edit first, a blank line between.

    Notes have no history, so showing one note and writing it back to every listing would
    erase the others for good. The owner sees all of them; his next edit writes back what he
    saw, so nothing goes unless he removes it. Notes equal after trimming are one note, and a
    single note is returned exactly as written."""
    # sorted() is stable with reverse=True: unstamped notes keep the given order.
    ordered = sorted((m for m in marks if m.note.strip()), key=_note_key, reverse=True)
    distinct: dict[str, str] = {}
    for mark in ordered:
        distinct.setdefault(mark.note.strip(), mark.note)
    if len(distinct) == 1:
        return next(iter(distinct.values()))
    return NOTE_SEPARATOR.join(distinct)


def fold_marks(marks: Iterable[ListingMark]) -> PropertyMark:
    """One property's mark from its listings' marks:

    - favourite if any listing is; seen at the earliest seen mark;
    - every distinct note, newest edit first (`fold_notes`);
    - the stage of the listing whose stage changed last (a cleared stage included), with that
      change's time; with no change time anywhere, the first non-empty stage;
    - viewing time, reminder and hidden ("Slėpti"): the value on the most recently written
      mark that has one, so an ad that joins a hidden property is hidden with it.
    """
    own = list(marks)
    seen = [m.seen_at for m in own if m.seen_at is not None]
    note = fold_notes(own)
    stamped = [m for m in own if m.stage_changed_at is not None]
    if stamped:
        latest = max(stamped, key=lambda m: (m.stage_changed_at, m.pk or 0))
        stage, stage_changed_at = latest.stage, latest.stage_changed_at
    else:
        stage, stage_changed_at = next((m.stage for m in own if m.stage), ""), None
    return PropertyMark(
        is_favourite=any(m.is_favourite for m in own),
        seen_at=min(seen) if seen else None,
        note=note,
        stage=stage,
        stage_changed_at=stage_changed_at,
        viewing_at=_latest_value(own, "viewing_at"),
        remind_at=_latest_value(own, "remind_at"),
        hidden_at=_latest_value(own, "hidden_at"),
    )
