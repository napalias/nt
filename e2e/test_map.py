"""/map: the canvas renders, and its count is the list's count for the same filters."""

import re

from support import E2ETestCase, expect, number_in


class MapPage(E2ETestCase):
    def map_count(self) -> int:
        """The ad count in the map's toolbar (a live region next to the filters)."""
        return number_in(self.page.locator("p[aria-live=polite]").first.inner_text())

    def list_count(self, query: str) -> int:
        self.open(f"/listings{query}")
        expect(self.page.get_by_role("article").first).to_be_visible()
        return number_in(self.page.get_by_role("banner").last.inner_text())

    def open_map(self, query: str = "") -> None:
        self.open(f"/map{query}")
        expect(self.page.get_by_role("heading", name="Žemėlapis", level=1)).to_be_attached()
        expect(self.page.get_by_text("Kraunama…")).to_have_count(0)

    def test_the_canvas_renders_and_the_count_matches_the_list(self):
        self.open_map()
        canvas = self.page.locator("canvas").first
        expect(canvas).to_be_visible()
        box = canvas.bounding_box()
        self.assertGreater(box["width"], 600)
        self.assertGreater(box["height"], 400)
        # A software WebGL context exists and is alive, not the "no WebGL" fallback.
        alive = canvas.evaluate(
            "c => { const g = c.getContext('webgl2') || c.getContext('webgl');"
            " return !!g && !g.isContextLost() && g.drawingBufferWidth > 0; }"
        )
        self.assertTrue(alive, "the map canvas has no live WebGL context")
        expect(self.page.get_by_text("Žemėlapio paleisti nepavyko")).to_have_count(0)
        expect(self.page.get_by_text("Skelbimų nerasta")).to_have_count(0)

        on_map = self.map_count()
        self.assertEqual(10, on_map)
        self.assertEqual(on_map, self.list_count(""))

    def test_the_count_follows_the_same_filters_as_the_list(self):
        # Plots only: map `?type=plot`, list `?types=plot`.
        self.open_map("?type=plot")
        self.assertEqual(3, self.map_count())
        self.assertEqual(3, self.list_count("?types=plot"))
        # Hidden ads shown: map `?hidden=1`, list `?show_hidden=1`.
        self.open_map("?hidden=1")
        self.assertEqual(11, self.map_count())
        self.assertEqual(11, self.list_count("?show_hidden=1"))
        # Hidden and inactive ads shown on the map: the list has no single switch for both, so
        # compare with what the API counts for those filters.
        self.open_map("?hidden=1&inactive=1")
        self.assertEqual(12, self.map_count())
        points = self.api.get("/listings/map?view=all&show_hidden=true&include_inactive=true")[
            "points"
        ]
        self.assertEqual(12, len(points))

    def test_a_filter_chip_on_the_map_changes_the_count_and_the_url(self):
        self.open_map()
        self.assertEqual(10, self.map_count())
        self.page.get_by_role("button", name="Rodyti paslėptus").click()
        expect(self.page).to_have_url(re.compile(r"[?&]hidden=1"))
        expect(self.page.locator("p[aria-live=polite]").first).to_contain_text("11")
        self.page.get_by_role("button", name="Rodyti paslėptus").click()
        expect(self.page.locator("p[aria-live=polite]").first).to_contain_text("10")

    def test_the_type_switch_shows_plots_houses_or_both(self):
        houses = self.list_count("?types=house")
        self.open_map()
        switch = self.page.get_by_role("group", name="Turto tipas")
        switch.get_by_role("link", name="Sklypai").click()
        expect(self.page).to_have_url(re.compile(r"[?&]type=plot"))
        expect(self.page.locator("p[aria-live=polite]").first).to_contain_text("3")
        switch.get_by_role("link", name="Namai").click()
        expect(self.page).to_have_url(re.compile(r"[?&]type=house"))
        expect(self.page.locator("p[aria-live=polite]").first).to_contain_text(str(houses))
        switch.get_by_role("link", name="Visi").click()
        expect(self.page).not_to_have_url(re.compile(r"[?&]type="))
        expect(self.page.locator("p[aria-live=polite]").first).to_contain_text("10")

    def test_a_rejected_property_stays_off_the_map(self):
        listing = self.api.listing_id("Kartenoje")
        self.addCleanup(self.api.mark, listing, stage=None)
        self.api.mark(listing, stage="rejected")

        self.open_map()
        self.assertEqual(9, self.map_count())
        self.assertEqual(9, self.list_count(""))
        # "Rodyti paslėptus" brings back the disliked area's ad, never the rejected one.
        self.open_map("?hidden=1")
        self.assertEqual(10, self.map_count())

    def test_the_legend_tells_a_house_from_a_plot(self):
        self.open_map()
        legend = self.page.locator("#map-legend-list")
        expect(legend).to_be_visible()
        expect(legend.get_by_text("Namas", exact=True)).to_be_visible()
        expect(legend.get_by_text("Sklypas", exact=True)).to_be_visible()

    def test_the_legend_rows_are_told_apart(self):
        self.open_map()
        legend = self.page.locator("#map-legend-list")
        # The home row draws the house of the marker on the map, not another blue dot.
        home = legend.get_by_role("listitem").filter(has_text="Namų taškas")
        expect(home.locator("svg")).to_have_count(1)
        # The shape key and the colour key are two keys: no status row repeats a shape's name.
        expect(legend.get_by_text("Forma", exact=True)).to_be_visible()
        expect(legend.get_by_text("Spalva", exact=True)).to_be_visible()
        expect(legend.get_by_text("Skelbimas", exact=True)).to_have_count(0)
        expect(legend.get_by_text("Be žymos", exact=True)).to_be_visible()
