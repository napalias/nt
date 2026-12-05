"""Facebook group spider against saved pages and a stand-in browser page (no network).

    bash scripts/wt.sh scrapers python -m unittest discover -s tests -p "test_spider_facebook.py"

`facebook_group_signed_out.html` is the real signed-out page of the group (2026-12-04), trimmed
and with every name, profile link, id and photo URL replaced. It held no house or plot for sale
in the district, so `facebook_group_variants.html` carries made-up posts in the same markup for
the cases it lacked. `facebook_group_photos.html` is made up too: avatars and photos.
`FakePage` stands in for the browser to test the scroll and the wall.
"""

import asyncio
import random
import unittest
from unittest import mock

from apps.listings.blocks import NEEDS_HUMAN_STAT, BlockKind, stat_key
from apps.listings.sources import SCAN_AREA, get_source
from scrapy.http import HtmlResponse
from scrapy_playwright.page import PageMethod
from spider_helpers import (
    PLACEHOLDERS,
    collect_start,
    dumped,
    make_response,
    make_spider,
    read_fixture,
    run_pipelines,
    walk_ends,
)

from realestate_spiders.browser_session import BrowserSessionSpider
from realestate_spiders.spiders.listings import facebook
from realestate_spiders.spiders.listings.base import ListingSpider
from realestate_spiders.spiders.listings.facebook import (
    FacebookSpider,
    FeedCapture,
    Post,
    posts_on,
    read_feed,
)

GROUP_URL = "https://www.facebook.com/groups/2488585661395710/"
POST = "https://www.facebook.com/groups/2488585661395710/posts/{}/"
REAL = "facebook_group_signed_out.html"
VARIANTS = "facebook_group_variants.html"
PHOTOS = "facebook_group_photos.html"


def spider(**kwargs) -> FacebookSpider:
    return make_spider(FacebookSpider, **kwargs)


def page(fixture: str) -> HtmlResponse:
    return make_response(GROUP_URL, read_fixture(fixture), index_url=GROUP_URL, page=1)


def parsed(sp: FacebookSpider, fixture: str) -> list:
    return list(sp.parse_index(page(fixture)))


def items_of(sp: FacebookSpider, fixture: str) -> list:
    return [out for out in parsed(sp, fixture) if not hasattr(out, "callback")]


def by_id(items) -> dict:
    return {item["source_id"]: item for item in items}


class RegistryAndRequestTest(unittest.TestCase):
    def test_uses_the_shared_base_and_the_profile_mixin(self) -> None:
        self.assertTrue(issubclass(FacebookSpider, ListingSpider))
        self.assertTrue(issubclass(FacebookSpider, BrowserSessionSpider))

    def test_registered_off_with_both_scans_on_the_one_group_page(self) -> None:
        source = get_source("facebook")
        self.assertFalse(source.enabled)
        self.assertTrue(source.mixed_feed)
        self.assertEqual(source.target("house").start_urls, (GROUP_URL,))
        self.assertEqual(source.target("plot").start_urls, (GROUP_URL,))
        self.assertEqual(spider(target="plot").target, "plot")

    def test_one_page_load_per_scan_whatever_max_pages_says(self) -> None:
        for args in ({}, {"max_pages": "0"}, {"max_pages": "5"}):
            sp = spider(**args)
            self.assertEqual(sp.max_pages, 1, args)
            requests = collect_start(sp)
            self.assertEqual([r.url for r in requests], [GROUP_URL])

    def test_the_load_is_a_browser_page_never_retried(self) -> None:
        (request,) = collect_start(spider())
        meta = request.meta
        self.assertTrue(meta["playwright"])
        self.assertTrue(meta["dont_retry"])  # a retry would be a second page load
        self.assertGreaterEqual(meta["download_timeout"], 120)
        (method,) = meta["playwright_page_methods"]
        self.assertIsInstance(method, PageMethod)
        self.assertIs(method.method, read_feed)
        self.assertEqual(meta["playwright_page_goto_kwargs"]["wait_until"], "domcontentloaded")
        self.assertEqual(request.callback, request.callback.__self__.parse_index)

    def test_polite_settings_and_the_browsers_own_headers(self) -> None:
        settings = FacebookSpider.custom_settings
        self.assertGreaterEqual(settings["DOWNLOAD_DELAY"], 30)
        self.assertEqual(settings["CONCURRENT_REQUESTS_PER_DOMAIN"], 1)
        self.assertIsNone(settings["PLAYWRIGHT_PROCESS_REQUEST_HEADERS"])
        self.assertGreaterEqual(get_source("facebook").delay_s, 30)

    def test_the_index_page_asks_for_no_other_page(self) -> None:
        sp = spider()
        out = parsed(sp, REAL)
        self.assertFalse([o for o in out if hasattr(o, "callback")])
        # A feed has no last page: one page load is a cut walk, never a complete one.
        self.assertEqual(walk_ends(sp), {"cut": 1})


