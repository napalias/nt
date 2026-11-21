"""CSV export of the list, mounted at /api/export/.

`GET /api/export/listings.csv` takes the parameters the list takes (view, filters, saved
filter, sort; `page` and `page_size` are ignored) and answers with every matching property up
to `settings.EXPORT_CSV_MAX_ROWS`, one row per property, in the list's own order.

It does not build its own query: it imports the list's code from `feed.py` (resolve_context,
feed_queryset, view_q and, private there but imported as it is, `_ordered`, `_rows` and
`_HEAVY_FIELDS`), so a filter that changes the list changes the file the same way.

Made for a spreadsheet program with Lithuanian settings: UTF-8 with a byte-order mark (Excel
reads it as UTF-8 only then), semicolon as the separator (the list separator where the decimal
sign is a comma), decimal comma, dates as YYYY-MM-DD, CRLF line ends. No photos, description
text or contact details. Free text that could be read as a formula gets a leading apostrophe.

The queries are fixed in number: the rows are read at once (capped), then written one at a
time. Writing is streamed, so the browser starts the download while the rows are formatted.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Iterator
from datetime import datetime
from decimal import Decimal

from django.conf import settings
from django.http import StreamingHttpResponse
from django.utils import timezone
from ninja import Query, Router

from apps.listings.models import Listing
from apps.personal.facts import annotate_price_facts
from apps.personal.feed import (
    _HEAVY_FIELDS,
    _ordered,
    _rows,
    feed_queryset,
    resolve_context,
    view_q,
)
from apps.personal.schemas import ErrorOut, FeedFilters

router = Router(tags=["export"])

DELIMITER = ";"
BOM = "﻿"
# A cell starting with one of these may be read as a formula (tab and carriage return are on
# OWASP's list too).
_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")

# Header texts, in column order. The row builder below must produce the same order.
HEADERS = [
    "Pavadinimas",
    "Kaina, €",
    "Kaina už m² (sklypams už arą), €",
    "Gyvenamasis plotas, m²",
    "Sklypo plotas, a",
    "Kambariai",
    "Statybos metai",
    "Tipas",
    "Vietovė",
    "Adresas",
    "Atstumas nuo namų, km",
    "Pirmą kartą matytas",
    "Dienos rinkoje",
    "Kainos sumažinimai",
    "Rezervuotas",
    "Etapas",
    "Apžiūros data",
    "Mėgstamas",
    "Pastaba",
    "Raktažodžių įvertis",
    "Aktualus",
    "Portalas",
    "Nuoroda į skelbimą",
    "Nuoroda programoje",
]


def _guard(text: str) -> str:
    """Free text that starts like a formula gets a leading apostrophe, so a spreadsheet shows
    it as text. Applied to text columns only: numbers are formatted here, never from a
    seller's words, so a negative keyword score stays a number."""
    return "'" + text if text.startswith(_FORMULA_START) else text


def _number(value: float | Decimal | int | None, places: int = 2) -> str:
    """Decimal comma, at most `places` decimals, no thousands separator, "" for none."""
    if value is None:
        return ""
    text = f"{Decimal(str(value)):.{places}f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text.replace(".", ",")


def _date(value: datetime | None) -> str:
    """YYYY-MM-DD in Lithuanian time (the calendar day the owner saw it on)."""
    return timezone.localtime(value).date().isoformat() if value else ""


def _yes(flag: bool) -> str:
    return "Taip" if flag else "Ne"


def _place(city: str, municipality: str) -> str:
    """ "Kretinga, Kretingos r. sav." without repeating a part the two share."""
    return ", ".join(part for part in (city, "" if municipality == city else municipality) if part)


def _price_per_unit(row: dict) -> str:
    """€ per m² for a house, € per are for a plot (the unit the portals quote land in)."""
    price, plot = row["price"], row["plot_area_ares"]
    if row["property_type"] == Listing.PropertyType.PLOT:
        return _number(price / plot) if price is not None and plot else ""
    return _number(row["price_per_sqm"])


def _line(row: dict) -> list[str]:
    """One property as the cells of a CSV line."""
    primary = row["sources"][0]  # the representative's own portal comes first
    portals = ", ".join(dict.fromkeys(s.source_label for s in row["sources"]))
    distance = row["home_distance_m"]
    viewing = row["viewing_at"]
    return [
        _guard(row["title"]),
        _number(row["price"]),
        _price_per_unit(row),
        _number(row["area_sqm"]),
        _number(row["plot_area_ares"]),
        _number(row["rooms"], 0),
        _number(row["year_built"], 0),
        Listing.PropertyType(row["property_type"]).label
        if row["property_type"] in Listing.PropertyType.values
        else _guard(row["property_type"]),
        _guard(_place(row["city"], row["municipality"])),
        _guard(row["address_raw"]),
        _number(distance / 1000, 1) if distance is not None else "",
        _date(row["first_seen_at"]),
        _number(row["days_on_market"], 0),
        _number(row["price_drop_count"], 0),
        _yes(row["is_reserved"]),
        row["stage_label"],
        _date(viewing),
        _yes(row["is_favourite"]),
        _guard(row["note"]),
        _number(row["keyword_score"]),
        _yes(row["is_active"]),
        _guard(portals),
        _guard(primary.source_url),
        f"{settings.APP_BASE_URL.rstrip('/')}/listings/{row['id']}",
    ]


def _stream(rows: list[dict], capped: bool, cap: int) -> Iterator[bytes]:
    """The file, one encoded chunk per line (the BOM rides with the header)."""
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, delimiter=DELIMITER, lineterminator="\r\n")

    def emit(cells: list[str]) -> bytes:
        buffer.seek(0)
        buffer.truncate()
        writer.writerow(cells)
        return buffer.getvalue().encode("utf-8")

    yield BOM.encode("utf-8") + emit(HEADERS)
    for row in rows:
        yield emit(_line(row))
    if capped:
        yield emit([f"Eksportuota pirmos {cap} eilučių, atitinka daugiau. Susiaurinkite filtrus."])


@router.get("/listings.csv", response={422: ErrorOut})
def export_listings(request, params: Query[FeedFilters]):
    """The list as a spreadsheet file. Same parameters as GET /api/listings/ (a page number is
    ignored: the file holds every match up to the row cap, with a last line saying when the
    cap was hit)."""
    ctx = resolve_context(params)  # raises the list's own 422s before any byte is sent
    cap = settings.EXPORT_CSV_MAX_ROWS
    ordered = _ordered(
        feed_queryset(params, ctx).filter(view_q(params.view, ctx)), params.sort, ctx
    )
    found = list(annotate_price_facts(ordered).defer(*_HEAVY_FIELDS)[: cap + 1])
    capped = len(found) > cap
    rows = _rows(found[:cap], ctx, photos=0)
    name = f"skelbimai-{timezone.localdate().isoformat()}.csv"
    response = StreamingHttpResponse(
        _stream(rows, capped, cap), content_type="text/csv; charset=utf-8"
    )
    response["Content-Disposition"] = f'attachment; filename="{name}"'
    response["Cache-Control"] = "no-store"
    return response


__all__ = ["HEADERS", "router"]
