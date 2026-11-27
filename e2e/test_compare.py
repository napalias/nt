"""/compare: up to four ads side by side, the ids in the URL, plus the selection pieces shown on
/ui (toggle and tray). Numbers come from e2e/seed.py: the Vilniaus g. 12 house 125 000 EUR, the
Kartena house 98 000 EUR, the Darbenai plot 32 000 EUR, the Palanga house (inactive) 210 000 EUR."""

import re
import urllib.request

from support import BASE, PHONE, E2ETestCase, digits, expect

HOUSE = "Mūrinis namas Vilniaus g. 12"
FARM = "Sodyba prie miško Kartenoje"
PLOT = "Namų valdos sklypas Darbėnuose"
GONE = "Namas Palangoje"  # inactive in the seed


def setUpModule() -> None:
    """The dev server compiles a route on first use; ask for these two once, before the tests."""
    for path in ("/compare", "/ui"):
        try:
            urllib.request.urlopen(f"{BASE}{path}", timeout=60).read()
        except Exception as error:  # a slow first compile must not fail the run
            print(f"warm-up {path}: {error}")


class ComparePage(E2ETestCase):
    def ids(self, *titles: str) -> list[int]:
        return [self.api.listing_id(title) for title in titles]

    def open_compare(self, *titles: str, extra: str = "") -> list[int]:
        ids = self.ids(*titles)
        self.open(f"/compare?ids={','.join(map(str, ids))}{extra}")
        return ids

    def row(self, label: str):
        """The table row whose label (row header) is exactly `label`."""
        return self.page.get_by_role("row").filter(
            has=self.page.get_by_role("rowheader", name=label, exact=True)
        )

    def columns(self):
        """The ad columns' headers (not the corner cell that names the rows)."""
        return self.page.get_by_role("columnheader").filter(
            has_not=self.page.get_by_text("Skelbimas", exact=True)
        )

    def test_the_chosen_ads_are_shown_with_their_prices(self):
        self.open_compare(HOUSE, FARM, PLOT)
        expect(self.page.get_by_role("heading", name="Palyginimas", level=1)).to_be_visible()
        expect(self.columns()).to_have_count(3)
        for title in (HOUSE, FARM, PLOT):
            expect(self.page.get_by_role("link", name=title)).to_be_visible()
        cells = self.row("Kaina").get_by_role("cell")
        expect(cells).to_have_count(3)
        self.assertEqual(["125000", "98000", "32000"], [digits(t) for t in cells.all_inner_texts()])
        # Every ad links back to its portal, in a new tab.
        portal = self.page.get_by_role("link", name=re.compile("Aruodas")).first
        expect(portal).to_have_attribute("target", "_blank")
        expect(portal).to_have_attribute("href", re.compile(r"^https://aruodas\."))

    def test_a_photo_that_does_not_load_is_one_quiet_tile_with_no_alt_text(self):
        self.page.route("https://photos.e2e.invalid/**", lambda route: route.abort())
        self.open_compare(HOUSE, FARM)
        row = self.row("Nuotrauka")
        expect(row.get_by_text("Nėra nuotraukos", exact=True)).to_have_count(2)
        # No broken-image icon and no ad title standing in for the picture.
        expect(row.locator("img")).to_have_count(0)
        expect(row).not_to_contain_text(HOUSE)

    def test_how_long_an_ad_has_been_up_is_worded_as_on_the_card(self):
        self.open_compare(HOUSE, FARM)
        cells = self.row("Skelbiama").get_by_role("cell")
        expect(cells).to_have_count(2)
        for text in cells.all_inner_texts():
            # "12 d." from a day on; under a day when it was found. Never "N dienos".
            self.assertRegex(text.strip(), r"^(\d+ d\.|prieš .+|ką tik|šiandien)$")

    def test_the_best_value_is_marked_only_where_smaller_or_larger_is_better(self):
        self.open_compare(HOUSE, FARM, PLOT)
        # Price: the plot is the lowest. The marked cell says so for a screen reader.
        price = self.row("Kaina").get_by_role("cell")
        expect(price.nth(2)).to_contain_text("mažiausia reikšmė")
        expect(price.nth(0)).not_to_contain_text("reikšmė")
        # Rooms (2 houses differ): a judgement, nothing marked.
        expect(self.row("Kambariai")).not_to_contain_text("reikšmė")
        expect(self.row("Skelbiama")).not_to_contain_text("reikšmė")

    def test_only_differences_hides_a_row_where_the_ads_agree(self):
        self.open_compare(HOUSE, FARM)  # two houses: the type row is "Namas" in both
        expect(self.row("Tipas")).to_be_visible()
        switch = self.page.get_by_role("switch", name="Tik skirtumai")
        expect(switch).to_have_attribute("aria-checked", "false")
        switch.click()
        expect(self.row("Tipas")).to_have_count(0)
        expect(self.row("Kaina")).to_be_visible()  # the prices differ
        self.assertIn("diff=1", self.page.url)
        switch.click()
        expect(self.row("Tipas")).to_be_visible()
        self.assertNotIn("diff=1", self.page.url)

    def test_the_switch_state_comes_from_the_url(self):
        self.open_compare(HOUSE, FARM, extra="&diff=1")
        expect(self.page.get_by_role("switch", name="Tik skirtumai")).to_have_attribute(
            "aria-checked", "true"
        )
        expect(self.row("Tipas")).to_have_count(0)

    def test_removing_an_ad_updates_the_url_and_the_table(self):
        house, farm, plot = self.open_compare(HOUSE, FARM, PLOT)
        self.page.get_by_role("button", name=f"Pašalinti: {FARM}").click()
        expect(self.page).to_have_url(re.compile(rf"/compare\?ids={house},{plot}$"))
        expect(self.columns()).to_have_count(2)
        expect(self.page.get_by_role("link", name=FARM)).to_have_count(0)
        self.assertEqual(
            ["125000", "32000"],
            [digits(t) for t in self.row("Kaina").get_by_role("cell").all_inner_texts()],
        )

    def test_an_unknown_id_fills_its_own_column_and_breaks_nothing(self):
        self.expect_api_error(404, "/api/listings/999999")
        house, plot = self.ids(HOUSE, PLOT)
        self.open(f"/compare?ids={house},999999,{plot}")
        expect(self.page.get_by_text("Skelbimas nerastas")).to_be_visible()
        expect(self.page.get_by_text("Nr. 999999")).to_be_visible()
        expect(self.columns()).to_have_count(3)
        # The others loaded and compare as usual: the cell of the missing ad is empty.
        cells = self.row("Kaina").get_by_role("cell")
        self.assertEqual(["125000", "", "32000"], [digits(t) for t in cells.all_inner_texts()])
        # It can be taken out like any other.
        self.page.get_by_role("button", name="Pašalinti: skelbimas Nr. 999999").click()
        expect(self.page).to_have_url(re.compile(rf"/compare\?ids={house},{plot}$"))

    def test_an_inactive_ad_is_shown_and_labelled(self):
        self.open_compare(HOUSE, GONE)
        header = self.columns().filter(has=self.page.get_by_role("link", name=GONE))
        expect(header.get_by_text("Neaktualus")).to_be_visible()
        expect(self.row("Būsena")).to_contain_text("Neaktualus nuo")
        self.assertEqual(
            ["125000", "210000"],
            [digits(t) for t in self.row("Kaina").get_by_role("cell").all_inner_texts()],
        )

    def test_fewer_than_two_ads_explains_and_links_back_to_the_list(self):
        (house,) = self.ids(HOUSE)
        for path in (f"/compare?ids={house}", "/compare", "/compare?ids=abc,0,-3"):
            self.open(path)
            expect(
                self.page.get_by_role("heading", name="Palyginimui reikia bent dviejų skelbimų")
            ).to_be_visible()
            expect(self.page.get_by_role("table")).to_have_count(0)
            expect(self.page.get_by_role("link", name="Atgal į skelbimus")).to_have_attribute(
                "href", "/listings"
            )

    def test_more_than_four_ids_show_the_first_four(self):
        ids = [self.api.listing_id(t) for t in (HOUSE, FARM, PLOT, GONE, "Sklypas Dupulčių")]
        self.open(f"/compare?ids={','.join(map(str, ids))}")
        expect(self.columns()).to_have_count(4)
        expect(self.page.get_by_text("Rodomi pirmi 4 skelbimai iš 5")).to_be_visible()


