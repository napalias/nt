"""/sites ("Svetainės"): the owner's site list and the box to paste links into.

The private app reads the checkout's own backend/sites.yml, so these tests never let a paste
reach the backend: the add call is answered in the browser, and the file stays as it is."""

import json
from urllib.parse import urlsplit

from support import PHONE, E2ETestCase, expect

BRAVE_PAGE = "https://brave.com/search/api/"


def suggestion(pk: int, host: str, title: str) -> dict:
    return {
        "id": pk,
        "host": host,
        "url": f"https://{host}/namai",
        "title": title,
        "description": "Parduodami namai Kretingos rajone",
        "examples": [
            {"url": f"https://{host}/namai/1", "title": "Namas Kretingoje", "query": "namai"},
            {"url": f"https://{host}/namai/2", "title": "", "query": "sodyba"},
        ],
        "searches": ["namai"],
        "first_seen_at": "2026-11-24T06:31:00Z",
        "times_seen": 1,
    }


class Sites(E2ETestCase):
    def test_the_list_shows_every_site_with_its_state(self):
        self.open("/sites")
        expect(self.page.get_by_role("heading", name="Svetainės", level=1)).to_be_visible()
        row = self.page.get_by_role("listitem").filter(has_text="Domoplius.lt")
        expect(row.get_by_text("Tikrinama")).to_be_visible()
        aruodas = self.page.get_by_role("listitem").filter(has_text="Aruodas.lt")
        expect(aruodas.get_by_text("Išjungta")).to_be_visible()
        facebook = self.page.get_by_role("listitem").filter(has_text="NT Kretinga (Facebook grupė)")
        expect(facebook.get_by_text("Netikrinama")).to_be_visible()

    def test_the_same_source_state_has_the_same_word_here_and_on_scans(self):
        self.open("/sites")
        self.open("/sites")

        def badge(name: str):
            row = self.page.get_by_role("listitem").filter(has_text=name).first
            return row.locator("span.rounded-full").last

        # A site that is switched off is "Išjungta" (grey), one that is scanned "Tikrinama"
        # (green), and the two never look alike or share a colour with "Netikrinama".
        off, on, skipped = badge("Aruodas.lt"), badge("Domoplius.lt"), badge("NT Kretinga")
        expect(off).to_have_text("Išjungta")
        expect(on).to_have_text("Tikrinama")
        expect(skipped).to_have_text("Netikrinama")
        self.assertIn("text-status-success", on.get_attribute("class") or "")
        self.assertNotIn("text-status-success", off.get_attribute("class") or "")
        self.assertNotEqual(on.get_attribute("class"), skipped.get_attribute("class"))
        # /scans says "Išjungta" for the same off source, in the same words.
        self.open("/scans")
        sources = self.page.get_by_role("region", name="Šaltiniai")
        expect(sources.get_by_text("Aruodas.lt", exact=True).locator("..")).to_contain_text(
            "Išjungta"
        )

    def test_a_list_that_does_not_match_the_crawlers_is_an_error_not_a_green_card(self):
        def answer(route) -> None:
            response = route.fetch()
            body = response.json()
            body["errors"] = ["Aruodas.lt: has a spider and status skip"]
            route.fulfill(response=response, json=body)

        self.page.route(lambda url: url.endswith("/api/sites/"), answer)
        self.open("/sites")
        notice = self.page.get_by_role("alert").filter(
            has_text="sites.yml ir skaitytuvų sąrašas nesutampa"
        )
        expect(notice).to_be_visible()
        expect(notice).to_contain_text("Aruodas.lt: has a spider and status skip")
        self.assertEqual(0, self.page.locator(".border-status-drop-line").count())

    def test_pasted_links_report_what_was_added_and_what_was_already_there(self):
        sent: list[dict] = []

        def answer(route):
            sent.append(json.loads(route.request.post_data or "{}"))
            route.fulfill(
                status=200,
                content_type="application/json",
                body=json.dumps(
                    {
                        "found": 2,
                        "added": [{"name": "naujas.lt", "url": "https://naujas.lt"}],
                        "duplicates": [
                            {"url": "https://www.aruodas.lt/x", "existing": "Aruodas.lt"}
                        ],
                    }
                ),
            )

        self.page.route("**/api/sites/links", answer)
        self.open("/sites")
        button = self.page.get_by_role("button", name="Pridėti į sąrašą")
        expect(button).to_be_disabled()
        self.page.get_by_label("Įklijuokite nuorodas").fill("naujas.lt\nhttps://www.aruodas.lt/x")
        button.click()
        expect(self.page.get_by_role("status")).to_have_text(
            "Pridėta 1 svetainė, 1 jau buvo sąraše."
        )
        expect(self.page.get_by_text("jau sąraše kaip „Aruodas.lt“")).to_be_visible()
        self.assertEqual([{"text": "naujas.lt\nhttps://www.aruodas.lt/x"}], sent)
        expect(self.page.get_by_label("Įklijuokite nuorodas")).to_have_value("")


