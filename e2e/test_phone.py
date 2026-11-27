"""One pass at phone width (390 px): the pages the owner uses on a phone must not scroll
sideways."""

import re

from support import PHONE, E2ETestCase, expect


class PhoneWidth(E2ETestCase):
    viewport = PHONE

    def assert_no_sideways_scroll(self, where: str) -> None:
        widths = self.page.evaluate(
            "({doc: document.documentElement.scrollWidth, body: document.body.scrollWidth,"
            " view: window.innerWidth})"
        )
        self.assertEqual(PHONE["width"], widths["view"])
        self.assertLessEqual(
            widths["doc"], widths["view"], f"{where}: the page scrolls sideways {widths}"
        )
        self.assertLessEqual(
            widths["body"], widths["view"], f"{where}: the body scrolls sideways {widths}"
        )

    def test_list_fits_the_screen(self):
        self.open("/listings")
        expect(self.page.get_by_role("article").first).to_be_visible()
        self.assert_no_sideways_scroll("/listings")
        # With the filter panel open too: it holds the widest controls.
        self.page.get_by_role("button", name="Filtrai").click()
        expect(self.page.get_by_label("Raktažodis")).to_be_visible()
        self.assert_no_sideways_scroll("/listings with filters open")

    def test_every_view_tab_can_be_reached_and_is_a_40_px_target(self):
        self.open("/listings")
        expect(self.page.get_by_role("article").first).to_be_visible()
        tabs = self.page.get_by_role("group", name="Skelbimų rodinys").get_by_role("link")
        expect(tabs).to_have_count(6)
        for i in range(6):
            box = tabs.nth(i).bounding_box()
            self.assertGreaterEqual(box["height"], 40, f"tab {i} is too short to touch")
            # Wholly on screen: wrapped onto a second row, not scrolled away.
            self.assertGreaterEqual(box["x"], 0)
            self.assertLessEqual(box["x"] + box["width"], PHONE["width"])
        # Two even rows of three equal tabs: no empty grey area on the right of the second row.
        widths = [round(tabs.nth(i).bounding_box()["width"]) for i in range(6)]
        self.assertLessEqual(max(widths) - min(widths), 1, f"uneven tabs {widths}")
        self.assertEqual(
            2, len({round(tabs.nth(i).bounding_box()["y"]) for i in range(6)}), "not two rows"
        )
        for name in ("Neaktualūs", "Atmesta"):
            expect(tabs.filter(has_text=name)).to_be_visible()

    def test_the_map_toolbar_wraps_instead_of_cutting_a_control(self):
        self.open("/map")
        expect(self.page.locator("canvas").first).to_be_visible()
        for name in ("Rodyti paslėptus", "Rodyti neaktualius"):
            chip = self.page.get_by_role("button", name=name)
            expect(chip).to_be_visible()
            box = chip.bounding_box()
            self.assertGreaterEqual(box["x"], 0)
            self.assertLessEqual(box["x"] + box["width"], PHONE["width"], f"{name} is cut off")

    def test_the_map_opens_on_the_ads_not_on_the_home_point_at_one_zoom(self):
        self.open("/map")
        expect(self.page.locator("canvas").first).to_be_visible()
        # The camera is written to the URL once it has moved: the first view is a fit of the
        # ads and the home point, far wider than the old fixed zoom of 11 on the home point.
        self.page.wait_for_url(re.compile(r"[?&]at="))
        at = self.page.url.split("at=")[1].split("&")[0]
        zoom = float(at.split("%2C")[2] if "%2C" in at else at.split(",")[2])
        self.assertLess(zoom, 11, f"the map opened too close: {at}")

    def test_map_fits_the_screen(self):
        self.open("/map")
        expect(self.page.locator("canvas").first).to_be_visible()
        expect(self.page.get_by_text("Kraunama…")).to_have_count(0)
        self.assert_no_sideways_scroll("/map")

    def test_scans_fits_the_screen(self):
        self.open("/scans")
        expect(self.page.get_by_role("heading", name="Nuskaitymų istorija")).to_be_visible()
        if self.api.get("/attention/?status=open"):  # its long steps are the widest thing here
            expect(self.page.get_by_role("region", name="Reikia dėmesio")).to_be_visible()
        self.assert_no_sideways_scroll("/scans")
