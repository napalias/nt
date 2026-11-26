"""Sharing the app with phones and other devices on the home Wi-Fi: the LAN door's policy.

The `lan_gateway` compose service (nginx, `lan_gateway/templates/default.conf.template`) is the
one way in from the network and the one port of the stack published on 0.0.0.0. Before it
forwards any request it asks `GET /api/lan/auth` (lan_api.py), which calls `decide` below.
nginx holds no secret and no policy beyond routing; everything that decides lives here:

1. sharing is on (`UserSettings.lan_share_enabled`),
2. the device holds the `nt_lan` cookie equal to the current key (`lan_share_token`), set by
   opening the join link `/lan/join?key=<key>`; a new key signs every device out,
3. the method and path are on the allowlist below. Everything else is denied, so a new API
   route or page stays Mac-only until it is added here (and to the tests).

`LanGatewayMiddleware` applies the same rules again to every API request the gateway forwards,
so a mistake in the nginx config does not open the API. The gateway marks its requests with
`X-NT-Lan-Gateway`, overwriting whatever a client sent. A request without the mark (the Mac's
own browser through 127.0.0.1:8000 or the Vite proxy) is never touched: forging the mark can
only make a request more restricted, never less.
"""

from __future__ import annotations

import hmac
import re
import secrets
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from enum import StrEnum

from django.conf import settings
from django.http import HttpRequest, HttpResponse, JsonResponse

from apps.personal.models import UserSettings

COOKIE_NAME = "nt_lan"
# Set by the gateway on every request it forwards to the backend (never by a client: nginx
# overwrites it). Django sees it as META["HTTP_X_NT_LAN_GATEWAY"].
GATEWAY_HEADER = "X-NT-Lan-Gateway"
GATEWAY_VALUE = "1"
# The join key travels from nginx to Django in this header, not in the URL, so the backend's
# request log never holds it.
JOIN_KEY_HEADER = "X-NT-Lan-Key"
# What the gateway's auth subrequest says about the request it is deciding on.
ORIGINAL_METHOD_HEADER = "X-Original-Method"
ORIGINAL_URI_HEADER = "X-Original-URI"
# The join link a device opens (served by the gateway) and the backend route behind it.
JOIN_PUBLIC_PATH = "/lan/join"
JOIN_API_PATH = "/api/lan/join"
# Where a device lands after joining.
LANDING_PATH = "/listings"


class Verdict(StrEnum):
    ALLOW = "allow"
    # Sharing is off, or this device has no valid cookie: 401.
    NOT_JOINED = "not_joined"
    # A joined device asked for something only the Mac may do (or a malformed URI): 403.
    MAC_ONLY = "mac_only"


@dataclass(frozen=True)
class ShareState:
    enabled: bool
    token: str


def load_state() -> ShareState:
    row = UserSettings.load()
    return ShareState(enabled=row.lan_share_enabled, token=row.lan_share_token)


def is_joined(state: ShareState, cookie: str | None) -> bool:
    """Sharing is on and the cookie is the current key. Constant-time compare."""
    if not state.enabled or not state.token or not cookie:
        return False
    return hmac.compare_digest(cookie.encode(), state.token.encode())


# --- The allowlist ------------------------------------------------------------------------

READ = frozenset({"GET", "HEAD"})
_ID = r"[0-9]{1,18}"


def _rules(entries: Iterable[tuple[frozenset[str], str]]):
    return tuple((methods, re.compile(pattern)) for methods, pattern in entries)


