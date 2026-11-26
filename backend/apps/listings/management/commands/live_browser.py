"""The live browser from a terminal, for scripts/stack.sh (`pnpm session`, `pnpm scrape`).

    python manage.py live_browser open <source> [url] [--minutes N]
        open the source's profile in the live browser, as "Atidaryti naršyklę" on /activity
        does (the same checks: registry source, a page of its own site, one at a time)
    python manage.py live_browser queue <source>
        print the queue the source's scans go to: browser or scraping
    python manage.py live_browser scan <source> [--max-pages N]
        queue one scan now (a manual run), routed like every other scan

Errors are the same Lithuanian lines the page shows, with exit code 1.
"""

from __future__ import annotations

from django.core.management.base import BaseCommand, CommandError, CommandParser

from apps.listings import attention, live_browser
from apps.listings.routing import queue_for_source
from apps.listings.sources import get_source


class Command(BaseCommand):
    help = "Open a source's profile in the live browser, or queue a scan, from a terminal."

    def add_arguments(self, parser: CommandParser) -> None:
        sub = parser.add_subparsers(dest="action", required=True)
        open_ = sub.add_parser("open", help="Open the source's profile in the live browser")
        open_.add_argument("source")
        open_.add_argument("url", nargs="?", default=None)
        open_.add_argument("--minutes", type=int, default=None)
        queue = sub.add_parser("queue", help="Print the queue the source's scans go to")
        queue.add_argument("source")
        scan = sub.add_parser("scan", help="Queue one manual scan of the source")
        scan.add_argument("source")
        scan.add_argument("--max-pages", type=int, default=None)

    def handle(self, *args: object, **options: object) -> None:
        action = options["action"]
        source = str(options["source"])
        if action == "open":
            self._open(source, options["url"], options["minutes"])
        elif action == "queue":
            self.stdout.write(queue_for_source(source))
        else:
            self._scan(source, options["max_pages"])

    def _open(self, source: str, url: object, minutes: object) -> None:
        try:
            session = live_browser.request_open(
                source,
                str(url) if url else None,
                int(minutes) if isinstance(minutes, int) else None,
            )
        except live_browser.LiveBrowserError as exc:
            raise CommandError(str(exc)) from None
        lines = [
            f"{live_browser.source_label(source)}: {live_browser.display_url(session.url)} "
            f"atidaroma gyvoje naršyklėje ({session.minutes} min.)."
        ]
        if live_browser.browser_scan_running() is not None:
            lines.append("Ten dabar vyksta nuskaitymas: naršyklė atsidarys jam pasibaigus.")
        lines.append(f"Žiūrėkite ir valdykite: {attention.activity_url()}")
        self.stdout.write("\n".join(lines))

    def _scan(self, source: str, max_pages: object) -> None:
        from apps.listings.tasks import run_spider

        try:
            get_source(source)
        except ValueError as exc:
            raise CommandError(str(exc)) from None
        overrides = {"max_pages": max_pages} if isinstance(max_pages, int) else {}
        result = run_spider.delay(source, **overrides)
        self.stdout.write(
            f"{live_browser.source_label(source)}: nuskaitymas įdėtas į eilę "
            f"„{queue_for_source(source)}“ (užduotis {result.id}). "
            f"Eiga: {attention.activity_url()}"
        )
