"""What a crawl does when a site puts a CAPTCHA, a bot check or a login wall in front of it.

BlockDetectionMiddleware hands each such block to a `CaptchaHandler`, once per crawl and
kind (not once per page). The handler answers with an `Outcome`:

- SOLVED: carry on, the next requests go out as usual.
- WAITING_FOR_HUMAN: the owner has been asked (an AttentionItem is open); stop this crawl
  politely: no further request goes to the site.
- GIVE_UP: stop this crawl politely, nobody was asked.

The setting `CAPTCHA_HANDLER` (Scrapy settings, default "human") picks the handler from
the registry below. Two ship:

- `human`: opens the needs-attention item (apps/listings/attention.py), so the owner is told
  and can solve it by hand in the source's browser profile (docs/BROWSER_SESSIONS.md).
- `noop`: logs and carries on. For tests, and for sources where a block is only recorded.

No solver is wired in, on purpose: the options, their prices and their legal weight are in
scrapers/recon/CAPTCHA_OPTIONS.md (short version: none fits the one hard wall, aruodas).
A third handler would be a class with a `name` and a `handle(challenge) -> Outcome`
method, added with `register("name", Factory)` from a module that the scrapers' settings
import, and switched on with `CAPTCHA_HANDLER=name`. It must keep the politeness rules of
CLAUDE.md and the owner's ban on paid solvers and evasion until he lifts it himself.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from apps.listings.blocks import BlockKind

logger = logging.getLogger(__name__)

SETTING = "CAPTCHA_HANDLER"
DEFAULT_HANDLER = "human"
STAT_PREFIX = "nt/captcha/"
# Requests dropped because a handler stopped the crawl.
SKIPPED_STAT = f"{STAT_PREFIX}requests_skipped"

# The kinds a person can clear in a browser. ROBOTS is a rule, not a wall: nobody solves
# it, the owner decides. 403 and 429 often clear by waiting (blocks.NEEDS_HUMAN).
HANDLED_KINDS: frozenset[BlockKind] = frozenset(
    {BlockKind.CAPTCHA, BlockKind.CHALLENGE, BlockKind.LOGIN}
)


def stat(kind: BlockKind) -> str:
    """Scrapy stats key holding the handler's outcome for one block kind."""
    return f"{STAT_PREFIX}{kind.value}"


@dataclass(frozen=True)
class Challenge:
    """One block a crawl met: which source, which page, what kind, which ScrapeRun."""

    source: str
    url: str
    kind: BlockKind
    run_id: int | None = None


class Outcome(StrEnum):
    SOLVED = "solved"
    WAITING_FOR_HUMAN = "waiting_for_human"
    GIVE_UP = "give_up"

    @property
    def stops_crawl(self) -> bool:
        return self is not Outcome.SOLVED


class CaptchaHandler(Protocol):
    name: str

    def handle(self, challenge: Challenge) -> Outcome: ...


Opener = Callable[[Challenge], object]


def open_attention_item(challenge: Challenge) -> object:
    """The human handler's default: open (or refresh) the source's AttentionItem.

    Imported late: it needs the Django ORM, which the scrapers set up in middlewares.py."""
    from apps.listings import attention

    return attention.open_for_block(
        spider=challenge.source,
        kind=challenge.kind.value,
        url=challenge.url,
        run_id=challenge.run_id,
    )


class HumanHandler:
    """Ask the owner: open the needs-attention item and stop the crawl for this source."""

    name = "human"

    def __init__(self, opener: Opener = open_attention_item) -> None:
        self.opener = opener

    def handle(self, challenge: Challenge) -> Outcome:
        try:
            self.opener(challenge)
        except Exception:
            # Nobody was asked, so do not claim we are waiting for anyone. The run still
            # records the block (stats), and the hourly scan e-mail still reports it.
            logger.warning(
                "Could not open the attention item for %s (%s)",
                challenge.source,
                challenge.kind.value,
                exc_info=True,
            )
            return Outcome.GIVE_UP
        logger.warning(
            "%s needs a person (%s): queued for the owner, stopping this crawl",
            challenge.source,
            challenge.kind.value,
        )
        return Outcome.WAITING_FOR_HUMAN


class NoopHandler:
    """Record and carry on: the block is in the run's stats, nothing else happens."""

    name = "noop"

    def handle(self, challenge: Challenge) -> Outcome:
        logger.info(
            "%s met a %s block; noop handler, carrying on", challenge.source, challenge.kind
        )
        return Outcome.SOLVED


_REGISTRY: dict[str, Callable[[], CaptchaHandler]] = {
    HumanHandler.name: HumanHandler,
    NoopHandler.name: NoopHandler,
}


def register(name: str, factory: Callable[[], CaptchaHandler]) -> None:
    """Add a handler under `name`. Names are unique: replacing one is a mistake, not a feature."""
    if not name or name != name.strip().lower():
        raise ValueError(f"Handler name must be lower case without spaces, got {name!r}")
    if name in _REGISTRY:
        raise ValueError(f"A CAPTCHA handler named {name!r} is already registered")
    _REGISTRY[name] = factory


def registered() -> tuple[str, ...]:
    return tuple(sorted(_REGISTRY))


def get_handler(name: str) -> CaptchaHandler:
    try:
        factory = _REGISTRY[name]
    except KeyError:
        raise ValueError(
            f"Unknown {SETTING} {name!r}; registered handlers: {', '.join(registered())}"
        ) from None
    return factory()


def handler_from_settings(settings: Mapping[str, object]) -> CaptchaHandler:
    """The handler a crawl's settings name (Scrapy Settings or a plain dict)."""
    name = settings.get(SETTING) or DEFAULT_HANDLER
    return get_handler(str(name).strip().lower())
