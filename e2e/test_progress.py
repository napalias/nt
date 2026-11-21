"""/progress ("Mano eiga"): the board of properties the owner is working on, the stage control
on a card, the viewing and reminder dates, and the strip of what is coming up. The seed has no
stages, so each test sets what it needs through the API and puts it back afterwards."""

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
