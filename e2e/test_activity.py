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

    def attention_section(self):
        return self.page.get_by_role("region", name=re.compile(r"^Reikia jūsų"))

    def test_the_attention_item_has_the_same_actions_and_words_as_on_scans(self):
        if not self.api.get("/attention/?status=open"):
            self.fail("no open attention item: run `bash scripts/wt.sh e2e seed`")
        self.open("/activity")
        section = self.attention_section()
        expect(section).to_contain_text("1")
        item = section.get_by_role("listitem").filter(
            has=self.page.get_by_role("heading", name="Capital.lt")
        )
        expect(item).to_contain_text("Nuskaitymas nerado daugumos skelbimų")
        expect(item).to_contain_text("nerado 9 iš 12 aktyvių skelbimų")
        # The same two buttons as /scans, worded the same way ("nuskaitymas", not "skenavimas").
        expect(item.get_by_role("button", name="Sutvarkyta, nuskaityti")).to_be_enabled()
        expect(item.get_by_role("button", name="Atmesti")).to_be_enabled()
        expect(item.get_by_role("button", name="Išspręsta")).to_have_count(0)
        # A mass-miss item is not solved in a browser: no button for it, and no "unavailable" line.
        expect(item.get_by_role("button", name="Spręsti naršyklėje")).to_have_count(0)
        expect(item.get_by_text("Gyva naršyklė neprieinama")).to_have_count(0)
        # The steps are on /scans, and the link goes to this item.
        steps = item.get_by_role("link", name=re.compile("^Ką daryti"))
        expect(steps).to_have_attribute("href", "/scans#attention-capital")
        # Dismiss asks the same question as on /scans.
        item.get_by_role("button", name="Atmesti").click()
        dialog = self.page.get_by_role("dialog", name="Atmesti šį įspėjimą?")
        expect(dialog).to_contain_text("Nuskaitymas nebus paleistas.")
        expect(dialog).to_contain_text("„Sutvarkyta ir atmesta“")
        dialog.get_by_role("button", name="Atšaukti").click()
        self.assertEqual(1, len(self.api.get("/attention/?status=open")))

    def test_the_browser_button_is_offered_for_a_block_only(self):
        # A captcha item, answered in the browser: nothing is stored or opened.
        def answer(route) -> None:
            response = route.fetch()
            body = response.json()
            first = body["attention_open"][0]
            body["attention_open"].append(
                {
                    **first,
                    "id": first["id"] + 1000,
                    "kind": "captcha",
                    "kind_label": "Captcha",
                    "label": "Skelbiu.lt",
                    "spider": "skelbiu",
                    "message": "Reikia išspręsti captcha.",
                    "solves_in_browser": True,
                    "browser_url": "https://www.skelbiu.lt/skelbimai/",
                }
            )
            route.fulfill(response=response, json=body)

        self.page.route(lambda url: url.endswith("/api/activity/"), answer)
        self.open("/activity")
        section = self.attention_section()
        block = section.get_by_role("listitem").filter(
            has=self.page.get_by_role("heading", name="Skelbiu.lt")
        )
        browser = block.get_by_role("button", name="Spręsti naršyklėje")
        expect(browser).to_be_visible()
        expect(browser).to_be_disabled()  # the live browser is not running
        expect(block.get_by_text("Gyva naršyklė neprieinama")).to_be_visible()
        expect(block.get_by_role("button", name="Sutvarkyta, nuskaityti")).to_be_visible()
        expect(block.get_by_role("button", name="Atmesti")).to_be_visible()
        mass_miss = section.get_by_role("listitem").filter(
            has=self.page.get_by_role("heading", name="Capital.lt")
        )
        expect(mass_miss.get_by_role("button", name="Spręsti naršyklėje")).to_have_count(0)
        # The page the browser would open stays on the source's own site.
        row = next(
            r for r in self.api.get("/activity/")["attention_open"] if r["spider"] == "capital"
        )
        self.assertTrue(row["browser_url"].startswith("https://www.capital.lt/"))
        self.assertFalse(row["solves_in_browser"])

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

    def test_workers_that_do_not_answer_are_an_error_with_a_retry(self):
        # The private app's scan workers do not answer (no worker reads its broker).
        self.assertFalse(self.api.get("/activity/")["queue_known"])
        self.open("/activity")
        now = self.page.get_by_role("region", name="Dabar")
        notice = now.get_by_role("alert")
        expect(notice).to_contain_text("Nuskaitymų darbuotojai neatsako")
        expect(notice).to_contain_text("nauji nuskaitymai nevyks")
        expect(notice.get_by_role("button", name="Bandyti dar kartą")).to_be_visible()
        # It is the first thing in the section, above the card, not a grey line under it.
        heading_box = now.get_by_role("heading", name="Dabar").bounding_box()
        notice_box = notice.bounding_box()
        card_box = now.get_by_text("Šiuo metu niekas nenuskaitoma").bounding_box()
        self.assertLess(heading_box["y"], notice_box["y"])
        self.assertLess(notice_box["y"], card_box["y"])
        # The retry reads the queue again; the answer is still "no", so the notice stays.
        notice.get_by_role("button", name="Bandyti dar kartą").click()
        expect(notice).to_be_visible()

    def test_a_refresh_that_fails_is_shown_while_the_old_data_stays(self):
        self.expect_api_error(503, "/api/activity")
        failing = {"on": False}

        def answer(route) -> None:
            if failing["on"]:
                route.fulfill(status=503, json={"detail": "Nepasiekiama"})
            else:
                route.continue_()

        self.page.route(lambda url: url.endswith("/api/activity/"), answer)
        self.open("/activity")
        done = self.page.get_by_role("region", name="Atlikta")
        expect(done).to_be_visible()
        self.assertEqual(
            0, self.page.get_by_text("Nepavyko atnaujinti veiklos").count(), "no notice yet"
        )

        # His own click on "Atnaujinti" while the API is down: the notice says so, and the
        # last answer stays on screen instead of posing as current.
        failing["on"] = True
        self.page.get_by_role("button", name="Atnaujinti").click()
        notice = self.page.get_by_role("alert").filter(has_text="Nepavyko atnaujinti veiklos")
        expect(notice).to_be_visible()
        expect(notice).to_contain_text("rodoma paskutinė gauta būsena")
        expect(done).to_be_visible()

        # The API comes back: "Bandyti dar kartą" clears it.
        failing["on"] = False
        notice.get_by_role("button", name="Bandyti dar kartą").click()
        expect(notice).to_have_count(0)
        expect(done).to_be_visible()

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

    def test_the_shell_has_40_px_touch_targets_and_still_fits_one_row(self):
        self.open("/activity")
        expect(self.page.get_by_role("region", name="Atlikta")).to_be_visible()
        header = self.page.locator("header").first
        nav = header.get_by_role("navigation", name="Pagrindinė")
        targets = {link.inner_text().strip(): link for link in nav.get_by_role("link").all()}
        self.assertEqual({"Skelbimai", "Peržiūra", "Eiga", "Žemėlapis"}, set(targets))
        boxes = {name: link.bounding_box() for name, link in targets.items()}
        boxes["Daugiau"] = header.get_by_role("button", name="Daugiau").bounding_box()
        if self.api.get("/attention/?status=open"):
            pill = header.get_by_role("link", name=re.compile(r"^Reikia dėmesio: \d+$"))
            expect(pill).to_be_visible()
            boxes["Reikia dėmesio"] = pill.bounding_box()
        for name, box in boxes.items():
            self.assertGreaterEqual(box["width"], 40, f"{name} is {box['width']:.1f} px wide")
            self.assertGreaterEqual(box["height"], 40, f"{name} is {box['height']:.1f} px tall")
        # Nothing wraps or overflows: one row of 56 px, no sideways scroll, nav text on the type
        # scale (text-xs, 12 px) and not a half-pixel size in between.
        self.assertEqual(56, header.bounding_box()["height"])
        for name, box in boxes.items():
            self.assertLessEqual(box["x"] + box["width"], PHONE["width"], f"{name} sticks out")
        sizes = {link.evaluate("e => getComputedStyle(e).fontSize") for link in targets.values()}
        self.assertEqual({"12px"}, sizes)
        # The links do not overlap each other.
        ordered = sorted(boxes.values(), key=lambda b: b["x"])
        for left, right in zip(ordered, ordered[1:], strict=False):  # each with its neighbour
            self.assertLessEqual(left["x"] + left["width"], right["x"] + 0.5)

    def test_a_two_digit_count_in_the_pill_overlaps_nothing(self):
        # Twelve open items, answered in the browser: only the header count follows.
        def answer(route) -> None:
            response = route.fetch()
            items = response.json()
            if not items:
                route.fulfill(response=response, json=items)
                return
            route.fulfill(
                response=response,
                json=[{**items[0], "id": items[0]["id"] + n} for n in range(12)],
            )

        self.page.route(lambda url: "/api/attention/" in url and "status=open" in url, answer)
        self.open("/activity")
        header = self.page.locator("header").first
        pill = header.get_by_role("link", name="Reikia dėmesio: 12")
        expect(pill).to_be_visible()
        links = header.get_by_role("navigation", name="Pagrindinė").get_by_role("link").all()
        boxes = [link.bounding_box() for link in links]
        boxes.append(pill.bounding_box())
        boxes.append(header.get_by_role("button", name="Daugiau").bounding_box())
        for box in boxes:
            self.assertGreaterEqual(box["width"], 40)
            self.assertGreaterEqual(box["height"], 40)
            self.assertLessEqual(box["x"] + box["width"], PHONE["width"])
        ordered = sorted(boxes, key=lambda b: b["x"])
        for left, right in zip(ordered, ordered[1:], strict=False):  # each with its neighbour
            self.assertLessEqual(
                left["x"] + left["width"], right["x"] + 0.5, "header items overlap"
            )
        # The pill text does not wrap and the page does not scroll sideways.
        self.assertEqual(56, header.bounding_box()["height"])
        self.assertEqual(
            1, pill.locator("span.tabular-nums").evaluate("e => e.getClientRects().length")
        )
        widths = self.page.evaluate(
            "({doc: document.documentElement.scrollWidth, view: window.innerWidth})"
        )
        self.assertLessEqual(widths["doc"], widths["view"])

    def test_the_two_buttons_of_an_item_share_one_row(self):
        if not self.api.get("/attention/?status=open"):
            self.fail("no open attention item: run `bash scripts/wt.sh e2e seed`")
        self.open("/activity")
        item = (
            self.page.get_by_role("region", name=re.compile(r"^Reikia jūsų"))
            .get_by_role("listitem")
            .first
        )
        resolve = item.get_by_role("button", name="Sutvarkyta, nuskaityti").bounding_box()
        dismiss = item.get_by_role("button", name="Atmesti").bounding_box()
        self.assertEqual(
            round(resolve["y"]), round(dismiss["y"]), "Atmesti wrapped to its own line"
        )
        self.assertLessEqual(dismiss["x"] + dismiss["width"], PHONE["width"] - 16)

    def test_only_one_compact_row_is_pinned_under_the_app_header(self):
        self.open("/activity")
        expect(self.page.get_by_role("region", name="Atlikta")).to_be_visible()
        header = self.page.locator("#content header").first
        self.assertEqual("sticky", header.evaluate("e => getComputedStyle(e).position"))
        box = header.bounding_box()
        # The app header (56 px) plus this row is a small part of the 844 px screen; it was 244.
        self.assertLessEqual(box["y"] + box["height"], 120, f"pinned header is {box}")
        # The refresh action is in that row.
        refresh = header.get_by_role("button", name="Atnaujinti")
        expect(refresh).to_be_visible()
        # Scrolled away from the top, the row stays and the paragraph is gone.
        self.page.mouse.wheel(0, 600)
        self.page.wait_for_timeout(300)
        self.assertEqual(56, round(header.bounding_box()["y"]))
        expect(refresh).to_be_in_viewport()
        expect(
            self.page.get_by_text("Kas dabar vyksta, ko reikia").locator("visible=true")
        ).not_to_be_in_viewport()
