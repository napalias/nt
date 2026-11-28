"""The first scan after the signature filter is the parser's change, not the seller's.

Before the filter (commit 8c00b99) the spiders stored these saved pages' descriptions with the
broker's signature in them. The next scan brings the same ad without it. The store must take
that as a parser's change: no change-log row, so the AI-cleaned text is kept. And
`manage.py scrub_descriptions`, applied to the old stored text, must give a text the next scan
agrees with.

"Stored before" is rebuilt here from the spiders' code as it was before 8c00b99 (how each joined
its text nodes), then scrubbed and stripped as ScrubPipeline and NormalizePipeline do. The
store's own comparison (`store._changes`) judges it, on an unsaved row: no database.
No network.
"""

import re
import unittest

from spider_helpers import make_response, make_spider, read_fixture

from apps.listings.models import Listing
from apps.listings.scrub import scrub_text
from apps.listings.signature import strip_signature
from apps.listings.store import _changes
from realestate_spiders.spiders.listings.alio import AlioSpider
from realestate_spiders.spiders.listings.aruodas import AruodasSpider
from realestate_spiders.spiders.listings.capital import clean
from realestate_spiders.spiders.listings.contact_lines import without_contact_lines
from realestate_spiders.spiders.listings.domoplius import DomopliusSpider, embedded_json
from realestate_spiders.spiders.listings.realu import RealuSpider
from realestate_spiders.spiders.listings.skelbiu import SkelbiuSpider

URL = "https://example.invalid/listing"
DOMOPLIUS_PLOT = (
    "https://domoplius.lt/skelbimai/parduodamas-sklypas-kretingos-r-sav-kretingoje-sodziaus-g-"
    "8813536.html"
)
SIGNATURE_WORDS = re.compile(
    r"kreip|skambin|susisiekite|broker|example\.invalid|www\.|https?://|el\.\s*p|telefonu", re.I
)


def stored(text: str) -> str:
    """What the pipelines make of a spider's description before it is saved."""
    return scrub_text(text).strip()


def page(fixture: str, url: str = URL):
    return make_response(url, read_fixture(fixture))


def skelbiu_before(fixture: str) -> str:
    nodes = page(fixture).xpath(
        '//div[contains(@class,"item-description")]//div[@class="description"]'
        "//text()[not(ancestor::a[contains(@class,'__cf_email__')])]"
    )
    return "\n".join(" ".join(n.split()) for n in nodes.getall() if n.strip()).strip()


def alio_before(fixture: str) -> str:
    lines = page(fixture).css("#av2-desc .av2-desc__line")
    text = "\n".join(
        " ".join(part.split()) for line in lines for part in line.xpath(".//text()").getall()
    )
    return re.sub(r"\n{2,}", "\n", text).strip()


def realu_before(fixture: str) -> str:
    parts = [clean(p) for p in page(fixture).css("#accordion-3 .height-limit p ::text").getall()]
    return clean(" ".join(without_contact_lines(parts)))


ARUODAS_PAGE = (
    '<html><body><div id="collapsedText">Parduodamas namas su 12 a sklypu.<br>'
    "Šildymas dujinis.<br>Sertifikuota brokerė nr. 0000000<br>"
    "Dėl apžiūros skambinkite +370 600 00000<br>www.example.invalid</div></body></html>"
)


def aruodas_before() -> str:
    response = make_response(URL, ARUODAS_PAGE)
    parts = response.css("#collapsedText::text").getall()
    return " ".join(part.strip() for part in parts if part.strip())


def domoplius_plot_item():
    spider = make_spider(DomopliusSpider, target="plot")
    return list(spider.parse_detail(page("domoplius_detail_plot.html", DOMOPLIUS_PLOT)))[0]


def cases() -> dict[str, tuple[str, str]]:
    """name -> (stored before the filter, what the next scan brings), both as saved."""
    skelbiu = make_spider(SkelbiuSpider)
    alio = make_spider(AlioSpider)
    found = {
        fixture: (skelbiu_before(fixture), skelbiu._description(page(fixture)))
        for fixture in (
            "skelbiu_detail_house.html",
            "skelbiu_detail_house_outside_area.html",
            "skelbiu_detail_flat.html",
        )
    }
    found["alio_detail_house.html"] = (
        alio_before("alio_detail_house.html"),
        alio._description(page("alio_detail_house.html")),
    )
    for fixture, target in (
        ("realu_detail_site_vydmantai.html", "plot"),
        ("realu_detail_house_reserved.html", "house"),
    ):
        spider = make_spider(RealuSpider, target=target)
        found[fixture] = (realu_before(fixture), spider._description(page(fixture)))
    domoplius = page("domoplius_detail_plot.html", DOMOPLIUS_PLOT)
    found["domoplius_detail_plot.html"] = (
        (embedded_json(domoplius)["property"]["description"] or "").strip(),
        domoplius_plot_item()["description"],
    )
    found["aruodas (page made here)"] = (
        aruodas_before(),
        AruodasSpider()._extract_description(make_response(URL, ARUODAS_PAGE)),
    )
    return {name: (stored(old), stored(new)) for name, (old, new) in found.items()}


def logged(before: str, after: str) -> list[tuple[str, str, str]]:
    return _changes(Listing(description_raw=before, raw_data={}), {"description": after})


class FirstScanAfterTheFilterTest(unittest.TestCase):
    def test_every_saved_signature_is_a_parsers_change(self) -> None:
        for name, (before, after) in cases().items():
            with self.subTest(name):
                self.assertNotEqual(before.split(), after.split())  # the signature went
                self.assertRegex(before, SIGNATURE_WORDS)
                self.assertNotRegex(after, SIGNATURE_WORDS)
                self.assertEqual(logged(before, after), [])

    def test_the_command_applied_to_the_old_text_agrees_with_the_next_scan(self) -> None:
        for name, (before, after) in cases().items():
            with self.subTest(name):
                scrubbed = strip_signature(before)
                self.assertNotRegex(scrubbed, SIGNATURE_WORDS)
                self.assertEqual(logged(scrubbed, after), [])
                self.assertEqual(strip_signature(scrubbed), scrubbed)  # nothing left to cut

    def test_a_real_edit_with_the_signature_shows_only_the_edit(self) -> None:
        for name, (before, after) in cases().items():
            with self.subTest(name):
                # The edit is the last words, right where the signature was: the old side of
                # the row must not show the signature.
                edited = after + " Stogas RENOVUOTAS."
                rows = logged(before, edited)
                self.assertEqual(len(rows), 1)
                field, old, new = rows[0]
                self.assertEqual(field, "description")
                self.assertIn("RENOVUOTAS", new)
                self.assertNotIn("RENOVUOTAS", old)
                self.assertNotRegex(old, SIGNATURE_WORDS)


if __name__ == "__main__":
    unittest.main()
