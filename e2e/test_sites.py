"""/sites ("Svetainės"): the owner's site list and the box to paste links into.

The private app reads the checkout's own backend/sites.yml, so these tests never let a paste
reach the backend: the add call is answered in the browser, and the file stays as it is."""

import json

from support import E2ETestCase, expect


class Sites(E2ETestCase):
    def test_the_list_shows_every_site_with_its_state(self):
        self.open("/sites")
        expect(self.page.get_by_role("heading", name="Svetainės", level=1)).to_be_visible()
        row = self.page.get_by_role("listitem").filter(has_text="Domoplius.lt")
        expect(row.get_by_text("Tikrinama")).to_be_visible()
        aruodas = self.page.get_by_role("listitem").filter(has_text="Aruodas.lt")
        expect(aruodas.get_by_text("Išjungta")).to_be_visible()
        facebook = self.page.get_by_role("listitem").filter(has_text="NT Kretinga (Facebook grupė)")
        expect(facebook.get_by_text("Netikrinama")).to_be_visible()

    def test_pasted_links_report_what_was_added_and_what_was_already_there(self):
        sent: list[dict] = []

        def answer(route):
            sent.append(json.loads(route.request.post_data or "{}"))
            route.fulfill(
                status=200,
                content_type="application/json",
                body=json.dumps(
                    {
                        "found": 2,
                        "added": [{"name": "naujas.lt", "url": "https://naujas.lt"}],
                        "duplicates": [
                            {"url": "https://www.aruodas.lt/x", "existing": "Aruodas.lt"}
                        ],
                    }
                ),
            )

        self.page.route("**/api/sites/links", answer)
        self.open("/sites")
        button = self.page.get_by_role("button", name="Pridėti į sąrašą")
        expect(button).to_be_disabled()
        self.page.get_by_label("Įklijuokite nuorodas").fill("naujas.lt\nhttps://www.aruodas.lt/x")
        button.click()
        expect(self.page.get_by_role("status")).to_have_text(
            "Pridėta 1 svetainė, 1 jau buvo sąraše."
        )
        expect(self.page.get_by_text("jau sąraše kaip „Aruodas.lt“")).to_be_visible()
        self.assertEqual([{"text": "naujas.lt\nhttps://www.aruodas.lt/x"}], sent)
        expect(self.page.get_by_label("Įklijuokite nuorodas")).to_have_value("")
