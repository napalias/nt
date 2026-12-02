"""The needs-attention queue (item 19): what only the owner can fix, and how a scan resumes.

When a crawl meets a CAPTCHA, a bot check or a login wall, the scrapers' human CAPTCHA
handler (scrapers/realestate_spiders/captcha.py) calls `open_for_block`. That opens, or
refreshes, the one open AttentionItem of that source and kind (never a pile of rows), tells
the owner once per item, and marks the source's browser session as needing a person.

For a session source the crawl also opens the blocked page in the live browser
(apps/listings/live_browser.take_over_block), where the owner sees it on /activity. He solves
it by hand in the source's browser profile (docs/BROWSER_SESSIONS.md) and says so: `resolve`
(or closing that live browser session) closes the item and queues
`tasks.resume_after_attention`, which runs the source again through the same profile.
`dismiss` closes it without a scan; either closes a live browser session opened for the item.
Nothing is ever deleted.

The removed-ad guard (apps/listings/lifecycle.py) opens a `mass_miss` item through
`open_for_mass_miss` when it takes a complete scan for a broken one, and closes it through
`clear` (resolved, with a note, no scan queued) once the source's scans pass the guard again.

Notifications go through `apps.listings.channels.send` (e-mail and Telegram, T10). Source
health (`SourceState.health`, backoff, retries) stays apps/listings/health.py's (T7); this
module writes only the session fields of that row.
"""

from __future__ import annotations

import logging
from datetime import date

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.listings import channels
from apps.listings.models import AttentionItem, Listing, ScrapeRun, SourceState
from apps.listings.sources import get_source

logger = logging.getLogger(__name__)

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


def activity_url() -> str:
    """The activity page, where the live browser shows the source's profile (/activity)."""
    return f"{settings.APP_BASE_URL.rstrip('/')}/activity"


def solve_url(item: AttentionItem) -> str:
    """The link that opens this item's blocked page in the live browser: /activity reads
    `spresti` and presses "Spręsti naršyklėje" for the owner (a POST from the app's own page)."""
    return f"{activity_url()}?spresti={item.pk}"


def solves_in_browser(item: AttentionItem) -> bool:
    """A CAPTCHA, check or login wall of a source that scans through its browser profile:
    solving it in the live browser helps the next scan."""
    return item.kind in SESSION_KINDS and is_session_source(item.spider)


def source_label(spider: str) -> str:
    try:
        return get_source(spider).label
    except ValueError:
        return spider


def retire_command(spider: str, since: date | None, property_type: str = "") -> str:
    """The `retire_listings` command line for the owner, with the source (and type) filled in.
    With no date known, the date is a placeholder the owner must replace."""
    parts = [
        "docker compose exec backend python manage.py retire_listings",
        f"--source {spider}",
    ]
    if property_type:
        parts.append(f"--property-type {property_type}")
    parts.append(f"--not-seen-since {since.isoformat() if since else 'METAI-MĖNUO-DIENA'}")
    return " ".join(parts)


def _mass_miss_steps(spider: str, url: str, since: date | None, property_type: str) -> str:
    where = url or "šaltinio paieškos puslapį (adresas registre apps/listings/sources.py)"
    command = retire_command(spider, since, property_type)
    return (
        f"1. Atsidarykite {where} ir patikrinkite, ar ten rodomi skelbimai ir ar nuskaitymas "
        "juos randa (puslapis /scans). Pakeistas svetainės dizainas ar paieškos adresas atrodo "
        "lygiai taip pat: tada nieko neišjunkite, o pataisykite šaltinį.\n"
        "2. Jei nuskaitymas veikia, o nerasti skelbimai tiesiog seni ir už paieškos ploto "
        "ribų, išjunkite juos (niekas netrinama, o vėl rastas skelbimas įsijungia pats). "
        "Pirmiausia peržiūrėkite, kas būtų išjungta:\n"
        f"   {command} --dry-run\n"
        "   Jei sąraše tik seni skelbimai, paleiskite tą pačią komandą be --dry-run.\n"
        "3. Tada čia paspauskite „Sutvarkyta, nuskaityti“: šaltinis bus nuskaitytas iš naujo."
    )


