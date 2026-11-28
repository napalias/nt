"""The list marks a card seen after it has been on screen for a moment (700 ms), and sends the
marks in batches (600 ms). Leaving the page inside that wait must send the batch, not drop it.
Playwright's clock holds the page's timers still, so the wait is measured, not raced."""

import json
from datetime import datetime, timedelta, timezone

from support import E2ETestCase, expect


class SeenOnLeaving(E2ETestCase):
    def test_cards_seen_just_before_leaving_are_marked_seen(self):
        rows = self.api.listings(view="all")["results"]
        before = {row["id"]: row["seen_at"] is not None for row in rows}
        self.addCleanup(lambda: [self.api.mark(i, seen=seen) for i, seen in before.items()])
        for listing in before:
            self.api.mark(listing, seen=False)

        sent: list[list[int]] = []

        def on_request(request) -> None:
            if request.method == "POST" and request.url.endswith("/api/me/listings/seen"):
                sent.append(json.loads(request.post_data or "{}").get("ids", []))

        # Start on a page that has no seen tracker, with the clock held still, then reach the
        # list through the router (no reload), so its timers are the held ones.
        self.open("/filters")
        self.page.clock.install()
        self.page.clock.pause_at(datetime.now(timezone.utc) + timedelta(seconds=5))
        self.page.on("request", on_request)
        self.page.evaluate(
            """() => { const a = document.createElement('a'); a.href = '/listings';
                a.id = 'to-list'; a.textContent = 'x'; document.body.append(a); }"""
        )
        self.page.locator("#to-list").click()
        self.page.clock.run_for(150)  # the router's own short waits
        expect(self.page.get_by_role("heading", name="Skelbimai", level=1)).to_be_attached()
        expect(self.page.get_by_role("article").first).to_be_visible()

        # The cards have been on screen for their moment; the batch is still waiting.
        self.page.clock.run_for(750)
        self.page.wait_for_timeout(300)
        self.assertEqual([], sent, "the batch was sent before it was due: the test checks nothing")

        # He leaves: through the router, without letting the batch timer run.
        self.page.evaluate(
            """() => { const a = document.createElement('a'); a.href = '/progress';
                a.id = 'away'; a.textContent = 'x'; document.body.append(a); }"""
        )
        self.page.locator("#away").click()
        self.page.clock.run_for(150)
        self.retry(lambda: self.assertTrue(sent), "the waiting batch was never sent")
        self.assertTrue(sent[0], "an empty batch was sent")
        marked = set(sent[0])
        self.retry(
            lambda: self.assertEqual(
                marked,
                {r["id"] for r in self.api.listings(view="all")["results"] if r["seen_at"]},
            ),
            "the marks reaching the server",
        )
