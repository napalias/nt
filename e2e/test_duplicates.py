"""/duplicates: the pair the matcher could not decide. A verdict is sent at once; "Atšaukti"
sends the real undo ("unsure"), which puts the pair back in the owner's queue."""

import re

from support import E2ETestCase, expect


class Duplicates(E2ETestCase):
    def waiting_pairs(self) -> list[dict]:
        return self.api.get("/classifier/dedup/pairs?decision=unsure")

    def test_the_unsure_pair_shows_both_ads_and_a_verdict_can_be_undone(self):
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
        # What agrees and what differs are two lines, never one sentence that says both.
        agree = self.page.get_by_text(re.compile(r"^Sutampa: "))
        differ = self.page.get_by_text(re.compile(r"^Skiriasi arba nežinoma: "))
        expect(agree).to_have_count(1)
        expect(differ).to_have_count(1)
        body = self.page.locator("body").inner_text().lower()
        self.assertNotIn("sutampa tik", body)
        # The label carries the verb, so the items do not repeat it ("Sutampa: adresas sutampa").
        self.assertNotRegex(agree.inner_text(), r"^Sutampa: .*\bsutampa\b")
        self.assertNotRegex(differ.inner_text(), r"skiriasi\b.*skiriasi\b|nesutampa")

        # Answer: the verdict is sent at once, not held back.
        self.page.get_by_role("button", name="Skirtingi objektai").click()
        toast = self.toast("Pažymėta: skirtingi objektai")
        expect(toast).to_be_visible()
        expect(self.page.get_by_text("Nėra porų, laukiančių sprendimo")).to_be_visible()
        self.assertEqual([], self.waiting_pairs())
        decided = self.api.get("/classifier/dedup/pairs?decision=different")
        self.assertEqual([before[0]["id"]], [p["id"] for p in decided])
        self.assertEqual("manual", decided[0]["decided_by"])

        # Undo: the pair is undecided again and back in front of the owner.
        toast.get_by_role("button", name="Atšaukti").click()
        expect(self.toast("Sprendimas atšauktas. Pora vėl laukia sprendimo.")).to_be_visible()
        expect(
            self.page.get_by_role("heading", name=re.compile(r"^Pora\s+1 iš 1$"))
        ).to_be_visible()
        waiting = self.waiting_pairs()
        self.assertEqual([before[0]["id"]], [p["id"] for p in waiting])
        self.assertEqual("manual", waiting[0]["decided_by"])
        self.assertEqual("nothing", waiting[0]["signals"]["undo"]["regrouped"])
        self.assertEqual([], self.api.get("/classifier/dedup/pairs?decision=different"))
        # The earlier decisions are kept and shown; the last one is the owner's verdict just undone.
        history = waiting[0]["history"]
        self.assertEqual(
            ("different", "manual"), (history[-1]["decision"], history[-1]["decided_by"])
        )
        expect(self.page.get_by_text("Anksčiau:")).to_be_visible()

    def test_the_merged_pair_is_listed_as_a_group_with_both_portals(self):
        self.open("/duplicates?view=groups")
        expect(
            self.page.get_by_text("Mūrinis namas Vilniaus g. 12, Kretinga").first
        ).to_be_visible()
        body = self.page.locator("body")
        expect(body).to_contain_text("Aruodas.lt")
        expect(body).to_contain_text("Domoplius.lt")

    def test_a_group_can_be_split_and_put_back(self):
        self.open("/duplicates?view=groups")
        clusters = self.api.get("/classifier/clusters")
        self.assertEqual(1, len(clusters))
        ids = sorted(clusters[0]["listing_ids"])

        self.page.get_by_role("button", name="Atskirti").last.click()
        expect(self.toast("Atskirta:")).to_be_visible()
        self.assertEqual([], self.api.get("/classifier/clusters"))

        self.toast("Atskirta:").get_by_role("button", name="Atšaukti").click()
        expect(self.toast("Grąžinta į grupę:")).to_be_visible()
        again = self.api.get("/classifier/clusters")
        self.assertEqual([ids], [sorted(c["listing_ids"]) for c in again])

    def test_the_history_sends_a_decision_back_to_the_queue(self):
        (pair,) = self.waiting_pairs()
        self.api.call(
            "POST",
            "/classifier/dedup/verdict",
            {
                "listing_a": pair["listing_a"]["id"],
                "listing_b": pair["listing_b"]["id"],
                "decision": "different",
            },
        )
        self.assertEqual([], self.waiting_pairs())

        self.open("/duplicates?view=history")
        row = self.page.get_by_role("listitem").filter(has_text="Kalnalio").first
        expect(row).to_contain_text("Nusprendė: Jūs")
        row.get_by_role("button", name="Keisti sprendimą").click()
        expect(self.toast("Pora vėl laukia sprendimo.")).to_be_visible()
        self.assertEqual([pair["id"]], [p["id"] for p in self.waiting_pairs()])
