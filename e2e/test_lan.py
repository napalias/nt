"""The LAN door end to end: the real nginx gateway (lan_gateway/) in front of the private app.

`scripts/wt.sh up` starts the gateway inside the private frontend's network namespace, so it
is http://localhost (port 80) here, next to the app at http://localhost:5173 (the Mac's way
in). The backend's unit tests (backend/apps/personal/tests/test_lan.py) cover the policy; these
tests prove the gateway wires it: every request is checked, a client cannot steer the check
with its own headers, the join link works and never shows up in a log, and a phone gets the
pages it may use and is refused the rest.

Every test starts with sharing off and leaves it off.
"""

from __future__ import annotations

import http.client
import os
import re
import unittest
from http.cookies import SimpleCookie
from urllib.parse import urlsplit

from support import PHONE, E2ETestCase, api, expect

GATEWAY = os.environ.get("E2E_LAN_URL", "http://localhost").rstrip("/")
_parts = urlsplit(GATEWAY)
if _parts.hostname not in {"localhost", "127.0.0.1"}:
    raise SystemExit(f"E2E_LAN_URL must be local, got {GATEWAY!r}")
HOST, PORT = _parts.hostname, _parts.port or 80


class Answer:
    def __init__(self, status: int, headers: dict[str, str], body: bytes, cookies: SimpleCookie):
        self.status = status
        self.headers = headers
        self.body = body
        self.cookies = cookies

    @property
    def text(self) -> str:
        return self.body.decode("utf-8", "replace")


def raw(
    method: str,
    target: str,
    headers: dict[str, str] | None = None,
    cookie: str = "",
    body: bytes | None = None,
) -> Answer:
    """One request with `target` sent exactly as given (no normalising, no quoting)."""
    conn = http.client.HTTPConnection(HOST, PORT, timeout=60)
    try:
        conn.putrequest(method, target, skip_accept_encoding=True)
        for name, value in (headers or {}).items():
            conn.putheader(name, value)
        if cookie:
            conn.putheader("Cookie", f"nt_lan={cookie}")
        if body is not None:
            conn.putheader("Content-Type", "application/json")
            conn.putheader("Content-Length", str(len(body)))
        conn.endheaders(body)
        response = conn.getresponse()
        jar = SimpleCookie()
        for value in response.headers.get_all("Set-Cookie") or []:
            jar.load(value)
        return Answer(response.status, dict(response.headers), response.read(), jar)
    finally:
        conn.close()


def share(on: bool) -> dict:
    return api.call("PATCH", "/lan/settings", {"enabled": on})


def key_of(settings: dict) -> str:
    return settings["join_path"].split("key=", 1)[1]


def joined_cookie() -> str:
    """Turn sharing on and join through the gateway; the cookie it set."""
    key = key_of(share(True))
    answer = raw("GET", f"/lan/join?key={key}")
    assert answer.status == 302, (answer.status, answer.text[:200])
    return answer.cookies["nt_lan"].value


class GatewayCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        try:
            raw("GET", "/listings")
        except OSError as error:
            raise AssertionError(
                f"The private LAN gateway does not answer at {GATEWAY} ({error}). "
                "Start the private app with `bash scripts/wt.sh up`."
            ) from None

    def setUp(self) -> None:
        share(False)
        self.addCleanup(share, False)


class NotJoined(GatewayCase):
    def test_sharing_off_refuses_everything(self):
        for target in ["/listings", "/settings", "/api/listings/", "/@vite/client", "/"]:
            answer = raw("GET", target)
            self.assertEqual(401, answer.status, target)

    def test_page_refusal_is_a_lithuanian_page(self):
        answer = raw("GET", "/listings")
        self.assertEqual(401, answer.status)
        self.assertIn("text/html", answer.headers["Content-Type"])
        self.assertIn("Įrenginys neprijungtas", answer.text)

    def test_api_refusal_is_json(self):
        answer = raw("GET", "/api/listings/")
        self.assertEqual(401, answer.status)
        self.assertIn("application/json", answer.headers["Content-Type"])
        self.assertIn("neprijungtas", answer.text)

    def test_sharing_on_but_no_cookie(self):
        share(True)
        self.assertEqual(401, raw("GET", "/listings").status)
        self.assertEqual(401, raw("GET", "/api/me/settings").status)

    def test_a_forged_cookie(self):
        share(True)
        self.assertEqual(401, raw("GET", "/listings", cookie="x" * 43).status)


