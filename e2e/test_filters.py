"""/filters: a saved filter, and the link from it to the list. The link once sent
`?saved_search=<id>` while the list page reads `?saved=<id>`, so it opened an unfiltered list;
the test asserts on the parameter the list page reads and on the result count."""

import re
import time

from support import E2ETestCase, expect, number_in


class SavedFilters(E2ETestCase):
    def test_create_a_filter_then_open_the_list_it_describes(self):
        self.open("/filters")
        expect(self.page.get_by_text("Dar nėra išsaugotų filtrų")).to_be_visible()
        self.page.get_by_role("link", name="Naujas filtras").click()
        expect(self.page).to_have_url(re.compile(r"/filters\?new$"))

        name = "E2E sklypai"
        self.page.get_by_label("Pavadinimas").fill(name)
        self.page.get_by_role("group", name="Turto tipai").get_by_role(
            "button", name="Sklypas", exact=True
        ).click()
        self.page.get_by_role("button", name="Išsaugoti filtrą").click()

        expect(self.toast("Filtras išsaugotas")).to_be_visible()
        expect(self.page).to_have_url(re.compile(r"/filters$"))
        row = self.page.get_by_role("listitem").filter(
            has=self.page.get_by_role("heading", name=name)
        )
        expect(row).to_have_count(1)
        saved = [f for f in self.api.get("/searches") if f["name"] == name]
        self.assertEqual(1, len(saved))
        filter_id = saved[0]["id"]
        self.addCleanup(self.api.call, "PATCH", f"/searches/{filter_id}", {"is_active": False})

        # The filter says how many ads it matches: the three plots.
        expect(row).to_contain_text("3 skelbimai dabar")
        expect(row).to_contain_text("Sklypai")

        # The link carries the id in the parameter the list page reads.
        link = row.get_by_role("link", name="Atidaryti sąrašą")
        self.assertEqual(f"/listings?saved={filter_id}", link.get_attribute("href"))
        link.click()
        expect(self.page).to_have_url(re.compile(rf"/listings\?saved={filter_id}$"))
        self.assertNotIn("saved_search", self.page.url)

        # And the list really is filtered: three plots out of the ten properties.
        expect(self.page.get_by_role("article")).to_have_count(3)
        for title in self.page.get_by_role("article").get_by_role("heading").all_inner_texts():
            self.assertIn("klyp", title)
        group = self.page.get_by_role("group", name="Skelbimų rodinys")
        expect(group.get_by_role("link", name=re.compile(r"^Visi\s*3$"))).to_be_visible()
        self.assertEqual(3, number_in(self.page.get_by_role("banner").last.inner_text()))
        expect(self.page.get_by_label("Išsaugotas filtras")).to_have_value(str(filter_id))
        # The same count the API gives for that filter: the page and the server agree.
        self.assertEqual(3, self.api.get(f"/listings/?saved_search={filter_id}")["count"])

    def test_the_instant_alert_switch_is_stored_survives_a_reload_and_goes_off_again(self):
        name = f"E2E pranešimas {int(time.time())}"  # filters are never deleted: a fresh name
        made = self.api.call("POST", "/searches", {"name": name})
        self.addCleanup(self.api.call, "PATCH", f"/searches/{made['id']}", {"is_active": False})
        self.assertFalse(made["instant_alert"])

        def switch():
            return self.page.get_by_role("switch", name="Pranešti iškart")

        def save() -> None:
            self.page.get_by_role("button", name="Išsaugoti pakeitimus").click()
            expect(self.toast("Filtras atnaujintas")).to_be_visible()
            expect(self.page).to_have_url(re.compile(r"/filters$"))

        def stored() -> bool:
            return next(f for f in self.api.get("/searches") if f["id"] == made["id"])[
                "instant_alert"
            ]

        row = self.page.get_by_role("listitem").filter(
            has=self.page.get_by_role("heading", name=name)
        )

        # On.
        self.open(f"/filters?edit={made['id']}")
        expect(switch()).not_to_be_checked()
        switch().click()
        expect(switch()).to_be_checked()
        save()
        self.assertTrue(stored())
        expect(row.get_by_text("Pranešimas iškart", exact=True)).to_be_visible()

        # A reload: still on, on the list and in the form.
        self.page.reload(wait_until="networkidle")
        expect(row.get_by_text("Pranešimas iškart", exact=True)).to_be_visible()
        self.open(f"/filters?edit={made['id']}")
        expect(switch()).to_be_checked()

        # Off again.
        switch().click()
        expect(switch()).not_to_be_checked()
        save()
        self.assertFalse(stored())
        expect(row).to_have_count(1)
        expect(row.get_by_text("Pranešimas iškart", exact=True)).to_have_count(0)
        self.open(f"/filters?edit={made['id']}")
        expect(switch()).not_to_be_checked()

    def test_the_place_search_of_a_filter_tells_a_dead_geocoder_from_no_match(self):
        self.open("/filters?new")
        self.expect_api_error(503, "/api/geocode")
        self.page.route(
            "**/api/geocode*",
            lambda route: route.fulfill(
                status=503, json={"detail": "Adresų paieška dabar neveikia: geokoderis neatsako."}
            ),
        )
        self.page.get_by_placeholder("Pvz. Kretinga, Vilniaus g.").fill("Vilniaus g. 12")
        self.page.get_by_role("button", name="Ieškoti", exact=True).click()
        alert = self.page.get_by_role("alert").filter(has_text="Nepavyko ieškoti vietos")
        expect(alert).to_contain_text("adresų paieška dabar neveikia")
        expect(self.page.get_by_text("Tokios vietos nerasta")).to_have_count(0)
        # An empty answer is the other sentence.
        self.page.unroute("**/api/geocode*")
        self.page.route("**/api/geocode*", lambda route: route.fulfill(status=200, json=[]))
        self.page.get_by_role("button", name="Ieškoti", exact=True).click()
        expect(self.page.get_by_text("Tokios vietos nerasta")).to_be_visible()
