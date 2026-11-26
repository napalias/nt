"""/activity ("Veikla"): what runs, what needs the owner, what got done, and the live browser.

The private app has no live browser (scripts/wt.sh gives it a Celery broker no worker reads),
so these are the states that need none: the offline line, the attention item's buttons, the
finished runs. Nothing here resolves or opens anything: the seed's one attention item stays
open for test_scans."""

import re

from support import PHONE, E2ETestCase, expect


class Activity(E2ETestCase):
    def live_card(self):
        return self.page.get_by_role("region", name="Gyva naršyklė")

    def test_the_live_browser_says_it_is_not_running(self):
        self.open("/activity")
        expect(self.page.get_by_role("heading", name="Veikla", level=1)).to_be_visible()
        card = self.live_card()
        expect(card.get_by_test_id("live-state")).to_have_text(
            "Neprieinama: paleiskite pnpm restart"
        )
        # No screen and no connection while it is not there.
        expect(card.get_by_role("button", name="Rodyti ekraną")).to_have_count(0)
        expect(card.get_by_role("region", name="Naršyklės ekranas")).to_have_count(0)
        # The open form is there, its button off: nothing can be opened now.
        expect(card.get_by_label("Šaltinis")).to_be_visible()
        card.get_by_label("Šaltinis").select_option(label="Skelbiu.lt")
        expect(card.get_by_text("Be adreso atsidarys skelbiu.lt pradinis puslapis")).to_be_visible()
        expect(card.get_by_role("button", name="Atidaryti naršyklę")).to_be_disabled()
        self.assertFalse(self.api.get("/live-browser/")["available"])

    def test_the_attention_item_offers_the_browser_and_solved(self):
        if not self.api.get("/attention/?status=open"):
            self.fail("no open attention item: run `bash scripts/wt.sh e2e seed`")
        self.open("/activity")
        section = self.page.get_by_role("region", name=re.compile(r"^Reikia jūsų"))
        expect(section).to_contain_text("1")
        item = section.get_by_role("listitem").filter(
            has=self.page.get_by_role("heading", name="Capital.lt")
        )
        expect(item).to_contain_text("Nuskaitymas nerado daugumos skelbimų")
        expect(item).to_contain_text("nerado 9 iš 12 aktyvių skelbimų")
        browser = item.get_by_role("button", name="Spręsti naršyklėje")
        expect(browser).to_be_visible()
        expect(browser).to_be_disabled()  # the live browser is not running
        expect(item.get_by_text("Gyva naršyklė neprieinama")).to_be_visible()
        expect(item.get_by_role("button", name="Išspręsta")).to_be_enabled()
        # The page it would open: the item's own address is not on capital.lt's site.
        row = next(
            r for r in self.api.get("/activity/")["attention_open"] if r["spider"] == "capital"
        )
        self.assertTrue(row["browser_url"].startswith("https://www.capital.lt/"))

    def test_finished_runs_are_listed_and_link_to_their_detail(self):
        self.open("/activity")
        done = self.page.get_by_role("region", name="Atlikta")
        expect(done.get_by_role("definition").first).to_be_visible()  # today's numbers
        runs = done.get_by_role("list", name="Paskutiniai nuskaitymai").get_by_role("link")
        expect(runs.first).to_be_visible()
        recent = self.api.get("/activity/")["recent"]
        self.assertGreaterEqual(len(recent), 4)
        self.assertEqual(len(recent), runs.count())
        newest = recent[0]
        first = runs.first
        expect(first).to_contain_text(newest["label"])
        expect(first).to_contain_text(newest["status_label"])
        href = first.get_attribute("href") or ""
        self.assertIn(f"spider={newest['spider']}", href)
        self.assertIn(f"run={newest['id']}", href)
        # The seeded Skelbiu.lt scan found new ads: the row says how many.
        skelbiu = runs.filter(has_text="Skelbiu.lt")
        expect(skelbiu.first).to_contain_text(re.compile(r"\d+ nauj"))
        # The link opens that run on /scans.
        first.click()
        self.page.wait_for_url(re.compile(r"/scans\?"))
        expect(self.page.get_by_role("heading", name="Nuskaitymų istorija")).to_be_visible()

    def test_nothing_runs_now(self):
        self.open("/activity")
        now = self.page.get_by_role("region", name="Dabar")
        expect(now).to_contain_text("Šiuo metu niekas nenuskaitoma")
        expect(now).to_contain_text("Eilės perskaityti nepavyko")

    def test_reached_from_the_menu(self):
        self.open("/listings")
        self.page.get_by_role("button", name="Daugiau").click()
        self.page.get_by_role("navigation", name="Daugiau").get_by_role(
            "link", name="Veikla"
        ).click()
        self.page.wait_for_url(re.compile(r"/activity$"))
        expect(self.live_card()).to_be_visible()


class ActivityOnAPhone(E2ETestCase):
    viewport = PHONE

    def test_fits_the_screen(self):
        self.open("/activity")
        expect(self.page.get_by_role("region", name="Atlikta")).to_be_visible()
        widths = self.page.evaluate(
            "({doc: document.documentElement.scrollWidth, view: window.innerWidth})"
        )
        self.assertLessEqual(widths["doc"], widths["view"], f"/activity scrolls sideways {widths}")
