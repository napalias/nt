"""The LAN door (apps/personal/lan.py, lan_api.py): the allowlist, joining, the gateway's auth
check, the second lock in the middleware, the owner's controls and LAN-mode detection.

The gateway itself (nginx) is tested end to end in e2e/test_lan.py.
"""

from __future__ import annotations

import builtins
import hmac

import pytest
from django.contrib.gis.geos import Point
from django.core.management import CommandError, call_command
from django.test import Client
from model_bakery import baker

from apps.listings.models import Listing
from apps.personal import lan
from apps.personal.models import DislikedLocation, ListingMark, UserSettings

KEY = "k" * 43
STATE = lan.ShareState(enabled=True, token=KEY)
GATEWAY = {lan.GATEWAY_HEADER: lan.GATEWAY_VALUE}


# --- The allowlist (pure: no database) ------------------------------------------------------

ALLOWED = [
    # Pages
    ("GET", "/"),
    ("GET", "/listings"),
    ("GET", "/listings?view=new&sort=newest&q=%C5%A1ilas&min_price=10000"),
    ("HEAD", "/listings"),
    ("GET", "/listings/13"),
    ("GET", "/map"),
    ("GET", "/map?at=55.88,21.24,12&hidden=1"),
    ("GET", "/compare?ids=13,14"),
    ("GET", "/triage"),
    ("GET", "/progress"),
    ("GET", "/?token=Ic6ODAdVZ5cx"),
    # The Vite dev server's assets, as the browser asks for them
    ("GET", "/@vite/client"),
    ("GET", "/@vite/env"),
    ("GET", "/@id/__x00__virtual:__sveltekit/environment"),
    ("GET", "/@fs/app/.svelte-kit/generated/client/app.js"),
    ("GET", "/.svelte-kit/generated/root.svelte"),
    ("GET", "/.svelte-kit/generated/root.js"),
    ("GET", "/.svelte-kit/generated/client/nodes/9.js"),
    ("GET", "/.svelte-kit/generated/client/matchers.js"),
    ("GET", "/node_modules/.vite/deps/maplibre-gl.js?v=d7aeb8fe"),
    (
        "GET",
        "/node_modules/.pnpm/@sveltejs+kit@2.58.0_@sveltejs+vite-plugin-svelte@4.0.4_svelte@5.55.5"
        "/node_modules/@sveltejs/kit/src/runtime/client/entry.js",
    ),
    ("GET", "/node_modules/.pnpm/maplibre-gl@4.7.1/node_modules/maplibre-gl/dist/maplibre-gl.css"),
    ("GET", "/src/app.css"),
    ("GET", "/src/lib/api/app.ts"),
    ("GET", "/src/lib/api/app.ts?t=1732612345678"),
    ("GET", "/src/lib/map/AdMap.svelte?svelte&type=style&lang.css"),
    ("GET", "/src/lib/x.css?import"),
    ("GET", "/src/routes/+layout.svelte"),
    ("GET", "/src/routes/+error.svelte"),
    ("GET", "/src/routes/+page.ts"),
    ("GET", "/src/routes/listings/+page.svelte"),
    ("GET", "/src/routes/listings/[id]/+page.svelte"),
    ("GET", "/src/routes/map/+page.svelte"),
    ("GET", "/src/routes/compare/+page.svelte"),
    ("GET", "/src/routes/triage/+page.svelte"),
    ("GET", "/src/routes/progress/+page.svelte"),
    # What the allowed pages call
    ("GET", "/api/listings/?view=all&sort=newest&page=1&hide_rejected=true"),
    ("GET", "/api/listings/map?view=all&show_hidden=false"),
    ("GET", "/api/listings/13"),
    ("HEAD", "/api/listings/13"),
    ("GET", "/api/market/context/13"),
    ("GET", "/api/market/similar/13?limit=6"),
    ("GET", "/api/me/settings"),
    ("GET", "/api/me/disliked-locations?include_inactive=true"),
    ("GET", "/api/searches?include_inactive=false"),
    ("PUT", "/api/me/listings/13/mark"),
    ("POST", "/api/me/listings/seen"),
    ("POST", "/api/me/disliked-locations"),
    ("PATCH", "/api/me/disliked-locations/4"),
    ("GET", "/api/lan/me"),
]

