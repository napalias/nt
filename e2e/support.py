"""The shared harness of the end-to-end suite: one Chromium per run, one browser context per
test, a small client for the app's own API, and the rules every test is held to.

Every test fails on any of these, unless it said it expected them:
- a console error or an uncaught page error,
- an HTTP 4xx or 5xx answer from /api/ (`expect_api_error` lists the ones a test provokes),
- a request to anything that is not this app (portal photos and map tiles are answered with a
  one-pixel image instead of being fetched; any other outside host is a failure).

Runs inside the scrapers image (Playwright + Chromium, no pytest) with the private frontend's
network, so the app is http://localhost:5173. See e2e/README.md.
"""

from __future__ import annotations

import atexit
import json
import os
import re
import struct
import unittest
import urllib.error
import urllib.request
import zlib
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import BrowserContext, Page, expect, sync_playwright

BASE = os.environ.get("E2E_BASE_URL", "http://localhost:5173").rstrip("/")
LOCAL_HOSTS = {"localhost", "127.0.0.1"}
if urlsplit(BASE).hostname not in LOCAL_HOSTS:
    raise SystemExit(
        f"E2E_BASE_URL must be local, got {BASE!r}: the suite never visits a real site."
    )

SHOTS = Path(os.environ.get("E2E_SHOTS", ".shots/e2e"))
# A dev server compiles each page on first use: be generous, a failing test still ends.
TIMEOUT_MS = int(os.environ.get("E2E_TIMEOUT_MS", "20000"))
DESKTOP = {"width": 1440, "height": 900}
PHONE = {"width": 390, "height": 844}


