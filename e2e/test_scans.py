"""/scans: the needs-attention queue, and the header count that follows it."""

import re

from support import E2ETestCase, expect


class Scans(E2ETestCase):
    def open_items(self) -> list[dict]:
        return self.api.get("/attention/?status=open")

    def indicator(self):
        """The header's needs-attention link: "Reikia dėmesio: 1"."""
        return self.page.get_by_role("banner").get_by_role(
            "link", name=re.compile(r"^Reikia dėmesio: \d+$")
        )

    def test_the_item_shows_with_its_steps_and_dismiss_asks_first(self):
        if not self.open_items():
            self.fail(
                "no open needs-attention item: an earlier run dismissed it. "
                "Run `bash scripts/wt.sh e2e seed`"
            )
        self.open("/scans")
        section = self.page.get_by_role("region", name=re.compile(r"^Reikia dėmesio"))
        expect(section).to_contain_text("1")
        item = (
            section.get_by_role("listitem")
            .filter(has=self.page.get_by_role("heading", name="Capital.lt"))
            .first
        )
        expect(item).to_contain_text("Nuskaitymas nerado daugumos skelbimų")
        expect(item).to_contain_text("nerado 9 iš 12 aktyvių skelbimų")
        # The steps: open the page, the command for the stale ads (source and type filled in),
        # then the button to press. (A text with indented command lines is shown as plain
        # lines, not as a numbered list: only an all-numbered text becomes an <ol>.)
        expect(
            item.get_by_text(re.compile(r"^1\. Atsidarykite https://capital\.e2e\.invalid/paieska"))
        ).to_be_visible()
        expect(
            item.get_by_text(
                "retire_listings --source capital --property-type house --not-seen-since"
            )
        ).to_have_count(1)
        expect(
            item.get_by_text(re.compile(r"^3\. Tada čia paspauskite „Sutvarkyta, tęsti skenavimą“"))
        ).to_be_visible()
        expect(item.get_by_role("button", name="Sutvarkyta, tęsti skenavimą")).to_be_visible()
        # The header says the same number.
        expect(self.indicator()).to_have_accessible_name("Reikia dėmesio: 1")

        # Dismiss asks first; "Atšaukti" in the dialog leaves everything as it was.
        item.get_by_role("button", name="Atmesti").click()
        dialog = self.page.get_by_role("dialog", name="Atmesti šį įspėjimą?")
        expect(dialog).to_be_visible()
        expect(dialog).to_contain_text("Nuskaitymas nebus paleistas.")
        dialog.get_by_role("button", name="Atšaukti").click()
        expect(dialog).to_have_count(0)
        self.assertEqual(1, len(self.open_items()))
        expect(item).to_be_visible()

        # Confirm: the item closes, nothing is queued, the header count follows.
        item.get_by_role("button", name="Atmesti").click()
        self.page.get_by_role("dialog", name="Atmesti šį įspėjimą?").get_by_role(
            "button", name="Atmesti"
        ).click()
        expect(self.toast("Capital.lt: atmesta. Nuskaitymas nepaleistas.")).to_be_visible()
        expect(section).to_have_count(0)
        expect(self.indicator()).to_have_count(0)
        self.assertEqual([], self.open_items())
        closed = self.api.get("/attention/?status=dismissed")
        self.assertEqual(["capital"], [c["spider"] for c in closed])
        self.assertIsNone(closed[0]["resume_requested_at"])  # dismiss never queues a scan

        # And it is listed under what was closed.
        self.open("/scans")
        expect(self.indicator()).to_have_count(0)
        expect(
            self.page.get_by_role("heading", name=re.compile("Sutvarkyta ir atmesta"))
        ).to_be_visible()

    def test_sources_and_history_are_listed(self):
        self.open("/scans")
        expect(self.page.get_by_role("heading", name="Nuskaitymų istorija")).to_be_visible()
        body = self.page.locator("body")
        for source in ("Aruodas.lt", "Domoplius.lt", "Skelbiu.lt"):
            expect(body).to_contain_text(source)