MAC_ONLY = [
    # Mac-only pages
    ("GET", "/settings"),
    ("GET", "/scans"),
    ("GET", "/filters"),
    ("GET", "/filters?new"),
    ("GET", "/keywords"),
    ("GET", "/locations"),
    ("GET", "/duplicates"),
    ("GET", "/activity"),
    ("GET", "/ui"),
    ("GET", "/admin"),
    ("GET", "/admin/"),
    ("GET", "/admin/login/"),
    ("GET", "/finder"),
    ("GET", "/search"),
    ("GET", "/searches"),
    ("GET", "/preferences"),
    ("GET", "/property/123"),
    ("GET", "/listings/13/print"),
    ("GET", "/finder/__data.json"),
    ("GET", "/health/"),
    ("GET", "/favicon.ico"),
    # Near misses of allowed pages
    ("GET", "/listings/"),
    ("GET", "/listings/abc"),
    ("GET", "/listings/13/"),
    ("GET", "/Listings"),
    ("GET", "/listingsX"),
    ("GET", "/api"),
    # Mac-only API
    ("PATCH", "/api/me/settings"),
    ("POST", "/api/me/visit"),
    ("GET", "/api/scrapes/runs"),
    ("GET", "/api/scrapes/attention"),
    ("GET", "/api/attention/?status=open"),
    ("POST", "/api/attention/1/resolve"),
    ("GET", "/api/digest/status"),
    ("POST", "/api/digest/send"),
    ("GET", "/api/export/listings.csv"),
    ("GET", "/api/keywords/"),
    ("POST", "/api/keywords/rescore"),
    ("GET", "/api/docs"),
    ("GET", "/api/openapi.json"),
    ("GET", "/api/system/disk"),
    ("GET", "/api/lan/settings"),
    ("PATCH", "/api/lan/settings"),
    ("POST", "/api/lan/settings/new-key"),
    ("GET", "/api/lan/auth"),
    ("GET", "/api/lan/join"),
    ("GET", "/api/live-browser"),
    ("GET", "/api/live-browser/frame"),
    ("GET", "/api/activity"),
    ("GET", "/api/activity/"),
    ("POST", "/api/searches"),
    ("GET", "/api/searches/1"),
    ("PATCH", "/api/searches/1"),
    ("DELETE", "/api/searches/1"),
    ("GET", "/api/classifier/clusters"),
    ("POST", "/api/classifier/dedup/verdict"),
    ("POST", "/api/classifier/clusters/1/remove"),
    ("POST", "/api/classifier/classify/batch"),
    ("POST", "/api/exclude/13"),
    ("GET", "/api/search?lat=55&lng=21"),
    ("GET", "/api/geocode?q=Kretinga"),
    ("GET", "/api/property/123"),
    ("GET", "/api/developers/"),
    # Allowed paths with the wrong method
    ("POST", "/listings"),
    ("OPTIONS", "/listings"),
    ("TRACE", "/listings"),
    ("get", "/listings"),
    ("", "/listings"),
    ("PUT", "/api/listings/13"),
    ("DELETE", "/api/listings/13"),
    ("POST", "/api/listings/"),
    ("GET", "/api/me/listings/13/mark"),
    ("DELETE", "/api/me/listings/13/mark"),
    ("DELETE", "/api/me/disliked-locations/4"),
    ("PUT", "/api/me/disliked-locations/4"),
    ("POST", "/@vite/client"),
    # Assets of Mac-only routes, and files outside the frontend's folders
    ("GET", "/src/routes/settings/+page.svelte"),
    ("GET", "/src/routes/scans/+page.svelte"),
    ("GET", "/src/routes/listings/[id]/print/+page.svelte"),
    ("GET", "/src/routes/finder/+page.server.ts"),
    ("GET", "/@fs/etc/passwd"),
    ("GET", "/@fs/proc/self/environ"),
    ("GET", "/@fs/app/package.json"),
    ("GET", "/.svelte-kit/generated/server/internal.js"),
    ("GET", "/@id/whatever"),
    # Asset queries that make Vite serve a file in another form
    ("GET", "/src/lib/api/app.ts?raw"),
    ("GET", "/src/lib/api/app.ts?import&raw"),
    ("GET", "/src/lib/api/app.ts?raw??"),
    ("GET", "/src/lib/api/app.ts?url"),
    ("GET", "/src/lib/api/app.ts?inline"),
    ("GET", "/src/lib/api/app.ts?worker"),
    ("GET", "/src/lib/api/app.ts?v=1?raw"),
    ("GET", "/src/lib/api/app.ts?v=a%2fb"),
    ("GET", "/node_modules/.vite/deps/x.js?v=1&raw"),
    # Path tricks: traversal, encoding, doubled slashes, odd characters
    ("GET", "/api/../api/scrapes/runs"),
    ("GET", "/api/listings/../../api/scrapes/runs"),
    ("GET", "/api/listings/./13"),
    ("GET", "/listings/.."),
    ("GET", "/listings/./"),
    ("GET", "/src/lib/../../.env"),
    ("GET", "/@fs/app/node_modules/../../etc/passwd"),
    ("GET", "/api/listings/%2e%2e/scrapes/runs"),
    ("GET", "/api%2fscrapes/runs"),
    ("GET", "/api/listings/13%2f..%2f..%2fscrapes%2fruns"),
    ("GET", "/%61pi/scrapes/runs"),
    ("GET", "/listings%2f..%2fsettings"),
    ("GET", "/settings%3f/listings"),
    ("GET", "//api/scrapes/runs"),
    ("GET", "//settings"),
    ("GET", "/api//listings/"),
    ("GET", "/api/listings//13"),
    ("GET", "/api/listings/13;jsessionid=1"),
    ("GET", "/api/listings/13\\..\\..\\scrapes\\runs"),
    ("GET", "/listings#/settings"),
    ("GET", "/listings?x=#/settings"),
    ("GET", "/lis tings"),
    ("GET", "/listings\x00"),
    ("GET", "/listings\t"),
    ("GET", "/listings?q=a b"),
    ("GET", "/listings?q=\x7f"),
    ("GET", "/skelbimai/ąžuolas"),
    ("GET", "listings"),
    ("GET", ""),
    ("GET", "http://evil.example/listings"),
    ("GET", "/settings?/listings"),
    ("GET", "/settings?next=/listings"),
]


