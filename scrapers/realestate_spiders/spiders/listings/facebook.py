"""Facebook: the public group "Nekilnojamas turtas Kretinga" (NT Kretinga), read in a browser.

Registered switched off (apps/listings/sources.py, `enabled=False`): Facebook's terms forbid
automated collection, so whether it runs is the owner's decision.

One page load a scan, never more. The request is a Playwright page of the group with one page
method, `read_feed`, which does what a person reading the group would do: it declines the
optional cookies, closes the login prompt with its own "Uždaryti" button, keeps a copy of the
page, then scrolls a few steps at a person's pace (SCROLL_STEPS, SCROLL_WAIT_S), keeping a copy
after each step. It never removes or hides anything on the page, never clicks "Žr. daugiau"
(a cut text stays cut and says so in raw_data), never opens a post, and stops at the first
login wall: what the spider reads is the last copy taken before the wall.

Signed out (measured 2026-12-04, scrapers/recon/SITES.md "facebook"): the group shows its
newest posts, about ten after the prompt is closed and a few more after one scroll, then a
login wall that locks the page. Signed in (the owner's own profile, `pnpm session facebook`,
docs/BROWSER_SESSIONS.md) the same steps would read further down the feed; that page was never
seen, so its markup is the signed-out page's by assumption only.

Which posts become items: a sale of a house, homestead, cottage, garden house or plot in
Kretinga district (`judge`). The group is a mixed feed (lamps, wallets, flats, rentals, "wanted"
posts), so this is the kretingosskelbimai model: on the house scan a post the code reads as no
house for sale goes to the judge when JEV_MODE is shadow or on (`defer_house_check`), else it is
skipped; the plot scan never defers. The district, the scan's kind and a post with no text are
hard filters. The place comes from the text (the first settlement named that is not a distance
reference or a street name, or an "X r." district), else from the Marketplace listing's place.

An item carries the post's permalink and id, its text through `clean_lines`, a price (the
Marketplace listing's, else a "Kaina ..." in the text, else the seller's "sutartinė"), the
place and the photos' source URLs. Never the poster's name, profile link, phone or e-mail:
those are not read at all, and `clean_lines` plus ScrubPipeline cut contacts from the text.

A feed has no last page. Every scan's walk ends "cut" after its one page, like any walk that
stops before the site says it is the end, so the run is never complete and removed-ad
detection never switches a post off (lifecycle.py). A post that leaves the group stays active
until `manage.py retire_listings --source facebook` switches it off by hand.

Usage:
    scrapy crawl facebook
    scrapy crawl facebook -a target=plot
"""

from __future__ import annotations

import asyncio
import logging
import random
import re
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlparse

from apps.listings.blocks import NEEDS_HUMAN_STAT, BlockKind, stat_key
from apps.listings.normalize import SETTLEMENTS
from apps.listings.sources import SCAN_AREA
from apps.listings.textnorm import fold
from parsel import Selector
from scrapy import Request
from scrapy.http import HtmlResponse, Response
from scrapy_playwright.page import PageMethod

from realestate_spiders.browser_session import BrowserSessionSpider
from realestate_spiders.items import ListingItem
from realestate_spiders.spiders.listings.base import IndexLink, ListingSpider, WalkEnd
from realestate_spiders.spiders.listings.fields import number, plot_ares, price_reading
from realestate_spiders.spiders.listings.text import clean_lines

logger = logging.getLogger(__name__)

# --- the browser page ---------------------------------------------------------------------

