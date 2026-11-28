"""Who may change things through the app (apps/personal/origin.py): the Host check and the
cross-site write rule, with the live browser and sites.yml keeping their narrower list.

The browser end of it (a page of another origin really sending a write) is e2e/test_origin.py.
"""

from __future__ import annotations

import importlib
import json
from unittest.mock import patch

import pytest
from django.conf import settings as django_settings
from django.contrib.gis.geos import Point
from django.http import HttpResponse
from django.test import Client, RequestFactory
from model_bakery import baker

from apps.listings.models import Listing, LiveBrowserSession
from apps.personal import lan, origin
from apps.personal.models import DislikedLocation, ListingMark, UserSettings

APP = "http://localhost:5173"
EVIL = "https://evil.example"
POINT = {"lat": 55.7, "lng": 21.1, "label": "origin-test"}


@pytest.fixture(autouse=True)
def known_origins(settings):
    """The defaults, whatever the containers' .env says, so every test starts from them."""
    settings.APP_ORIGINS = ["http://localhost:5173", "http://127.0.0.1:5173"]
    settings.LIVE_BROWSER_ALLOWED_ORIGINS = ["http://localhost:5173", "http://127.0.0.1:5173"]
    settings.APP_BASE_URL = "http://localhost:5173"
    settings.LAN_HOST = ""
    settings.LAN_PORT = 5180


def _create(client: Client, **headers):
    return client.post(
        "/api/me/disliked-locations",
        data=json.dumps(POINT),
        content_type="application/json",
        headers=headers,
    )


def _created() -> int:
    return DislikedLocation.objects.filter(label="origin-test").count()


# --- Writes ---------------------------------------------------------------------------------


@pytest.mark.django_db
class TestWrites:
    @pytest.mark.parametrize("own", ["http://localhost:5173", "http://127.0.0.1:5173"])
    def test_a_write_from_the_apps_own_page_passes(self, client, own):
        response = _create(client, Origin=own, **{"Sec-Fetch-Site": "same-origin"})
        assert response.status_code == 201
        assert _created() == 1

    def test_a_write_from_another_site_is_refused(self, client):
        response = _create(client, Origin=EVIL)
        assert response.status_code == 403
        assert response.json()["detail"] == origin.CROSS_SITE_DETAIL
        assert _created() == 0

    def test_a_text_plain_post_from_another_site_is_refused(self, client):
        """What a plain form or a no-cors fetch sends: no preflight, and Ninja reads the JSON
        body whatever the Content-Type says."""
        response = client.post(
            "/api/me/disliked-locations",
            data=json.dumps(POINT),
            content_type="text/plain",
            headers={"Origin": EVIL, "Sec-Fetch-Site": "cross-site"},
        )
        assert response.status_code == 403
        assert _created() == 0

    def test_sec_fetch_site_cross_site_is_refused_even_with_an_own_origin(self, client):
        response = _create(client, Origin=APP, **{"Sec-Fetch-Site": "cross-site"})
        assert response.status_code == 403
        assert _created() == 0

    def test_sec_fetch_site_cross_site_alone_is_refused(self, client):
        response = _create(client, **{"Sec-Fetch-Site": "Cross-Site"})
        assert response.status_code == 403

    def test_a_write_with_neither_header_passes(self, client):
        """curl, the test client, SvelteKit's server-side fetch and the workers send neither."""
        assert _create(client).status_code == 201
        assert client.post("/api/me/visit").status_code == 200

    @pytest.mark.parametrize("value", ["same-origin", "same-site", "none"])
    def test_other_sec_fetch_site_values_pass(self, client, value):
        assert _create(client, **{"Sec-Fetch-Site": value}).status_code == 201

    @pytest.mark.parametrize(
        "sent",
        [
            "null",  # a sandboxed frame, a file:// page
            "http://localhost:5174",
            "http://localhost",
            "https://localhost:5173",
            "http://localhost:5173.evil.example",
            "http://evil.localhost:5173",
            "http://localhost:5173/listings",  # not an origin at all
            "http://user@localhost:5173",
        ],
    )
    def test_near_misses_are_refused(self, client, sent):
        assert _create(client, Origin=sent).status_code == 403
        assert _created() == 0

    def test_the_origin_is_compared_as_a_browser_writes_it(self, client, settings):
        settings.APP_ORIGINS = ["HTTP://Mac.Local:80/"]
        assert _create(client, Origin="http://mac.local").status_code == 201

    @pytest.mark.parametrize("method", ["post", "put", "patch", "delete"])
    def test_every_unsafe_method_is_checked(self, method):
        request = getattr(RequestFactory(), method)(
            "/api/anything", headers={"Origin": EVIL}, content_type="application/json"
        )
        response = origin.OriginMiddleware(lambda r: HttpResponse("ran"))(request)
        assert response.status_code == 403

    def test_an_unknown_method_counts_as_a_write(self):
        request = RequestFactory().generic("PROPFIND", "/api/x", headers={"Origin": EVIL})
        response = origin.OriginMiddleware(lambda r: HttpResponse("ran"))(request)
        assert response.status_code == 403

    def test_writes_outside_the_api_are_checked_too(self, client):
        """One rule for every write: a route added outside /api/ cannot forget it."""
        response = client.post("/admin/login/", {"username": "x"}, headers={"Origin": EVIL})
        assert response.status_code == 403

    def test_the_admin_keeps_working_from_its_own_page(self, client):
        """The admin and /api/docs are served by the backend itself: its own origin passes."""
        response = client.post(
            "/admin/login/",
            {"username": "x", "password": "y"},
            headers={"Origin": "http://testserver"},
        )
        assert response.status_code == 200  # the login form again, with its error

    def test_the_backends_own_origin_may_write_to_the_api(self, client):
        """The "Try it out" button of /api/docs on http://localhost:8000."""
        response = _create(client, Origin="http://localhost:8000", Host="localhost:8000")
        assert response.status_code == 201