@pytest.mark.parametrize(("method", "uri"), ALLOWED)
def test_joined_device_may(method, uri):
    assert lan.decide(method, uri, KEY, STATE) is lan.Verdict.ALLOW


@pytest.mark.parametrize(("method", "uri"), MAC_ONLY)
def test_joined_device_may_not(method, uri):
    assert lan.decide(method, uri, KEY, STATE) is lan.Verdict.MAC_ONLY


@pytest.mark.parametrize(
    ("cookie", "state"),
    [
        (None, STATE),  # no cookie
        ("", STATE),
        ("wrong", STATE),
        (KEY + "x", STATE),
        (KEY[:-1], STATE),
        (KEY, lan.ShareState(enabled=False, token=KEY)),  # sharing turned off
        ("", lan.ShareState(enabled=True, token="")),  # no key was ever made
        (KEY, lan.ShareState(enabled=True, token="other" * 9)),  # a new key was made
    ],
)
def test_not_joined_is_refused_whatever_it_asks(cookie, state):
    for method, uri in [("GET", "/listings"), ("GET", "/settings"), ("GET", "/@vite/client")]:
        assert lan.decide(method, uri, cookie, state) is lan.Verdict.NOT_JOINED


def test_cookie_is_compared_in_constant_time(monkeypatch):
    calls = []
    real = hmac.compare_digest

    def spy(a, b):
        calls.append((a, b))
        return real(a, b)

    monkeypatch.setattr(lan.hmac, "compare_digest", spy)
    assert lan.is_joined(STATE, KEY)
    assert calls == [(KEY.encode(), KEY.encode())]


