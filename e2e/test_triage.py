"""/triage ("Peržiūra"): the unseen ads one at a time, a decision on each, "Atgal" to undo it.

The queue is the "Nauji" view, which before any earlier visit means "not seen yet". Other tests
(and the list itself) mark ads seen, so every test here first sets the seeded ads to a known
state through the API and puts the owner's marks back afterwards."""

import re

from support import PHONE, E2ETestCase, expect


class Triage(E2ETestCase):
    def setUp(self) -> None:
        super().setUp()
        rows = self.api.listings(view="all")["results"]
        self.ids = [row["id"] for row in rows]
        before = {
            row["id"]: (row["seen_at"] is not None, row["is_favourite"], row["stage"], row["note"])
            for row in rows
        }

        def restore() -> None:
            for listing, (seen, favourite, stage, note) in before.items():
                self.api.mark(
                    listing, seen=seen, is_favourite=favourite, stage=stage or None, note=note
                )

        self.addCleanup(restore)
        self.set_unseen(self.ids)

    # -- helpers

    def set_unseen(self, unseen: list[int]) -> None:
        """Exactly these ads are unseen; every other seeded ad is seen."""
        for listing in self.ids:
            self.api.mark(listing, seen=listing not in unseen)

    def queue_size(self) -> int:
        return self.api.listings(view="new")["count"]

    def title(self) -> str:
        return self.page.locator("article").get_by_role("heading").first.inner_text()

    def counter(self, position: int, total: int):
        return self.page.get_by_label("Eilė").filter(has_text=f"{position} iš {total}")

    def button(self, name: str):
        # (No \b: the browser's regex word boundary knows no "ą".)
        return self.page.get_by_role("button", name=re.compile(rf"^{name}"))

    def detail(self, title: str) -> dict:
        return self.api.get(f"/listings/{self.api.listing_id(title)}")

    def open_queue(self, total: int | None = None) -> int:
        # The count first: a page left open marks its ad seen after a moment.
        total = self.queue_size() if total is None else total
        self.open("/triage")
        self.assertGreaterEqual(total, 3, "too few unseen ads: reseed with `wt.sh e2e seed`")
        expect(self.counter(1, total)).to_be_visible()
        return total

    # -- the queue

    def test_the_queue_loads_with_the_unseen_count_and_the_ad_facts(self):
        total = self.open_queue()
        self.assertEqual(10, total)
        expect(self.page.get_by_role("heading", name="Peržiūra", level=1)).to_be_attached()
        expect(self.page.locator("article img").first).to_be_visible()
        # How long it has been up, said once ("Skelbiama 3 d." or, under a day, "Rastas ...").
        expect(
            self.page.locator("article").get_by_text(re.compile(r"^(Skelbiama \d+ d\.|Rastas )"))
        ).to_have_count(1)
        original = self.page.get_by_role("link", name=re.compile("^Atidaryti originalą"))
        self.assertIn(".invalid", original.get_attribute("href"))
        expect(self.page.get_by_role("link", name="Skelbimo puslapis")).to_be_visible()
        # The three decisions and the quiet ones, each with its key; Atgal waits for a decision.
        for name, key in (("Atmesti", "X"), ("Praleisti", "S"), ("Patinka", "F"), ("Pastaba", "N")):
            expect(self.button(name)).to_contain_text(key)
        expect(self.button("Nepatinka ši vieta")).to_be_visible()
        expect(self.button("Atgal")).to_be_disabled()
        expect(self.page.get_by_text("Z arba Backspace")).to_be_visible()

    def test_a_decision_marks_the_ad_seen_after_the_dwell_time(self):
        self.open_queue()
        listing = self.api.listing_id(self.title())
        # Nothing is clicked: being on screen for a moment is enough, as on the list.
        self.retry(
            lambda: self.assertIsNotNone(self.api.get(f"/listings/{listing}")["seen_at"]),
            "the ad on screen was never marked seen",
            timeout_s=10,
        )

    def test_a_plot_shows_its_land_purpose_and_utilities_and_no_doubled_word(self):
        # A plot is judged by what may be built on it: the seeded plot is a house plot with
        # electricity, and its area reads "25 a" (the type already says "plot").
        plot = self.api.listing_id("Sklypas Jakubavų kaime")
        self.set_unseen([plot])
        self.open("/triage")
        expect(self.counter(1, 1)).to_be_visible()
        article = self.page.locator("article")
        expect(article.get_by_text("Sklypas · 25 a", exact=True)).to_be_visible()
        expect(article.get_by_text("Namų valda · Elektra", exact=True)).to_be_visible()
        expect(article).not_to_contain_text("25 a sklypas")

    def test_a_house_keeps_the_plot_suffix_and_shows_its_utilities(self):
        farm = self.api.listing_id("Sodyba prie miško Kartenoje")
        self.set_unseen([farm])
        self.open("/triage")
        expect(self.counter(1, 1)).to_be_visible()
        article = self.page.locator("article")
        expect(article.get_by_text("Namas · 95 m² · 25 a sklypas", exact=False)).to_be_visible()
        # The seeded farm has utilities and no land purpose: the land line is just those.
        expect(article.get_by_text("Elektra, Vanduo", exact=True)).to_be_visible()

    def test_a_photo_that_does_not_load_shows_the_one_tile_and_no_counter(self):
        self.page.route("https://photos.e2e.invalid/**", lambda route: route.abort())
        self.open_queue()
        article = self.page.locator("article")
        expect(article.get_by_text("Nėra nuotraukos", exact=True)).to_be_visible()
        # No "1 / 3" over an empty tile, no title as alt text.
        expect(article.get_by_text(re.compile(r"^\d+ / \d+$"))).to_have_count(0)
        expect(article.locator("img")).to_have_count(0)

    def test_like_skip_and_reject_each_advance_and_are_stored(self):
        total = self.open_queue()
        count_before = self.api.listings(view="all")["count"]

        liked = self.title()
        self.button("Patinka").click()
        expect(self.counter(2, total)).to_be_visible()
        detail = self.detail(liked)
        self.assertTrue(detail["is_favourite"])
        self.assertIsNotNone(detail["seen_at"])

        skipped = self.title()
        self.assertNotEqual(liked, skipped)
        self.button("Praleisti").click()
        expect(self.counter(3, total)).to_be_visible()
        detail = self.detail(skipped)
        self.assertIsNotNone(detail["seen_at"])
        self.assertFalse(detail["is_favourite"])
        self.assertEqual("", detail["stage"])

        rejected = self.title()
        self.button("Atmesti").click()
        expect(self.counter(4, total)).to_be_visible()
        detail = self.detail(rejected)
        self.assertEqual("rejected", detail["stage"])
        self.assertFalse(detail["is_favourite"])
        # Rejecting deletes and hides nothing: the list holds the same ads.
        self.assertEqual(count_before, self.api.listings(view="all")["count"])

        # Marks stick: a fresh queue no longer holds the three decided ads (the ad that was on
        # screen may or may not have been seen by now, so the count is "at most").
        self.open("/triage")
        expect(self.page.get_by_label("Eilė")).to_have_text(re.compile(r"^1 iš [1-7]$"))
        self.assertNotIn(self.title(), {liked, skipped, rejected})

    def test_back_undoes_the_decision_on_the_ad_it_returns_to(self):
        total = self.open_queue()
        expect(self.button("Atgal")).to_be_disabled()

        first = self.title()
        self.button("Patinka").click()
        second = self.title()
        self.button("Atmesti").click()
        expect(self.counter(3, total)).to_be_visible()
        expect(self.button("Atgal")).to_be_enabled()

        # One step back: the rejected ad returns with its stage cleared.
        self.button("Atgal").click()
        expect(self.counter(2, total)).to_be_visible()
        self.assertEqual(second, self.title())
        self.assertEqual("", self.detail(second)["stage"])
        self.assertTrue(self.detail(first)["is_favourite"])

        # And one more: the favourite goes off.
        self.button("Atgal").click()
        expect(self.counter(1, total)).to_be_visible()
        self.assertEqual(first, self.title())
        self.assertFalse(self.detail(first)["is_favourite"])
        expect(self.button("Atgal")).to_be_disabled()

    # -- a decision whose save failed

    def refuse_marks(self) -> list[dict]:
        """Answer every mark write with 500 until `self.accept_marks()`; returns the bodies of
        the writes seen (refused or not)."""
        import json

        self.mark_writes: list[dict] = []
        self.marks_ok = False
        self.hold_marks = False  # once marks are ok: keep the writes until released
        self.held_marks: list = []

        def handler(route) -> None:
            if route.request.method != "PUT":
                route.fallback()
                return
            self.mark_writes.append(json.loads(route.request.post_data or "{}"))
            if self.marks_ok and self.hold_marks:
                self.held_marks.append(route)
            elif self.marks_ok:
                route.fallback()
            else:
                route.fulfill(status=500, json={"detail": "boom"})

        self.expect_api_error(500, "/mark")
        self.page.route("**/api/me/listings/*/mark", handler)
        return self.mark_writes

    def summary(self) -> str:
        return self.page.get_by_role("region", name="Peržiūra baigta").inner_text()

    def test_a_decision_that_failed_is_not_counted(self):
        a, b = self.ids[:2]
        self.set_unseen([a, b])
        self.refuse_marks()
        self.open("/triage")
        expect(self.counter(1, 2)).to_be_visible()
        self.button("Patinka").click()
        expect(self.toast("Nepavyko išsaugoti „Patinka“")).to_be_visible()
        self.button("Praleisti").click()
        expect(self.page.get_by_role("heading", name="Peržiūra baigta")).to_be_visible()
        # The like was never saved, so it is not in the sum: 0 liked, 1 skipped.
        self.assertRegex(self.summary(), r"0\s+Patiko\s+1\s+Praleista\s+0\s+Atmesta")
        # Nothing reached the server.
        self.assertEqual(
            0, len([r for r in self.api.listings(view="all")["results"] if r["is_favourite"]])
        )

    def test_the_retry_of_a_decision_that_was_taken_back_sends_nothing(self):
        a, b = self.ids[:2]
        self.set_unseen([a, b])
        writes = self.refuse_marks()
        self.open("/triage")
        expect(self.counter(1, 2)).to_be_visible()
        first = self.title()
        self.button("Patinka").click()
        retry = self.page.get_by_role("button", name="Bandyti dar kartą")
        expect(retry).to_be_visible()
        # The server comes back to life, then he takes the decision back (Back).
        self.marks_ok = True
        self.button("Atgal").click()
        expect(self.counter(1, 2)).to_be_visible()
        self.assertEqual(first, self.title())
        # The retry is gone with the decision it belonged to; if it is there, it does nothing.
        if retry.count():
            retry.click()
        self.page.wait_for_timeout(700)
        likes = [w for w in writes if w.get("is_favourite") is True]
        self.assertEqual(1, len(likes), f"the undone like was sent again: {writes}")
        self.assertFalse(self.detail(first)["is_favourite"])
        expect(retry).to_have_count(0)

    def test_back_while_the_retry_is_in_flight_undoes_what_the_retry_saves(self):
        a, b = self.ids[:2]
        self.set_unseen([a, b])
        self.refuse_marks()
        self.open("/triage")
        expect(self.counter(1, 2)).to_be_visible()
        first = self.title()
        self.button("Patinka").click()
        retry = self.page.get_by_role("button", name="Bandyti dar kartą")
        expect(retry).to_be_visible()
        # The server is back, but its answer to the retry is held ...
        self.marks_ok = True
        self.hold_marks = True
        retry.click()
        self.retry(lambda: self.assertEqual(1, len(self.held_marks)), "the retry reaching the page")
        # ... and he presses Back meanwhile: Back waits for that write.
        self.button("Atgal").click()
        self.hold_marks = False
        with self.page.expect_response(lambda r: r.url.endswith("/mark") and r.status == 200):
            self.held_marks[0].continue_()  # the retry lands on the server
        expect(self.counter(1, 2)).to_be_visible()
        self.assertEqual(first, self.title())
        self.page.wait_for_load_state("networkidle")  # Back's own write, if it sends one, is done
        # What the screen says is what the server holds: the like was saved, then taken back.
        self.assertFalse(
            self.detail(first)["is_favourite"],
            "the server keeps a like the screen says was undone",
        )
        self.button("Praleisti").click()
        self.button("Praleisti").click()
        expect(self.page.get_by_role("heading", name="Peržiūra baigta")).to_be_visible()
        self.assertRegex(self.summary(), r"0\s+Patiko\s+2\s+Praleista\s+0\s+Atmesta")

    def test_the_retry_of_a_failed_decision_saves_it_and_counts_it_once(self):
        a, b = self.ids[:2]
        self.set_unseen([a, b])
        self.refuse_marks()
        self.open("/triage")
        expect(self.counter(1, 2)).to_be_visible()
        first = self.title()
        self.button("Patinka").click()
        self.marks_ok = True
        self.page.get_by_role("button", name="Bandyti dar kartą").click()
        self.retry(
            lambda: self.assertTrue(self.detail(first)["is_favourite"]), "the retry reaching it"
        )
        self.button("Praleisti").click()
        expect(self.page.get_by_role("heading", name="Peržiūra baigta")).to_be_visible()
        self.assertRegex(self.summary(), r"1\s+Patiko\s+1\s+Praleista\s+0\s+Atmesta")

    # -- the keyboard

    def test_keys_decide_go_back_and_browse_photos(self):
        total = self.open_queue()
        first = self.title()

        self.page.keyboard.press("ArrowRight")
        expect(self.page.get_by_text("2 / 2")).to_be_visible()
        self.page.keyboard.press("ArrowLeft")
        expect(self.page.get_by_text("1 / 2")).to_be_visible()

        self.page.keyboard.press("f")
        expect(self.counter(2, total)).to_be_visible()
        self.assertTrue(self.detail(first)["is_favourite"])

        self.page.keyboard.press("x")
        expect(self.counter(3, total)).to_be_visible()
        self.page.keyboard.press("s")
        expect(self.counter(4, total)).to_be_visible()

        self.page.keyboard.press("z")
        expect(self.counter(3, total)).to_be_visible()
        self.page.keyboard.press("Backspace")
        expect(self.counter(2, total)).to_be_visible()
        self.page.keyboard.press("Backspace")
        expect(self.counter(1, total)).to_be_visible()
        self.assertEqual(first, self.title())
        self.assertFalse(self.detail(first)["is_favourite"])

    def test_keys_do_nothing_while_the_note_is_typed(self):
        total = self.open_queue()
        listing = self.api.listing_id(self.title())

        self.page.keyboard.press("n")
        dialog = self.page.get_by_role("dialog", name="Pastaba")
        expect(dialog).to_be_visible()
        field = dialog.get_by_label("Jūsų pastaba")
        field.press_sequentially("fxsz vn")
        expect(field).to_have_value("fxsz vn")
        dialog.get_by_role("button", name="Išsaugoti").click()
        expect(dialog).to_have_count(0)
        expect(self.toast("Pastaba išsaugota")).to_be_visible()

        # The letters went into the note; no decision was taken.
        expect(self.counter(1, total)).to_be_visible()
        detail = self.api.get(f"/listings/{listing}")
        self.assertEqual("fxsz vn", detail["note"])
        self.assertFalse(detail["is_favourite"])
        self.assertEqual("", detail["stage"])
        expect(self.button("Keisti pastabą")).to_be_visible()

        # With the dialog closed the keys work again.
        self.page.keyboard.press("s")
        expect(self.counter(2, total)).to_be_visible()

    def test_o_opens_the_original_ad_in_a_new_tab(self):
        self.open_queue()
        with self.page.context.expect_page() as opened:
            self.page.keyboard.press("o")
        popup = opened.value
        self.assertIn(".invalid", popup.url)
        popup.close()

    # -- a disliked place

    def test_a_disliked_place_leaves_the_queue_and_the_toast_undoes_it(self):
        self.snapshot_locations()
        kurmaiciai = [
            self.api.listing_id("Sodų g. 5"),
            self.api.listing_id("Sodų g. 9"),
            self.api.listing_id("Sodyba prie miško Kartenoje"),
        ]
        self.set_unseen(kurmaiciai)
        self.open("/triage")
        expect(self.counter(1, 3)).to_be_visible()
        # Skip until a Kurmaičiai ad is up (the order of equal ages is not fixed).
        while "Kurmaičiuose" not in self.title():
            self.button("Praleisti").click()
        self.button("Nepatinka ši vieta").click()
        toast = self.toast("Paslėpta 2 skelbimai")
        expect(toast).to_be_visible()
        # The other Kurmaičiai ad is gone from the queue (it is not shown, whatever is next).
        self.assertTrue(
            self.page.get_by_text("Peržiūra baigta").count() or "Kurmaičiuose" not in self.title()
        )
        toast.get_by_role("button", name="Atšaukti").click()
        expect(self.toast("Vieta vėl rodoma")).to_be_visible()
        expect(self.page.get_by_label("Eilė")).to_be_visible()
        active = [row for row in self.api.disliked() if row["is_active"]]
        self.assertEqual(
            len([row for row in self.disliked_at_start if row["is_active"]]), len(active)
        )

    # -- the end

    def test_the_end_of_the_queue_sums_up_the_session(self):
        a, b = self.ids[:2]
        self.set_unseen([a, b])
        self.open("/triage")
        expect(self.counter(1, 2)).to_be_visible()
        self.button("Patinka").click()
        self.button("Atmesti").click()

        expect(self.page.get_by_role("heading", name="Peržiūra baigta")).to_be_visible()
        summary = self.page.get_by_role("region", name="Peržiūra baigta")
        self.assertRegex(summary.inner_text(), r"1\s+Patiko\s+0\s+Praleista\s+1\s+Atmesta")
        expect(summary.get_by_role("link", name="Į skelbimų sąrašą")).to_have_attribute(
            "href", "/listings"
        )
        expect(summary.get_by_role("link", name="Mėgstami")).to_be_visible()

        # "Atgal" still works from the summary.
        self.button("Atgal").click()
        expect(self.counter(2, 2)).to_be_visible()

    def test_nothing_new_shows_the_empty_state_with_a_way_to_the_list(self):
        self.set_unseen([])
        self.open("/triage")
        expect(self.page.get_by_role("heading", name="Nieko naujo")).to_be_visible()
        expect(self.page.get_by_role("link", name="Į skelbimų sąrašą")).to_have_attribute(
            "href", "/listings"
        )
        expect(self.page.locator("article")).to_have_count(0)


class TriagePhone(E2ETestCase):
    viewport = PHONE

    def test_the_page_and_its_pinned_bar_fit_a_phone(self):
        before = {
            row["id"]: row["seen_at"] is not None
            for row in self.api.listings(view="all")["results"]
        }
        self.addCleanup(
            lambda: [self.api.mark(i, seen=seen) for i, seen in before.items()],
        )
        for listing in before:
            self.api.mark(listing, seen=False)
        self.open("/triage")
        expect(self.page.get_by_label("Eilė")).to_be_visible()
        widths = self.page.evaluate(
            "({doc: document.documentElement.scrollWidth, body: document.body.scrollWidth,"
            " view: window.innerWidth})"
        )
        self.assertLessEqual(widths["doc"], widths["view"], f"scrolls sideways {widths}")
        self.assertLessEqual(widths["body"], widths["view"], f"scrolls sideways {widths}")
        # The decisions are pinned to the bottom edge and big enough to tap.
        bar = self.page.get_by_role("button", name=re.compile("^Patinka")).bounding_box()
        self.assertGreaterEqual(bar["height"], 40)
        self.assertLessEqual(bar["y"] + bar["height"], 844)
        self.assertGreater(bar["y"], 500)
