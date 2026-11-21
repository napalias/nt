"""One pass at phone width (390 px): the pages the owner uses on a phone must not scroll
sideways."""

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