def test_body_rules_for_disliked_locations():
    assert lan.dislike_create_allowed({"listing_id", "note"}, 5, "")
    assert lan.dislike_create_allowed({"listing_id"}, 5, "")
    assert not lan.dislike_create_allowed({"lat", "lng"}, None, "")
    assert not lan.dislike_create_allowed({"listing_id", "radius_m"}, 5, "")
    assert not lan.dislike_create_allowed({"listing_id", "label"}, 5, "")
    assert not lan.dislike_create_allowed({"listing_id", "note"}, 5, "a note")
    assert lan.dislike_patch_allowed({"is_active"}, False)
    assert not lan.dislike_patch_allowed({"is_active"}, True)
    assert not lan.dislike_patch_allowed({"is_active", "note"}, False)
    assert not lan.dislike_patch_allowed({"radius_m"}, None)
    assert not lan.dislike_patch_allowed(set(), None)


# --- With the database ----------------------------------------------------------------------


@pytest.fixture
def client():
    return Client()


@pytest.fixture
def shared(settings):
    """Sharing on, with a known key and a known address."""
    settings.LAN_HOST = "192.168.1.5"
    settings.LAN_PORT = 5180
    row = UserSettings.load()
    row.lan_share_enabled = True
    row.lan_share_token = KEY
    row.save()
    return row


@pytest.fixture
def device():
    """A device that joined: the gateway's mark and the cookie."""
    phone = Client(headers=GATEWAY)
    phone.cookies[lan.COOKIE_NAME] = KEY
    return phone


def _auth(client, method, uri, cookie=None):
    if cookie is not None:
        client.cookies[lan.COOKIE_NAME] = cookie
    return client.get(
        "/api/lan/auth",
        headers={lan.ORIGINAL_METHOD_HEADER: method, lan.ORIGINAL_URI_HEADER: uri},
    )


@pytest.mark.django_db
class TestAuthEndpoint:
    def test_allowed_request_is_204(self, client, shared):
        response = _auth(client, "GET", "/listings", KEY)
        assert response.status_code == 204
        assert response["Cache-Control"] == "no-store"

    def test_mac_only_is_403(self, client, shared):
        assert _auth(client, "GET", "/settings", KEY).status_code == 403
        assert _auth(client, "POST", "/api/me/visit", KEY).status_code == 403
        assert _auth(client, "GET", "/api/../api/scrapes/runs", KEY).status_code == 403

    def test_no_cookie_is_401(self, client, shared):
        assert _auth(client, "GET", "/listings").status_code == 401

    def test_sharing_off_is_401(self, client, shared):
        lan.set_enabled(False)
        assert _auth(client, "GET", "/listings", KEY).status_code == 401

    def test_new_key_signs_the_old_cookie_out(self, client, shared):
        new = lan.new_key().lan_share_token
        assert new != KEY
        assert _auth(client, "GET", "/listings", KEY).status_code == 401
        assert _auth(client, "GET", "/listings", new).status_code == 204

    def test_missing_original_headers_are_refused(self, client, shared):
        client.cookies[lan.COOKIE_NAME] = KEY
        assert client.get("/api/lan/auth").status_code == 403

    def test_not_in_the_openapi_schema(self, client):
        paths = client.get("/api/openapi.json").json()["paths"]
        assert "/api/lan/auth" not in paths
        assert "/api/lan/join" not in paths
        assert "/api/lan/me" in paths
        assert "/api/lan/settings" in paths


