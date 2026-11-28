"""Screenshot one page of this checkout's private frontend (started by `scripts/wt.sh up`).

Run through `bash scripts/wt.sh shot <path> <name.png> [--mobile] [--tablet] [--full] [--wait MS]`:
it runs inside the scrapers image (which has Playwright and Chromium) in the frontend
container's network, so the page is http://localhost:5173<path>. The PNG lands in .shots/.
Console errors and failed requests are printed, because a blank screenshot usually has one.
The exit code is 1 when the page answered with an error status or the console logged an error
(a failed request alone is only listed), 0 otherwise.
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

    status = response.status if response else None
    print(f"{out} ({size[0]}x{size[1]}), HTTP {status if status is not None else '?'}")
    for line in problems[:20]:
        print("  " + line)
    return exit_code(status, problems)


def exit_code(status: int | None, problems: list[str]) -> int:
    """1 when the page answered with an error status (4xx, 5xx) or the console logged an error
    (a `console error` or an uncaught `page error`), and says which on stderr; 0 otherwise.
    A request that never got an answer (an image or tile host that cannot be reached, which
    Chromium also logs as `Failed to load resource: net::ERR_...`) is listed but is not a
    failure; a request that was answered with 4xx or 5xx is. The screenshot is written either
    way."""
    reasons = []
    if status is not None and status >= 400:
        reasons.append(f"the page answered HTTP {status}")
    unreachable = "Failed to load resource: net::"
    errors = [
        p
        for p in problems
        if p.startswith(("console error", "page error")) and unreachable not in p
    ]
    if errors:
        reasons.append(f"{len(errors)} console error(s), listed above")
    if reasons:
        print("FAILED: " + "; ".join(reasons), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