class CompareOnAPhone(E2ETestCase):
    viewport = PHONE

    def test_the_page_does_not_scroll_sideways_but_the_table_does(self):
        ids = [self.api.listing_id(t) for t in (HOUSE, FARM, PLOT, GONE)]
        self.open(f"/compare?ids={','.join(map(str, ids))}")
        expect(self.page.get_by_role("link", name=HOUSE)).to_be_visible()
        widths = self.page.evaluate(
            "({doc: document.documentElement.scrollWidth, body: document.body.scrollWidth,"
            " view: window.innerWidth, height: document.documentElement.scrollHeight,"
            " viewH: window.innerHeight})"
        )
        self.assertEqual(PHONE["width"], widths["view"])
        self.assertLessEqual(widths["doc"], widths["view"], f"the page scrolls sideways {widths}")
        self.assertLessEqual(widths["body"], widths["view"], f"the body scrolls sideways {widths}")
        # The table scrolls inside its own region, so the ads can still be compared.
        region = self.page.get_by_role("region", name="Palyginimo lentelė")
        scroll = region.evaluate("e => ({w: e.scrollWidth, c: e.clientWidth})")
        self.assertGreater(scroll["w"], scroll["c"], f"four ads fit in 390 px? {scroll}")
        # The labels stay put while the ads scroll: the row label does not move.
        label = self.page.get_by_role("rowheader", name="Kaina", exact=True)
        before = label.bounding_box()["x"]
        region.evaluate("e => { e.scrollLeft = e.scrollWidth }")
        self.page.wait_for_timeout(200)
        self.assertEqual(before, label.bounding_box()["x"])