@pytest.mark.django_db
class TestJoin:
    def _join(self, key, via_gateway=True):
        headers = {lan.JOIN_KEY_HEADER: key}
        if via_gateway:
            headers.update(GATEWAY)
        return Client().get("/api/lan/join", headers=headers)

    def test_valid_key_sets_the_cookie_and_goes_to_the_list(self, shared, settings):
        response = self._join(KEY)
        assert response.status_code == 302
        assert response["Location"] == "/listings"
        assert response["Cache-Control"] == "no-store"
        assert response["Referrer-Policy"] == "no-referrer"
        cookie = response.cookies[lan.COOKIE_NAME]
        assert cookie.value == KEY
        assert cookie["httponly"]
        assert cookie["samesite"] == "Lax"
        assert cookie["path"] == "/"
        assert cookie["max-age"] == settings.LAN_COOKIE_MAX_AGE_DAYS * 24 * 3600
        assert KEY not in response["Location"]
        assert KEY.encode() not in response.content

    @pytest.mark.parametrize("key", ["", "wrong", KEY + "x", KEY.upper()])
    def test_wrong_key_is_a_lithuanian_403_page_that_never_echoes_it(self, shared, key):
        response = self._join(key)
        assert response.status_code == 403
        assert response["Content-Type"].startswith("text/html")
        assert response["Cache-Control"] == "no-store"
        assert lan.COOKIE_NAME not in response.cookies
        body = response.content.decode()
        assert "Raktas netinka" in body
        if key:
            assert key not in body
        assert KEY not in body

    def test_sharing_off_refuses_the_right_key(self, shared):
        lan.set_enabled(False)
        response = self._join(KEY)
        assert response.status_code == 403
        assert "išjungtas" in response.content.decode()
        assert lan.COOKIE_NAME not in response.cookies

    def test_old_key_after_a_new_one_is_refused(self, shared):
        lan.new_key()
        assert self._join(KEY).status_code == 403

    def test_only_through_the_gateway(self, shared):
        response = self._join(KEY, via_gateway=False)
        assert response.status_code == 403
        assert lan.COOKIE_NAME not in response.cookies

    def test_key_in_the_query_string_is_ignored(self, shared):
        """The gateway moves the key into a header; a key in the URL never counts."""
        response = Client(headers=GATEWAY).get(f"/api/lan/join?key={KEY}")
        assert response.status_code == 403


@pytest.mark.django_db
class TestGatewayMiddleware:
    def test_joined_device_reads_the_list(self, device, shared):
        baker.make(Listing, location=Point(21.24, 55.88, srid=4326), is_active=True)
        response = device.get("/api/listings/?view=all")
        assert response.status_code == 200
        assert response.json()["count"] == 1

    def test_joined_device_is_refused_mac_only_api(self, device, shared):
        for method, path in [
            ("get", "/api/scrapes/runs"),
            ("post", "/api/me/visit"),
            ("patch", "/api/me/settings"),
            ("get", "/api/lan/settings"),
            ("post", "/api/digest/send"),
        ]:
            response = getattr(device, method)(path)
            assert response.status_code == 403, path
            assert response.json()["detail"] == lan.MAC_ONLY_DETAIL

    def test_gateway_request_without_cookie_is_401(self, shared):
        response = Client(headers=GATEWAY).get("/api/listings/")
        assert response.status_code == 401
        assert "neprijungtas" in response.json()["detail"]

    def test_sharing_off_refuses_a_joined_device(self, device, shared):
        lan.set_enabled(False)
        assert device.get("/api/listings/").status_code == 401

    def test_mac_requests_are_untouched(self, client, shared):
        """No gateway mark: the Mac's own browser, no cookie needed, every route works."""
        assert client.get("/api/scrapes/runs").status_code == 200
        assert client.get("/api/lan/settings").status_code == 200
        assert client.post("/api/me/visit").status_code == 200

    def test_a_forged_mark_only_restricts(self, shared):
        """A client that sends the gateway's mark itself is treated as a LAN device that has
        not joined; it cannot reach more than without the mark."""
        forged = Client(headers=GATEWAY)
        assert (
            forged.patch("/api/me/settings", data={}, content_type="application/json").status_code
            == 401
        )
        assert forged.get("/api/lan/settings").status_code == 401

    def test_other_header_values_are_not_the_mark(self, client, shared):
        for value in ["0", "true", "1 ", "yes"]:
            response = client.get("/api/lan/me", headers={lan.GATEWAY_HEADER: value})
            assert response.status_code == 200
            assert response.json() == {"lan": False}


