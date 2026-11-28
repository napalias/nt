"""A withdrawn price is the page saying so, not a selector that missed (rev-ingest F5 follow-up).

NormalizePipeline passes a price as the seller's "no price" (None, logged as a change) only when
the raw value is text that says so ("Kaina sutartinė"); a None or a rejected value is "not read"
and the store keeps the last price. So every listing spider hands on the words in its price
place when no number is read there (`fields.price_reading`), and None only when it found no
price place at all.

No saved page of any portal shows a negotiable price (grep "sutart" over tests/fixtures: only
an agency's "sutartas mokestis" boilerplate). The negotiable pages below are the saved pages
with the price text replaced in the spider's own price place; what each portal really writes
there for a withdrawn price was not seen. meguvosbustas shows "0 €" on a saved page.

Run: bash scripts/wt.sh scrapers python -m unittest discover -s tests -p test_price_reading.py
No network, no database.
"""

import unittest

from spider_helpers import make_response, make_spider, read_fixture, run_pipelines
from test_pipelines import make_spider as pipeline_spider
from test_spider_domoplius import detail_item as domoplius_item
from test_unread_fields import write_fields

from realestate_spiders.pipelines import NormalizePipeline, ScrubPipeline
from realestate_spiders.spiders.listings.alginosnt import AlginosntSpider
from realestate_spiders.spiders.listings.alio import AlioSpider
from realestate_spiders.spiders.listings.capital import CapitalSpider
from realestate_spiders.spiders.listings.fields import price_reading
from realestate_spiders.spiders.listings.kretingosskelbimai import KretingosskelbimaiSpider
from realestate_spiders.spiders.listings.meguvosbustas import MeguvosbustasSpider
from realestate_spiders.spiders.listings.pamario_nt import PamarioNtSpider
from realestate_spiders.spiders.listings.realu import RealuSpider
from realestate_spiders.spiders.listings.skelbiu import SkelbiuSpider

NEGOTIABLE = "Kaina sutartinė"


class PriceReadingTest(unittest.TestCase):
    def test_a_price_is_a_number(self) -> None:
        self.assertEqual(price_reading("209 000 €", decimal_mark=","), 209000.0)
        self.assertEqual(price_reading("Kaina: 129,000 €", decimal_mark="."), 129000.0)
        self.assertEqual(price_reading("135000.00"), 135000.0)
        self.assertEqual(price_reading(83000), 83000.0)

    def test_words_where_the_price_stands_are_handed_on(self) -> None:
        self.assertEqual(price_reading("  Kaina\n sutartinė "), NEGOTIABLE)
        self.assertEqual(price_reading("Kaina:"), "Kaina:")  # the pipeline rejects it

    def test_nothing_read_is_none(self) -> None:
        for text in (None, "", "   "):
            self.assertIsNone(price_reading(text), repr(text))

    def test_a_zero_is_the_number_the_page_shows(self) -> None:
        self.assertEqual(price_reading("0 €"), 0.0)  # NormalizePipeline rejects zero

    def test_digits_it_cannot_read_are_never_handed_on_as_text(self) -> None:
        # "1,000" with no decimal mark known: the pipeline must not guess at it.
        self.assertIsNone(price_reading("1,000 €"))

    def test_the_pipeline_tells_the_three_apart(self) -> None:
        def stored(raw):
            spider = pipeline_spider()
            from test_pipelines import make_item

            item = ScrubPipeline().process_item(make_item(price=raw), spider)
            return write_fields(NormalizePipeline().process_item(item, spider))

        self.assertIsNone(stored(price_reading(NEGOTIABLE))["price"])  # withdrawn: a change
        self.assertNotIn("price", stored(price_reading(None)))  # not read: kept as stored
        self.assertNotIn("price", stored(price_reading("0 €")))  # zero: rejected, kept
        self.assertEqual(stored(price_reading("120 000 €"))["price"], 120000)


def item_of(spider_class, url: str, markup: str, **kwargs):
    (item,) = list(make_spider(spider_class, **kwargs).parse_detail(make_response(url, markup)))
    return item


def edited(name: str, old: str, new: str) -> str:
    markup = read_fixture(name)
    assert old in markup, (name, old)
    return markup.replace(old, new)


