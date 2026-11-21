"""/duplicates: the pair the matcher could not decide, and the undo window before a verdict
is sent."""

import re

from support import E2ETestCase, expect

# The page holds a verdict for six seconds before it sends it; leaving the page sends it early.
UNDO_WINDOW_S = 6


class Duplicates(E2ETestCase):
    def waiting_pairs(self) -> list[dict]:
        return self.api.get("/classifier/dedup/pairs?decision=unsure")

    def test_the_unsure_pair_shows_both_ads_and_undo_sends_nothing(self):
        before = self.waiting_pairs()
        self.assertEqual(1, len(before))

        self.open("/duplicates")
        expect(
            self.page.get_by_role("heading", name=re.compile(r"^Pora\s+1 iš 1$"))
        ).to_be_visible()
        # Both ads of the pair side by side, each from its own portal.
        first, second = self.page.get_by_role("article").all()[:2]
        titles = {
            first.get_by_role("heading").inner_text(),
            second.get_by_role("heading").inner_text(),
        }
        self.assertEqual({"Namas Kalnalio kaime", "Sodyba Kalnalyje"}, titles)
        expect(self.page.get_by_role("article")).to_have_count(2)
        self.assertIn(
            "Aruodas.lt", self.page.get_by_role("main").or_(self.page.locator("body")).inner_text()
        )
        self.assertIn("Skelbiu.lt", self.page.locator("body").inner_text())
        expect(self.page.get_by_text("Kodėl neaišku.")).to_be_visible()

        # Answer, then take it back inside the window.
        self.page.get_by_role("button", name="Skirtingi objektai").click()
        toast = self.toast("Pažymėta: skirtingi objektai")
        expect(toast).to_be_visible()
        expect(self.page.get_by_text("Nėra porų, laukiančių sprendimo")).to_be_visible()
        toast.get_by_role("button", name="Atšaukti").click()
        expect(self.toast("Sprendimas atšauktas, pora vėl laukia.")).to_be_visible()
        expect(
            self.page.get_by_role("heading", name=re.compile(r"^Pora\s+1 iš 1$"))
        ).to_be_visible()

        # Wait out the window: the cancelled verdict must never be sent.
        self.page.wait_for_timeout((UNDO_WINDOW_S + 1.5) * 1000)
        self.assertEqual([p["id"] for p in before], [p["id"] for p in self.waiting_pairs()])
        self.assertEqual([], self.api.get("/classifier/dedup/pairs?decided_by=manual"))
        expect(
            self.page.get_by_role("heading", name=re.compile(r"^Pora\s+1 iš 1$"))
        ).to_be_visible()

    def test_the_merged_pair_is_listed_as_a_group_with_both_portals(self):
        self.open("/duplicates?view=groups")
        expect(
            self.page.get_by_text("Mūrinis namas Vilniaus g. 12, Kretinga").first
        ).to_be_visible()
        body = self.page.locator("body")
        expect(body).to_contain_text("Aruodas.lt")
        expect(body).to_contain_text("Domoplius.lt")