def _png(size: int, grey: int) -> bytes:
    """A flat grey square PNG, built here so no image file or library is needed."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    header = struct.pack(">IIBBBBB", size, size, 8, 0, 0, 0, 0)  # 8-bit greyscale
    rows = b"".join(b"\x00" + bytes([grey]) * size for _ in range(size))
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(rows))
        + chunk(b"IEND", b"")
    )


# What portal photos and map tiles are answered with: a 256 px light grey tile.
PIXEL = _png(256, 235)
# Hosts whose images are stubbed: the seed's fake portals and the map's tile server.
STUBBED_HOSTS = {"tile.openstreetmap.org"}
STUBBED_SUFFIXES = (".invalid",)

# The Lithuanian count words the pages print: "10 skelbimų", "1 skelbimas", "3 skelbimai".
COUNT_RE = re.compile(r"(\d[\d\s  ]*)\s+skelbim")


def number_in(text: str) -> int:
    """The ad count in a text like "10 skelbimų" (spaces and no-break spaces between digits
    are allowed: "1 234 skelbimai")."""
    match = COUNT_RE.search(text)
    if not match:
        raise AssertionError(f"no 'N skelbimų' count in {text!r}")
    return int(re.sub(r"\D", "", match.group(1)))


def digits(text: str) -> str:
    """A price or count as plain digits: "125 000 €" -> "125000"."""
    return re.sub(r"\D", "", text)


def loose(text: str) -> re.Pattern[str]:
    """A regex that finds `text` whatever kind of space the page printed between its words
    (Intl formats numbers with no-break spaces)."""
    return re.compile(r"\s+".join(re.escape(part) for part in text.split()))


# --- The app's own API, for setup, undo and "was anything sent?" ----------------------------


class Api:
    """JSON over HTTP against the same origin the browser uses (the Vite proxy)."""

    def call(self, method: str, path: str, body: dict | None = None):
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(
            f"{BASE}/api{path}",
            data=data,
            method=method,
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                raw = response.read()
        except urllib.error.HTTPError as error:
            body = error.read()[:300]
            raise AssertionError(f"{method} /api{path} -> {error.code}: {body!r}") from None
        return json.loads(raw) if raw else None

    def get(self, path: str):
        return self.call("GET", path)

    def listings(self, **query) -> dict:
        params = "&".join(f"{k}={v}" for k, v in {"view": "all", **query}.items())
        return self.get(f"/listings/?{params}")

    def listing_id(self, title_part: str) -> int:
        """The id of the one listing whose title contains `title_part` (any status)."""
        found = []
        for view in ("all", "hidden", "inactive"):
            for row in self.listings(view=view)["results"]:
                if title_part in row["title"]:
                    found.append(row["id"])
        found = sorted(set(found))
        if len(found) != 1:
            raise AssertionError(f"{len(found)} listings match {title_part!r}; reseed the data?")
        return found[0]

    def mark(self, listing_id: int, **fields):
        return self.call("PUT", f"/me/listings/{listing_id}/mark", fields)

    def disliked(self) -> list[dict]:
        return self.get("/me/disliked-locations?include_inactive=true")


api = Api()


# --- One browser for the whole run ----------------------------------------------------------


class _Browser:
    playwright = None
    browser = None
    warmed = False

    @classmethod
    def get(cls):
        if cls.browser is None:
            cls.playwright = sync_playwright().start()
            # The swiftshader flags give MapLibre a software WebGL (as scripts/wt_shot.py does).
            cls.browser = cls.playwright.chromium.launch(
                args=["--use-gl=swiftshader", "--enable-unsafe-swiftshader"]
            )
            atexit.register(cls.close)
        if not cls.warmed:
            cls.warmed = True
            cls._warm_up()
        return cls.browser

    @classmethod
    def _warm_up(cls) -> None:
        """Open every page once. The dev server compiles a page on first use and may reload it
        once when it finds new dependencies; do that before the first test, not during it."""
        context = cls.browser.new_context(viewport=DESKTOP)
        context.route("**/*", _stub_outside)
        page = context.new_page()
        for path in (
            "/listings",
            "/map",
            "/filters?new",
            "/keywords",
            "/locations",
            "/settings",
            "/duplicates",
            "/scans",
            "/activity",
            "/triage",
            "/progress",
            "/compare",
            "/ui",
        ):
            try:
                page.goto(f"{BASE}{path}", wait_until="networkidle", timeout=60_000)
                page.wait_for_timeout(500)
            except Exception as error:  # a slow first compile must not fail the run
                print(f"warm-up {path}: {error}")
        context.close()

    @classmethod
    def close(cls) -> None:
        try:
            if cls.browser is not None:
                cls.browser.close()
            if cls.playwright is not None:
                cls.playwright.stop()
        finally:
            cls.browser = cls.playwright = None


def _stub_outside(route) -> None:
    host = urlsplit(route.request.url).hostname or ""
    if host in LOCAL_HOSTS:
        route.continue_()
    elif host in STUBBED_HOSTS or host.endswith(STUBBED_SUFFIXES):
        route.fulfill(status=200, content_type="image/png", body=PIXEL)
    else:
        route.abort()


# --- The test case --------------------------------------------------------------------------


class E2ETestCase(unittest.TestCase):
    """A fresh browser context and page per test, with the failure rules above."""

    viewport = DESKTOP

    def setUp(self) -> None:
        self.api = api
        self.problems: list[str] = []
        self._allowed: list[tuple[int, str]] = []
        self._context: BrowserContext = _Browser.get().new_context(
            viewport=self.viewport, locale="lt-LT", timezone_id="Europe/Vilnius"
        )
        self._context.set_default_timeout(TIMEOUT_MS)
        expect.set_options(timeout=TIMEOUT_MS)
        self._context.route("**/*", self._route)
        self.page: Page = self._context.new_page()
        self.page.on("console", self._on_console)
        self.page.on("pageerror", lambda error: self.problems.append(f"page error: {error}"))
        self.page.on("response", self._on_response)
        self.page.on("requestfailed", self._on_request_failed)
        # Registered first, so it runs last: a test's own undo steps come before the verdict.
        self.addCleanup(self._verdict)

    # -- what counts as a problem

    def _route(self, route) -> None:
        host = urlsplit(route.request.url).hostname or ""
        if (
            host not in LOCAL_HOSTS
            and host not in STUBBED_HOSTS
            and not host.endswith(STUBBED_SUFFIXES)
        ):
            self.problems.append(f"request to an outside host: {route.request.url}")
        _stub_outside(route)

    def _on_console(self, message) -> None:
        if message.type != "error":
            return
        # "Failed to load resource: ... status of 404" repeats a response the next hook judges.
        if message.text.startswith("Failed to load resource"):
            return
        self.problems.append(f"console error: {message.text}")

    def _on_response(self, response) -> None:
        url = urlsplit(response.url)
        if url.path.startswith("/api/") and response.status >= 400:
            if not any(
                status == response.status and part in response.url for status, part in self._allowed
            ):
                where = f"{url.path}?{url.query}" if url.query else url.path
                self.problems.append(
                    f"HTTP {response.status} from {response.request.method} {where}"
                )

    def _on_request_failed(self, request) -> None:
        failure = request.failure or ""
        # A request cut off by a navigation or a closed page is not an error.
        if "ERR_ABORTED" in failure or "NS_BINDING_ABORTED" in failure:
            return
        if urlsplit(request.url).hostname in LOCAL_HOSTS:
            self.problems.append(f"request failed: {request.method} {request.url}: {failure}")

    def expect_api_error(self, status: int, path_part: str) -> None:
        """This test provokes an HTTP `status` from an /api/ URL containing `path_part`."""
        self._allowed.append((status, path_part))

    def _verdict(self) -> None:
        self.assertEqual([], self.problems, "console, network or API problems during the test")

    def run(self, result=None):
        result = super().run(result)
        # The cleanups (including the verdict) have run. A test that failed leaves a picture.
        if result is not None and self._failed(result):
            try:
                SHOTS.mkdir(parents=True, exist_ok=True)
                self.page.screenshot(path=str(SHOTS / f"{self.id()}.png"))
            except Exception:
                pass
        try:
            self._context.close()
        except Exception:
            pass
        return result

    def _failed(self, result) -> bool:
        mine = self.id()
        return any(test.id() == mine for test, _ in [*result.failures, *result.errors])

    # -- helpers the tests share

    def open(self, path: str) -> Page:
        """Go to a page of the app and wait until the network is quiet."""
        self.page.goto(f"{BASE}{path}", wait_until="networkidle")
        return self.page

    def card(self, title_part: str):
        """The list card (an <article>) whose heading contains `title_part`."""
        return self.page.get_by_role("article").filter(
            has=self.page.get_by_role("heading", name=re.compile(re.escape(title_part)))
        )

    def toast(self, text: str | re.Pattern[str]):
        """The toast (role status or alert) that says `text`. A page may repeat the same words
        in a status line of its own; the first match is the one that appeared first."""
        pattern = text if isinstance(text, re.Pattern) else re.compile(re.escape(text))
        return (
            self.page.get_by_role("status")
            .or_(self.page.get_by_role("alert"))
            .filter(has_text=pattern)
            .first
        )

    def retry(self, action: Callable[[], None], what: str, timeout_s: float = 20) -> None:
        """Run `action` until it stops raising: for a step that can land before a page piece
        (a map layer, a handler) is ready, where waiting on a locator is not possible."""
        import time

        deadline = time.monotonic() + timeout_s
        last: Exception | None = None
        while time.monotonic() < deadline:
            try:
                action()
                return
            except Exception as error:  # noqa: BLE001 - re-raised below with context
                last = error
                self.page.wait_for_timeout(300)
        raise AssertionError(f"{what}: still failing after {timeout_s:.0f} s: {last}")

    def restore_locations(self) -> None:
        """Undo, at the end of a test, every disliked area the test added or switched."""
        before = {row["id"]: row["is_active"] for row in self.disliked_at_start}
        for row in self.api.disliked():
            if before.get(row["id"], False) != row["is_active"]:
                self.api.call(
                    "PATCH",
                    f"/me/disliked-locations/{row['id']}",
                    {"is_active": before.get(row["id"], False)},
                )

    def snapshot_locations(self) -> None:
        """Remember the disliked areas now; `restore_locations` puts them back. Registers
        the undo itself."""
        self.disliked_at_start = self.api.disliked()
        self.addCleanup(self.restore_locations)


__all__ = [
    "BASE",
    "PHONE",
    "E2ETestCase",
    "api",
    "digits",
    "expect",
    "loose",
    "number_in",
]
