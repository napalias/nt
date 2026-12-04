"""Aruodas spider: start URL from the registry (Kretinga only) and map coordinates (#15).

No network: the spider is built in memory and fed pages made here.
"""

from __future__ import annotations

import unittest

from apps.listings.sources import get_source
from scrapy.http import HtmlResponse, Request

from realestate_spiders.spiders.listings.aruodas import AruodasSpider

KRETINGA = "https://www.aruodas.lt/namai/kretingoje/"


def _page(body: str, url: str = "https://www.aruodas.lt/namai-kretingoje-x-1-123/") -> HtmlResponse:
    return HtmlResponse(url=url, body=body.encode(), encoding="utf-8", request=Request(url))


class StartUrlTests(unittest.TestCase):
    def test_registry_start_url_is_kretinga(self) -> None:
        source = get_source("aruodas")
        self.assertEqual(source.start_urls, (KRETINGA,))

    def test_spider_starts_at_the_registry_url_not_the_national_list(self) -> None:
        spider = AruodasSpider()
        self.assertEqual(spider.start_url, KRETINGA)
        self.assertEqual(spider.page_url(1), KRETINGA)

    def test_later_pages_stay_in_kretinga(self) -> None:
        spider = AruodasSpider()
        self.assertEqual(spider.page_url(2), KRETINGA + "puslapis/2/")

    def test_registry_page_cap_applies_by_default(self) -> None:
        self.assertEqual(AruodasSpider().max_pages, 3)

    def test_explicit_arg_wins_over_the_registry(self) -> None:
        self.assertEqual(AruodasSpider(max_pages="1").max_pages, 1)


class CoordinateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.spider = AruodasSpider()

    def test_lat_lng_keys(self) -> None:
        page = _page('<script>var m = {"lat": 55.8891, "lng": 21.2420};</script>')
        self.assertEqual(self.spider._extract_coordinates(page), ("55.8891", "21.2420"))

    def test_latitude_longitude_keys(self) -> None:
        page = _page('<script>{"latitude": 55.8891, "longitude": 21.2420}</script>')
        self.assertEqual(self.spider._extract_coordinates(page), ("55.8891", "21.2420"))

    def test_lon_key(self) -> None:
        page = _page('<script>{"lat": 55.8891, "lon": 21.2420}</script>')
        self.assertEqual(self.spider._extract_coordinates(page), ("55.8891", "21.2420"))

    def test_no_coordinates(self) -> None:
        self.assertEqual(self.spider._extract_coordinates(_page("<p>nieko</p>")), ("", ""))


class DescriptionTests(unittest.TestCase):
    """No aruodas page is saved (the source is paused): pages made here, in the shape the
    spider reads (`#collapsedText` text nodes, one per line)."""

    def test_the_brokers_signature_is_cut_and_the_facts_stay(self) -> None:
        page = _page(
            '<div id="collapsedText">Parduodamas namas su 12 a sklypu.<br>'
            "Šildymas dujinis.<br>Sertifikuota brokerė nr. 0000000<br>"
            "Dėl apžiūros skambinkite +370 600 00000<br>www.example.invalid</div>"
        )
        self.assertEqual(
            AruodasSpider()._extract_description(page),
            "Parduodamas namas su 12 a sklypu. Šildymas dujinis.",
        )


if __name__ == "__main__":
    unittest.main()


