"""/listings/<id>: browsing the photos of one ad. The arrows over the big photo, the counter, the
arrow keys, a swipe, and a thumbnail strip that keeps the selected thumbnail in view. The seed
gives KURMAICIAI three photos; tests that need another number change what the API returns for
that one ad (the browser never reaches the photo hosts anyway)."""

import re
import urllib.request
from urllib.parse import urlsplit

from support import BASE, PHONE, E2ETestCase, api, expect

KURMAICIAI = "Namas Kurmaičiuose, Sodų g. 9"  # three photos in the seed
PHOTO_HOST = "https://photos.e2e.invalid"


class PhotoCase(E2ETestCase):
    @classmethod
    def setUpClass(cls) -> None:
        # The dev server compiles the ad page on its first request (see test_ad_page.py).
        urllib.request.urlopen(f"{BASE}/listings/{api.listing_id(KURMAICIAI)}", timeout=120).read()

    def counter(self, number: int, total: int):
        return self.page.get_by_text(f"{number} / {total}", exact=True)

    def thumbs(self):
        return self.page.get_by_role("list", name="Nuotraukos").get_by_role("button")

    def big_photo(self, number: int, total: int):
        return self.page.get_by_role("img", name=re.compile(f"nuotrauka {number} iš {total}$"))

    def photos_of(self, listing: int, urls: list[str]) -> None:
        """Make the ad page get `urls` as the ad's photos."""

        def handler(route) -> None:
            response = route.fetch()
            body = response.json()
            body["photo_urls"] = urls
            route.fulfill(response=response, json=body)

        self.page.route(lambda url: urlsplit(url).path == f"/api/listings/{listing}", handler)

    def open_ad(self) -> None:
        self.open(f"/listings/{self.api.listing_id(KURMAICIAI)}")
        expect(self.page.get_by_role("heading", level=1)).to_contain_text(KURMAICIAI)

    def open_with_three_photos(self) -> int:
        self.open_ad()
        total = 3
        expect(self.thumbs()).to_have_count(total)
        expect(self.counter(1, total)).to_be_visible()
        return total


