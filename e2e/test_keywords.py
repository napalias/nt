"""/keywords: a rule with a live preview, then switched off."""

import re
import time

from support import E2ETestCase, expect


class KeywordRules(E2ETestCase):
    def test_create_a_rule_see_the_preview_and_switch_it_off(self):
        # Labels are unique in the database, and rules are never deleted: a fresh one per run.
        label = f"Šulinys e2e {int(time.time())}"
        self.open("/keywords")
        # The seeded rule is there, with its weight and how many ads it matches.
        seeded = self.page.get_by_role("listitem").filter(
            has=self.page.get_by_role("heading", name="Miškas šalia")
        )
        expect(seeded).to_contain_text("+2")
        expect(seeded).to_contain_text("2 skelbimai dabar")

        self.page.get_by_role("button", name="Nauja taisyklė").click()
        self.page.get_by_label("Pavadinimas").fill(label)
        stems = self.page.get_by_label("Žodžių kamienai")
        stems.fill("šulin")
        stems.press("Enter")
        expect(self.page.get_by_role("button", name="Pašalinti „šulin“")).to_be_visible()
        # The preview counts the active ads the stem matches before anything is saved: the two
        # Vilniaus g. 12 ads (one property, two listings) and the Dupulčiai plot.
        expect(self.page.get_by_text(re.compile(r"Atitinka\s+3\s+skelbimus"))).to_be_visible()
        expect(self.page.get_by_text("Sklypas Dupulčių kaime")).to_be_visible()

        self.page.get_by_role("button", name="Išsaugoti taisyklę").click()
        expect(self.toast("Taisyklė išsaugota")).to_be_visible()
        row = self.page.get_by_role("listitem").filter(
            has=self.page.get_by_role("heading", name=label)
        )
        expect(row).to_have_count(1)
        expect(row).to_contain_text("+1")
        # Stems are stored without diacritics, so the word is listed as "sulin".
        expect(row.get_by_role("list", name="Kamienai").get_by_role("listitem")).to_have_text(
            ["sulin"]
        )
        expect(row).to_contain_text(re.compile(r"3\s+skelbimai dabar"))

        # Switch it off: it moves under "Išjungtos" and offers to switch back on.
        row.get_by_role("button", name="Išjungti").click()
        expect(self.toast(f"Taisyklė „{label}“ išjungta")).to_be_visible()
        expect(self.page.get_by_role("heading", name="Išjungtos")).to_be_visible()
        off = self.page.get_by_role("listitem").filter(
            has=self.page.get_by_role("heading", name=label)
        )
        expect(off.get_by_role("button", name="Įjungti")).to_be_visible()
        expect(off).not_to_contain_text("skelbimai dabar")
        rules = {
            r["label"]: r["is_active"] for r in self.api.get("/keywords/?include_inactive=true")
        }
        self.assertFalse(rules[label])
        self.assertTrue(rules["Miškas šalia"])
