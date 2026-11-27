"""Open scan problems, and the message that tells the principal about them.

A source has an open problem while the last finished run of one of its targets shows one (a
later good run of that target closes it). Targets are judged apart, as in
apps/listings/health.py: the plot crawl runs after the house crawl, so a good plot run must not
hide a house target that is blocked. The source's problem is its worst target's (the order of
the list below, partial last); the problem's run is that target's, and the message names the
target when the source scans several. `/api/scrapes/attention` lists them all; the hourly
`notify_scrape_problems` task messages the ones that need a person:

- needs_human: a captcha, bot check, login wall or robots.txt ban
- blocked: nothing saved and the site said no (403/429)
- failed: the crawl crashed, timed out or was killed
- empty_twice: the last two finished runs both saved nothing

`partial` (saved some, with errors) is listed as a warning but never messaged.

The message goes through `channels.send` (e-mail and Telegram, whichever are configured), at
most once per source per 24 h, and each problem run at most once. It counts as delivered
when at least one channel answers "sent" (the same test as the needs-attention queue); only
then is the run marked `notified_at`, so a message no channel took is tried again by the
next hourly pass. With no channel configured nothing is sent and nothing is claimed, so the
problem is still sent once one is. Decision (principal, 2026-11-15): message plus an
attention banner on /scans.

One message per problem (the queue and this notifier must not both speak):

- The needs-attention queue (apps/listings/attention.py) tells the owner when it opens an
  item. A source with an open item that the queue already notified (`notified_at` set) is
  left out here for as long as that item is open. A `mass_miss` item does not count: it is
  about removed ads, not about the crawl problems above.
- When the queue's own notification failed (item open, `notified_at` empty), this notifier
  carries the problem. Once it delivers, it marks those open items notified too, so the queue
  does not repeat the message the next time it refreshes the item.
- The problem still shows in `open_problems()` and on /scans either way; this only decides
  who sends the message. A covered problem's run is not claimed.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

from django.db import transaction
from django.utils import timezone

from apps.listings import channels
from apps.listings.blocks import LABELS as BLOCK_KIND_LABELS
from apps.listings.blocks import BlockKind
from apps.listings.health import runs_of_target, scanned_targets, target_label
from apps.listings.models import AttentionItem, ScrapeRun
from apps.listings.sources import SOURCES, Source

logger = logging.getLogger(__name__)

THROTTLE = timedelta(hours=24)


class ProblemKind(StrEnum):
    NEEDS_HUMAN = "needs_human"
    BLOCKED = "blocked"
    FAILED = "failed"
    EMPTY_TWICE = "empty_twice"
    PARTIAL = "partial"


NOTIFY_KINDS = frozenset(
    {ProblemKind.NEEDS_HUMAN, ProblemKind.BLOCKED, ProblemKind.FAILED, ProblemKind.EMPTY_TWICE}
)

# Which target's problem stands for the source when several targets have one: the first here.
PROBLEM_ORDER = (
    ProblemKind.NEEDS_HUMAN,
    ProblemKind.BLOCKED,
    ProblemKind.FAILED,
    ProblemKind.EMPTY_TWICE,
    ProblemKind.PARTIAL,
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
    run: ScrapeRun  # the target's last finished run, which shows the problem
    # The target's name ("Namas") when the source scans several and the run recorded which;
    # "" otherwise.
    target_label: str = ""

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


def _scope_problem(runs) -> tuple[ProblemKind, ScrapeRun] | None:
    """The problem the last finished run among `runs` shows, with that run."""
    finished = list(runs.exclude(status=ScrapeRun.Status.RUNNING).order_by("-started_at")[:2])
    if not finished:
        return None
    latest, previous = finished[0], (finished[1] if len(finished) > 1 else None)
    kind = _problem_of(latest, previous)
    return (kind, latest) if kind is not None else None


def _source_problem(source: Source) -> Problem | None:
    """The worst problem among the targets the source scans (on a tie the earlier target)."""
    runs = ScrapeRun.objects.filter(spider=source.spider)
    targets = scanned_targets(source)
    scopes = [runs_of_target(runs, t.property_type) for t in targets] or [runs]
    found = [p for p in (_scope_problem(scope) for scope in scopes) if p is not None]
    if not found:
        return None
    kind, run = min(found, key=lambda p: PROBLEM_ORDER.index(p[0]))
    named = len(targets) > 1 and run.property_type
    return Problem(
        source=source,
        kind=kind,
        run=run,
        target_label=target_label(run.property_type) if named else "",
    )


def open_problems() -> list[Problem]:
    """One problem per registry source with a target whose last finished run shows one,
    registry order.

    Running rows are skipped (the run before them still speaks); runs of spiders that are
    not in the registry are ignored, and so are runs of targets the source no longer scans
    (SCAN_PROPERTY_TYPES)."""
    return [p for p in (_source_problem(source) for source in SOURCES) if p is not None]


def _recently_notified(spider: str, now: datetime) -> bool:
    return ScrapeRun.objects.filter(spider=spider, notified_at__gte=now - THROTTLE).exists()


def _body(problems: list[Problem]) -> str:
    lines = ["Šiems nuskaitymams reikia dėmesio:", ""]
    for p in problems:
        run = p.run
        detail = run.get_status_display()
        if run.block_kind:
            detail += f", {BLOCK_KIND_LABELS[BlockKind(run.block_kind)]}"
        target = f", {p.target_label}" if p.target_label else ""
        lines += [
            f"{p.label} ({p.source.spider}){target}: {PROBLEM_LABELS[p.kind]} [{detail}]",
            f"  Paskutinis paleidimas: {timezone.localtime(run.started_at):%Y-%m-%d %H:%M} "
            f"({run.get_trigger_display().lower()})",
        ]
        if run.start_url:
            lines.append(f"  Pradinis URL: {run.start_url}")
        lines += [f"  Ką daryti: {p.what_to_do}", ""]
    lines.append("Paleidimų informacija ir žurnalų pabaigos: puslapyje /scans. Kiekvienas šaltinis")
    lines.append("siunčiamas ne dažniau kaip kartą per parą.")
    return "\n".join(lines)


def _told_by_the_queue() -> set[str]:
    """Spiders with an open attention item that the queue already notified the owner about."""
    return set(
        AttentionItem.objects.filter(status=AttentionItem.Status.OPEN, notified_at__isnull=False)
        .exclude(kind=AttentionItem.Kind.MASS_MISS)
        .values_list("spider", flat=True)
    )


def _handled_by_the_owner(problem: Problem) -> bool:
    """The owner closed an attention item of this source after the problem run began: he has
    dealt with that run. It stays the source's latest finished run until the next scan ends,
    and a message about it in that window would be about something already handled."""
    return (
        AttentionItem.objects.filter(
            spider=problem.source.spider,
            status__in=[AttentionItem.Status.RESOLVED, AttentionItem.Status.DISMISSED],
            resolved_at__gte=problem.run.started_at,
        )
        .exclude(kind=AttentionItem.Kind.MASS_MISS)
        .exists()
    )


def send_problem_notifications(now: datetime | None = None) -> dict:
    """Message the open problems that need a person and were not told yet; one message.

    The problem rows are locked while the message goes out and marked `notified_at` only if
    at least one channel took it, so two checks never send the same run and a failed send is
    retried by the next check. A delivery failure does not raise (channels.send never does):
    the result carries the per-channel answers under "channels"."""
    now = now or timezone.now()
    if not channels.configured_channels():
        logger.info("No notification channel is configured; skipping scan problem messages")
        return {"notified": [], "skipped": "no notification channel is configured"}

    candidates = [p for p in open_problems() if p.notifies and p.run.notified_at is None]
    with transaction.atomic():
        locked = {
            run.pk: run
            for run in ScrapeRun.objects.select_for_update().filter(
                pk__in=[p.run.pk for p in candidates]
            )
        }
        told = _told_by_the_queue()
        due = [
            p
            for p in candidates
            if p.run.pk in locked
            and locked[p.run.pk].notified_at is None
            and p.source.spider not in told
            and not _handled_by_the_owner(p)
            and not _recently_notified(p.source.spider, now)
        ]
        if not due:
            return {"notified": [], "skipped": ""}
        labels = ", ".join(p.label for p in due)
        results = channels.send(f"[NT] Nuskaitymams reikia dėmesio: {labels}", _body(due))
        failed = {name: answer for name, answer in results.items() if answer != "sent"}
        if failed:
            logger.warning("Scan problem message not delivered everywhere: %s", failed)
        if "sent" not in results.values():
            return {"notified": [], "skipped": "", "channels": results}
        spiders = [p.source.spider for p in due]
        ScrapeRun.objects.filter(pk__in=[p.run.pk for p in due]).update(notified_at=now)
        # The owner now knows: keep the queue from sending the same news on its next refresh.
        AttentionItem.objects.filter(
            spider__in=spiders, status=AttentionItem.Status.OPEN, notified_at__isnull=True
        ).exclude(kind=AttentionItem.Kind.MASS_MISS).update(notified_at=now)
    logger.info("Messaged scan problems for %s", ", ".join(spiders))
    return {"notified": spiders, "skipped": "", "channels": results}
