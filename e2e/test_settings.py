"""/settings: the default radius, and the digest card."""

import re

from support import E2ETestCase, expect


class Settings(E2ETestCase):
    def test_change_the_default_radius_and_save(self):
        self.addCleanup(self.api.call, "PATCH", "/me/settings", {"default_dislike_radius_m": 3000})
        self.open("/settings")
        radius = self.page.get_by_role("spinbutton", name="Spindulys")
        expect(radius).to_have_value("3")
        save = self.page.get_by_role("button", name="Išsaugoti", exact=True)
        expect(save).to_be_disabled()  # nothing changed yet

        radius.fill("5")
        expect(self.page.get_by_text("Yra neišsaugotų pakeitimų.")).to_be_visible()
        save.click()
        expect(self.toast(re.compile(r"Išsaugota: numatytasis spindulys 5 km"))).to_be_visible()
        expect(self.page.get_by_text("Yra neišsaugotų pakeitimų.")).to_have_count(0)
        expect(save).to_be_disabled()
        self.assertEqual(5000, self.api.get("/me/settings")["default_dislike_radius_m"])
        # The home point is untouched.
        self.assertEqual("Kretinga, centras", self.api.get("/me/settings")["home"]["label"])

        # It sticks across a reload, and "Nemėgstamos vietos" now offers 5 km by default.
        self.open("/settings")
        expect(self.page.get_by_role("spinbutton", name="Spindulys")).to_have_value("5")

    def test_a_disabled_number_field_looks_disabled(self):
        self.open("/settings")
        distance = self.page.get_by_role("spinbutton", name="Atstumas")
        radius = self.page.get_by_role("spinbutton", name="Spindulys")
        expect(radius).to_be_enabled()
        if distance.is_enabled():
            self.skipTest("the distance limit is on in the private database")
        expect(distance).to_be_disabled()
        # The wrapper of the field (the box you see) is grey, with muted text and the
        # not-allowed cursor; the enabled field next to it is white.
        style = "e => { const s = getComputedStyle(e.parentElement); " + (
            "return [s.backgroundColor, s.color, s.cursor]; }"
        )
        off_bg, off_color, off_cursor = distance.evaluate(style)
        on_bg, on_color, _ = radius.evaluate(style)
        self.assertEqual("rgb(255, 255, 255)", on_bg)
        self.assertNotEqual(on_bg, off_bg)
        self.assertNotEqual(on_color, off_color)
        self.assertEqual("not-allowed", off_cursor)

    def test_the_digest_card_names_the_missing_channel_variables(self):
        if self.api.get("/digest/status")["channels"]:
            self.skipTest("a notification channel is set in the private backend's environment")
        self.open("/settings")
        card = self.page.get_by_role("region", name="Dienos suvestinė")
        expect(card).to_be_visible()
        expect(card.get_by_text("Nenustatyti", exact=True)).to_be_visible()
        expect(card).to_contain_text("Nėra nustatyto kanalo.")
        for variable in (
            "NOTIFY_EMAIL",
            "TELEGRAM_BOT_TOKEN",
            "TELEGRAM_CHAT_ID",
            "DIGEST_CHANNELS",
        ):
            expect(card.get_by_text(variable, exact=True)).to_be_visible()
        # Nothing was sent by looking at it.
        self.assertEqual([], self.api.get("/digest/status")["recent"])

    def test_the_cards_that_act_at_once_say_so_and_the_form_does_not(self):
        # "Riboti atstumą" waits for Išsaugoti; the digest buttons and the Wi-Fi switch act on the
        # spot. The two cards that act at once carry one quiet line that says it.
        # (The digest card has no setting to change, its values come from .env: its line names
        # its two buttons instead.)
        line = "Šie nustatymai įsigalioja iš karto."
        digest_line = "„Peržiūrėti“ ir „Siųsti dabar“ veikia iš karto."
        self.open("/settings")
        digest = self.page.get_by_role("region", name="Dienos suvestinė")
        expect(digest.get_by_text(digest_line, exact=True)).to_have_count(1)
        expect(digest.get_by_text(line)).to_have_count(0)
        wifi = self.page.get_by_role("region", name="Telefonas ir kiti įrenginiai")
        expect(wifi.get_by_text(line, exact=True)).to_have_count(1)
        for name in ("Spindulys", "Namų taškas", "Didžiausias atstumas nuo namų"):
            section = self.page.get_by_role("region", name=name)
            expect(section.get_by_text(line)).to_have_count(0)
            expect(section.get_by_text(digest_line)).to_have_count(0)
        expect(self.page.get_by_text(line)).to_have_count(1)
        # The pinned bar and its button stay as they were.
        expect(self.page.get_by_role("button", name="Išsaugoti", exact=True)).to_be_visible()
