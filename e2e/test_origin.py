"""Another web page in the owner's browser cannot change the app; the app's own pages can.

The backend refuses a write that comes from another site (backend/apps/personal/origin.py;
its unit tests are backend/apps/personal/tests/test_origin.py). Here a real Chromium proves it
end to end, through the private frontend's dev proxy to the private backend.

The other site is served by this module on 127.0.0.1 at a free port: another origin and
another site than http://localhost:5173, and loopback like the app, so Chromium's
local-network rules cannot be what stops the request. It sends what any page can send without
asking the server first: a no-cors fetch with a text/plain body, and a plain form. Neither
needs a CORS preflight, and the backend used to act on both (a new disliked area here).

Each test removes what it added the usual way: the area is switched off (never deleted).
"""

from __future__ import annotations

import html
import http.server
import json
import re
import threading
import uuid
from urllib.parse import parse_qs, urlsplit

from support import BASE, E2ETestCase, expect

AREAS = "/api/me/disliked-locations"
# Inside Lithuania, away from every seeded ad, the smallest radius the API takes.
POINT = {"lat": 54.0, "lng": 26.5, "radius_m": 100}


def _form_page(target: str, label: str) -> str:
    """A form that posts JSON as text/plain: the name holds the JSON up to an open string,
    the value closes it, and the browser joins them with "=" (the classic form CSRF)."""
    head = json.dumps({**POINT, "label": label})[:-1] + ', "pad": "'
    return (
        "<!doctype html><meta charset=utf-8><title>Kita svetainė</title>"
        f'<form method="post" enctype="text/plain" action="{html.escape(target)}">'
        f'<input type="hidden" name="{html.escape(head)}" value="{html.escape(chr(34) + "}")}">'
        "<button>Siųsti</button></form>"
    )


class _OtherSite(http.server.BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802 - the stdlib's name
        query = parse_qs(urlsplit(self.path).query)
        label = query.get("label", [""])[0]
        page = (
            _form_page(f"{BASE}{AREAS}", label)
            if label
            else "<!doctype html><meta charset=utf-8><title>Kita svetainė</title><p>Labas"
        )
        body = page.encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args) -> None:
        pass


class Origins(E2ETestCase):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _OtherSite)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.other_site = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        super().tearDownClass()

    def setUp(self) -> None:
        super().setUp()
        self.snapshot_locations()
        self.label = f"e2e-origin-{uuid.uuid4().hex[:10]}"
        self.body = json.dumps({**POINT, "label": self.label})

    def _added(self) -> list[dict]:
        return [row for row in self.api.disliked() if row["label"] == self.label]

    def _is_area_write(self, response) -> bool:
        return urlsplit(response.url).path == AREAS and response.request.method == "POST"

    # -- another site

    def test_a_no_cors_fetch_from_another_site_is_refused(self):
        self.expect_api_error(403, AREAS)
        self.page.goto(f"{self.other_site}/", wait_until="load")
        with self.page.expect_response(self._is_area_write) as answer:
            sent = self.page.evaluate(
                """([url, body]) => fetch(url, {
                    method: 'POST', mode: 'no-cors',
                    headers: {'Content-Type': 'text/plain'}, body,
                }).then(() => 'sent', (error) => String(error))""",
                [f"{BASE}{AREAS}", self.body],
            )
        self.assertEqual("sent", sent)
        self.assertEqual(403, answer.value.status)
        headers = answer.value.request.all_headers()
        self.assertEqual(self.other_site, headers.get("origin"))
        self.assertEqual([], self._added())

    def test_a_form_from_another_site_is_refused(self):
        self.expect_api_error(403, AREAS)
        self.page.goto(f"{self.other_site}/?label={self.label}", wait_until="load")
        with self.page.expect_response(self._is_area_write) as answer:
            self.page.get_by_role("button", name="Siųsti").click()
        self.assertEqual(403, answer.value.status)
        self.assertIn("kitos svetainės", json.loads(answer.value.text())["detail"])
        self.assertEqual([], self._added())

    # -- the app's own pages

    def test_the_apps_own_page_still_writes(self):
        for n, own in enumerate((BASE, BASE.replace("localhost", "127.0.0.1"))):
            with self.subTest(own=own):
                label = f"{self.label}-{n}"
                self.page.goto(f"{own}/listings", wait_until="networkidle")
                status = self.page.evaluate(
                    """async ([url, body]) => (await fetch(url, {
                        method: 'POST', headers: {'Content-Type': 'application/json'}, body,
                    })).status""",
                    [AREAS, json.dumps({**POINT, "label": label})],
                )
                self.assertEqual(201, status)
                rows = [row for row in self.api.disliked() if row["label"] == label]
                self.assertEqual(1, len(rows))

    def test_a_button_of_the_ad_page_still_saves(self):
        """A real button of a real page: the star, a PUT the browser sends with its Origin."""
        listing = self.api.listings()["results"][0]
        before = listing["is_favourite"]
        self.addCleanup(self.api.mark, listing["id"], is_favourite=before)
        self.open(f"/listings/{listing['id']}")
        star = self.page.get_by_role("button", name=re.compile(r"^(Pamėgti|Mėgstamas)$")).first
        with self.page.expect_response(
            lambda r: r.request.method == "PUT" and "/mark" in r.url
        ) as answer:
            star.click()
        self.assertEqual(200, answer.value.status)
        self.assertEqual(BASE, answer.value.request.all_headers().get("origin"))
        expect(star).to_have_attribute("aria-pressed", "false" if before else "true")
        self.assertEqual(not before, self.api.get(f"/listings/{listing['id']}")["is_favourite"])
