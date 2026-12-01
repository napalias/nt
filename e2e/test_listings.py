"""/listings and /listings/<id>: the daily list, the marks on a card, the disliked-area action,
the quick filters and the page of one ad. Numbers come from e2e/seed.py."""

import re

from support import E2ETestCase, digits, expect, loose, number_in

# The seeded list: 10 properties on "Visi" (13 ads; the Vilniaus g. 12 house is one property
# from two portals), 1 hidden by a disliked area, 1 inactive.
VISI = 10
SEEDED_TITLES = {
    "Mūrinis namas Vilniaus g. 12, Kretinga",
    "Sodyba prie miško Kartenoje",
    "Namas Kurmaičiuose, Sodų g. 5",
    "Namas Kurmaičiuose, Sodų g. 9",
    "Namų valdos sklypas Darbėnuose",
    "Sklypas Dupulčių kaime",
    "Sklypas Jakubavų kaime",
    "Sodyba Raguviškių kaime",
    "Namas Kalnalio kaime",
    "Sodyba Kalnalyje",
}


class ListPage(E2ETestCase):
    def tab(self, name: str, count: int | None):
        """A view tab. Its accessible name is the label and the count: "Mėgstami 1". `count`
        None means any number ("Nauji" falls as cards are seen, so no test pins it)."""
        group = self.page.get_by_role("group", name="Skelbimų rodinys")
        shown = r"\d+" if count is None else str(count)
        return group.get_by_role("link", name=re.compile(rf"^{name}\s*{shown}$"))

    def cards(self):
        return self.page.get_by_role("article")

    def test_list_loads_with_cards_and_view_tabs(self):
        self.open("/listings")
        expect(self.cards()).to_have_count(VISI)
        titles = set(self.page.get_by_role("article").get_by_role("heading").all_inner_texts())
        self.assertEqual(SEEDED_TITLES, titles)
        expect(self.page.get_by_role("heading", name="Skelbimai", level=1)).to_be_visible()
        self.assertEqual(VISI, number_in(self.page.get_by_role("banner").last.inner_text()))

        for name, count in (
            ("Visi", VISI),
            ("Nauji", None),
            ("Mėgstami", 0),
            ("Paslėpti", 1),
            ("Neaktualūs", 1),
        ):
            expect(self.tab(name, count)).to_be_visible()
        expect(
            self.page.get_by_role("group", name="Skelbimų rodinys").get_by_role(
                "link", name=re.compile("^Visi")
            )
        ).to_have_attribute("aria-current", "true")

        # The merged house is one card with the other portal as a link under it.
        merged = self.card("Vilniaus g. 12")
        expect(merged).to_have_count(1)
        expect(merged).to_contain_text("Taip pat:")
        # (Intl prints a no-break space in "124 500 €"; \s matches it.)
        expect(
            merged.get_by_role("link", name=re.compile(r"^Domoplius\.lt\s+124\s+500\s*€$"))
        ).to_have_count(1)
        expect(merged.get_by_role("link", name=re.compile("Atidaryti Aruodas.lt"))).to_be_visible()
        # Neither the hidden nor the inactive ad is on "Visi".
        expect(self.card("Pramonės g. 3")).to_have_count(0)
        expect(self.card("Palangoje")).to_have_count(0)
        # Every card says where the ad lives.
        self.assertEqual(0, self.page.get_by_text("Kaina nenurodyta").count())

    def test_favourite_toggles_and_the_tab_count_follows(self):
        listing = self.api.listing_id("Sodyba prie miško Kartenoje")
        self.addCleanup(self.api.mark, listing, is_favourite=False)
        self.open("/listings")
        card = self.card("Sodyba prie miško")
        card.get_by_role("button", name="Pamėgti").click()
        expect(card.get_by_role("button", name="Mėgstamas")).to_have_attribute(
            "aria-pressed", "true"
        )
        expect(self.tab("Mėgstami", 1)).to_be_visible()

        # It stuck: a reload shows it, and the favourites view lists exactly this ad.
        self.open("/listings?view=favourites")
        expect(self.cards()).to_have_count(1)
        expect(self.card("Sodyba prie miško")).to_be_visible()
        expect(self.tab("Mėgstami", 1)).to_be_visible()

        # And back: the star goes off and the count returns to 0.
        self.card("Sodyba prie miško").get_by_role("button", name="Mėgstamas").click()
        expect(self.tab("Mėgstami", 0)).to_be_visible()

    def refuse_marks(self, listing: int) -> None:
        """Answer every mark write of this ad with 500 (and say the test expects it)."""
        self.expect_api_error(500, f"/api/me/listings/{listing}/mark")
        self.page.route(
            f"**/api/me/listings/{listing}/mark",
            lambda route: route.fulfill(status=500, json={"detail": "boom"}),
        )

    def test_a_refused_favourite_rolls_the_star_back_and_says_so(self):
        listing = self.api.listing_id("Sodyba prie miško Kartenoje")
        self.addCleanup(self.api.mark, listing, is_favourite=False)
        self.open("/listings")
        card = self.card("Sodyba prie miško")
        expect(card.get_by_role("button", name="Pamėgti")).to_have_attribute(
            "aria-pressed", "false"
        )
        self.refuse_marks(listing)
        card.get_by_role("button", name="Pamėgti").click()
        expect(self.toast("Nepavyko pakeisti mėgstamo")).to_be_visible()
        # The star is back where it was, and so is the count in the tab and on the server.
        expect(card.get_by_role("button", name="Pamėgti")).to_have_attribute(
            "aria-pressed", "false"
        )
        expect(self.tab("Mėgstami", 0)).to_be_visible()
        self.assertFalse(self.api.get(f"/listings/{listing}")["is_favourite"])

    def test_a_refused_stage_rolls_the_select_back_and_says_so(self):
        listing = self.api.listing_id("Sodyba prie miško Kartenoje")
        self.addCleanup(self.api.mark, listing, stage=None)
        self.open("/listings")
        select = self.card("Sodyba prie miško").get_by_label("Eigos etapas")
        expect(select).to_have_value("")
        self.refuse_marks(listing)
        select.select_option(label="Derybos")
        expect(self.toast("Nepavyko pakeisti eigos")).to_be_visible()
        expect(select).to_have_value("")
        self.assertEqual("", self.api.get(f"/listings/{listing}")["stage"])

    def test_a_note_saves_and_shows_on_the_card(self):
        listing = self.api.listing_id("Namas Kalnalio kaime")
        self.addCleanup(self.api.mark, listing, note="")
        self.open("/listings")
        card = self.card("Namas Kalnalio kaime")
        card.get_by_role("button", name="Pastaba", exact=True).click()
        dialog = self.page.get_by_role("dialog", name="Pastaba")
        dialog.get_by_label("Jūsų pastaba").fill("Paskambinti pirmadienį, patikrinti kelią")
        dialog.get_by_role("button", name="Išsaugoti").click()
        expect(dialog).to_have_count(0)
        expect(self.toast("Pastaba išsaugota")).to_be_visible()
        expect(card).to_contain_text("Pastaba: Paskambinti pirmadienį, patikrinti kelią")
        expect(card.get_by_role("button", name="Keisti pastabą")).to_be_visible()
        # Saved on the server, not only on the card.
        self.assertEqual(
            "Paskambinti pirmadienį, patikrinti kelią", self.api.get(f"/listings/{listing}")["note"]
        )

    def test_dislike_hides_the_ads_nearby_at_once_and_undo_brings_them_back(self):
        self.snapshot_locations()
        self.open("/listings")
        expect(self.cards()).to_have_count(VISI)
        self.card("Sodų g. 5").get_by_role("button", name="Nepatinka ši vieta").click()

        # Both Kurmaičiai houses (300 m apart, inside the 3 km default radius) leave the list.
        expect(self.cards()).to_have_count(VISI - 2)
        expect(self.card("Sodų g. 5")).to_have_count(0)
        expect(self.card("Sodų g. 9")).to_have_count(0)
        toast = self.toast("Paslėpta 2 skelbimai")
        expect(toast).to_be_visible()
        expect(self.tab("Visi", VISI - 2)).to_be_visible()
        expect(self.tab("Paslėpti", 3)).to_be_visible()

        toast.get_by_role("button", name="Atšaukti").click()
        expect(self.cards()).to_have_count(VISI)
        expect(self.card("Sodų g. 5")).to_be_visible()
        expect(self.card("Sodų g. 9")).to_be_visible()
        expect(self.toast("Vieta vėl rodoma")).to_be_visible()
        expect(self.tab("Visi", VISI)).to_be_visible()
        expect(self.tab("Paslėpti", 1)).to_be_visible()

    def test_the_hidden_view_shows_what_a_disliked_area_hides(self):
        self.open("/listings?view=hidden")
        expect(self.cards()).to_have_count(1)
        card = self.card("Pramonės g. 3")
        expect(card).to_be_visible()
        expect(card).to_contain_text("Paslėptas")
        # Why it is hidden is on the ad's own page.
        card.get_by_role("link", name=re.compile("Pramonės g. 3")).click()
        expect(self.page).to_have_url(re.compile(r"/listings/\d+$"))
        why = self.page.get_by_role("heading", name="Kodėl paslėptas")
        expect(why).to_be_visible()
        expect(self.page.get_by_text("Salantų pramonės zona, spindulys 1,5 km")).to_be_visible()

    def test_the_inactive_view_keeps_the_ad_that_left_its_portal(self):
        self.open("/listings?view=inactive")
        expect(self.cards()).to_have_count(1)
        card = self.card("Palangoje")
        expect(card).to_contain_text("Neaktualus nuo")
        expect(card).to_contain_text("neberasta nuskaitant")
        expect(self.tab("Neaktualūs", 1)).to_have_attribute("aria-current", "true")
        # Not deleted, and not on the default list.
        self.open("/listings")
        expect(self.cards()).to_have_count(VISI)
        expect(self.card("Palangoje")).to_have_count(0)

    def test_dislike_is_disabled_for_a_town_level_pin(self):
        self.open("/listings")
        card = self.card("Raguviškių kaime")
        expect(card.get_by_role("button", name="Nepatinka ši vieta")).to_be_disabled()
        expect(card).to_contain_text("Vieta apytikslė, todėl zonos čia žymėti negalima.")
        # An exact pin is not disabled.
        expect(
            self.card("Sodų g. 5").get_by_role("button", name="Nepatinka ši vieta")
        ).to_be_enabled()


