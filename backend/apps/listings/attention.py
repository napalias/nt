"""The needs-attention queue (item 19): what only the owner can fix, and how a scan resumes.

When a crawl meets a CAPTCHA, a bot check or a login wall, the scrapers' human CAPTCHA
handler (scrapers/realestate_spiders/captcha.py) calls `open_for_block`. That opens, or
refreshes, the one open AttentionItem of that source and kind (never a pile of rows), tells
the owner once per item, and marks the source's browser session as needing a person.

The owner then solves it by hand in the source's browser profile (docs/BROWSER_SESSIONS.md)
and says so: `resolve` closes the item and queues `tasks.resume_after_attention`, which runs
the source again through the same profile. `dismiss` closes it without a scan. Nothing is
ever deleted.

Integration points with the parallel tasks (marked STAGE 2 below):
- notifications go through `_send`, Django's send_mail for now; T10's
  `apps.listings.channels.send` (e-mail and Telegram) replaces its body;
- `resume` queues `tasks.run_spider`, whose T7 version never skips a manual trigger.
"""

from __future__ import annotations

import logging

from django.conf import settings
from django.core.mail import send_mail
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.listings.models import AttentionItem, ScrapeRun, SourceState
from apps.listings.sources import get_source

logger = logging.getLogger(__name__)

FROM_EMAIL = "noreply@nt.local"
URL_MAX_LENGTH = AttentionItem._meta.get_field("url").max_length

K = AttentionItem.Kind
# Kinds a person clears in the source's browser profile.
SESSION_KINDS = frozenset({K.CAPTCHA, K.CHALLENGE, K.LOGIN})

# What happened, in the owner's words (Lithuanian, like the rest of the UI).
WHAT_HAPPENED: dict[str, str] = {
    K.CAPTCHA: "Svetainė parodė CAPTCHA patikrą.",
    K.CHALLENGE: "Svetainė parodė roboto patikrą (pvz. Cloudflare „Just a moment“).",
    K.LOGIN: "Svetainė prašo prisijungti.",
    K.ROBOTS: "robots.txt draudžia nuskaityti šį puslapį.",
    K.FORBIDDEN: "Svetainė atsako 403 (draudžiama).",
    K.RATE_LIMITED: "Svetainė atsako 429 (per dažnos užklausos).",
    K.FAILING: "Nuskaitymas nuolat nepavyksta.",
    K.OTHER: "Nuskaitymui reikia jūsų dėmesio.",
}

# What to do for kinds that a browser session does not clear.
OTHER_ACTIONS: dict[str, str] = {
    K.ROBOTS: (
        "Sustabdykite šaltinį arba registre (apps/listings/sources.py) nurodykite leidžiamą "
        "pradinį URL."
    ),
    K.FORBIDDEN: (
        "Atsidarykite puslapį savo naršyklėje. Jei ten veikia, sulėtinkite šaltinį registre."
    ),
    K.RATE_LIMITED: "Padidinkite šaltinio pauzę registre ir palaukite dieną.",
    K.FAILING: "Peržiūrėkite paskutinio nuskaitymo žurnalą puslapyje /scans.",
    K.OTHER: "Peržiūrėkite paskutinio nuskaitymo žurnalą puslapyje /scans.",
}


class InvalidTransition(ValueError):
    """Only an open item can be resolved or dismissed."""


def is_session_source(spider: str) -> bool:
    return spider in settings.BROWSER_SESSION_SOURCES


def session_command(spider: str) -> str:
    return f"pnpm session {spider}"


def source_label(spider: str) -> str:
    try:
        return get_source(spider).label
    except ValueError:
        return spider


