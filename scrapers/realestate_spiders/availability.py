"""Sold and reserved ads: the one vocabulary for the badges portals put on them.

Portals keep an ad online after the property is sold or reserved and mark it with a badge:
"Parduotas" (pamario-nt), "Parduota" and "Rezervuota" (capital), "Rezervuota" and "Objektas
rezervuotas" (realu, skelbiu). Each spider extracts only: it puts the texts it finds where its
site shows such a badge into the item's `_status_marks` (the selectors are site knowledge and
stay in the spider; see `mark_texts` and `CardMarks`). AvailabilityPipeline (pipelines.py) reads
them with `availability()` and decides: a sold ad is never stored as for sale, a reserved one
stays active with the fact recorded in raw_data.

A mark is a short label, not a sentence: texts longer than MAX_MARK_LENGTH are ignored, and a
mark counts only by a whole word, compared without diacritics and case ("PARDUOTA",
"parduotą"). "Parduodamas" (for sale) and "Neparduota" match nothing. A portal flag that is
not a text (domoplius' `isReserved`) is passed as the English word: "reserved", "sold".

"Išnuomota" (let) counts as sold: capital prints it with the same `label-sold` class as
"Parduota", and on a for-sale scan it can only mean the property is taken.

No Django here: spiders import this module.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from enum import StrEnum

from scrapy.exceptions import DropItem
from scrapy.http import Response
from scrapy.selector import SelectorList

MAX_MARK_LENGTH = 60
SOLD_DROP_REASON = "Sold on the portal"

_SOLD_WORDS = frozenset(
    {
        "parduotas",
        "parduota",
        "parduoti",
        "parduotos",
        "isnuomotas",
        "isnuomota",
        "isnuomoti",
        "isnuomotos",
        "sold",
    }
)
_RESERVED_WORDS = frozenset({"rezervuotas", "rezervuota", "rezervuoti", "rezervuotos", "reserved"})
_WORD = re.compile(r"[a-z]+")


class Availability(StrEnum):
    """What the marks say about an ad. No marks (or none known) means: for sale."""

    SOLD = "sold"
    RESERVED = "reserved"


class SoldOnPortal(DropItem):
    """The drop of an ad the portal marks sold. It carries the row identity the store looks up
    (source, source_id, source_url; None without a usable URL), so the ScrapeRunRecorder can
    collect the crawl's sold sightings from `item_dropped` and settle them when it closes."""

    def __init__(self, identity: dict[str, str] | None) -> None:
        super().__init__(SOLD_DROP_REASON)
        self.identity = identity


def _words(text: str) -> set[str]:
    folded = unicodedata.normalize("NFKD", text.lower())
    return set(_WORD.findall("".join(c for c in folded if not unicodedata.combining(c))))


def availability(marks: Iterable[object]) -> Availability | None:
    """SOLD if any mark says sold (it beats reserved), else RESERVED if one says reserved, else
    None. Anything that is not a short text is ignored."""
    words: set[str] = set()
    for mark in marks:
        if isinstance(mark, str) and len(mark) <= MAX_MARK_LENGTH:
            words |= _words(mark)
    if words & _SOLD_WORDS:
        return Availability.SOLD
    if words & _RESERVED_WORDS:
        return Availability.RESERVED
    return None


def mark_texts(elements: SelectorList) -> list[str]:
    """The text of each selected element, whitespace collapsed, empty ones left out: what a
    spider puts into `_status_marks` from its site's badge elements."""
    texts = (" ".join(" ".join(el.css("::text").getall()).split()) for el in elements)
    return [text for text in texts if text]


class CardMarks:
    """Marks an index card shows, kept for the ad's own page, which may not show them (skelbiu
    and capital print the badge on the card only). A spider calls `remember` from
    `index_links` (index pages are parsed before the detail requests they yield are sent) and
    `marks_for` from `parse_detail`. Looked up by the detail page's URL and, after a redirect,
    by the URL that was requested."""

    def __init__(self) -> None:
        self._by_url: dict[str, list[str]] = {}

    def remember(self, url: str, marks: Iterable[str]) -> None:
        kept = [mark for mark in marks if mark]
        if kept:
            self._by_url[url] = kept

    def marks_for(self, response: Response) -> list[str]:
        redirected: list[str] = []
        if response.request is not None:
            redirected = list(response.meta.get("redirect_urls") or [])
        for url in (response.url, *redirected):
            if url in self._by_url:
                return list(self._by_url[url])
        return []
