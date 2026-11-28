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


class MapCameraInTheUrl(E2ETestCase):
    """The camera is written to `?at=` with replaceState, which SvelteKit's `page.url` never
    sees. A chip or a segment must build its link from the address as it is now, and the delayed
    write must not outlive the page."""

    AT = re.compile(r"[?&]at=([^&]+)")

    def open_map(self) -> None:
        self.open("/map")
        expect(self.page.get_by_role("heading", name="Žemėlapis", level=1)).to_be_attached()
        expect(self.page.get_by_text("Kraunama…")).to_have_count(0)

    def at(self) -> str | None:
        found = self.AT.search(self.page.url)
        return found.group(1) if found else None

    def move_the_camera(self) -> str:
        """Zoom the map with the wheel and return the `at` the URL ends up with."""
        self.open_map()
        self.retry(lambda: self.assertIsNotNone(self.at()), "the first camera write")
        first = self.at()
        canvas = self.page.locator("canvas").first.bounding_box()
        self.page.mouse.move(canvas["x"] + canvas["width"] / 2, canvas["y"] + canvas["height"] / 2)
        self.page.mouse.wheel(0, -400)
        self.retry(lambda: self.assertNotEqual(first, self.at()), "the camera write after a zoom")
        # The zoom settles when the camera stops: the last write is the final one. Read until two
        # reads, a camera write apart (300 ms), agree.
        last = [self.at()]

        def settled() -> None:
            self.page.wait_for_timeout(400)
            now = self.at()
            previous, last[0] = last[0], now
            self.assertEqual(previous, now, "the camera is still moving")

        self.retry(settled, "the zoom settling", 30)
        return last[0]

    def test_a_chip_keeps_the_camera_it_was_clicked_at(self):
        camera = self.move_the_camera()
        self.page.get_by_role("button", name="Rodyti paslėptus").click()
        expect(self.page).to_have_url(re.compile(r"[?&]hidden=1"))
        self.assertEqual(camera, self.at(), "the chip wrote back an older camera position")

    def test_a_segment_keeps_the_camera_it_was_clicked_at(self):
        camera = self.move_the_camera()
        types = self.page.get_by_role("group", name="Turto tipas")
        types.get_by_role("link", name="Sklypai", exact=True).click()
        expect(self.page).to_have_url(re.compile(r"[?&]type=plot"))
        self.assertEqual(camera, self.at(), "the segment wrote back an older camera position")

    def test_a_camera_write_still_waiting_is_dropped_when_he_leaves(self):
        from datetime import datetime, timedelta, timezone

        self.open("/listings")
        expect(self.page.get_by_role("article").first).to_be_visible()
        self.page.clock.install()  # time flows as usual until it is paused below
        self.page.evaluate(
            """() => { const a = document.createElement('a'); a.href = '/map';
                a.id = 'to-map'; a.textContent = 'x'; document.body.append(a); }"""
        )
        self.page.locator("#to-map").click()
        expect(self.page.get_by_text("Kraunama…")).to_have_count(0)
        self.retry(lambda: self.assertIsNotNone(self.at()), "the first camera write")
        first = self.at()
        canvas = self.page.locator("canvas").first.bounding_box()
        self.page.mouse.move(canvas["x"] + canvas["width"] / 2, canvas["y"] + canvas["height"] / 2)
        # Keep track of the page's 300 ms timers that are armed and neither fired nor cleared (the
        # camera write is one), so the test knows when a write is waiting.
        self.page.evaluate(
            """() => { window.__live = new Set();
                const set = window.setTimeout, clear = window.clearTimeout;
                window.setTimeout = (fn, ms, ...rest) => {
                    if (ms !== 300) return set(fn, ms, ...rest);
                    const id = set(() => { window.__live.delete(id); fn(...rest); }, ms);
                    window.__live.add(id);
                    return id;
                };
                window.clearTimeout = (id) => { window.__live.delete(id); return clear(id); }; }"""
        )
        # Freeze the page's clock, turn the wheel, and let time pass in small steps until the
        # camera has moved and its write is waiting: it is due 300 ms after the last move.
        self.page.clock.pause_at(datetime.now(timezone.utc) + timedelta(milliseconds=10))
        self.page.mouse.wheel(0, -400)

        def write_is_waiting() -> None:
            self.page.clock.run_for(20)
            waiting = self.page.evaluate("() => window.__live.size")
            self.assertGreater(waiting, 0, "no camera write is waiting yet")

        self.retry(write_is_waiting, "a camera write waiting", 30)
        # He leaves now, with the write still waiting (a few frames for the router) ...
        self.page.evaluate(
            """() => { const a = document.createElement('a'); a.href = '/progress';
                a.id = 'away'; a.textContent = 'x'; document.body.append(a); }"""
        )
        self.page.locator("#away").click()
        self.page.clock.run_for(100)
        expect(self.page.get_by_role("heading", name="Mano eiga", level=1)).to_be_attached()
        # ... then let all the time in the world pass: nothing may be written onto his new page.
        self.page.clock.run_for(5000)
        self.assertNotIn("at=", self.page.url, f"the map's camera write landed on {self.page.url}")
        self.assertIsNotNone(first)
