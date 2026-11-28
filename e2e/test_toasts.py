"""The toasts (an undo toast above all): they wait while the pointer or the focus is on them, the
undo is one key away from anywhere on the page, and on a phone they never cover a pinned bottom
bar. `/ui` shows each state; the clock tests hold the page's timers still (Playwright's clock) so
"it waited" is measured, not guessed."""

from datetime import datetime, timedelta, timezone

from support import PHONE, E2ETestCase, expect

UNDO_BUTTON = "Toast su atšaukimu"


class ToastTiming(E2ETestCase):
    def setUp(self) -> None:
        super().setUp()
        self.open("/ui")
        self.page.clock.install()
        self.page.clock.pause_at(datetime.now(timezone.utc) + timedelta(seconds=5))

    def show_undo_toast(self):
        self.page.get_by_role("button", name=UNDO_BUTTON).click()
        toast = self.toast("Vieta paslėpta")
        expect(toast).to_be_visible()
        return toast

    def test_a_toast_with_an_action_outlasts_the_old_eight_seconds(self):
        toast = self.show_undo_toast()
        self.page.clock.run_for(9000)
        expect(toast).to_be_visible()
        self.page.clock.run_for(2000)
        expect(toast).to_have_count(0)

    def test_it_waits_while_the_pointer_is_on_it(self):
        toast = self.show_undo_toast()
        toast.hover()
        self.page.clock.run_for(30_000)
        expect(toast).to_be_visible()
        # Leaving lets the time it had left run on (10 s, none was spent).
        self.page.mouse.move(5, 400)
        self.page.clock.run_for(2000)
        expect(toast).to_be_visible()
        self.page.clock.run_for(9000)
        expect(toast).to_have_count(0)

    def test_it_waits_while_the_focus_is_on_it(self):
        toast = self.show_undo_toast()
        toast.get_by_role("button", name="Atšaukti").focus()
        self.page.clock.run_for(30_000)
        expect(toast).to_be_visible()
        self.page.evaluate("() => document.activeElement.blur()")
        self.page.clock.run_for(11000)
        expect(toast).to_have_count(0)

    def test_the_time_already_spent_is_not_given_back(self):
        toast = self.show_undo_toast()
        self.page.clock.run_for(8000)
        toast.hover()
        self.page.clock.run_for(30_000)
        self.page.mouse.move(5, 400)
        # 2 s were left, but a toast is never cut shorter than its grace of 3 s.
        self.page.clock.run_for(2500)
        expect(toast).to_be_visible()
        self.page.clock.run_for(1000)
        expect(toast).to_have_count(0)


class ToastKeyboard(E2ETestCase):
    def test_alt_z_reaches_the_undo_from_anywhere_and_enter_does_it(self):
        self.open("/ui")
        opener = self.page.get_by_role("button", name=UNDO_BUTTON)
        opener.click()
        toast = self.toast("Vieta paslėpta")
        expect(toast).to_be_visible()
        # Focus goes somewhere else on the page: no tabbing through the whole page.
        self.page.get_by_role("button", name="Toast: pavyko").focus()
        self.page.keyboard.press("Alt+KeyZ")
        undo = toast.get_by_role("button", name="Atšaukti")
        expect(undo).to_be_focused()
        self.page.keyboard.press("Enter")
        expect(self.toast("Atšaukta")).to_be_visible()
        # Focus went back to where it was before the key.
        expect(self.page.get_by_role("button", name="Toast: pavyko")).to_be_focused()

    def test_escape_on_a_toast_closes_it_and_gives_the_focus_back(self):
        self.open("/ui")
        self.page.get_by_role("button", name=UNDO_BUTTON).click()
        toast = self.toast("Vieta paslėpta")
        expect(toast).to_be_visible()
        before = self.page.get_by_role("button", name="Toast: klaida")
        before.focus()
        self.page.keyboard.press("Alt+KeyZ")
        expect(toast.get_by_role("button", name="Atšaukti")).to_be_focused()
        self.page.keyboard.press("Escape")
        expect(toast).to_have_count(0)
        expect(before).to_be_focused()

    def test_alt_z_leaves_a_text_field_alone(self):
        self.open("/ui")
        self.page.get_by_role("button", name=UNDO_BUTTON).click()
        toast = self.toast("Vieta paslėpta")
        expect(toast).to_be_visible()
        field = self.page.get_by_role("textbox").first
        field.focus()
        self.page.keyboard.press("Alt+KeyZ")
        # Option+Z while typing is his: focus stays in the field and the undo is not reached.
        expect(field).to_be_focused()
        expect(toast.get_by_role("button", name="Atšaukti")).not_to_be_focused()

    def test_alt_z_does_nothing_when_no_toast_offers_an_action(self):
        self.open("/ui")
        self.page.get_by_role("button", name="Toast: pavyko").click()
        expect(self.toast("Išsaugota")).to_be_visible()
        field = self.page.get_by_role("button", name="Toast: klaida")
        field.focus()
        self.page.keyboard.press("Alt+KeyZ")
        expect(field).to_be_focused()


