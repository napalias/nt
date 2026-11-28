"""/progress ("Mano eiga"): the board of properties the owner is working on, the stage control
on a card, the viewing and reminder dates, and the strip of what is coming up. The seed has no
stages, so each test sets what it needs through the API and puts it back afterwards."""

import json
import re
import urllib.request
from datetime import date, datetime, timedelta, timezone

from support import BASE, PHONE, E2ETestCase, expect

STRIP = "Artimiausios apžiūros ir priminimai"


def vilnius_ish_today() -> date:
    """Today in Lithuania, near enough (UTC+2): tests built on it assert no relative words."""
    return (datetime.now(timezone.utc) + timedelta(hours=2)).date()


class ProgressPage(E2ETestCase):
    @classmethod
    def setUpClass(cls) -> None:
        # The dev server compiles /progress on its first request, and support.py's warm-up does
        # not list it: on a busy machine that first compile outlasted the 20 s assertion wait.
        urllib.request.urlopen(f"{BASE}/progress", timeout=120).read()

    def stage_cleanup(self, listing: int) -> None:
        """Undo, at the end of a test, the stage and dates a property was given."""
        self.addCleanup(self.api.mark, listing, stage=None, viewing_at=None, remind_at=None)

    def column(self, name: str):
        """A stage column or section (a region named by its header: "Derybos 1")."""
        return self.page.get_by_role("region", name=re.compile(rf"^{name}\b"))

    def stage_select(self, card):
        return card.get_by_label("Eigos etapas")

    def test_empty_state_explains_how_a_property_gets_here(self):
        self.open("/progress")
        expect(self.page.get_by_role("heading", name="Eigoje dar nieko nėra")).to_be_visible()
        expect(self.page.get_by_text("pasirinkite „Eiga“ ir etapą")).to_be_visible()
        expect(self.page.get_by_role("link", name="Eiti į skelbimus")).to_be_visible()

    def test_a_property_with_a_stage_is_in_its_column(self):
        listing = self.api.listing_id("Sodyba prie miško Kartenoje")
        self.stage_cleanup(listing)
        self.api.mark(listing, stage="negotiating", note="Siūlė nuolaidą")
        self.addCleanup(self.api.mark, listing, note="")
        self.open("/progress")
        expect(self.page.get_by_role("heading", name="Mano eiga", level=1)).to_be_visible()
        column = self.column("Derybos")
        expect(column).to_contain_text("1")
        card = column.get_by_role("article").filter(has_text="Sodyba prie miško Kartenoje")
        expect(card).to_have_count(1)
        expect(card).to_contain_text("Siūlė nuolaidą")
        expect(self.stage_select(card)).to_have_value("negotiating")
        # The title goes to the app's own ad page.
        link = card.get_by_role("link", name="Sodyba prie miško Kartenoje")
        expect(link).to_have_attribute("href", f"/listings/{listing}")
        # The other columns are empty.
        expect(self.column("Skambinti")).to_contain_text("Čia dar nieko nėra")

    def test_rejected_column_starts_collapsed_with_its_count(self):
        listing = self.api.listing_id("Sodyba prie miško Kartenoje")
        self.stage_cleanup(listing)
        self.api.mark(listing, stage="rejected")
        self.open("/progress")
        column = self.column("Atmesta")
        header = column.get_by_role("button", name=re.compile(r"^Atmesta\s*1$"))
        expect(header).to_have_attribute("aria-expanded", "false")
        expect(column.get_by_role("article")).to_have_count(0)
        header.click()
        expect(column.get_by_role("article")).to_have_count(1)

    def test_changing_the_stage_on_the_card_moves_it_and_is_stored(self):
        listing = self.api.listing_id("Sodyba prie miško Kartenoje")
        self.stage_cleanup(listing)
        self.api.mark(listing, stage="call")
        self.open("/progress")
        card = self.column("Skambinti").get_by_role("article")
        self.stage_select(card).select_option(label="Apžiūrėta")
        expect(self.toast("Perkelta į „Apžiūrėta“")).to_be_visible()
        expect(self.column("Skambinti").get_by_role("article")).to_have_count(0)
        moved = self.column("Apžiūrėta").get_by_role("article")
        expect(moved).to_have_count(1)
        expect(self.stage_select(moved)).to_have_value("viewed")
        stored = [row["id"] for row in self.api.listings(stage="viewed")["results"]]
        self.assertEqual([listing], stored)

    def test_undo_puts_the_previous_stage_back(self):
        listing = self.api.listing_id("Sodyba prie miško Kartenoje")
        self.stage_cleanup(listing)
        self.api.mark(listing, stage="call")
        self.open("/progress")
        self.stage_select(self.column("Skambinti").get_by_role("article")).select_option(
            label="Derybos"
        )
        expect(self.column("Derybos").get_by_role("article")).to_have_count(1)
        self.page.get_by_role("button", name="Atšaukti").click()
        expect(self.column("Skambinti").get_by_role("article")).to_have_count(1)
        expect(self.column("Derybos").get_by_role("article")).to_have_count(0)
        stored = [row["id"] for row in self.api.listings(stage="call")["results"]]
        self.assertEqual([listing], stored)

    def test_taking_a_property_off_the_board_keeps_it_in_the_list(self):
        listing = self.api.listing_id("Sodyba prie miško Kartenoje")
        self.stage_cleanup(listing)
        self.api.mark(listing, stage="viewed")
        self.open("/progress")
        card = self.column("Apžiūrėta").get_by_role("article")
        self.stage_select(card).select_option(label="Išimti iš eigos")
        expect(self.toast("Skelbimas liko sąraše")).to_be_visible()
        # Last card gone: the empty state takes the page.
        expect(self.page.get_by_role("heading", name="Eigoje dar nieko nėra")).to_be_visible()
        row = next(r for r in self.api.listings()["results"] if r["id"] == listing)
        self.assertEqual("", row["stage"])
        # And undo brings it back.
        self.page.get_by_role("button", name="Atšaukti").click()
        expect(self.column("Apžiūrėta").get_by_role("article")).to_have_count(1)

    def test_a_viewing_date_set_on_the_card_shows_in_the_strip(self):
        listing = self.api.listing_id("Sodyba prie miško Kartenoje")
        other = self.api.listing_id("Sklypas Dupulčių kaime")
        self.stage_cleanup(listing)
        self.stage_cleanup(other)
        self.api.mark(listing, stage="viewing_planned")
        # A reminder three days overdue on another property.
        late = (vilnius_ish_today() - timedelta(days=3)).isoformat()
        self.api.mark(other, stage="call", remind_at=late)
        self.open("/progress")
        strip = self.page.get_by_role("region", name=STRIP)
        expect(strip).not_to_contain_text("Sodyba prie miško")
        expect(strip.get_by_role("link", name=re.compile("Sklypas Dupulčių"))).to_contain_text(
            "Vėluoja"
        )

        card = self.column("Suplanuota apžiūra").get_by_role("article")
        card.get_by_role("button", name="Pridėti datas").click()
        day = vilnius_ish_today() + timedelta(days=2)
        card.get_by_label("Apžiūra", exact=True).fill(f"{day.isoformat()}T10:30")
        expect(self.toast("Apžiūra:")).to_be_visible()
        expect(card).to_contain_text("10:30")
        row = strip.get_by_role("link", name=re.compile("Sodyba prie miško"))
        expect(row).to_contain_text("10:30")
        expect(row).to_contain_text("Apžiūra")
        # Stored as Lithuanian time: the API answers an instant that reads 10:30 there.
        stored = next(r for r in self.api.listings()["results"] if r["id"] == listing)
        self.assertIsNotNone(stored["viewing_at"])
        instant = datetime.fromisoformat(stored["viewing_at"].replace("Z", "+00:00"))
        self.assertIn(
            instant.astimezone(timezone(timedelta(hours=2))).strftime("%H:%M"), ("10:30", "09:30")
        )

        # Clearing it takes the viewing out of the strip.
        card.get_by_role("button", name="Išvalyti apžiūros laiką").click()
        expect(strip.get_by_role("link", name=re.compile("Sodyba prie miško"))).to_have_count(0)
        stored = next(r for r in self.api.listings()["results"] if r["id"] == listing)
        self.assertIsNone(stored["viewing_at"])

    def test_a_strip_link_opens_its_collapsed_column_and_finds_the_card(self):
        listing = self.api.listing_id("Sodyba prie miško Kartenoje")
        self.stage_cleanup(listing)
        # A reminder on a rejected property is not nagged about; a viewing still is.
        when = (datetime.now(timezone.utc) + timedelta(days=2)).isoformat()
        self.api.mark(listing, stage="rejected", viewing_at=when, remind_at="2020-01-01")
        self.open("/progress")
        strip = self.page.get_by_role("region", name=STRIP)
        expect(strip.get_by_role("link")).to_have_count(1)
        strip.get_by_role("link").click()
        expect(self.column("Atmesta").get_by_role("article")).to_have_count(1)

    def test_nothing_scrolls_sideways_on_a_phone(self):
        self.page.set_viewport_size(PHONE)
        first = self.api.listing_id("Sodyba prie miško Kartenoje")
        second = self.api.listing_id("Mūrinis namas Vilniaus g. 12")
        for listing in (first, second):
            self.stage_cleanup(listing)
        self.api.mark(first, stage="call")
        when = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
        self.api.mark(second, stage="viewing_planned", viewing_at=when)
        self.open("/progress")
        expect(self.column("Skambinti").get_by_role("article")).to_have_count(1)
        self.column("Suplanuota apžiūra").get_by_role("button", name="Keisti datas").click()
        expect(self.page.get_by_label("Priminti")).to_be_visible()
        overflow = self.page.evaluate(
            "document.documentElement.scrollWidth - document.documentElement.clientWidth"
        )
        self.assertLessEqual(overflow, 0, "the page scrolls sideways at 390 px")
        # Sections collapse and open on a phone.
        header = self.column("Skambinti").get_by_role("button", name=re.compile(r"^Skambinti"))
        header.click()
        expect(self.column("Skambinti").get_by_role("article")).to_have_count(0)