@pytest.mark.django_db
class TestReads:
    def test_a_get_with_a_foreign_origin_is_not_blocked_by_this_rule(self, client):
        response = client.get(
            "/api/me/settings", headers={"Origin": EVIL, "Sec-Fetch-Site": "cross-site"}
        )
        assert response.status_code == 200

    def test_options_and_head_are_not_writes(self):
        factory = RequestFactory()
        run = origin.OriginMiddleware(lambda r: HttpResponse("ran"))
        for request in (
            factory.options("/api/x", headers={"Origin": EVIL}),
            factory.head("/api/x", headers={"Origin": EVIL}),
        ):
            assert run(request).status_code == 200

    def test_health_answers_any_origin(self, client):
        assert client.get("/health/", headers={"Origin": EVIL}).status_code == 200


# --- GET routes that change something --------------------------------------------------------


@pytest.mark.django_db
class TestWritingGets:
    """GET /api/layers/{cadastre,heritage,restrictions} queue a GeoPortal sync for a bbox the
    database has nothing for. Another site's page (an <img> tag) must not start those."""

    BBOX = {"bbox": "25.20,54.65,25.35,54.75"}

    @pytest.mark.parametrize("layer", ["cadastre", "heritage", "restrictions"])
    @patch("apps.cadastre.api.sync_cadastre_for_bbox")
    def test_another_site_cannot_queue_a_sync(self, mock_sync, client, layer):
        response = client.get(
            f"/api/layers/{layer}", self.BBOX, headers={"Sec-Fetch-Site": "cross-site"}
        )
        assert response.status_code == 403
        mock_sync.delay.assert_not_called()

    @patch("apps.cadastre.api.sync_cadastre_for_bbox")
    def test_a_foreign_origin_cannot_either(self, mock_sync, client):
        response = client.get("/api/layers/cadastre", self.BBOX, headers={"Origin": EVIL})
        assert response.status_code == 403
        mock_sync.delay.assert_not_called()

    @patch("apps.cadastre.api.sync_cadastre_for_bbox")
    def test_the_apps_own_page_still_can(self, mock_sync, client):
        response = client.get(
            "/api/layers/cadastre", self.BBOX, headers={"Sec-Fetch-Site": "same-origin"}
        )
        assert response.status_code == 200
        mock_sync.delay.assert_called_once()

    def test_the_list_names_only_those_routes(self):
        assert origin.writes_on_get("/api/layers/cadastre")
        assert origin.writes_on_get("/api/layers/heritage")
        assert origin.writes_on_get("/api/layers/restrictions")
        assert not origin.writes_on_get("/api/layers/kretinga/plots")
        assert not origin.writes_on_get("/api/listings/")


# --- The app's own origins ------------------------------------------------------------------