class SignedOutPageTest(unittest.TestCase):
    """The real page: what a visitor without an account got on 2026-12-04."""

    def test_every_post_on_the_page_once_with_its_own_permalink(self) -> None:
        posts = posts_on(page(REAL))
        self.assertEqual(len(posts), 10)
        self.assertEqual(len({p.post_id for p in posts}), 10)
        for post in posts:
            self.assertEqual(post.url, POST.format(post.post_id))
        sp = spider()
        parsed(sp, REAL)
        self.assertEqual(sp.crawler.stats.get_value("nt/links_seen"), 10)

    def test_comments_are_never_read_as_the_post(self) -> None:
        wanted = next(p for p in posts_on(page(REAL)) if "Ieškau pirkti" in p.text)
        self.assertNotIn("Rubuliu", wanted.text)
        self.assertEqual(len(posts_on(page(REAL))), 10)  # the comment is not a post either

    def test_marketplace_listing_fields(self) -> None:
        posts = {p.post_id: p for p in posts_on(page(REAL))}
        flat = posts["9000000000000006"]
        self.assertEqual(flat.listing_title, "PARDUODAMAS NAUJAI ĮRENGTAS 2 KAMBARIŲ BUTAS.")
        self.assertEqual(flat.price_text, "55 000 €")
        self.assertEqual(flat.listing_place, "Darbėnai")
        self.assertEqual(flat.listing_id, "9000000000000007")
        self.assertEqual(len(flat.photos), 5)
        self.assertEqual(flat.posted, "2026 m. Gruodis 3 d., Ketvirtadienis, 12:17")

    def test_a_text_cut_by_see_more_is_marked(self) -> None:
        posts = {p.post_id: p for p in posts_on(page(REAL))}
        self.assertTrue(posts["9000000000000008"].truncated)
        self.assertNotIn("Žr. daugiau", posts["9000000000000008"].text)
        self.assertFalse(posts["9000000000000010"].truncated)

    def test_an_unavailable_post_has_no_text(self) -> None:
        posts = {p.post_id: p for p in posts_on(page(REAL))}
        self.assertEqual(posts["9000000000000016"].text, "")

    def test_none_of_the_real_posts_is_an_offer_in_the_district(self) -> None:
        for target in ("house", "plot"):
            self.assertEqual(items_of(spider(target=target), REAL), [], target)

    def test_why_each_real_post_is_left_out(self) -> None:
        reasons = {p.post_id: facebook.judge(p, "house").reason for p in posts_on(page(REAL))}
        self.assertEqual(reasons["9000000000000001"], "wanted")  # Perku sklypą
        self.assertEqual(reasons["9000000000000003"], "wanted")  # Ieškau pirkti butą ar namą
        self.assertEqual(reasons["9000000000000006"], "flat")  # a flat with land
        self.assertEqual(reasons["9000000000000008"], "outside the district")  # Skuodo r.
        self.assertEqual(reasons["9000000000000016"], "no text")
        self.assertEqual(reasons["9000000000000017"], "wanted")  # Gal kas parduoda butą
        self.assertEqual(reasons["9000000000000019"], "rent")
        for post_id in ("9000000000000010", "9000000000000012", "9000000000000014"):
            self.assertEqual(reasons[post_id], "no house or plot word")  # lamps, wallet, slippers


