"""/listings/<id>, the page of one ad: the reserved badge, land facts, days and price cuts, "Mano
eiga" (stage and viewing date), compare and print, market context and similar ads, and the
change log. Numbers come from e2e/seed.py; the seed has no stages, so each test sets what it
needs through the API and puts it back afterwards."""

import re
import urllib.request
from datetime import date, datetime, timedelta, timezone

from support import BASE, PHONE, E2ETestCase, api, expect

PLOT = "Sklypas Jakubavų kaime"  # reserved, house plot, electricity, one change-log row
KURMAICIAI = "Namas Kurmaičiuose, Sodų g. 9"  # two change-log rows (area, photo count)
VILNIAUS = "Mūrinis namas Vilniaus g. 12, Kretinga"  # price history, two portals
FARM = "Sodyba prie miško Kartenoje"  # no marks, no changes: the one tests set stages on

H2_ORDER = [
    "Aprašymas",
    "Kaina tarp panašių skelbimų",
    "Panašūs skelbimai",
    "Kainos istorija",
    "Pakeitimų istorija",
]


class AdPageCase(E2ETestCase):
    @classmethod
    def setUpClass(cls) -> None:
        # The dev server compiles the ad page on its first request, and support.py's warm-up
        # does not list it: that first compile can outlast the 20 s assertion wait.
        urllib.request.urlopen(f"{BASE}/listings/{api.listing_id(FARM)}", timeout=120).read()

    def open_ad(self, title_part: str) -> int:
        listing = self.api.listing_id(title_part)
        self.open(f"/listings/{listing}")
        expect(self.page.get_by_role("heading", level=1)).to_contain_text(title_part)
        # The sections below the facts load by themselves: wait until the last one is there.
        expect(self.page.get_by_role("heading", name="Pakeitimų istorija")).to_be_visible()
        return listing

    def card(self):  # the aside card of the ad (the list page's `card()` is something else)
        return self.page.locator("aside")

    def fact(self, label: str):
        """The value of one row of the facts list."""
        return self.page.locator(f"dt:text-is('{label}') + dd")

    def stage_cleanup(self, listing: int) -> None:
        self.addCleanup(self.api.mark, listing, stage=None, viewing_at=None, remind_at=None)

    def stored(self, listing: int) -> dict:
        return next(r for r in self.api.listings()["results"] if r["id"] == listing)


