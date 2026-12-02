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
        body = '<html><h1 class="obj-header-text">Kretinga, Vydmantų g., namas</h1></html>'
        url = "https://www.aruodas.lt/namai-kretingoje-2-1234567/"
        item = next(spider.parse_detail(_page(body, url=url)))
        self.assertEqual(item["address"], "Kretinga, Vydmantų g., namas")
