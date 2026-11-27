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

    def test_a_source_with_an_open_item_does_not_read_as_healthy(self):
        # (Named to run before the test that dismisses the seeded item.)
        if not self.open_items():
            self.fail("no open needs-attention item: run `bash scripts/wt.sh e2e seed`")
        self.open("/scans")
        sources = self.page.get_by_role("region", name="Šaltiniai")
        row = sources.get_by_role("listitem").filter(
            has=self.page.get_by_role("link", name="Capital.lt")
        )
        # Its last run says "ok", but the item says the scan is doubted: a warning, not "Veikia".
        expect(row.get_by_text("Reikia dėmesio", exact=True)).to_be_visible()
        expect(row.get_by_text("Veikia", exact=True)).to_have_count(0)
        badge = row.get_by_text("Reikia dėmesio", exact=True)
        self.assertIn("text-status-warning", badge.get_attribute("class") or "")
        # A source without an item keeps its own state.
        domoplius = sources.get_by_role("listitem").filter(
            has=self.page.get_by_role("link", name="Domoplius.lt")
        )
        expect(domoplius.get_by_text("Veikia", exact=True)).to_be_visible()
        # The count leads to the item.
        link = row.get_by_role("link", name="1 laukia")
        expect(link).to_have_attribute("href", "#attention-capital")
        link.click()
        item = self.page.locator("#attention-capital")
        expect(item).to_be_in_viewport()
        expect(item.get_by_role("heading", name="Capital.lt")).to_be_visible()

    def test_a_link_from_another_page_scrolls_to_the_item(self):
        self.open("/scans#attention-capital")
        expect(self.page.locator("#attention-capital")).to_be_in_viewport()

    def test_the_history_columns_and_source_states_use_one_word_each(self):
        self.open("/scans")
        history = self.page.get_by_role("region", name="Nuskaitymų istorija")
        expect(history.get_by_text("Atnaujinta", exact=True).first).to_be_visible()
        expect(history.get_by_text("Nepriimta", exact=True).first).to_be_visible()
        expect(history.get_by_text("Atnaujinti", exact=True)).to_have_count(0)
        expect(history.get_by_text("Atmesti", exact=True)).to_have_count(0)
        # Count of new ads: blue (the "new" colour), never the green of a successful scan.
        new_counts = history.locator("span.text-status-new")
        self.assertGreater(new_counts.count(), 0)
        green_counts = history.locator("span.text-status-success").filter(
            has_text=re.compile(r"^\s*(Nauji)?\s*\d+\s*$")
        )
        self.assertEqual(0, green_counts.count())  # ("Sėkminga" badges are green, as they should)
        # A source that is off is "Išjungta", a source never scanned is "Tikrinama" (grey).
        sources = self.page.get_by_role("region", name="Šaltiniai")
        expect(sources.get_by_text("Sustabdyta")).to_have_count(0)
        expect(sources.get_by_text("Nežinoma")).to_have_count(0)
        aruodas = sources.get_by_text("Aruodas.lt", exact=True).locator("..")
        expect(aruodas).to_contain_text("Išjungta")
        realu = sources.get_by_role("listitem").filter(
            has=self.page.get_by_role("link", name="Realu.lt")
        )
        never = realu.get_by_text("Tikrinama", exact=True)
        expect(never).to_be_visible()
        self.assertNotIn("success", never.get_attribute("class") or "")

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
        # then the button to press. The indented lines under step 2 stay part of step 2.
        steps = item.get_by_test_id("steps").get_by_role("listitem")
        expect(steps).to_have_count(3)
        expect(steps.nth(0)).to_contain_text("Atsidarykite")
        expect(steps.nth(1)).to_contain_text("Jei nuskaitymas veikia")
        expect(steps.nth(1)).to_contain_text("Jei sąraše tik seni skelbimai")
        expect(steps.nth(2)).to_contain_text("Tada čia paspauskite „Sutvarkyta, tęsti skenavimą“")
        # The address is a link that opens in a new tab.
        address = steps.nth(0).get_by_role("link")
        expect(address).to_have_text("https://capital.e2e.invalid/paieska")
        expect(address).to_have_attribute("href", "https://capital.e2e.invalid/paieska")
        expect(address).to_have_attribute("target", "_blank")
        # The command is in the code row of step 2, with its copy button, on one line.
        command = steps.nth(1).locator("code")
        expect(command).to_have_count(1)
        expect(command).to_contain_text(
            "retire_listings --source capital --property-type house --not-seen-since"
        )
        expect(command).to_contain_text("--dry-run")
        self.assertEqual(
            "nowrap", command.evaluate("e => getComputedStyle(e).whiteSpace"), "the command wraps"
        )
        expect(steps.nth(1).get_by_role("button", name="Kopijuoti")).to_be_visible()
        # The prose has no command inside it: it is not repeated as running text.
        expect(item.get_by_text("retire_listings")).to_have_count(1)
        expect(item.get_by_role("button", name="Sutvarkyta, nuskaityti iš naujo")).to_be_visible()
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