class AdPage(AdPageCase):
    def test_a_reserved_plot_shows_the_badge_and_its_land_facts(self):
        self.open_ad(PLOT)
        # One badge, in the card with the other status badges (the change log row below says
        # "Rezervuotas" too, as a field name, so the badge is looked up inside the card).
        expect(self.card().get_by_text("Rezervuotas", exact=True)).to_have_count(1)
        expect(self.fact("Paskirtis")).to_have_text("Namų valda")
        expect(self.fact("Komunikacijos")).to_have_text("Elektra")

    def test_an_ad_that_is_not_reserved_has_no_badge_and_no_empty_land_rows(self):
        self.open_ad(KURMAICIAI)
        expect(self.card().get_by_text("Rezervuotas", exact=True)).to_have_count(0)
        expect(self.page.locator("dt:text-is('Paskirtis')")).to_have_count(0)
        expect(self.page.locator("dt:text-is('Komunikacijos')")).to_have_count(0)

    def test_price_cuts_are_a_quiet_line_under_the_price(self):
        self.open_ad(VILNIAUS)
        cuts = self.card().get_by_text(re.compile(r"^Kaina mažinta 1 kartą, −7,4\s%"))
        expect(cuts).to_have_count(1)
        # An ad whose price never fell says nothing of the kind.
        self.open_ad(KURMAICIAI)
        expect(self.page.get_by_text("Kaina mažinta")).to_have_count(0)

    def test_sections_come_in_the_order_the_owner_decides_in(self):
        self.open_ad(VILNIAUS)
        # The price history keeps its own table; the change log is a list.
        headings = self.page.get_by_role("heading", level=2)
        expect(headings).to_have_text(H2_ORDER)
        table = self.page.get_by_role("table")
        expect(table.get_by_role("row")).to_have_count(3)  # header + the two price steps

    def test_the_change_log_lists_what_the_seller_changed(self):
        self.open_ad(KURMAICIAI)
        rows = (
            self.page.get_by_role("list")
            .filter(has=self.page.get_by_text("Nuotraukų skaičius"))
            .get_by_role("listitem")
        )
        expect(rows).to_have_count(2)
        expect(rows.filter(has_text="Nuotraukų skaičius")).to_contain_text(re.compile(r"2\s*→\s*3"))
        expect(rows.filter(has_text="Plotas")).to_contain_text(re.compile(r"80 m²\s*→\s*84 m²"))
        expect(rows.first.locator("time")).to_have_attribute("datetime", re.compile(r"^\d{4}-"))

    def test_the_change_log_of_the_reserved_plot_reads_ne_to_taip(self):
        self.open_ad(PLOT)
        row = self.page.get_by_role("listitem").filter(has_text="Rezervuotas")
        expect(row).to_have_count(1)
        expect(row).to_contain_text(re.compile(r"ne\s*→\s*taip"))

    def test_an_ad_without_changes_says_so_in_one_line(self):
        self.open_ad(VILNIAUS)
        expect(
            self.page.get_by_text("Nuskaitymai kitų pakeitimų, be kainos, nepastebėjo.")
        ).to_be_visible()
        expect(self.page.get_by_role("list").filter(has_text="Nuotraukų skaičius")).to_have_count(0)

    def test_market_context_and_similar_ads_render_their_sections(self):
        listing = self.open_ad(VILNIAUS)
        market = self.page.get_by_role("region", name="Kaina tarp panašių skelbimų")
        expect(market).to_be_visible()
        # A verdict, or the reason there is none: never an empty box and never a spinner left.
        expect(market).to_contain_text(
            re.compile(
                r"Pigiau už panašius|Panašiai kaip panašūs|Brangiau už panašius"
                r"|Nepakanka panašių skelbimų|Palyginti nepavyksta"
            )
        )
        similar = self.page.get_by_role("region", name="Panašūs skelbimai")
        expect(similar).to_be_visible()
        links = similar.get_by_role("link")
        if links.count():
            href = links.first.get_attribute("href")
            self.assertRegex(href, r"^/listings/\d+$")
            self.assertNotEqual(f"/listings/{listing}", href, "an ad is not its own similar ad")
        else:
            expect(similar).to_contain_text("Panašių skelbimų nerasta")

    def test_the_source_link_is_still_the_primary_action_and_opens_a_new_tab(self):
        self.open_ad(FARM)
        link = self.page.get_by_role("link", name=re.compile(r"^Atidaryti "))
        expect(link).to_have_count(1)
        expect(link).to_have_attribute("target", "_blank")
        expect(link).to_have_attribute("rel", re.compile("noopener"))
        expect(link).to_have_attribute("href", re.compile(r"^https://"))
        # It is the one filled button of the page: no other control is as loud.
        expect(
            self.page.locator("a.bg-brand-600:visible, button.bg-brand-600:visible")
        ).to_have_count(1)
        # And the card lists the same ad under its sources.
        sources = self.card().get_by_role("link", name=re.compile(r"\.lt"))
        expect(sources.first).to_have_attribute("target", "_blank")
        # Clicking really opens another tab (the seed's portal host answers a stub), and this
        # page stays where it is.
        here = self.page.url
        with self.page.expect_popup() as opened:
            link.click()
        self.assertIn("e2e.invalid", opened.value.url)
        opened.value.close()
        self.assertEqual(here, self.page.url)

    def test_the_print_link_goes_to_the_sheet_of_this_ad(self):
        listing = self.open_ad(FARM)
        link = self.card().get_by_role("link", name="Spausdinimo lapas")
        expect(link).to_have_attribute("href", f"/listings/{listing}/print")
        link.click()
        expect(self.page).to_have_url(re.compile(rf"/listings/{listing}/print$"))

    def test_the_compare_toggle_makes_the_tray_appear_and_clears_again(self):
        self.open_ad(FARM)
        tray_text = self.page.get_by_text(re.compile(r"^Palyginimui: \d"))
        expect(tray_text).to_have_count(0)
        toggle = self.card().get_by_role("button", name="Lyginti", exact=True)
        toggle.click()
        expect(self.card().get_by_role("button", name="Lyginama")).to_have_attribute(
            "aria-pressed", "true"
        )
        expect(tray_text).to_contain_text("Palyginimui: 1 skelbimas")
        expect(tray_text).to_contain_text("Reikia bent dviejų")
        # The tray survives a reload (it is kept in the browser), and clears again.
        self.page.reload(wait_until="networkidle")
        expect(tray_text).to_contain_text("Palyginimui: 1 skelbimas")
        self.page.get_by_role("button", name="Išvalyti", exact=True).click()
        expect(tray_text).to_have_count(0)
        expect(self.card().get_by_role("button", name="Lyginti", exact=True)).to_be_visible()


