"""Print the home-Wi-Fi join link and its QR code in the terminal (`pnpm lan`).

Only while sharing is on (Nustatymai → Telefonas ir kiti įrenginiai). `scripts/stack.sh lan`
reads the Mac's current address on the host and passes it with `--host`, so the link is right
even when the address changed after `pnpm start`. Read-only: it never turns sharing on or makes
a key.
"""

from __future__ import annotations

import io

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from apps.personal import lan


class Command(BaseCommand):
    help = "Print the LAN join link and its QR code (only while sharing is on)."

    def add_arguments(self, parser) -> None:
        parser.add_argument(
            "--host",
            default="",
            help="The Mac's address on the home Wi-Fi (default: the LAN_HOST setting).",
        )

    def handle(self, *args, **options) -> None:
        state = lan.load_state()
        if not state.enabled:
            raise CommandError(
                "Sharing with home Wi-Fi devices is off. Turn it on in the app: "
                "Nustatymai -> Telefonas ir kiti įrenginiai."
            )
        host = options["host"] or settings.LAN_HOST
        url = lan.join_url(state.token, host, settings.LAN_PORT)
        if url is None:
            raise CommandError(
                "The Mac's address on the Wi-Fi is unknown (is Wi-Fi on?). Find it in System "
                "Settings -> Wi-Fi -> Details -> IP address, then open "
                f"http://<address>:{settings.LAN_PORT}{lan.join_path(state.token)}"
            )
        self.stdout.write(
            "Anyone on the home Wi-Fi who gets this link can see and mark ads. "
            "A new key (Naujas raktas) signs every device out."
        )
        self.stdout.write(url)
        try:
            import segno
        except ImportError as error:
            raise CommandError(
                "No QR code: the backend image has no `segno` yet. Rebuild it: pnpm start --build"
            ) from error
        # Rendered into a buffer first: the command's stdout wrapper ends every write() with a
        # newline, and segno writes the code in pieces.
        buffer = io.StringIO()
        segno.make(url, error="m").terminal(out=buffer, compact=True)
        self.stdout.write(buffer.getvalue(), ending="")
