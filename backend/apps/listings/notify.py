"""Open scan problems, and the e-mail that tells the principal about them.

A source has an open problem while its last finished run shows one (a later good run
closes it). `/api/scrapes/attention` lists them all; the hourly `notify_scrape_problems`
task e-mails the ones that need a person:

- needs_human: a captcha, bot check, login wall or robots.txt ban
- blocked: nothing saved and the site said no (403/429)
- failed: the crawl crashed, timed out or was killed
- empty_twice: the last two finished runs both saved nothing

`partial` (saved some, with errors) is listed as a warning but never e-mailed.

Mail goes to settings.NOTIFY_EMAIL, at most once per source per 24 h, and each problem run
at most once; with no recipient set nothing is claimed, so the problem is still sent once
one is. Decision (principal, 2026-11-15): e-mail plus an attention banner on /scans.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

from django.conf import settings
from django.core.mail import send_mail
from django.db import transaction
from django.utils import timezone

from apps.listings import channels
from apps.listings.blocks import LABELS as BLOCK_KIND_LABELS
from apps.listings.blocks import BlockKind
from apps.listings.models import ScrapeRun
from apps.listings.sources import SOURCES, Source

logger = logging.getLogger(__name__)

THROTTLE = timedelta(hours=24)
FROM_EMAIL = "noreply@nt.local"


class ProblemKind(StrEnum):
    NEEDS_HUMAN = "needs_human"
    BLOCKED = "blocked"
    FAILED = "failed"
    EMPTY_TWICE = "empty_twice"
    PARTIAL = "partial"


NOTIFY_KINDS = frozenset(
    {ProblemKind.NEEDS_HUMAN, ProblemKind.BLOCKED, ProblemKind.FAILED, ProblemKind.EMPTY_TWICE}
)

# What a person does about each block kind. Spelled for the principal, not for code, in
# Lithuanian like the rest of the UI. Commands, paths and URLs stay verbatim.
BLOCK_ACTIONS: dict[BlockKind, str] = {
    BlockKind.CAPTCHA: (
        "Išspręskite captcha naršyklėje (sesija su žmogaus pagalba), tada paleiskite "
        "nuskaitymą iš naujo."
    ),
    BlockKind.CHALLENGE: (
        "Svetainė rodo roboto patikrą (Cloudflare ar panašią): vieną kartą ją praeikite "
        "naršyklėje; jei ji vis grįžta, pakeiskite šaltinio gavimo režimą registre."
    ),
    BlockKind.LOGIN: (
        "Svetainė prašo prisijungti: naršyklėje patikrinkite, ar šiems puslapiams reikia "
        "paskyros. Prisijungimo duomenų nesaugome, todėl jei reikia, šaltinį sustabdykite."
    ),
    BlockKind.ROBOTS: (
        "robots.txt draudžia pradinį URL: sustabdykite šaltinį arba registre "
        "(apps/listings/sources.py) nurodykite leidžiamą URL."
    ),
    BlockKind.FORBIDDEN: (
        "Svetainė atsako 403: atidarykite pradinį URL naršyklėje; jei ten veikia, sulėtinkite "
        "šaltinį arba pakeiskite jo gavimo režimą."
    ),
    BlockKind.RATE_LIMITED: (
        "Svetainė atsako 429 (per daug užklausų): registre padidinkite šaltinio pauzę ir "
        "palaukite parą."
    ),
}

# The problem kind in words, for the e-mail body (the API keeps the English enum value).
PROBLEM_LABELS: dict[ProblemKind, str] = {
    ProblemKind.NEEDS_HUMAN: "reikia žmogaus",
    ProblemKind.BLOCKED: "užblokuota",
    ProblemKind.FAILED: "nepavyko",
    ProblemKind.EMPTY_TWICE: "du kartus iš eilės nieko nerasta",
    ProblemKind.PARTIAL: "iš dalies",
}


@dataclass(frozen=True)
class Problem:
    source: Source
    kind: ProblemKind
    run: ScrapeRun  # the last finished run, which shows the problem

    @property
    def label(self) -> str:
        return self.source.label

    @property
    def notifies(self) -> bool:
        return self.kind in NOTIFY_KINDS

    @property
    def severity(self) -> str:
        return "error" if self.notifies else "warning"

    @property
    def what_to_do(self) -> str:
        if self.run.block_kind:
            return BLOCK_ACTIONS[BlockKind(self.run.block_kind)]
        if self.kind == ProblemKind.NEEDS_HUMAN:
            return "Nuskaitymas laukia žmogaus: atidarykite /scans ir sekite paleidimo žurnalą."
        if self.kind == ProblemKind.FAILED:
            reason = self.run.finish_reason or "priežastis neužfiksuota"
            return (
                f"Nuskaitymas nepavyko ({reason}): perskaitykite paleidimo žurnalo pabaigą, "
                "pataisykite nuskaitytuvą ar jo pradinį URL ir paleiskite iš naujo."
            )
        if self.kind == ProblemKind.EMPTY_TWICE:
            return (
                "Du paleidimai iš eilės nieko neišsaugojo: naršyklėje atidarykite pradinį URL "
                f"ir patikrinkite nuskaitytuvo selektorius (pnpm inspect {self.source.spider})."
            )
        if self.kind == ProblemKind.PARTIAL:
            return (
                "Kai kurie puslapiai nepavyko arba daug įrašų atmesta: peržiūrėkite paleidimo "
                "klaidas ir atmetimo priežastis."
            )
        # BLOCKED always carries a block kind (summarize_stats); this is an old row.
        return (
            "Svetainė užblokavo nuskaitymą: naršyklėje atidarykite pradinį URL ir "
            "pažiūrėkite kodėl."
        )


def _problem_of(latest: ScrapeRun, previous: ScrapeRun | None) -> ProblemKind | None:
    """The problem the last finished run shows (needs-human first), or None for a good run
    or a single empty one."""
    if latest.needs_human:
        return ProblemKind.NEEDS_HUMAN
    if latest.status == ScrapeRun.Status.BLOCKED:
        return ProblemKind.BLOCKED
    if latest.status == ScrapeRun.Status.FAILED:
        return ProblemKind.FAILED
    if latest.status == ScrapeRun.Status.EMPTY:
        empty_before = previous is not None and previous.status == ScrapeRun.Status.EMPTY
        return ProblemKind.EMPTY_TWICE if empty_before else None
    if latest.status == ScrapeRun.Status.PARTIAL:
        return ProblemKind.PARTIAL
    return None


def open_problems() -> list[Problem]:
    """One problem per registry source whose last finished run shows one, registry order.

    Running rows are skipped (the run before them still speaks); runs of spiders that are
    not in the registry are ignored."""
    problems = []
    for source in SOURCES:
        finished = list(
            ScrapeRun.objects.filter(spider=source.spider)
            .exclude(status=ScrapeRun.Status.RUNNING)
            .order_by("-started_at")[:2]
        )
        if not finished:
            continue
        latest, previous = finished[0], (finished[1] if len(finished) > 1 else None)
        kind = _problem_of(latest, previous)
        if kind is not None:
            problems.append(Problem(source=source, kind=kind, run=latest))
    return problems


def _recently_notified(spider: str, now: datetime) -> bool:
    return ScrapeRun.objects.filter(spider=spider, notified_at__gte=now - THROTTLE).exists()


def _body(problems: list[Problem]) -> str:
    lines = ["Šiems nuskaitymams reikia dėmesio:", ""]
    for p in problems:
        run = p.run
        detail = run.get_status_display()
        if run.block_kind:
            detail += f", {BLOCK_KIND_LABELS[BlockKind(run.block_kind)]}"
        lines += [
            f"{p.label} ({p.source.spider}): {PROBLEM_LABELS[p.kind]} [{detail}]",
            f"  Paskutinis paleidimas: {timezone.localtime(run.started_at):%Y-%m-%d %H:%M} "
            f"({run.get_trigger_display().lower()})",
        ]
        if run.start_url:
            lines.append(f"  Pradinis URL: {run.start_url}")
        lines += [f"  Ką daryti: {p.what_to_do}", ""]
    lines.append("Paleidimų informacija ir žurnalų pabaigos: puslapyje /scans. Kiekvienas šaltinis")
    lines.append("siunčiamas ne dažniau kaip kartą per parą.")
    return "\n".join(lines)


def send_problem_notifications(now: datetime | None = None) -> dict:
    """E-mail the open problems that need a person and were not told yet; one e-mail.

    The problem rows are locked while the mail goes out and marked `notified_at` only if
    it was sent, so two checks never mail the same run and a failed send is retried by
    the next check. A send error propagates (the Celery task fails loudly)."""
    now = now or timezone.now()
    if not settings.NOTIFY_EMAIL:
        logger.info("NOTIFY_EMAIL is not set; skipping scan problem e-mails")
        return {"notified": [], "skipped": "NOTIFY_EMAIL is not set"}

    candidates = [p for p in open_problems() if p.notifies and p.run.notified_at is None]
    with transaction.atomic():
        locked = {
            run.pk: run
            for run in ScrapeRun.objects.select_for_update().filter(
                pk__in=[p.run.pk for p in candidates]
            )
        }
        due = [
            p
            for p in candidates
            if p.run.pk in locked
            and locked[p.run.pk].notified_at is None
            and not _recently_notified(p.source.spider, now)
        ]
        if not due:
            return {"notified": [], "skipped": ""}
        labels = ", ".join(p.label for p in due)
        send_mail(
            subject=f"[NT] Nuskaitymams reikia dėmesio: {labels}",
            message=_body(due),
            from_email=FROM_EMAIL,
            recipient_list=channels.email_recipients(),
        )
        ScrapeRun.objects.filter(pk__in=[p.run.pk for p in due]).update(notified_at=now)
    spiders = [p.source.spider for p in due]
    logger.info("E-mailed scan problems for %s", ", ".join(spiders))
    return {"notified": spiders, "skipped": ""}