# A login form inside a dialog: the prompt shown on load and the wall that locks the page
# after a scroll. A login form outside a dialog (the page's top bar) is not a wall.
WALL_SELECTOR = 'div[role="dialog"] input[name="pass"]'
ARTICLES = 'div[role="feed"] div[role="article"]'
COOKIE_BUTTONS = ("Atmesti nebūtinus slapukus", "Decline optional cookies")
CLOSE_BUTTONS = ("Uždaryti", "Close")
SETTLE_S = 5.0  # after the page loads, before anything is clicked
AFTER_CLICK_S = 2.0
# Before the first copy the feed is still loading: wait while the number of articles grows,
# checking every FEED_POLL_S, at most FEED_POLLS times.
FEED_POLL_S = 2.0
FEED_POLLS = 6
SCROLL_STEPS = 3
SCROLL_PX = 1800
SCROLL_WAIT_S = (5.0, 9.0)  # a person's pace: a random wait after each scroll step
CLICK_TIMEOUT_MS = 4000
PAGE_LOAD_TIMEOUT_MS = 60_000
# The one page load, its page method included: the settle wait, two clicks and the scroll
# steps take under a minute.
DOWNLOAD_TIMEOUT_S = 180

Sleep = Callable[[float], Awaitable[Any]]


@dataclass(frozen=True)
class FeedCapture:
    """What `read_feed` kept of the page. `html` is None when nothing could be read: the page
    was not the group (a login or checkpoint page), or the login prompt would not close."""

    html: str | None
    steps: int = 0  # scroll steps taken
    wall: bool = False  # a login wall was met (and reading stopped there)
    landed: str = ""  # the page's address when reading began
    clicked: tuple[str, ...] = ()
    # Articles in the feed at each copy taken (the first before any scroll): what each scroll
    # step added, for the log.
    articles: tuple[int, ...] = ()


async def _click_first(scope: Any, names: tuple[str, ...]) -> str:
    """Click the first button named one of `names` that is on the page; its name, or ""."""
    for name in names:
        button = scope.get_by_role("button", name=name, exact=True)
        if await button.count():
            await button.first.click(timeout=CLICK_TIMEOUT_MS)
            return name
    return ""


async def _feed_loaded(page: Any, sleep: Sleep) -> None:
    """Wait (bounded) until the feed stops growing: two checks in a row with as many
    articles."""
    count = await page.locator(ARTICLES).count()
    for _ in range(FEED_POLLS):
        await sleep(FEED_POLL_S)
        again = await page.locator(ARTICLES).count()
        if again == count:
            return
        count = again


async def _wall_shown(page: Any) -> bool:
    return bool(await page.locator(WALL_SELECTOR).count())


def _on(page: Any, group_path: str) -> bool:
    return urlparse(page.url).path.rstrip("/").startswith(group_path.rstrip("/"))


async def read_feed(
    page: Any,
    group_path: str,
    *,
    sleep: Sleep = asyncio.sleep,
    rng: random.Random | None = None,
) -> FeedCapture:
    """The scrapy-playwright page method of the one request: read the group's feed as a person
    would, and keep a copy of the page from before any login wall.

    Off the group (Facebook sent the browser to a login or checkpoint page) it touches
    nothing: the response is that page, which the block detection judges. A Playwright error
    before the first copy fails the request (the walk then ends "failed"); one during the
    scroll keeps the copy already taken."""
    rng = rng or random.Random()
    if not _on(page, group_path):
        return FeedCapture(html=None, landed=page.url)
    await sleep(SETTLE_S)
    if not _on(page, group_path):
        return FeedCapture(html=None, landed=page.url)
    landed = page.url
    clicked = [name for name in [await _click_first(page, COOKIE_BUTTONS)] if name]
    if await _wall_shown(page):
        closed = await _click_first(page.locator('div[role="dialog"]'), CLOSE_BUTTONS)
        if closed:
            clicked.append(closed)
        await sleep(AFTER_CLICK_S)
    if await _wall_shown(page):
        return FeedCapture(html=None, wall=True, landed=landed, clicked=tuple(clicked))

    await _feed_loaded(page, sleep)
    html = await page.content()
    articles = [await page.locator(ARTICLES).count()]
    steps, wall = 0, False
    try:
        for _ in range(SCROLL_STEPS):
            await page.mouse.wheel(0, SCROLL_PX)
            steps += 1
            await sleep(rng.uniform(*SCROLL_WAIT_S))
            if await _wall_shown(page):
                wall = True
                break
            html = await page.content()
            articles.append(await page.locator(ARTICLES).count())
    except Exception:  # noqa: BLE001 - the copy taken before the error is still good
        logger.warning("Scrolling %s stopped after %d steps", landed, steps, exc_info=True)
    return FeedCapture(
        html=html,
        steps=steps,
        wall=wall,
        landed=landed,
        clicked=tuple(clicked),
        articles=tuple(articles),
    )