# What the allowed pages call (frontend/src/lib/api/app.ts, market.ts, lan.ts), and nothing
# else. Matched against the whole path; the query string is free (filters).
API_RULES = _rules(
    [
        # The list, triage, progress (feed), the map (points), the ad page and compare (detail).
        (READ, r"/api/listings/"),
        (READ, r"/api/listings/map"),
        (READ, rf"/api/listings/{_ID}"),
        # Market context and similar ads on the ad page.
        (READ, rf"/api/market/context/{_ID}"),
        (READ, rf"/api/market/similar/{_ID}"),
        # Read parts the pages load to render: the home point and radius, the disliked areas,
        # the saved filters (choosing one; editing them is Mac-only).
        (READ, r"/api/me/settings"),
        (READ, r"/api/me/disliked-locations"),
        (READ, r"/api/searches"),
        # Marks: favourite, note, stage, viewing date, reminder, hidden, rejected (one PUT).
        (frozenset({"PUT"}), rf"/api/me/listings/{_ID}/mark"),
        (frozenset({"POST"}), r"/api/me/listings/seen"),
        # "Nepatinka ši vieta" and its undo. Their bodies are narrowed in api.py
        # (`dislike_create_allowed`, `dislike_patch_allowed`).
        (frozenset({"POST"}), r"/api/me/disliked-locations"),
        (frozenset({"PATCH"}), rf"/api/me/disliked-locations/{_ID}"),
        # "Am I on a LAN device?" (frontend/src/lib/lan.svelte.ts).
        (READ, r"/api/lan/me"),
    ]
)

# Pages a device may open. `/` only redirects to /listings. Page queries are free (filters).
PAGE_RULES = _rules(
    [
        (READ, r"/"),
        (READ, r"/listings"),
        (READ, rf"/listings/{_ID}"),
        (READ, r"/map"),
        (READ, r"/compare"),
        (READ, r"/triage"),
        (READ, r"/progress"),
    ]
)

# What the Vite dev server serves those pages with. Source modules of Mac-only routes are left
# out, so following a stray link to one makes the browser load the page itself, which the
# gateway refuses. Nothing outside the frontend's own folders (/app in the container).
_FILE = r"[A-Za-z0-9._@+\-\[\]/]+"
_ALLOWED_ROUTE_DIRS = r"(?:listings|listings/\[id\]|map|compare|triage|progress)"
ASSET_RULES = _rules(
    [
        (READ, r"/@vite/(?:client|env)"),
        (READ, r"/@id/__x00__virtual:__sveltekit/[a-z/]+"),
        (READ, rf"/@fs/app/\.svelte-kit/generated/client/{_FILE}"),
        (READ, rf"/@fs/app/node_modules/{_FILE}"),
        (READ, rf"/node_modules/{_FILE}"),
        (READ, rf"/\.svelte-kit/generated/(?:root\.svelte|root\.js|client/{_FILE})"),
        (READ, r"/src/app\.css"),
        (READ, rf"/src/lib/{_FILE}"),
        (READ, r"/src/routes/\+(?:layout|page|error)\.(?:svelte|ts)"),
        (READ, rf"/src/routes/{_ALLOWED_ROUTE_DIRS}/\+(?:layout|page)\.(?:svelte|ts)"),
    ]
)

# Query keys Vite puts on module URLs (cache busting, Svelte's per-component CSS). Anything
# else (`?raw`, `?url`, `?inline`, `?worker`, ...) can make Vite serve a file in another form.
_ASSET_QUERY_PART = re.compile(r"(?:v|t)=[A-Za-z0-9]{1,40}|import|svelte|type=style|lang\.css")

# A request path may only hold these characters: no `%` (so the raw path is the one nginx and
# the upstream route on), no backslash, `;`, `#`, spaces or control characters.
_SAFE_PATH = re.compile(r"/[A-Za-z0-9._~@+\-\[\]:/]*")
# A query string: printable ASCII without `#`.
_SAFE_QUERY = re.compile(r"[\x21-\x22\x24-\x7e]*")


def _split(uri: str) -> tuple[str, str] | None:
    """(path, query) of a request URI as the client sent it, or None when anything about it is
    unusual: encoded characters in the path, `//`, `.` or `..` segments, odd characters."""
    if not uri.startswith("/"):
        return None
    path, _, query = uri.partition("?")
    if not _SAFE_PATH.fullmatch(path) or not _SAFE_QUERY.fullmatch(query):
        return None
    if "//" in path:
        return None
    if any(segment in {".", ".."} for segment in path.split("/")):
        return None
    return path, query


def _matches(rules, method: str, path: str) -> bool:
    return any(method in methods and pattern.fullmatch(path) for methods, pattern in rules)


def _asset_query_ok(query: str) -> bool:
    return query == "" or all(_ASSET_QUERY_PART.fullmatch(part) for part in query.split("&"))