class MyProgressOnTheAdPage(AdPageCase):
    def test_a_stage_set_on_the_page_is_stored_and_survives_a_reload(self):
        listing = self.api.listing_id(FARM)
        self.stage_cleanup(listing)
        self.open_ad(FARM)
        select = self.page.get_by_label("Eigos etapas")
        expect(select).to_have_value("")
        select.select_option(label="Derybos")
        expect(self.toast("Įtraukta į eigą: „Derybos“")).to_be_visible()
        self.assertEqual(
            [listing], [r["id"] for r in self.api.listings(stage="negotiating")["results"]]
        )
        # The select follows the saved mark without a reload ...
        expect(select).to_have_value("negotiating")
        self.page.reload(wait_until="networkidle")
        # ... and after one.
        expect(self.page.get_by_label("Eigos etapas")).to_have_value("negotiating")
        expect(self.page.get_by_role("link", name="Visa eiga")).to_have_attribute(
            "href", "/progress"
        )

    def test_undo_on_the_toast_puts_the_stage_back(self):
        listing = self.api.listing_id(FARM)
        self.stage_cleanup(listing)
        self.open_ad(FARM)
        select = self.page.get_by_label("Eigos etapas")
        select.select_option(label="Skambinti")
        expect(select).to_have_value("call")
        self.page.get_by_role("button", name="Atšaukti").click()
        expect(select).to_have_value("")
        self.assertEqual("", self.stored(listing)["stage"])

    def test_a_viewing_date_can_be_set_and_cleared(self):
        listing = self.api.listing_id(FARM)
        self.stage_cleanup(listing)
        self.open_ad(FARM)
        field = self.page.get_by_label("Apžiūra", exact=True)
        day = date.today() + timedelta(days=3)
        field.fill(f"{day.isoformat()}T10:30")
        expect(self.toast("Apžiūra:")).to_be_visible()
        saved = self.stored(listing)["viewing_at"]
        self.assertIsNotNone(saved)
        instant = datetime.fromisoformat(saved.replace("Z", "+00:00"))
        # Entered as Lithuanian time (UTC+2 or +3): 10:30 there is 08:30 or 07:30 UTC.
        self.assertIn(instant.astimezone(timezone.utc).strftime("%H:%M"), ("08:30", "07:30"))

        self.page.reload(wait_until="networkidle")
        expect(self.page.get_by_label("Apžiūra", exact=True)).to_have_value(
            f"{day.isoformat()}T10:30"
        )

        self.page.get_by_role("button", name="Išvalyti apžiūros laiką").click()
        expect(self.page.get_by_label("Apžiūra", exact=True)).to_have_value("")
        self.assertIsNone(self.stored(listing)["viewing_at"])

    def test_a_reminder_day_can_be_set_and_cleared(self):
        listing = self.api.listing_id(FARM)
        self.stage_cleanup(listing)
        self.open_ad(FARM)
        day = date.today() + timedelta(days=5)
        self.page.get_by_label("Priminti", exact=True).fill(day.isoformat())
        expect(self.toast("Priminimas:")).to_be_visible()
        self.assertEqual(day.isoformat(), self.stored(listing)["remind_at"])
        self.page.get_by_role("button", name="Išvalyti priminimo dieną").click()
        expect(self.page.get_by_label("Priminti", exact=True)).to_have_value("")
        self.assertIsNone(self.stored(listing)["remind_at"])


