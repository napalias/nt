"""The owner's site list on a page (/sites): every site in sites.yml with its state, and a box
to paste links into. Pasted links become items waiting for a crawler (sites_file.add_links);
/project:add-sites in Claude Code builds the crawlers. Also the suggestions of site discovery
(apps/listings/discovery.py): sites the Brave Search API found, which the owner adds to the list
or dismisses. Mac only: the LAN gateway's allowlist does not name these routes."""

from __future__ import annotations

from datetime import datetime

from django.conf import settings
from django.shortcuts import get_object_or_404
from ninja import Router, Schema
from ninja.errors import HttpError

from apps.listings import discovery, sites_file
from apps.listings.models import DiscoveredSite, DiscoveryRun
from apps.listings.sources import get_source

router = Router(tags=["sites"])

# How much pasted text one request may carry (a long list of links is a few kB).
MAX_PASTE_CHARS = 100_000


class SiteOut(Schema):
    name: str
    url: str
    spider: str
    note: str
    state: str  # on | off | skip | new | unknown (a spider the registry does not have)


class ExampleOut(Schema):
    url: str
    title: str
    query: str  # the search phrase that found this page


class SuggestionOut(Schema):
    id: int
    host: str
    url: str
    title: str
    description: str
    examples: list[ExampleOut]
    searches: list[str]
    first_seen_at: datetime
    times_seen: int


class DiscoveryRunOut(Schema):
    started_at: datetime
    finished_at: datetime | None
    searches_sent: int
    results: int
    new_sites: int
    error: str  # a short Lithuanian text when the run stopped early, else ""


class DiscoveryOut(Schema):
    enabled: bool  # BRAVE_SEARCH_API_KEY is set
    last_run: DiscoveryRunOut | None
    searches: list[str]  # the phrases in sites.yml (read-only here)
    suggestions: list[SuggestionOut]  # status "suggested", newest first


class SitesOut(Schema):
    sites: list[SiteOut]
    errors: list[str]  # where sites.yml and apps/listings/sources.py disagree
    file: str  # where the list lives, for the page's help line
    discovery: DiscoveryOut


class SuggestionActionOut(Schema):
    id: int
    status: str  # added | dismissed


class LinksIn(Schema):
    text: str


class AddedOut(Schema):
    name: str
    url: str


class DuplicateOut(Schema):
    url: str
    existing: str  # the item already in the file for that site


class LinksOut(Schema):
    found: int
    added: list[AddedOut]
    duplicates: list[DuplicateOut]


def _state(site: sites_file.Site) -> str:
    if site.spider:
        try:
            return "on" if get_source(site.spider).enabled else "off"
        except ValueError:
            return "unknown"
    return "new" if site.wanted else "skip"


def _check_origin(request) -> None:
    """Only the app's own pages may write the file; a tool (curl, tests) sends no Origin."""
    origin = (request.headers.get("Origin") or "").rstrip("/")
    allowed = {
        o.rstrip("/") for o in (*settings.LIVE_BROWSER_ALLOWED_ORIGINS, settings.APP_BASE_URL) if o
    }
    if origin and origin not in allowed:
        raise HttpError(403, "Šis adresas negali keisti svetainių sąrašo")


def _discovery(report: sites_file.Report) -> DiscoveryOut:
    suggestions = DiscoveredSite.objects.filter(status=DiscoveredSite.Status.SUGGESTED)[
        : settings.SITE_DISCOVERY_LIST_MAX
    ]
    return DiscoveryOut(
        enabled=discovery.enabled(),
        last_run=DiscoveryRunOut.model_validate(run, from_attributes=True)
        if (run := DiscoveryRun.objects.first())
        else None,
        searches=report.searches,
        suggestions=[
            SuggestionOut(
                id=row.pk,
                host=row.host,
                url=row.url,
                title=row.title,
                description=row.description,
                examples=[
                    ExampleOut(
                        url=e.get("url", ""), title=e.get("title", ""), query=e.get("query", "")
                    )
                    for e in row.examples
                ],
                searches=row.searches,
                first_seen_at=row.first_seen_at,
                times_seen=row.times_seen,
            )
            for row in suggestions
        ],
    )


@router.get("/", response=SitesOut)
def list_sites(request):
    report = sites_file.load(sites_file.SITES_FILE)
    return SitesOut(
        sites=[
            SiteOut(name=s.name, url=s.url, spider=s.spider, note=s.note, state=_state(s))
            for s in report.sites
        ],
        errors=report.errors,
        file="sites.yml",
        discovery=_discovery(report),
    )


@router.post("/discover", response=DiscoveryRunOut)
def discover_now(request):
    """Run site discovery now, in this request: at most SITE_DISCOVERY_MAX_SEARCHES requests to
    Brave a second apart, so it takes about ten seconds. 409 while no key is set."""
    _check_origin(request)
    if not discovery.enabled():
        raise HttpError(409, "Paieška išjungta: nėra BRAVE_SEARCH_API_KEY")
    run = discovery.run_discovery()
    if run is None:  # the key vanished between the two lines
        raise HttpError(409, "Paieška išjungta: nėra BRAVE_SEARCH_API_KEY")
    return DiscoveryRunOut.model_validate(run, from_attributes=True)


def _open_suggestion(suggestion_id: int) -> DiscoveredSite:
    row = get_object_or_404(DiscoveredSite, pk=suggestion_id)
    if row.status != DiscoveredSite.Status.SUGGESTED:
        raise HttpError(409, "Šis pasiūlymas jau išspręstas")
    return row


@router.post("/suggestions/{suggestion_id}/add", response=SuggestionActionOut)
def add_suggestion(request, suggestion_id: int):
    """Put the suggested site into sites.yml (waiting for a crawler) and mark it added."""
    _check_origin(request)
    row = _open_suggestion(suggestion_id)
    try:
        discovery.add_suggestion(row)
    except ValueError as exc:
        raise HttpError(409, f"Sąrašas nepakeistas: {exc}") from exc
    return SuggestionActionOut(id=row.pk, status=row.status)


@router.post("/suggestions/{suggestion_id}/dismiss", response=SuggestionActionOut)
def dismiss_suggestion(request, suggestion_id: int):
    """ "Nedomina": the site is never suggested again (the row stays)."""
    _check_origin(request)
    row = _open_suggestion(suggestion_id)
    discovery.dismiss_suggestion(row)
    return SuggestionActionOut(id=row.pk, status=row.status)


@router.post("/links", response=LinksOut)
def add_links(request, payload: LinksIn):
    """Add every pasted link whose site is not listed yet. One item per site."""
    _check_origin(request)
    if len(payload.text) > MAX_PASTE_CHARS:
        raise HttpError(422, "Per daug teksto vienu kartu")
    try:
        result = sites_file.add_links(payload.text, path=sites_file.SITES_FILE)
    except ValueError as exc:
        raise HttpError(409, f"Sąrašas nepakeistas: {exc}") from exc
    return LinksOut(
        found=result.found,
        added=[AddedOut(name=s.name, url=s.url) for s in result.added],
        duplicates=[DuplicateOut(url=u, existing=e) for u, e in result.duplicates],
    )
