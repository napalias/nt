"""`scrapy crawl test` must never write its made-up ad anywhere (scrapers review F14).

In the containers `DATABASE_URL` is the real database and nothing there is ever deleted
(CLAUDE.md rule 8), so a spider that is not a data source must have no path to
`DjangoWritePipeline`, whatever else it does.

    bash scripts/wt.sh scrapers python -m unittest tests.test_test_spider
"""

import unittest

import scrapy
from apps.listings.sources import SOURCES
from scrapy.crawler import Crawler
from scrapy.http import HtmlResponse, Request
from scrapy.spiderloader import SpiderLoader
from scrapy.utils.project import get_project_settings

from realestate_spiders.items import ListingItem

WRITE = "realestate_spiders.pipelines.DjangoWritePipeline"
RECORDER = "realestate_spiders.extensions.ScrapeRunRecorder"


def crawl_settings(spidercls: type):
    """The settings a crawl of this spider runs with: the project's, then the spider's own."""
    return Crawler(spidercls, get_project_settings()).settings


def write_pipeline_reaches(spidercls: type) -> bool:
    """True when an item of this spider would pass through DjangoWritePipeline."""
    return WRITE in crawl_settings(spidercls).getdict("ITEM_PIPELINES")


class CheckCanFailTest(unittest.TestCase):
    """The check is not a test that passes whatever the spider says."""

    def test_a_spider_that_keeps_the_project_pipelines_is_caught(self) -> None:
        class Plain(scrapy.Spider):
            name = "plain-probe"

        self.assertTrue(write_pipeline_reaches(Plain))

    def test_a_spider_that_adds_the_write_pipeline_back_is_caught(self) -> None:
        class Readded(scrapy.Spider):
            name = "readded-probe"
            custom_settings = {"ITEM_PIPELINES": {WRITE: 400}}

        self.assertTrue(write_pipeline_reaches(Readded))


class TestSpiderWritesNothingTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.loader = SpiderLoader.from_settings(get_project_settings())
        cls.spidercls = cls.loader.load("test")

    def test_its_items_cannot_reach_the_write_pipeline(self) -> None:
        self.assertFalse(write_pipeline_reaches(self.spidercls))

    def test_it_has_no_item_pipeline_at_all(self) -> None:
        self.assertEqual(crawl_settings(self.spidercls).getdict("ITEM_PIPELINES"), {})

    def test_it_leaves_no_scrape_run_row(self) -> None:
        # Scrapy switches a component off by giving it the value None.
        self.assertIsNone(crawl_settings(self.spidercls).getwithbase("EXTENSIONS").get(RECORDER))
        self.assertIsNotNone(get_project_settings().getwithbase("EXTENSIONS").get(RECORDER))

    def test_it_still_yields_its_one_fake_item(self) -> None:
        """So the guard above is about a spider that does produce an item."""
        url = "https://httpbin.org/json"
        response = HtmlResponse(url=url, body=b"{}", request=Request(url), encoding="utf-8")
        items = list(self.spidercls().parse(response))
        self.assertEqual(len(items), 1)
        self.assertIsInstance(items[0], ListingItem)

    def test_every_spider_that_is_not_a_source_is_cut_off_too(self) -> None:
        """Not only `test`: any future spider outside the registry gets no write either."""
        registered = {s.spider for s in SOURCES}
        for name in self.loader.list():
            if name in registered:
                continue
            with self.subTest(spider=name):
                self.assertFalse(write_pipeline_reaches(self.loader.load(name)))


if __name__ == "__main__":
    unittest.main()