FARM = "Sodyba prie miško Kartenoje"
BOOKED = "2026-12-20T14:30:00"  # the viewing every test below starts from, Lithuanian time
BOOKED_INPUT = "2026-12-20T14:30"


class _ViewingDateEditing:
    """Editing the viewing and reminder dates with the keyboard, part by part. The native
    inputs fire `input` and `change` for every part that is edited, and an emptied part makes
    the whole value empty: the fields must save once per finished edit and never take a half
    entered value for "clear" (only "Išvalyti" clears). Run on both pages that show them."""

    def prepare(self, listing: int) -> None:  # open the page where the two fields are shown
        raise NotImplementedError

    def setUp(self) -> None:
        super().setUp()
        self.listing = self.api.listing_id(FARM)
        self.addCleanup(self.api.mark, self.listing, stage=None, viewing_at=None, remind_at=None)
        self.api.mark(self.listing, stage="call", viewing_at=BOOKED, remind_at="2026-12-18")
        self.writes: list[dict] = []
        mark_url = f"/me/listings/{self.listing}/mark"

        def on_request(request) -> None:
            if request.method == "PUT" and request.url.endswith(mark_url):
                self.writes.append(json.loads(request.post_data or "{}"))

        self.page.on("request", on_request)
        self.prepare(self.listing)
        self.viewing = self.page.get_by_label("Apžiūra", exact=True)
        self.remind = self.page.get_by_label("Priminti", exact=True)
        expect(self.viewing).to_have_value(BOOKED_INPUT)
        expect(self.remind).to_have_value("2026-12-18")

    def stored(self) -> dict:
        row = next(r for r in self.api.listings()["results"] if r["id"] == self.listing)
        return {"viewing_at": row["viewing_at"], "remind_at": row["remind_at"]}

    def test_emptying_one_part_of_the_date_does_not_clear_the_viewing(self):
        before = self.stored()
        self.assertIsNotNone(before["viewing_at"])
        self.viewing.focus()
        self.page.keyboard.press("Backspace")  # empties the part under the cursor
        self.page.wait_for_timeout(1500)  # longer than any wait the page may keep before saving
        self.viewing.blur()
        self.page.wait_for_timeout(500)
        self.assertEqual([], self.writes, "a half-entered date was sent to the server")
        self.assertEqual(before, self.stored())
        # And the field shows what is saved again, not an emptied date.
        expect(self.viewing).to_have_value(BOOKED_INPUT)

    def test_emptying_one_part_of_the_reminder_does_not_clear_it(self):
        before = self.stored()
        self.remind.focus()
        self.page.keyboard.press("Backspace")
        self.page.wait_for_timeout(1500)
        self.remind.blur()
        self.page.wait_for_timeout(500)
        self.assertEqual([], self.writes)
        self.assertEqual(before, self.stored())
        expect(self.remind).to_have_value("2026-12-18")

    def test_stepping_the_viewing_with_the_arrow_keys_saves_once(self):
        before = self.stored()
        self.viewing.focus()
        for _ in range(3):  # three edits of one part, each a valid date on its own
            self.page.keyboard.press("ArrowUp")
        expect(self.toast("Apžiūra:")).to_be_visible()
        self.page.wait_for_timeout(1500)
        self.assertEqual(1, len(self.writes), f"one save per finished edit, got {self.writes}")
        self.assertIsNotNone(self.writes[0]["viewing_at"])
        self.assertNotEqual(before["viewing_at"], self.stored()["viewing_at"])
        self.assertEqual(before["remind_at"], self.stored()["remind_at"])

    def test_leaving_the_field_saves_at_once(self):
        before = self.stored()
        self.remind.focus()
        self.page.keyboard.press("ArrowUp")
        self.page.keyboard.press("ArrowUp")
        self.remind.blur()
        expect(self.toast("Priminimas:")).to_be_visible()
        self.page.wait_for_timeout(1500)
        self.assertEqual(1, len(self.writes), f"one save per finished edit, got {self.writes}")
        self.assertNotEqual(before["remind_at"], self.stored()["remind_at"])
        self.assertEqual(before["viewing_at"], self.stored()["viewing_at"])

    def test_a_visit_to_the_field_without_a_change_sends_nothing(self):
        self.viewing.focus()
        self.viewing.blur()
        self.remind.focus()
        self.remind.blur()
        self.page.wait_for_timeout(1500)
        self.assertEqual([], self.writes)

    def test_the_clear_link_still_clears_and_undo_brings_it_back(self):
        before = self.stored()
        self.page.get_by_role("button", name="Išvalyti apžiūros laiką").click()
        expect(self.toast("Apžiūros laikas išvalytas")).to_be_visible()
        expect(self.viewing).to_have_value("")
        self.assertIsNone(self.stored()["viewing_at"])
        self.page.get_by_role("button", name="Atšaukti").click()
        expect(self.viewing).to_have_value(BOOKED_INPUT)
        self.assertEqual(before, self.stored())

    def test_a_failed_save_puts_the_saved_value_back_and_says_so(self):
        before = self.stored()
        self.expect_api_error(500, f"/api/me/listings/{self.listing}/mark")
        self.page.route(
            f"**/api/me/listings/{self.listing}/mark",
            lambda route: route.fulfill(status=500, json={"detail": "boom"}),
        )
        self.viewing.focus()
        self.page.keyboard.press("ArrowUp")
        self.viewing.blur()
        expect(self.toast("Nepavyko išsaugoti")).to_be_visible()
        expect(self.viewing).to_have_value(BOOKED_INPUT)
        self.assertEqual(before, self.stored())