@pytest.mark.django_db
class TestOwnOrigins:
    def test_the_lan_origin_passes_once_a_lan_host_is_known(self, client, settings):
        settings.LAN_HOST = "192.168.1.20"
        settings.LAN_PORT = 5180
        assert _create(client, Origin="http://192.168.1.20:5180").status_code == 201

    def test_without_a_lan_host_the_lan_origin_is_refused(self, client):
        assert _create(client, Origin="http://192.168.1.20:5180").status_code == 403

    def test_the_lan_origin_on_port_80_has_no_port(self, settings):
        settings.LAN_HOST = "mac.local"
        settings.LAN_PORT = 80
        assert origin.lan_origin() == "http://mac.local"

    def test_app_base_url_is_an_own_origin(self, client, settings):
        settings.APP_BASE_URL = "http://nt.local:5173/"
        assert _create(client, Origin="http://nt.local:5173").status_code == 201

    def test_live_browser_origins_are_own_origins(self, client, settings):
        settings.LIVE_BROWSER_ALLOWED_ORIGINS = ["http://mac.local:5173"]
        assert _create(client, Origin="http://mac.local:5173").status_code == 201

    def test_app_origins_adds_one(self, client, settings):
        settings.APP_ORIGINS = ["http://localhost"]
        assert _create(client, Origin="http://localhost").status_code == 201

    def test_the_default_list_is_the_dev_server(self):
        assert origin.app_origins() == {"http://localhost:5173", "http://127.0.0.1:5173"}

    def test_a_malformed_setting_is_skipped_not_fatal(self, settings):
        settings.APP_ORIGINS = ["", "not a url", "ftp://x", "http://localhost:5173"]
        assert origin.app_origins() == {"http://localhost:5173", "http://127.0.0.1:5173"}


# --- The phone through the gateway -----------------------------------------------------------

KEY = "k" * 43


@pytest.fixture
def phone(db, settings):
    row = UserSettings.load()
    row.lan_share_enabled = True
    row.lan_share_token = KEY
    row.save()
    settings.LAN_HOST = "192.168.1.20"
    device = Client(headers={lan.GATEWAY_HEADER: lan.GATEWAY_VALUE})
    device.cookies[lan.COOKIE_NAME] = KEY
    return device


@pytest.mark.django_db
class TestGateway:
    def _mark(self, device, **headers):
        listing = baker.make(Listing, location=Point(21.1, 55.7, srid=4326))
        response = device.put(
            f"/api/me/listings/{listing.pk}/mark",
            data=json.dumps({"is_favourite": True}),
            content_type="application/json",
            headers={"Host": "backend:8000", **headers},
        )
        return response, listing

    def test_a_phone_marks_through_the_gateway(self, phone):
        response, listing = self._mark(
            phone, Origin="http://192.168.1.20:5180", **{"Sec-Fetch-Site": "same-origin"}
        )
        assert response.status_code == 200
        assert ListingMark.objects.get(listing=listing).is_favourite

    def test_a_joined_phone_is_still_held_to_the_origin_rule(self, phone):
        response, listing = self._mark(phone, Origin=EVIL)
        assert response.status_code == 403
        assert not ListingMark.objects.filter(listing=listing).exists()

    def test_the_gateways_auth_question_is_answered(self, client):
        response = client.get(
            "/api/lan/auth",
            headers={
                "Host": "backend:8000",
                lan.ORIGINAL_METHOD_HEADER: "GET",
                lan.ORIGINAL_URI_HEADER: "/listings",
            },
        )
        assert response.status_code == 401  # sharing is off; the point is: not 400


# --- Host --------------------------------------------------------------------------------------


@pytest.mark.django_db
class TestHost:
    @pytest.mark.parametrize("host", ["localhost:8000", "127.0.0.1:8000", "backend:8000"])
    def test_the_apps_own_names_are_answered(self, client, host):
        assert client.get("/api/me/settings", headers={"Host": host}).status_code == 200

    @pytest.mark.parametrize("host", ["evil.example", "rebind.evil.example:8000", "localhost.evil"])
    def test_any_other_host_gets_400(self, client, host):
        assert client.get("/api/me/settings", headers={"Host": host}).status_code == 400
        assert client.post("/api/me/visit", headers={"Host": host}).status_code == 400

    def test_the_400_shows_no_settings_even_with_debug_on(self, client, settings):
        """Django's own DEBUG page for a refused Host lists settings and the environment, and a
        page using DNS rebinding could read it."""
        settings.DEBUG = True
        settings.NOTIFY_EMAIL = "owner@example.test"
        response = client.get("/api/me/settings", headers={"Host": "evil.example"})
        assert response.status_code == 400
        body = response.content.decode()
        assert "owner@example.test" not in body and "NOTIFY_EMAIL" not in body
        assert "DisallowedHost" not in body

    def test_allowed_hosts_is_not_a_wildcard(self):
        assert "*" not in django_settings.ALLOWED_HOSTS
        for host in ("localhost", "127.0.0.1", "backend"):
            assert host in django_settings.ALLOWED_HOSTS


