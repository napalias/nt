"""Unsaved edits are not thrown away without a word: /settings, /filters (a new or an edited
filter) and /keywords (an open rule form). Leaving the page inside the app, or opening a second
rule form over a changed one, asks first; reloading or closing the tab raises the browser's own
prompt. With nothing changed nothing asks.

Tests that need a saved filter make one through the API and switch it off afterwards (filters
are never deleted). `wt.sh e2e` reseeds the private database on every run, so test_filters'
"no filters yet" start is not disturbed."""

import re
import time

from support import E2ETestCase, expect

ASK = "Atmesti neišsaugotus pakeitimus?"


class _Asks:
    def asked(self):
        return self.page.get_by_role("dialog", name=ASK)

    def stay(self) -> None:
        self.asked().get_by_role("button", name="Grįžti prie redagavimo").click()
        expect(self.asked()).to_have_count(0)

    def leave(self) -> None:
        self.asked().get_by_role("button", name="Atmesti pakeitimus").click()
        expect(self.asked()).to_have_count(0)

    def nav(self, label: str):
        """A link of the top menu (the primary ones, or the "Daugiau" ones when they fit)."""
        return self.page.get_by_role("banner").get_by_role("link", name=label, exact=True).first

    def browser_prompt_is_armed(self) -> bool:
        """True when closing or reloading the tab would raise the browser's own prompt."""
        return self.page.evaluate(
            """() => {
                const event = new Event('beforeunload', { cancelable: true });
                window.dispatchEvent(event);
                return event.defaultPrevented;
            }"""
        )


class SettingsUnsaved(_Asks, E2ETestCase):
    def setUp(self) -> None:
        super().setUp()
        self.addCleanup(self.api.call, "PATCH", "/me/settings", {"default_dislike_radius_m": 3000})
        self.open("/settings")
        self.radius = self.page.get_by_role("spinbutton", name="Spindulys")
        expect(self.radius).to_have_value("3")

    def test_leaving_with_a_changed_form_asks_and_staying_keeps_the_edit(self):
        self.radius.fill("5")
        self.nav("Skelbimai").click()
        expect(self.asked()).to_be_visible()
        expect(self.page).to_have_url(re.compile(r"/settings$"))
        self.stay()
        expect(self.page).to_have_url(re.compile(r"/settings$"))
        expect(self.radius).to_have_value("5")
        expect(self.page.get_by_text("Yra neišsaugotų pakeitimų.")).to_be_visible()

    def test_agreeing_leaves_and_nothing_was_saved(self):
        self.radius.fill("5")
        self.nav("Skelbimai").click()
        expect(self.asked()).to_be_visible()
        self.leave()
        expect(self.page).to_have_url(re.compile(r"/listings"))
        self.assertEqual(3000, self.api.get("/me/settings")["default_dislike_radius_m"])

    def test_the_browser_back_button_asks_too(self):
        # Arrive from another page by a link the router follows (not a reload), so Back is a
        # step inside the app.
        self.open("/keywords")
        self.page.evaluate(
            """() => { const a = document.createElement('a'); a.href = '/settings';
                a.id = 'to-settings'; a.textContent = 'x'; document.body.append(a); }"""
        )
        self.page.locator("#to-settings").click()
        expect(self.page).to_have_url(re.compile(r"/settings$"))
        self.radius = self.page.get_by_role("spinbutton", name="Spindulys")
        self.radius.fill("5")
        self.page.go_back()
        expect(self.asked()).to_be_visible()
        expect(self.page).to_have_url(re.compile(r"/settings$"))
        self.stay()

    def test_nothing_changed_nothing_asks(self):
        self.assertFalse(self.browser_prompt_is_armed())
        self.nav("Skelbimai").click()
        expect(self.page).to_have_url(re.compile(r"/listings"))

    def test_a_changed_form_arms_the_browsers_own_prompt_and_a_saved_one_does_not(self):
        self.radius.fill("5")
        self.assertTrue(self.browser_prompt_is_armed())
        self.page.get_by_role("button", name="Išsaugoti", exact=True).click()
        expect(self.toast(re.compile(r"Išsaugota: numatytasis spindulys 5 km"))).to_be_visible()
        self.assertFalse(self.browser_prompt_is_armed())
        # A saved form leaves without a question.
        self.nav("Skelbimai").click()
        expect(self.page).to_have_url(re.compile(r"/listings"))

    def test_closing_the_tab_with_a_changed_form_raises_the_browsers_prompt(self):
        prompts: list[str] = []

        def on_dialog(dialog) -> None:
            prompts.append(dialog.type)
            dialog.dismiss()  # "stay on this page"

        self.page.on("dialog", on_dialog)
        # Chromium raises the prompt only for a page the owner has acted on: type like him.
        self.radius.click()
        self.page.keyboard.press("ControlOrMeta+A")
        self.page.keyboard.type("5")
        expect(self.page.get_by_text("Yra neišsaugotų pakeitimų.")).to_be_visible()
        # The prompt arrives a moment after close() returns: wait for it, not for a time.
        with self.page.expect_event("dialog"):
            self.page.close(run_before_unload=True)
        self.assertEqual(["beforeunload"], prompts)
        self.assertFalse(self.page.is_closed())

    def test_a_change_put_back_by_hand_is_not_a_change(self):
        self.radius.fill("5")
        self.radius.fill("3")
        self.assertFalse(self.browser_prompt_is_armed())

    def test_the_page_description_names_every_section(self):
        # The page has five sections: radius, home point, distance limit, digest, phones.
        description = self.page.locator("h1 + p").inner_text().lower()
        for word in ("spindulys", "namų taškas", "atstumo", "suvestinė", "telefon"):
            self.assertIn(word, description)