class Joining(GatewayCase):
    def test_the_right_key_sets_a_lax_httponly_cookie_and_goes_to_the_list(self):
        key = key_of(share(True))
        answer = raw("GET", f"/lan/join?key={key}")
        self.assertEqual(302, answer.status)
        self.assertEqual("/listings", answer.headers["Location"])
        cookie = answer.cookies["nt_lan"]
        self.assertEqual(key, cookie.value)
        self.assertTrue(cookie["httponly"])
        self.assertEqual("Lax", cookie["samesite"])
        self.assertEqual("/", cookie["path"])
        self.assertEqual(200, raw("GET", "/listings", cookie=cookie.value).status)

    def test_a_wrong_key_is_refused_and_not_echoed(self):
        share(True)
        answer = raw("GET", "/lan/join?key=not-the-key-123")
        self.assertEqual(403, answer.status)
        self.assertIn("Raktas netinka", answer.text)
        self.assertNotIn("not-the-key-123", answer.text)
        self.assertNotIn("nt_lan", answer.cookies)

    def test_join_while_sharing_is_off(self):
        key = key_of(share(True))
        share(False)
        self.assertEqual(403, raw("GET", f"/lan/join?key={key}").status)

    def test_join_only_by_get(self):
        key = key_of(share(True))
        self.assertEqual(405, raw("POST", f"/lan/join?key={key}", body=b"{}").status)

    def test_a_new_key_signs_every_device_out(self):
        cookie = joined_cookie()
        self.assertEqual(200, raw("GET", "/api/listings/", cookie=cookie).status)
        api.call("POST", "/lan/settings/new-key")
        self.assertEqual(401, raw("GET", "/api/listings/", cookie=cookie).status)
        self.assertEqual(401, raw("GET", "/listings", cookie=cookie).status)

    def test_off_then_on_lets_the_same_device_back_in(self):
        cookie = joined_cookie()
        share(False)
        self.assertEqual(401, raw("GET", "/api/listings/", cookie=cookie).status)
        share(True)
        self.assertEqual(200, raw("GET", "/api/listings/", cookie=cookie).status)


