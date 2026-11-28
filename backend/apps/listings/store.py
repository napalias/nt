"""The database side of saving one scraped ad: upsert the Listing, record the sighting, and
write the price history. The scrapers' DjangoWritePipeline only builds the field dict and
calls save_scraped(); everything that decides what a row becomes lives here, next to the
models, where it runs against a real test database.

Rules:
- An ad is one row per (source, source_id). Rows are never deleted.
- Every sighting sets last_seen_at, scraped_at and makes the row active again (missed_scans,
  inactive_since and inactive_reason reset): an ad that comes back is active.
- A field the sighting does not carry was not read this time (the pipelines leave out a price
  the parser rejected or the page did not give, an empty description, a None number, empty
  photos and the like). A held row keeps its value, and nothing is logged for it. A field
  that is present is the seller's value, None and "" included. A new row takes the column's
  default for an absent field.
- Every observed price is a PriceChange row: the first one on create, then one per change
  (a price appearing, or disappearing because the sighting says so, counts). The old price is
  never overwritten silently, and a price that was not read writes no row.
- Only the scraped columns are written (SCRAPED_FIELDS). The owner's marks, keyword scores,
  validity-check results and anything else on the row are left alone.
- `is_reserved` is what AvailabilityPipeline decided for this sighting: a reservation that
  ends writes False. `land_purpose` and `utilities` are NormalizePipeline's reading, passed
  when the page had the field.
- A sighting is "unchanged" only when the content hash, the price, every tracked column the
  hash does not cover (UNHASHED_FIELDS: the reserved flag, land purpose, utilities, build year,
  photo count), the quiet columns (QUIET_FIELDS) and the pin match the stored row, so an
  unchanged sighting never leaves one stale. A quiet column or the pin is the parser's
  reading, never logged: a better reading takes the write path and records nothing.
- A pin never gets less precise for the same address (_pin): a stored point is kept when the
  sighting's is less precise (geocoder.is_better), unless the address changed.
- Every rewrite of a held ad records one ListingChange per changed CHANGE_LOG_FIELDS column, in
  the same transaction, linked to the run (see _changes for the comparison and the format).
  The first save records nothing, and neither does a change of formatting only, nor a
  description that lost only the broker's signature the scrapers' filter now cuts (the
  parser's change). Neither drops the AI-cleaned text.
- An ad the portal marks sold is never a for-sale sighting (switch_off_sold): a held, active
  row is switched off, reason "stale" ("Nebegalioja"), and nothing else on it changes; an ad
  not held creates nothing. Offered for sale again later, its next sighting through
  save_scraped makes it active, like any ad that comes back.
- A crawl's sold sightings are applied together when it closes (settle_sold), behind a
  mass-sold guard: a marker that would switch off most of a source's active rows is taken for
  broken and switches nothing off.
"""

from __future__ import annotations

import logging
import re
import unicodedata
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Literal

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.geo.geocoder import is_better
from apps.listings.models import Listing, ListingChange, PriceChange, ScrapeRun
from apps.listings.normalize import (
    LAND_PURPOSES,
    UTILITIES,
    has_structured_features,
    land_purpose_from_raw,
    legacy_source_id,
    reserved_from_raw,
    utilities_from_raw,
)
from apps.listings.signature import (
    back_from_retired_rule,
    only_short_cuts,
    strip_signature,
    without_cut_signature,
)

logger = logging.getLogger(__name__)

Outcome = Literal["created", "updated", "unchanged"]
SoldOutcome = Literal["switched_off", "already_inactive", "not_held"]

