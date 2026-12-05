"""The rollout quiet rule over every saved detail page (store._changes, SIGNATURE_ROLLOUT_*).

The page side cuts a contact line by what only the page has (a number next to a cue); the
stored text, scrubbed before it was stored, keeps a leftover the stored side cannot recognise
("Daugiau informacijos" of "Daugiau informacijos tel. +370 ..."). Inside the rollout window
the store takes such a short deletion for the parser's. This proves it on real text: for every
saved detail page of every listing spider, the description lines exactly as the spider hands
them to `clean_lines` (recorded by wrapping it), with a synthetic contact line put at the
start, in the middle and at the end, stored the old ways (scrub_text of the lines joined by a
newline, and by a space) against today's reading (clean_lines, then the scrub): no row.

It lives here, not in backend/, because it needs the spiders. No network, no database.
"""

import importlib
import unittest
from contextlib import ExitStack
from datetime import date
from pathlib import Path
from unittest.mock import patch

from apps.listings.models import Listing
from apps.listings.scrub import scrub_text
from apps.listings.signature import clean_lines
from apps.listings.store import _changes
from django.test import override_settings
from spider_helpers import FIXTURES, make_response, make_spider, read_fixture

CONTACTS = (
    "Daugiau informacijos tel. +370 600 00000",
    "Dėl apžiūros +370 600 00000 bet kada",
    "Tel. +370 600 00000",
)
# The sources that held ads before the signature filter was rolled out (and vakarurenta, added
# with it). A source first scanned later (kampas and every one after it) has no text stored
# the old ways, so this rule has nothing of its to protect: do not add it here.
SPIDER_MODULES = (
    "alginosnt",
    "alio",
    "capital",
    "domoplius",
    "kretingosskelbimai",
    "meguvosbustas",
    "ortusnt",
    "pamario_nt",
    "realu",
    "skelbiu",
    "vakarurenta",
)


def spider_class(module_name: str):
    module = importlib.import_module(f"realestate_spiders.spiders.listings.{module_name}")
    for value in vars(module).values():
        name = getattr(value, "name", None)
        if isinstance(value, type) and name and name.replace("-", "_") == module_name:
            return module, value
    raise LookupError(module_name)


def read_lines(module_name: str, fixture: Path) -> list[list[str]]:
    """Every list of lines the spider handed clean_lines while reading the page: through
    parse_detail for either target, else (a spider that checks the page's address, which a
    saved page read here does not carry) through its `_description(response)`."""
    module, cls = spider_class(module_name)
    seen: list[list[str]] = []

    def recording(lines):
        seen.append(list(lines))
        return clean_lines(list(lines))

    markup = read_fixture(fixture.name)
    for target in ("house", "plot"):
        response = make_response(f"https://example.invalid/{fixture.stem}", markup)
        spider = make_spider(cls, target=target)
        with ExitStack() as stack:
            stack.enter_context(patch.object(module, "clean_lines", recording))
            try:
                list(spider.parse_detail(response))
                if not seen and hasattr(spider, "_description"):
                    spider._description(response)
            except Exception:  # noqa: BLE001 - a page of the other target
                continue
        if seen:
            break
    return [lines for lines in seen if any(line.strip() for line in lines)]


def logged(before: str, after: str) -> list:
    return _changes(Listing(description_raw=before, raw_data={}), {"description": after})


def pages() -> list[tuple[str, Path]]:
    found = []
    for module_name in SPIDER_MODULES:
        for fixture in sorted(FIXTURES.glob(f"{module_name}_detail_*.html")):
            found.append((module_name, fixture))
    return found