# --- the posts on a page ------------------------------------------------------------------

POST_LINK = re.compile(r"/groups/([^/?#]+)/(?:posts|permalink)/(\d+)")
LISTING_LINK = re.compile(r"/commerce/listing/(\d+)")
DATE_TEXT = re.compile(r"^\d{4} m\. ")
SEE_MORE = ("Žr. daugiau", "See more")
# Facebook writes "55 000 €" with a space between thousands; a "," would be the decimal mark.
DECIMAL_MARK = ","


@dataclass(frozen=True)
class Post:
    post_id: str
    url: str
    lines: tuple[str, ...]  # the post's own text, line by line, without "Žr. daugiau"
    truncated: bool  # Facebook cut the text ("… Žr. daugiau"); the rest is not read
    posted: str  # the date as Facebook writes it: "2026 m. Gruodis 3 d., Ketvirtadienis, 12:17"
    listing_id: str = ""  # the Marketplace listing the post carries, if any
    listing_title: str = ""
    price_text: str = ""  # "55 000 €"
    listing_place: str = ""  # "Darbėnai" (from "Darbėnai, KL")
    photos: tuple[str, ...] = ()

    @property
    def text(self) -> str:
        return "\n".join(self.lines)


def _own(node: Selector) -> bool:
    """Whether `node` belongs to the post itself, not to a comment (a nested article)."""
    return len(node.xpath('ancestor-or-self::div[@role="article"]')) <= 1


# First path segments of facebook.com links that are not a person's or page's profile.
NOT_PROFILE = frozenset(
    {"groups", "commerce", "photo", "photos", "video", "videos", "watch", "reel", "reels"}
)


def _profile_href(href: str) -> bool:
    """Whether `href` goes to a profile: `profile.php`, `people/...`, `profile.<x>`, or one
    path segment that is a user name (`/some.name`). Group, Marketplace and photo links are not."""
    parts = urlparse(href)
    if parts.netloc and not parts.netloc.endswith("facebook.com"):
        return False
    segment = parts.path.strip("/").split("/")[0].lower()
    return bool(segment) and segment not in NOT_PROFILE


def _in_profile_link(node: Selector) -> bool:
    """Whether `node` sits inside a link to a profile: a poster's avatar is never a photo."""
    return any(_profile_href(a.attrib["href"]) for a in node.xpath("ancestor::a[@href]"))


def _words(node: Selector) -> str:
    """The text of `node` without what sits inside buttons, whitespace collapsed."""
    parts = node.xpath('.//text()[not(ancestor::*[@role="button"])]').getall()
    return " ".join(" ".join(parts).split())


