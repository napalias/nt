"""No-op test spider that yields one fake item to check that a crawl runs end to end.

Usage:
    scrapy crawl test

It fetches its test page and yields one fake item, and nothing more: no item pipeline and no
ScrapeRun row. In the containers `DATABASE_URL` is the real database and nothing is ever
deleted there (CLAUDE.md rule 8), so a made-up "Test Listing" written by this spider would stay
in the owner's list for good. `scrapers/tests/test_test_spider.py` fails if its items can reach
the write pipeline.
"""

from datetime import UTC, datetime

import scrapy
from scrapy.http import Response

from realestate_spiders.items import ListingItem


class TestSpider(scrapy.Spider):
    name = "test"
    start_urls = ["https://httpbin.org/json"]

    # Replaces the project's ITEM_PIPELINES for this spider (a dict setting is replaced, not
    # merged, at spider priority): the item below is counted by Scrapy and dropped, never
    # scrubbed, validated, geocoded or written. The recorder is off too: it would add a
    # ScrapeRun row for a source that is not in the registry.
    custom_settings = {
        "ITEM_PIPELINES": {},
        "EXTENSIONS": {"realestate_spiders.extensions.ScrapeRunRecorder": None},
    }

    def parse(self, response: Response) -> ListingItem:
        yield ListingItem(
            url="https://example.com/test-listing",
            source="test",
            title="Test Listing — Kretinga",
            price=150000,
            area_sqm=120,
            rooms=4,
            address="Vilniaus g. 1",
            city="Kretinga",
            district="Kretinga",
            property_type="house",
            listing_type="sale",
            scraped_at=datetime.now(UTC).isoformat(),
        )