class PhotoBrowsing(PhotoCase):
    def test_the_arrows_change_the_photo_and_wrap_round(self):
        total = self.open_with_three_photos()
        previous = self.page.get_by_role("button", name="Ankstesnė nuotrauka")
        following = self.page.get_by_role("button", name="Kita nuotrauka")

        following.click()
        expect(self.counter(2, total)).to_be_visible()
        expect(self.big_photo(2, total)).to_be_visible()
        expect(self.thumbs().nth(1)).to_have_attribute("aria-current", "true")
        following.click()
        expect(self.counter(3, total)).to_be_visible()
        following.click()  # past the last one: round to the first
        expect(self.counter(1, total)).to_be_visible()
        previous.click()  # before the first one: round to the last
        expect(self.counter(3, total)).to_be_visible()
        expect(self.thumbs().nth(2)).to_have_attribute("aria-current", "true")
        expect(self.big_photo(3, total)).to_be_visible()

    def test_a_thumbnail_picks_its_photo(self):
        total = self.open_with_three_photos()
        self.thumbs().nth(2).click()
        expect(self.counter(3, total)).to_be_visible()

    def test_the_arrow_keys_browse_but_not_while_a_field_has_them(self):
        total = self.open_with_three_photos()
        self.page.keyboard.press("ArrowRight")
        expect(self.counter(2, total)).to_be_visible()
        self.page.keyboard.press("ArrowLeft")
        expect(self.counter(1, total)).to_be_visible()
        self.page.keyboard.press("ArrowLeft")  # round to the last
        expect(self.counter(3, total)).to_be_visible()

        # The stage select keeps its arrow keys: the photo stays where it is.
        # (The select moves to its next stage, which is saved: put the ad's marks back after.)
        self.addCleanup(
            self.api.mark,
            self.api.listing_id(KURMAICIAI),
            stage=None,
            viewing_at=None,
            remind_at=None,
        )
        stage = self.page.get_by_label("Eigos etapas")
        stage.focus()
        self.page.keyboard.press("ArrowRight")
        expect(stage).not_to_have_value("")  # the select took the key
        expect(self.counter(3, total)).to_be_visible()
        stage.blur()
        self.page.keyboard.press("ArrowRight")
        expect(self.counter(1, total)).to_be_visible()

    def test_one_photo_has_no_arrows_and_no_counter(self):
        self.photos_of(self.api.listing_id(KURMAICIAI), [f"{PHOTO_HOST}/solo/1.jpg"])
        self.open_ad()
        expect(self.big_photo(1, 1)).to_be_visible()
        expect(self.page.get_by_role("button", name="Kita nuotrauka")).to_have_count(0)
        expect(self.page.get_by_role("button", name="Ankstesnė nuotrauka")).to_have_count(0)
        expect(self.page.get_by_text(re.compile(r"^\d+ / \d+$"))).to_have_count(0)
        expect(self.page.get_by_role("list", name="Nuotraukos")).to_have_count(0)
        self.page.keyboard.press("ArrowRight")  # nothing to browse, nothing breaks
        expect(self.big_photo(1, 1)).to_be_visible()

    def test_no_photos_says_so(self):
        self.photos_of(self.api.listing_id(KURMAICIAI), [])
        self.open_ad()
        expect(self.page.get_by_text("Nėra nuotraukos", exact=True)).to_be_visible()
        expect(self.page.get_by_role("button", name="Kita nuotrauka")).to_have_count(0)
        expect(self.page.get_by_text(re.compile(r"^\d+ / \d+$"))).to_have_count(0)

    def test_photos_that_do_not_load_show_one_tile_and_no_broken_image(self):
        # Hot-linked photos of an older ad are often gone: every photo fails here.
        self.page.route(f"{PHOTO_HOST}/**", lambda route: route.abort())
        self.open_ad()
        expect(self.thumbs()).to_have_count(3)
        # (The similar-ads cards further down say the same words for their own photos.)
        expect(self.page.get_by_text("Nėra nuotraukos", exact=True).first).to_be_visible()
        # No "1 / 3" counter over the empty tile, and no picture left to show a broken icon.
        expect(self.page.get_by_text(re.compile(r"^\d+ / \d+$"))).to_have_count(0)
        expect(self.big_photo(1, 3)).to_have_count(0)
        expect(self.thumbs().locator("img")).to_have_count(0)
        # Stepping through the other photos finds each dead too: then nothing is left to browse.
        following = self.page.get_by_role("button", name="Kita nuotrauka")
        for _ in range(2):
            following.click()
        expect(following).to_have_count(0)

    def test_a_long_strip_keeps_the_selected_thumbnail_in_view(self):
        total = 24
        self.photos_of(
            self.api.listing_id(KURMAICIAI), [f"{PHOTO_HOST}/long/{i}.jpg" for i in range(total)]
        )
        self.open_ad()
        expect(self.counter(1, total)).to_be_visible()
        strip = self.page.get_by_role("list", name="Nuotraukos")
        # The row is wider than the screen: the end arrow is there, the start arrow is not.
        expect(self.page.get_by_role("button", name="Kitos miniatiūros")).to_be_visible()
        expect(self.page.get_by_role("button", name="Ankstesnės miniatiūros")).to_have_count(0)

        def in_view(index: int) -> bool:
            return self.page.evaluate(
                """(i) => {
                    const list = document.querySelector('ul[aria-label="Nuotraukos"]');
                    const box = list.getBoundingClientRect();
                    const at = list.children[i].getBoundingClientRect();
                    return at.left >= box.left - 1 && at.right <= box.right + 1;
                }""",
                index,
            )

        self.assertFalse(in_view(total - 1))
        scroll_before = self.page.evaluate("window.scrollY")
        self.page.keyboard.press("ArrowLeft")  # round to the last photo
        expect(self.counter(total, total)).to_be_visible()
        self.retry(lambda: self.assertTrue(in_view(total - 1)), "the last thumbnail in view")
        self.assertEqual(scroll_before, self.page.evaluate("window.scrollY"), "the page jumped")
        expect(self.page.get_by_role("button", name="Ankstesnės miniatiūros")).to_be_visible()
        self.assertGreater(strip.evaluate("el => el.scrollLeft"), 0)
        # The arrows of the strip move the row, not the photo.
        self.page.get_by_role("button", name="Ankstesnės miniatiūros").click()
        self.retry(lambda: self.assertFalse(in_view(total - 1)), "the row moved back")
        expect(self.counter(total, total)).to_be_visible()