class FilterUnsaved(_Asks, E2ETestCase):
    def test_a_half_filled_new_filter_asks_before_the_back_link_leaves(self):
        before = len(self.api.get("/searches?include_inactive=true"))
        self.open("/filters?new")
        self.page.get_by_label("Pavadinimas").fill("Pusė filtro")
        self.page.get_by_role("link", name="Visi filtrai").click()
        expect(self.asked()).to_be_visible()
        expect(self.page).to_have_url(re.compile(r"/filters\?new$"))
        self.stay()
        expect(self.page.get_by_label("Pavadinimas")).to_have_value("Pusė filtro")
        self.assertTrue(self.browser_prompt_is_armed())
        self.page.get_by_role("link", name="Visi filtrai").click()
        self.leave()
        expect(self.page).to_have_url(re.compile(r"/filters$"))
        self.assertEqual(before, len(self.api.get("/searches?include_inactive=true")))

    def test_the_cancel_button_closes_the_filter_form_without_asking(self):
        # "Atšaukti" is the owner saying discard: no second question, changed or not.
        before = len(self.api.get("/searches?include_inactive=true"))
        self.open("/filters?new")
        self.assertFalse(self.browser_prompt_is_armed())
        self.page.get_by_role("button", name="Atšaukti").click()
        expect(self.page).to_have_url(re.compile(r"/filters$"))
        self.page.get_by_role("link", name="Naujas filtras").first.click()
        expect(self.page).to_have_url(re.compile(r"/filters\?new$"))
        self.page.get_by_label("Pavadinimas").fill("x")
        self.assertTrue(self.browser_prompt_is_armed())
        self.page.get_by_role("button", name="Atšaukti").click()
        expect(self.page).to_have_url(re.compile(r"/filters$"))
        expect(self.asked()).to_have_count(0)
        self.assertEqual(before, len(self.api.get("/searches?include_inactive=true")))

    def test_editing_a_saved_filter_asks_only_after_a_change(self):
        name = f"E2E redaguojamas {int(time.time())}"
        made = self.api.call("POST", "/searches", {"name": name})
        self.addCleanup(self.api.call, "PATCH", f"/searches/{made['id']}", {"is_active": False})
        self.open(f"/filters?edit={made['id']}")
        expect(self.page.get_by_label("Pavadinimas")).to_have_value(name)
        self.assertFalse(self.browser_prompt_is_armed())
        self.page.get_by_role("link", name="Visi filtrai").click()
        expect(self.page).to_have_url(re.compile(r"/filters$"))

        self.open(f"/filters?edit={made['id']}")
        self.page.get_by_label("Pavadinimas").fill(name + " 2")
        self.page.get_by_role("link", name="Visi filtrai").click()
        expect(self.asked()).to_be_visible()
        self.stay()
        # Put the name back by hand: nothing to lose, nothing asks.
        self.page.get_by_label("Pavadinimas").fill(name)
        self.assertFalse(self.browser_prompt_is_armed())
        self.page.get_by_role("link", name="Visi filtrai").click()
        expect(self.page).to_have_url(re.compile(r"/filters$"))

    def test_saving_a_filter_leaves_without_a_question(self):
        name = f"E2E išsaugotas {int(time.time())}"
        self.open("/filters?new")
        self.page.get_by_label("Pavadinimas").fill(name)
        self.page.get_by_role("button", name="Išsaugoti filtrą").click()
        expect(self.toast("Filtras išsaugotas")).to_be_visible()
        expect(self.page).to_have_url(re.compile(r"/filters$"))
        expect(self.asked()).to_have_count(0)
        for found in self.api.get("/searches?include_inactive=true"):
            if found["name"] == name:
                self.addCleanup(
                    self.api.call, "PATCH", f"/searches/{found['id']}", {"is_active": False}
                )