# What a scrape may write. `description_raw` is the scrubbed portal text; `description` and
# `description_clean` are derived from it here.
SCRAPED_FIELDS = frozenset(
    {
        "source",
        "source_id",
        "source_url",
        "content_hash",
        "title",
        "description_raw",
        "property_type",
        "listing_type",
        "price",
        "currency",
        "area_sqm",
        "plot_area_ares",
        "rooms",
        "floor",
        "total_floors",
        "year_built",
        "building_type",
        "heating_type",
        "energy_class",
        "is_new_construction",
        "address_raw",
        "address_key",
        "city",
        "municipality",
        "district",
        "location",
        "location_precision",
        "cadastral_number",
        "photo_urls",
        "is_reserved",
        "land_purpose",
        "utilities",
        "scraped_at",
        "raw_data",
    }
)
REQUIRED_FIELDS = ("source", "source_id", "source_url", "content_hash", "location", "scraped_at")
_TWO_PLACES = Decimal("0.01")


# Decimal columns a scrape writes. Floats from the item become 2-place Decimals, so prices
# compare exactly and Listing.save() can divide price by area.
_DECIMAL_FIELDS = ("price", "area_sqm", "plot_area_ares")


def _decimal(value: Any) -> Decimal | None:
    """A 2-place Decimal ("120000", 120000.0 and Decimal("120000.00") are one value), or
    None for a blank."""
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value)).quantize(_TWO_PLACES)
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"Not a decimal value: {value!r}") from exc


def _sighting(fields: Mapping[str, Any], now: datetime) -> dict[str, Any]:
    """What every sighting writes, changed or not."""
    return {
        "last_seen_at": now,
        "scraped_at": fields["scraped_at"],
        "is_active": True,
        "missed_scans": 0,
        "inactive_since": None,
        "inactive_reason": "",
    }


def _check(fields: Mapping[str, Any]) -> None:
    unknown = set(fields) - SCRAPED_FIELDS
    if unknown:
        raise ValueError(f"save_scraped got fields a scrape may not write: {sorted(unknown)}")
    missing = [name for name in REQUIRED_FIELDS if not fields.get(name)]
    if missing:
        raise ValueError(f"save_scraped is missing required fields: {missing}")
    if "is_reserved" in fields and not isinstance(fields["is_reserved"], bool):
        raise ValueError(f"is_reserved must be a bool, not {fields['is_reserved']!r}")
    if "land_purpose" in fields and fields["land_purpose"] not in ("", *LAND_PURPOSES):
        raise ValueError(f"Not a Listing.LandPurpose: {fields['land_purpose']!r}")
    if "utilities" in fields:
        codes = fields["utilities"]
        if not isinstance(codes, list) or any(code not in UTILITIES for code in codes):
            raise ValueError(f"Not a list of Listing.Utility codes: {codes!r}")


# --- What counts as unchanged, and the change log -------------------------------------------

# Tracked columns the scrapers' content hash does not cover. A sighting that changes one of
# these takes the write path although its hash is the same.
UNHASHED_FIELDS = ("is_reserved", "land_purpose", "utilities", "year_built", "photo_urls")


def _same_key(name: str, value: Any) -> Any:
    """What two values of an UNHASHED_FIELDS column are compared by: the photo count (CDN URLs
    churn), the set of utilities, the value itself otherwise."""
    if name == "photo_urls":
        return len(value or [])
    if name == "utilities":
        return frozenset(value or [])
    return value


def _unhashed_differs(row: Listing, data: Mapping[str, Any]) -> bool:
    return any(
        _same_key(name, getattr(row, name)) != _same_key(name, data[name])
        for name in UNHASHED_FIELDS
        if name in data
    )


# Scraped columns that neither the content hash, nor UNHASHED_FIELDS, nor the change log
# cover: facts about the building, the place and the parcel that the scrapers read, or learn
# to read better (a spider that starts reading the cadastral number, a better city reading, a
# Jev new-build verdict). A sighting brings its reading of them whatever its hash; it is the
# parser's, not the seller's, so it is written and never logged. The pin (`location` with
# `location_precision`) is compared apart, by _pin. Not here: `raw_data` (rewritten whenever
# the row is, compared never: it would rewrite rows for page noise), and the identity and
# sighting columns.
QUIET_FIELDS = (
    "floor",
    "total_floors",
    "building_type",
    "heating_type",
    "energy_class",
    "is_new_construction",
    "city",
    "municipality",
    "district",
    "address_key",
    "cadastral_number",
)