class OffersTest(unittest.TestCase):
    """The made-up posts: which become items, and what an item carries."""

    def test_the_house_scan_keeps_the_houses_in_the_district(self) -> None:
        items = by_id(items_of(spider(), VARIANTS))
        self.assertEqual(
            sorted(items), ["8000000000000001", "8000000000000005", "8000000000000009"]
        )
        for item in items.values():
            self.assertEqual(item["property_type"], "house")
            self.assertEqual(item["listing_type"], "sale")
            self.assertTrue(item["_house_ad_heuristic"])

    def test_the_plot_scan_keeps_the_plot(self) -> None:
        items = by_id(items_of(spider(target="plot"), VARIANTS))
        self.assertEqual(sorted(items), ["8000000000000002"])
        self.assertEqual(items["8000000000000002"]["property_type"], "plot")

    def test_reasons_for_the_made_up_posts(self) -> None:
        posts = {p.post_id: p for p in posts_on(page(VARIANTS))}
        reason = {k: facebook.judge(p, "house").reason for k, p in posts.items()}
        self.assertEqual(reason["8000000000000003"], "rent")
        self.assertEqual(reason["8000000000000004"], "wanted")
        self.assertEqual(reason["8000000000000006"], "outside the district")  # Palangoje
        self.assertEqual(reason["8000000000000007"], "outside the district")  # Kretingalėje
        self.assertEqual(reason["8000000000000008"], "outside the district")  # Kretingos g.
        self.assertEqual(reason["8000000000000002"], "a plot")
        self.assertEqual(facebook.judge(posts["8000000000000001"], "plot").reason, "a house")

    def test_house_fields(self) -> None:
        item = by_id(items_of(spider(), VARIANTS))["8000000000000001"]
        self.assertEqual(item["url"], POST.format("8000000000000001"))
        self.assertEqual(item["source"], "facebook")
        self.assertEqual(item["title"], "Namas Darbėnuose")
        self.assertEqual(item["price"], 85000.0)
        self.assertEqual(item["currency"], "EUR")
        self.assertEqual(item["city"], "Darbėnai")
        self.assertEqual(item["address"], "Darbėnai, Kretingos r. sav.")
        self.assertEqual(item["municipality"], SCAN_AREA.municipality)
        self.assertEqual(item["area_sqm"], 120.0)
        self.assertEqual(item["plot_area_ares"], 15.0)
        self.assertEqual(
            item["photo_urls"],
            [
                "https://scontent.fplq1-2.fna.fbcdn.net/v/t39.30808-6/200000001_n.jpg"
                "?stp=dst-jpg_s600x600&_nc_cat=1&oh=00_redacted&oe=693A0000",
                "https://scontent.fplq1-2.fna.fbcdn.net/v/t39.30808-6/200000002_n.jpg"
                "?stp=dst-jpg_s600x600&_nc_cat=1&oh=00_redacted&oe=693A0000",
            ],
        )
        self.assertIn("Parduodamas mūrinis namas Darbėnuose", item["description"])
        self.assertEqual(item["raw_data"]["listing_id"], "8100000000000001")
        self.assertEqual(item["raw_data"]["posted"], "2026 m. Gruodis 5 d., Šeštadienis, 09:15")
        self.assertFalse(item["raw_data"]["text_truncated"])

    def test_no_price_words_and_a_cut_text(self) -> None:
        item = by_id(items_of(spider(), VARIANTS))["8000000000000005"]
        self.assertIsInstance(item["price"], str)
        self.assertIn("sutartin", item["price"])
        self.assertEqual(item["city"], "Kartena")
        self.assertTrue(item["raw_data"]["text_truncated"])
        self.assertNotIn("Žr. daugiau", item["description"])
        self.assertEqual(item["photo_urls"], [])

    def test_the_listing_place_stands_in_when_the_text_names_none(self) -> None:
        item = by_id(items_of(spider(), VARIANTS))["8000000000000009"]
        self.assertEqual(item["city"], "Kretinga")
        self.assertEqual(item["price"], 1000000.0)
        self.assertEqual(item["title"], "Medinis namas")

    def test_plot_fields(self) -> None:
        item = by_id(items_of(spider(target="plot"), VARIANTS))["8000000000000002"]
        self.assertEqual(item["price"], 25000.0)
        self.assertEqual(item["plot_area_ares"], 12.0)
        self.assertEqual(item["city"], "Kurmaičiai")
        self.assertEqual(
            item["title"], "Parduodu 12 a namų valdos sklypą Kurmaičiuose, Kretingos r."
        )
        self.assertNotIn("area_sqm", item)
        self.assertEqual(len(item["photo_urls"]), 1)
        self.assertIsNone(item["raw_data"].get("listing_id"))

    def test_no_name_phone_email_or_profile_anywhere_in_an_item(self) -> None:
        items = items_of(spider(), VARIANTS) + items_of(spider(target="plot"), VARIANTS)
        self.assertEqual(len(items), 4)
        for item in items:
            text = dumped(item)
            for placeholder in (*PLACEHOLDERS, "Agentas", "profile.placeholder", "/photo/"):
                self.assertNotIn(placeholder, text, item["source_id"])
            self.assertNotIn("Siųsti pranešimą", text)

    def test_items_pass_the_listing_pipelines(self) -> None:
        for target, post_id in (("house", "8000000000000001"), ("plot", "8000000000000002")):
            sp = spider(target=target)
            item = by_id(items_of(sp, VARIANTS))[post_id]
            item.pop("_house_ad_heuristic", None)
            item = run_pipelines(sp, item)
            self.assertEqual(item["property_type"], target)
            self.assertEqual(float(item["price"]), {"house": 85000.0, "plot": 25000.0}[target])

    def test_with_the_judge_on_a_doubtful_house_post_is_kept_for_it(self) -> None:
        with mock.patch("apps.classifier.ingest.screens_active", return_value=True):
            items = by_id(items_of(spider(), VARIANTS))
        self.assertFalse(items["8000000000000003"]["_house_ad_heuristic"])  # the rental
        self.assertNotIn("8000000000000006", items)  # outside the district: a hard filter
        self.assertNotIn("8000000000000002", items)  # the plot belongs to the plot scan

    def test_the_plot_scan_never_defers_to_the_house_judge(self) -> None:
        with mock.patch("apps.classifier.ingest.screens_active", return_value=True):
            items = by_id(items_of(spider(target="plot"), VARIANTS))
        self.assertEqual(sorted(items), ["8000000000000002"])


