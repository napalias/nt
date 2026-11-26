"""The owner's list of sites (`backend/sites.yml`, also at the repo root) checked against the
source registry (`apps/listings/sources.py`).

The file is the owner's inventory: every site the app checks, plus the ones he wants checked
next. The registry stays the one place that says how a site is crawled and whether it is on.
`check` says what is new (a site with no crawler yet), what is skipped, and where the two
disagree. Plain Python like the registry; the one Django import is `settings`, for the
longest `searches:` list.

The file may also hold a top-level `searches:` list of phrases for site discovery
(apps/listings/discovery.py): what the Brave Search API is asked, weekly, to find sites the app
does not scan yet.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

import yaml
from django.conf import settings

from apps.listings.sources import SOURCES, Source

SITES_FILE = Path(__file__).resolve().parents[2] / "sites.yml"

FIELDS = frozenset({"name", "url", "spider", "status", "note"})
SKIP = "skip"


@dataclass(frozen=True)
class Site:
    name: str
    url: str
    spider: str = ""
    status: str = ""
    note: str = ""

    @property
    def wanted(self) -> bool:
        """Waiting for a crawler: no spider yet and not skipped."""
        return not self.spider and self.status != SKIP


@dataclass
class Report:
    sites: list[Site] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    # The phrases site discovery sends to the search API (the optional `searches:` list).
    searches: list[str] = field(default_factory=list)

    @property
    def wanted(self) -> list[Site]:
        return [s for s in self.sites if s.wanted]

    @property
    def skipped(self) -> list[Site]:
        return [s for s in self.sites if s.status == SKIP]

    @property
    def linked(self) -> list[Site]:
        return [s for s in self.sites if s.spider]


def _url_key(url: str) -> str:
    """Host without www. plus path without a trailing slash: one site, however it is typed."""
    parts = urlsplit(url.strip())
    host = (parts.hostname or "").lower().removeprefix("www.")
    return f"{host}{parts.path.rstrip('/')}"


def _parse_item(index: int, raw: object, errors: list[str]) -> Site | None:
    where = f"item {index + 1}"
    if not isinstance(raw, dict):
        errors.append(f"{where}: expected name/url fields, got {type(raw).__name__}")
        return None
    unknown = sorted(set(raw) - FIELDS)
    if unknown:
        errors.append(
            f"{where}: unknown field(s) {', '.join(unknown)} (allowed: {', '.join(sorted(FIELDS))})"
        )
    values = {k: "" if raw.get(k) is None else str(raw.get(k)).strip() for k in FIELDS}
    if values["name"]:
        where = f"{where} ({values['name']})"
    else:
        errors.append(f"{where}: name is missing")
    url = values["url"]
    if not url:
        errors.append(f"{where}: url is missing")
        return None
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        errors.append(f"{where}: url must start with http:// or https:// ({url})")
        return None
    if values["status"] not in ("", SKIP):
        errors.append(f"{where}: status can only be '{SKIP}' (or left out)")
    if values["spider"] and values["status"] == SKIP:
        errors.append(f"{where}: has a spider and status skip; switch a crawler off in sources.py")
    return Site(**values)


def parse(text: str) -> Report:
    report = Report()
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        line = f" on line {mark.line + 1}" if mark is not None else ""
        report.errors.append(f"sites.yml is not valid YAML{line}: {getattr(exc, 'problem', exc)}")
        return report
    items = data.get("sites") if isinstance(data, dict) else None
    if not isinstance(items, list):
        report.errors.append("sites.yml needs a top-level 'sites:' list")
        return report
    for index, raw in enumerate(items):
        site = _parse_item(index, raw, report.errors)
        if site is not None:
            report.sites.append(site)
    report.searches = _parse_searches(data.get("searches"), report.errors)
    return report


def _parse_searches(raw: object, errors: list[str]) -> list[str]:
    """The optional top-level `searches:` list: non-empty, distinct texts, at most
    SITE_DISCOVERY_MAX_SEARCHES_LISTED of them."""
    if raw is None:
        return []
    if not isinstance(raw, list):
        errors.append("'searches:' must be a list of search phrases")
        return []
    searches: list[str] = []
    seen: set[str] = set()
    for index, item in enumerate(raw):
        where = f"search {index + 1}"
        if not isinstance(item, str) or not item.strip():
            errors.append(f"{where}: a search phrase must be a non-empty text")
            continue
        phrase = " ".join(item.split())
        if phrase.casefold() in seen:
            errors.append(f"{where}: '{phrase}' is listed twice")
            continue
        seen.add(phrase.casefold())
        searches.append(phrase)
    limit = settings.SITE_DISCOVERY_MAX_SEARCHES_LISTED
    if len(searches) > limit:
        errors.append(f"'searches:' has {len(searches)} phrases; the most allowed is {limit}")
    return searches


def check(text: str, sources: Iterable[Source] = SOURCES) -> Report:
    """Parse the file and compare it with the registry."""
    report = parse(text)
    registry = {s.spider: s for s in sources}
    seen_urls: dict[str, str] = {}
    seen_spiders: set[str] = set()
    for site in report.sites:
        key = _url_key(site.url)
        if key in seen_urls:
            report.errors.append(f"{site.name}: same url as {seen_urls[key]} ({site.url})")
        seen_urls.setdefault(key, site.name)
        if not site.spider:
            continue
        if site.spider not in registry:
            report.errors.append(
                f"{site.name}: spider '{site.spider}' is not in apps/listings/sources.py"
            )
        if site.spider in seen_spiders:
            report.errors.append(f"{site.name}: spider '{site.spider}' is listed twice")
        seen_spiders.add(site.spider)
    for name in registry:
        if name not in seen_spiders:
            report.errors.append(
                f"sources.py has '{name}' ({registry[name].label}) but sites.yml does not list it"
            )
    return report


def load(path: Path = SITES_FILE) -> Report:
    return check(path.read_text(encoding="utf-8"))


# --- Pasted links ------------------------------------------------------------------------------

# A full address, or a bare one the owner typed ("auroras.lt", "www.x.lt/namai"). Trailing
# punctuation from a sentence or a list is not part of it.
_LINK = re.compile(
    r"(?:https?://)?(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,24}(?::\d+)?(?:/[^\s<>\"']*)?",
    re.IGNORECASE,
)
_TRAILING = ".,;:!?)]}»\"'"


def extract_links(text: str) -> list[str]:
    """Every address in the pasted text, in order, as https:// URLs. Emails are not links."""
    links = []
    for match in _LINK.finditer(text):
        start = match.start()
        if start > 0 and text[start - 1] == "@":
            continue  # the domain of an e-mail address
        link = match.group(0).rstrip(_TRAILING)
        if not re.match(r"https?://", link, re.IGNORECASE):
            link = f"https://{link}"
        links.append(link)
    return links