def _quiet_changes(row: Listing, data: Mapping[str, Any]) -> dict[str, Any]:
    """The QUIET_FIELDS columns the sighting carries a different value for."""
    return {
        name: data[name]
        for name in QUIET_FIELDS
        if name in data and getattr(row, name) != data[name]
    }


def _same_place(row: Listing, data: Mapping[str, Any]) -> bool:
    """Whether the sighting's address is the stored one: by address key when the sighting and
    the row both have one, else by the address text without formatting (address_raw is
    always given: ValidatePipeline requires an address)."""
    key = data.get("address_key", "")
    if key and row.address_key:
        return key == row.address_key
    return _comparable(data.get("address_raw", row.address_raw)) == _comparable(row.address_raw)


def _pin(row: Listing | None, data: Mapping[str, Any]) -> dict[str, Any]:
    """The location columns to write for this sighting: its point and precision, unless the
    stored pin is more precise (geocoder.is_better) and the address is the same, as when the
    geocoder is down and the pipeline falls back to the town centre. Then nothing: the stored
    pin stays. Also nothing when the sighting's pin is the stored one. A new address takes its
    own pin, even a less precise one: the old point belongs to the old address."""
    point = data["location"]
    precision = data.get("location_precision", "")
    if row is None:
        return {"location": point, "location_precision": precision}
    stored = row.location_precision or ""
    if is_better(stored, precision) and _same_place(row, data):
        return {}
    if row.location is not None and row.location.coords == point.coords and stored == precision:
        return {}
    return {"location": point, "location_precision": precision}


_SPACE_BEFORE_MARK = re.compile(r" ([,.;:!?])")


def _collapse(text: object) -> str:
    return " ".join(str(text or "").split())


def _comparable(text: object) -> str:
    """A text with its formatting taken out: Unicode NFKC, case folded, runs of whitespace
    (line breaks included) as one space, no space before punctuation. Two texts that agree
    on this differ in formatting only, which is not a change."""
    folded = unicodedata.normalize("NFKC", _collapse(text)).casefold()
    return _SPACE_BEFORE_MARK.sub(r"\1", folded)


def _clip(text: str, cap: int) -> str:
    return text if len(text) <= cap else text[: cap - 1].rstrip() + "…"


def _window(text: str, begin: int, end: int, context: int, cap: int) -> str:
    """text[begin:end] plus `context` characters after it (to a word end), at most `cap`
    characters, an ellipsis where text was left out."""
    stop = min(len(text), end + context)
    if stop < len(text):
        space = text.rfind(" ", end, stop)
        if space > end:
            stop = space
    lead = "…" if begin else ""
    piece = text[begin:stop].rstrip()
    trail = "…" if stop < len(text) else ""
    if len(lead) + len(piece) + len(trail) > cap:
        piece = piece[: max(cap - len(lead) - 1, 0)].rstrip()
        trail = "…"
    return lead + piece + trail


def _text_excerpts(old: object, new: object) -> tuple[str, str]:
    """The part of a long text that changed, old and new, with a little unchanged text around
    it: the common start and end are cut (compared without case, and without a space before
    punctuation, which _comparable does not count either), the rest is kept with
    LISTING_CHANGE_TEXT_CONTEXT characters on each side, each side at most
    LISTING_CHANGE_TEXT_MAX characters. "…" marks what was left out."""
    cap = max(int(settings.LISTING_CHANGE_TEXT_MAX), 10)
    context = max(int(settings.LISTING_CHANGE_TEXT_CONTEXT), 0)
    a = _SPACE_BEFORE_MARK.sub(r"\1", _collapse(old))
    b = _SPACE_BEFORE_MARK.sub(r"\1", _collapse(new))
    shortest = min(len(a), len(b))
    start = 0
    while start < shortest and a[start].casefold() == b[start].casefold():
        start += 1
    tail = 0
    while tail < shortest - start and a[-1 - tail].casefold() == b[-1 - tail].casefold():
        tail += 1
    begin = max(0, start - context)
    if begin:
        # Start at a word: the texts agree up to `start`, so a space there is in both.
        space = a.find(" ", begin, start)
        if space != -1:
            begin = space + 1
    return (
        _window(a, begin, len(a) - tail, context, cap),
        _window(b, begin, len(b) - tail, context, cap),
    )


