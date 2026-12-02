"""The pace of the crawler (CLAUDE.md "Scrapy", agent-rules rule 4).

At least 3 s pass between requests to a site, one request at a time per domain. These are the
project settings; a spider may only be slower, never faster. robots.txt is not read (the
owner's decision, 2 Dec 2026).

    bash scripts/wt.sh scrapers python -m unittest tests.test_polite_defaults
"""

import unittest

from scrapy.spiderloader import SpiderLoader
from scrapy.utils.project import get_project_settings

MIN_DELAY_S = 3
MAX_PER_DOMAIN = 1


class PoliteProjectDefaultsTest(unittest.TestCase):
    def test_robots_txt_is_not_read(self) -> None:
        self.assertIs(get_project_settings().getbool("ROBOTSTXT_OBEY"), False)

    def test_download_delay_is_at_least_three_seconds(self) -> None:
        self.assertGreaterEqual(get_project_settings().getfloat("DOWNLOAD_DELAY"), MIN_DELAY_S)

    def test_the_delay_is_not_randomised_below_three_seconds(self) -> None:
        # Scrapy's default spreads each wait over 0.5x to 1.5x of DOWNLOAD_DELAY, so a 3 s
        # source would be asked again after 1.5 s (and pamario-nt, whose robots.txt asks for
        # 10 s, after 5). The stated minimum is a minimum: the delay is fixed.
        self.assertIs(get_project_settings().getbool("RANDOMIZE_DOWNLOAD_DELAY"), False)

    def test_one_request_at_a_time_per_domain(self) -> None:
        settings = get_project_settings()
        self.assertEqual(settings.getint("CONCURRENT_REQUESTS_PER_DOMAIN"), MAX_PER_DOMAIN)
        # A per-IP limit, when set, replaces the per-domain one; it must stay unset.
        self.assertEqual(settings.getint("CONCURRENT_REQUESTS_PER_IP"), 0)


class PoliteSpiderOverridesTest(unittest.TestCase):
    """What a spider's custom_settings say about the pace: slower is fine, faster is not."""

    def test_no_spider_is_faster_than_the_defaults(self) -> None:
        loader = SpiderLoader.from_settings(get_project_settings())
        for name in loader.list():
            custom = getattr(loader.load(name), "custom_settings", None) or {}
            with self.subTest(spider=name):
                self.assertGreaterEqual(
                    float(custom.get("DOWNLOAD_DELAY", MIN_DELAY_S)), MIN_DELAY_S
                )
                self.assertLessEqual(
                    int(custom.get("CONCURRENT_REQUESTS_PER_DOMAIN", MAX_PER_DOMAIN)),
                    MAX_PER_DOMAIN,
                )


if __name__ == "__main__":
    unittest.main()