class SelectionPieces(E2ETestCase):
    """CompareToggle and CompareTray, as shown on /ui with their own demo selection."""

    def toggles(self, name: str):
        return self.page.get_by_role("button", name=re.compile(rf"^{name}"))

    def test_toggle_and_tray_keep_four_and_survive_a_reload(self):
        self.open("/ui")
        tray_text = self.page.get_by_text(re.compile(r"^Palyginimui: \d"))
        expect(tray_text).to_have_count(0)  # nothing chosen: no tray

        for _ in range(4):
            self.toggles("Lyginti").first.click()
        expect(self.toggles("Lyginama")).to_have_count(4)
        expect(tray_text).to_contain_text("Palyginimui: 4 skelbimai")
        # The fifth says why it cannot be added.
        blocked = self.page.get_by_role("button", name="Jau 4 lyginami")
        expect(blocked).to_be_disabled()

        self.page.reload(wait_until="networkidle")
        expect(self.toggles("Lyginama")).to_have_count(4)
        expect(tray_text).to_contain_text("Palyginimui: 4 skelbimai")

        compare_link = self.page.get_by_role("link", name="Palyginti")
        expect(compare_link).to_have_attribute("href", "/compare?ids=101,102,103,104")

        self.page.get_by_role("button", name="Išvalyti", exact=True).click()
        expect(tray_text).to_have_count(0)
        expect(self.toggles("Lyginama")).to_have_count(0)

    def test_one_chosen_ad_cannot_be_compared_yet(self):
        self.open("/ui")
        self.toggles("Lyginti").first.click()
        expect(self.page.get_by_text("Reikia bent dviejų")).to_be_visible()
        expect(self.page.get_by_role("button", name="Palyginti")).to_be_disabled()
        self.page.get_by_role("button", name="Išvalyti", exact=True).click()