def made(text: str, *, title: str = "", listing: bool = False, place: str = "") -> Post:
    """A post written by hand: its lines are the lines of `text`."""
    return Post(
        post_id="7000000000000001",
        url=POST.format("7000000000000001"),
        lines=tuple(text.split("\n")),
        truncated=False,
        posted="",
        listing_id="7100000000000001" if listing else "",
        listing_title=title,
        listing_place=place,
    )


def reason(text: str, target: str = "house", **kwargs) -> str:
    return facebook.judge(made(text, **kwargs), target).reason


def stored(text: str, target: str, **kwargs) -> bool:
    """Whether the `target` scan stores a post with this text (the judge is off)."""
    item = spider(target=target)._item(made(text, **kwargs), page(VARIANTS))
    return item is not None and bool(item["_house_ad_heuristic"])


class FlatKindWantedAndRentTest(unittest.TestCase):
    """R1 to R4 of the audit: what is a flat, a plot, a wanted post and a rental."""

    def test_a_flat_in_a_house_is_a_flat_not_a_house(self) -> None:
        text = "Parduodamas 2 kambarių butas Kretingoje, mūrinio namo 3 aukšte. Kaina 65000 €"
        self.assertEqual(reason(text), "flat")
        self.assertFalse(stored(text, "house"))
        self.assertFalse(stored(text, "plot"))

    def test_a_house_word_before_the_flat_word_keeps_the_house(self) -> None:
        text = "Parduodamas namas Kretingoje, kitoje namo pusėje butas šeimininkui. Kaina 90000 €"
        self.assertEqual(reason(text), "")

    def test_a_plot_where_a_house_may_be_built_is_a_plot(self) -> None:
        text = "Parduodamas 12 a sklypas Kretingoje, galima statyti namą. Kaina 20000 €"
        self.assertEqual(reason(text, "plot"), "")
        self.assertTrue(stored(text, "plot"))
        self.assertFalse(stored(text, "house"))
        self.assertEqual(reason(text, "house"), "a plot")

    def test_the_kind_word_that_comes_first_decides(self) -> None:
        house = "Parduodamas namas Kretingoje su 15 a sklypu. Kaina 90000 €"
        self.assertTrue(stored(house, "house"))
        self.assertFalse(stored(house, "plot"))

    def test_wanted_posts_are_not_sales_whatever_they_carry(self) -> None:
        text = "Pirksiu sklypą Kretingos rajone"
        for target in ("house", "plot"):
            self.assertEqual(reason(text, target, listing=True), "wanted", target)
            self.assertFalse(stored(text, target, listing=True), target)
        text = "Šeima norėtų įsigyti sodybą Kretingos rajone. Jei parduodate, rašykite"
        self.assertEqual(reason(text), "wanted")
        self.assertFalse(stored(text, "house"))
        for wanted in (
            "Pirksime namą Kretingoje",
            "Domina namas Kretingoje, gali būti senas",
            "Ieškome sodybos Kretingos r.",
            "Ieskom namo Kretingoje",
            "Norime isigyti namą Kretingoje",
        ):
            self.assertEqual(reason(wanted), "wanted", wanted)

    def test_a_sale_in_the_posters_own_voice_stays_a_sale(self) -> None:
        for sale in (
            "Parduodu namą Kretingoje. Domina tik rimti pirkėjai",
            "Parduodame namą Kretingoje. Kaina 80000 €",
            "Kretingoje parduoda namą savininkas",
        ):
            self.assertEqual(reason(sale), "", sale)

    def test_only_a_sale_verb_in_the_posters_voice_counts_as_a_sale(self) -> None:
        for other in (
            "Namas Kretingoje, jei parduodate, rašykite",
            "Namas Kretingoje, parduodantys",
        ):
            self.assertEqual(reason(other), "not for sale", other)
        # A Marketplace listing on a post with no wanted word still stands for a sale.
        self.assertEqual(reason("Namas Kretingoje", listing=True), "")

    def test_rent_is_judged_by_its_word_forms_in_the_opening_before_any_sale_verb(self) -> None:
        self.assertEqual(reason("Išnuomojamas namas Kretingoje"), "rent")
        self.assertEqual(reason("Nuomojamas namas Kretingoje, 500 € per mėn."), "rent")
        self.assertEqual(reason("Namas Kretingoje nuomai"), "rent")
        self.assertEqual(reason("Namas Kretingoje, nuomos kaina 500 €"), "rent")
        # The sale verb stands first: a rental next door is not this post's offer.
        near = "Parduodamas sklypas Kretingoje 15 a., šalia nuomojami namai"
        self.assertEqual(reason(near, "plot"), "")
        self.assertTrue(stored(near, "plot"))
        opinion = "Parduodamas namas Kretingoje. Mano nuomone, puiki vieta"
        self.assertEqual(reason(opinion), "")
        self.assertTrue(stored(opinion, "house"))
        # Far past the opening a rental word says nothing.
        late = "Parduodamas namas Kretingoje. " + "Gražus ir tvarkingas. " * 15 + "Nuomojami butai."
        self.assertEqual(reason(late), "")

    def test_inputs_the_audit_found_correct_stay_correct(self) -> None:
        self.assertEqual(reason("Parduodamas namas Palangoje"), "outside the district")
        self.assertEqual(
            reason("Parduodamas namas", listing=True, place="Klaipėda"), "outside the district"
        )
        self.assertEqual(
            reason("Parduodamas namas Kretingos g., Klaipėdoje"), "outside the district"
        )
        self.assertEqual(reason("Parduodamas namas netoli Palangos, Kretingos r."), "")
        gaudutis = facebook.judge(made("Parduodamas namas Salantų sen. Gaudučiuose"), "house")
        self.assertEqual((gaudutis.reason, gaudutis.place), ("", "Salantai"))
        garden = facebook.judge(made("Parduodamas sodo namas Darbėnuose, 6 arai"), "house")
        self.assertEqual((garden.reason, garden.place), ("", "Darbėnai"))
        self.assertEqual(reason("Išnuomojamas namas Kretingoje"), "rent")
        self.assertEqual(reason("Keičiu namą Kretingoje į butą"), "not for sale")
        self.assertEqual(reason("Parduodamas namas, kaina sutartinė"), "no place")