class QuickFilters(E2ETestCase):
    def test_a_keyword_lands_in_the_url_and_narrows_the_list(self):
        self.open("/listings")
        expect(self.page.get_by_role("article")).to_have_count(VISI)
        self.page.get_by_label("Raktažodis").fill("mišk")
        expect(self.page).to_have_url(re.compile(r"[?&]q=mi(%C5%A1|š)k"))
        expect(self.page.get_by_role("article")).to_have_count(2)
        titles = self.page.get_by_role("article").get_by_role("heading").all_inner_texts()
        self.assertEqual(
            {"Sodyba prie miško Kartenoje", "Namų valdos sklypas Darbėnuose"}, set(titles)
        )
        expect(
            self.page.get_by_role("group", name="Skelbimų rodinys").get_by_role(
                "link", name=re.compile(r"^Visi\s*2$")
            )
        ).to_be_visible()
        # A word nobody wrote finds nothing and says so.
        self.page.get_by_label("Raktažodis").fill("zzzz")
        expect(self.page.get_by_text("Pagal šiuos filtrus nieko nerasta")).to_be_visible()

    def test_the_plot_chip_filters_to_plots(self):
        self.open("/listings")
        expect(self.page.get_by_role("article")).to_have_count(VISI)
        group = self.page.get_by_role("group", name="Turto tipas")
        group.get_by_role("button", name="Sklypai").click()
        expect(self.page).to_have_url(re.compile(r"[?&]types=plot"))
        expect(self.page.get_by_role("article")).to_have_count(3)
        for title in self.page.get_by_role("article").get_by_role("heading").all_inner_texts():
            self.assertIn("klyp", title)
        expect(group.get_by_role("button", name="Sklypai")).to_have_attribute(
            "aria-pressed", "true"
        )
        # Switching it off again brings everything back.
        group.get_by_role("button", name="Sklypai").click()
        expect(self.page.get_by_role("article")).to_have_count(VISI)

    def test_sorting_by_price_changes_the_order(self):
        self.open("/listings")
        expect(self.page.get_by_role("article")).to_have_count(VISI)
        newest = self.page.get_by_role("article").get_by_role("heading").all_inner_texts()
        self.page.get_by_label("Rikiavimas").select_option(label="Pigiausi")
        expect(self.page).to_have_url(re.compile(r"[?&]sort=price_asc"))
        cheapest_first = [
            "Sklypas Jakubavų kaime",  # 18 000
            "Sklypas Dupulčių kaime",  # 21 500
            "Namų valdos sklypas Darbėnuose",  # 32 000
            "Sodyba Raguviškių kaime",  # 55 000
            "Namas Kurmaičiuose, Sodų g. 5",  # 64 000
            "Namas Kurmaičiuose, Sodų g. 9",  # 72 000
            "Namas Kalnalio kaime",  # 80 000
            "Sodyba Kalnalyje",  # 86 000
            "Sodyba prie miško Kartenoje",  # 98 000
            "Mūrinis namas Vilniaus g. 12, Kretinga",  # 125 000
        ]
        expect(self.page.get_by_role("article").first.get_by_role("heading")).to_have_text(
            cheapest_first[0]
        )
        self.assertEqual(
            cheapest_first,
            self.page.get_by_role("article").get_by_role("heading").all_inner_texts(),
        )
        self.assertNotEqual(newest, cheapest_first)
        self.page.get_by_label("Rikiavimas").select_option(label="Brangiausi")
        expect(self.page.get_by_role("article").first.get_by_role("heading")).to_have_text(
            cheapest_first[-1]
        )