class KeywordUnsaved(_Asks, E2ETestCase):
    SEEDED = "Miškas šalia"

    def edit_button(self, label: str):
        row = self.page.get_by_role("listitem").filter(
            has=self.page.get_by_role("heading", name=label)
        )
        return row.get_by_role("button", name="Redaguoti")

    def test_a_second_edit_button_over_a_changed_form_asks(self):
        self.open("/keywords")
        self.page.get_by_role("button", name="Nauja taisyklė").click()
        self.page.get_by_label("Pavadinimas").fill("Pusė taisyklės")
        self.edit_button(self.SEEDED).click()
        expect(self.asked()).to_be_visible()
        # The new form is still there, with its text.
        expect(self.page.get_by_label("Pavadinimas")).to_have_value("Pusė taisyklės")
        self.stay()
        expect(self.page.get_by_label("Pavadinimas")).to_have_value("Pusė taisyklės")
        self.edit_button(self.SEEDED).click()
        self.leave()
        # Now the seeded rule's form is open, not the new one.
        expect(self.page.get_by_role("heading", name="Redaguoti taisyklę")).to_be_visible()
        expect(self.page.get_by_label("Pavadinimas")).to_have_value(self.SEEDED)

    def test_a_second_edit_button_over_an_untouched_form_just_switches(self):
        self.open("/keywords")
        self.edit_button(self.SEEDED).click()
        expect(self.page.get_by_role("heading", name="Redaguoti taisyklę")).to_be_visible()
        self.assertFalse(self.browser_prompt_is_armed())
        self.page.get_by_role("button", name="Atšaukti").click()
        expect(self.page.get_by_role("heading", name="Redaguoti taisyklę")).to_have_count(0)
        self.page.get_by_role("button", name="Nauja taisyklė").click()
        expect(self.page.get_by_role("heading", name="Nauja taisyklė", level=2)).to_be_visible()
        # An empty new form is nothing to lose: the edit button swaps it at once.
        self.edit_button(self.SEEDED).click()
        expect(self.asked()).to_have_count(0)
        expect(self.page.get_by_label("Pavadinimas")).to_have_value(self.SEEDED)

    def test_leaving_the_page_with_a_changed_rule_form_asks(self):
        self.open("/keywords")
        self.edit_button(self.SEEDED).click()
        stems = self.page.get_by_label("Žodžių kamienai")
        stems.fill("ežer")
        stems.press("Enter")
        self.assertTrue(self.browser_prompt_is_armed())
        self.nav("Skelbimai").click()
        expect(self.asked()).to_be_visible()
        expect(self.page).to_have_url(re.compile(r"/keywords$"))
        self.stay()
        expect(self.page.get_by_role("button", name="Pašalinti „ežer“")).to_be_visible()
        self.nav("Skelbimai").click()
        self.leave()
        expect(self.page).to_have_url(re.compile(r"/listings"))
        # Nothing was saved: the seeded rule keeps its one stem.
        rule = next(
            r for r in self.api.get("/keywords/?include_inactive=true") if r["label"] == self.SEEDED
        )
        self.assertNotIn("ezer", rule["terms"])

    def test_the_cancel_button_closes_a_changed_rule_form_without_asking(self):
        self.open("/keywords")
        self.edit_button(self.SEEDED).click()
        stems = self.page.get_by_label("Žodžių kamienai")
        stems.fill("ežer")
        stems.press("Enter")
        self.assertTrue(self.browser_prompt_is_armed())
        self.page.get_by_role("button", name="Atšaukti").click()
        expect(self.page.get_by_role("heading", name="Redaguoti taisyklę")).to_have_count(0)
        expect(self.asked()).to_have_count(0)
        self.assertFalse(self.browser_prompt_is_armed())
        rule = next(
            r for r in self.api.get("/keywords/?include_inactive=true") if r["label"] == self.SEEDED
        )
        self.assertNotIn("ezer", rule["terms"])

    def test_a_saved_rule_form_does_not_ask_when_the_page_is_left(self):
        label = f"Šulinys išsaugotas {int(time.time())}"
        self.open("/keywords")
        self.page.get_by_role("button", name="Nauja taisyklė").click()
        self.page.get_by_label("Pavadinimas").fill(label)
        stems = self.page.get_by_label("Žodžių kamienai")
        stems.fill("zzqxw")
        stems.press("Enter")
        self.assertTrue(self.browser_prompt_is_armed())
        self.page.get_by_role("button", name="Išsaugoti taisyklę").click()
        expect(self.toast("Taisyklė išsaugota")).to_be_visible()
        for rule in self.api.get("/keywords/?include_inactive=true"):
            if rule["label"] == label:  # rules are never deleted: switch it off
                self.addCleanup(
                    self.api.call, "PATCH", f"/keywords/{rule['id']}", {"is_active": False}
                )
        self.assertFalse(self.browser_prompt_is_armed())
        self.nav("Skelbimai").click()
        expect(self.page).to_have_url(re.compile(r"/listings"))
        expect(self.asked()).to_have_count(0)