class TitleTest(unittest.TestCase):
    def test_the_title_is_the_first_line_of_the_cleaned_description(self) -> None:
        text = "Agentas Pavardenis, tel. +370 600 00000\nParduodamas namas Kretingoje, 120 kv. m."
        item = spider()._item(made(text), page(VARIANTS))
        self.assertIsNotNone(item)
        self.assertEqual(item["title"], "Parduodamas namas Kretingoje, 120 kv. m.")
        self.assertNotIn("Agentas", dumped(item))
        self.assertNotIn("+370", dumped(item))

    def test_a_marketplace_title_still_wins(self) -> None:
        item = spider()._item(made("Parduodamas namas Kretingoje", title="Namas"), page(VARIANTS))
        self.assertEqual(item["title"], "Namas")


class PhotosTest(unittest.TestCase):
    """Made-up markup with a profile picture drawn as an svg image and as a linked img."""

    def posts(self) -> dict:
        return {p.post_id: p for p in posts_on(page(PHOTOS))}

    def test_an_svg_avatar_is_never_a_photo(self) -> None:
        post = self.posts()["6000000000000001"]
        self.assertEqual(post.photos, ("https://scontent.example.invalid/photo.jpg",))

    def test_an_image_inside_a_link_to_a_profile_is_never_a_photo(self) -> None:
        post = self.posts()["6000000000000002"]
        self.assertEqual(post.photos, ("https://scontent.example.invalid/photo2.jpg",))

    def test_no_avatar_reaches_an_item(self) -> None:
        for post in self.posts().values():
            item = spider()._item(post, page(PHOTOS))
            self.assertIsNotNone(item)
            self.assertFalse([u for u in item["photo_urls"] if "avatar" in u])