class Lightbox(PhotoCase):
    """A click on the big photo opens it full screen (the Lightbox primitive, lib/ui)."""

    def lightbox(self):
        return self.page.get_by_role("dialog", name=re.compile(r"nuotraukos$"))

    def open_lightbox(self) -> int:
        total = self.open_with_three_photos()
        self.page.get_by_role("button", name="Atidaryti nuotrauką per visą ekraną").click()
        expect(self.lightbox()).to_be_visible()
        return total

    def box_counter(self, number: int, total: int):
        return self.lightbox().get_by_text(f"{number} / {total}", exact=True)

    def test_a_click_on_the_photo_opens_it_and_escape_closes_it(self):
        total = self.open_lightbox()
        expect(self.box_counter(1, total)).to_be_visible()
        expect(
            self.lightbox().get_by_role("img", name=re.compile(r"nuotrauka 1 iš 3$"))
        ).to_be_visible()
        # The focus is inside, and the page behind does not scroll.
        self.assertTrue(self.page.evaluate("document.activeElement.closest('dialog') !== null"))
        self.assertEqual("hidden", self.page.evaluate("document.documentElement.style.overflow"))

        self.page.keyboard.press("ArrowRight")
        expect(self.box_counter(2, total)).to_be_visible()
        self.page.keyboard.press("Escape")
        expect(self.lightbox()).to_be_hidden()
        # The closed lightbox unmounts its contents; until then its counter is a second match.
        expect(self.page.locator("dialog").get_by_text(f"2 / {total}", exact=True)).to_have_count(0)
        # The page behind follows the photo that was last looked at, and has its scroll back.
        expect(self.counter(2, total)).to_be_visible()
        self.assertEqual("", self.page.evaluate("document.documentElement.style.overflow"))
        # The focus went back to what opened it.
        expect(
            self.page.get_by_role("button", name="Atidaryti nuotrauką per visą ekraną")
        ).to_be_focused()

    def test_the_buttons_wrap_round_and_the_close_button_closes(self):
        total = self.open_lightbox()
        self.lightbox().get_by_role("button", name="Ankstesnė nuotrauka").click()
        expect(self.box_counter(total, total)).to_be_visible()
        self.lightbox().get_by_role("button", name="Kita nuotrauka").click()
        expect(self.box_counter(1, total)).to_be_visible()
        self.page.keyboard.press("ArrowLeft")
        expect(self.box_counter(total, total)).to_be_visible()
        thumb = self.lightbox().get_by_role("list", name="Nuotraukos").get_by_role("button")
        thumb.nth(1).click()
        expect(self.box_counter(2, total)).to_be_visible()
        self.lightbox().get_by_role("button", name="Uždaryti").click()
        expect(self.lightbox()).to_be_hidden()

    def test_the_backdrop_closes_but_the_photo_does_not(self):
        self.open_lightbox()
        self.lightbox().get_by_role("img", name=re.compile(r"nuotrauka 1 iš 3$")).click()
        expect(self.lightbox()).to_be_visible()
        self.page.mouse.click(8, 400)  # the bare stage, left of the photo
        expect(self.lightbox()).to_be_hidden()

    def test_a_swipe_browses_in_the_lightbox_on_a_phone(self):
        self.page.set_viewport_size(PHONE)
        total = self.open_lightbox()
        self.lightbox().evaluate(
            """(el) => {
                const fire = (type, x) => el.dispatchEvent(new PointerEvent(type, {
                    bubbles: true, pointerId: 3, pointerType: 'touch', isPrimary: true,
                    clientX: x, clientY: 300 }));
                fire('pointerdown', 250);
                fire('pointerup', 100);
            }"""
        )
        expect(self.box_counter(2, total)).to_be_visible()

    def test_the_design_page_shows_it(self):
        self.open("/ui")
        self.page.get_by_role("button", name="Nuotraukos per visą ekraną").click()
        expect(self.lightbox()).to_be_visible()
        expect(self.box_counter(1, 6)).to_be_visible()
        self.page.keyboard.press("Escape")
        expect(self.lightbox()).to_be_hidden()


