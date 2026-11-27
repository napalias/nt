"""The item pipeline order is a privacy guard (CLAUDE.md rule 6).

The contact-data scrub must run before anything that validates, normalises, geocodes, hashes,
logs or stores a listing, so a phone number or e-mail never reaches the database or a log
line. The order lives in `ITEM_PIPELINES` of the project settings (lower number runs first).

    bash scripts/wt.sh scrapers python -m unittest tests.test_pipeline_order
"""

import importlib
import inspect
import unittest

from scrapy.spiderloader import SpiderLoader
from scrapy.utils.project import get_project_settings

SCRUB = "realestate_spiders.pipelines.ScrubPipeline"
# Listing pipelines that judge, change, hash or store an ad: every one runs after the scrub.
AFTER_SCRUB = [
    "realestate_spiders.pipelines.AvailabilityPipeline",
    "realestate_spiders.pipelines.JevScreenPipeline",
    "realestate_spiders.pipelines.ValidatePipeline",
    "realestate_spiders.pipelines.NormalizePipeline",
    "realestate_spiders.pipelines.GeocodePipeline",
    "realestate_spiders.pipelines.DjangoWritePipeline",
]


def order_problems(pipelines: dict[str, int]) -> list[str]:
    """What is wrong with this ITEM_PIPELINES mapping, as short sentences; [] when it is fine."""
    if SCRUB not in pipelines:
        return [f"{SCRUB} is not enabled"]
    problems = []
    scrub = pipelines[SCRUB]
    for name, priority in pipelines.items():
        if name != SCRUB and priority <= scrub:
            problems.append(f"{name} ({priority}) does not run after the scrub ({scrub})")
    for name in AFTER_SCRUB:
        if name not in pipelines:
            problems.append(f"{name} is not enabled")
    return problems


class OrderCheckTest(unittest.TestCase):
    """The check itself can fail: it is not a test that passes whatever the settings say."""

    GOOD = {SCRUB: 50, **{name: 100 + i for i, name in enumerate(AFTER_SCRUB)}}

    def test_a_good_order_has_no_problem(self) -> None:
        self.assertEqual(order_problems(self.GOOD), [])

    def test_a_pipeline_before_the_scrub_is_a_problem(self) -> None:
        bad = {**self.GOOD, "realestate_spiders.pipelines.ValidatePipeline": 10}
        self.assertEqual(len(order_problems(bad)), 1)

    def test_a_pipeline_with_the_scrub_priority_is_a_problem(self) -> None:
        bad = {**self.GOOD, "realestate_spiders.pipelines.NormalizePipeline": 50}
        self.assertEqual(len(order_problems(bad)), 1)

    def test_a_missing_scrub_is_a_problem(self) -> None:
        bad = {k: v for k, v in self.GOOD.items() if k != SCRUB}
        self.assertTrue(order_problems(bad))


class ProjectPipelineOrderTest(unittest.TestCase):
    def test_scrub_runs_before_everything_else(self) -> None:
        pipelines = get_project_settings().getdict("ITEM_PIPELINES")
        self.assertEqual(order_problems(pipelines), [])

    def test_every_enabled_pipeline_exists(self) -> None:
        # A mistyped name would silently disable a guard (Scrapy fails late, at crawl start).
        for name in get_project_settings().getdict("ITEM_PIPELINES"):
            with self.subTest(pipeline=name):
                module, _, cls = name.rpartition(".")
                self.assertTrue(hasattr(importlib.import_module(module), cls))

    def test_no_listing_spider_replaces_the_pipelines(self) -> None:
        # A spider's custom_settings ITEM_PIPELINES would drop the scrub for its ads.
        loader = SpiderLoader.from_settings(get_project_settings())
        for name in loader.list():
            cls = loader.load(name)
            if ".spiders.listings." not in inspect.getmodule(cls).__name__:
                continue
            with self.subTest(spider=name):
                self.assertNotIn("ITEM_PIPELINES", getattr(cls, "custom_settings", None) or {})


if __name__ == "__main__":
    unittest.main()