def what_to_do(
    spider: str,
    kind: str,
    url: str = "",
    *,
    since: date | None = None,
    property_type: str = "",
) -> str:
    """The exact steps for the owner, including the local session browser address. `since`
    and `property_type` fill in a mass_miss item's `retire_listings` command."""
    if kind == K.MASS_MISS:
        return _mass_miss_steps(spider, url, since, property_type)
    if kind in SESSION_KINDS and is_session_source(spider):
        return (
            f"1. Atsidarykite {activity_url()}: gyvoje naršyklėje rodomas šio šaltinio "
            "profilis su užblokuotu puslapiu (jei ne, spauskite „Spręsti naršyklėje“).\n"
            "2. Ten išspręskite patikrą arba prisijunkite patys (programa slaptažodžių "
            "nesaugo).\n"
            "3. Paspauskite „Uždaryti“ arba „Sutvarkyta, nuskaityti“: šaltinis bus nuskaitytas iš "
            "naujo toje pačioje naršyklėje su ta pačia sesija."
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
    # Only a registry source can need the owner: a test spider or a mistyped name must never
    # put an item in the queue or send a message. Raises ValueError for an unknown name.
    get_source(spider)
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
        _take_over(item)
    return item


def _take_over(item: AttentionItem) -> None:
    """Open the blocked page in the live browser for the owner (apps/listings/live_browser.py).
    Best effort: the item and the message are what matter, so this never fails the block."""
    from apps.listings import live_browser

    try:
        live_browser.take_over_block(item)
    except Exception:
        logger.warning(
            "Could not open %s's blocked page in the live browser", item.spider, exc_info=True
        )


def open_for_mass_miss(
    run: ScrapeRun, active: int, unseen: int, max_share: float
) -> tuple[AttentionItem, bool]:
    """Called by the removed-ad guard when it counted nothing for a complete scan because most
    active ads of the scope were unseen. Opens or refreshes the one open mass_miss item of the
    source (the property types of one source share it) with the numbers and the run."""
    try:
        type_label = Listing.PropertyType(run.property_type).label
    except ValueError:
        type_label = run.property_type
    message = (
        f"Pilnas nuskaitymas #{run.pk} (tipas „{type_label}“) nerado {unseen} iš {active} "
        f"aktyvių skelbimų, daugiau nei {max_share:.0%}. Toks nuskaitymas laikomas sugedusiu, "
        "todėl nė vienam skelbimui nepraleidimas nepriskaičiuotas ir niekas neišjungta."
    )
    return open_item(run.spider, K.MASS_MISS, _start_url(run), run, message)


def _start_url(run: ScrapeRun) -> str:
    """The page the owner should open: the run's own start URL, else its target's first."""
    if run.start_url:
        return run.start_url
    try:
        return get_source(run.spider).target(run.property_type or None).start_urls[0]
    except ValueError:
        return ""


def retire_since(run: ScrapeRun | None) -> date | None:
    """The date to suggest for `retire_listings --not-seen-since`: the day the N-th newest
    complete, healthy scan of the run's scope started (N = INACTIVE_AFTER_MISSED_SCANS, the
    run itself counted first). An ad not sighted since that day missed at least those scans,
    the same evidence the lifecycle step wants before it switches an ad off."""
    if run is None or not run.property_type:
        return None
    starts = list(
        ScrapeRun.objects.filter(
            spider=run.spider,
            property_type=run.property_type,
            status=ScrapeRun.Status.OK,
            walk_complete=True,
            items_saved__gte=1,
            started_at__lte=run.started_at,
        )
        .order_by("-started_at")
        .values_list("started_at", flat=True)[: max(settings.INACTIVE_AFTER_MISSED_SCANS, 1)]
    )
    return timezone.localdate(starts[-1] if starts else run.started_at)


def steps_for(item: AttentionItem) -> str:
    """`what_to_do` for a stored item; a mass_miss item's command gets its run's date and
    property type."""
    if item.kind != K.MASS_MISS:
        return what_to_do(item.spider, item.kind, item.url)
    run = item.scrape_run
    return what_to_do(
        item.spider,
        item.kind,
        item.url,
        since=retire_since(run),
        property_type=run.property_type if run is not None else "",
    )


def record_session_status(spider: str, status: str) -> None:
    """Write SourceState.session_status (T9 owns this field; T7's health.py does not)."""
    if status not in SourceState.Session.values:
        raise ValueError(f"Unknown session status {status!r}; use {SourceState.Session.values}")
    get_source(spider)  # ValueError for a name that is not in the registry: no stray state row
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
        steps_for(item),
        "",
        *([f"Atidaryti naršyklėje: {solve_url(item)}", ""] if solves_in_browser(item) else []),
        f"Visi laukiantys dalykai: {activity_url()} (skiltis „Reikia jūsų“) ir puslapis /scans.",
    ]
    return subject, "\n".join(lines)