class SitesPinnedHeader(E2ETestCase):
    def test_the_header_is_pinned_on_a_laptop(self):
        self.open("/sites")
        header = self.page.locator("#content header").first
        self.assertEqual("sticky", header.evaluate("e => getComputedStyle(e).position"))
        expect(header.get_by_text("Visos svetainės, kurias programa tikrina")).to_be_visible()


class SitesPinnedHeaderOnAPhone(E2ETestCase):
    viewport = PHONE

    def test_nothing_is_pinned_under_the_app_header(self):
        self.open("/sites")
        expect(self.page.get_by_role("heading", name="Svetainės", level=1)).to_be_visible()
        header = self.page.locator("#content header").first
        self.assertEqual("static", header.evaluate("e => getComputedStyle(e).position"))
        self.page.mouse.wheel(0, 500)
        self.page.wait_for_timeout(300)
        expect(self.page.get_by_role("heading", name="Svetainės", level=1)).not_to_be_in_viewport()


class DiscoveryHarness(E2ETestCase):
    """Answers the discovery part of the API in the browser. The private app has no Brave key,
    so without this it stays in its disabled state; nothing here reaches sites.yml."""

    def serve_discovery(self, suggestions: list[dict], last_run: dict | None = None):
        """Make GET /api/sites/ answer with discovery on and `suggestions`; return the list of
        calls the buttons make (path), which also drop the suggestion from the next answer."""
        calls: list[str] = []

        def list_handler(route) -> None:
            response = route.fetch()
            body = response.json()
            body["discovery"] = {
                "enabled": True,
                "last_run": last_run,
                "searches": ["parduodamas namas Kretingos r.", "sodyba Kretingos r."],
                "suggestions": list(suggestions),
            }
            route.fulfill(response=response, json=body)

        def action_handler(route) -> None:
            path = urlsplit(route.request.url).path
            calls.append(path)
            pk = int(path.split("/")[-2])
            suggestions[:] = [s for s in suggestions if s["id"] != pk]
            status = "added" if path.endswith("/add") else "dismissed"
            route.fulfill(status=200, json={"id": pk, "status": status})

        self.page.route(lambda url: urlsplit(url).path == "/api/sites/", list_handler)
        self.page.route(
            lambda url: urlsplit(url).path.startswith("/api/sites/suggestions/"), action_handler
        )
        return calls


