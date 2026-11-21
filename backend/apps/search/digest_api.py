"""The daily digest over HTTP, mounted at /api/digest/: which channels are set up and how the
last digests went, and a "send now" / preview button.

No secrets here, not even masked: only channel names, the hour and log rows whose error text
was scrubbed when it was stored (and is scrubbed again on the way out)."""

from __future__ import annotations

from datetime import datetime

from django.conf import settings
from ninja import Router, Schema

from apps.listings import channels
from apps.search.digest import send_digest
from apps.search.models import DigestLog

router = Router(tags=["digest"])

RECENT_LOGS = 10


class DigestLogOut(Schema):
    id: int
    channel: str
    status: str
    created_at: datetime
    listing_count: int
    error: str


class DigestStatusOut(Schema):
    channels: list[str]
    digest_hour: int
    max_ads: int
    recent: list[DigestLogOut]


class DigestSendIn(Schema):
    dry_run: bool = False
    force: bool = False


class DigestChannelOut(Schema):
    status: str
    new: int
    price_drops: int
    listed: int
    more: int
    error: str


class DigestSendOut(Schema):
    status: str
    dry_run: bool
    channels: dict[str, DigestChannelOut]
    preview: str = ""


@router.get("/status", response=DigestStatusOut)
def digest_status(request) -> dict:
    logs = DigestLog.objects.order_by("-created_at")[:RECENT_LOGS]
    return {
        "channels": channels.configured_channels(),
        "digest_hour": settings.DIGEST_HOUR,
        "max_ads": settings.DIGEST_MAX_ADS,
        "recent": [
            {
                "id": log.pk,
                "channel": log.channel,
                "status": log.status,
                "created_at": log.created_at,
                "listing_count": log.listing_count,
                "error": channels.scrub(log.error),
            }
            for log in logs
        ],
    }


@router.post("/send", response=DigestSendOut)
def digest_send(request, payload: DigestSendIn) -> dict:
    """Send the digest now (or, with dry_run, only build it and return the text). Runs inside
    the request: a few seconds at most (Telegram has a timeout)."""
    return send_digest(dry_run=payload.dry_run, force=payload.force)
