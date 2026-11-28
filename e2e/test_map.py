"""/map: the canvas renders, and its count is the list's count for the same filters."""

import re

from support import PHONE, E2ETestCase, expect, number_in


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


class MapListFilters(E2ETestCase):
    """A map address may carry the list's filter parameters (`q`, `types`, `min_price`, ... as
    `parseFilters` reads them). The map shows what the API answers for them, its own controls
    show what is in force whichever name the address used, and a filter it has no control for
    is told in one quiet line that can clear exactly those."""

    def open_map(self, query: str = "") -> None:
        self.open(f"/map{query}")
        expect(self.page.get_by_role("heading", name="Žemėlapis", level=1)).to_be_attached()
        expect(self.page.get_by_text("Kraunama…")).to_have_count(0)

    def map_count(self) -> int:
        line = self.page.locator("p[aria-live=polite]").first
        expect(line).to_contain_text("skelbim")  # not "Kraunama…" any more
        return number_in(line.inner_text())

    def list_count(self, query: str) -> int:
        self.open(f"/listings{query}")
        expect(self.page.get_by_role("article").first).to_be_visible()
        return number_in(self.page.get_by_role("banner").last.inner_text())

    def api_points(self, query: str) -> int:
        return len(self.api.get(f"/listings/map?view=all&hide_rejected=true&{query}")["points"])

    def query_of_url(self, camera: bool = False) -> dict[str, list[str]]:
        """The address's parameters. The camera (`at`) is left out unless asked for: the map
        writes it by itself once it has moved."""
        from urllib.parse import parse_qs, urlsplit

        found = parse_qs(urlsplit(self.page.url).query)
        if not camera:
            found.pop("at", None)
        return found

    def switch(self):
        return self.page.get_by_role("group", name="Turto tipas")

    def hidden_chip(self):
        return self.page.get_by_role("button", name="Rodyti paslėptus")

    # -- O1: the same filters as the list, the same answer as the API

    def test_a_map_address_with_the_lists_filters_shows_what_the_api_returns(self):
        cases = [
            ("?min_price=60000&max_price=100000", "min_price=60000&max_price=100000"),
            ("?types=plot&min_plot=12", "property_types=plot&min_plot_ares=12"),
            (
                "?land=house_plot&utilities=electricity",
                "land_purpose=house_plot&utilities=electricity",
            ),
            ("?min_area=90&types=house", "min_area_sqm=90&property_types=house"),
            ("?max_km=15", "max_home_distance_m=15000"),
            ("?hide_reserved=1", "hide_reserved=true"),
            ("?q=sodyba", "q=sodyba"),
        ]
        for on_map, on_api in cases:
            with self.subTest(address=on_map):
                expected = self.api_points(on_api)
                self.assertTrue(0 < expected < 10, f"{on_api} must leave some but not all ads")
                self.open_map(on_map)
                self.assertEqual(expected, self.map_count())
                self.assertEqual(expected, self.list_count(on_map))

    def test_the_stage_filter_names_rejected_like_the_list_does(self):
        listing = self.api.listing_id("Kartenoje")
        self.addCleanup(self.api.mark, listing, stage=None)
        self.api.mark(listing, stage="rejected")
        # A filter that asks for rejected properties brings them back (the list does the same).
        self.open_map("?stage=rejected")
        self.assertEqual(1, self.map_count())
        self.assertEqual(1, self.list_count("?stage=rejected"))
        # Any other stage filter leaves them out, as does no stage filter at all.
        self.api.mark(listing, stage="viewed")
        on_list = self.list_count("?stage=any")
        self.open_map("?stage=any")
        self.assertEqual(on_list, self.map_count())

    # -- O3: the controls show what is in force, one name per filter

    def test_the_lists_type_name_drives_the_type_switch(self):
        self.open_map("?types=plot")
        expect(self.switch().get_by_role("link", name="Sklypai")).to_have_attribute(
            "aria-current", "true"
        )
        self.assertEqual(3, self.map_count())
        expect(self.page).to_have_url(re.compile(r"[?&]type=plot"))
        self.assertNotIn("types", self.query_of_url())
        # Using the switch writes the map's own name, and only that.
        self.switch().get_by_role("link", name="Namai").click()
        expect(self.page).to_have_url(re.compile(r"[?&]type=house"))
        self.assertEqual({"type": ["house"]}, self.query_of_url())

    def test_the_lists_hidden_name_drives_the_hidden_chip(self):
        self.open_map("?show_hidden=1")
        expect(self.hidden_chip()).to_have_attribute("aria-pressed", "true")
        self.assertEqual(11, self.map_count())
        expect(self.page).to_have_url(re.compile(r"[?&]hidden=1"))
        self.assertNotIn("show_hidden", self.query_of_url())
        self.hidden_chip().click()
        expect(self.hidden_chip()).to_have_attribute("aria-pressed", "false")
        expect(self.page.locator("p[aria-live=polite]").first).to_contain_text("10")
        self.assertNotIn("hidden", self.query_of_url())
        self.assertNotIn("show_hidden", self.query_of_url())

    def test_both_type_names_at_once_the_lists_name_wins(self):
        # `types` (the list's name) beats `type` (the map's older one) when both arrive.
        self.open_map("?type=house&types=plot")
        expect(self.switch().get_by_role("link", name="Sklypai")).to_have_attribute(
            "aria-current", "true"
        )
        self.assertEqual(3, self.map_count())
        self.assertEqual({"type": ["plot"]}, self.query_of_url())
        # The same for the hidden switch: `show_hidden=0` beats `hidden=1`.
        self.open_map("?hidden=1&show_hidden=0")
        expect(self.hidden_chip()).to_have_attribute("aria-pressed", "false")
        self.assertEqual(10, self.map_count())
        self.assertNotIn("hidden", self.query_of_url())

    def test_both_types_in_the_lists_name_are_the_same_as_no_type(self):
        self.open_map("?types=house,plot")
        expect(self.switch().get_by_role("link", name="Visi")).to_have_attribute(
            "aria-current", "true"
        )
        self.assertEqual(10, self.map_count())

    def test_translating_the_names_keeps_every_other_parameter(self):
        self.open_map("?types=plot&show_hidden=1&min_price=20000&view=all&at=55.9,21.3,9")
        self.assertEqual(
            {
                "type": ["plot"],
                "hidden": ["1"],
                "min_price": ["20000"],
                "view": ["all"],
                "at": ["55.9,21.3,9"],
            },
            self.query_of_url(camera=True),
        )

    # -- O4: one quiet line for the filters the map has no control for

    def bar_note(self):
        return self.page.get_by_text(re.compile(r"Sąrašo filtrai: \d+"))

    def clear_button(self):
        return self.page.get_by_role("button", name=re.compile(r"^Valyti"))

    def test_no_note_when_every_filter_in_force_has_a_control(self):
        self.open_map("?type=plot&hidden=1&inactive=1&view=favourites")
        expect(self.bar_note()).to_have_count(0)
        expect(self.clear_button()).to_have_count(0)
        # The list's names for the map's own controls do not count either.
        self.open_map("?types=house&show_hidden=1")
        expect(self.bar_note()).to_have_count(0)

    def test_the_note_counts_the_filters_the_map_has_no_control_for(self):
        # Text, a price range (one filter) and a distance: three. The type is a control.
        self.open_map("?types=house&q=namas&min_price=1000&max_price=300000&max_km=100")
        expect(self.bar_note()).to_have_text("Sąrašo filtrai: 3")

    def test_the_note_leaves_the_controls_row_where_it_was(self):
        def first_row() -> tuple[float, float]:
            count = self.page.locator("p[aria-live=polite]").first.bounding_box()
            chip = self.hidden_chip().bounding_box()
            return count["y"], chip["y"]

        self.open_map("")
        plain = first_row()
        self.open_map("?min_price=60000")
        expect(self.bar_note()).to_be_visible()
        self.assertEqual(plain, first_row(), "the note moved the count or the chips")

    def test_the_clear_action_removes_only_those_parameters(self):
        self.open_map(
            "?view=new&types=house&hidden=1&inactive=1&min_price=60000&max_price=100000"
            "&max_km=15&q=namas&at=55.9,21.3,9"
        )
        expect(self.bar_note()).to_have_text("Sąrašo filtrai: 3")
        self.clear_button().click()
        expect(self.bar_note()).to_have_count(0)
        # What stays: the view, the type, the two chips and the camera.
        self.assertEqual(
            {
                "view": ["new"],
                "type": ["house"],
                "hidden": ["1"],
                "inactive": ["1"],
                "at": ["55.9,21.3,9"],
            },
            self.query_of_url(camera=True),
        )

    def test_the_clear_action_is_a_button_with_a_name_and_works_from_the_keyboard(self):
        self.open_map("?min_price=60000")
        button = self.page.get_by_role("button", name="Valyti sąrašo filtrus", exact=False)
        expect(button).to_have_count(1)
        # The visible word is "Valyti"; the name also says what goes.
        expect(button).to_have_text("Valyti")
        button.focus()
        self.page.keyboard.press("Enter")
        expect(self.bar_note()).to_have_count(0)
        self.assertEqual(10, self.map_count())
        self.assertNotIn("min_price", self.query_of_url())

    # -- O5: the empty state knows the list's filters too

    def test_an_empty_map_under_the_lists_filters_offers_to_clear_them(self):
        self.open_map("?min_price=900000")
        self.assertEqual(0, self.map_count())
        expect(
            self.page.get_by_text("Pagal pasirinktus filtrus žemėlapyje skelbimų nėra.")
        ).to_be_visible()
        self.page.get_by_role("link", name="Pašalinti filtrus").click()
        expect(self.page).to_have_url(re.compile(r"/map$"))
        self.assertEqual(10, self.map_count())


class MapListFiltersOnAPhone(E2ETestCase):
    viewport = PHONE

    def bar_height(self) -> float:
        bar = self.page.get_by_role("group", name="Skelbimų rodinys").locator(
            "xpath=ancestor::div[contains(@class,'sticky')][1]"
        )
        return bar.bounding_box()["height"]

    def open_map(self, query: str) -> None:
        self.open(f"/map{query}")
        expect(self.page.get_by_role("heading", name="Žemėlapis", level=1)).to_be_attached()
        expect(self.page.get_by_text("Kraunama…")).to_have_count(0)

    def test_the_note_adds_at_most_one_row_to_the_bar(self):
        self.open_map("")
        plain = self.bar_height()
        self.open_map("?min_price=60000&q=namas&max_km=100")
        expect(self.page.get_by_text("Sąrašo filtrai: 3")).to_be_visible()
        with_note = self.bar_height()
        # One row of the bar is a 40 px control and the 8 px gap above it.
        self.assertLessEqual(with_note - plain, 48, f"bar grew from {plain} to {with_note}")
        # And nothing scrolls sideways.
        self.assertLessEqual(
            self.page.evaluate("document.documentElement.scrollWidth"), PHONE["width"]
        )