def what_to_do(spider: str, kind: str, url: str = "") -> str:
    """The exact steps for the owner, including the local session browser address."""
    if kind in SESSION_KINDS and is_session_source(spider):
        return (
            f"1. Terminale paleiskite: {session_command(spider)}\n"
            f"2. Naršyklėje atsidarykite {settings.BROWSER_SESSION_VIEW_URL}\n"
            "3. Ten išspręskite patikrą arba prisijunkite patys (programa slaptažodžių "
            "nesaugo), tada uždarykite naršyklės langą.\n"
            "4. Čia paspauskite „Išspręsta“: šaltinis bus nuskaitytas iš naujo su ta pačia "
            "naršyklės sesija."
        )
    if kind in SESSION_KINDS:
        where = f" ({url})" if url else ""
        return (
            "Šis šaltinis nenaudoja naršyklės sesijos, todėl rankinis sprendimas nuskaitymui "
            f"nepadės. Atsidarykite puslapį{where} savo naršyklėje ir pažiūrėkite, kas rodoma. "
            "Jei šaltiniui reikia sesijos, įrašykite jį į BROWSER_SESSION_SOURCES "
            "(docs/BROWSER_SESSIONS.md); jei ne, paspauskite „Atmesti“."
        )
    return OTHER_ACTIONS.get(kind, OTHER_ACTIONS[K.OTHER])


def _clip(url: str) -> str:
    return url[:URL_MAX_LENGTH]


def open_item(
    spider: str, kind: str, url: str, run: ScrapeRun | None, message: str
) -> tuple[AttentionItem, bool]:
    """Open the one open item of this source and kind, or refresh it (last_seen_at, url,
    message, run). Returns (item, created). The owner is told once per item."""
    if kind not in AttentionItem.Kind.values:
        raise ValueError(f"Unknown attention kind {kind!r}; use {AttentionItem.Kind.values}")
    now = timezone.now()
    fields = {"url": _clip(url), "message": message, "last_seen_at": now}
    if run is not None:
        fields["scrape_run"] = run
    created = False
    with transaction.atomic():
        item = (
            AttentionItem.objects.select_for_update()
            .filter(spider=spider, kind=kind, status=AttentionItem.Status.OPEN)
            .first()
        )
        if item is None:
            try:
                with transaction.atomic():  # savepoint: a parallel opener may win the race
                    item = AttentionItem.objects.create(spider=spider, kind=kind, **fields)
                    created = True
            except IntegrityError:
                item = AttentionItem.objects.select_for_update().get(
                    spider=spider, kind=kind, status=AttentionItem.Status.OPEN
                )
        if not created:
            for name, value in fields.items():
                setattr(item, name, value)
            item.save(update_fields=list(fields))
    notify_item(item)
    return item, created


def _run_of(spider: str, run_id: int | None) -> ScrapeRun | None:
    """The crawl's ScrapeRun: the one run_spider made, else the newest running one (a
    hand-started crawl, whose row the scrapers' recorder made at spider_opened)."""
    runs = ScrapeRun.objects.filter(spider=spider)
    if run_id:
        run = runs.filter(pk=run_id).first()
        if run is not None:
            return run
    return runs.filter(status=ScrapeRun.Status.RUNNING).order_by("-started_at").first()


def open_for_block(spider: str, kind: str, url: str, run_id: int | None) -> AttentionItem:
    """Called by the scrapers' human CAPTCHA handler when a crawl meets a block."""
    message = f"{WHAT_HAPPENED.get(kind, WHAT_HAPPENED[K.OTHER])} Puslapis: {url}"
    item, _ = open_item(spider, kind, url, _run_of(spider, run_id), message)
    if kind in SESSION_KINDS and is_session_source(spider):
        record_session_status(spider, SourceState.Session.NEEDS_HUMAN)
    return item


def record_session_status(spider: str, status: str) -> None:
    """Write SourceState.session_status (T9 owns this field; T7's health.py does not)."""
    if status not in SourceState.Session.values:
        raise ValueError(f"Unknown session status {status!r}; use {SourceState.Session.values}")
    SourceState.objects.update_or_create(
        spider=spider,
        defaults={"session_status": status, "session_checked_at": timezone.now()},
    )


# --- Telling the owner ---------------------------------------------------------------------