class AdPageActions(AdPageCase):
    """Slėpti and Atmesti on the ad page, the same actions (and toasts) as on a list card."""

    def put_back(self, listing: int) -> None:
        self.addCleanup(self.api.mark, listing, hidden=False, stage=None)

    def test_hide_is_stored_and_the_toast_undoes_it(self):
        listing = self.api.listing_id(FARM)
        self.put_back(listing)
        self.open_ad(FARM)
        self.assertIsNone(self.api.get(f"/listings/{listing}")["hidden_at"])
        self.card().get_by_role("button", name="Slėpti", exact=True).click()
        expect(self.toast("Paslėpta")).to_be_visible()
        self.assertIsNotNone(self.api.get(f"/listings/{listing}")["hidden_at"])
        # The page follows at once: the button now offers the way back and the badge shows.
        expect(self.card().get_by_role("button", name="Rodyti", exact=True)).to_be_visible()
        expect(self.card().get_by_text("Paslėptas", exact=True)).to_be_visible()
        self.page.get_by_role("button", name="Atšaukti").click()
        expect(self.card().get_by_role("button", name="Slėpti", exact=True)).to_be_visible()
        self.assertIsNone(self.api.get(f"/listings/{listing}")["hidden_at"])
        # Nothing was deleted: the ad is still there after a reload.
        self.page.reload(wait_until="networkidle")
        expect(self.page.get_by_role("heading", level=1)).to_contain_text(FARM)

    def test_reject_is_stored_moves_the_stage_and_the_toast_undoes_it(self):
        listing = self.api.listing_id(FARM)
        self.put_back(listing)
        self.open_ad(FARM)
        select = self.page.get_by_label("Eigos etapas")
        self.card().get_by_role("button", name="Atmesti", exact=True).click()
        expect(self.toast("Atmesta")).to_be_visible()
        self.assertEqual("rejected", self.api.get(f"/listings/{listing}")["stage"])
        expect(select).to_have_value("rejected")
        expect(self.card().get_by_role("button", name="Grąžinti", exact=True)).to_be_visible()
        self.page.get_by_role("button", name="Atšaukti").click()
        expect(select).to_have_value("")
        expect(self.card().get_by_role("button", name="Atmesti", exact=True)).to_be_visible()
        self.assertEqual("", self.api.get(f"/listings/{listing}")["stage"])

    def test_a_refused_save_changes_nothing_and_says_so(self):
        listing = self.api.listing_id(FARM)
        self.put_back(listing)
        self.open_ad(FARM)
        self.expect_api_error(500, f"/api/me/listings/{listing}/mark")
        self.page.route(
            f"**/api/me/listings/{listing}/mark",
            lambda route: route.fulfill(status=500, json={"detail": "boom"}),
        )
        self.card().get_by_role("button", name="Slėpti", exact=True).click()
        expect(self.toast("Nepavyko pakeisti")).to_be_visible()
        expect(self.card().get_by_role("button", name="Slėpti", exact=True)).to_be_visible()
        self.assertIsNone(self.api.get(f"/listings/{listing}")["hidden_at"])

    def test_a_refused_stage_rolls_the_select_back_and_says_so(self):
        listing = self.api.listing_id(FARM)
        self.put_back(listing)
        self.open_ad(FARM)
        select = self.page.get_by_label("Eigos etapas")
        self.expect_api_error(500, f"/api/me/listings/{listing}/mark")
        self.page.route(
            f"**/api/me/listings/{listing}/mark",
            lambda route: route.fulfill(status=500, json={"detail": "boom"}),
        )
        select.select_option(label="Derybos")
        expect(self.toast("Nepavyko pakeisti eigos")).to_be_visible()
        expect(select).to_have_value("")
        self.assertEqual("", self.api.get(f"/listings/{listing}")["stage"])

    def test_a_refused_favourite_rolls_the_star_back_and_says_so(self):
        listing = self.api.listing_id(FARM)
        self.addCleanup(self.api.mark, listing, is_favourite=False)
        self.open_ad(FARM)
        star = self.card().get_by_role("button", name="Pamėgti")
        expect(star).to_have_attribute("aria-pressed", "false")
        self.expect_api_error(500, f"/api/me/listings/{listing}/mark")
        self.page.route(
            f"**/api/me/listings/{listing}/mark",
            lambda route: route.fulfill(status=500, json={"detail": "boom"}),
        )
        star.click()
        expect(self.toast("Nepavyko pakeisti mėgstamo")).to_be_visible()
        expect(self.card().get_by_role("button", name="Pamėgti")).to_have_attribute(
            "aria-pressed", "false"
        )
        self.assertFalse(self.api.get(f"/listings/{listing}")["is_favourite"])

    def test_the_note_has_one_way_in(self):
        self.open_ad(FARM)
        card = self.card()
        # No second "Pastaba" / "Keisti pastabą" button next to the actions.
        expect(card.get_by_role("button", name="Pastaba", exact=True)).to_have_count(0)
        expect(card.get_by_role("button", name="Keisti pastabą")).to_have_count(0)
        write = card.get_by_role("button", name="Rašyti", exact=True)
        # The one way in is a touch target: at least 40 px wide and high.
        box = write.bounding_box()
        self.assertGreaterEqual(box["width"], 40, "the note link is too narrow to touch")
        self.assertGreaterEqual(box["height"], 40, "the note link is too short to touch")
        write.click()
        expect(self.page.get_by_role("dialog", name="Pastaba")).to_be_visible()

    def test_undo_after_opening_another_ad_does_not_paint_the_old_mark_on_it(self):
        farm = self.api.listing_id(FARM)
        plot = self.api.listing_id(PLOT)
        self.put_back(farm)
        # The second ad is hidden already, so a stray "not hidden" mark painted on it would show.
        self.put_back(plot)
        self.api.mark(plot, hidden=True)
        self.open_ad(FARM)
        self.card().get_by_role("button", name="Slėpti", exact=True).click()
        expect(self.toast("Paslėpta")).to_be_visible()
        self.assertIsNotNone(self.api.get(f"/listings/{farm}")["hidden_at"])
        # Another ad opens on the same page component (a similar ad's link does exactly this):
        # a link added to the page is followed by SvelteKit's router, not by a reload.
        self.page.evaluate(
            "id => { const a = document.createElement('a'); a.href = `/listings/${id}`;"
            " a.id = 'to-other-ad'; a.textContent = 'x'; document.body.append(a); }",
            plot,
        )
        self.page.locator("#to-other-ad").click()
        expect(self.page.get_by_role("heading", level=1)).to_contain_text(PLOT)
        self.page.get_by_role("button", name="Atšaukti").click()
        # The server put the first ad back ...
        self.retry(
            lambda: self.assertIsNone(self.api.get(f"/listings/{farm}")["hidden_at"]),
            "the undo never reached the server",
        )
        # ... and the ad on screen is still the plot, as it was: hidden (it offers "Rodyti").
        # (A wrong paint would land just after the response: give it the time to show.)
        self.page.wait_for_timeout(600)
        expect(self.card().get_by_role("button", name="Rodyti", exact=True)).to_be_visible()
        expect(self.card().get_by_role("button", name="Slėpti", exact=True)).to_have_count(0)
        self.assertIsNotNone(self.api.get(f"/listings/{plot}")["hidden_at"])