def _short_text(value: object) -> str:
    return _clip(_collapse(value), max(int(settings.LISTING_CHANGE_TEXT_MAX), 10))


def _measure(unit: str) -> Callable[[Any], str]:
    """A 2-place Decimal as Lithuanian text with its unit: Decimal("120.50") -> "120,5 m²"."""

    def shown(value: Any) -> str:
        if value is None:
            return ""
        number = format(Decimal(value).normalize(), "f").replace(".", ",")
        return f"{number} {unit}"

    return shown


def _whole(value: Any) -> str:
    return "" if value is None else str(value)


def _yes_no(value: Any) -> str:
    return "taip" if value else "ne"


def _choice_label(choices: type) -> Callable[[Any], str]:
    """A choice code as its Lithuanian label ("house_plot" -> "Namų valda"); "" stays ""; a code
    the choices do not know is shown as itself."""
    labels = dict(choices.choices)

    def shown(value: Any) -> str:
        return str(labels.get(value, value or ""))

    return shown


def _utility_labels(codes: Any) -> str:
    labels = dict(Listing.Utility.choices)
    ordered = sorted(set(codes or []), key=lambda c: UTILITIES.index(c) if c in UTILITIES else 99)
    return ", ".join(str(labels.get(code, code)) for code in ordered)


# column -> (what two values are compared by, how a value is written into the row). The text
# columns compare by _comparable; a description's value is the changed excerpt (_changes).
CHANGE_LOG_FIELDS: dict[str, tuple[Callable[[Any], Any], Callable[[Any], str]]] = {
    "title": (_comparable, _short_text),
    "description": (_comparable, _short_text),
    "area_sqm": (_decimal, _measure("m²")),
    "plot_area_ares": (_decimal, _measure("a")),
    "rooms": (lambda v: v, _whole),
    "year_built": (lambda v: v, _whole),
    "address_raw": (_comparable, _short_text),
    "photo_urls": (lambda v: len(v or []), lambda v: str(len(v or []))),
    "is_reserved": (bool, _yes_no),
    "land_purpose": (lambda v: v or "", _choice_label(Listing.LandPurpose)),
    "utilities": (lambda v: frozenset(v or []), _utility_labels),
    "property_type": (lambda v: v or "", _choice_label(Listing.PropertyType)),
}


def _old_values(row: Listing) -> dict[str, Any]:
    """The stored values to compare a sighting with. Reserved, land purpose and utilities are
    read from the stored raw_data with today's mapping, not from their columns: a column that
    was never filled (written before it existed, not backfilled) or a better mapping is not a
    seller's change. Land purpose and utilities are left out when the stored raw_data never
    had them (the spider did not read the field then), for the same reason."""
    old: dict[str, Any] = {name: getattr(row, name) for name in CHANGE_LOG_FIELDS}
    old["description"] = row.description_raw
    raw = row.raw_data
    old["is_reserved"] = reserved_from_raw(raw)
    if isinstance(raw, dict) and str(raw.get("land_purpose") or "").strip():
        old["land_purpose"] = land_purpose_from_raw(raw)
    else:
        del old["land_purpose"]
    if has_structured_features(raw):
        old["utilities"] = utilities_from_raw(raw)
    else:
        del old["utilities"]
    return old