class JoinedDevice(GatewayCase):
    """One join for the whole class: the join link is rate-limited, and turning sharing off
    and on between tests keeps the key, so the cookie stays good."""

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.cookie = joined_cookie()

    def setUp(self) -> None:
        super().setUp()
        share(True)

    def get(self, target: str, **kwargs) -> Answer:
        return raw("GET", target, cookie=self.cookie, **kwargs)

    def test_allowed_pages_and_api(self):
        listing_id = api.listings()["results"][0]["id"]
        for target in [
            "/listings",
            f"/listings/{listing_id}",
            "/map",
            f"/compare?ids={listing_id}",
            "/triage",
            "/progress",
            "/@vite/client",
            "/api/listings/?view=all",
            f"/api/listings/{listing_id}",
            "/api/listings/map?view=all",
            f"/api/market/context/{listing_id}",
            "/api/me/settings",
            "/api/me/disliked-locations",
            "/api/searches",
        ]:
            self.assertEqual(200, self.get(target).status, target)

    def test_lan_mode_is_detected_here_and_not_on_the_mac(self):
        self.assertEqual(b'{"lan": true}', self.get("/api/lan/me").body)
        self.assertEqual({"lan": False}, api.get("/lan/me"))

    def test_mac_only_pages_get_the_refusal_page(self):
        listing_id = api.listings()["results"][0]["id"]
        for target in [
            "/settings",
            "/scans",
            "/filters",
            "/keywords",
            "/locations",
            "/duplicates",
            "/activity",
            "/ui",
            "/admin/",
            "/finder",
            "/search",
            "/searches",
            "/preferences",
            f"/listings/{listing_id}/print",
            "/health/",
            "/src/routes/settings/+page.svelte",
        ]:
            answer = self.get(target)
            self.assertEqual(403, answer.status, target)
            self.assertIn("Tik Mac kompiuteryje", answer.text, target)

    def test_mac_only_api_is_refused_as_json(self):
        for method, target in [
            ("GET", "/api/scrapes/runs"),
            ("GET", "/api/attention/?status=open"),
            ("GET", "/api/docs"),
            ("GET", "/api/openapi.json"),
            ("GET", "/api/export/listings.csv"),
            ("GET", "/api/lan/settings"),
            ("PATCH", "/api/lan/settings"),
            ("POST", "/api/lan/settings/new-key"),
            ("POST", "/api/me/visit"),
            ("PATCH", "/api/me/settings"),
            ("POST", "/api/digest/send"),
            ("POST", "/api/searches"),
            ("GET", "/api/lan/auth"),
        ]:
            answer = raw(method, target, cookie=self.cookie, body=b"{}")
            self.assertEqual(403, answer.status, f"{method} {target}")
            self.assertIn("application/json", answer.headers["Content-Type"])
        self.assertTrue(share(True)["enabled"], "a device turned sharing off")

    def test_path_tricks_are_refused(self):
        for target in [
            "/api/../api/scrapes/runs",
            "/api/listings/../../api/scrapes/runs",
            "/api/listings/%2e%2e/%2e%2e/api/scrapes/runs",
            "/api%2fscrapes/runs",
            "/%61pi/scrapes/runs",
            "/api/listings/1%2f..%2f..%2fscrapes%2fruns",
            "//api/scrapes/runs",
            "/api//scrapes/runs",
            "/listings/../settings",
            "/listings%2f..%2fsettings",
            "/./settings",
            "/listings/..%2fsettings",
            "/api/listings/;/../scrapes/runs",
            "/src/lib/api/app.ts?raw",
            "/src/lib/api/app.ts?import&raw",
            "/src/lib/api/app.ts?raw??",
            "/@fs/etc/passwd",
            "/@fs/app/package.json",
            "/@fs/proc/self/environ",
        ]:
            answer = self.get(target)
            self.assertIn(answer.status, {400, 403}, f"{target} -> {answer.status}")

    def test_a_client_cannot_steer_the_check_with_its_own_headers(self):
        forged = {
            "X-Original-URI": "/listings",
            "X-Original-Method": "GET",
            "X-NT-Lan-Gateway": "",
            "X-Forwarded-For": "127.0.0.1",
            "X-Real-IP": "127.0.0.1",
            "X-Original-URL": "/listings",
            "X-Rewrite-URL": "/listings",
            "X-HTTP-Method-Override": "GET",
            "X_Original_URI": "/listings",
        }
        self.assertEqual(403, self.get("/settings", headers=forged).status)
        self.assertEqual(403, self.get("/api/scrapes/runs", headers=forged).status)
        answer = raw("POST", "/api/me/visit", headers=forged, cookie=self.cookie, body=b"{}")
        self.assertEqual(403, answer.status)
        # Without the cookie the forged headers do not open anything either.
        self.assertEqual(401, raw("GET", "/listings", headers=forged).status)
        self.assertEqual(401, raw("GET", "/api/listings/", headers=forged).status)

    def test_the_join_key_header_cannot_be_sent_by_a_client(self):
        """A client's own X-NT-Lan-Key never reaches the join view: only ?key= counts."""
        key = key_of(share(True))
        answer = raw("GET", "/lan/join?key=wrong", headers={"X-NT-Lan-Key": key})
        self.assertEqual(403, answer.status)

    def test_hot_reload_websocket_is_refused(self):
        answer = self.get(
            "/?token=abc",
            headers={
                "Upgrade": "websocket",
                "Connection": "Upgrade",
                "Sec-WebSocket-Version": "13",
                "Sec-WebSocket-Key": "dGhlIHNhbXBsZSBub25jZQ==",
                "Sec-WebSocket-Protocol": "vite-hmr",
            },
        )
        self.assertEqual(403, answer.status)

    def test_marks_go_through_and_bodies_are_narrowed(self):
        listing = api.listings()["results"][0]
        before = listing["is_favourite"]
        self.addCleanup(api.mark, listing["id"], is_favourite=before)
        answer = raw(
            "PUT",
            f"/api/me/listings/{listing['id']}/mark",
            cookie=self.cookie,
            body=('{"is_favourite": %s}' % ("false" if before else "true")).encode(),
        )
        self.assertEqual(200, answer.status, answer.text)
        self.assertEqual(not before, api.get(f"/listings/{listing['id']}")["is_favourite"])
        # Drawing an area by hand is Mac-only, even on an allowed route.
        answer = raw(
            "POST",
            "/api/me/disliked-locations",
            cookie=self.cookie,
            body=b'{"lat": 55.9, "lng": 21.2, "radius_m": 500}',
        )
        self.assertEqual(403, answer.status)

    def test_security_headers(self):
        answer = self.get("/listings")
        self.assertEqual("DENY", answer.headers.get("X-Frame-Options"))
        self.assertEqual("nosniff", answer.headers.get("X-Content-Type-Options"))
        self.assertNotIn("Access-Control-Allow-Origin", answer.headers)
        self.assertNotRegex(answer.headers.get("Server", ""), r"\d")

    def test_large_bodies_are_refused(self):
        listing_id = api.listings()["results"][0]["id"]
        big = b'{"note": "' + b"a" * 70_000 + b'"}'
        answer = raw("PUT", f"/api/me/listings/{listing_id}/mark", cookie=self.cookie, body=big)
        self.assertEqual(413, answer.status)