def _post(article: Selector) -> Post | None:
    permalink = next(
        (
            a
            for a in article.xpath(".//a[@href]")
            if POST_LINK.search(a.attrib["href"])
            and "comment_id=" not in a.attrib["href"]
            and _own(a)
        ),
        None,
    )
    if permalink is None:
        return None  # a loading placeholder, not a post
    match = POST_LINK.search(permalink.attrib["href"])
    group, post_id = match.group(1), match.group(2)
    # The date Facebook shows on hover sits right before the permalink.
    date = " ".join(_words(div) for div in permalink.xpath("preceding-sibling::div[1]"))

    lines: list[str] = []
    truncated = False
    for message in article.xpath('.//*[@data-ad-rendering-role="story_message"]'):
        if not _own(message):
            continue
        for line in message.xpath('.//div[@dir="auto"][not(.//div[@dir="auto"])]'):
            text = _words(line)
            if text:
                lines.append(text)
        buttons = message.xpath('.//*[@role="button"]')
        truncated = truncated or any(_words_all(b).startswith(SEE_MORE) for b in buttons)

    listing_id = title = price_text = place = ""
    for link in article.xpath('.//a[contains(@href, "/commerce/listing/")][.//span[@dir="auto"]]'):
        if not _own(link):
            continue
        spans = [
            _words(span)
            for span in link.xpath('.//span[@dir="auto"][not(ancestor::*[@role="button"])]')
        ]
        listing_id = LISTING_LINK.search(link.attrib["href"]).group(1)
        head = spans[0] if spans else ""
        price_text, _, where = (part.strip() for part in head.partition("·"))
        place = where.split(",")[0].strip()
        title = spans[1] if len(spans) > 1 else ""
        break

    photos: list[str] = []
    for src in article.xpath('.//img[contains(@src, "scontent")]'):
        url = src.attrib["src"]
        if _own(src) and not _in_profile_link(src) and url not in photos:
            photos.append(url)

    return Post(
        post_id=post_id,
        url=f"https://www.facebook.com/groups/{group}/posts/{post_id}/",
        lines=tuple(lines),
        truncated=truncated,
        posted=date if DATE_TEXT.match(date) else "",
        listing_id=listing_id,
        listing_title=title,
        price_text=price_text,
        listing_place=place,
        photos=tuple(photos),
    )


def _words_all(node: Selector) -> str:
    return " ".join(" ".join(node.xpath(".//text()").getall()).split())


def posts_on(response: Response | Selector) -> list[Post]:
    """Every post in the page's feed, once, in page order. Comments are not posts."""
    articles = response.xpath(
        '//div[@role="feed"]//div[@role="article"][not(ancestor::div[@role="article"])]'
    )
    posts: dict[str, Post] = {}
    for article in articles:
        post = _post(article)
        if post is not None and post.post_id not in posts:
            posts[post.post_id] = post
    return list(posts.values())


# --- which posts are offers ---------------------------------------------------------------

# Read on folded text (lower case, no diacritics), so "Ieškau" and "ieskau" are one word.
# A sale is the poster's own sale verb ("parduodu", "parduoda", "parduodamas/-a/-i/-os",
# "parduodame") or the noun "pardavimui"; never "parduodate" (a reply cue: "if you sell") or
# "parduodantys" (a wanted post's "those who sell").
SALE = re.compile(r"\bparduod(?:u|a|ame|amas|ama|ami|amos)\b|\bpardavim|\bparduos")
# Words of a wanted post. Where one stands before the post's own sale verb in the opening, the
# post is wanted; a sale verb ahead of it ("Parduodu namą. Domina tik rimti pirkėjai") keeps it
# a sale. Before the sale verb or without one in the opening, the first word decides.
WANTED = re.compile(
    r"\biesko(?:me|m)\b|\bieskau\b|\bpirks|\bisigyt|\bdomina\b|pirktum|pirkciau|\bperku\b"
    r"|\bnupirk|gal kas parduod|\biesko\s+(?:\w+\s+){0,2}(?:nam|sodyb|sklyp|but)"
)
# A rental by its word forms ("išnuomojamas", "nuomojami", "nuomai", "nuomos kaina"), never
# "nuomonė"/"nuomone" (an opinion). Judged like WANTED, in the opening and before the sale verb:
# "Išnuomojamas namas" is a rental, "Parduodamas sklypas, šalia nuomojami namai" is a sale.
RENT = re.compile(r"\b(?:is)?nuomoj|\bnuomai\b|\bnuomos kaina")
FLAT = re.compile(r"\bbut(?:as|a|ai|us)\b")
# "namų"/"namu" is left out: "namų valda" (a plot's purpose), "namų tapkės" (slippers).
HOUSE = re.compile(r"\bnam(?:as|a|o|ai|elis|eli|ukas|uka|uko)\b|sodyb|kotedz|vasarnam|sodo nam")
PLOT = re.compile(r"\bsklyp")
NO_PRICE = re.compile(r"sutartin")
PRICE_LABEL = re.compile(r"\bkain\w*", re.IGNORECASE)
OPENING_CHARS = 200