class _ViewingDateTiming:
    """What makes a save happen, measured: Playwright's clock holds the page's 800 ms timer
    still, so a request that arrives was caused by the key or the blur, not by the timer; and a
    request that arrives only after the clock runs was caused by the timer."""

    def freeze_the_page_clock(self) -> None:
        self.page.clock.install()
        self.page.clock.pause_at(datetime.now(timezone.utc) + timedelta(seconds=5))

    def wait_for_writes(self, count: int) -> None:
        self.retry(lambda: self.assertEqual(count, len(self.writes)), f"{count} write(s)", 15)

    def test_leaving_the_field_saves_at_once_without_the_timer(self):
        self.freeze_the_page_clock()
        self.viewing.focus()
        self.page.keyboard.press("ArrowUp")
        self.page.wait_for_timeout(300)
        self.assertEqual([], self.writes, "saved before the field was left")
        self.viewing.blur()
        self.wait_for_writes(1)
        self.assertIsNotNone(self.writes[0]["viewing_at"])

    def test_enter_saves_at_once_without_the_timer(self):
        self.freeze_the_page_clock()
        self.remind.focus()
        self.page.keyboard.press("ArrowUp")
        self.page.wait_for_timeout(300)
        self.assertEqual([], self.writes)
        self.page.keyboard.press("Enter")
        self.wait_for_writes(1)
        self.assertIsNotNone(self.writes[0]["remind_at"])
        # Leaving the field after Enter asks for nothing more.
        self.remind.blur()
        self.page.wait_for_timeout(500)
        self.assertEqual(1, len(self.writes))

    def test_the_timer_saves_a_field_nobody_leaves(self):
        self.freeze_the_page_clock()
        self.viewing.focus()
        self.page.keyboard.press("ArrowUp")
        self.page.wait_for_timeout(300)
        self.assertEqual([], self.writes)
        self.page.clock.run_for(900)
        self.wait_for_writes(1)

    def test_going_away_with_an_edit_waiting_saves_it(self):
        self.freeze_the_page_clock()
        before = self.stored()
        # An edit that is waiting on its timer, with the field never focused (so nothing can blur
        # it): the input event is sent by script. Removing a focused input makes Chromium fire a
        # blur, which would save the edit by itself and hide whether the page's own teardown does.
        self.viewing.evaluate(
            """el => { el.value = el.value.slice(0, 14) + (el.value.endsWith(':45') ? '15' : '45');
                el.dispatchEvent(new Event('input', { bubbles: true })); }"""
        )
        self.page.wait_for_timeout(300)
        self.assertEqual([], self.writes)
        self.page.evaluate(
            """() => { const a = document.createElement('a'); a.href = '/triage';
                a.id = 'go-away'; a.textContent = 'x'; document.body.append(a); }"""
        )
        # The held clock stops the router's own short waits: let them run (150 ms is under the
        # 800 ms settle timer, so the timer cannot be what saves it).
        self.page.evaluate("() => document.querySelector('#go-away').click()")
        self.page.clock.run_for(150)
        expect(self.page).to_have_url(re.compile(r"/triage$"))
        self.wait_for_writes(1)
        self.retry(
            lambda: self.assertNotEqual(before["viewing_at"], self.stored()["viewing_at"]),
            "the edit reaching the server",
        )