def route_allowed(method: str, uri: str) -> bool:
    """Whether a joined device may make this request: `method` as sent, `uri` the raw
    request URI (path and query) as the client sent it."""
    parts = _split(uri)
    if parts is None:
        return False
    path, query = parts
    if path.startswith("/api/"):
        return _matches(API_RULES, method, path)
    if _matches(PAGE_RULES, method, path):
        return True
    return _matches(ASSET_RULES, method, path) and _asset_query_ok(query)


def decide(method: str, uri: str, cookie: str | None, state: ShareState) -> Verdict:
    """The gateway's question for every request. A device that is not joined learns nothing
    about which paths exist: it gets NOT_JOINED whatever it asked for."""
    if not is_joined(state, cookie):
        return Verdict.NOT_JOINED
    return Verdict.ALLOW if route_allowed(method, uri) else Verdict.MAC_ONLY


# --- Requests from the gateway --------------------------------------------------------------


def via_gateway(request: HttpRequest) -> bool:
    """The request came through the LAN gateway (nginx sets the mark; clients cannot)."""
    return request.headers.get(GATEWAY_HEADER) == GATEWAY_VALUE


NOT_JOINED_DETAIL = (
    "Šis įrenginys neprijungtas arba bendrinimas išjungtas. Nuskenuokite QR kodą Mac "
    "kompiuterio nustatymuose."
)
MAC_ONLY_DETAIL = "Tai galima tik Mac kompiuteryje."


class LanGatewayMiddleware:
    """Applies `decide` to every request the gateway forwards to Django, before any view runs.
    The join link is the one exception: it is how a device gets its cookie."""

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        if not via_gateway(request) or request.path == JOIN_API_PATH:
            return self.get_response(request)
        verdict = decide(
            request.method or "",
            request.get_full_path(),
            request.COOKIES.get(COOKIE_NAME),
            load_state(),
        )
        if verdict is Verdict.NOT_JOINED:
            return JsonResponse({"detail": NOT_JOINED_DETAIL}, status=401)
        if verdict is Verdict.MAC_ONLY:
            return JsonResponse({"detail": MAC_ONLY_DETAIL}, status=403)
        return self.get_response(request)


# What a LAN device may send in the two disliked-location writes: only what "Nepatinka ši
# vieta" and its undo send. Drawing an area by hand, its radius, label and note, and switching
# an area back on are done on /locations, on the Mac.
def dislike_create_allowed(sent: set[str], listing_id: int | None, note: str) -> bool:
    return listing_id is not None and sent <= {"listing_id", "note"} and note == ""


def dislike_patch_allowed(sent: set[str], is_active: bool | None) -> bool:
    return sent == {"is_active"} and is_active is False


# --- The owner's controls (Mac only) --------------------------------------------------------


def set_enabled(enabled: bool) -> UserSettings:
    """Turn sharing on or off. The key is made the first time sharing is turned on and kept
    while it is off, so turning it back on lets the devices that joined before in again."""
    row = UserSettings.load()
    row.lan_share_enabled = enabled
    if enabled and not row.lan_share_token:
        row.lan_share_token = secrets.token_urlsafe(32)
    row.save()
    return row


def new_key() -> UserSettings:
    """A new key: every device that joined with the old one is signed out at its next request."""
    row = UserSettings.load()
    row.lan_share_token = secrets.token_urlsafe(32)
    row.save()
    return row


def join_path(token: str) -> str:
    return f"{JOIN_PUBLIC_PATH}?key={token}"


def join_url(token: str, host: str, port: int) -> str | None:
    """The link a device opens, or None while the Mac's address is unknown."""
    if not host:
        return None
    return f"http://{host}:{port}{join_path(token)}"


def qr_svg_data_uri(url: str) -> str | None:
    """The QR code of `url` as an SVG data URI, or None when the `segno` library is missing (a
    backend image built before it was added: `pnpm start --build`)."""
    try:
        import segno
    except ImportError:
        return None
    return segno.make(url, error="m").svg_data_uri(scale=4, border=2)


def cookie_max_age_seconds() -> int:
    return settings.LAN_COOKIE_MAX_AGE_DAYS * 24 * 3600
