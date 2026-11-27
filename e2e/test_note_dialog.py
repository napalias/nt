"""The note dialog opens ready to type, and every dialog puts focus somewhere safe.

`test_triage.test_keys_do_nothing_while_the_note_is_typed` clicks into the field first
(Playwright focuses a locator before it types), so it could not see that the dialog opened with
focus on its close button: a Space closed it and the letters after it ran triage decisions. The
tests here type the way the owner does: open the note, then type at once, with no click."""

import re

from support import E2ETestCase, expect


class NoteDialog(E2ETestCase):
    def unseen_queue(self) -> int:
        """Make every seeded ad unseen (the triage queue), put the owner's marks back after."""
        rows = self.api.listings(view="all")["results"]
        before = {
            row["id"]: (row["seen_at"] is not None, row["is_favourite"], row["stage"], row["note"])
            for row in rows
        }

        def restore() -> None:
            for listing, (seen, favourite, stage, note) in before.items():
                self.api.mark(
                    listing, seen=seen, is_favourite=favourite, stage=stage or None, note=note
                )

        self.addCleanup(restore)
        for row in rows:
            self.api.mark(row["id"], seen=False)
        return self.api.listings(view="new")["count"]

    def note_dialog(self):
        return self.page.get_by_role("dialog", name="Pastaba")

    def test_triage_note_opened_with_its_key_takes_the_typing_at_once(self):
        total = self.unseen_queue()
        self.open("/triage")
        expect(self.page.get_by_label("Eilė").filter(has_text=f"1 iš {total}")).to_be_visible()
        title = self.page.locator("article").get_by_role("heading").first.inner_text()
        listing = self.api.listing_id(title)
        disliked_before = len(self.api.disliked())

        self.page.keyboard.press("n")
        dialog = self.note_dialog()
        expect(dialog).to_be_visible()
        # No click into the field: "per brangu, vėliau" has a space, and the letters v, n, s, f,
        # x and z are all triage keys.
        text = "per brangu, vėliau fxsz vn"
        self.page.keyboard.type(text)
        expect(dialog).to_be_visible()
        expect(dialog.get_by_label("Jūsų pastaba")).to_have_value(text)
        # Nothing was decided and no place was disliked by those letters.
        expect(self.page.get_by_label("Eilė").filter(has_text=f"1 iš {total}")).to_be_visible()
        self.assertEqual(disliked_before, len(self.api.disliked()))

        dialog.get_by_role("button", name="Išsaugoti").click()
        expect(self.toast("Pastaba išsaugota")).to_be_visible()
        self.assertEqual(text, self.api.get(f"/listings/{listing}")["note"])

    def test_the_field_has_focus_when_the_note_opens_and_the_opener_gets_it_back(self):
        self.open("/listings")
        card = self.card("Sodyba prie miško Kartenoje")
        opener = card.get_by_role("button", name="Pastaba", exact=True)
        opener.focus()
        opener.press("Enter")
        field = self.note_dialog().get_by_label("Jūsų pastaba")
        expect(field).to_be_focused()
        self.page.keyboard.type("a b")
        expect(self.note_dialog()).to_be_visible()
        expect(field).to_have_value("a b")
        self.page.keyboard.press("Escape")
        expect(self.note_dialog()).to_have_count(0)
        expect(opener).to_be_focused()

    def test_a_saved_note_opens_with_the_cursor_after_it(self):
        listing = self.api.listing_id("Sodyba prie miško Kartenoje")
        self.addCleanup(self.api.mark, listing, note="")
        self.api.mark(listing, note="pirma eilutė")
        self.open(f"/listings/{listing}")
        self.page.get_by_role("button", name="Keisti", exact=True).click()
        field = self.note_dialog().get_by_label("Jūsų pastaba")
        expect(field).to_be_focused()
        self.page.keyboard.type(" antra")
        expect(field).to_have_value("pirma eilutė antra")

    def test_a_confirmation_does_not_focus_its_confirm_button(self):
        self.open("/ui")
        opener = self.page.get_by_role("button", name="Patvirtinimas", exact=True)
        opener.click()
        dialog = self.page.get_by_role("dialog", name="Paslėpti šią vietą?")
        expect(dialog).to_be_visible()
        confirm = dialog.get_by_role("button", name="Paslėpti", exact=True)
        expect(confirm).not_to_be_focused()
        # A stray Enter or Space lands on something that only closes the dialog.
        self.page.keyboard.press("Enter")
        expect(dialog).to_have_count(0)
        expect(self.page.get_by_text("Vieta paslėpta")).to_have_count(0)
        expect(opener).to_be_focused()
        opener.click()
        expect(dialog).to_be_visible()
        self.page.keyboard.press("Space")
        expect(dialog).to_have_count(0)
        expect(self.page.get_by_text("Vieta paslėpta")).to_have_count(0)

    def test_a_form_dialog_on_the_ui_page_focuses_its_field(self):
        self.open("/ui")
        self.page.get_by_role("button", name=re.compile(r"^Dialogas \(pastaba\)")).click()
        dialog = self.page.get_by_role("dialog", name="Pastaba skelbimui")
        expect(dialog.get_by_label("Pastaba")).to_be_focused()
