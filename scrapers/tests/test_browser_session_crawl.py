"""End to end (item 18): two real `scrapy runspider` crawls of a session source, in a real
headless Chromium, against a local HTTP server. The first crawl gets a cookie; the second,
a new process, sends it back: the persistent profile carried it. The browser sends its own
user agent, not Scrapy's.

No network beyond 127.0.0.1. Starts Chromium twice, so it takes some seconds. The
ScrapeRunRecorder is off; the session status write at the end fails softly without a DB.
"""

import json
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

SCRAPERS_DIR = Path(__file__).resolve().parent.parent

SPIDER = """
import json
import scrapy

from realestate_spiders.browser_session import BrowserSessionSpider


class SessionProbe(BrowserSessionSpider, scrapy.Spider):
    name = "session-probe"

    async def start(self):
        yield scrapy.Request(self.base + self.path, callback=self.parse)

    def parse(self, response):
        return None

    def closed(self, reason):
        with open(self.out, "w") as f:
            json.dump({**self.crawler.stats.get_stats(), "finish_reason": reason}, f, default=str)
"""


class _Site(BaseHTTPRequestHandler):
    seen: dict[str, dict[str, str]] = {}

    def do_GET(self) -> None:  # noqa: N802 (http.server API)
        _Site.seen[self.path] = {
            "cookie": self.headers.get("Cookie", ""),
            "user_agent": self.headers.get("User-Agent", ""),
        }
        if self.path == "/robots.txt":
            self.send_response(404)
            self.end_headers()
            return
        body = b"<html><head><title>Namas</title></head><body><h1>Namas</h1></body></html>"
        self.send_response(200)
        if self.path == "/login":
            self.send_header("Set-Cookie", "nt_session=abc123; Path=/; Max-Age=86400")
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args: object) -> None:
        return None


def _crawl(base: str, path: str, workdir: Path, profiles: Path) -> dict:
    spider_file = workdir / "session_probe.py"
    spider_file.write_text(SPIDER)
    out = workdir / f"stats{path.replace('/', '_')}.json"
    cmd = [
        sys.executable, "-m", "scrapy", "runspider", str(spider_file),
        "-a", f"base={base}", "-a", f"path={path}", "-a", f"out={out}",
        "-s", "BROWSER_SESSION_SOURCES=session-probe",
        "-s", f"BROWSER_PROFILES_DIR={profiles}",
        "-s", "DOWNLOAD_DELAY=3",
        "-s", "BROWSER_SESSION_EXTRA_WAIT_MIN_S=0",
        "-s", "BROWSER_SESSION_EXTRA_WAIT_MAX_S=0",
        "-s", "CAPTCHA_HANDLER=noop",
        "-s", "LOG_LEVEL=WARNING",
        "-s", 'EXTENSIONS={"realestate_spiders.extensions.ScrapeRunRecorder": null}',
        "-s", "ITEM_PIPELINES={}",
    ]  # fmt: skip
    result = subprocess.run(cmd, cwd=SCRAPERS_DIR, capture_output=True, text=True, timeout=180)
    if result.returncode != 0 or not out.exists():
        raise AssertionError(f"crawl failed (exit {result.returncode}):\n{result.stderr[-3000:]}")
    return json.loads(out.read_text())


class BrowserSessionCrawlTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _Site)
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()

    def test_profile_keeps_cookies_across_crawls_and_browser_sends_its_own_headers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            work, profiles = Path(tmp), Path(tmp) / "profiles"
            first = _crawl(self.base, "/login", work, profiles)
            second = _crawl(self.base, "/listing", work, profiles)
            profile = profiles / "session-probe"
            self.assertTrue((profile / "Default").is_dir(), list(profile.iterdir()))
            self.assertFalse((profile / ".nt-profile.lock").exists())  # released on close
            day = json.loads((profile / ".nt-pages.json").read_text())

        self.assertEqual(first.get("nt/session/pages"), 1, first)
        self.assertEqual(first.get("playwright/context_count/persistent/True"), 1, first)
        self.assertEqual(second.get("nt/session/pages"), 1, second)
        self.assertEqual(day["pages"], 2)
        self.assertIn("nt_session=abc123", _Site.seen["/listing"]["cookie"])
        user_agent = _Site.seen["/listing"]["user_agent"]
        self.assertIn("Chrome", user_agent)
        self.assertNotIn("Windows NT", user_agent)  # the project's USER_AGENT is not put on it


if __name__ == "__main__":
    unittest.main()