def notification_text(item: AttentionItem) -> tuple[str, str]:
    label = source_label(item.spider)
    subject = f"[NT] {label}: reikia jūsų ({item.get_kind_display()})"
    lines = [
        f"Šaltinis: {label} ({item.spider})",
        f"Kas nutiko: {item.message}",
        "",
        "Ką daryti:",
        what_to_do(item.spider, item.kind, item.url),
        "",
        "Visi laukiantys dalykai: puslapis /scans (eilė „Reikia dėmesio“).",
    ]
    return subject, "\n".join(lines)


def _send(subject: str, text: str) -> bool:
    """Deliver one notification; True when at least one channel took it. Never raises.

    STAGE 2 (T10): replace the body with
        return "sent" in apps.listings.channels.send(subject, text).values()
    """
    try:
        send_mail(subject, text, FROM_EMAIL, [settings.NOTIFY_EMAIL])
    except Exception:
        logger.warning("Attention notification failed: %s", subject, exc_info=True)
        return False
    return True


def notify_item(item: AttentionItem) -> bool:
    """Tell the owner about an item, at most once (`notified_at`). With no recipient set
    nothing is claimed, so the item is still sent once one is. A failed send is un-claimed
    and tried again the next time the item is refreshed."""
    if not settings.NOTIFY_EMAIL:  # STAGE 2 (T10): channels.send knows its own recipients
        return False
    now = timezone.now()
    claimed = AttentionItem.objects.filter(pk=item.pk, notified_at__isnull=True).update(
        notified_at=now
    )
    if not claimed:
        return False
    subject, text = notification_text(item)
    if not _send(subject, text):
        AttentionItem.objects.filter(pk=item.pk, notified_at=now).update(notified_at=None)
        return False
    item.notified_at = now
    return True


# --- The owner's answers -------------------------------------------------------------------


def _close(item: AttentionItem, status: str, note: str) -> AttentionItem:
    with transaction.atomic():
        locked = AttentionItem.objects.select_for_update().get(pk=item.pk)
        if locked.status != AttentionItem.Status.OPEN:
            raise InvalidTransition(f"Item {item.pk} is {locked.status}, not open")
        now = timezone.now()
        locked.status = status
        locked.resolved_at = now
        locked.resolution_note = note[: AttentionItem._meta.get_field("resolution_note").max_length]
        fields = ["status", "resolved_at", "resolution_note"]
        if status == AttentionItem.Status.RESOLVED:
            locked.resume_requested_at = now
            fields.append("resume_requested_at")
        locked.save(update_fields=fields)
    return locked


def resolve(item: AttentionItem, note: str = "") -> AttentionItem:
    """The owner solved it: close the item and queue the scan that resumes the source."""
    from apps.listings.tasks import resume_after_attention

    closed = _close(item, AttentionItem.Status.RESOLVED, note)
    transaction.on_commit(lambda: resume_after_attention.delay(closed.pk))
    return closed


def dismiss(item: AttentionItem, note: str = "") -> AttentionItem:
    """The owner does not want this fixed: close the item, queue nothing."""
    return _close(item, AttentionItem.Status.DISMISSED, note)


def resume(item_id: int) -> dict:
    """Body of tasks.resume_after_attention: run the item's source once more."""
    item = AttentionItem.objects.filter(pk=item_id).first()
    if item is None:
        return {"queued": False, "reason": "no such item"}
    if item.status != AttentionItem.Status.RESOLVED or item.resume_requested_at is None:
        return {"queued": False, "reason": f"item is {item.status}, not resolved"}
    try:
        source = get_source(item.spider)
    except ValueError:
        return {"queued": False, "reason": f"{item.spider} is not a registered source"}
    if not source.built:
        return {"queued": False, "reason": f"{item.spider} has no spider"}
    from apps.listings.tasks import run_spider

    # STAGE 2 (T7): run_spider never skips a manual trigger, even while the source backs off.
    run_spider.delay(item.spider, trigger=ScrapeRun.Trigger.MANUAL)
    logger.info("Resuming %s after attention item %s", item.spider, item.pk)
    return {"queued": True, "spider": item.spider}