# Settlements of Kretinga district among normalize.SETTLEMENTS (Kretinga and Salantai, the
# elderships' centres and the villages the scans have met). Written from general knowledge of
# the district, not from a register: a name is here only when that is certain.
DISTRICT = frozenset(
    {
        "Kretinga",
        "Salantai",
        "Darbėnai",
        "Kartena",
        "Jokūbavas",
        "Vydmantai",
        "Kūlupėnai",
        "Žutautai",
        "Daubėnai",
        "Kumponai",
        "Kiauleikiai",
        "Rūdaičiai",
        "Žibininkai",
        "Dupulčiai",
        "Klonaičiai",
        "Jakubavai",
        "Raguviškiai",
        "Kretingsodis",
        "Grūšlaukė",
        "Laukžemė",
        "Lazdininkai",
        "Stančiai",
        "Pryšmančiai",
        "Padvariai",
        "Kurmaičiai",
        "Girkaliai",
        "Bruzdeilynas",
        "Rubuliai",
    }
)
# In normalize.SETTLEMENTS but not known for certain to be in or out of the district: such a
# name says nothing, and the next place named (or the Marketplace place) decides.
UNSURE = frozenset(
    {
        "Būbeliai",
        "Drumulis",
        "Klibiai",
        "Kluonaliai",
        "Kveciai",
        "Parąžė",
        "Sausdravai",
        "Užpelkiai",
    }
)
# Words before a place that make it a reference point, not where the property is:
# "8 km iki Kretingos", "netoli Palangos", "aplink Klaipėdą".
DISTANCE_WORDS = frozenset({"iki", "nuo", "netoli", "prie", "link", "salia", "arti", "aplink"})
STREET_WORDS = frozenset({"g", "gatve", "gatveje", "gatves", "pr", "al", "pl", "skg", "aklg"})
# The case endings a settlement's name takes in a post (folded), after its stem.
ENDINGS = frozenset(
    {
        "",
        "a",
        "as",
        "ai",
        "os",
        "oje",
        "ose",
        "u",
        "o",
        "e",
        "eje",
        "es",
        "ei",
        "ia",
        "iai",
        "iu",
        "iuose",
        "iams",
        "ius",
        "uose",
        "ams",
        "us",
        "aus",
        "is",
        "io",
        "yje",
        "ys",
        "ui",
        "oji",
        "osios",
        "ojoje",
    }
)
NOMINATIVE_ENDINGS = ("oji", "iai", "ai", "as", "is", "ys", "us", "a", "e")
MIN_STEM = 4  # shorter stems ("birz" of Biržai) would match common words ("birželio")


def _stem(key: str) -> str:
    for ending in NOMINATIVE_ENDINGS:
        if key.endswith(ending):
            return key[: -len(ending)]
    return key


STEMS: tuple[tuple[str, str], ...] = tuple(
    sorted(
        ((_stem(key), name) for key, name in SETTLEMENTS.items() if len(_stem(key)) >= MIN_STEM),
        key=lambda pair: -len(pair[0]),
    )
)
_TOKEN = re.compile(r"[^\s,;:!?()\"]+")


def settlement(word: str) -> str:
    """The settlement (nominative, normalize.SETTLEMENTS) a word names in any case, or "".
    The longest stem wins, so "Kretingalėje" is Kretingalė, not Kretinga."""
    folded = fold(word).strip(".")
    for stem, name in STEMS:
        if folded.startswith(stem) and folded[len(stem) :] in ENDINGS:
            return name
    return ""


@dataclass(frozen=True)
class Where:
    in_district: bool | None  # None: the post does not say
    place: str = ""  # a settlement in the district, when one is named