class SavedPagesTest(unittest.TestCase):
    def test_a_contact_line_cut_by_the_page_is_no_change_on_any_saved_page(self) -> None:
        covered_pages = covered_lines = cases = 0
        only_contact: list[str] = []
        window = override_settings(SIGNATURE_ROLLOUT_QUIET_UNTIL=date.today().isoformat())
        window.enable()
        self.addCleanup(window.disable)
        for module_name, fixture in pages():
            for lines in read_lines(module_name, fixture):
                if not clean_lines(lines).strip():
                    # The whole description is a contact line (meguvosbustas_detail_house):
                    # nothing is left to compare, and a text that loses everything is logged
                    # on purpose (SIGNATURE_ROLLOUT_MAX_CUT_SHARE).
                    only_contact.append(fixture.name)
                    continue
                covered_pages += 1
                covered_lines += len(lines)
                for contact in CONTACTS:
                    for at in (0, len(lines) // 2, len(lines)):
                        page = [*lines[:at], contact, *lines[at:]]
                        after = scrub_text(clean_lines(page)).strip()
                        for joiner in ("\n", " "):
                            before = scrub_text(joiner.join(page)).strip()
                            cases += 1
                            with self.subTest(fixture.name, contact=contact, at=at, j=joiner):
                                self.assertEqual(logged(before, after), [])
        print(
            f"\nsaved pages: {covered_pages}, lines: {covered_lines}, cases: {cases}, "
            f"only a contact line: {only_contact}"
        )
        self.assertGreaterEqual(covered_pages, 22)
        self.assertEqual(only_contact, ["meguvosbustas_detail_house.html"])

    def test_a_contact_sentence_at_the_end_of_a_line_is_no_change_and_the_line_stays(self):
        """The same contacts appended to a line of the page as its last sentence (on real
        pages a call-me carries its number): today's reading cuts that sentence only, so the
        line keeps its own text, and against both old stored joins it is no change. The return
        of whole lines (SIGNATURE_RETIRED_LINES_QUIET_UNTIL) is off: only the rollout rule."""
        cases = 0
        window = override_settings(
            SIGNATURE_ROLLOUT_QUIET_UNTIL=date.today().isoformat(),
            SIGNATURE_RETIRED_LINES_QUIET_UNTIL="",
        )
        window.enable()
        self.addCleanup(window.disable)
        for module_name, fixture in pages():
            for lines in read_lines(module_name, fixture):
                filled = [i for i, line in enumerate(lines) if line.strip()]
                if not clean_lines(lines).strip() or not filled:
                    continue
                for at in sorted({filled[0], filled[len(filled) // 2], filled[-1]}):
                    line = lines[at].rstrip()
                    own = clean_lines([line])
                    joint = " " if line.endswith((".", "!", "?")) else ". "
                    for contact in CONTACTS:
                        page = [*lines[:at], f"{line}{joint}{contact}.", *lines[at + 1 :]]
                        read = clean_lines(page)
                        after = scrub_text(read).strip()
                        for joiner in ("\n", " "):
                            before = scrub_text(joiner.join(page)).strip()
                            cases += 1
                            with self.subTest(fixture.name, contact=contact, at=at, j=joiner):
                                self.assertEqual(logged(before, after), [])
                                if own.strip():
                                    # a changed line has its runs of blanks closed
                                    self.assertIn(" ".join(own.split()), " ".join(read.split()))
        print(f"\nappended to a line: {cases} cases")
        self.assertGreater(cases, 300)

    def test_the_longest_contact_line_on_the_saved_pages(self) -> None:
        """What SIGNATURE_ROLLOUT_MAX_CUT_WORDS is measured from: the longest line today's
        filter cuts whole, in words, over every saved page."""
        longest = (0, "")
        for module_name, fixture in pages():
            for lines in read_lines(module_name, fixture):
                kept = set(clean_lines(lines).split("\n"))
                for line in lines:
                    words = len([w for w in line.split() if any(c.isalnum() for c in w)])
                    if line.strip() and line.strip() not in kept and words > longest[0]:
                        longest = (words, line.strip())
        print(f"\nlongest cut line: {longest[0]} words: {longest[1]!r}")
        from django.conf import settings

        self.assertLess(longest[0], settings.SIGNATURE_ROLLOUT_MAX_CUT_WORDS)


if __name__ == "__main__":
    unittest.main()