class SiteDiscovery(DiscoveryHarness):
    def test_without_a_key_the_page_says_how_to_turn_it_on(self):
        self.open("/sites")
        expect(self.page.get_by_role("heading", name="Pasiūlymai iš paieškos")).to_be_visible()
        expect(
            self.page.get_by_text(
                "Įsijungs, kai į .env pridėsite BRAVE_SEARCH_API_KEY ir paleisite pnpm restart."
            )
        ).to_be_visible()
        link = self.page.get_by_role("link", name="Gauti raktą")
        expect(link).to_have_attribute("href", BRAVE_PAGE)
        expect(link).to_have_attribute("target", "_blank")
        expect(self.page.get_by_role("button", name="Ieškoti dabar")).to_have_count(0)
        # The rest of the page is as it was.
        expect(self.page.get_by_role("button", name="Pridėti į sąrašą")).to_have_count(1)

    def test_an_empty_list_says_nothing_new_was_found(self):
        self.serve_discovery([])
        self.open("/sites")
        expect(self.page.get_by_text("Naujų svetainių nerasta.")).to_be_visible()
        expect(self.page.get_by_text("Paieška dar nebuvo paleista")).to_be_visible()
        expect(self.page.get_by_role("button", name="Ieškoti dabar")).to_be_visible()
        expect(self.page.get_by_text("parduodamas namas Kretingos r.")).to_be_visible()
        expect(self.page.get_by_text("Paieškos frazės keičiamos faile sites.yml")).to_be_visible()

    def test_the_last_run_and_the_suggestions_are_shown(self):
        self.serve_discovery(
            [suggestion(1, "naujas-nt.lt", "Naujas NT")],
            last_run={
                "started_at": "2026-11-24T06:30:00Z",
                "finished_at": "2026-11-24T06:30:10Z",
                "searches_sent": 2,
                "results": 30,
                "new_sites": 3,
                "error": "Per daug užklausų, bandykite vėliau",
            },
        )
        self.open("/sites")
        last = self.page.get_by_test_id("discovery-last-run")
        expect(last).to_contain_text("Paskutinė paieška:")
        expect(last).to_contain_text("rasta 3 naujos svetainės")
        expect(last).to_contain_text("Per daug užklausų, bandykite vėliau")
        item = self.page.get_by_test_id("suggestions").get_by_role("listitem").first
        expect(item).to_contain_text("Naujas NT")
        expect(item).to_contain_text("naujas-nt.lt")
        example = item.get_by_role("link", name="Namas Kretingoje")
        expect(example).to_have_attribute("href", "https://naujas-nt.lt/namai/1")
        expect(example).to_have_attribute("target", "_blank")
        # An example without a title shows its address.
        expect(item.get_by_role("link", name="https://naujas-nt.lt/namai/2")).to_be_visible()

    def test_add_and_dismiss_call_the_api_and_drop_the_suggestion(self):
        calls = self.serve_discovery(
            [suggestion(1, "pirmas.lt", "Pirmas NT"), suggestion(2, "antras.lt", "Antras NT")]
        )
        self.open("/sites")
        rows = self.page.get_by_test_id("suggestions").get_by_role("listitem")
        rows.filter(has_text="Pirmas NT").get_by_role("button", name="Pridėti į sąrašą").click()
        expect(self.page.get_by_text("Svetainė pridėta į sąrašą")).to_be_visible()
        expect(rows.filter(has_text="Pirmas NT")).to_have_count(0)
        rows.filter(has_text="Antras NT").get_by_role("button", name="Nedomina").click()
        expect(self.page.get_by_text("Naujų svetainių nerasta.")).to_be_visible()
        self.assertEqual(
            ["/api/sites/suggestions/1/add", "/api/sites/suggestions/2/dismiss"], calls
        )

    def test_search_now_posts_and_reloads(self):
        self.serve_discovery([])
        posted: list[str] = []

        def discover(route) -> None:
            posted.append(route.request.method)
            route.fulfill(
                status=200,
                json={
                    "started_at": "2026-11-26T10:00:00Z",
                    "finished_at": "2026-11-26T10:00:10Z",
                    "searches_sent": 2,
                    "results": 0,
                    "new_sites": 0,
                    "error": "",
                },
            )

        self.page.route(lambda url: urlsplit(url).path == "/api/sites/discover", discover)
        self.open("/sites")
        self.page.get_by_role("button", name="Ieškoti dabar").click()
        expect(self.page.get_by_role("button", name="Ieškoti dabar")).to_be_enabled()
        self.assertEqual(["POST"], posted)


class SiteDiscoveryOnAPhone(DiscoveryHarness):
    viewport = PHONE

    def test_the_section_fits_the_screen(self):
        self.serve_discovery([suggestion(1, "labai-ilgas-svetaines-pavadinimas.lt", "Naujas NT")])
        self.open("/sites")
        expect(self.page.get_by_role("button", name="Nedomina")).to_be_visible()
        widths = self.page.evaluate(
            "({doc: document.documentElement.scrollWidth, view: window.innerWidth})"
        )
        self.assertLessEqual(widths["doc"], widths["view"], f"/sites scrolls sideways {widths}")