class AdLinkTests(unittest.TestCase):
    """The index reads ad links from the hrefs, whatever markup the result rows use."""

    def _links(self, body: str) -> list[str]:
        from realestate_spiders.spiders.listings.aruodas import ad_links

        return ad_links(_page(f"<html><body>{body}</body></html>", url=KRETINGA))

    def test_current_div_rows_are_read(self) -> None:
        body = (
            '<div class="list-row-v2 object-row"><div class="list-adress-v2"><h3>'
            '<a href="https://www.aruodas.lt/namai-kretingoje-vydmantuose-2-1234567/">x</a>'
            "</h3></div></div>"
        )
        self.assertEqual(
            self._links(body),
            ["https://www.aruodas.lt/namai-kretingoje-vydmantuose-2-1234567/"],
        )

    def test_old_table_rows_and_relative_links_are_read(self) -> None:
        body = (
            '<table><tr class="list-row"><td class="list-adress">'
            '<a href="/namai-kretingoje-2-7654321/">x</a></td></tr></table>'
            '<a href="/2-1111111">short</a>'
        )
        self.assertEqual(
            self._links(body),
            [
                "https://www.aruodas.lt/namai-kretingoje-2-7654321/",
                "https://www.aruodas.lt/2-1111111/",
            ],
        )

    def test_search_paging_and_other_sites_are_not_ads(self) -> None:
        body = (
            '<a href="/namai/kretingoje/puslapis/2/">2</a>'
            '<a href="/namai/kretingos-rajone/">rajonas</a>'
            '<a href="https://www.kampas.lt/namai-kretingoje-2-1234567/">other site</a>'
            '<a href="/namai-kretingoje-2-1234567/#map">dup</a>'
            '<a href="https://www.aruodas.lt/namai-kretingoje-2-1234567/">same</a>'
        )
        self.assertEqual(self._links(body), ["https://www.aruodas.lt/namai-kretingoje-2-1234567/"])

    def test_a_page_with_no_ads_is_kept_for_reading(self) -> None:
        import tempfile
        from pathlib import Path

        from realestate_spiders.spiders.listings.aruodas import save_empty_index

        with tempfile.TemporaryDirectory() as tmp:
            saved = save_empty_index(_page("<html><title>t</title></html>"), Path(tmp))
            self.assertIsNotNone(saved)
            self.assertIn(b"<title>t</title>", saved.read_bytes())

    def test_a_fetched_page_is_kept_under_a_safe_name(self) -> None:
        import tempfile
        from pathlib import Path

        from realestate_spiders.spiders.listings.aruodas import save_sample

        with tempfile.TemporaryDirectory() as tmp:
            saved = save_sample(_page("<html>ad</html>"), "ad-2-1234567/../x", Path(tmp))
            self.assertEqual(saved.parent, Path(tmp))
            self.assertEqual(saved.read_bytes(), b"<html>ad</html>")


class AddressTests(unittest.TestCase):
    def test_the_heading_stands_in_for_a_missing_address(self) -> None:
        spider = AruodasSpider()
        spider.samples_saved = 99  # no copy written by a test
        body = '<html><h1 class="obj-header-text">Kretinga, Vydmantų g., namas</h1></html>'
        url = "https://www.aruodas.lt/namai-kretingoje-2-1234567/"
        item = next(spider.parse_detail(_page(body, url=url)))
        self.assertEqual(item["address"], "Kretinga, Vydmantų g., namas")


# Trimmed from a real ad page (scrapers/recon/out/aruodas-pages/ad-2-1800972.html, 2 Dec 2026).
REAL_AD = """<html><body>
<a class="link-obj-thumb-big" href="https://aruodas-img.dgn.lt/object_62_134847286/n.jpg">
<img class="obj-thumb obj-thumb-big" src="https://aruodas-img.dgn.lt/object_62_134847286/n.jpg"
 data-url="https://aruodas-img.dgn.lt/object_62_134847286/n.jpg"
 data-full="https://aruodas-img.dgn.lt/object_61_134847286/n.jpg"></a>
<a class="link-obj-thumb" href="https://aruodas-img.dgn.lt/object_62_134847286/n.jpg">
<img class="obj-thumb" src="https://aruodas-img.dgn.lt/object_63_134847286/n.jpg"
 data-url="https://aruodas-img.dgn.lt/object_62_134847286/n.jpg"
 data-full="https://aruodas-img.dgn.lt/object_61_134847286/n.jpg"></a>
<a class="link-obj-thumb" href="https://aruodas-img.dgn.lt/object_62_134847284/n.jpg">
<img class="obj-thumb" src="https://aruodas-img.dgn.lt/object_63_134847284/n.jpg"
 data-full="https://aruodas-img.dgn.lt/object_61_134847284/n.jpg"></a>
<img class="obj-thumb obj-thumb-big" src="https://aruodas-img.dgn.lt/object_62_134847284/n.jpg"
 data-url="https://aruodas-img.dgn.lt/object_62_134847284/n.jpg">
<img src="https://static.aruodas.lt/static/svg/controls/direction_icon.svg">
<h2 class="obj-header-text-details">
Mūrinis namas            </h2>
<h1 class="obj-header-text-address">
Kretingos m., Kaštonų aklg.        </h1>
<div class="obj-summary-details">
<img src="x/icon-area.svg" alt="Plotas"><span>91.87 m²</span>
<img src="x/ico-floor.svg" alt="Aukštas"><span>2 aukštai</span>
<img src="x/rooms.svg" alt="Kambariai"><span>5 kambariai</span>
</div>
<span class="price-eur">
118 000 €                        </span>
<dl class="obj-details obj-details-top bordered-panel">
<dt>
  <span class="obj-details-top__label">Sklypo plotas:</span>
</dt>
<dd><span class="fieldValueContainer">
  15 a                        </span></dd>
<dt><img class="dl-icon" src="/BuildYear.svg">
  <span class="obj-details-top__label">Statybos metai:</span></dt>
<dd><span class="fieldValueContainer">1968</span></dd>
<dt><span class="obj-details-top__label">Pastato tipas:</span></dt>
<dd><span class="fieldValueContainer">Mūrinis</span></dd>
<dt><span class="obj-details-top__label">Namo tipas:</span></dt>
<dd><span class="fieldValueContainer">Namas (gyvenamasis)</span></dd>
<dt><span class="obj-details-top__label">Šildymas:</span></dt>
<dd><span class="fieldValueContainer">Dujinis, kietu kuru</span></dd>
</dl>
<a href="https://dongo.lt/precheck?coords=55.889333,21.219031&amp;utm_source=aruodas">x</a>
<h1 class="obj-header-text-address">Kretingos m., Kaštonų aklg.</h1>
<h2 class="obj-header-text-details">Mūrinis namas</h2>
</body></html>"""


