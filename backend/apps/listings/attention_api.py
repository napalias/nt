"""The needs-attention queue API (/api/attention/): what only the owner can fix.

Open items come first. `resolve` says "solved, carry on" and queues the scan that resumes
the source; `dismiss` closes an item without a scan. Nothing is ever deleted. The older
/api/scrapes/attention banner feed (apps/listings/api.py) is a different view (problem runs)
and stays as it is.
"""

from __future__ import annotations

from datetime import datetime

from django.conf import settings
from django.db.models import Case, IntegerField, Value, When
from django.shortcuts import get_object_or_404
from ninja import Router, Schema, Status
from ninja.errors import HttpError

from apps.listings import attention
from apps.listings.models import AttentionItem

router = Router(tags=["attention"])

STATUS_FILTERS = (*AttentionItem.Status.values, "all")


class AttentionItemOut(Schema):
    id: int
    spider: str
    source_label: str  # from the source registry
    # captcha | challenge | login | robots | forbidden | rate_limited | failing | mass_miss | other
    kind: str
    kind_label: str
    status: str  # open | resolved | dismissed
    status_label: str
    url: str  # the page that was blocked; "" if unknown
    message: str  # what happened
    what_to_do: str  # the exact steps, numbered lines
    session_source: bool  # the source scans through a browser profile
    session_command: str | None  # e.g. "pnpm session aruodas", for session sources only
    # The link that opens the blocked page in the live browser (/activity?spresti=<id>), for a
    # CAPTCHA, check or login of a session source only.
    session_url: str | None
    scrape_run_id: int | None
    created_at: datetime
    last_seen_at: datetime
    notified_at: datetime | None
    resolved_at: datetime | None
    resume_requested_at: datetime | None
    resolution_note: str


class ErrorOut(Schema):
    detail: str


def _out(item: AttentionItem) -> AttentionItemOut:
    session = attention.is_session_source(item.spider)
    usable = attention.solves_in_browser(item)
    return AttentionItemOut(
        id=item.pk,
        spider=item.spider,
        source_label=attention.source_label(item.spider),
        kind=item.kind,
        kind_label=item.get_kind_display(),
        status=item.status,
        status_label=item.get_status_display(),
        url=item.url,
        message=item.message,
        what_to_do=attention.steps_for(item),
        session_source=session,
        session_command=attention.session_command(item.spider) if usable else None,
        session_url=attention.solve_url(item) if usable else None,
        scrape_run_id=item.scrape_run_id,
        created_at=item.created_at,
        last_seen_at=item.last_seen_at,
        notified_at=item.notified_at,
        resolved_at=item.resolved_at,
        resume_requested_at=item.resume_requested_at,
        resolution_note=item.resolution_note,
    )


@router.get("/", response={200: list[AttentionItemOut], 422: ErrorOut})
def list_items(request, status: str = "all"):
    """Every item (or one status), open ones first, then the most recently seen."""
    if status not in STATUS_FILTERS:
        raise HttpError(422, f"status must be one of {', '.join(STATUS_FILTERS)}")
    qs = AttentionItem.objects.select_related("scrape_run")
    if status != "all":
        qs = qs.filter(status=status)
    qs = qs.annotate(
        open_first=Case(
            When(status=AttentionItem.Status.OPEN, then=Value(0)),
            default=Value(1),
            output_field=IntegerField(),
        )
    ).order_by("open_first", "-last_seen_at", "-pk")
    return [_out(item) for item in qs[: settings.ATTENTION_LIST_LIMIT]]


def _close(item_id: int, action, note: str):
    item = get_object_or_404(AttentionItem, pk=item_id)
    try:
        closed = action(item, note)
    except attention.InvalidTransition as exc:
        return Status(409, ErrorOut(detail=str(exc)))
    return Status(200, _out(closed))


# The note is an optional query parameter, so a bare POST (no body) works from any button.
@router.post("/{item_id}/resolve", response={200: AttentionItemOut, 404: ErrorOut, 409: ErrorOut})
def resolve_item(request, item_id: int, note: str = ""):
    """The owner solved it: close the item and queue the scan that resumes the source."""
    return _close(item_id, attention.resolve, note)


@router.post("/{item_id}/dismiss", response={200: AttentionItemOut, 404: ErrorOut, 409: ErrorOut})
def dismiss_item(request, item_id: int, note: str = ""):
    """Close the item without a scan."""
    return _close(item_id, attention.dismiss, note)