class PhotoBrowsingOnAPhone(PhotoCase):
    viewport = PHONE

    def test_the_arrows_are_big_enough_to_hit_and_fit_the_screen(self):
        self.open_with_three_photos()
        for name in ("Ankstesnė nuotrauka", "Kita nuotrauka"):
            box = self.page.get_by_role("button", name=name).bounding_box()
            self.assertGreaterEqual(min(box["width"], box["height"]), 40, name)
            self.assertGreaterEqual(box["x"], 0, name)
            self.assertLessEqual(box["x"] + box["width"], PHONE["width"], name)
        overflow = self.page.evaluate(
            "document.documentElement.scrollWidth - document.documentElement.clientWidth"
        )
        self.assertLessEqual(overflow, 0, "the page scrolls sideways at 390 px")

    def test_a_swipe_changes_the_photo(self):
        total = self.open_with_three_photos()
        stage = self.page.locator("div.touch-pan-y")  # the box round the big photo

        def swipe(dx: int, dy: int = 0) -> None:
            stage.evaluate(
                """(el, [dx, dy]) => {
                    const at = el.getBoundingClientRect();
                    const x = at.left + at.width / 2, y = at.top + at.height / 2;
                    const fire = (type, cx, cy) => el.dispatchEvent(new PointerEvent(type, {
                        bubbles: true, pointerId: 7, pointerType: 'touch', isPrimary: true,
                        clientX: cx, clientY: cy }));
                    fire('pointerdown', x, y);
                    fire('pointerup', x + dx, y + dy);
                }""",
                [dx, dy],
            )

        swipe(-120)  # to the left: the next photo
        expect(self.counter(2, total)).to_be_visible()
        swipe(120)  # to the right: the previous one
        expect(self.counter(1, total)).to_be_visible()
        swipe(120)  # before the first one: round to the last
        expect(self.counter(3, total)).to_be_visible()
        swipe(-20)  # too short
        swipe(-100, 90)  # mostly vertical: the page scrolls, the photo stays
        self.page.wait_for_timeout(300)
        expect(self.counter(3, total)).to_be_visible()


class CardPhotos(PhotoCase):
    """/listings: a card's photo opens the photos full screen, "Plačiau" opens the ad."""

    def test_the_card_photo_opens_the_lightbox_not_the_ad(self):
        self.open("/listings")
        card = self.card(KURMAICIAI)
        card.get_by_role("button", name=re.compile(r"^Žiūrėti nuotraukas")).click()
        lightbox = self.page.get_by_role("dialog", name=re.compile(r"nuotraukos$"))
        expect(lightbox).to_be_visible()
        expect(self.page).to_have_url(re.compile(r"/listings(\?|$)"))
        expect(lightbox.get_by_text("1 / 3", exact=True)).to_be_visible()
        self.page.keyboard.press("ArrowRight")
        expect(lightbox.get_by_text("2 / 3", exact=True)).to_be_visible()
        self.page.keyboard.press("Escape")
        expect(lightbox).to_be_hidden()
        expect(self.page).to_have_url(re.compile(r"/listings(\?|$)"))

    def test_a_card_whose_photo_failed_shows_no_photo_count(self):
        self.open("/listings")
        card = self.card(KURMAICIAI)
        expect(card.get_by_text("3 nuotr.", exact=True)).to_be_visible()
        # Same card, photos dead: the tile says so and no count points at nothing.
        self.page.route(f"{PHOTO_HOST}/**", lambda route: route.abort())
        self.open("/listings")
        card = self.card(KURMAICIAI)
        expect(card.get_by_text("Nėra nuotraukos", exact=True)).to_be_visible()
        expect(card.get_by_text("3 nuotr.", exact=True)).to_have_count(0)

    def test_placiau_opens_the_ad(self):
        self.open("/listings")
        self.card(KURMAICIAI).get_by_role("link", name="Plačiau").click()
        listing = self.api.listing_id(KURMAICIAI)
        expect(self.page).to_have_url(re.compile(rf"/listings/{listing}$"))
        expect(self.page.get_by_role("heading", level=1)).to_contain_text(KURMAICIAI)
