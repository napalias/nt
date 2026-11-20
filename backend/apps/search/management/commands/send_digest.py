"""python manage.py send_digest [--dry-run] [--force]: send today's digest now, or preview it."""

from __future__ import annotations

from django.core.management.base import BaseCommand

from apps.search.digest import send_digest


class Command(BaseCommand):
    help = "Send the daily digest of new matching ads (e-mail and/or Telegram), or preview it."

    def add_arguments(self, parser) -> None:
        parser.add_argument(
            "--dry-run", action="store_true", help="Print the digest; send and record nothing."
        )
        parser.add_argument(
            "--force",
            action="store_true",
            help="Send even if a digest already went out today (ads are still never repeated).",
        )

    def handle(self, *args, **options) -> None:
        result = send_digest(dry_run=options["dry_run"], force=options["force"])
        self.stdout.write(f"Status: {result['status']}")
        if result["status"] == "no_channels":
            self.stdout.write(
                "No channel is set up: set NOTIFY_EMAIL and/or TELEGRAM_BOT_TOKEN + "
                "TELEGRAM_CHAT_ID in .env."
            )
        for name, info in result["channels"].items():
            line = (
                f"  {name}: {info['status']} "
                f"({info['new']} new, {info['price_drops']} price drops, "
                f"{info['listed']} listed, {info['more']} more)"
            )
            if info["error"]:
                line += f" - {info['error']}"
            self.stdout.write(line)
        if result["preview"]:
            self.stdout.write("")
            self.stdout.write(result["preview"])