def _window_open(name: str) -> bool:
    """Whether today is on or before the date in setting `name`. Closed when it is empty, past,
    or not an ISO date (logged): then the rules of _changes outside the window alone decide."""
    until = str(getattr(settings, name, "") or "").strip()
    if not until:
        return False
    try:
        last_day = date.fromisoformat(until)
    except ValueError:
        logger.warning("%s is not an ISO date: %r; rule off", name, until)
        return False
    return timezone.localdate() <= last_day


def _rollout_window_open() -> bool:
    return _window_open("SIGNATURE_ROLLOUT_QUIET_UNTIL")


def _short_cuts(before: object, after: object) -> bool:
    return only_short_cuts(
        str(before or ""),
        str(after or ""),
        max_run_words=int(settings.SIGNATURE_ROLLOUT_MAX_CUT_WORDS),
        max_share=float(settings.SIGNATURE_ROLLOUT_MAX_CUT_SHARE),
    )


def _rollout_quiet(before: object, after: object) -> bool:
    """Whether, inside the signature rollout window, a description difference is the parser's:
    the sighting only lost a few short runs of words (signature.only_short_cuts), the shape of
    a contact line the spiders now cut whole by its number while the scrubbed stored text kept
    a leftover nobody can recognise."""
    return _rollout_window_open() and _short_cuts(before, after)


def _retired_rule_quiet(stored: str, before: str, after: str) -> bool:
    """Whether, inside the signature rollout window, the sighting brings back what the retired
    whole-line call-me rule cut (signature.back_from_retired_rule; the rule is kept, retired,
    in signature.py until SIGNATURE_ROLLOUT_QUIET_UNTIL): the parser's change, not the
    seller's. Against the stored text, or the stored text less what today's filter cuts from
    it (`before`). A call-me sentence coming back is quiet until SIGNATURE_ROLLOUT_QUIET_UNTIL;
    whole lines coming back, which a seller's added line looks like, only until the shorter
    SIGNATURE_RETIRED_LINES_QUIET_UNTIL."""
    call_me_sentences = _rollout_window_open()
    whole_lines = _window_open("SIGNATURE_RETIRED_LINES_QUIET_UNTIL")
    if not (call_me_sentences or whole_lines):
        return False
    return any(
        back_from_retired_rule(
            old,
            after,
            stored=stored,
            max_run_words=int(settings.SIGNATURE_ROLLOUT_MAX_CUT_WORDS),
            max_share=float(settings.SIGNATURE_ROLLOUT_MAX_CUT_SHARE),
            call_me_sentences=call_me_sentences,
            whole_lines=whole_lines,
        )
        for old in (stored, before)
    )