# spider, url, fixture, the price place as saved, that place saying negotiable, that place
# missing (a selector that would miss), the saved price.
PAGES = {
    "alginosnt": (
        AlginosntSpider,
        "https://alginosnt.lt/nekilnojamas-turtas/skelbimas/12083",
        "alginosnt_detail_house.html",
        "<td>79 000 €</td>",
        f"<td>{NEGOTIABLE}</td>",
        ("<td>Kaina:</td>", "<td>Kita:</td>"),
        79000,
    ),
    "alio": (
        AlioSpider,
        "https://www.alio.lt/skelbimai/sodo-namas-kretingos-r.-sav.-daubenai/ID69851715.html",
        "alio_detail_house.html",
        'av2-price__main">34 500 €<',
        f'av2-price__main">{NEGOTIABLE}<',
        ('class="av2-price__main"', 'class="av2-price__other"'),
        34500,
    ),
    "capital": (
        CapitalSpider,
        "https://www.capital.lt/lt/parduodamas-namas-teresieciu-g-21-kretingoje-12722-kvm-"
        "ploto-2-aukstai-p356897",
        "capital_detail_house.html",
        "<strong>Kaina: 299,900 €</strong>",
        "<strong>Kaina: sutartinė</strong>",
        ('class="realty-price-info"', 'class="realty-price"'),
        299900,
    ),
    "kretingosskelbimai": (
        KretingosskelbimaiSpider,
        "https://www.kretingosskelbimai.lt/skelbimas/"
        "259896-parduodamas-jaukiai-skoningai-irengtas-namas-guobu-aklg.-kretingoje.html",
        "kretingosskelbimai_detail_house.html",
        "<span>365000 EUR</span>",
        "<span>Sutartinė</span>",
        ('<span class="price">', '<span class="price-new">'),
        365000,
    ),
    "meguvosbustas": (
        MeguvosbustasSpider,
        "https://meguvosbustas.lt/parduodami-namai/Kretingos+r./5-kambariu-/649/",
        "meguvosbustas_detail_house.html",
        "<div class='price'>74000 €</div>",
        f"<div class='price'>{NEGOTIABLE}</div>",
        ("<div class='price'>", "<div class='price-new'>"),
        74000,
    ),
    "pamario_nt": (
        PamarioNtSpider,
        "https://www.pamario-nt.lt/lt/nta/37229-namas-kretinga",
        "pamario_nt_detail_house.html",
        "Kaina: <b>83000€</b> (1693.88 €/m²)",
        "Kaina: <b>sutartinė</b>",
        ('class="obj_price"', 'class="obj-price"'),
        83000,
    ),
    "realu": (
        RealuSpider,
        "https://www.realu.lt/parduodamas-namas-jokubavo-k-kretingos-r-sav-66-m2-ploto-2-"
        "aukstai-realu113233",
        "realu_detail_house.html",
        '<span class="price">75 000 €</span>',
        f'<span class="price">{NEGOTIABLE}</span>',
        ('<span class="price">', '<span class="price-new">'),
        75000,
    ),
    "skelbiu": (
        SkelbiuSpider,
        "https://www.skelbiu.lt/skelbimai/"
        "parduodamas-sodo-namas-su-ukiniu-pastatu-kumponuose-elniu-81518753.html",
        "skelbiu_detail_house.html",
        '<p class="price">130 000 €</p>',
        f'<p class="price">{NEGOTIABLE}</p>',
        ('<p class="price">', '<p class="price-new">'),
        130000,
    ),
}


def alio_without_og(markup: str) -> str:
    """alio's og:price meta is the first price place; a withdrawn price has none to give."""
    old = 'og:price" content="34500.00"'
    assert old in markup
    return markup.replace(old, 'og:price" content=""')


class SavedPagesTest(unittest.TestCase):
    def item(self, name: str, markup: str):
        spider_class, url, *_ = PAGES[name]
        if name == "alio":
            markup = alio_without_og(markup)
        return item_of(spider_class, url, markup)

    def test_a_page_that_says_negotiable_records_a_withdrawn_price(self) -> None:
        for name, (_, _, fixture, saved, negotiable, _, _) in PAGES.items():
            with self.subTest(name):
                item = self.item(name, edited(fixture, saved, negotiable))
                self.assertIn("sutart", item["price"].lower())
                stored = write_fields(run_pipelines(pipeline_spider(), item))
                self.assertIn("price", stored)
                self.assertIsNone(stored["price"])

    def test_a_page_whose_price_place_is_missing_gives_no_price(self) -> None:
        for name, (_, _, fixture, _, _, (old, new), _) in PAGES.items():
            with self.subTest(name):
                item = self.item(name, edited(fixture, old, new))
                self.assertIsNone(item.get("price"))
                normalized = run_pipelines(pipeline_spider(), item)
                self.assertNotIn("price", normalized)
                self.assertNotIn("price", write_fields(normalized))

    def test_a_normal_page_is_unchanged(self) -> None:
        for name, (spider_class, url, fixture, _, _, _, price) in PAGES.items():
            with self.subTest(name):
                item = item_of(spider_class, url, read_fixture(fixture))
                self.assertEqual(float(item["price"]), price)  # was "75000" text on realu
                stored = write_fields(run_pipelines(pipeline_spider(), item))
                self.assertEqual(stored["price"], price)

    def test_the_alio_meta_price_still_comes_first(self) -> None:
        markup = edited(*PAGES["alio"][2:4], 'av2-price__main">Kaina sutartinė<')
        _, url, *_ = PAGES["alio"]
        self.assertEqual(item_of(AlioSpider, url, markup)["price"], 34500)

    def test_meguvosbustas_zero_is_shown_and_not_taken_for_a_price(self) -> None:
        # The saved town house shows "0 €": a number the pipeline rejects, so the store keeps
        # what it has. Whether this agency means "no price" by 0 is not known.
        item = item_of(
            MeguvosbustasSpider,
            "https://meguvosbustas.lt/parduodami-namai/Kretinga/2-kambariu-/624/",
            read_fixture("meguvosbustas_detail_house_town.html"),
        )
        self.assertEqual(item["price"], 0)
        self.assertNotIn("price", write_fields(run_pipelines(pipeline_spider(), item)))

    def test_domoplius_has_no_words_to_hand_on(self) -> None:
        # Its price is `props.property.price.total` in the page's JSON, with no text beside it;
        # a total the page leaves out is "not read". How domoplius marks a negotiable price
        # was not seen.
        self.assertEqual(domoplius_item()["price"], 135000)
        item = domoplius_item(lambda prop: prop["price"].update(total=None))
        self.assertIsNone(item["price"])
        self.assertNotIn("price", run_pipelines(pipeline_spider(), item))


if __name__ == "__main__":
    unittest.main()