class AdPage(E2ETestCase):
    def test_the_merged_ad_shows_both_portals_and_the_price_history(self):
        self.open("/listings")
        self.card("Vilniaus g. 12").get_by_role("link", name=re.compile("Mūrinis namas")).click()
        expect(self.page).to_have_url(re.compile(r"/listings/\d+$"))
        expect(
            self.page.get_by_role("heading", name="Mūrinis namas Vilniaus g. 12, Kretinga", level=1)
        ).to_be_visible()

        # Both portals, each with its own price, linking out.
        sources = self.page.get_by_role("heading", name="Šaltiniai").locator("xpath=..")
        expect(sources.get_by_role("link", name=re.compile("Aruodas.lt"))).to_be_visible()
        expect(sources.get_by_role("link", name=re.compile("Domoplius.lt"))).to_be_visible()
        expect(sources).to_contain_text(loose("124 500"))
        for link in sources.get_by_role("link").all():
            self.assertTrue(link.get_attribute("href").startswith("https://"))

        # The price history: the first sighting and the cut from 135 000 to 125 000, newest first.
        history = self.page.get_by_role("heading", name="Kainos istorija").locator("xpath=..")
        rows = history.get_by_role("row")
        expect(rows).to_have_count(3)  # header + two steps
        cut = rows.nth(1).inner_text()
        self.assertIn("135000", digits(cut))
        self.assertIn("125000", digits(cut))
        self.assertIn("−", cut)
        self.assertIn("135000", digits(rows.nth(2).inner_text()))

    def test_every_card_opens_its_place_in_google_maps(self):
        self.open("/listings")
        links = self.page.get_by_role("article").get_by_role("link", name="Google Maps")
        expect(links).to_have_count(VISI)
        for i in range(VISI):
            link = links.nth(i)
            self.assertEqual("_blank", link.get_attribute("target"))
            self.assertTrue(
                (link.get_attribute("href") or "").startswith(
                    "https://www.google.com/maps/search/?api=1&query="
                )
            )
        # The query: coordinates for an exact pin, else the address with the town and the
        # municipality added once each; the pin only when no place is named.
        queries = self.page.evaluate(
            """async () => {
                const { googleMapsUrl } = await import('/src/lib/listings/googleMaps.ts');
                const q = (p) => {
                    const url = googleMapsUrl({ lat: 55.88, lng: 21.24, ...p });
                    return url && decodeURIComponent(url.split('query=')[1]);
                };
                const blank = { address_raw: '', city: '', municipality: '' };
                return [
                    q({ address_raw: 'Penkininkų g., Kretingos m., Kretingos r. sav.',
                        city: 'Kretinga', municipality: 'Kretingos r. sav.',
                        location_precision: 'city' }),
                    q({ address_raw: 'Penkininkų g.', city: 'Kretinga',
                        municipality: 'Kretingos r. sav.', location_precision: 'street' }),
                    q({ ...blank, city: 'Kartena', location_precision: '' }),
                    q({ address_raw: 'Vilniaus g. 12', city: 'Kretinga', municipality: '',
                        location_precision: 'exact' }),
                    q({ ...blank, location_precision: 'city' }),
                    googleMapsUrl({ ...blank, lat: null, lng: null, location_precision: '' })
                ];
            }"""
        )
        self.assertEqual(
            [
                "Penkininkų g., Kretingos m., Kretingos r. sav., Lietuva",
                "Penkininkų g., Kretinga, Kretingos r. sav., Lietuva",
                "Kartena, Lietuva",
                "55.88,21.24",
                "55.88,21.24",
                None,
            ],
            queries,
        )