def where(text: str, listing_place: str) -> Where:
    """Is the property in Kretinga district? An "X r." / "X rajone" written in the text
    decides first, then the first settlement named (not a reference point, not a street),
    then the Marketplace listing's place."""
    tokens = _TOKEN.findall(text)
    folded = [fold(token).strip(".") for token in tokens]
    district: bool | None = None
    places: list[str] = []
    for i, word in enumerate(folded):
        before = folded[i - 1] if i else ""
        after = folded[i + 1] if i + 1 < len(folded) else ""
        if before in DISTANCE_WORDS:
            continue
        if district is None and (after == "r" or after.startswith("raj")) and len(word) > 3:
            district = word.startswith("kretingos")
            continue
        if after in STREET_WORDS or after.startswith("gatv"):
            continue
        name = settlement(tokens[i])
        if name and name not in UNSURE:
            places.append(name)
    inside = [name for name in places if name in DISTRICT]
    chip = settlement(listing_place) if listing_place else ""
    if district is not None:
        return Where(district, (inside or [chip if chip in DISTRICT else ""])[0])
    if places:
        return Where(places[0] in DISTRICT, places[0] if places[0] in DISTRICT else "")
    if chip and chip not in UNSURE:
        return Where(chip in DISTRICT, chip if chip in DISTRICT else "")
    return Where(None)


@dataclass(frozen=True)
class Verdict:
    reason: str = ""  # why the post is not an offer for this scan; "" when it is
    judge_may_differ: bool = False  # the reason is the code's reading of what is offered
    place: str = ""


def _kind(opening: str, text: str) -> str:
    """The kind word that comes first, in the opening, else in the whole text: "a plot where a
    house may be built" is a plot."""
    for part in (opening, text):
        house, plot = HOUSE.search(part), PLOT.search(part)
        if house and (not plot or house.start() < plot.start()):
            return "house"
        if plot:
            return "plot"
    return ""


def _before_sale(pattern: re.Pattern[str], opening: str) -> bool:
    """Whether `pattern` is in the opening and not after the post's own sale verb."""
    found = pattern.search(opening)
    if not found:
        return False
    sale = SALE.search(opening)
    return not sale or found.start() <= sale.start()


def _flat(opening: str) -> bool:
    """A flat word in the opening, with no house word before it ("mūrinio namo 3 aukšte" after
    "butas" is where the flat is, not a house)."""
    flat = FLAT.search(opening)
    if not flat:
        return False
    house = HOUSE.search(opening)
    return not (house and house.start() < flat.start())


def judge(post: Post, target: str) -> Verdict:
    """Whether `post` is a sale of a house (target "house") or a plot ("plot") in the district.

    The first reason found is given: "no text", then what the post offers ("wanted", "rent",
    "flat", "no house or plot word", "not for sale": the judge may read these otherwise),
    then the hard filters ("a plot" on the house scan, "a house" on the plot scan, "outside
    the district", "no place").

    The rules, all read in the opening (OPENING_CHARS after the Marketplace title):
    - wanted and rent: a WANTED or RENT word that stands before the post's own sale verb (or
      with no sale verb in the opening) decides; a sale verb first keeps the sale, so
      "Parduodamas sklypas, šalia nuomojami namai" is a plot sale and "Išnuomojamas namas" a
      rental. A Marketplace attachment never makes a wanted post a sale.
    - flat: a flat word with no house word before it ("butas ..., mūrinio namo 3 aukšte").
    - kind: the house or plot word that comes first ("sklypas, galima statyti namą" is a plot).
    - sale: the poster's own sale verb anywhere in the text, or a Marketplace attachment."""
    if not post.text and not post.listing_title:
        return Verdict("no text")
    text = fold(f"{post.listing_title}\n{post.text}")
    opening = text[: len(fold(post.listing_title)) + 1 + OPENING_CHARS]
    kind = _kind(opening, text)
    doubt = ""
    if _before_sale(WANTED, opening):
        doubt = "wanted"
    elif _before_sale(RENT, opening):
        doubt = "rent"
    elif _flat(opening):
        doubt = "flat"
    elif not kind:
        doubt = "no house or plot word"
    elif not (SALE.search(text) or post.listing_id):
        doubt = "not for sale"

    hard = ""
    if kind and kind != target:
        hard = "a plot" if kind == "plot" else "a house"
    place = where(f"{post.listing_title}\n{post.text}", post.listing_place)
    if not hard and place.in_district is False:
        hard = "outside the district"
    elif not hard and place.in_district is None:
        hard = "no place"
    reason = doubt or hard
    return Verdict(reason, bool(doubt) and not hard and target == "house", place.place)