class AdPageOnAPhone(AdPageCase):
    viewport = PHONE

    def test_nothing_scrolls_sideways_and_the_price_comes_before_the_text(self):
        listing = self.api.listing_id(KURMAICIAI)
        self.stage_cleanup(listing)
        self.api.mark(listing, stage="viewing_planned")
        self.open_ad(KURMAICIAI)
        # Wait for the lazy sections so the width is measured with everything on the page.
        expect(self.page.get_by_role("region", name="Kaina tarp panašių skelbimų")).to_be_visible()
        expect(self.page.get_by_role("region", name="Panašūs skelbimai")).to_be_visible()
        widths = self.page.evaluate(
            "({doc: document.documentElement.scrollWidth, body: document.body.scrollWidth,"
            " view: window.innerWidth})"
        )
        self.assertEqual(PHONE["width"], widths["view"])
        self.assertLessEqual(widths["doc"], widths["view"], f"the page scrolls sideways {widths}")
        self.assertLessEqual(widths["body"], widths["view"], f"the body scrolls sideways {widths}")
        # Stacked: photos, then the card with the price, then the description.
        price = self.page.get_by_text("72 000", exact=False).first.bounding_box()["y"]
        text = self.page.get_by_role("heading", name="Aprašymas").bounding_box()["y"]
        self.assertLess(price, text, "the price should come before the description on a phone")

    def test_the_reserved_plot_and_the_tray_fit_a_phone(self):
        self.open_ad(PLOT)
        self.card().get_by_role("button", name="Lyginti", exact=True).click()
        tray = self.page.get_by_text(re.compile(r"^Palyginimui: 1"))
        expect(tray).to_be_visible()
        overflow = self.page.evaluate(
            "document.documentElement.scrollWidth - document.documentElement.clientWidth"
        )
        self.assertLessEqual(overflow, 0, "the page scrolls sideways at 390 px")
        # The tray is pinned to the bottom edge of the viewport while the page scrolls.
        box = self.page.get_by_role("button", name="Išvalyti", exact=True).bounding_box()
        self.assertGreater(box["y"] + box["height"], PHONE["height"] - 80)
        self.page.get_by_role("button", name="Išvalyti", exact=True).click()