class GuardNavigation(_Asks, E2ETestCase):
    """What confirming the question does to the history and to links that leave the app."""

    def follow(self, href: str) -> None:
        """Click a link the SvelteKit router follows (not a reload), so Back and Forward are
        steps inside the app."""
        self.page.evaluate(
            """href => { document.querySelectorAll('#follow-me').forEach(e => e.remove());
                const a = document.createElement('a'); a.href = href;
                a.id = 'follow-me'; a.textContent = 'x'; document.body.append(a); }""",
            href,
        )
        self.page.locator("#follow-me").click()

    def radius(self):
        return self.page.get_by_role("spinbutton", name="Spindulys")

    def rendered(self, title: str) -> None:
        """The page the URL names is on screen. The address changes before the router has built
        the page, and a Back sent in between is taken for a step back to the old page."""
        expect(self.page.get_by_role("heading", name=title, level=1)).to_be_visible()
        self.page.wait_for_load_state("networkidle")

    def test_confirming_back_goes_back_one_step_not_forward_to_a_copy(self):
        self.open("/listings")
        self.follow("/keywords")
        expect(self.page).to_have_url(re.compile(r"/keywords$"))
        self.follow("/settings")
        expect(self.page).to_have_url(re.compile(r"/settings$"))
        self.radius().fill("5")
        self.page.go_back()
        expect(self.asked()).to_be_visible()
        self.leave()
        expect(self.page).to_have_url(re.compile(r"/keywords$"))
        self.rendered("Raktažodžiai")
        # One more Back lands on the page before /keywords, not on /settings again.
        self.page.go_back()
        expect(self.page).to_have_url(re.compile(r"/listings"))
        self.assertEqual(3000, self.api.get("/me/settings")["default_dislike_radius_m"])

    def test_confirming_forward_goes_forward_and_the_history_stays_whole(self):
        self.open("/listings")
        self.follow("/settings")
        expect(self.page).to_have_url(re.compile(r"/settings$"))
        self.follow("/keywords")
        expect(self.page).to_have_url(re.compile(r"/keywords$"))
        self.page.go_back()
        expect(self.page).to_have_url(re.compile(r"/settings$"))
        self.radius().fill("5")
        self.page.go_forward()
        expect(self.asked()).to_be_visible()
        expect(self.page).to_have_url(re.compile(r"/settings$"))
        self.leave()
        expect(self.page).to_have_url(re.compile(r"/keywords$"))
        self.rendered("Raktažodžiai")
        self.page.go_back()
        expect(self.page).to_have_url(re.compile(r"/settings$"))
        # The page is whole again (its form loaded, and the discarded edit did not come back)
        # before the next step: a Back sent into a half-built page is lost on a loaded machine.
        expect(self.radius()).to_have_value("3")
        self.page.wait_for_load_state("networkidle")
        self.page.go_back()
        expect(self.page).to_have_url(re.compile(r"/listings"))

    def test_confirming_on_a_link_to_another_site_leaves_with_no_second_prompt(self):
        away = "https://example.invalid/away"
        # The harness fails a test that reaches an outside host: answer the navigation here.
        self.page.route(
            away,
            lambda route: route.fulfill(
                status=200, content_type="text/html", body="<html><body>left</body></html>"
            ),
        )
        prompts: list[str] = []
        self.page.on("dialog", lambda dialog: (prompts.append(dialog.type), dialog.accept()))
        self.open("/settings")
        self.radius().fill("5")
        self.follow(away)
        expect(self.asked()).to_be_visible()
        expect(self.page).to_have_url(re.compile(r"/settings$"))
        self.leave()
        expect(self.page).to_have_url(away)
        self.assertEqual([], prompts, "the browser asked a second time")
        self.assertEqual(3000, self.api.get("/me/settings")["default_dislike_radius_m"])

    def test_a_link_to_the_page_he_is_on_does_not_ask(self):
        self.open("/settings")
        self.radius().fill("5")
        self.follow("/settings")
        # Not a fixed wait: the network is quiet and two frames have drawn, so the click has been
        # handled and the router has had its say before "no dialog" is judged.
        self.page.wait_for_load_state("networkidle")
        self.page.evaluate(
            "() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))"
        )
        expect(self.asked()).to_have_count(0)
        expect(self.page).to_have_url(re.compile(r"/settings$"))
        expect(self.radius()).to_have_value("5")  # nothing was thrown away either
