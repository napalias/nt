"""Plot sizes the listing spiders store, read from saved pages with the size edited in.

The saved pages carry only small plots ("12.23 a", "32 a.", "8,19 a"), so each test takes a
real page and writes a larger size into the same field, in the way that site writes numbers:

- capital.lt writes thousands with a comma and decimals with a dot ("Kaina: 129,000 €",
  "(1,061.20 € / m²)", "12.23 a" on the saved pages), so ten hectares is "1,000 a";
- realu.lt writes thousands with a space and decimals with a dot ("1 007.48 €/m²",
  "1 250.00 €/a", "12.00 a"), so ten hectares is "1 000.00 a";
- the agency sites with a comma decimal (meguvosbustas "8,19 a", "21,68 a") or none seen
  (alginosnt "32 a.", pamario "2 a.") write a hectare value as "1,2 ha".

A plot of 10 ha or more must not be stored a thousand times too small, and "x ha" on a house
ad must not be stored a hundred times too small. No network, no database.
"""

import unittest

from spider_helpers import make_response, make_spider, read_fixture

from realestate_spiders.spiders.listings.alginosnt import AlginosntSpider
from realestate_spiders.spiders.listings.capital import CapitalSpider
from realestate_spiders.spiders.listings.kretingosskelbimai import KretingosskelbimaiSpider
from realestate_spiders.spiders.listings.meguvosbustas import MeguvosbustasSpider
from realestate_spiders.spiders.listings.pamario_nt import PamarioNtSpider
from realestate_spiders.spiders.listings.realu import RealuSpider

CAPITAL_PLOT = (
    "https://www.capital.lt/lt/parduodamas-1223-aru-sklypas-kluonaliu-k-kretingos-raj-p358389"
)
REALU_HOUSE = (
    "https://www.realu.lt/parduodamas-namas-kastonu-2-oji-g-kveciu-k-kretingos-r-sav-208-44-m2-"
    "ploto-2-aukstai-realu158249"
)
REALU_SITE = (
    "https://www.realu.lt/parduodamas-sklypas-jokubavo-k-kretingos-r-sav-17-a-ploto-realu113612"
)
ALGINOS_HOUSE = "https://alginosnt.lt/nekilnojamas-turtas/skelbimas/12083"
MEGUVOS_HOUSE = "https://meguvosbustas.lt/parduodami-namai/Kretingos+r./5-kambariu-/649/"
PAMARIO_HOUSE = "https://www.pamario-nt.lt/lt/nta/37229-namas-kretinga"
KRETINGOS_HOUSE = (
    "https://www.kretingosskelbimai.lt/skelbimas/"
    "259896-parduodamas-jaukiai-skoningai-irengtas-namas-guobu-aklg.-kretingoje.html"
)


def one_item(spider, url: str, fixture: str, old: str, new: str):
    """The one item `spider` makes of the saved page with `old` written as `new`."""
    markup = read_fixture(fixture)
    assert old in markup, f"{old!r} is not on {fixture}"
    items = list(spider.parse_detail(make_response(url, markup.replace(old, new))))
    assert len(items) == 1, items
    return items[0]


class CapitalPlotSizeTest(unittest.TestCase):
    """The plot page's "Plotas" ("12.23 a" in the summary row and the facts table)."""

    def plot(self, size: str) -> float | None:
        sp = make_spider(CapitalSpider, target="plot")
        item = one_item(sp, CAPITAL_PLOT, "capital_detail_plot.html", ">12.23 a<", f">{size}<")
        return item["plot_area_ares"]

    def test_the_saved_size_is_read(self) -> None:
        self.assertEqual(self.plot("12.23 a"), 12.23)

    def test_ten_hectares_written_with_a_thousands_comma(self) -> None:
        self.assertEqual(self.plot("1,000 a"), 1000.0)

    def test_a_large_plot_with_a_thousands_comma_and_a_decimal(self) -> None:
        self.assertEqual(self.plot("1,234.5 a"), 1234.5)


class RealuPlotSizeTest(unittest.TestCase):
    def house_plot(self, size: str) -> float | None:
        """A house page's "Sklypo plotas" row ("12.00 a" on the saved reserved house)."""
        item = one_item(
            make_spider(RealuSpider),
            REALU_HOUSE,
            "realu_detail_house_reserved.html",
            '<span class="dd">12.00 a',
            f'<span class="dd">{size}',
        )
        return item["plot_area_ares"]

    def test_the_saved_size_is_read(self) -> None:
        self.assertEqual(self.house_plot("12.00 a"), 12.0)

    def test_ten_hectares_on_a_house_ad(self) -> None:
        self.assertEqual(self.house_plot("1 000.00 a"), 1000.0)

    def test_hectares_on_a_house_ad(self) -> None:
        self.assertEqual(self.house_plot("0.15 ha"), 15.0)

    def test_ten_hectares_on_a_plot_ad(self) -> None:
        item = one_item(
            make_spider(RealuSpider, target="plot"),
            REALU_SITE,
            "realu_detail_site_jokubavas.html",
            '<span class="dd">17.00 a',
            '<span class="dd">1 721.00 a',
        )
        self.assertEqual(item["plot_area_ares"], 1721.0)


class HectaresOnAHouseAdTest(unittest.TestCase):
    """The agency spiders read "Sklypo plotas" of a house page; "1,2 ha" is 120 a."""

    def test_alginosnt(self) -> None:
        item = one_item(
            make_spider(AlginosntSpider),
            ALGINOS_HOUSE,
            "alginosnt_detail_house.html",
            "<td>32 a.",
            "<td>1,2 ha",
        )
        self.assertEqual(item["plot_area_ares"], 120.0)

    def test_meguvosbustas(self) -> None:
        item = one_item(
            make_spider(MeguvosbustasSpider),
            MEGUVOS_HOUSE,
            "meguvosbustas_detail_house.html",
            "<td>9 a",
            "<td>1,2 ha",
        )
        self.assertEqual(item["plot_area_ares"], 120.0)

    def test_pamario_nt(self) -> None:
        item = one_item(
            make_spider(PamarioNtSpider),
            PAMARIO_HOUSE,
            "pamario_nt_detail_house.html",
            'obj-border-right">2 a.',
            'obj-border-right">1,2 ha',
        )
        self.assertEqual(item["plot_area_ares"], 120.0)


class FreeTextSizesTest(unittest.TestCase):
    """kretingosskelbimai reads the sizes out of the ad's own text ("231.23 kv. m.", "8.71 a.")."""

    def item(self, old: str, new: str):
        return one_item(
            make_spider(KretingosskelbimaiSpider),
            KRETINGOS_HOUSE,
            "kretingosskelbimai_detail_house.html",
            old,
            new,
        )

    def test_a_floor_area_with_a_thousands_space(self) -> None:
        item = self.item("231.23 kv. m.", "1 500 kv. m")
        self.assertEqual(item["area_sqm"], 1500.0)

    def test_a_plot_in_hectares(self) -> None:
        # Both mentions: "priklauso 8.71 a. ... SKLYPAS" and "Bendras sklypo plotas 8.71 a.".
        item = self.item("8.71 a.", "0,15 ha")
        self.assertEqual(item["plot_area_ares"], 15.0)


if __name__ == "__main__":
    unittest.main()
