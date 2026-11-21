"""GeocodePipeline: the cached geocoder's hit, miss and outage paths, the city-centre fallback,
and proof that the lookup runs in a thread, not in the event loop.

    docker compose exec scraper_worker python -m unittest tests.test_geocode_pipeline -v

No network and no database: the geocoder function is replaced. The last test runs a real
`scrapy runspider` under the project's asyncio reactor, to show Scrapy awaits the coroutine
process_item and the loop keeps running while a (slow) lookup is waiting.
"""

import asyncio
import json
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import django_setup

django_setup.setup()

from apps.geo.geocoder import GeocodeHit, GeocoderUnavailable  # noqa: E402
from scrapy.exceptions import DropItem  # noqa: E402

from realestate_spiders.items import ListingItem, PermitItem  # noqa: E402
from realestate_spiders.pipelines import GeocodePipeline  # noqa: E402

SCRAPERS_DIR = Path(__file__).resolve().parent.parent
GEOCODE = "realestate_spiders.pipelines.geocode"
CONNECTIONS = "realestate_spiders.pipelines.connections"


def make_item(**overrides) -> ListingItem:
    item = ListingItem(
        url="https://domoplius.lt/skelbimai/namas-123.html",
        source="domoplius",
        title="Namas Kretingoje",
        address="Kretingos r. sav., Stančiuose, Žinių g.",
        city="Kretinga",
        property_type="house",
        listing_type="sale",
    )
    for key, value in overrides.items():
        item[key] = value
    return item


def hit(precision="street", lat=55.91, lng=21.31, query="Žinių g., Stančiai", cached=False):
    return GeocodeHit(lat, lng, precision, "Žinių g., Stančiai", query, cached)


def run(pipeline: GeocodePipeline, item):
    return asyncio.run(pipeline.process_item(item, MagicMock()))


class GeocodePipelineTest(unittest.TestCase):
    def setUp(self):
        self.pipeline = GeocodePipeline()
        self.addCleanup(self.pipeline.close_spider)
        patcher = patch(CONNECTIONS)
        self.connections = patcher.start()
        self.addCleanup(patcher.stop)

    def test_source_coordinates_pass_through_as_exact(self):
        item = make_item(latitude=55.88, longitude=21.24)
        with patch(GEOCODE) as geocode:
            out = run(self.pipeline, item)
        self.assertEqual(out["location_precision"], "exact")
        geocode.assert_not_called()

    def test_source_precision_is_kept(self):
        item = make_item(latitude=55.88, longitude=21.24, location_precision="street")
        out = run(self.pipeline, item)
        self.assertEqual(out["location_precision"], "street")

    def test_other_items_pass_through(self):
        permit = PermitItem()
        with patch(GEOCODE) as geocode:
            self.assertIs(run(self.pipeline, permit), permit)
        geocode.assert_not_called()

    def test_a_hit_sets_coordinates_and_precision(self):
        for precision in ("exact", "street", "city"):
            with self.subTest(precision=precision):
                with patch(GEOCODE, return_value=hit(precision)):
                    out = run(self.pipeline, make_item())
                self.assertEqual(out["location_precision"], precision)
                self.assertEqual((out["latitude"], out["longitude"]), (55.91, 21.31))

    def test_the_geocoder_gets_the_cleaned_queries_most_specific_first(self):
        item = make_item(address="Kretingos r. sav., Stančiuose, Žinių g., Namai")
        with patch(GEOCODE, return_value=hit()) as geocode:
            run(self.pipeline, item)
        (queries,), _ = geocode.call_args
        self.assertEqual(queries[0], "Žinių g., Stančiai, Kretingos rajono savivaldybė")
        self.assertNotIn("Namai", " ".join(queries))

    def test_no_match_falls_back_to_the_city_centre(self):
        with patch(GEOCODE, return_value=None):
            out = run(self.pipeline, make_item())
        self.assertEqual(out["location_precision"], "city")
        self.assertEqual((out["latitude"], out["longitude"]), (55.8835, 21.2420))

    def test_an_outage_falls_back_to_the_city_centre(self):
        with patch(GEOCODE, side_effect=GeocoderUnavailable("down")):
            out = run(self.pipeline, make_item())
        self.assertEqual(out["location_precision"], "city")
        self.assertEqual((out["latitude"], out["longitude"]), (55.8835, 21.2420))

    def test_an_outage_falls_back_to_the_municipality_named_in_the_genitive(self):
        # realu and the agencies write "Kretingos m." and give no separate city.
        cases = (
            "Kretingos m., Kretingos r. sav.",
            "Darbėnų mstl., Kretingos r. sav.",
            "Kiauleikių k., Kretingos rajono sav.",
        )
        for address in cases:
            with self.subTest(address=address):
                item = make_item(address=address, city="")
                with patch(GEOCODE, side_effect=GeocoderUnavailable("down")):
                    out = run(self.pipeline, item)
                self.assertEqual(out["location_precision"], "city")
                self.assertEqual((out["latitude"], out["longitude"]), (55.8835, 21.2420))

    def test_a_street_named_after_a_town_is_no_fallback(self):
        item = make_item(address="Nežinomas kaimas, Vilniaus g. 5", city="")
        with patch(GEOCODE, side_effect=GeocoderUnavailable("down")), self.assertRaises(DropItem):
            run(self.pipeline, item)

    def test_unknown_place_without_a_fallback_is_dropped(self):
        for result in ({"return_value": None}, {"side_effect": GeocoderUnavailable("down")}):
            with self.subTest(result=result):
                item = make_item(address="Nežinomas kaimas", city="Nežinomas")
                with patch(GEOCODE, **result), self.assertRaises(DropItem):
                    run(self.pipeline, item)

    def test_the_lookup_runs_in_a_pool_thread_not_the_loop_thread(self):
        seen = {}

        def lookup(queries):
            seen["thread"] = threading.current_thread()
            return hit()

        with patch(GEOCODE, side_effect=lookup):
            run(self.pipeline, make_item())
        self.assertIsNot(seen["thread"], threading.main_thread())
        self.assertTrue(seen["thread"].name.startswith("geocode"))

    def test_the_event_loop_keeps_running_during_a_slow_lookup(self):
        ticks = []

        def slow_lookup(queries):
            time.sleep(0.3)
            return hit()

        async def scenario():
            async def ticker():
                while True:
                    ticks.append(1)
                    await asyncio.sleep(0.01)

            task = asyncio.ensure_future(ticker())
            out = await self.pipeline.process_item(make_item(), MagicMock())
            task.cancel()
            return out

        with patch(GEOCODE, side_effect=slow_lookup):
            out = asyncio.run(scenario())
        self.assertEqual(out["location_precision"], "street")
        # A blocked loop would tick once or twice; a free one about 30 times.
        self.assertGreater(len(ticks), 10)

    def test_the_database_connection_is_closed_after_every_lookup(self):
        with patch(GEOCODE, return_value=hit()):
            run(self.pipeline, make_item())
        self.assertEqual(self.connections.close_all.call_count, 1)

        with patch(GEOCODE, side_effect=GeocoderUnavailable("down")):
            run(self.pipeline, make_item())
        self.assertEqual(self.connections.close_all.call_count, 2)

        with patch(GEOCODE, side_effect=RuntimeError("bug")):
            with self.assertRaises(RuntimeError):
                run(self.pipeline, make_item())
        self.assertEqual(self.connections.close_all.call_count, 3)

    def test_a_bug_in_the_lookup_is_not_hidden_as_a_fallback(self):
        with patch(GEOCODE, side_effect=RuntimeError("bug")):
            with self.assertRaises(RuntimeError):
                run(self.pipeline, make_item())