class CapturedPageTest(unittest.TestCase):
    """The callback reads what `read_feed` kept, not the page as it stood at the end."""

    def response(self, capture: FeedCapture | None, body: str) -> HtmlResponse:
        method = PageMethod(read_feed, "/groups/2488585661395710")
        method.result = capture
        return make_response(
            GROUP_URL, body, index_url=GROUP_URL, page=1, playwright_page_methods=[method]
        )

    def test_the_kept_snapshot_is_parsed(self) -> None:
        capture = FeedCapture(html=read_fixture(VARIANTS), steps=1, wall=True)
        sp = spider()
        out = list(sp.parse_index(self.response(capture, "<html><body>wall</body></html>")))
        self.assertEqual(len([o for o in out if not hasattr(o, "callback")]), 3)

    def test_no_snapshot_means_nothing_is_read(self) -> None:
        capture = FeedCapture(html=None, wall=True, landed=GROUP_URL)
        sp = spider()
        with self.assertLogs(sp.logger.logger, "WARNING"):
            out = list(sp.parse_index(self.response(capture, read_fixture(VARIANTS))))
        self.assertEqual(out, [])
        self.assertEqual(walk_ends(sp), {"empty": 1})

    def test_a_wall_at_load_with_nothing_read_is_recorded_as_a_login_block(self) -> None:
        capture = FeedCapture(html=None, wall=True, landed=GROUP_URL)
        sp = spider()
        with self.assertLogs(sp.logger.logger, "WARNING"):
            out = list(sp.parse_index(self.response(capture, read_fixture(VARIANTS))))
        self.assertEqual(out, [])
        stats = sp.crawler.stats
        self.assertEqual(stats.get_value(stat_key(BlockKind.LOGIN)), 1)
        self.assertEqual(stats.get_value(NEEDS_HUMAN_STAT), 1)

    def test_a_page_with_posts_records_no_block(self) -> None:
        for wall in (False, True):  # a wall met while scrolling keeps the copy before it
            capture = FeedCapture(html=read_fixture(VARIANTS), steps=1, wall=wall)
            sp = spider()
            list(sp.parse_index(self.response(capture, "<html></html>")))
            stats = sp.crawler.stats
            self.assertIsNone(stats.get_value(stat_key(BlockKind.LOGIN)), wall)
            self.assertIsNone(stats.get_value(NEEDS_HUMAN_STAT), wall)

    def test_a_page_that_is_not_the_group_is_left_to_the_block_detection(self) -> None:
        capture = FeedCapture(html=None, wall=False, landed="https://www.facebook.com/login/")
        sp = spider()
        with self.assertLogs(sp.logger.logger, "WARNING"):
            list(sp.parse_index(self.response(capture, "<html></html>")))
        self.assertIsNone(sp.crawler.stats.get_value(stat_key(BlockKind.LOGIN)))
        self.assertIsNone(sp.crawler.stats.get_value(NEEDS_HUMAN_STAT))


