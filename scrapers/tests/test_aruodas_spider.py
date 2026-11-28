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