# Hosts where each page is someone else's (a group, a profile): there the whole address names
# the site, so two Facebook groups are two items.
_SHARED_HOSTS = frozenset(
    {"facebook.com", "m.facebook.com", "instagram.com", "linkedin.com", "youtube.com"}
)


def site_host(url: str) -> str:
    """The site an address belongs to: its host without www., lower case (on a shared host
    such as facebook.com, the host and path)."""
    host = (urlsplit(url).hostname or "").lower().removeprefix("www.")
    return _url_key(url) if host in _SHARED_HOSTS else host


def _searches_key_after_sites(text: str) -> int | None:
    """Offset of the `searches:` line when it is written below `sites:` (top level)."""
    sites_at = re.search(r"^sites:", text, re.MULTILINE)
    searches_at = re.search(r"^searches:", text, re.MULTILINE)
    if sites_at and searches_at and searches_at.start() > sites_at.start():
        return searches_at.start()
    return None


@dataclass
class AddResult:
    added: list[Site] = field(default_factory=list)
    # (pasted link, name of the item already in the file for that site)
    duplicates: list[tuple[str, str]] = field(default_factory=list)
    found: int = 0  # links found in the pasted text


def _yaml_str(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)  # a JSON string is a valid YAML scalar


def add_links(text: str, path: Path = SITES_FILE, today: date | None = None) -> AddResult:
    """Append every pasted link whose site is not in the file yet, as a site waiting for a
    crawler. One item per site: a link to a site already listed (by host, www. ignored),
    or pasted twice, is reported, not added. Appends text, so the owner's comments and
    layout stay; the file is checked before it is written and left alone on any doubt."""
    original = path.read_text(encoding="utf-8")
    report = parse(original)
    if report.errors:
        raise ValueError("sites.yml has problems; fix them first: " + "; ".join(report.errors))
    known = {site_host(s.url): s.name for s in report.sites}
    result = AddResult()
    links = extract_links(text)
    result.found = len(links)
    for link in links:
        host = site_host(link)
        if host in known:
            result.duplicates.append((link, known[host]))
            continue
        site = Site(name=host, url=link)
        known[host] = site.name
        result.added.append(site)
    if not result.added:
        return result
    when = (today or date.today()).isoformat()
    lines = [f"\n  # --- Pasted {when}: waiting for a crawler (/project:add-sites) ---\n"]
    for site in result.added:
        lines.append(f"  - name: {_yaml_str(site.name)}\n    url: {_yaml_str(site.url)}\n")
    updated = original if original.endswith("\n") else original + "\n"
    block = "".join(lines)
    # New items end the `sites:` list. When `searches:` is written below it, they go in front
    # of that key, or they would land in the wrong list.
    cut = _searches_key_after_sites(updated)
    if cut is None:
        updated += block
    else:
        updated = updated[:cut] + block.lstrip("\n") + "\n" + updated[cut:]
    after = parse(updated)
    if after.errors or len(after.sites) != len(report.sites) + len(result.added):
        raise ValueError("Adding the links would break sites.yml; nothing was written")
    path.write_text(updated, encoding="utf-8")
    return result
