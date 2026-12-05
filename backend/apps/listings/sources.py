"""Source registry: every site the app scans, in one typed list.

This list drives three things:
- the celery-beat schedule (`config/celery.py` makes one entry per enabled source),
- `run_spider` (`apps/listings/tasks.py` builds the `scrapy crawl` command from it),
- the /scans status view (`/api/scrapes/summary` lists every source, even never-run ones).

Plain Python on purpose: no Django or Celery imports, so the scrapers containers (which
mount the backend at /backend) can import it too. A spider finds its own config with
`get_source(self.name)`; `run_spider` passes the target's property type as `-a target=...`.

Scope (principal, 2026-11-15): Kretinga district plus the HOUSE_CRITERIA.md villages,
houses for sale. Each source lists one `Target` per property type it can scan; the
`SCAN_PROPERTY_TYPES` setting picks which run, so flats or plots are switched on by adding
a target here and the type to that setting. Every listing target is for-sale ads.

Land plots (T14, 2026-11-21): the six plain-HTTP agency and portal sources with no mixed feed
also carry a `plot` target. Since 2026-11-26 plots are scanned by default
(`SCAN_PROPERTY_TYPES` default `["house", "plot"]`). The mixed-feed sources (alio, skelbiu,
kretingosskelbimai) have no plot target: their "is this a house ad?" screen is house-specific.

Rekvizitai (a company directory behind Cloudflare) is deliberately not a source. Facebook's
"NT Kretinga" group is one, switched off: a visitor without an account sees its newest posts
and then a login wall (NT_SOURCES.md, "Facebook"); it is the one mixed feed with a plot target,
whose posts the spider sorts into houses and plots itself (spiders/listings/facebook.py).
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from types import MappingProxyType

# CLAUDE.md politeness floor: DOWNLOAD_DELAY is never below 3 s.
MIN_DELAY_S = 3.0
DEFAULT_TIMEOUT_S = 3600

# Mirrors Listing.PropertyType values (a test keeps them in step); kept here so this
# module needs no Django import.
PROPERTY_TYPES = ("house", "flat", "plot", "commercial", "cottage", "part_of_house")
# The scope's own type: what a crawl with no `-a target` scans on a source that has it.
DEFAULT_PROPERTY_TYPE = "house"

RUN_SPIDER_TASK = "apps.listings.tasks.run_spider"

# ScrapeRun.spider and Listing.source are CharField(max_length=32).
_SPIDER_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
_ARG_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class Kind(StrEnum):
    LISTING = "listing"  # items land in Listing with source == spider name
    GOV = "gov"  # permits, planning documents


class FetchMode(StrEnum):
    PLAIN = "plain"  # plain Scrapy HTTP
    CURL_CFFI = "curl_cffi"  # browser TLS fingerprint, no JS
    PLAYWRIGHT = "playwright"  # real browser, JS rendered


class State(StrEnum):
    SCHEDULED = "scheduled"  # on the beat schedule
    PAUSED = "paused"  # spider exists but is off the schedule; `note` says why
    NOT_BUILT = "not_built"  # registered, spider not written yet
    NEEDS_LOGIN = "needs_login"  # no spider on purpose: the data is behind a login; see `note`


@dataclass(frozen=True)
class ScanArea:
    """Where scans look. `slug` is the `region` arg the listing spiders take."""

    slug: str
    municipality: str
    places: tuple[str, ...]


SCAN_AREA = ScanArea(
    slug="kretinga",
    municipality="Kretingos r. sav.",
    # HOUSE_CRITERIA.md § Location; all inside Kretinga district.
    places=("Kretinga", "Dupulčiai", "Klonaičiai", "Jakubavai", "Raguviškiai", "Kartena"),
)


@dataclass(frozen=True)
class Schedule:
    """When beat starts a source's scan (Europe/Vilnius, crontab fields)."""

    hour: int
    minute: int = 0
    day_of_week: str = "*"

    def __post_init__(self) -> None:
        if not 0 <= self.hour <= 23:
            raise ValueError(f"Schedule hour must be 0-23, got {self.hour}")
        if not 0 <= self.minute <= 59:
            raise ValueError(f"Schedule minute must be 0-59, got {self.minute}")
        if not self.day_of_week.strip():
            raise ValueError("Schedule day_of_week must not be empty")

    def crontab_kwargs(self) -> dict[str, int | str]:
        return {"minute": self.minute, "hour": self.hour, "day_of_week": self.day_of_week}

    def __str__(self) -> str:
        return f"{self.minute} {self.hour} * * {self.day_of_week}"


def _frozen_args(args: Mapping[str, str], owner: str) -> Mapping[str, str]:
    for name, value in args.items():
        if not _ARG_NAME.match(name):
            raise ValueError(f"{owner}: invalid spider argument name {name!r}")
        if not isinstance(value, str):
            raise ValueError(f"{owner}: spider argument {name!r} must be a str, got {value!r}")
    return MappingProxyType(dict(args))


@dataclass(frozen=True)
class Target:
    """One kind of ad a source can scan, and where its index pages start.

    `property_type` is a Listing.PropertyType value; gov sources use "" (one target,
    always scanned). `spider_args` are added to the source's own args for this target.
    """

    property_type: str
    start_urls: tuple[str, ...]
    spider_args: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        owner = f"target {self.property_type or '(gov)'}"
        if self.property_type and self.property_type not in PROPERTY_TYPES:
            raise ValueError(f"{owner}: unknown property type {self.property_type!r}")
        if not self.start_urls:
            raise ValueError(f"{owner}: needs at least one start URL")
        for url in self.start_urls:
            if not url.startswith("https://"):
                raise ValueError(f"{owner}: start URL must be https, got {url!r}")
        object.__setattr__(self, "spider_args", _frozen_args(self.spider_args, owner))