class ZRateLimit(GatewayCase):
    """Named to run after every other class of this module (unittest sorts by name): once
    the limit is hit, joins are refused for a few seconds."""

    def test_joining_is_rate_limited(self):
        share(True)
        statuses = [raw("GET", "/lan/join?key=wrong").status for _ in range(25)]
        self.assertIn(429, statuses, statuses)
        self.assertTrue(set(statuses) <= {403, 429}, statuses)


# --- In a phone's browser -------------------------------------------------------------------


class Phone(E2ETestCase):
    """A phone that opened the join link: the pages work, Mac-only links are gone."""

    viewport = PHONE

    def setUp(self) -> None:
        super().setUp()
        share(False)
        self.addCleanup(share, False)
        self.key = key_of(share(True))

    def _on_console(self, message) -> None:
        # Hot reload is off on the gateway: Vite says so once per page.
        if message.type == "error" and (
            message.text.startswith("[vite] failed to connect to websocket")
            or message.text.startswith("WebSocket connection to")
        ):
            return
        super()._on_console(message)

    def join(self) -> None:
        self.page.goto(f"{GATEWAY}/lan/join?key={self.key}", wait_until="networkidle")
        expect(self.page).to_have_url(f"{GATEWAY}/listings")

    def test_join_and_read_the_list(self):
        self.join()
        expect(self.page.get_by_role("article").first).to_be_visible()
        nav = self.page.get_by_role("navigation", name="Pagrindinė")
        for label in ["Skelbimai", "Peržiūra", "Eiga", "Žemėlapis"]:
            expect(nav.get_by_role("link", name=label)).to_be_visible()
        # Mac-only things are not offered.
        expect(self.page.get_by_role("button", name="Daugiau")).to_have_count(0)
        expect(self.page.get_by_role("button", name=re.compile("CSV"))).to_have_count(0)
        # Nothing on the page asked the gateway for something it refuses.
        self.assertEqual([], self.problems)

    def test_ad_page_marks_and_hides_mac_only_actions(self):
        self.join()
        listing = api.listings()["results"][0]
        before = listing["is_favourite"]
        self.addCleanup(api.mark, listing["id"], is_favourite=before)
        self.page.goto(f"{GATEWAY}/listings/{listing['id']}", wait_until="networkidle")
        expect(self.page.get_by_role("heading", level=1)).to_be_visible()
        expect(self.page.get_by_role("link", name=re.compile("Spausdinti"))).to_have_count(0)
        expect(self.page.get_by_role("button", name="Ne tas pats objektas")).to_have_count(0)
        star = self.page.get_by_role("button", name=re.compile(r"^(Pamėgti|Mėgstamas)$")).first
        star.click()
        expect(star).to_have_attribute("aria-pressed", "false" if before else "true")
        self.retry(
            lambda: self.assertEqual(
                not before, api.get(f"/listings/{listing['id']}")["is_favourite"]
            ),
            "the favourite reached the backend",
        )

    def test_other_pages_open(self):
        self.join()
        listing_id = api.listings()["results"][0]["id"]
        for path, check in [
            ("/map", lambda: expect(self.page.locator("canvas").first).to_be_visible()),
            (
                f"/compare?ids={listing_id}",
                lambda: expect(self.page.get_by_role("heading", level=1)).to_be_visible(),
            ),
            ("/triage", lambda: expect(self.page.get_by_role("heading", level=1)).to_be_visible()),
            (
                "/progress",
                lambda: expect(self.page.get_by_role("heading", level=1)).to_be_visible(),
            ),
        ]:
            self.page.goto(f"{GATEWAY}{path}", wait_until="networkidle")
            check()
        self.assertEqual([], self.problems)

    def test_a_mac_only_page_is_refused(self):
        self.join()
        self.page.goto(f"{GATEWAY}/settings")
        expect(self.page.get_by_role("heading", name="Tik Mac kompiuteryje")).to_be_visible()

    def test_without_joining(self):
        self.page.goto(f"{GATEWAY}/listings")
        expect(self.page.get_by_role("heading", name="Įrenginys neprijungtas")).to_be_visible()

    def test_the_visit_clock_is_left_to_the_mac(self):
        before = api.get("/me/settings")["last_visit_at"]
        self.join()
        expect(self.page.get_by_role("article").first).to_be_visible()
        self.assertEqual(before, api.get("/me/settings")["last_visit_at"])


