"""Site discovery: ask the Brave Search API for ad sites the app does not scan yet.

The search phrases live in `sites.yml` (`searches:`). `run_discovery` sends each one to the
official Brave Search API, and every result host that is not in sites.yml, not on the ignore list
and not already added or dismissed becomes a `DiscoveredSite` suggestion on /sites. The owner
decides: "Pridėti į sąrašą" appends the site to sites.yml (`add_suggestion`, then
/project:add-sites builds the crawler), "Nedomina" dismisses it for good.

Only the search API is called. No result page is fetched: no crawling, nothing that needs
evasion. Without `BRAVE_SEARCH_API_KEY` nothing happens at all.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import urlsplit

import requests
from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.listings import sites_file
from apps.listings.models import DiscoveredSite, DiscoveryRun

logger = logging.getLogger(__name__)

# What the page shows when a run stops early (also stored on DiscoveryRun.error).
ERROR_BAD_KEY = "Raktas netinka"
ERROR_RATE_LIMIT = "Per daug užklausų, bandykite vėliau"
ERROR_NO_SEARCHES = "Faile sites.yml nėra paieškos frazių"
ERROR_SOME_FAILED = "Dalis paieškų nepavyko"

DESCRIPTION_CHARS = 500
TITLE_CHARS = 300
URL_CHARS = 1000
HOST_CHARS = 255


def enabled() -> bool:
    return bool(settings.BRAVE_SEARCH_API_KEY)


def _ignored(url: str) -> bool:
    """A host (or a subdomain of one) on the ignore list: never an ad site."""
    hostname = (urlsplit(url).hostname or "").lower().removeprefix("www.")
    return any(
        hostname == h or hostname.endswith(f".{h}")
        for h in (
            x.strip().lower().removeprefix("www.") for x in settings.SITE_DISCOVERY_IGNORE_HOSTS
        )
        if h
    )


@dataclass
class _Tally:
    sent: int = 0
    failed: int = 0
    results: int = 0
    new_sites: int = 0
    error: str = ""


class _Stop(Exception):
    """The run must stop now (bad key, rate limit); the text is shown on /sites."""


def _search(session: requests.Session, phrase: str) -> list[dict] | None:
    """One request: the results, or None when this phrase failed (it is skipped). Raises
    _Stop for a rejected key or a rate limit."""
    try:
        response = session.get(
            settings.BRAVE_SEARCH_URL,
            params={
                "q": phrase,
                "country": settings.SITE_DISCOVERY_COUNTRY,
                "search_lang": settings.SITE_DISCOVERY_LANGUAGE,
                "count": settings.SITE_DISCOVERY_RESULTS_PER_SEARCH,
            },
            headers={
                "Accept": "application/json",
                "X-Subscription-Token": settings.BRAVE_SEARCH_API_KEY,
            },
            timeout=settings.SITE_DISCOVERY_TIMEOUT_S,
        )
    except requests.RequestException as exc:
        # The message of a requests error can carry the URL, never the key (it is a header).
        logger.warning("Site discovery: search %r failed: %s", phrase, type(exc).__name__)
        return None
    if response.status_code in (401, 403):
        raise _Stop(ERROR_BAD_KEY)
    if response.status_code == 429:
        raise _Stop(ERROR_RATE_LIMIT)
    if response.status_code != 200:
        logger.warning("Site discovery: search %r answered %s", phrase, response.status_code)
        return None
    try:
        body = response.json()
    except ValueError:
        logger.warning("Site discovery: search %r did not answer JSON", phrase)
        return None
    try:
        results = body["web"]["results"]
    except (KeyError, TypeError):
        # A search with no web results has no "web" key at all.
        results = []
    return [r for r in results if isinstance(r, dict)]


def _merge_examples(old: list, new_example: dict, limit: int) -> list[dict]:
    """Newest first, one entry per url, at most `limit`."""
    merged = [new_example] + [e for e in old if e.get("url") != new_example["url"]]
    return merged[:limit]


def _record(
    result: dict, phrase: str, known: frozenset[str], counted: set[str], tally: _Tally
) -> None:
    url = str(result.get("url") or "").strip()
    if not url or len(url) > URL_CHARS or urlsplit(url).scheme not in ("http", "https"):
        return
    host = sites_file.site_host(url)
    if not host or len(host) > HOST_CHARS or _ignored(url):
        return
    tally.results += 1
    if host in known:
        return
    title = str(result.get("title") or "")[:TITLE_CHARS]
    description = str(result.get("description") or "")[:DESCRIPTION_CHARS]
    example = {"url": url, "title": title, "query": phrase}
    limit = settings.SITE_DISCOVERY_EXAMPLES
    now = timezone.now()
    with transaction.atomic():
        row, created = DiscoveredSite.objects.select_for_update().get_or_create(
            host=host,
            defaults={
                "url": url,
                "title": title,
                "description": description,
                "examples": [example],
                "searches": [phrase],
                "first_seen_at": now,
                "last_seen_at": now,
            },
        )
        if created:
            counted.add(host)
            tally.new_sites += 1
            return
        if row.status != DiscoveredSite.Status.SUGGESTED:
            return  # added or dismissed: the owner has decided
        row.examples = _merge_examples(row.examples, example, limit)
        if phrase not in row.searches:
            row.searches = [*row.searches, phrase]
        if not row.title and title:
            row.title = title
        if not row.description and description:
            row.description = description
        row.last_seen_at = now
        if host not in counted:  # one sighting per run, however many results name the host
            row.times_seen += 1
            counted.add(host)
        row.save()


def run_discovery(
    session: requests.Session | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> DiscoveryRun | None:
    """Send the phrases of sites.yml to Brave and store what is new. Returns the run record,
    or None when there is no key (then nothing is sent and nothing recorded)."""
    if not enabled():
        logger.info("Site discovery is off: BRAVE_SEARCH_API_KEY is not set")
        return None
    report = sites_file.load(sites_file.SITES_FILE)
    run = DiscoveryRun.objects.create()
    phrases = report.searches[: settings.SITE_DISCOVERY_MAX_SEARCHES]
    tally = _Tally()
    try:
        if not phrases:
            tally.error = ERROR_NO_SEARCHES
            return run
        known = frozenset(sites_file.site_host(s.url) for s in report.sites)
        own_session = session is None
        session = session or requests.Session()
        counted: set[str] = set()
        try:
            for index, phrase in enumerate(phrases):
                if index:
                    sleep(settings.SITE_DISCOVERY_GAP_S)
                tally.sent += 1
                try:
                    results = _search(session, phrase)
                except _Stop as stop:
                    tally.error = str(stop)
                    break
                if results is None:
                    tally.failed += 1
                    continue
                for result in results:
                    _record(result, phrase, known, counted, tally)
        finally:
            if own_session:
                session.close()
        if not tally.error and tally.failed:
            tally.error = f"{ERROR_SOME_FAILED} ({tally.failed} iš {tally.sent})"
        return run
    finally:
        run.finished_at = timezone.now()
        run.searches_sent = tally.sent
        run.results = tally.results
        run.new_sites = tally.new_sites
        run.error = tally.error
        run.save()
        logger.info(
            "Site discovery: %s searches, %s results, %s new sites%s",
            tally.sent,
            tally.results,
            tally.new_sites,
            f", stopped: {tally.error}" if tally.error else "",
        )


def add_suggestion(row: DiscoveredSite) -> sites_file.AddResult:
    """Append the suggested site to sites.yml (as a site waiting for a crawler) and mark it
    added. A site that is already in the file counts as added too. Raises ValueError when
    sites.yml has problems: nothing is written and the status stays."""
    result = sites_file.add_links(row.url, path=sites_file.SITES_FILE)
    row.status = DiscoveredSite.Status.ADDED
    row.save(update_fields=["status"])
    return result


def dismiss_suggestion(row: DiscoveredSite) -> None:
    """ "Nedomina": never suggested again. The row stays (nothing is ever deleted)."""
    row.status = DiscoveredSite.Status.DISMISSED
    row.save(update_fields=["status"])