# --- The browser page -----------------------------------------------------------------------


class FakeLocator:
    def __init__(self, page: "FakePage", selector: str) -> None:
        self.page, self.selector = page, selector

    async def count(self) -> int:
        if self.selector == facebook.WALL_SELECTOR:
            return 1 if self.page.wall else 0
        if self.selector == facebook.ARTICLES and self.page.feed:
            return self.page.feed.pop(0) if len(self.page.feed) > 1 else self.page.feed[0]
        return 0

    def get_by_role(self, role: str, name: str, exact: bool = False) -> "FakeButton":
        return FakeButton(self.page, name, in_dialog=True)


class FakeButton:
    def __init__(self, page: "FakePage", name: str, in_dialog: bool = False) -> None:
        self.page, self.name, self.in_dialog = page, name, in_dialog

    async def count(self) -> int:
        return 1 if self.name in self.page.buttons else 0

    @property
    def first(self) -> "FakeButton":
        return self

    async def click(self, timeout: float) -> None:
        self.page.clicked.append(self.name)
        self.page.buttons.discard(self.name)
        if self.in_dialog and self.page.closable:
            self.page.wall = False


class FakeMouse:
    def __init__(self, page: "FakePage") -> None:
        self.page = page

    async def wheel(self, dx: float, dy: float) -> None:
        self.page.scrolls += 1
        self.page.html = f"<html>after scroll {self.page.scrolls}</html>"
        if self.page.scrolls == self.page.wall_after:
            self.page.wall = True


