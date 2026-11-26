"""The LAN door's API, mounted at /api/lan/ (the policy itself is in lan.py).

Called by the gateway only (not in the OpenAPI schema):
- `GET /api/lan/auth`: nginx's `auth_request` for every request from the network. 204 lets it
  through, 401 means not joined (sharing off, no or old cookie), 403 means Mac-only.
- `GET /api/lan/join`: behind the public `/lan/join?key=...`. A valid key sets the device's
  cookie and goes to the list; anything else is a plain Lithuanian 403 page.

For the frontend:
- `GET /api/lan/me`: `{lan: true}` when the request came through the gateway.
- `GET|PATCH /api/lan/settings`, `POST /api/lan/settings/new-key`: the owner's switch, link and
  QR code on /settings. Mac-only: the gateway denies them, and so do they.
"""

from __future__ import annotations

from typing import Literal

from django.conf import settings
from django.http import HttpRequest, HttpResponse, HttpResponseRedirect
from django.utils.html import escape
from ninja import Router, Schema
from ninja.errors import HttpError

from apps.personal import lan
from apps.personal.models import UserSettings
from apps.personal.schemas import ErrorOut

router = Router(tags=["lan"])

_NO_STORE = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}


class LanMeOut(Schema):
    lan: bool


class LanShareOut(Schema):
    enabled: bool
    host: str | None
    port: int
    join_path: str | None
    join_url: str | None
    qr_svg: str | None
    qr_unavailable: Literal["no_host", "no_library"] | None


class LanShareIn(Schema):
    enabled: bool


def _share_out(row: UserSettings) -> LanShareOut:
    """What the settings card shows. The link and the QR code only while sharing is on."""
    host = settings.LAN_HOST or None
    port = settings.LAN_PORT
    if not row.lan_share_enabled:
        return LanShareOut(
            enabled=False,
            host=host,
            port=port,
            join_path=None,
            join_url=None,
            qr_svg=None,
            qr_unavailable=None,
        )
    url = lan.join_url(row.lan_share_token, host or "", port)
    qr = lan.qr_svg_data_uri(url) if url else None
    unavailable = None
    if url is None:
        unavailable = "no_host"
    elif qr is None:
        unavailable = "no_library"
    return LanShareOut(
        enabled=True,
        host=host,
        port=port,
        join_path=lan.join_path(row.lan_share_token),
        join_url=url,
        qr_svg=qr,
        qr_unavailable=unavailable,
    )


def _mac_only(request: HttpRequest) -> None:
    """The owner's controls refuse the gateway themselves too, whatever the allowlist says."""
    if lan.via_gateway(request):
        raise HttpError(403, lan.MAC_ONLY_DETAIL)


@router.get("/auth", include_in_schema=False)
def auth(request: HttpRequest) -> HttpResponse:
    method = request.headers.get(lan.ORIGINAL_METHOD_HEADER, "")
    uri = request.headers.get(lan.ORIGINAL_URI_HEADER, "")
    verdict = lan.decide(method, uri, request.COOKIES.get(lan.COOKIE_NAME), lan.load_state())
    status = {lan.Verdict.ALLOW: 204, lan.Verdict.NOT_JOINED: 401, lan.Verdict.MAC_ONLY: 403}
    return HttpResponse(status=status[verdict], headers={"Cache-Control": "no-store"})


_REFUSED_PAGE = """<!doctype html>
<html lang="lt"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Nuoroda netinka</title>
<style>body{{font:16px/1.5 system-ui,sans-serif;max-width:32rem;margin:3rem auto;padding:0 1rem;
color:#1f2937}}h1{{font-size:1.25rem}}</style></head>
<body><h1>Nuoroda netinka</h1><p>{reason}</p>
<p>Mac kompiuteryje atidarykite <b>Nustatymai</b> → <b>Telefonas ir kiti įrenginiai</b> ir
nuskenuokite QR kodą iš naujo.</p></body></html>
"""


def _refused(reason: str) -> HttpResponse:
    return HttpResponse(
        _REFUSED_PAGE.format(reason=escape(reason)),
        status=403,
        content_type="text/html; charset=utf-8",
        headers=_NO_STORE,
    )


@router.get("/join", include_in_schema=False)
def join(request: HttpRequest) -> HttpResponse:
    """The key comes in the gateway's header (never echoed, never logged by the backend)."""
    if not lan.via_gateway(request):
        return _refused("Ši nuoroda veikia tik per Mac kompiuterio adresą namų tinkle.")
    state = lan.load_state()
    if not state.enabled:
        return _refused("Bendrinimas su namų Wi-Fi įrenginiais išjungtas.")
    key = request.headers.get(lan.JOIN_KEY_HEADER, "")
    if not lan.is_joined(state, key):
        return _refused("Raktas netinka: gal jis buvo pakeistas nauju.")
    response = HttpResponseRedirect(lan.LANDING_PATH, headers=_NO_STORE)
    # Lax, not Strict: a link to an ad opened from a messenger is a cross-site navigation, and
    # Strict would leave the cookie off it (the page would be refused). Lax still keeps it off
    # every cross-site POST, PUT and PATCH, so another site cannot mark ads through the phone.
    # No Secure flag: the home network is plain HTTP.
    response.set_cookie(
        lan.COOKIE_NAME,
        key,
        max_age=lan.cookie_max_age_seconds(),
        path="/",
        httponly=True,
        samesite="Lax",
    )
    return response


@router.get("/me", response=LanMeOut)
def me(request: HttpRequest):
    """Whether this page runs on a device of the home network (through the gateway). The
    frontend hides links to Mac-only pages there; the gateway is what refuses them."""
    return LanMeOut(lan=lan.via_gateway(request))


@router.get("/settings", response=LanShareOut)
def get_share(request: HttpRequest):
    _mac_only(request)
    return _share_out(UserSettings.load())


@router.patch("/settings", response=LanShareOut)
def patch_share(request: HttpRequest, payload: LanShareIn):
    """Turn sharing on (makes the key the first time) or off (every device is refused at its
    next request; the same key works again once sharing is back on)."""
    _mac_only(request)
    return _share_out(lan.set_enabled(payload.enabled))


@router.post("/settings/new-key", response={200: LanShareOut, 409: ErrorOut})
def post_new_key(request: HttpRequest):
    """Replace the key, which signs every device out. Only while sharing is on."""
    _mac_only(request)
    if not UserSettings.load().lan_share_enabled:
        raise HttpError(409, "Bendrinimas išjungtas: pirmiausia jį įjunkite.")
    return _share_out(lan.new_key())