@dataclass(frozen=True)
class Source:
    """One site we scan. `spider` is also ScrapeRun.spider and, for listings, Listing.source."""

    spider: str
    label: str
    kind: Kind
    fetch_mode: FetchMode
    delay_s: float  # forwarded as -s DOWNLOAD_DELAY, so it beats the spider's own setting
    schedule: Schedule
    targets: tuple[Target, ...]
    enabled: bool = True  # on the beat schedule
    built: bool = True  # a spider with this name exists in scrapers/
    needs_login: bool = False  # no spider, deliberately: listing data is behind a login
    # The feed mixes other ads in with the houses, so each ad is also asked "is this a house
    # for sale?" (apps/classifier/ingest.py), beside the spider's own code filter.
    mixed_feed: bool = False
    spider_args: Mapping[str, str] = field(default_factory=dict)  # forwarded as -a
    timeout_s: int = DEFAULT_TIMEOUT_S
    note: str = ""

    def __post_init__(self) -> None:
        if not _SPIDER_NAME.match(self.spider):
            raise ValueError(
                f"Invalid spider name {self.spider!r}: lowercase letters, digits, '-', ≤32"
            )
        owner = f"source {self.spider}"
        if not self.label.strip():
            raise ValueError(f"{owner}: label must not be blank")
        if self.delay_s < MIN_DELAY_S:
            raise ValueError(f"{owner}: delay {self.delay_s}s is below the {MIN_DELAY_S}s floor")
        if self.timeout_s <= 0:
            raise ValueError(f"{owner}: timeout must be positive, got {self.timeout_s}")
        if self.enabled and not self.built:
            raise ValueError(f"{owner}: cannot be enabled while its spider is not built")
        if self.needs_login and (self.built or self.enabled):
            raise ValueError(f"{owner}: a needs-login source has no spider and is never enabled")
        if not self.targets:
            raise ValueError(f"{owner}: needs at least one target")
        types = [t.property_type for t in self.targets]
        if len(types) != len(set(types)):
            raise ValueError(f"{owner}: duplicate target property types {types}")
        if self.kind == Kind.GOV and types != [""]:
            raise ValueError(f"{owner}: gov sources have exactly one untyped target")
        if self.kind == Kind.LISTING and "" in types:
            raise ValueError(f"{owner}: listing targets need a property type")
        object.__setattr__(self, "spider_args", _frozen_args(self.spider_args, owner))

    @property
    def start_urls(self) -> tuple[str, ...]:
        return tuple(url for t in self.targets for url in t.start_urls)

    @property
    def state(self) -> State:
        if self.needs_login:
            return State.NEEDS_LOGIN
        if not self.built:
            return State.NOT_BUILT
        return State.SCHEDULED if self.enabled else State.PAUSED

    def target(self, property_type: str | None) -> Target:
        """The target for `property_type`. None means the only one, or the house target beside
        others, so a bare `scrapy crawl domoplius` stays the house scan; with several targets
        and no house, None is an error."""
        if property_type is None:
            if len(self.targets) == 1:
                return self.targets[0]
            if DEFAULT_PROPERTY_TYPE not in (t.property_type for t in self.targets):
                raise ValueError(f"{self.spider} has several targets; name a property type")
            property_type = DEFAULT_PROPERTY_TYPE
        for target in self.targets:
            if target.property_type == property_type:
                return target
        known = [t.property_type for t in self.targets]
        raise ValueError(f"{self.spider} has no {property_type!r} target (has {known})")

    def active_targets(self, property_types: Iterable[str]) -> tuple[Target, ...]:
        """Targets to scan when `property_types` are switched on. Gov targets always run."""
        wanted = set(property_types)
        unknown = wanted - set(PROPERTY_TYPES)
        if unknown:
            raise ValueError(f"Unknown property types {sorted(unknown)}; use {PROPERTY_TYPES}")
        return tuple(t for t in self.targets if not t.property_type or t.property_type in wanted)

    def crawl_args(self, target: Target, overrides: Mapping[str, object]) -> dict[str, str]:
        """Spider args for one crawl: source args, then target args, then call overrides."""
        args = {**self.spider_args, **target.spider_args}
        if target.property_type:
            args["target"] = target.property_type
        for name, value in overrides.items():
            if not _ARG_NAME.match(name):
                raise ValueError(f"{self.spider}: invalid spider argument name {name!r}")
            args[name] = str(value)
        return args


def crawl_command(source: Source, target: Target, overrides: Mapping[str, object]) -> list[str]:
    """`scrapy crawl` argv for one target of a source (no shell involved)."""
    cmd = ["scrapy", "crawl", source.spider, "-s", f"DOWNLOAD_DELAY={source.delay_s:g}"]
    for name, value in source.crawl_args(target, overrides).items():
        cmd.extend(["-a", f"{name}={value}"])
    return cmd


def beat_entry_name(spider: str) -> str:
    return f"scrape-{spider}"


# --- The registry -------------------------------------------------------------------
# Start URLs, fetch modes and delays: issue #6 starting table (Fable probes, 2026-11-15).
# "unverified" in a note means #6 (recon v2) still has to confirm the Kretinga URL.
# Times are staggered: the scraper worker runs one crawl at a time, and classification
# starts at 09:00.

_REGION = {"region": SCAN_AREA.slug}


def _houses(*urls: str, **args: str) -> tuple[Target, ...]:
    return (Target("house", urls, args),)