class FakePage:
    """A group page: a cookie button, a closable login prompt, a wall after N scrolls."""

    def __init__(
        self,
        url: str = GROUP_URL,
        *,
        prompt: bool = True,
        closable: bool = True,
        wall_after: int = 0,
    ) -> None:
        self.url = url
        self.wall = prompt
        self.closable = closable
        self.wall_after = wall_after
        self.buttons = {"Atmesti nebūtinus slapukus", "Uždaryti"} if prompt else set()
        self.clicked: list[str] = []
        self.scrolls = 0
        self.html = "<html>loaded</html>"
        self.mouse = FakeMouse(self)
        self.feed: list[int] = []  # article counts the feed shows, one per check

    async def content(self) -> str:
        return self.html

    def locator(self, selector: str) -> FakeLocator:
        return FakeLocator(self, selector)

    def get_by_role(self, role: str, name: str, exact: bool = False) -> FakeButton:
        return FakeButton(self, name)


def run_feed(fake: FakePage) -> tuple[FeedCapture, list[float]]:
    waits: list[float] = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)

    capture = asyncio.run(
        read_feed(fake, "/groups/2488585661395710", sleep=sleep, rng=random.Random(1))
    )
    return capture, waits


class ReadFeedTest(unittest.TestCase):
    def test_signed_out_it_stops_at_the_wall_and_keeps_the_page_from_before_it(self) -> None:
        fake = FakePage(wall_after=2)
        capture, _ = run_feed(fake)
        self.assertEqual(fake.clicked, ["Atmesti nebūtinus slapukus", "Uždaryti"])
        self.assertEqual(fake.scrolls, 2)
        self.assertTrue(capture.wall)
        self.assertEqual(capture.html, "<html>after scroll 1</html>")
        self.assertEqual(capture.steps, 2)
        self.assertEqual(len(capture.articles), 2)  # a copy before scrolling and after step 1

    def test_signed_in_it_scrolls_the_bounded_number_of_steps(self) -> None:
        fake = FakePage(prompt=False)
        capture, waits = run_feed(fake)
        self.assertEqual(fake.clicked, [])
        self.assertEqual(fake.scrolls, facebook.SCROLL_STEPS)
        self.assertLessEqual(facebook.SCROLL_STEPS, 5)
        self.assertFalse(capture.wall)
        self.assertEqual(capture.html, f"<html>after scroll {facebook.SCROLL_STEPS}</html>")
        low, high = facebook.SCROLL_WAIT_S
        self.assertGreaterEqual(low, 4)
        scroll_waits = waits[-facebook.SCROLL_STEPS :]
        self.assertTrue(all(low <= w <= high for w in scroll_waits), scroll_waits)

    def test_the_first_copy_waits_while_the_feed_grows_but_not_for_ever(self) -> None:
        fake = FakePage(prompt=False)
        fake.feed = [3, 6, 10, 10]
        capture, waits = run_feed(fake)
        self.assertEqual(waits.count(facebook.FEED_POLL_S), 3)
        self.assertEqual(capture.articles[0], 10)
        endless = FakePage(prompt=False)
        endless.feed = list(range(1, 50))
        _, waits = run_feed(endless)
        self.assertEqual(waits.count(facebook.FEED_POLL_S), facebook.FEED_POLLS)

    def test_a_wall_that_does_not_close_leaves_nothing_to_read(self) -> None:
        fake = FakePage(closable=False)
        capture, _ = run_feed(fake)
        self.assertIsNone(capture.html)
        self.assertTrue(capture.wall)
        self.assertEqual(fake.scrolls, 0)

    def test_a_page_that_is_not_the_group_is_left_alone(self) -> None:
        fake = FakePage("https://www.facebook.com/login/?next=%2Fgroups%2F2488585661395710%2F")
        capture, waits = run_feed(fake)
        self.assertIsNone(capture.html)
        self.assertEqual((fake.clicked, fake.scrolls, waits), ([], 0, []))
        self.assertIn("/login/", capture.landed)


if __name__ == "__main__":
    unittest.main()
