"""Screenshot one page of this checkout's private frontend (started by `scripts/wt.sh up`).

Run through `bash scripts/wt.sh shot <path> <name.png> [--mobile] [--tablet] [--full] [--wait MS]`:
it runs inside the scrapers image (which has Playwright and Chromium) in the frontend
container's network, so the page is http://localhost:5173<path>. The PNG lands in .shots/.
Console errors and failed requests are printed, because a blank screenshot usually has one.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

VIEWPORTS = {"desktop": (1440, 900), "tablet": (820, 1180), "mobile": (390, 844)}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("path")
    parser.add_argument("name")
    parser.add_argument("--mobile", action="store_true")
    parser.add_argument("--tablet", action="store_true")
    parser.add_argument("--full", action="store_true", help="whole page, not just the viewport")
    parser.add_argument("--wait", type=int, default=800, help="extra ms after network idle")
    args = parser.parse_args()

    size = VIEWPORTS["mobile" if args.mobile else "tablet" if args.tablet else "desktop"]
    out = Path(".shots") / args.name
    out.parent.mkdir(parents=True, exist_ok=True)
    problems: list[str] = []

    def on_console(message) -> None:
        if message.type == "error":
            problems.append(f"console error: {message.text}")

    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--use-gl=swiftshader", "--enable-unsafe-swiftshader"])
        page = browser.new_page(viewport={"width": size[0], "height": size[1]})
        page.on("console", on_console)
        page.on("pageerror", lambda error: problems.append(f"page error: {error}"))
        page.on("requestfailed", lambda request: problems.append(f"request failed: {request.url}"))
        response = page.goto(
            f"http://localhost:5173{args.path}", wait_until="networkidle", timeout=60_000
        )
        page.wait_for_timeout(args.wait)
        page.screenshot(path=str(out), full_page=args.full)
        browser.close()

    print(f"{out} ({size[0]}x{size[1]}), HTTP {response.status if response else '?'}")
    for line in problems[:20]:
        print("  " + line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