# --- fields --------------------------------------------------------------------------------


def _sqm_unit(unit: str) -> bool:
    return unit.startswith("kv") or unit in ("m2", "m²")


def _plot_unit(unit: str) -> bool:
    return unit in ("a", "ha", "ar", "aru", "arai", "aras", "hektaru", "hektarai", "m2", "m²")


def _is_number(token: str) -> bool:
    return bool(token) and token.replace(",", "").replace(".", "").isdigit()


def _number_with_unit(tokens: list[str], is_unit: Callable[[str], bool]) -> str:
    """The first "<number> <unit>" in `tokens` as written ("15 a."), or ""."""
    for token, following in zip(tokens, tokens[1:], strict=False):
        if _is_number(token) and is_unit(fold(following).rstrip(".")):
            return f"{token} {following}"
    return ""


def living_area(text: str) -> float | None:
    """The area after "plotas" ("Namo plotas 120 kv. m"), read by fields.number."""
    tokens = text.split()
    for i, token in enumerate(tokens):
        if fold(token).startswith("plot"):
            found = _number_with_unit(tokens[i + 1 : i + 5], _sqm_unit)
            if found:
                return number(found, decimal_mark=DECIMAL_MARK)
    return None


def plot_size(text: str) -> float | None:
    """A plot size next to "sklypas" ("sklypas 15 a.", "12 a namų valdos sklypą"), read by
    fields.plot_ares: the four words after the word, else the four before it."""
    tokens = text.split()
    for i, token in enumerate(tokens):
        if fold(token).startswith("sklyp"):
            for window in (tokens[i + 1 : i + 5], tokens[max(0, i - 4) : i]):
                found = _number_with_unit(window, _plot_unit)
                if found:
                    return plot_ares(found, decimal_mark=DECIMAL_MARK)
    return None


def price_of(post: Post) -> float | str | None:
    """The Marketplace listing's price; else a "Kaina ..." in the text (a number, or the
    seller's "Kaina sutartinė"); else None."""
    if post.price_text:
        return price_reading(post.price_text, decimal_mark=DECIMAL_MARK)
    for line in post.lines:
        label = PRICE_LABEL.search(line)
        if not label:
            continue
        said = re.split(r"\.\s|;|\n", line[label.start() :] + " ")[0].strip()
        value = price_reading(said, decimal_mark=DECIMAL_MARK)
        if isinstance(value, float) or (isinstance(value, str) and NO_PRICE.search(fold(value))):
            return value
    return None


def currency_of(price_text: str) -> str:
    if "USD" in price_text or "$" in price_text:
        return "USD"
    return "EUR"


# --- the spider ----------------------------------------------------------------------------