class ToastsOnAPhone(E2ETestCase):
    viewport = PHONE

    def bottom_bars(self) -> list[dict]:
        """The boxes of every bar pinned to the bottom edge (not the toasts)."""
        return self.page.evaluate(
            """() => [...document.querySelectorAll('*')]
                .filter(el => {
                    const s = getComputedStyle(el);
                    const r = el.getBoundingClientRect();
                    return s.position === 'sticky' && s.bottom === '0px' && r.height > 0
                        && Math.abs(r.bottom - innerHeight) < 2;
                })
                .map(el => { const r = el.getBoundingClientRect();
                    return {top: r.top, bottom: r.bottom, text: el.innerText.slice(0, 40)}; })"""
        )

    def assert_clear_of_the_bar(self, toast) -> None:
        expect(toast).to_be_visible()
        box = toast.bounding_box()
        bars = self.bottom_bars()
        self.assertTrue(bars, "no pinned bottom bar on the page: the test checks nothing")
        for bar in bars:
            self.assertLessEqual(
                box["y"] + box["height"],
                bar["top"] + 0.5,
                f"the toast {box} covers the bar {bar}",
            )

    def test_on_the_design_page_the_toast_sits_above_the_pinned_bar(self):
        self.open("/ui")
        self.page.get_by_role("button", name=UNDO_BUTTON).click()
        self.assert_clear_of_the_bar(self.toast("Vieta paslėpta"))

    def test_on_the_list_the_toast_does_not_cover_the_compare_tray(self):
        self.open("/listings")
        cards = self.page.get_by_role("article")
        expect(cards.first).to_be_visible()
        # Two ads chosen for comparison: the tray with its "Palyginti" is pinned at the bottom.
        cards.nth(0).get_by_role("button", name="Lyginti").click()
        cards.nth(1).get_by_role("button", name="Lyginti").click()
        expect(self.page.get_by_role("link", name="Palyginti")).to_be_visible()
        third = cards.nth(2)
        href = third.get_by_role("link", name="Plačiau").get_attribute("href")
        self.addCleanup(self.api.mark, int(href.rsplit("/", 1)[-1]), hidden=False)
        third.get_by_role("button", name="Slėpti", exact=True).click()
        self.assert_clear_of_the_bar(self.toast("Paslėpta"))

    def test_in_triage_the_toast_does_not_cover_the_decision_keys(self):
        rows = self.api.listings(view="all")["results"]
        before = {row["id"]: row["seen_at"] is not None for row in rows}
        self.addCleanup(lambda: [self.api.mark(i, seen=seen) for i, seen in before.items()])
        for listing in before:
            self.api.mark(listing, seen=False)
        self.snapshot_locations()
        self.open("/triage")
        expect(self.page.get_by_label("Eilė")).to_be_visible()
        self.page.get_by_role("button", name="Nepatinka ši vieta").click()
        self.assert_clear_of_the_bar(self.toast("Vieta paslėpta"))