def _send(subject: str, text: str) -> bool:
    """Deliver one notification through every configured channel (e-mail, Telegram); True
    when at least one took it. channels.send never raises."""
    results = channels.send(subject, text)
    failed = {name: result for name, result in results.items() if result != "sent"}
    if failed:
        logger.warning("Attention notification not delivered everywhere: %s", failed)
    return "sent" in results.values()


def notify_item(item: AttentionItem) -> bool:
    """Tell the owner about an item, at most once (`notified_at`). With no channel configured
    nothing is claimed, so the item is still sent once one is. A send no channel took is
    un-claimed and tried again the next time the item is refreshed."""
    if not channels.configured_channels():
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


def _close(item: AttentionItem, status: str, note: str, *, resume: bool) -> AttentionItem:
    with transaction.atomic():
        locked = AttentionItem.objects.select_for_update().get(pk=item.pk)
        if locked.status != AttentionItem.Status.OPEN:
            raise InvalidTransition(f"Item {item.pk} is {locked.status}, not open")
        now = timezone.now()
        locked.status = status
        locked.resolved_at = now
        locked.resolution_note = note[: AttentionItem._meta.get_field("resolution_note").max_length]
        fields = ["status", "resolved_at", "resolution_note"]
        if resume:
            locked.resume_requested_at = now
            fields.append("resume_requested_at")
        locked.save(update_fields=fields)
    return locked


def resolve(item: AttentionItem, note: str = "") -> AttentionItem:
    """The owner solved it: close the item and queue the scan that resumes the source."""
    from apps.listings.tasks import resume_after_attention

    closed = _close(item, AttentionItem.Status.RESOLVED, note, resume=True)
    _close_live_browser(closed)
    transaction.on_commit(lambda: resume_after_attention.delay(closed.pk))
    return closed


def dismiss(item: AttentionItem, note: str = "") -> AttentionItem:
    """The owner does not want this fixed: close the item, queue nothing."""
    closed = _close(item, AttentionItem.Status.DISMISSED, note, resume=False)
    _close_live_browser(closed)
    return closed


def _close_live_browser(item: AttentionItem) -> None:
    """A live browser session opened for this item closes with it: the resume scan would
    otherwise wait behind it on the one screen."""
    from apps.listings import live_browser

    live_browser.close_for_item(item.pk)


def clear(item: AttentionItem, note: str) -> AttentionItem:
    """The problem went away by itself: close the item as resolved with a note that says so,
    and queue nothing (`resume_requested_at` stays empty, so `resume` refuses it as well)."""
    return _close(item, AttentionItem.Status.RESOLVED, note, resume=False)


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

    # A normal manual run: run_spider never skips a manual trigger, not even during a backoff,
    # and never retries a run that needs a person (health.retry_delay), so a source that is
    # still blocked asks again through a new attention item instead of being hammered.
    run_spider.delay(item.spider)
    logger.info("Resuming %s after attention item %s", item.spider, item.pk)
    return {"queued": True, "spider": item.spider}