def _changes(row: Listing, new: Mapping[str, Any]) -> list[tuple[str, str, str]]:
    """(column, old text, new text) for each CHANGE_LOG_FIELDS column the sighting changes.

    Price is not here: PriceChange records it. Only columns the sighting carries are compared.
    Texts (title, description, address) compare without formatting (_comparable: case,
    whitespace, a space before punctuation); areas compare as 2-place Decimals; photos by
    count; utilities as a set. Values are short readable text: "120,5 m²", "12,01 a", "4",
    "1998", photo counts "5" and "8", "taip"/"ne" for reserved, the Lithuanian label of a land
    purpose or property type, utility labels joined by ", ", "" for nothing. A long text is
    cut to LISTING_CHANGE_TEXT_MAX; a description keeps the part around what changed.

    The stored description is compared without the signature lines the scrapers' filter now
    cuts and the sighting no longer has (signature.without_cut_signature): that difference is
    the parser's, not the seller's, so it is no change, and next to a real edit the row shows
    the edit only. Two texts that are equal once the filter has read both (strip_signature)
    are no change either: a piece it cuts may be on the incoming side. Until
    SIGNATURE_ROLLOUT_QUIET_UNTIL a description that still differs only by a few short deleted
    runs of words is the parser's change too (_rollout_quiet), and so is one that brings back
    what the retired whole-line call-me rule cut (_retired_rule_quiet)."""
    old = _old_values(row)
    stored_description = old.get("description")
    if "description" in new:
        old["description"] = without_cut_signature(old["description"], new["description"])
    found: list[tuple[str, str, str]] = []
    for name, (compared, shown) in CHANGE_LOG_FIELDS.items():
        if name not in new or name not in old:
            continue
        before, after = old[name], new[name]
        if compared(before) == compared(after):
            continue
        # A piece the filter cuts is the parser's whichever text has it. The page side keeps a
        # line that only reads like a scrubbed contact line ("... suteiksiu telefonu.", no
        # number on the page), the stored-side reading cuts it: `scrub_descriptions` takes it
        # out of a stored text and the next sighting brings it back. Not the seller's change.
        if name == "description" and compared(
            strip_signature(str(stored_description or ""))
        ) == compared(strip_signature(str(after or ""))):
            continue
        # Against the text with the recognised signature out, or as stored: the stored-side
        # reading of a text joined with spaces can cut more than the page did.
        if name == "description" and (
            _rollout_quiet(before, after) or _rollout_quiet(stored_description, after)
        ):
            continue
        # The retired whole-line rule cut facts on 28 Nov; the next sighting brings them back.
        if name == "description" and _retired_rule_quiet(
            str(stored_description or ""), str(before or ""), str(after or "")
        ):
            continue
        if name == "description":
            found.append((name, *_text_excerpts(before, after)))
        else:
            found.append((name, shown(before), shown(after)))
    return found


def _record_changes(
    listing: Listing, changes: list[tuple[str, str, str]], now: datetime, run_id: int | None
) -> None:
    if not changes:
        return
    run = _run(run_id)
    ListingChange.objects.bulk_create(
        ListingChange(
            listing=listing,
            field=name,
            old_value=before,
            new_value=after,
            changed_at=now,
            scrape_run=run,
        )
        for name, before, after in changes
    )


def _existing(fields: Mapping[str, Any], *, lock: bool = True) -> Listing | None:
    """The stored row for this ad, locked for the rest of the transaction (`lock=False`: a
    plain read, for counting).

    An id-less ad used to be keyed by a digest of its whole URL; normalize.stable_source_id
    now digests the path only. Such a row is found once by its old id and moved to the new
    one, so the change of rule does not make a second row for the same ad."""
    rows = Listing.objects.select_for_update() if lock else Listing.objects.all()
    row = rows.filter(source=fields["source"], source_id=fields["source_id"]).first()
    if row is not None:
        return row
    legacy = legacy_source_id(fields["source_url"])
    if legacy == fields["source_id"]:
        return None
    row = rows.filter(source=fields["source"], source_id=legacy).first()
    if row is not None and lock:
        logger.info("Listing %s: source id %s -> %s", row.pk, legacy, fields["source_id"])
    return row


def _run(run_id: int | None) -> ScrapeRun | None:
    """The run to credit a price change to. An id that names no row is ignored (a foreign
    key to nothing would fail the whole save at commit)."""
    if not run_id:
        return None
    return ScrapeRun.objects.filter(pk=run_id).first()


def _record_price(
    listing: Listing,
    old: Decimal | None,
    new: Decimal | None,
    now: datetime,
    run_id: int | None,
) -> PriceChange:
    return PriceChange.objects.create(
        listing=listing,
        old_price=old,
        new_price=new,
        currency=listing.currency,
        changed_at=now,
        scrape_run=_run(run_id),
    )


