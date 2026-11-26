"""/listings after round 3: the reserved badge and switch, land and stage filters, rejected
properties, the "longest on the market" sort, the compare tray, the export and triage links, and
the header with its new entries (also at phone width). Numbers come from e2e/seed.py: 10
properties on "Visi"; the Jakubavai plot is reserved; three plots carry a land purpose
(Darbėnai and Jakubavai: house plot, Dupulčiai: agricultural) and utilities. Every test that sets
a stage undoes it through the API."""

import re

from support import PHONE, E2ETestCase, expect

VISI = 10
RESERVED_PLOT = "Sklypas Jakubavų kaime"
UTILITY_PLOT = "Namų valdos sklypas Darbėnuose"  # electricity, water, paved road
FARM_PLOT = "Sklypas Dupulčių kaime"
HOUSE = "Namas Kurmaičiuose, Sodų g. 5"
OTHER_HOUSE = "Namas Kurmaičiuose, Sodų g. 9"


class ListRound3(E2ETestCase):
    def cards(self):
        return self.page.get_by_role("article")

    def filters(self):
        return self.page.locator("#listing-filters")

    def titles(self) -> set[str]:
        return set(self.cards().get_by_role("heading").all_inner_texts())

    def stage_select(self, card):
        return card.get_by_label("Eigos etapas")

    # --- reserved ---

    def test_the_reserved_plot_has_a_badge_and_the_switch_hides_it(self):
        self.open("/listings")
        expect(self.cards()).to_have_count(VISI)
        expect(self.card(RESERVED_PLOT).get_by_text("Rezervuotas", exact=True)).to_be_visible()
        # Only that one is reserved.
        expect(self.page.get_by_text("Rezervuotas", exact=True)).to_have_count(1)

        switch = self.page.get_by_role("switch", name="Slėpti rezervuotus")
        switch.click()
        expect(self.page).to_have_url(re.compile(r"[?&]hide_reserved=1"))
        expect(self.cards()).to_have_count(VISI - 1)
        expect(self.card(RESERVED_PLOT)).to_have_count(0)

        switch.click()
        expect(self.cards()).to_have_count(VISI)
        expect(self.card(RESERVED_PLOT)).to_have_count(1)

    # --- house size ---

    def test_a_house_size_filter_narrows_the_houses_and_keeps_the_land(self):
        self.open("/listings")
        expect(self.cards()).to_have_count(VISI)
        field = self.filters().get_by_label("Gyvenamasis plotas nuo, m²")
        field.fill("100")
        expect(self.page).to_have_url(re.compile(r"[?&]min_area=100"))

        expected = {row["title"] for row in self.api.listings(min_area_sqm=100)["results"]}
        expect(self.cards()).to_have_count(len(expected))
        titles = self.titles()
        self.assertEqual(expected, titles)
        self.assertLess(len(titles), VISI)
        # The 84 m² house is gone; a plot has no living area to judge, so all three stay.
        self.assertNotIn(OTHER_HOUSE, titles)
        for plot in (RESERVED_PLOT, UTILITY_PLOT, FARM_PLOT):
            self.assertIn(plot, titles)

        # With only plots chosen there is nothing for it to judge: it goes away and clears.
        self.filters().get_by_role("button", name="Sklypai").click()
        expect(field).to_have_count(0)
        expect(self.page).not_to_have_url(re.compile(r"min_area"))
        expect(self.cards()).to_have_count(3)

    # --- land ---

    def test_land_purpose_and_utilities_filter_the_plots(self):
        self.open("/listings")
        expect(self.cards()).to_have_count(VISI)
        # The card says what the land is, as one quiet line.
        expect(self.card(UTILITY_PLOT)).to_contain_text(
            "Namų valda · Elektra, Vanduo, Asfaltuotas privažiavimas"
        )
        expect(self.card(FARM_PLOT)).to_contain_text("Žemės ūkio")

        self.page.get_by_role("button", name="Sklypo savybės").click()
        purpose = self.page.get_by_role("group", name="Žemės paskirtis")
        purpose.get_by_role("button", name="Namų valda").click()
        expect(self.page).to_have_url(re.compile(r"[?&]land=house_plot"))
        expect(self.cards()).to_have_count(2)
        self.assertEqual({UTILITY_PLOT, RESERVED_PLOT}, self.titles())

        utilities = self.page.get_by_role("group", name="Komunikacijos")
        utilities.get_by_role("button", name="Vanduo").click()
        expect(self.page).to_have_url(re.compile(r"[?&]utilities=water"))
        expect(self.cards()).to_have_count(1)
        self.assertEqual({UTILITY_PLOT}, self.titles())

        # The count on the disclosure button follows, and "Išvalyti" empties both.
        expect(self.page.get_by_role("button", name="Sklypo savybės (2)")).to_be_visible()
        self.page.get_by_role("button", name="Išvalyti").click()
        expect(self.cards()).to_have_count(VISI)

    def test_the_plot_filters_hide_when_only_houses_are_chosen(self):
        self.open("/listings")
        expect(self.page.get_by_role("button", name="Sklypo savybės")).to_be_visible()
        self.filters().get_by_role("group", name="Turto tipas").get_by_role(
            "button", name="Namai"
        ).click()
        expect(self.page).to_have_url(re.compile(r"[?&]types=house"))
        expect(self.page.get_by_role("button", name="Sklypo savybės")).to_have_count(0)

    # --- stage ---

    def test_a_stage_set_on_a_card_can_be_filtered(self):
        listing = self.api.listing_id(HOUSE)
        self.addCleanup(self.api.mark, listing, stage=None)
        self.open("/listings")
        card = self.card(HOUSE)
        self.stage_select(card).select_option(label="Skambinti")
        expect(self.toast("Įtraukta į eigą")).to_be_visible()
        expect(self.stage_select(card)).to_have_value("call")
        self.assertEqual("call", self.api.get(f"/listings/{listing}")["stage"])

        # The stage filter, in the URL, narrows the list to that property.
        self.filters().get_by_label("Filtruoti pagal eigos etapą").select_option(label="Skambinti")
        expect(self.page).to_have_url(re.compile(r"[?&]stage=call"))
        expect(self.cards()).to_have_count(1)
        self.assertEqual({HOUSE}, self.titles())

        # "Eigoje" is every property that has a stage.
        self.filters().get_by_label("Filtruoti pagal eigos etapą").select_option(label="Eigoje")
        expect(self.page).to_have_url(re.compile(r"[?&]stage=any"))
        expect(self.cards()).to_have_count(1)

    def test_a_viewing_date_shows_as_text_on_the_card(self):
        listing = self.api.listing_id(HOUSE)
        self.addCleanup(self.api.mark, listing, stage=None, viewing_at=None)
        self.api.mark(listing, stage="viewing_planned", viewing_at="2026-11-27T14:30:00")
        self.open("/listings")
        expect(self.card(HOUSE)).to_contain_text("Apžiūra 2026-11-27 14:30")
        expect(self.stage_select(self.card(HOUSE))).to_have_value("viewing_planned")

    # --- rejected ---

    def test_a_rejected_property_leaves_the_list_and_shows_only_in_its_tab(self):
        listing = self.api.listing_id(HOUSE)
        self.addCleanup(self.api.mark, listing, stage=None)
        self.api.mark(listing, stage="rejected")
        self.open("/listings")
        expect(self.cards()).to_have_count(VISI - 1)
        expect(self.card(HOUSE)).to_have_count(0)
        expect(self.page.get_by_role("switch", name="Rodyti atmestus")).to_have_count(0)

        self.page.get_by_role("link", name=re.compile(r"^Atmesta")).click()
        expect(self.page).to_have_url(re.compile(r"[?&]view=rejected"))
        expect(self.cards()).to_have_count(1)
        expect(self.stage_select(self.card(HOUSE))).to_have_value("rejected")

        # Asking for the stage by name shows it too.
        self.open("/listings?stage=rejected")
        expect(self.cards()).to_have_count(1)
        self.assertEqual({HOUSE}, self.titles())

    def test_rejecting_on_a_card_removes_it_and_undo_brings_it_back(self):
        listing = self.api.listing_id(OTHER_HOUSE)
        self.addCleanup(self.api.mark, listing, stage=None)
        self.open("/listings")
        expect(self.cards()).to_have_count(VISI)
        self.stage_select(self.card(OTHER_HOUSE)).select_option(label="Atmesta")
        expect(self.card(OTHER_HOUSE)).to_have_count(0)
        expect(self.cards()).to_have_count(VISI - 1)

        self.toast("Atmesta").get_by_role("button", name="Atšaukti").click()
        expect(self.card(OTHER_HOUSE)).to_have_count(1)
        expect(self.cards()).to_have_count(VISI)
        self.assertEqual("", self.api.get(f"/listings/{listing}")["stage"])

    def test_the_atmesti_button_moves_an_ad_to_its_tab_and_back(self):
        listing = self.api.listing_id(OTHER_HOUSE)
        self.addCleanup(self.api.mark, listing, stage=None)
        self.open("/listings")
        self.card(OTHER_HOUSE).get_by_role("button", name="Atmesti", exact=True).click()
        expect(self.card(OTHER_HOUSE)).to_have_count(0)
        expect(self.cards()).to_have_count(VISI - 1)
        self.assertEqual("rejected", self.api.get(f"/listings/{listing}")["stage"])

        self.open("/listings?view=rejected")
        expect(self.cards()).to_have_count(1)
        self.card(OTHER_HOUSE).get_by_role("button", name="Grąžinti").click()
        expect(self.cards()).to_have_count(0)
        self.assertEqual("", self.api.get(f"/listings/{listing}")["stage"])

        self.open("/listings")
        expect(self.cards()).to_have_count(VISI)

    def test_the_slepti_button_sets_an_ad_aside_in_the_hidden_tab_and_back(self):
        listing = self.api.listing_id(OTHER_HOUSE)
        self.addCleanup(self.api.mark, listing, hidden=False)
        self.open("/listings?view=hidden")
        hidden_before = self.cards().count()

        self.open("/listings")
        self.card(OTHER_HOUSE).get_by_role("button", name="Slėpti", exact=True).click()
        expect(self.card(OTHER_HOUSE)).to_have_count(0)
        expect(self.cards()).to_have_count(VISI - 1)
        self.assertIsNotNone(self.api.get(f"/listings/{listing}")["hidden_at"])
        # Hiding is not a no: the stage stays as it was.
        self.assertEqual("", self.api.get(f"/listings/{listing}")["stage"])

        self.open("/listings?view=hidden")
        expect(self.cards()).to_have_count(hidden_before + 1)
        self.card(OTHER_HOUSE).get_by_role("button", name="Rodyti", exact=True).click()
        expect(self.card(OTHER_HOUSE)).to_have_count(0)
        self.assertIsNone(self.api.get(f"/listings/{listing}")["hidden_at"])

        self.open("/listings")
        expect(self.cards()).to_have_count(VISI)

    # --- sort ---

    def test_sort_longest_on_the_market_lands_in_the_url(self):
        self.open("/listings")
        sorted_oldest = lambda r: "/api/listings/" in r.url and "sort=oldest" in r.url  # noqa: E731
        with self.page.expect_request(sorted_oldest):
            self.page.get_by_label("Rikiavimas").select_option(label="Ilgiausiai skelbiami")
        expect(self.page).to_have_url(re.compile(r"[?&]sort=oldest"))
        expect(self.cards()).to_have_count(VISI)

    # --- compare, export, triage ---

    def test_the_compare_tray_appears_after_two_toggles_and_links_to_the_page(self):
        self.open("/listings")
        tray = self.page.get_by_text("Palyginimui:")
        expect(tray).to_have_count(0)
        first, second = self.card(HOUSE), self.card(OTHER_HOUSE)
        first.get_by_role("button", name="Lyginti").click()
        expect(tray).to_contain_text("Palyginimui: 1 skelbimas")
        # One ad is not enough: the button waits, disabled, until a second is chosen.
        expect(self.page.get_by_role("button", name="Palyginti")).to_be_disabled()
        second.get_by_role("button", name="Lyginti").click()
        expect(tray).to_contain_text("Palyginimui: 2 skelbimai")
        expect(first.get_by_role("button", name="Lyginama")).to_have_attribute(
            "aria-pressed", "true"
        )
        ids = sorted(self.api.listing_id(t) for t in (HOUSE, OTHER_HOUSE))
        link = self.page.get_by_role("link", name="Palyginti")
        expect(link).to_have_attribute("href", re.compile(r"^/compare\?ids=\d+,\d+$"))
        link.click()
        expect(self.page).to_have_url(re.compile(r"/compare\?ids="))
        for listing_id in ids:
            self.assertIn(str(listing_id), self.page.url)
        expect(self.page.get_by_role("heading", name="Palyginimas", level=1)).to_be_visible()

    def test_export_and_triage_carry_the_current_filters(self):
        self.open("/listings?types=plot&hide_reserved=1&land=house_plot")
        expect(self.cards()).to_have_count(1)
        with self.page.expect_request(lambda r: "/api/export/listings.csv" in r.url) as request:
            self.page.get_by_role("button", name="Eksportuoti CSV").click()
        url = request.value.url
        self.assertIn("property_types=plot", url)
        self.assertIn("hide_reserved=true", url)
        self.assertIn("land_purpose=house_plot", url)
        self.assertNotIn("page=", url)

        triage = self.page.get_by_role("link", name="Peržiūrėti naujus")
        href = triage.get_attribute("href") or ""
        self.assertTrue(href.startswith("/triage?"), href)
        for part in ("types=plot", "hide_reserved=1", "land=house_plot"):
            self.assertIn(part, href)
        self.assertNotIn("view=", href)
        triage.click()
        expect(self.page).to_have_url(re.compile(r"/triage\?.*land=house_plot"))