class FacebookSpider(BrowserSessionSpider, ListingSpider):
    name = "facebook"
    allowed_domains = ["facebook.com"]

    custom_settings = {
        "DOWNLOAD_DELAY": 30,
        "CONCURRENT_REQUESTS_PER_DOMAIN": 1,
        # The browser's own user agent and headers, not Scrapy's (as aruodas).
        "PLAYWRIGHT_PROCESS_REQUEST_HEADERS": None,
        "PLAYWRIGHT_CONTEXTS": {
            "default": {
                "locale": "lt-LT",
                "timezone_id": "Europe/Vilnius",
                "viewport": {"width": 1366, "height": 900},
            },
        },
    }

    def __init__(self, target: str | None = None, **kwargs) -> None:
        super().__init__(target=target, **kwargs)
        # One page load a scan, whatever max_pages says: a feed has no page 2 to ask for.
        self.max_pages = 1

    def _index_request(self, start_url: str, page: int) -> Request:
        request = super()._index_request(start_url, page)
        group_path = urlparse(start_url).path
        request.meta.update(
            {
                "playwright": True,
                "playwright_context": "default",
                "playwright_include_page": False,
                "playwright_page_goto_kwargs": {
                    "wait_until": "domcontentloaded",
                    "timeout": PAGE_LOAD_TIMEOUT_MS,
                },
                "playwright_page_methods": [PageMethod(read_feed, group_path)],
                "download_timeout": DOWNLOAD_TIMEOUT_S,
                # A retry would be a second page load of the group.
                "dont_retry": True,
            }
        )
        return request

    # --- index ---------------------------------------------------------------------
    def index_links(self, response: Response) -> Iterator[IndexLink]:
        # Every post is read from this page; none is opened (that would be another load).
        for post in posts_on(response):
            yield IndexLink(post.url, False)

    def parse_index(self, response: Response):
        capture = _capture(response)
        if capture is not None and capture.html is None:
            self.logger.warning(
                "Nothing readable on %s (landed on %s, login wall: %s, clicked: %s)",
                response.url,
                capture.landed or response.url,
                capture.wall,
                ", ".join(capture.clicked) or "nothing",
            )
            if capture.wall:
                # The login wall at load, nothing read: a block, not an empty list. Recorded
                # as BlockDetectionMiddleware records a login (apps/listings/blocks.py), so
                # the run is blocked/login and the profile needs a person.
                self.crawler.stats.inc_value(stat_key(BlockKind.LOGIN))
                self.crawler.stats.set_value(NEEDS_HUMAN_STAT, 1)
            self._end_walk(response.meta["index_url"], WalkEnd.EMPTY)
            return
        page = response
        if capture is not None:
            self.logger.info(
                "Read %s after %d scroll steps (login wall: %s, clicked: %s, articles at each "
                "copy: %s)",
                capture.landed,
                capture.steps,
                capture.wall,
                ", ".join(capture.clicked) or "nothing",
                capture.articles,
            )
            page = response.replace(cls=HtmlResponse, body=capture.html, encoding="utf-8")
        yield from super().parse_index(page)
        for post in posts_on(page):
            item = self._item(post, page)
            if item is not None:
                yield item

    # --- items ---------------------------------------------------------------------
    def _item(self, post: Post, page: Response) -> ListingItem | None:
        verdict = judge(post, self.target)
        offer = not verdict.reason
        if not offer:
            if not verdict.judge_may_differ:
                self.logger.info("Skipping %s: %s", post.url, verdict.reason)
                self.crawler.stats.inc_value("nt/details_skipped")
                return None
            if not self.defer_house_check(page.replace(url=post.url), verdict.reason):
                return None
        text = post.text
        city = verdict.place
        description = clean_lines(list(post.lines))
        # The first line of the cleaned text, so a signature line is never the title.
        first_line = next((line for line in description.splitlines() if line.strip()), "")
        item = ListingItem(
            url=post.url,
            source=self.name,
            source_id=post.post_id,
            title=post.listing_title or first_line,
            description=description,
            price=price_of(post),
            currency=currency_of(post.price_text),
            property_type=self.target,
            listing_type="sale",
            plot_area_ares=plot_size(text),
            address=", ".join(p for p in (city, SCAN_AREA.municipality) if p),
            city=city,
            municipality=SCAN_AREA.municipality,
            photo_urls=list(post.photos),
            raw_data={
                "posted": post.posted,
                "listing_id": post.listing_id or None,
                "listing_title": post.listing_title,
                "listing_place": post.listing_place,
                "price_text": post.price_text,
                "text_truncated": post.truncated,
            },
            scraped_at=datetime.now(UTC).isoformat(),
            _house_ad_heuristic=offer,
        )
        if self.target == "house":
            item["area_sqm"] = living_area(text)
        return item


def _capture(response: Response) -> FeedCapture | None:
    """What read_feed kept, when the response came from the browser with it."""
    for method in response.meta.get("playwright_page_methods") or ():
        if isinstance(method, PageMethod) and method.method is read_feed:
            result = getattr(method, "result", None)
            return result if isinstance(result, FeedCapture) else None
    return None