def save_scraped(fields: Mapping[str, Any], *, run_id: int | None) -> tuple[Listing, Outcome]:
    """Save one scraped ad and say what happened: "created", "updated" or "unchanged".

    `fields` are Listing column names (SCRAPED_FIELDS), values already normalised (the
    scrapers' NormalizePipeline). A column left out was not read: a held row keeps it (see
    the module docstring). `run_id` is the ScrapeRun the crawl is filling in, or None for a
    hand-started crawl. Raises ValueError for a field dict that breaks the contract."""
    _check(fields)
    data = dict(fields)
    for name in _DECIMAL_FIELDS:
        if name in data:
            data[name] = _decimal(data[name])
    price_read = "price" in data
    description_read = "description_raw" in data
    raw_description = data.pop("description_raw", "") or ""
    # What the change log compares: the scraped columns, the portal's text as "description".
    sighted = {**data, "description": raw_description} if description_read else data
    now = timezone.now()

    with transaction.atomic():
        row = _existing(data)
        sighting = _sighting(data, now)
        pin = _pin(row, data)
        quiet = _quiet_changes(row, data) if row is not None else {}

        # Same content, price, unhashed tracked columns, quiet columns and pin as the stored,
        # active row: only record the sighting. An inactive row always takes the write path,
        # so its return shows as an update.
        if (
            row is not None
            and row.is_active
            and row.content_hash == data["content_hash"]
            and (not price_read or _decimal(row.price) == data["price"])
            and row.source_id == data["source_id"]
            and not _unhashed_differs(row, data)
            and not quiet
            and not pin
        ):
            Listing.objects.filter(pk=row.pk).update(**sighting)
            for name, value in sighting.items():
                setattr(row, name, value)
            return row, "unchanged"

        # What the change log records, read before the row takes the new values.
        logged = _changes(row, sighted) if row is not None else []
        # `description` is what readers see. Keep the AI-cleaned text across re-scrapes as
        # long as the portal's text is unchanged, or changed in a way the change log does not
        # count as the seller's (formatting, a signature the scrapers' filter now cuts: see
        # _changes); otherwise show the new raw text and drop the stale clean version.
        description_logged = any(name == "description" for name, _, _ in logged)
        clean_is_current = (
            row is not None
            and bool(row.description_clean)
            and (
                row.description_raw == raw_description
                or (description_read and not description_logged)
            )
        )
        text = {"description_raw": raw_description}
        if not clean_is_current:
            text["description"] = raw_description
            text["description_clean"] = ""
        if row is not None and not description_read:
            text = {}  # not read: the portal's text and the AI-cleaned one stay as stored
        # The pin is written as _pin decided, never straight from the sighting.
        scraped = {k: v for k, v in data.items() if k not in ("location", "location_precision")}

        if row is None:
            listing = Listing(**{**scraped, **pin, **text, **sighting})
            listing.save()
            if listing.price is not None:
                _record_price(listing, None, listing.price, now, run_id)
            return listing, "created"

        old_price = _decimal(row.price)
        price_changed = price_read and old_price != data["price"]
        changes = {**scraped, **pin, **text, **sighting}
        if price_changed:
            changes["previous_price"] = old_price
            changes["price_changed_at"] = now
        for name, value in changes.items():
            setattr(row, name, value)
        # update_fields: only the scraped columns (plus the derived price per m²) are
        # written, so the rest of the row is never overwritten from a stale read.
        row.save(update_fields=[*changes, "price_per_sqm"])
        if price_changed:
            _record_price(row, old_price, data["price"], now, run_id)
        _record_changes(row, logged, now, run_id)
        return row, "updated"


def switch_off_sold(
    *, source: str, source_id: str, source_url: str
) -> tuple[Listing | None, SoldOutcome]:
    """Record that the portal now marks this ad sold, and say what happened.

    "switched_off": the held row was active; it is now inactive, reason "stale", with
    `inactive_since` set. Only those three columns are written, by `update()`: no signal runs,
    `last_seen_at` keeps the last for-sale sighting, and the price history, the owner's marks
    and notes are not touched. "already_inactive": the row was off already (for this or any
    other reason, the owner's "manual" included) and stays exactly as it is. "not_held": no
    row; nothing is created. The row is found as save_scraped finds it (an id-less ad's old
    URL digest included). Raises ValueError for a blank part of the identity."""
    identity = {"source": source, "source_id": source_id, "source_url": source_url}
    blank = [name for name, value in identity.items() if not value]
    if blank:
        raise ValueError(f"switch_off_sold is missing: {blank}")

    with transaction.atomic():
        row = _existing(identity)
        if row is None:
            return None, "not_held"
        if not row.is_active:
            return row, "already_inactive"
        changes = {
            "is_active": False,
            "inactive_since": timezone.now(),
            "inactive_reason": Listing.InactiveReason.STALE,
        }
        Listing.objects.filter(pk=row.pk).update(**changes)
        for name, value in changes.items():
            setattr(row, name, value)
        return row, "switched_off"


