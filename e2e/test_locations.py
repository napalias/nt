"""/locations: a disliked area added by clicking the map, switched off and brought back. The row
actions use the words of /filters and /keywords: "Redaguoti", "Išjungti", "Įjungti"."""

import re
import time

from support import E2ETestCase, expect


class Locations(E2ETestCase):
    def test_add_an_area_by_clicking_the_map_switch_it_off_and_bring_it_back(self):
        self.snapshot_locations()
        name = f"E2E zona {int(time.time())}"  # areas are never deleted: a fresh name per run
        # Other tests undo their areas, and an area switched off stays (nothing is deleted):
        # count what is there now and expect changes relative to it.
        active = sum(1 for r in self.disliked_at_start if r["is_active"])
        off = len(self.disliked_at_start) - active
        self.assertEqual(1, active)

        def lists(active_now: int, off_now: int) -> None:
            expect(
                self.page.get_by_role("region", name="Aktyvios vietos").get_by_role("listitem")
            ).to_have_count(active_now)
            if off_now:
                expect(
                    self.page.get_by_role("heading", name=re.compile(rf"^Išjungtos\s*{off_now}$"))
                ).to_be_visible()
            else:
                expect(
                    self.page.get_by_role("heading", name=re.compile(r"^Išjungtos"))
                ).to_have_count(0)

        self.open("/locations")
        lists(active, off)
        # The old words are gone from the page.
        for old in ("Keisti", "Atšaukti", "Grąžinti"):
            expect(self.page.get_by_role("button", name=old, exact=True)).to_have_count(0)
        expect(
            self.page.get_by_role("button", name="Rodyti žemėlapyje: Salantų pramonės zona")
        ).to_be_visible()
        seeded = self.page.get_by_role("listitem").filter(
            has=self.page.get_by_role("button", name="Rodyti žemėlapyje: Salantų pramonės zona")
        )
        expect(seeded.get_by_role("button", name="Redaguoti")).to_be_visible()
        expect(seeded.get_by_role("button", name="Išjungti")).to_be_visible()

        self.page.get_by_role("button", name="Pridėti vietą").first.click()
        expect(self.page.get_by_role("heading", name="Nauja vieta")).to_be_visible()
        map_canvas = self.page.get_by_role("region", name="Žemėlapis").locator("canvas")
        expect(map_canvas).to_be_visible()

        # The map's click handler goes in once its style has loaded: click until it answers.
        def click_map() -> None:
            box = map_canvas.bounding_box()
            self.page.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
            expect(self.page.get_by_text(re.compile(r"^Taškas: \d"))).to_be_visible(timeout=1500)

        self.retry(click_map, "picking a point on the map")
        self.page.get_by_label("Pavadinimas").fill(name)
        self.page.get_by_role("button", name="Išsaugoti vietą").click()
        expect(self.toast(f"Pridėta: {name}, spindulys 3 km")).to_be_visible()
        lists(active + 1, off)

        row = self.page.get_by_role("listitem").filter(
            has=self.page.get_by_role("button", name=f"Rodyti žemėlapyje: {name}")
        )
        # Off: the area leaves the active list and waits under "Išjungtos", not deleted.
        row.get_by_role("button", name="Išjungti").click()
        expect(self.toast(f"Išjungta: {name}")).to_be_visible()
        lists(active, off + 1)
        added = [r for r in self.api.disliked() if r["label"] == name]
        self.assertEqual([False], [r["is_active"] for r in added])
        expect(row.get_by_role("button", name="Įjungti")).to_be_visible()

        # Back on.
        row.get_by_role("button", name="Įjungti").click()
        expect(self.toast(re.compile(rf"Įjungta: {re.escape(name)} vėl slepia"))).to_be_visible()
        lists(active + 1, off)
        self.assertEqual(
            [True], [r["is_active"] for r in self.api.disliked() if r["label"] == name]
        )

    def test_the_undo_in_the_toast_is_atsaukti_like_everywhere_else(self):
        self.snapshot_locations()
        self.open("/locations")
        seeded = self.page.get_by_role("listitem").filter(
            has=self.page.get_by_role("button", name="Rodyti žemėlapyje: Salantų pramonės zona")
        )
        seeded.get_by_role("button", name="Išjungti").click()
        toast = self.toast("Išjungta: Salantų pramonės zona")
        expect(toast).to_be_visible()
        toast.get_by_role("button", name="Atšaukti").click()
        expect(
            self.page.get_by_role("region", name="Aktyvios vietos").get_by_role("listitem")
        ).to_have_count(1)
        self.assertEqual(1, sum(1 for r in self.api.disliked() if r["is_active"]))


class AddressSearch(E2ETestCase):
    """The geocoder being down is not "nothing found": the page says which it is."""

    def route_geocode(self, status: int, body) -> None:
        self.page.route("**/api/geocode*", lambda route: route.fulfill(status=status, json=body))

    def open_the_form(self) -> None:
        self.open("/locations")
        self.page.get_by_role("button", name="Pridėti vietą").first.click()

    def search(self, text: str) -> None:
        self.page.get_by_role("searchbox", name="Ieškoti adreso").fill(text)
        self.page.get_by_role("button", name="Ieškoti", exact=True).click()

    def test_a_geocoder_that_does_not_answer_is_told_apart_from_nothing_found(self):
        self.open_the_form()
        self.expect_api_error(503, "/api/geocode")
        self.route_geocode(503, {"detail": "Adresų paieška dabar neveikia: geokoderis neatsako."})
        self.search("Vilniaus g. 12, Kretinga")
        alert = self.page.get_by_role("alert").filter(has_text="Paieška nepavyko")
        expect(alert).to_contain_text("adresų paieška dabar neveikia")
        expect(alert).to_contain_text("spustelėti žemėlapyje")
        # Not the sentence for an empty answer, and no English from the old client.
        expect(self.page.get_by_text("Nieko nerasta")).to_have_count(0)
        expect(self.page.get_by_text("API error")).to_have_count(0)

    def test_an_empty_answer_still_says_nothing_found(self):
        self.open_the_form()
        self.route_geocode(200, [])
        self.search("zzzzqqqq")
        expect(self.page.get_by_text("Nieko nerasta. Pabandykite tikslesnį adresą")).to_be_visible()
        expect(self.page.get_by_text("Paieška nepavyko")).to_have_count(0)

    def test_too_many_searches_is_said_in_lithuanian(self):
        self.open_the_form()
        self.expect_api_error(429, "/api/geocode")
        self.route_geocode(429, {"detail": "Rate limit exceeded. Try again later."})
        self.search("Kretinga")
        alert = self.page.get_by_role("alert").filter(has_text="Paieška nepavyko")
        expect(alert).to_contain_text("per daug paieškų")
        expect(self.page.get_by_text("Rate limit")).to_have_count(0)
