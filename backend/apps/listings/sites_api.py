"""The owner's site list on a page (/sites): every site in sites.yml with its state, and a box
to paste links into. Pasted links become items waiting for a crawler (sites_file.add_links);
/project:add-sites in Claude Code builds the crawlers. Mac only: the LAN gateway's allowlist
does not name these routes."""

from __future__ import annotations

from django.conf import settings
from ninja import Router, Schema
from ninja.errors import HttpError

from apps.listings import sites_file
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


class SitesOut(Schema):
    sites: list[SiteOut]
    errors: list[str]  # where sites.yml and apps/listings/sources.py disagree
    file: str  # where the list lives, for the page's help line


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
    )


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
