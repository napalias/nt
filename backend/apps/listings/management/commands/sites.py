"""The owner's site list (`sites.yml`) next to the registry: `pnpm sites`.

    python manage.py sites            read backend/sites.yml
    python manage.py sites --file -   read the list from stdin

Prints every site with its state (on, off, skipped, waiting for a crawler) and every place the
file and apps/listings/sources.py disagree. Exit code 1 when they disagree; a site waiting for a
crawler is not an error (that is what /project:add-sites is for).
"""

from __future__ import annotations

import sys
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError, CommandParser

from apps.listings.sites_file import SITES_FILE, Site, check
from apps.listings.sources import get_source


def _state(site: Site) -> str:
    if site.spider:
        try:
            return "on" if get_source(site.spider).enabled else "off"
        except ValueError:
            return "?"
    return "skip" if not site.wanted else "NEW"


class Command(BaseCommand):
    help = "List the sites in sites.yml with their state and check them against the registry."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--file", default=str(SITES_FILE), help="Path to the list, or - for stdin"
        )

    def handle(self, *args, **options) -> None:
        path = options["file"]
        text = sys.stdin.read() if path == "-" else Path(path).read_text(encoding="utf-8")
        report = check(text)
        width = max((len(s.name) for s in report.sites), default=4)
        for site in report.sites:
            line = f"  {_state(site):<5} {site.name:<{width}}  {site.url}"
            self.stdout.write(line)
        wanted = report.wanted
        on = sum(1 for s in report.linked if _state(s) == "on")
        self.stdout.write(
            f"\n{len(report.sites)} sites: {on} scanned, {len(report.linked) - on} off, "
            f"{len(report.skipped)} skipped, {len(wanted)} waiting for a crawler."
        )
        if wanted:
            self.stdout.write("Build the new ones: type /project:add-sites in Claude Code.")
        if report.errors:
            self.stderr.write("\nsites.yml and apps/listings/sources.py disagree:")
            for error in report.errors:
                self.stderr.write(f"  - {error}")
            raise CommandError(f"{len(report.errors)} problem(s) in sites.yml")
