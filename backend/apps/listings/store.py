"""The database side of saving one scraped ad: upsert the Listing, record the sighting, and
write the price history. The scrapers' DjangoWritePipeline only builds the field dict and
calls save_scraped(); everything that decides what a row becomes lives here, next to the
models, where it runs against a real test database.

Rules:
- An ad is one row per (source, source_id). Rows are never deleted.
- Every sighting sets last_seen_at, scraped_at and makes the row active again (missed_scans,
  inactive_since and inactive_reason reset): an ad that comes back is active.
- Every observed price is a PriceChange row: the first one on create, then one per change
  (a price appearing or disappearing counts). The old price is never overwritten silently.
- Only the scraped columns are written (SCRAPED_FIELDS). The owner's marks, keyword scores,
  validity-check results and anything else on the row are left alone.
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
from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Literal

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.listings.models import Listing, PriceChange, ScrapeRun
from apps.listings.normalize import legacy_source_id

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
    scrapers' NormalizePipeline). `run_id` is the ScrapeRun the crawl is filling in, or None
    for a hand-started crawl. Raises ValueError for a field dict that breaks the contract."""
    _check(fields)
    data = dict(fields)
    for name in _DECIMAL_FIELDS:
        if name in data:
            data[name] = _decimal(data[name])
    data.setdefault("price", None)
    raw_description = data.pop("description_raw", "") or ""
    now = timezone.now()

    with transaction.atomic():
        row = _existing(data)
        sighting = _sighting(data, now)

        # Same content and price as the stored, active row: only record the sighting.
        # An inactive row always takes the write path, so its return shows as an update.
        if (
            row is not None
            and row.is_active
            and row.content_hash == data["content_hash"]
            and _decimal(row.price) == data["price"]
            and row.source_id == data["source_id"]
        ):
            Listing.objects.filter(pk=row.pk).update(**sighting)
            for name, value in sighting.items():
                setattr(row, name, value)
            return row, "unchanged"

        # `description` is what readers see. Keep the AI-cleaned text across re-scrapes as
        # long as the portal's text is unchanged; otherwise show the new raw text and drop
        # the stale clean version.
        clean_is_current = (
            row is not None
            and bool(row.description_clean)
            and row.description_raw == raw_description
        )
        text = {"description_raw": raw_description}
        if not clean_is_current:
            text["description"] = raw_description
            text["description_clean"] = ""

        if row is None:
            listing = Listing(**{**data, **text, **sighting})
            listing.save()
            if listing.price is not None:
                _record_price(listing, None, listing.price, now, run_id)
            return listing, "created"

        old_price = _decimal(row.price)
        changes = {**data, **text, **sighting}
        if old_price != data["price"]:
            changes["previous_price"] = old_price
            changes["price_changed_at"] = now
        for name, value in changes.items():
            setattr(row, name, value)
        # update_fields: only the scraped columns (plus the derived price per m²) are
        # written, so the rest of the row is never overwritten from a stale read.
        row.save(update_fields=[*changes, "price_per_sqm"])
        if old_price != data["price"]:
            _record_price(row, old_price, data["price"], now, run_id)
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