def sold_guard_trips(at_risk: int, active: int) -> bool:
    """Whether switching off `at_risk` active rows, out of `active` active rows in scope, looks
    like a broken marker: at least SOLD_GUARD_MIN_COUNT of them and more than
    SOLD_GUARD_MAX_SHARE of the scope. Exactly the share is not more than it."""
    if at_risk < settings.SOLD_GUARD_MIN_COUNT:
        return False
    return at_risk > settings.SOLD_GUARD_MAX_SHARE * max(active, at_risk)


def _at_risk(identities: Sequence[Mapping[str, str]]) -> list[Mapping[str, str]]:
    """The identities whose held row is active now: the ones a settle would switch off."""
    risky = []
    for identity in identities:
        row = _existing(identity, lock=False)
        if row is not None and row.is_active:
            risky.append(identity)
    return risky


def settle_sold(identities: Sequence[Mapping[str, str]], *, property_type: str = "") -> dict:
    """Apply one finished crawl's sold sightings, unless the mass-sold guard trips.

    `identities` are the (source, source_id, source_url) of the ads the crawl saw marked sold.
    The guard measures the harm, not the feed: of those, the ones whose held row is active now
    are "at risk"; the scope is the source's active rows of `property_type` (the run's target;
    every type when it is ""), the same scope removed-ad detection judges a run on. Sightings of
    ads not held, or held inactive, harm nothing, so a feed that keeps long-sold ads online is
    an ordinary run however many it shows.

    Tripped (for any source of the crawl): nothing is switched off, a warning names the
    numbers, and the result says `applied: False, reason: "guard"`; the caller makes the run
    show it. Otherwise every identity goes through switch_off_sold, each in its own
    transaction; the counts per outcome are returned."""
    by_source: dict[str, list[Mapping[str, str]]] = {}
    for identity in identities:
        by_source.setdefault(identity["source"], []).append(identity)

    at_risk = active = 0
    tripped = False
    for source, sightings in by_source.items():
        risky = len(_at_risk(sightings))
        scope = Listing.objects.filter(source=source, is_active=True)
        if property_type:
            scope = scope.filter(property_type=property_type)
        held = scope.count()
        at_risk, active = at_risk + risky, active + held
        if sold_guard_trips(risky, held):
            tripped = True
            logger.warning(
                "Mass-sold guard: %d of %d active %s ads of %s are marked sold (more than "
                "%.0f%%, at least %d); the marker is taken for broken and nothing is switched off",
                risky,
                held,
                property_type or "held",
                source,
                settings.SOLD_GUARD_MAX_SHARE * 100,
                settings.SOLD_GUARD_MIN_COUNT,
            )

    result: dict[str, Any] = {
        "sold": len(identities),
        "at_risk": at_risk,
        "active": active,
        "applied": False,
    }
    if tripped:
        return {**result, "reason": "guard"}
    outcomes: Counter[str] = Counter()
    for identity in identities:
        _, outcome = switch_off_sold(
            source=identity["source"],
            source_id=identity["source_id"],
            source_url=identity["source_url"],
        )
        outcomes[outcome] += 1
    return {
        **result,
        "applied": True,
        "reason": "applied",
        **{name: outcomes[name] for name in ("switched_off", "already_inactive", "not_held")},
    }
