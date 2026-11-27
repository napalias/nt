"""Which web pages may change things through the app: the wall against other sites in the
owner's own browser.

There is no login on localhost, on purpose. What guards the app instead is that only its own
pages may change anything. Without this, any page open in the owner's browser (an ad script
on a portal page included) could send a POST to http://127.0.0.1:8000/api/...: a plain form,
or a fetch with no body or a text/plain one, needs no CORS preflight, and Ninja reads a JSON
body whatever its Content-Type says. The page cannot read the answer, but the write happens
(paid AI calls, the digest, scans, a new Wi-Fi key). And a page that points its own domain at
127.0.0.1 (DNS rebinding) could read the API as well. `OriginMiddleware` checks two things
before any view runs:

1. Host. Only the names in ALLOWED_HOSTS are answered (config/settings/dev.py: APP_HOSTS and
   LAN_HOST); any other gets a plain 400. A rebinding page sends its own domain as Host, so it
   never reaches a view. The 400 is written here instead of raised: with DEBUG on, Django's own
   page for a refused Host lists the settings and the environment, and that page could read it.
2. Writes. Any request that is not GET, HEAD, OPTIONS or TRACE, whatever its path, is refused
   with 403 when it comes from another site: an `Origin` that is not one of the app's own
   (`app_origins`, or the backend's own address, which serves the admin and /api/docs), or
   `Sec-Fetch-Site: cross-site`. A request with neither header passes: curl, the Django test
   client, SvelteKit's server-side fetch, the workers. A browser always sends Origin with a
   cross-site write, so a web page cannot use that gap. The GET routes that change something
   (`WRITING_GETS`) get the same check.

Phones: the gateway's requests carry the phone page's origin, http://LAN_HOST:LAN_PORT, which
counts as the app's own once LAN_HOST is known. LanGatewayMiddleware then applies the
gateway's allowlist; both must pass.

Opening the live browser and writing sites.yml keep the narrower list they always had
(`require_mac_page`): APP_BASE_URL and LIVE_BROWSER_ALLOWED_ORIGINS only.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Iterable
from urllib.parse import urlsplit

from django.conf import settings
from django.core.exceptions import DisallowedHost
from django.http import HttpRequest, HttpResponse, HttpResponseBadRequest, JsonResponse
from ninja.errors import HttpError

logger = logging.getLogger(__name__)
host_logger = logging.getLogger("django.security.DisallowedHost")

# What a browser may send from any page without the server's say: everything else is a write.
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS", "TRACE"})

# GET routes that change something, held to the write rule too. Each layer read queues a
# GeoPortal sync (apps/cadastre/api.py `_trigger_sync_if_empty`) for a map area the database
# has nothing for; an <img> tag on another site must not start those.
WRITING_GETS = re.compile(r"/api/layers/(?:cadastre|heritage|restrictions)")

CROSS_SITE_DETAIL = (
    "Užklausa iš kitos svetainės atmesta: duomenis keisti gali tik pačios programos puslapiai."
)

_DEFAULT_PORTS = {"http": 80, "https": 443}


def origin_of(value: str, *, exact: bool = False) -> str | None:
    """`scheme://host[:port]` the way a browser writes it in an Origin header (lower case, no
    default port, no trailing slash), or None when `value` is not an http(s) origin. `exact`
    (for a header) also refuses a path, a query or user info; a setting may carry a path
    (APP_BASE_URL) and only its origin counts."""
    text = value.strip()
    if not exact:
        text = text.rstrip("/")
    try:
        parts = urlsplit(text)
        port = parts.port
    except ValueError:
        return None
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    if scheme not in _DEFAULT_PORTS or not host or "@" in parts.netloc:
        return None
    if exact and (parts.path or parts.query or parts.fragment or text[-1] in "?#"):
        return None
    if ":" in host:  # IPv6, written in brackets
        host = f"[{host}]"
    if port is None or port == _DEFAULT_PORTS[scheme]:
        return f"{scheme}://{host}"
    return f"{scheme}://{host}:{port}"


def _origins(values: Iterable[str]) -> frozenset[str]:
    return frozenset(o for value in values if value and (o := origin_of(value)) is not None)


def lan_origin() -> str | None:
    """The origin phones on the home Wi-Fi open the app at (the LAN gateway), once the Mac's
    address is known (`pnpm start` passes LAN_HOST in)."""
    host = settings.LAN_HOST.strip()
    return origin_of(f"http://{host}:{settings.LAN_PORT}") if host else None


def mac_origins() -> frozenset[str]:
    """The Mac's own pages: the dev server's addresses the live browser accepts, and
    APP_BASE_URL. The narrow list of the live browser and sites.yml."""
    return _origins([*settings.LIVE_BROWSER_ALLOWED_ORIGINS, settings.APP_BASE_URL])


def app_origins() -> frozenset[str]:
    """Every origin the app's pages are served at: the Mac's, APP_ORIGINS (the dev server; a
    private copy of scripts/wt.sh adds its gateway) and the LAN gateway's."""
    lan = lan_origin()
    return mac_origins() | _origins(settings.APP_ORIGINS) | ({lan} if lan else frozenset())


def cross_site(request: HttpRequest, allowed: frozenset[str]) -> bool:
    """The request comes from a page of another site: `Sec-Fetch-Site: cross-site`, or an
    Origin not in `allowed`. Neither header (a tool, not a browser page) is not cross-site."""
    if request.headers.get("Sec-Fetch-Site", "").strip().lower() == "cross-site":
        return True
    sent = request.headers.get("Origin", "")
    if not sent:
        return False
    return origin_of(sent, exact=True) not in allowed


def is_write(request: HttpRequest) -> bool:
    method = (request.method or "").upper()
    return method not in SAFE_METHODS or (
        method in {"GET", "HEAD"} and writes_on_get(request.path_info)
    )


def writes_on_get(path: str) -> bool:
    return WRITING_GETS.fullmatch(path) is not None


def require_mac_page(request: HttpRequest, detail: str) -> None:
    """For the routes only the Mac's own pages may use (opening the live browser, writing
    sites.yml): 403 with `detail` for anything else that a browser page sent."""
    if cross_site(request, mac_origins()):
        _log_refusal(request, "mac-only route")
        raise HttpError(403, detail)


def _log_refusal(request: HttpRequest, why: str) -> None:
    # The path only: a query string can carry anything.
    logger.warning(
        "Refused %s %s (%s): Origin %r, Sec-Fetch-Site %r",
        request.method,
        request.path_info,
        why,
        request.headers.get("Origin", "")[:200],
        request.headers.get("Sec-Fetch-Site", "")[:40],
    )


class OriginMiddleware:
    """The Host check and the cross-site write rule, for every request (see the top)."""

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        try:
            host = request.get_host()
        except DisallowedHost as exc:
            host_logger.warning("%s", exc)
            return HttpResponseBadRequest("Bad Request (400)", content_type="text/plain")
        if is_write(request):
            own = origin_of(f"{request.scheme}://{host}")
            allowed = app_origins() | ({own} if own else frozenset())
            if cross_site(request, allowed):
                _log_refusal(request, "cross-site write")
                return JsonResponse({"detail": CROSS_SITE_DETAIL}, status=403)
        return self.get_response(request)