SPIDER = """
import asyncio
import json
import time

import scrapy
from scrapy import signals

import realestate_spiders.pipelines as pipelines
from apps.geo.geocoder import GeocodeHit
from realestate_spiders.items import ListingItem


def slow_geocode(queries):
    time.sleep(0.5)  # a slow Nominatim, in the pool thread
    return GeocodeHit(55.91, 21.31, "street", "Žinių g., Stančiai", queries[0], False)


pipelines.geocode = slow_geocode


class ProbeSpider(scrapy.Spider):
    name = "probe"

    @classmethod
    def from_crawler(cls, crawler, *args, **kwargs):
        spider = super().from_crawler(crawler, *args, **kwargs)
        crawler.signals.connect(spider.on_item, signal=signals.item_scraped)
        spider.ticks = 0
        spider.result = None
        return spider

    async def _tick(self):
        while True:
            self.ticks += 1
            await asyncio.sleep(0.01)

    async def start(self):
        self._ticker = asyncio.ensure_future(self._tick())
        yield ListingItem(
            url="https://example.invalid/1", source="probe", title="Namas",
            address="Kretingos r. sav., Stančiuose, Žinių g.", city="Kretinga",
            property_type="house", listing_type="sale",
        )

    def on_item(self, item, response, spider):
        self.result = dict(item)
        self._ticker.cancel()

    def closed(self, reason):
        with open(self.out, "w") as f:
            json.dump({"item": self.result, "ticks": self.ticks}, f)
"""


class ScrapyAwaitsTheCoroutineTest(unittest.TestCase):
    def test_a_real_crawl_awaits_process_item_and_the_loop_stays_free(self):
        with tempfile.TemporaryDirectory() as tmp:
            spider_file = Path(tmp) / "probe_spider.py"
            spider_file.write_text(SPIDER)
            out = Path(tmp) / "result.json"
            plain_http = "scrapy.core.downloader.handlers.http11.HTTP11DownloadHandler"
            cmd = [
                sys.executable, "-m", "scrapy", "runspider", str(spider_file),
                "-a", f"out={out}",
                "-s", "LOG_LEVEL=WARNING",
                "-s", "DOWNLOAD_HANDLERS=" + json.dumps({"http": plain_http, "https": plain_http}),
                "-s", "EXTENSIONS=" + json.dumps(
                    {"realestate_spiders.extensions.ScrapeRunRecorder": None}
                ),
                "-s", "ITEM_PIPELINES=" + json.dumps(
                    {"realestate_spiders.pipelines.GeocodePipeline": 300}
                ),
            ]  # fmt: skip
            result = subprocess.run(
                cmd, cwd=SCRAPERS_DIR, capture_output=True, text=True, timeout=120
            )
            if result.returncode != 0 or not out.exists():
                self.fail(f"crawl failed (exit {result.returncode}):\n{result.stderr[-3000:]}")
            data = json.loads(out.read_text())

        self.assertEqual(data["item"]["location_precision"], "street", data)
        self.assertEqual((data["item"]["latitude"], data["item"]["longitude"]), (55.91, 21.31))
        # The lookup slept 0.5 s; a loop that was blocked would have ticked about once.
        self.assertGreater(data["ticks"], 15, data)
        self.assertNotIn("Traceback", result.stderr)


if __name__ == "__main__":
    unittest.main()