def _dev_settings(monkeypatch, **env):
    """config.settings.dev as it reads with `env` set (re-imported, then put back)."""
    from config.settings import base, dev

    for name, value in env.items():
        monkeypatch.setenv(name, value)
    try:
        importlib.reload(base)
        return list(importlib.reload(dev).ALLOWED_HOSTS)
    finally:
        monkeypatch.undo()
        importlib.reload(base)
        importlib.reload(dev)


def test_the_lan_host_is_answered_once_known(monkeypatch):
    assert "192.168.1.20" in _dev_settings(monkeypatch, LAN_HOST="192.168.1.20")


def test_no_lan_host_adds_nothing(monkeypatch):
    hosts = _dev_settings(monkeypatch, LAN_HOST="", APP_HOSTS="localhost,127.0.0.1,backend")
    assert hosts == ["localhost", "127.0.0.1", "backend"]


def test_a_private_copy_names_its_own_backend(monkeypatch):
    """scripts/wt.sh passes APP_HOSTS for the private app; the default is untouched."""
    hosts = _dev_settings(monkeypatch, LAN_HOST="", APP_HOSTS="localhost,nt-wt-x-backend")
    assert hosts == ["localhost", "nt-wt-x-backend"]


# --- The live browser and sites.yml keep their narrower list ---------------------------------


@pytest.mark.django_db
class TestMacOnlyRoutes:
    """Opening the live browser and writing sites.yml stay as strict as before: only
    APP_BASE_URL and LIVE_BROWSER_ALLOWED_ORIGINS, never the LAN origin or an extra one."""

    @pytest.fixture
    def online(self, monkeypatch):
        from django.core.cache import cache

        from apps.listings import live_browser
        from apps.listings.live_browser import CelerySnapshot

        snapshot = CelerySnapshot(available=True, queue_known=True)
        monkeypatch.setattr(live_browser, "_inspect_celery", lambda: snapshot)
        cache.delete(live_browser.SNAPSHOT_CACHE_KEY)

    def _open(self, client, **headers):
        return client.post(
            "/api/live-browser/open",
            data=json.dumps({"source": "skelbiu"}),
            content_type="application/json",
            headers=headers,
        )

    def test_the_lan_origin_cannot_open_the_live_browser(self, client, settings, online):
        settings.LAN_HOST = "192.168.1.20"
        response = self._open(client, Origin="http://192.168.1.20:5180")
        assert response.status_code == 403
        assert response.json()["detail"] == "Šis adresas negali valdyti gyvos naršyklės"
        assert not LiveBrowserSession.objects.exists()

    def test_an_extra_app_origin_cannot_open_it(self, client, settings, online):
        settings.APP_ORIGINS = [*settings.APP_ORIGINS, "http://localhost"]
        assert self._open(client, Origin="http://localhost").status_code == 403

    def test_the_backends_own_origin_cannot_open_it(self, client, online):
        response = self._open(client, Origin="http://localhost:8000", Host="localhost:8000")
        assert response.status_code == 403

    def test_the_apps_page_opens_it(self, client, online):
        assert self._open(client, Origin=APP).status_code == 200

    def test_a_tool_opens_it(self, client, online):
        assert self._open(client).status_code == 200

    def test_cross_site_fetch_metadata_cannot_close_it(self, client):
        response = client.post(
            "/api/live-browser/close", headers={"Origin": APP, "Sec-Fetch-Site": "cross-site"}
        )
        assert response.status_code == 403

    def test_the_lan_origin_cannot_write_sites_yml(self, client, settings, tmp_path, monkeypatch):
        from apps.listings import sites_file

        path = tmp_path / "sites.yml"
        path.write_text("sites: []\n", encoding="utf-8")
        monkeypatch.setattr(sites_file, "SITES_FILE", path)
        settings.LAN_HOST = "192.168.1.20"
        response = client.post(
            "/api/sites/links",
            data=json.dumps({"text": "naujas.lt"}),
            content_type="application/json",
            headers={"Origin": "http://192.168.1.20:5180"},
        )
        assert response.status_code == 403
        assert response.json()["detail"] == "Šis adresas negali keisti svetainių sąrašo"
        assert path.read_text(encoding="utf-8") == "sites: []\n"