class _ViewingDateSaves:
    """Saves of one field go one after another, and an answer never overwrites typing."""

    def hold_writes(self) -> list:
        """Answer no save until the test lets it go; returns the held requests."""
        held: list = []

        def handler(route) -> None:
            if route.request.method == "PUT":
                held.append(route)
            else:
                route.fallback()

        self.page.route(f"**/api/me/listings/{self.listing}/mark", handler)
        return held

    def test_an_edit_and_a_clear_are_never_in_flight_together(self):
        held = self.hold_writes()
        self.viewing.focus()
        self.page.keyboard.press("ArrowUp")
        self.page.keyboard.press("Enter")  # save of the edit starts
        self.retry(lambda: self.assertEqual(1, len(held)), "the first save reaching the page")
        # Clearing while that save is still unanswered: the second request waits its turn.
        self.page.get_by_role("button", name="Išvalyti apžiūros laiką").click()
        self.page.wait_for_timeout(700)
        self.assertEqual(1, len(self.writes), "a second save was sent before the first answered")
        held[0].continue_()
        self.retry(lambda: self.assertEqual(2, len(held)), "the clear following the edit")
        self.assertIsNone(self.writes[1]["viewing_at"])
        held[1].continue_()
        expect(self.viewing).to_have_value("")
        self.retry(lambda: self.assertIsNone(self.stored()["viewing_at"]), "the clear applied")

    def test_enter_then_leaving_sends_one_request_not_two(self):
        held = self.hold_writes()
        self.viewing.focus()
        self.page.keyboard.press("ArrowUp")
        self.page.keyboard.press("Enter")
        self.viewing.blur()
        self.page.wait_for_timeout(700)
        self.assertEqual(1, len(self.writes), f"the same value was sent twice: {self.writes}")
        held[0].continue_()
        expect(self.toast("Apžiūra:")).to_be_visible()
        self.assertEqual(1, len(self.writes))

    def test_an_answer_does_not_overwrite_what_is_being_typed(self):
        held = self.hold_writes()
        self.viewing.focus()
        self.page.keyboard.press("ArrowUp")
        self.page.keyboard.press("Enter")
        self.retry(lambda: self.assertEqual(1, len(held)), "the first save reaching the page")
        self.page.keyboard.press("ArrowUp")  # a further edit while the first is unanswered
        typed = self.viewing.input_value()
        self.assertNotEqual(self.writes[0]["viewing_at"], typed)
        held[0].continue_()
        expect(self.toast("Apžiūra:")).to_be_visible()
        # The first answer arrived; the field still shows the newer edit.
        self.assertEqual(typed, self.viewing.input_value())
        self.viewing.blur()
        self.retry(lambda: self.assertEqual(2, len(held)), "the second edit being sent")
        held[1].continue_()
        self.retry(
            lambda: self.assertTrue(self.stored()["viewing_at"].startswith(typed[:4])),
            "the second edit stored",
        )
        expect(self.viewing).to_have_value(typed)

    def test_an_older_answer_does_not_repaint_the_field_while_a_newer_value_waits(self):
        held = self.hold_writes()
        self.viewing.focus()
        self.page.keyboard.press("ArrowUp")
        self.page.keyboard.press("Enter")  # value A: its save starts and is held
        self.retry(lambda: self.assertEqual(1, len(held)), "the first save reaching the page")
        self.page.keyboard.press("ArrowUp")
        self.page.keyboard.press("Enter")  # value B: waits behind A
        newer = self.viewing.input_value()
        self.assertNotEqual(self.writes[0]["viewing_at"], newer)
        self.viewing.blur()  # he has left the field: nothing protects it but the waiting save
        self.assertEqual(newer, self.viewing.input_value())
        held[0].continue_()  # A is answered; B is on its way
        expect(self.toast("Apžiūra:")).to_be_visible()
        self.retry(lambda: self.assertEqual(2, len(held)), "the newer value being sent")
        # While B is unanswered the field shows B, not the saved A the answer brought back.
        self.assertEqual(newer, self.viewing.input_value())
        held[1].continue_()
        self.retry(
            lambda: self.assertTrue(self.stored()["viewing_at"].startswith(newer[:4])),
            "the newer value stored",
        )
        expect(self.viewing).to_have_value(newer)

    def focus_year_part(self) -> None:
        """Put the cursor in the year part of the viewing field (the parts come in the browser's
        own order, so look for the part that changes the year)."""
        self.viewing.focus()
        for _ in range(5):
            before = self.viewing.input_value()
            self.page.keyboard.press("ArrowUp")
            moved = self.viewing.input_value()[:4] != before[:4]
            self.page.keyboard.press("ArrowDown")
            if moved:
                self.page.wait_for_timeout(200)
                self.writes.clear()  # the probe went up and down again: nothing to save
                return
            self.page.keyboard.press("ArrowRight")
        self.fail("no year part found")

    def test_a_date_typed_part_by_part_is_sent_once_when_it_is_whole(self):
        self.focus_year_part()
        # Digit by digit, each pause longer than the page waits before it saves: the years on
        # the way (0002, 0020, 0203) are not dates anyone means, so none of them is sent.
        self.page.keyboard.type("2031", delay=1000)
        self.retry(lambda: self.assertEqual(1, len(self.writes)), "the finished year saved")
        self.assertTrue(self.writes[0]["viewing_at"].startswith("2031-"), self.writes)
        self.page.wait_for_timeout(1500)
        self.assertEqual(1, len(self.writes), f"a half-typed year was sent: {self.writes}")

    def test_a_five_digit_year_is_never_sent(self):
        self.focus_year_part()
        self.page.keyboard.type("20311", delay=30)
        if not re.match(r"^\d{5}-", self.viewing.input_value()):
            self.skipTest("this Chrome takes no fifth digit in the year part")
        self.viewing.blur()
        self.page.wait_for_timeout(1200)
        self.assertEqual([], self.writes, f"a five-digit year was sent: {self.writes}")
        expect(self.viewing).to_have_value(BOOKED_INPUT)