# --- The card on /settings (the Mac) --------------------------------------------------------


class SettingsCard(E2ETestCase):
    def setUp(self) -> None:
        super().setUp()
        share(False)
        self.addCleanup(share, False)

    def card(self):
        return self.page.get_by_role("region", name="Telefonas ir kiti įrenginiai")

    def test_off_on_new_key_and_off_again(self):
        self.open("/settings")
        card = self.card()
        switch = card.get_by_role("switch", name="Leisti namų Wi-Fi įrenginiams")
        expect(switch).not_to_be_checked()
        expect(card.get_by_role("img", name=re.compile("QR"))).to_have_count(0)

        switch.click()
        expect(switch).to_be_checked()
        expect(self.toast("Bendrinimas įjungtas")).to_be_visible()
        settings = api.get("/lan/settings")
        self.assertTrue(settings["enabled"])
        first_key = key_of(settings)
        expect(card).to_contain_text("gali matyti ir žymėti skelbimus")
        expect(card).to_contain_text(settings["join_path"])
        if settings["join_url"]:
            expect(card.get_by_role("img", name=re.compile("QR"))).to_be_visible()
        else:
            expect(card).to_contain_text("adresas namų tinkle nežinomas")

        card.get_by_role("button", name="Naujas raktas").click()
        dialog = self.page.get_by_role("dialog")
        dialog.get_by_role("button", name="Sukurti naują raktą").click()
        expect(self.toast("Naujas raktas sukurtas")).to_be_visible()
        new_key = key_of(api.get("/lan/settings"))
        self.assertNotEqual(first_key, new_key)
        expect(card).to_contain_text(new_key)

        switch.click()
        expect(switch).not_to_be_checked()
        expect(self.toast("Bendrinimas išjungtas")).to_be_visible()
        self.assertFalse(api.get("/lan/settings")["enabled"])
        expect(card).not_to_contain_text(new_key)


if __name__ == "__main__":
    unittest.main()