class Header(E2ETestCase):
    def nav(self):
        return self.page.get_by_role("navigation", name="Pagrindinė")

    def test_the_primary_nav_has_the_new_pages_and_filters_moved_to_the_menu(self):
        self.open("/listings")
        links = self.nav().get_by_role("link")
        self.assertEqual(["Skelbimai", "Peržiūra", "Eiga", "Žemėlapis"], links.all_inner_texts())
        expect(links.nth(0)).to_have_attribute("aria-current", "page")
        self.assertEqual(
            ["/listings", "/triage", "/progress", "/map"],
            [link.get_attribute("href") for link in links.all()],
        )
        self.page.get_by_role("button", name="Daugiau").click()
        menu = self.page.get_by_role("navigation", name="Daugiau")
        self.assertEqual("Filtrai", menu.get_by_role("link").first.inner_text())

        self.nav().get_by_role("link", name="Eiga").click()
        expect(self.page).to_have_url(re.compile(r"/progress$"))
        expect(self.nav().get_by_role("link", name="Eiga")).to_have_attribute(
            "aria-current", "page"
        )
        self.nav().get_by_role("link", name="Peržiūra").click()
        expect(self.page).to_have_url(re.compile(r"/triage$"))


class HeaderOnAPhone(E2ETestCase):
    viewport = PHONE

    def test_the_header_is_one_line_with_the_attention_pill_and_the_page_does_not_scroll(self):
        self.open("/listings")
        expect(self.cards_first()).to_be_visible()
        self.assertTrue(self.api.get("/attention/?status=open"), "the seed has an open item")
        pill = self.page.get_by_role("banner").get_by_role("link", name=re.compile(":"))
        expect(pill).to_be_visible()

        boxes = self.page.evaluate(
            """() => {
                const box = (el) => {
                    const r = el.getBoundingClientRect();
                    return [r.left, r.right, r.top, r.bottom];
                };
                const header = document.querySelector('header');
                const links = [...document.querySelectorAll('nav[aria-label="Pagrindinė"] a')];
                const pill = [...header.querySelectorAll('a')].find(
                    (a) => /:/.test(a.getAttribute('aria-label') || '')
                );
                const menu = header.querySelector('button[aria-controls="more-nav"]');
                return {
                    header: box(header), links: links.map(box), pill: box(pill), menu: box(menu),
                    doc: document.documentElement.scrollWidth, view: window.innerWidth,
                };
            }"""
        )
        self.assertLessEqual(boxes["doc"], boxes["view"], "the page scrolls sideways")
        self.assertEqual(4, len(boxes["links"]))
        # One line: every item sits inside the 56 px bar, nothing overlaps its neighbour.
        for _left, right, top, bottom in [*boxes["links"], boxes["pill"], boxes["menu"]]:
            self.assertGreaterEqual(top, boxes["header"][2])
            self.assertLessEqual(bottom, boxes["header"][3])
            self.assertLessEqual(right, boxes["view"])
        last_link_right = boxes["links"][-1][1]
        self.assertLessEqual(last_link_right, boxes["pill"][0] + 1, boxes)
        self.assertLessEqual(boxes["pill"][1], boxes["menu"][0] + 1, boxes)

    def test_the_list_with_its_new_controls_does_not_scroll_sideways(self):
        self.open("/listings?types=plot&land=house_plot&utilities=water&stage=any")
        expect(self.page.get_by_role("button", name=re.compile("^Filtrai"))).to_be_visible()
        self.page.get_by_role("button", name=re.compile("^Filtrai")).click()
        expect(self.page.get_by_role("group", name="Žemės paskirtis")).to_be_visible()
        widths = self.page.evaluate(
            "({doc: document.documentElement.scrollWidth, view: window.innerWidth})"
        )
        self.assertLessEqual(widths["doc"], widths["view"], widths)

    def cards_first(self):
        return self.page.get_by_role("article").first
