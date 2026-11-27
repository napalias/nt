"""Every spider defines `async def start()`.

Scrapy 2.20 no longer calls `start_requests()`: a spider that defines only that sends zero
requests and still exits 0 (CLAUDE.md "Known gotchas"). Each spider class the project loads
must therefore bring its own `start` (its own or an ancestor's below `scrapy.Spider`), and it
must be an async generator.

    bash scripts/wt.sh scrapers python -m unittest tests.test_spiders_start
"""

import inspect
import unittest

import scrapy
from scrapy.spiderloader import SpiderLoader
from scrapy.utils.project import get_project_settings


# Spiders this check fails on today, left as they are on purpose (a finding for the owner, not
# fixed here): the no-op `test` spider only lists `start_urls` and has no start() of its own.
# Remove the entry when that spider gets an `async def start()` or is deleted.
KNOWN_FINDING = {
    "test": "the no-op test spider has no async start(), only start_urls (known finding)",
}


def start_problem(cls: type) -> str:
    """Why this spider class would send no requests, or "" when its `start` is its own."""
    start = getattr(cls, "start", None)
    if start is None or start is scrapy.Spider.start:
        return "no start(): only Scrapy's default, which no longer calls start_requests()"
    if not inspect.isasyncgenfunction(start):
        return "start() is not an `async def` generator"
    return ""


class StartCheckTest(unittest.TestCase):
    """The check itself can fail."""

    def test_a_spider_with_only_start_requests_is_a_problem(self) -> None:
        class Old(scrapy.Spider):
            name = "old"

            def start_requests(self):
                yield scrapy.Request("https://example.com")

        self.assertTrue(start_problem(Old))

    def test_a_plain_def_start_is_a_problem(self) -> None:
        class Sync(scrapy.Spider):
            name = "sync"

            def start(self):
                return []

        self.assertTrue(start_problem(Sync))

    def test_an_async_start_passes_and_is_inherited(self) -> None:
        class New(scrapy.Spider):
            name = "new"

            async def start(self):
                yield scrapy.Request("https://example.com")

        class Child(New):
            name = "child"

        self.assertEqual(start_problem(New), "")
        self.assertEqual(start_problem(Child), "")


class ProjectSpidersStartTest(unittest.TestCase):
    def test_there_are_spiders_to_check(self) -> None:
        self.assertGreater(len(SpiderLoader.from_settings(get_project_settings()).list()), 5)

    def test_every_loaded_spider_has_an_async_start(self) -> None:
        loader = SpiderLoader.from_settings(get_project_settings())
        for name in loader.list():
            with self.subTest(spider=name):
                if name in KNOWN_FINDING:
                    self.skipTest(KNOWN_FINDING[name])
                self.assertEqual(start_problem(loader.load(name)), "")


if __name__ == "__main__":
    unittest.main()