class AdPageLateAnswers(AdPageCase):
    """The page component is reused when another ad opens (a similar ad's link does this). An
    answer for the ad he has left must not be painted on the one he is on."""

    def follow(self, href: str) -> None:
        """Click a link the router follows, so the page component is reused (not reloaded)."""
        self.page.evaluate(
            """href => { document.querySelectorAll('#follow-me').forEach(e => e.remove());
                const a = document.createElement('a'); a.href = href; a.id = 'follow-me';
                a.textContent = 'x'; document.body.append(a); }""",
            href,
        )
        self.page.locator("#follow-me").click()

    def hold(self, listing: int, method: str) -> list:
        """Hold every `method` request of this ad's mark (PUT) or detail (GET) until released."""
        held: list = []
        if method == "PUT":
            path = f"**/api/me/listings/{listing}/mark"
        else:
            path = f"**/api/listings/{listing}"

        def handler(route) -> None:
            if route.request.method == method:
                held.append(route)
            else:
                route.fallback()

        self.page.route(path, handler)
        return held

    def test_a_stage_answered_after_another_ad_opened_is_not_painted_on_it(self):
        farm = self.api.listing_id(FARM)
        plot = self.api.listing_id(PLOT)
        self.stage_cleanup(farm)
        self.stage_cleanup(plot)
        self.open_ad(FARM)
        held = self.hold(farm, "PUT")
        self.page.get_by_label("Eigos etapas").select_option(label="Derybos")
        self.retry(lambda: self.assertEqual(1, len(held)), "the stage save reaching the page")
        self.follow(f"/listings/{plot}")
        expect(self.page.get_by_role("heading", level=1)).to_contain_text(PLOT)
        expect(self.page.get_by_label("Eigos etapas")).to_have_value("")
        held[0].continue_()  # now the farm's stage is answered
        expect(self.toast("Įtraukta į eigą: „Derybos“")).to_be_visible()
        self.page.wait_for_timeout(300)
        # The plot shows none of the farm's stage; the server holds it on the farm only.
        expect(self.page.get_by_label("Eigos etapas")).to_have_value("")
        self.assertEqual("negotiating", self.stored(farm)["stage"])
        self.assertEqual("", self.stored(plot)["stage"])

    def test_undo_of_a_stage_after_another_ad_opened_goes_to_the_ad_that_was_saved(self):
        farm = self.api.listing_id(FARM)
        plot = self.api.listing_id(PLOT)
        self.stage_cleanup(farm)
        self.stage_cleanup(plot)
        self.open_ad(FARM)
        self.page.get_by_label("Eigos etapas").select_option(label="Skambinti")
        expect(self.toast("Įtraukta į eigą: „Skambinti“")).to_be_visible()
        self.follow(f"/listings/{plot}")
        expect(self.page.get_by_role("heading", level=1)).to_contain_text(PLOT)
        self.page.get_by_role("button", name="Atšaukti").click()
        expect(self.toast("Grąžinta, kaip buvo")).to_be_visible()
        self.page.wait_for_timeout(300)
        # The undo reached the farm (stage back to none) and left the plot alone.
        self.assertEqual("", self.stored(farm)["stage"])
        self.assertEqual("", self.stored(plot)["stage"])
        expect(self.page.get_by_label("Eigos etapas")).to_have_value("")
        expect(self.page.get_by_role("heading", level=1)).to_contain_text(PLOT)

    def test_a_slow_load_of_an_ad_he_left_is_dropped(self):
        plot = self.api.listing_id(PLOT)
        kurmaiciai = self.api.listing_id(KURMAICIAI)
        self.open_ad(FARM)
        held = self.hold(plot, "GET")
        self.follow(f"/listings/{plot}")  # its load is held
        self.retry(lambda: self.assertEqual(1, len(held)), "the load of the plot reaching the page")
        self.follow(f"/listings/{kurmaiciai}")  # the next ad answers at once
        expect(self.page.get_by_role("heading", level=1)).to_contain_text("Kurmaičiuose")
        # The late answer arrives; wait until the page has dealt with it (the response is done,
        # the network quiet, two frames drawn) before judging that nothing changed.
        with self.page.expect_response(lambda r: r.url.endswith(f"/api/listings/{plot}")):
            held[0].continue_()
        self.page.wait_for_load_state("networkidle")
        self.page.evaluate(
            "() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))"
        )
        expect(self.page.get_by_role("heading", level=1)).to_contain_text("Kurmaičiuose")
        self.assertIn(str(kurmaiciai), self.page.url)
        self.assertNotIn("Jakubavų", self.page.get_by_role("heading", level=1).inner_text())
