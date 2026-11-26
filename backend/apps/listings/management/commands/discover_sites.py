"""Run site discovery now (`pnpm discover`): the weekly job's work, on demand.

    python manage.py discover_sites

Sends the `searches:` phrases of sites.yml to the Brave Search API and stores the sites it does
not know as suggestions for /sites. Needs BRAVE_SEARCH_API_KEY in .env; without it prints how to
turn the feature on and sends nothing.
"""

from __future__ import annotations

from django.core.management.base import BaseCommand

from apps.listings import discovery


class Command(BaseCommand):
    help = "Ask the Brave Search API for ad sites sites.yml does not list (suggestions on /sites)."

    def handle(self, *args, **options):
        run = discovery.run_discovery()
        if run is None:
            self.stdout.write(
                "Site discovery is off. Put BRAVE_SEARCH_API_KEY in .env and run pnpm restart."
            )
            return
        self.stdout.write(
            f"{run.searches_sent} searches, {run.results} results, {run.new_sites} new sites"
        )
        if run.error:
            self.stdout.write(f"Stopped: {run.error}")