class ViewingDatesOnTheAdPage(
    _ViewingDateEditing, _ViewingDateTiming, _ViewingDateSaves, E2ETestCase
):
    def prepare(self, listing: int) -> None:
        self.open(f"/listings/{listing}")
        expect(self.page.get_by_role("heading", level=1)).to_contain_text(FARM)

    def follow(self, href: str) -> None:
        """Click a link the router follows, so the page component is reused (not reloaded)."""
        self.page.evaluate(
            """href => { document.querySelectorAll('#follow-me').forEach(e => e.remove());
                const a = document.createElement('a'); a.href = href; a.id = 'follow-me';
                a.textContent = 'x'; document.body.append(a); }""",
            href,
        )
        self.page.locator("#follow-me").click()

    def test_a_save_answered_after_another_ad_opened_is_not_painted_on_it(self):
        other = self.api.listing_id("Sklypas Dupulčių kaime")
        self.addCleanup(self.api.mark, other, stage=None, viewing_at=None, remind_at=None)
        held = self.hold_writes()
        self.viewing.focus()
        self.page.keyboard.press("ArrowUp")
        self.viewing.blur()  # the save for the farm starts, and waits
        self.retry(lambda: self.assertEqual(1, len(held)), "the save reaching the page")
        self.follow(f"/listings/{other}")  # the same page component shows the other ad
        expect(self.page.get_by_role("heading", level=1)).to_contain_text("Dupulčių")
        expect(self.page.get_by_label("Apžiūra", exact=True)).to_have_value("")
        held[0].continue_()  # now the farm's save is answered
        expect(self.toast("Apžiūra:")).to_be_visible()
        self.page.wait_for_timeout(300)
        # The other ad shows none of the farm's dates or stage.
        expect(self.page.get_by_label("Apžiūra", exact=True)).to_have_value("")
        expect(self.page.get_by_label("Priminti", exact=True)).to_have_value("")
        expect(self.page.get_by_label("Eigos etapas")).to_have_value("")

    def test_undo_after_another_ad_opened_goes_to_the_ad_that_was_saved(self):
        other = self.api.listing_id("Sklypas Dupulčių kaime")
        self.addCleanup(self.api.mark, other, stage=None, viewing_at=None, remind_at=None)
        before = self.stored()
        self.viewing.focus()
        self.page.keyboard.press("ArrowUp")
        self.viewing.blur()
        expect(self.toast("Apžiūra:")).to_be_visible()
        self.assertNotEqual(before["viewing_at"], self.stored()["viewing_at"])
        self.follow(f"/listings/{other}")
        expect(self.page.get_by_role("heading", level=1)).to_contain_text("Dupulčių")
        self.page.get_by_role("button", name="Atšaukti").click()
        expect(self.toast("Grąžinta, kaip buvo")).to_be_visible()
        # The undo reached the farm, and nothing was written on the other ad.
        self.assertEqual(before, self.stored())
        rows = {r["id"]: r for r in self.api.listings()["results"]}
        self.assertIsNone(rows[other]["viewing_at"])
        expect(self.page.get_by_label("Apžiūra", exact=True)).to_have_value("")


class ViewingDatesOnTheBoard(
    _ViewingDateEditing, _ViewingDateTiming, _ViewingDateSaves, E2ETestCase
):
    def prepare(self, listing: int) -> None:
        self.open("/progress")
        card = self.page.get_by_role("article").filter(has_text=FARM)
        card.get_by_role("button", name="Keisti datas").click()