@pytest.mark.django_db
class TestLanMe:
    def test_on_the_mac(self, client):
        assert client.get("/api/lan/me").json() == {"lan": False}

    def test_through_the_gateway(self, device, shared):
        assert device.get("/api/lan/me").json() == {"lan": True}


@pytest.mark.django_db
class TestMarksFromADevice:
    def _listing(self):
        return baker.make(Listing, location=Point(21.24, 55.88, srid=4326), is_active=True)

    def test_favourite_note_stage_hidden_and_seen(self, device, shared):
        listing = self._listing()
        response = device.put(
            f"/api/me/listings/{listing.pk}/mark",
            data={"is_favourite": True, "note": "Patiko", "stage": "rejected", "hidden": True},
            content_type="application/json",
        )
        assert response.status_code == 200, response.content
        mark = ListingMark.objects.get(listing=listing)
        assert mark.is_favourite and mark.note == "Patiko" and mark.stage == "rejected"
        assert mark.hidden_at is not None
        seen = device.post(
            "/api/me/listings/seen", data={"ids": [listing.pk]}, content_type="application/json"
        )
        assert seen.status_code == 200

    def test_dislike_this_place_and_its_undo(self, device, shared):
        listing = self._listing()
        created = device.post(
            "/api/me/disliked-locations",
            data={"listing_id": listing.pk, "note": ""},
            content_type="application/json",
        )
        assert created.status_code == 201, created.content
        location_id = created.json()["id"]
        undone = device.patch(
            f"/api/me/disliked-locations/{location_id}",
            data={"is_active": False},
            content_type="application/json",
        )
        assert undone.status_code == 200
        assert DislikedLocation.objects.get(pk=location_id).is_active is False

    def test_drawing_or_editing_areas_is_mac_only(self, device, shared):
        listing = self._listing()
        by_point = device.post(
            "/api/me/disliked-locations",
            data={"lat": 55.9, "lng": 21.2},
            content_type="application/json",
        )
        assert by_point.status_code == 403
        with_radius = device.post(
            "/api/me/disliked-locations",
            data={"listing_id": listing.pk, "radius_m": 500},
            content_type="application/json",
        )
        assert with_radius.status_code == 403
        assert DislikedLocation.objects.count() == 0

        location = baker.make(
            DislikedLocation, location=Point(21.2, 55.9, srid=4326), is_active=False
        )
        for body in [{"is_active": True}, {"radius_m": 500}, {"note": "x"}]:
            response = device.patch(
                f"/api/me/disliked-locations/{location.pk}",
                data=body,
                content_type="application/json",
            )
            assert response.status_code == 403, body
        location.refresh_from_db()
        assert location.is_active is False
        assert location.note == ""

    def test_the_mac_can_still_draw_areas(self, client, shared):
        response = client.post(
            "/api/me/disliked-locations",
            data={"lat": 55.9, "lng": 21.2, "radius_m": 500},
            content_type="application/json",
        )
        assert response.status_code == 201