def oxylabs_configured(environ: Mapping[str, str] = os.environ) -> bool:
    """Are the Oxylabs Web Scraper API credentials set? aruodas is scheduled only then: it is
    fetched through Oxylabs (scrapers/realestate_spiders/oxylabs.py), and its own browser
    fetch meets a bot wall. The same test the scrapers make, read when this module loads."""
    return all(environ.get(k, "").strip() for k in ("OXYLABS_USERNAME", "OXYLABS_PASSWORD"))


def _plots(*urls: str, **args: str) -> Target:
    """A for-sale land-plot target. Start URLs verified by T14 on 2026-11-21 (one fetch each,
    robots.txt read first); what each site's plot list looked like is in the source's note."""
    return Target("plot", urls, args)


SOURCES: tuple[Source, ...] = (
    Source(
        spider="aruodas",
        label="Aruodas.lt",
        kind=Kind.LISTING,
        fetch_mode=FetchMode.PLAYWRIGHT,
        delay_s=5,
        schedule=Schedule(hour=7, minute=0),
        targets=_houses("https://www.aruodas.lt/namai/kretingoje/", property_type="namai"),
        spider_args={**_REGION, "max_pages": "3"},
        # On the schedule only while the Oxylabs credentials are set; its own browser fetch
        # meets a PerimeterX 403.
        enabled=oxylabs_configured(),
        note=(
            "Fetched through the Oxylabs Web Scraper API, and scheduled only while "
            "OXYLABS_USERNAME and OXYLABS_PASSWORD are set. Without them its browser fetch "
            "meets a PerimeterX 403 (#15). At most 3 index pages a scan."
        ),
    ),
    Source(
        spider="realu",
        label="Realu.lt",
        kind=Kind.LISTING,
        fetch_mode=FetchMode.PLAIN,
        delay_s=3,
        schedule=Schedule(hour=7, minute=10),
        targets=(
            *_houses("https://www.realu.lt/nekilnojamasis-turtas/pirkti/namas/kretingos-r-sav"),
            _plots("https://www.realu.lt/nekilnojamasis-turtas/pirkti/sklypas/kretingos-r-sav"),
        ),
        spider_args={**_REGION, "max_pages": "10"},
        note=(
            "Plain HTTP, no browser: reads the search form on the start URL, then POSTs the "
            "site's own getEstates endpoint (JSON, 31 houses a page; 110 houses, 4 pages on "
            "2026-11-16). Plots: the same form with estate_type 'site' (98 plots, 4 pages on "
            "2026-11-21; page 1 and two plot pages checked, later pages not)."
        ),
    ),
    Source(
        spider="domoplius",
        label="Domoplius.lt",
        kind=Kind.LISTING,
        fetch_mode=FetchMode.PLAIN,
        delay_s=3,
        schedule=Schedule(hour=6, minute=0),
        targets=(
            *_houses(
                # Page 1 is the bare URL (`?page=1` redirects to it); the spider adds `?page=N`.
                "https://domoplius.lt/skelbimai/namai-kotedzai-sodai/kretinga",
                property_type="namai",
            ),
            # Kretinga town, like the houses URL: 23 plots, 2 pages of 20 on 2026-11-21.
            _plots("https://domoplius.lt/skelbimai/sklypai/kretinga", property_type="sklypai"),
        ),
        spider_args={**_REGION, "max_pages": "10"},
        note=(
            "Plain HTTP, no browser: reads the JSON embedded in div#app[data-page]. Plots: same "
            "JSON (details.landSizeA, details.purpose); page 1 and one plot page checked "
            "2026-11-21."
        ),
    ),
    Source(
        spider="alio",
        label="Alio.lt",
        kind=Kind.LISTING,
        fetch_mode=FetchMode.CURL_CFFI,
        delay_s=3,
        schedule=Schedule(hour=6, minute=20),
        targets=_houses(
            # Category 1433 = houses, farmsteads, garden houses for sale in the district.
            # Page 1 is this URL; the spider adds the page as `/N/` before the query.
            "https://www.alio.lt/paieska/kretingos-r-sav/?category_id=1433",
        ),
        spider_args={**_REGION, "max_pages": "5"},
        mixed_feed=True,
        note=(
            "curl_cffi (Chrome TLS fingerprint), no browser: Scrapy's own HTTP client gets a "
            "403 here although recon's `requests` fetch got the page."
        ),
    ),
    Source(
        spider="skelbiu",
        label="Skelbiu.lt",
        kind=Kind.LISTING,
        fetch_mode=FetchMode.CURL_CFFI,
        # Six scans in a row hit the old 10-page cap (2026-11-26): 25 pages, read more slowly
        # (6 s between requests), with two hours to do it.
        delay_s=6,
        timeout_s=7200,
        schedule=Schedule(hour=6, minute=40),
        targets=_houses(
            # A keyword search, not a category: the spider keeps only Kretinga district ads
            # under the Namai category, judged on each listing page. Pages are `/N`.
            "https://www.skelbiu.lt/paieska/namai-kretingoje/",
        ),
        spider_args={**_REGION, "max_pages": "25"},
        mixed_feed=True,
        note=(
            "curl_cffi (Chrome TLS fingerprint): listing pages answer plain HTTP with a 403. "
            "Most search hits are not Kretinga houses, so each listing page is checked."
        ),
    ),
    Source(
        spider="rasknt",
        label="RaskNT.lt",
        kind=Kind.LISTING,
        fetch_mode=FetchMode.PLAIN,
        delay_s=3,
        schedule=Schedule(hour=7, minute=30),
        targets=_houses("https://rasknt.lt/namai/kretinga/"),
        spider_args={**_REGION, "max_pages": "10"},
        enabled=False,
        built=False,
        needs_login=True,
        note=(
            "Needs login, no spider (#13, checked 2026-11-16). The public index cards link only "
            "to system.rasknt.lt (login), never to the original ad, so no item could carry a "
            "source_url; RaskNT also re-lists other portals' ads. Declares ai-train=no. No "
            "credentials are stored."
        ),
    ),
    Source(
        spider="capital",
        label="Capital.lt",
        kind=Kind.LISTING,
        fetch_mode=FetchMode.PLAIN,
        delay_s=3,
        schedule=Schedule(hour=7, minute=20),
        targets=(
            *_houses(
                # Page 1 is the bare URL; all 12 results fit on it ("rezultatai (12)", no pager).
                "https://www.capital.lt/lt/nekilnojamas-turtas/pirkti/kretingos-r-sav/namai",
            ),
            # 14 plots on one page on 2026-11-21, no pager.
            _plots("https://www.capital.lt/lt/nekilnojamas-turtas/pirkti/kretingos-r-sav/sklypai"),
        ),
        spider_args={**_REGION, "max_pages": "3"},
        note=(
            "Plain HTTP. Declares ai-train=no: the text is input to judging, never training. "
            "No pager seen at 12 results (?page=2 is empty), so the walk stops after page 1. "
            "Plots: 14 on one page, card slugs vary (one says 'namai'), so every card is followed "
            "and the page's own 'Tipas: Sklypas' decides; one plot page checked 2026-11-21."
        ),
    ),
    Source(
        spider="meguvosbustas",
        label="Meguvos būstas",
        kind=Kind.LISTING,
        fetch_mode=FetchMode.PLAIN,
        delay_s=3,
        schedule=Schedule(hour=7, minute=40),
        targets=(
            *_houses("https://meguvosbustas.lt/paieska"),
            # The site has no plots-only list (/sklypai is a 404 on 2026-11-21): the same mixed
            # agency list, keeping /sklypai/ cards.
            _plots("https://meguvosbustas.lt/paieska"),
        ),
        spider_args={**_REGION, "max_pages": "10"},
        note=(
            "Plain HTML, 9 cards a page, /paieska/puslapis-N. Keeps /parduodami-namai/ cards "
            "whose region is Kretinga. Card hrefs hold spaces: sent as '+', a '%20' gets a 403. "
            "Plots: /sklypai/ cards of the same list; one plot page checked 2026-11-21."
        ),
    ),
    Source(
        spider="pamario-nt",
        label="Pamario NT",
        kind=Kind.LISTING,
        fetch_mode=FetchMode.PLAIN,
        delay_s=10,
        schedule=Schedule(hour=7, minute=50),
        targets=(
            *_houses("https://www.pamario-nt.lt/lt/kretinga/namai---"),
            # The site's own Kretinga > Sklypai link: "Rasti: 0" on 2026-11-21.
            _plots("https://www.pamario-nt.lt/lt/kretinga/sklypai-"),
        ),
        spider_args={**_REGION, "max_pages": "10"},
        note=(
            "robots.txt Crawl-delay 10. With one house the start URL redirects straight to "
            "that listing (/lt/nta/<id>-...) and the spider reads it as the detail page; the "
            "multi-house list shape comes from the agency's Klaipeda houses page. Plots: the "
            "Kretinga list was empty on 2026-11-21; the plot page shape comes from a Gargzdai plot."
        ),
    ),
    Source(
        spider="ntseptynetas",
        label="NT Septynetas",
        kind=Kind.LISTING,
        fetch_mode=FetchMode.PLAIN,
        delay_s=10,
        schedule=Schedule(hour=8, minute=0),
        targets=_houses("https://ntseptynetas.lt/"),
        spider_args={**_REGION, "max_pages": "10"},
        enabled=False,
        built=False,
        note=(
            "No spider, by design (#14, checked 2026-11-16): a WordPress services and "
            "valuation site with no property listings. The WPL plugin is loaded but "
            "/wp-json exposes only posts and pages, there is no listing page, and the home "
            "page links to no object. Revisit if a listing page ever appears. 10 s crawl delay."
        ),
    ),
    Source(
        spider="alginosnt",
        label="Alginos NT",
        kind=Kind.LISTING,
        fetch_mode=FetchMode.PLAIN,
        delay_s=3,
        schedule=Schedule(hour=8, minute=10),
        # The site's own district filter (region 25 = Kretingos r.). A text search for
        # "Kretinga" also returns Kretingale, which is in Klaipeda district.
        targets=(
            *_houses("https://alginosnt.lt/search?itemType=namas&region=25"),
            _plots("https://alginosnt.lt/search?itemType=sklypas&region=25"),
        ),
        spider_args={**_REGION, "max_pages": "5"},
        note=(
            "Plain HTML. Cards navigate by onclick, not links; the spider reads the target "
            "from it. Pages are &page=N (3 houses on 2026-11-16: one page). Plots: "
            "itemType=sklypas, 1 plot on 2026-11-21 (list and plot page checked)."
        ),
    ),
    Source(
        spider="kretingosskelbimai",
        label="Kretingos skelbimai",
        kind=Kind.LISTING,
        fetch_mode=FetchMode.PLAIN,
        delay_s=3,
        schedule=Schedule(hour=8, minute=20),
        # The board's own Namai and Sodybos sub-categories, not the whole real-estate category
        # (9 pages of building materials, services and flats). The spider still filters.
        targets=_houses(
            "https://www.kretingosskelbimai.lt/skelbimai/nekilnojamas-turtas/namai",
            "https://www.kretingosskelbimai.lt/skelbimai/nekilnojamas-turtas/sodybos",
        ),
        spider_args={**_REGION, "max_pages": "3"},
        mixed_feed=True,
        note=(
            "Mixed ad types even in Namai (energy certificates, concrete work, wanted ads): "
            "code filter keeps house-for-sale ads only. Sub-categories fit one page, so "
            "pages after the first are untested."
        ),
    ),
    Source(
        spider="vakarurenta",
        label="Vakarų renta",
        kind=Kind.LISTING,
        fetch_mode=FetchMode.PLAIN,
        delay_s=3,
        schedule=Schedule(hour=8, minute=30),
        # The site's own search (a GET form, filtered only with paieska=1): savivaldybe_id=20 is
        # "Kretingos r. sav.". Both scans walk that one search, every kind of object in it; the
        # ad page's heading says what the object is and the spider keeps the scan's own kinds.
        # Not one walk per kind (objektas_tipas): such a walk ends "empty" for every kind the
        # district has no ad of, the scan is then never complete, and its removed ads are never
        # told.
        targets=(
            *_houses("https://vakarurenta.lt/nt?paieska=1&savivaldybe_id=20"),
            _plots("https://vakarurenta.lt/nt?paieska=1&savivaldybe_id=20"),
        ),
        spider_args={**_REGION, "max_pages": "5"},
        note=(
            "Plain HTML (Laravel), checked 2026-12-04: Kretingos r. sav. had 2 ads in all, a "
            "homestead and a plot; both were read by a real crawl on 2026-12-05. 25 cards a "
            "page, ?page=N; the pager is drawn only when there is more than one page. Ad pages "
            "carry no district, no map pin and no sold or reserved mark; the plot size is a "
            "whole number of ares. The agency had no garden and no part-of-a-house ad, so those "
            "two headings are expected, not seen."
        ),
    ),
    Source(
        spider="kampas",
        label="Kampas.lt",
        kind=Kind.LISTING,
        fetch_mode=FetchMode.PLAIN,
        delay_s=3,
        schedule=Schedule(hour=5, minute=40),
        # The portal's own district lists. A homestead is on the house list too; the house
        # scan walks both so that neither list's removed ads go untold.
        targets=(
            *_houses(
                "https://www.kampas.lt/namai-kretingoje", "https://www.kampas.lt/sodybos-kretingoje"
            ),
            _plots("https://www.kampas.lt/sklypai-kretingoje"),
        ),
        spider_args={**_REGION, "max_pages": "8"},
        note=(
            "Plain HTML (server-rendered Nuxt), counted 2026-12-05: 30 houses, 8 homesteads and "
            "76 plots for Kretingos r. sav., 18 cards a page, ?page=N. A page states its place "
            "twice (the count line and the page line); both must agree before a walk ends. Ad "
            "pages carry a map pin and a deal status in the page's data block. Both scans were "
            "read by a real crawl on 2026-12-05 (21 houses, 18 plots, first page of each list); "
            "pages after the first are tested on a saved page only."
        ),
    ),
    Source(
        spider="avitera",
        label="Avitera",
        kind=Kind.LISTING,
        fetch_mode=FetchMode.PLAIN,
        delay_s=3,
        # Twice a week, not daily: a scan opens every ad of the agency (about 85 requests) to
        # find the district's two or three.
        schedule=Schedule(hour=5, minute=30, day_of_week="mon,thu"),
        # A Klaipeda-area agency. Its lists have no district filter a URL can carry (the search
        # form is a POST that no page link keeps), and a card names no district: the spider
        # opens every card and the ad page's own "Savivaldybe" row decides. Houses: the Namai
        # list (every kind of house in it) and the Sodai, sodybos list (empty on 2026-12-05).
        # Plots: the whole plot list, pager `psl=N` in the path.
        targets=(
            *_houses(
                "https://www.avitera.lt/lt/namai_klaipedoje",
                "https://www.avitera.lt/lt/sodai-sodybos",
            ),
            _plots("https://www.avitera.lt/lt/sklypai-zeme/psl=1"),
        ),
        spider_args={**_REGION, "max_pages": "6"},
        note=(
            "Plain HTML, checked 2026-12-05: 75 plots on 2 pages of 40, 7 houses on one page "
            "(no pager is drawn for one page), no gardens or homesteads. Cards carry no "
            "district, so every ad is opened (about 85 requests, 3 s apart) and only "
            "Kretingos r. sav. ads are stored. No map pin, no sold or reserved mark seen. A real "
            "crawl on 2026-12-05 stored 2 district plots from the first plot page and found no "
            "district house; the second plot page is tested on a saved page only."
        ),
    ),
    Source(
        spider="ntkomanda",
        label="NT Komanda",
        kind=Kind.LISTING,
        fetch_mode=FetchMode.PLAIN,
        delay_s=3,
        schedule=Schedule(hour=5, minute=45),
        # The agency's list pages carry every ad of its type in one Next.js payload (the filter
        # runs in the browser, there is no district parameter): each scan reads its tab and
        # follows only the ads whose city is Kretingos raj. sav. or Kretingos m. sav.
        targets=(
            *_houses("https://ntkomanda.lt/paieska/namai-kotedzai"),
            _plots("https://ntkomanda.lt/paieska/sklypai"),
        ),
        spider_args={**_REGION, "max_pages": "2"},
        note=(
            "Klaipeda-region agency (Next.js on Vercel), checked 2026-12-05: 357 ads in all "
            "(283 flats, 63 houses, 11 plots), one house in Kretingos raj. sav. (Darbenai, "
            "reserved), no plot, one flat in Kretingos m. sav. Each list page holds the whole "
            "agency in its payload and prints its tab's count, which ends the walk; one page is "
            "all there is, max_pages 2 only lets a count that disagrees show as a failed walk. "
            "Both scans were read by a real crawl on 2026-12-05 and ended ok: the house scan "
            "stored the one district house of 63 cards, the plot scan read its 11 cards and "
            "found none of the district."
        ),
    ),
    Source(
        spider="ortusnt",
        label="Ortus NT",
        kind=Kind.LISTING,
        fetch_mode=FetchMode.PLAIN,
        delay_s=3,
        schedule=Schedule(hour=5, minute=55),
        # The site (WordPress, Houzez theme) tags every ad with a place, and each place has a
        # plain list at /state/<slug>/: Kretingos m. and Kretingos r. (the villages, Lazdininkai
        # among them). The site has no Kretinga district filter beyond these. One list holds
        # houses and plots, so both scans walk both lists and the ad page's own type decides.
        targets=(
            *_houses(
                "https://www.ortusnt.lt/state/kretingos-m/",
                "https://www.ortusnt.lt/state/kretingos-r/",
            ),
            _plots(
                "https://www.ortusnt.lt/state/kretingos-m/",
                "https://www.ortusnt.lt/state/kretingos-r/",
            ),
        ),
        spider_args={**_REGION, "max_pages": "5"},
        note=(
            "Plain HTML, checked 2026-12-05: Kretingos m. had 1 ad (a plot, marked sold) and "
            "Kretingos r. had 1 (a plot in Lazdininkai, no sold mark); no house in either. 10 "
            "cards a page, /page/N/; the pager is drawn only when there is more than one page, "
            'and the list shows its count ("22 Objektai"). Ad pages carry a map pin, a sold or '
            'reserved word in "Objekto būklė" and the page\'s own header label. 9 of the 49 '
            "cards on /objektai/ have an empty address, so an ad of Kretinga district that the "
            "agency left out of these two places would not be seen. When one of the two places "
            "holds no ad its walk is empty (the site's word for an empty place was never seen, "
            "so none is taught) and that day's scan counts no removed ad. Both scans were read "
            "by a real crawl on 2026-12-05 and ended ok: 1 plot stored, 1 turned away as sold, "
            "no house."
        ),
    ),
    Source(
        spider="duprocentai",
        label="Du procentai",
        kind=Kind.LISTING,
        fetch_mode=FetchMode.PLAIN,
        delay_s=3,
        schedule=Schedule(hour=6, minute=5),
        # The site's own "Savivaldybė" filter (state=kretingos-raj), no object-type filter, so
        # both scans walk the one list and the ad page's own type terms say what each ad is.
        # Pages are /skelbimai/page/N/?state=...; max_pages leaves room for the 21-card pages
        # (the whole site had 251 ads on 12 pages on 2026-12-05, Kretinga district 1).
        targets=(
            *_houses("https://duprocentai.lt/skelbimai/?state=kretingos-raj"),
            _plots("https://duprocentai.lt/skelbimai/?state=kretingos-raj"),
        ),
        spider_args={**_REGION, "max_pages": "3"},
        note=(
            "Plain HTML (WordPress, Essential Real Estate + Elementor), checked 2026-12-05: "
            "Kretingos r. sav. had 1 ad, a homestead. A low-commission agency's own site: 251 "
            "ads in all, 21 a page; the list heading states the count '(N)' and the pager "
            "(`div.paging-navigation`) is drawn only when there is more than one page. The ad "
            "page's type terms (the `property-type-*` classes) are the kind; terms of two "
            "kinds on one ad, or one never seen, are logged as errors. 13 of the 49 cards on "
            "three saved list pages carry no state at all, so the district filter cannot find "
            "an ad of Kretinga district filed without one (not measured further). Both scans "
            "were read by a real crawl on 2026-12-05 and ended ok: the homestead stored, no plot."
        ),
    ),
    Source(
        spider="arasnt",
        label="Aras NT",
        kind=Kind.LISTING,
        fetch_mode=FetchMode.PLAIN,
        delay_s=3,
        schedule=Schedule(hour=5, minute=50),
        # The agency's one list of every ad (17 on 2026-12-05, any kind and place). Both scans
        # walk it; a card's own map data names the district and the ad page's category says
        # what the object is. Not the district filter (/listing_location/kretingos-r/): its
        # terms are tagged by hand and missed one Vydmantai plot on 2026-12-05.
        targets=(
            *_houses("https://arasnt.lt/listings/skelbimai/"),
            _plots("https://arasnt.lt/listings/skelbimai/"),
        ),
        spider_args={**_REGION, "max_pages": "3"},
        note=(
            "Plain HTML (WordPress listing theme), read 2026-12-05: 17 ads in all, 4 in Kretinga "
            "district (3 plots and a commercial building), no house; no plot size field (a line "
            "of the text), a map pin on all but one ad. The list is one page with its own count "
            "(div.lresults-data); /page/2/ served the same list again, so pages after the first "
            "are untested. One Vydmantai plot has no address at all and is not read."
        ),
    ),
    Source(
        spider="eaukcionai",
        label="E. varžytynės",
        kind=Kind.LISTING,
        fetch_mode=FetchMode.PLAIN,
        delay_s=5,
        schedule=Schedule(hour=8, minute=45),
        enabled=False,
        # One list for both scans: the portal's own filters for real estate (estateType=1:
        # plots, buildings, premises, other structures), Kretingos r. sav. (municipality=127)
        # and "Paskelbta ir Vyksta" (announced and running, never finished). The site counts
        # pages from 0. A lot's own objects say which scan it belongs to; a walk per kind would
        # end "empty" most days, and a scan with such a walk is never complete.
        targets=(
            *_houses(
                "https://www.eaukcionai.lt/evs/pages/auctions.do?listType=1&page=0&estateType=1"
                "&municipality=127&stateType=PASKELBTA-IR-VYKSTA"
            ),
            _plots(
                "https://www.eaukcionai.lt/evs/pages/auctions.do?listType=1&page=0&estateType=1"
                "&municipality=127&stateType=PASKELBTA-IR-VYKSTA"
            ),
        ),
        spider_args={**_REGION, "max_pages": "5"},
        note=(
            "OFF until the owner decides how auction lots are shown: a lot is not an ad (a start "
            "price, an end time, often a share of a property), and the feed would show it as an "
            "ordinary house or plot. Government portal (Registrų centras): 5 s between requests. "
            "Plain HTML, checked 2026-12-05: 1 running lot for Kretingos r. sav. (a 1/6 share of "
            "a plot); 20 lots a page, the pager is drawn only past one page. Items carry the "
            "start price as `price`, a title starting 'Varžytynės: ' and `raw_data['auction']` "
            "(start price, end time, lot number, share, kind of organiser). No map pin, no "
            "sold mark (finished lots are not on this list)."
        ),
    ),
    Source(
        spider="rinka",
        label="Rinka.lt",
        kind=Kind.LISTING,
        fetch_mode=FetchMode.PLAIN,
        delay_s=3,
        schedule=Schedule(hour=6, minute=10),
        # A general classifieds site; posters pick a city. "Kretinga" (the town's entry, which
        # also holds ads of villages of the district) and "Kretingos r." are two lists of its
        # own. Both scans walk both whole real-estate lists: the category lists are mostly empty
        # (an empty walk makes a scan never complete) and the ad page's own category and district
        # row decide what is kept.
        targets=(
            *_houses(
                "https://www.rinka.lt/kretinga/nekilnojamojo-turto-skelbimai",
                "https://www.rinka.lt/kretingos-r/nekilnojamojo-turto-skelbimai",
            ),
            _plots(
                "https://www.rinka.lt/kretinga/nekilnojamojo-turto-skelbimai",
                "https://www.rinka.lt/kretingos-r/nekilnojamojo-turto-skelbimai",
            ),
        ),
        spider_args={**_REGION, "max_pages": "8"},
        note=(
            "Plain HTML (Laravel), checked 2026-12-05: 43 real-estate ads in the town's list "
            "(4 pages of 12) and 3 in the district's, of every kind (flats, rentals, wanted "
            "ads); its houses category held 15 ads (posted 2021-02 to 2024-04) and its plots "
            "category 11 (2021-06 to 2026-06), some of them outside the district; the site "
            "marks no ad expired or sold. Each scan "
            "opens every ad page of both lists, about 46. The ad page's own category and "
            "'Miestas / Rajonas' row decide what is kept; no map pin; contacts sit in the "
            "descriptions and are cut. Rental, wanted and swap ads filed under a sale category "
            "are turned away by their title and the opening of their text. When the district's "
            "list (3 ads) empties, its walk is empty and that day's scan counts no removed ad. "
            "Both scans were read by a real crawl on 2026-12-05 and ended ok: 13 houses and 10 "
            "plots stored of 46 ads. The site never expires an ad, so its years-old ads arrive "
            "once as new."
        ),
    ),
    Source(
        spider="naminta",
        label="Naminta",
        kind=Kind.LISTING,
        fetch_mode=FetchMode.PLAIN,
        delay_s=3,
        schedule=Schedule(hour=5, minute=10),
        # The site filters by a POST form whose answer it keeps in the session, so a start URL
        # here names the form's fields (select_tipe: 11 "Namai", 12 "Žemės sklypai";
        # select_savival=127: "Kretingos r. sav.") and the spider sends them as the form, then
        # walks /lt/paieskos-rezultatai/psl=N with the same cookie. Houses (type 11) already
        # hold the homesteads and the garden houses: the sodybos (14) and sodai (15) lists of the
        # district were both found inside it on 2026-12-05.
        targets=(
            *_houses("https://www.naminta.lt/lt/namai?select_tipe=11&select_savival=127"),
            _plots("https://www.naminta.lt/lt/zemes-sklypai?select_tipe=12&select_savival=127"),
        ),
        spider_args={**_REGION, "max_pages": "8"},
        note=(
            "A Klaipėda agency's own site (webmod platform), plain HTML, checked 2026-12-05: "
            "Kretingos r. sav. had 84 houses, homesteads and garden houses (4 pages of 25) and "
            "47 plots (2 pages). The list cards name no district, so the search is sent as the "
            "form and the results page echoes the filter it was drawn for (session_area, "
            "nta_type_search), which the spider checks on every page. A list of fewer than a page "
            "draws no pager. Ad pages carry the district, no map pin and no sold or reserved "
            "mark; the broker's box is not read. Both scans were read by a real crawl on "
            "2026-12-05 and ended ok: 84 houses and 47 plots stored, every card of both lists."
        ),
    ),
    Source(
        spider="remax",
        label="RE/MAX",
        kind=Kind.LISTING,
        fetch_mode=FetchMode.PLAIN,
        delay_s=3,
        schedule=Schedule(hour=5, minute=20),
        # The site's own district filter (`region=16` is Kretingos r. sav.), one list per kind.
        # A homestead is in the house list (an ad page calls it "Namas"), so the house list
        # holds every house kind.
        targets=(
            *_houses("https://remax.lt/paieska?type=house-sell&region=16"),
            _plots("https://remax.lt/paieska?type=land-sell&region=16"),
        ),
        spider_args={**_REGION, "max_pages": "5"},
        note=(
            "Plain HTML (Apache), counted 2026-12-05: 2 houses and 6 plots for "
            "Kretingos r. sav., 12 cards a page, ?page=N; the pager is drawn only when there is "
            "more than one page (the nationwide house list has 9). A list ends by its own pager "
            "or, with none, by the result count it prints. Ad pages carry a map pin in the "
            "static-map slide; no sold or reserved mark was seen on any page. Both scans were "
            "read by a real crawl on 2026-12-05 (2 houses, 6 plots); a pager of the site was "
            "read only on its nationwide house list, never on a district list."
        ),
    ),
    Source(
        spider="savasbustas",
        label="Savas būstas",
        kind=Kind.LISTING,
        fetch_mode=FetchMode.PLAIN,
        delay_s=3,
        schedule=Schedule(hour=5, minute=25),
        # A Šiauliai agency. Its district filter is a path (`/<category>/kretingos-rajone`).
        # Houses are spread over three categories (Namai pardavimui, Sodybos, Sodai), each
        # walked once; plots are the Sklypai list.
        targets=(
            *_houses(
                "https://www.savasbustas.lt/objektai/namai-pardavimui/kretingos-rajone",
                "https://www.savasbustas.lt/objektai/sodybos/kretingos-rajone",
                "https://www.savasbustas.lt/objektai/sodai/kretingos-rajone",
            ),
            _plots("https://www.savasbustas.lt/objektai/sklypai/kretingos-rajone"),
        ),
        spider_args={**_REGION, "max_pages": "4"},
        note=(
            "Plain HTML (Laravel), counted 2026-12-05: 1 house, 2 homesteads, 1 garden house "
            "and 2 plots for Kretingos r., all on one page each (12 ads fit a page, ?page=N, "
            "the pager is drawn only past one page). A list says Rasta: N and the walk ends "
            "when it has seen N. The same object is several records on the site, each with its "
            "own Skelbimo ID: the Daubėnai garden house three times (one per category), the "
            "Kopų g. plot twice with different prices. The spider keeps each record under its "
            "own id and the dedup of the app joins them. A reserved ad shows a Rezervuota badge. "
            "The house scan walks three lists of 1, 2 and 1 ads: when one of them empties, its "
            "walk is empty and that day's scan counts no removed house. Both scans were read "
            "by a real crawl on 2026-12-05 and ended ok: 4 house records and 2 plot records "
            "stored (one garden house under three ids)."
        ),
    ),
    Source(
        spider="facebook",
        label="Facebook (NT Kretinga)",
        kind=Kind.LISTING,
        fetch_mode=FetchMode.PLAYWRIGHT,
        # One page load a scan; the delay only keeps a second request (none is sent) far off.
        delay_s=30,
        timeout_s=900,
        schedule=Schedule(hour=6, minute=30),
        # The public group "Nekilnojamas turtas Kretinga". Both scans load the one group page;
        # the spider sorts the posts into houses and plots.
        targets=(
            *_houses("https://www.facebook.com/groups/2488585661395710/"),
            _plots("https://www.facebook.com/groups/2488585661395710/"),
        ),
        # A feed has no last page: one page load a scan, so the walk is always "cut".
        spider_args={**_REGION, "max_pages": "1"},
        mixed_feed=True,
        enabled=False,
        note=(
            "Off until the owner decides (Facebook's terms forbid automated collection). "
            "Signed out (2026-12-04) the group shows its newest posts, then a login wall; the "
            "spider reads what is on the page before the wall, one page load a scan, never "
            "behind it. A feed has no last page, so removed posts are never detected. Signed in "
            "(the owner's own `pnpm session facebook` and facebook in BROWSER_SESSION_SOURCES) "
            "it would scroll a few steps more: not tested, no account was used. Before it is "
            "switched on a rule for feed sources has to be built: today every scan ends cut, so "
            "a scan with no sale among the newest posts is recorded empty (two in a row message "
            "the owner) and /scans shows the scan-cap warning. The house and the plot scan each "
            "load the group page; stored photo links carry Facebook's expiry."
        ),
    ),
    Source(
        spider="infostatyba",
        label="Infostatyba",
        kind=Kind.GOV,
        fetch_mode=FetchMode.PLAYWRIGHT,
        delay_s=5,
        schedule=Schedule(hour=5, minute=0),
        targets=(Target("", ("https://www.planuojustatyti.lt/statybos-leidimu-paieska",)),),
        spider_args={"max_pages": "20"},
        timeout_s=7200,
        note="Building permits (planuojustatyti.lt). National search, not Kretinga-only yet.",
    ),
    Source(
        spider="tpdris",
        label="TPDRIS",
        kind=Kind.GOV,
        fetch_mode=FetchMode.PLAYWRIGHT,
        delay_s=5,
        schedule=Schedule(hour=4, minute=0, day_of_week="sun"),
        targets=(Target("", ("https://www.tpdris.lt/lt/paieska",)),),
        spider_args={"max_pages": "50"},
        timeout_s=7200,
        note="Territorial planning documents. National search, not Kretinga-only yet.",
    ),
)

_BY_SPIDER: Mapping[str, Source] = MappingProxyType({s.spider: s for s in SOURCES})
if len(_BY_SPIDER) != len(SOURCES):
    raise ValueError("Source registry has duplicate spider names")


def get_source(spider: str) -> Source:
    try:
        return _BY_SPIDER[spider]
    except KeyError:
        raise ValueError(f"Unknown source {spider!r}; registered: {sorted(_BY_SPIDER)}") from None


def scheduled_sources() -> tuple[Source, ...]:
    """Sources that get a beat entry."""
    return tuple(s for s in SOURCES if s.enabled)
