"""The owner's site list (`sites.yml`) next to the registry: `pnpm sites`.

    python manage.py sites            read backend/sites.yml
    python manage.py sites --file -   read the list from stdin
    python manage.py sites add        add the links in the text on stdin (pnpm sites add: the
                                      clipboard); a site already listed is named, not added

Prints every site with its state (on, off, skipped, waiting for a crawler) and every place the
file and apps/listings/sources.py disagree. Exit code 1 when they disagree; a site waiting for a
crawler is not an error (that is what /project:add-sites is for).
"""

from __future__ import annotations

import sys
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError, CommandParser

from apps.listings.sites_file import SITES_FILE, Site, add_links, check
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
            "action",
            nargs="?",
            choices=["list", "add"],
            default="list",
            help="list (default) or add: read pasted text from stdin and add its links",
        )
        parser.add_argument(
            "--file", default=str(SITES_FILE), help="Path to the list, or - for stdin (list only)"
        )

    def handle(self, *args, **options) -> None:
        if options["action"] == "add":
            self._add(Path(options["file"]))
            return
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

    def _add(self, path: Path) -> None:
        try:
            result = add_links(sys.stdin.read(), path=path)
        except ValueError as exc:
            raise CommandError(str(exc)) from exc
        if result.found == 0:
            self.stdout.write("No links found in the pasted text.")
            return
        for site in result.added:
            self.stdout.write(f"  added  {site.url}")
        for url, existing in result.duplicates:
            self.stdout.write(f"  already listed as {existing}: {url}")
        self.stdout.write(
            f"\n{len(result.added)} added, {len(result.duplicates)} already listed. "
            "Build the new ones: type /project:add-sites in Claude Code."
        )