@pytest.mark.django_db
class TestOwnerControls:
    def test_off_by_default_with_no_link(self, client, settings):
        settings.LAN_HOST = "192.168.1.5"
        body = client.get("/api/lan/settings").json()
        assert body == {
            "enabled": False,
            "host": "192.168.1.5",
            "port": settings.LAN_PORT,
            "join_path": None,
            "join_url": None,
            "qr_svg": None,
            "qr_unavailable": None,
        }
        assert UserSettings.load().lan_share_token == ""

    def test_turning_on_makes_a_key_link_and_qr(self, client, settings):
        settings.LAN_HOST = "192.168.1.5"
        settings.LAN_PORT = 5180
        body = client.patch(
            "/api/lan/settings", data={"enabled": True}, content_type="application/json"
        ).json()
        token = UserSettings.load().lan_share_token
        assert len(token) >= 43
        assert body["enabled"] is True
        assert body["join_path"] == f"/lan/join?key={token}"
        assert body["join_url"] == f"http://192.168.1.5:5180/lan/join?key={token}"
        assert body["qr_svg"].startswith("data:image/svg+xml")
        assert body["qr_unavailable"] is None

    def test_off_then_on_keeps_the_key(self, client, shared):
        client.patch("/api/lan/settings", data={"enabled": False}, content_type="application/json")
        assert UserSettings.load().lan_share_token == KEY
        assert UserSettings.load().lan_share_enabled is False
        client.patch("/api/lan/settings", data={"enabled": True}, content_type="application/json")
        assert UserSettings.load().lan_share_token == KEY

    def test_new_key(self, client, shared):
        body = client.post("/api/lan/settings/new-key").json()
        token = UserSettings.load().lan_share_token
        assert token != KEY
        assert body["join_path"] == f"/lan/join?key={token}"

    def test_new_key_while_off_is_409(self, client, shared):
        lan.set_enabled(False)
        response = client.post("/api/lan/settings/new-key")
        assert response.status_code == 409
        assert UserSettings.load().lan_share_token == KEY

    def test_unknown_address_gives_the_path_only(self, client, shared, settings):
        settings.LAN_HOST = ""
        body = client.get("/api/lan/settings").json()
        assert body["host"] is None
        assert body["join_url"] is None
        assert body["join_path"] == f"/lan/join?key={KEY}"
        assert body["qr_svg"] is None
        assert body["qr_unavailable"] == "no_host"

    def test_missing_qr_library_is_said(self, client, shared, monkeypatch):
        real_import = builtins.__import__

        def no_segno(name, *args, **kwargs):
            if name == "segno":
                raise ImportError("no segno")
            return real_import(name, *args, **kwargs)

        monkeypatch.setattr(builtins, "__import__", no_segno)
        body = client.get("/api/lan/settings").json()
        assert body["join_url"] is not None
        assert body["qr_svg"] is None
        assert body["qr_unavailable"] == "no_library"

    def test_refused_through_the_gateway_even_with_a_cookie(self, device, shared):
        for method in ("get", "patch", "post"):
            path = "/api/lan/settings/new-key" if method == "post" else "/api/lan/settings"
            response = getattr(device, method)(
                path, data={"enabled": False}, content_type="application/json"
            )
            assert response.status_code == 403
        assert UserSettings.load().lan_share_token == KEY
        assert UserSettings.load().lan_share_enabled is True

    def test_view_guard_alone_refuses_the_gateway(self, shared, settings):
        """Without the middleware (a settings mistake), the controls still refuse."""
        settings.MIDDLEWARE = [m for m in settings.MIDDLEWARE if "LanGateway" not in m]
        phone = Client(headers=GATEWAY)
        assert phone.get("/api/lan/settings").status_code == 403


@pytest.mark.django_db
class TestLanLinkCommand:
    def test_prints_the_link_and_a_qr_code(self, shared, capsys):
        call_command("lan_link", host="10.0.0.7")
        out = capsys.readouterr().out
        assert f"http://10.0.0.7:5180/lan/join?key={KEY}" in out
        assert "█" in out or "▀" in out or "▄" in out

    def test_uses_the_setting_without_host(self, shared, capsys):
        call_command("lan_link")
        assert "http://192.168.1.5:5180/lan/join" in capsys.readouterr().out

    def test_refuses_while_sharing_is_off(self, shared):
        lan.set_enabled(False)
        with pytest.raises(CommandError, match="off"):
            call_command("lan_link", host="10.0.0.7")

    def test_unknown_address(self, shared, settings):
        settings.LAN_HOST = ""
        with pytest.raises(CommandError, match="unknown"):
            call_command("lan_link")

    def test_never_turns_sharing_on(self):
        with pytest.raises(CommandError):
            call_command("lan_link", host="10.0.0.7")
        assert UserSettings.load().lan_share_enabled is False
        assert UserSettings.load().lan_share_token == ""