class RealPageTests(unittest.TestCase):
    """The detail page as aruodas serves it (markup from a saved page)."""

    def setUp(self) -> None:
        spider = AruodasSpider()
        spider.samples_saved = 99  # no copy written by a test
        url = "https://www.aruodas.lt/namai-kretingoje-kastonu-aklg-2-1800972/"
        self.item = next(spider.parse_detail(_page(REAL_AD, url=url)))

    def test_title_and_address(self) -> None:
        self.assertEqual(self.item["title"], "Mūrinis namas, Kretingos m., Kaštonų aklg.")
        self.assertEqual(self.item["address"], "Kretingos m., Kaštonų aklg.")

    def test_sizes_rooms_floors_year(self) -> None:
        self.assertEqual(self.item["area_sqm"], 91.87)
        self.assertEqual(self.item["plot_area_ares"], 15.0)
        self.assertEqual(self.item["rooms"], 5)
        self.assertEqual(self.item["total_floors"], "2")
        self.assertEqual(self.item["year_built"], "1968")

    def test_building_type_and_heating(self) -> None:
        self.assertEqual(self.item["building_type"], "brick")
        self.assertEqual(self.item["heating_type"], "Dujinis, kietu kuru")

    def test_full_size_photos_only_once_each(self) -> None:
        self.assertEqual(
            self.item["photo_urls"],
            [
                "https://aruodas-img.dgn.lt/object_61_134847286/n.jpg",
                "https://aruodas-img.dgn.lt/object_61_134847284/n.jpg",
            ],
        )

    def test_the_pin_comes_from_the_coords_link(self) -> None:
        pin = (self.item["latitude"], self.item["longitude"])
        self.assertEqual(pin, ("55.889333", "21.219031"))

    def test_price(self) -> None:
        self.assertEqual(self.item["price"], "118 000 €")


RESERVED_STRIP = """<div class="advert-status-strip advert-status-strip--reserved">
            <span class="advert-status-strip__label">Objektas rezervuotas</span>
        </div>"""


class StatusStripTests(unittest.TestCase):
    """The strip aruodas draws over a reserved ad: on 2 of the 5 ad pages saved on 2 Dec 2026
    (1800972, 1803848), markup copied from them. A sold strip was not seen."""

    URL = "https://www.aruodas.lt/namai-kretingoje-kastonu-aklg-2-1800972/"

    def _item(self, markup: str):
        spider = AruodasSpider()
        spider.samples_saved = 99  # no copy written by a test
        return next(spider.parse_detail(_page(markup, url=self.URL)))

    def test_the_reserved_strip_is_passed_on_as_a_mark(self) -> None:
        item = self._item(REAL_AD.replace("<html><body>", "<html><body>" + RESERVED_STRIP, 1))
        self.assertEqual(item["_status_marks"], ["Objektas rezervuotas"])

    def test_an_ad_without_the_strip_carries_no_mark(self) -> None:
        self.assertEqual(self._item(REAL_AD)["_status_marks"], [])
