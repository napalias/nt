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

    def assert_scrolled_to(self, item):
        """A check for `retry`: the page has scrolled and `item` sits near the top, under the
        pinned header. How far the page had to move is not pinned: it depends on what is above
        the item, and the disk notice is there only while Docker's disk is nearly full."""

        def check() -> None:
            self.assertGreater(self.page.evaluate("window.scrollY"), 0, "page did not scroll")
            self.assertLess(item.bounding_box()["y"], 160)

        return check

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
        # ...and is a 40 px target although it reads as a 16 px line.
        self.assertGreaterEqual(link.bounding_box()["height"], 40)
        link.click()
        item = self.page.locator("#attention-capital")
        expect(item.get_by_role("heading", name="Capital.lt")).to_be_visible()
        # The page scrolled down to the item (it sat about 300 px down before; the scroll is
        # animated, so wait for it to arrive).
        self.retry(self.assert_scrolled_to(item), "scrolling to the item")

    def test_a_link_from_another_page_scrolls_to_the_item(self):
        self.open("/scans#attention-capital")
        item = self.page.locator("#attention-capital")
        expect(item).to_be_in_viewport()
        self.retry(self.assert_scrolled_to(item), "scrolling to the item")

    def test_the_steps_reader_copes_with_an_indented_first_line(self):
        self.open("/scans")
        counts = self.page.evaluate(
            """async () => {
                const { parseSteps } = await import('/src/lib/scans/steps.ts');
                const steps = (text) => parseSteps(text).steps.length;
                return [
                    steps('  1. indented first\\n2. second'),
                    steps('   docker compose exec x\\n1. later'),
                    steps(''),
                    steps('1. one\\n   continued\\n2. two'),
                    steps('plain line\\nanother')
                ];
            }"""
        )
        self.assertEqual([2, 2, 0, 2, 2], counts)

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
        # A source that is off is "Išjungta"; one never scanned has its own grey word, because
        # "Tikrinama" is the green word of /sites.
        sources = self.page.get_by_role("region", name="Šaltiniai")
        expect(sources.get_by_text("Sustabdyta")).to_have_count(0)
        expect(sources.get_by_text("Nežinoma")).to_have_count(0)
        expect(sources.get_by_text("Tikrinama", exact=True)).to_have_count(0)
        aruodas = sources.get_by_text("Aruodas.lt", exact=True).locator("..")
        expect(aruodas).to_contain_text("Išjungta")
        realu = sources.get_by_role("listitem").filter(
            has=self.page.get_by_role("link", name="Realu.lt")
        )
        never = realu.get_by_text("Dar nenuskaitytas", exact=True)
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
        # Step 3 names the button that sits under it, in the same words.
        button = item.get_by_role("button", name="Sutvarkyta, nuskaityti")
        expect(button).to_be_visible()
        label = button.inner_text().strip()
        self.assertEqual("Sutvarkyta, nuskaityti", label)
        expect(steps.nth(2)).to_contain_text(f"Tada čia paspauskite „{label}“")
        # The address is a link that opens in a new tab.
        address = steps.nth(0).get_by_role("link")
        expect(address).to_have_text("https://capital.e2e.invalid/paieska")
        expect(address).to_have_attribute("href", "https://capital.e2e.invalid/paieska")
        expect(address).to_have_attribute("target", "_blank")
        # The command is in the code row of step 2, with its copy button, and the whole of it
        # can be read: it wraps instead of being cut off behind a sideways scroll.
        command = steps.nth(1).locator("code")
        expect(command).to_have_count(1)
        expect(command).to_contain_text(
            "retire_listings --source capital --property-type house --not-seen-since"
        )
        expect(command).to_contain_text("--dry-run")
        fits = command.evaluate("e => e.scrollWidth <= e.clientWidth")
        self.assertTrue(fits, "the command scrolls sideways instead of wrapping")
        # "Kopijuoti" copies exactly the command that is shown.
        self._context.grant_permissions(["clipboard-read", "clipboard-write"])
        shown = command.inner_text()
        self.assertEqual(shown, shown.strip(), "the code row has stray spaces around the command")
        steps.nth(1).get_by_role("button", name="Kopijuoti").click()
        expect(self.toast("Komanda nukopijuota")).to_be_visible()
        self.assertEqual(shown, self.page.evaluate("navigator.clipboard.readText()"))
        # The prose has no command inside it: it is not repeated as running text.
        expect(item.get_by_text("retire_listings")).to_have_count(1)
        expect(item.get_by_role("button", name="Sutvarkyta, nuskaityti")).to_be_visible()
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

    def test_scan_now_queues_one_source_once(self):
        # The private app's Celery has no worker (wt.sh), so a queued scan only waits.
        self.open("/scans")
        sources = self.page.get_by_role("region", name="Šaltiniai")
        row = sources.get_by_role("listitem").filter(
            has=self.page.get_by_role("link", name="Skelbiu.lt")
        )
        # Every scheduled source says when its next scan is; a paused one has no button.
        expect(row.get_by_text(re.compile(r"^(šiandien|rytoj) \d\d:\d\d$"))).to_be_visible()
        button = row.get_by_role("button", name="Skenuoti")
        expect(button).to_be_enabled()
        button.click()
        expect(self.toast("Skelbiu.lt: nuskaitymas paleistas.")).to_be_visible()
        expect(row.get_by_text("Eilėje", exact=True)).to_be_visible()
        expect(button).to_be_disabled()
        rows = {r["spider"]: r for r in self.api.get("/scrapes/health")}
        self.assertIsNotNone(rows["skelbiu"]["manual_queued_at"])
        self.assertIsNone(rows["domoplius"]["manual_queued_at"])
        # "Skenuoti visus" queues the rest and leaves the waiting one alone.
        sources.get_by_role("button", name="Skenuoti visus").click()
        expect(self.toast(re.compile(r"Paleista \d+ šaltini"))).to_be_visible()
        rows = {r["spider"]: r for r in self.api.get("/scrapes/health")}
        self.assertTrue(all(r["manual_queued_at"] for r in rows.values() if r["can_run"]))
        self.assertIsNone(rows["aruodas"]["manual_queued_at"])  # paused: never started by hand
