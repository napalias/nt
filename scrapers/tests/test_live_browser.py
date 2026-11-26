"""The live browser's side in the scrapers: BROWSER_HEADED=1 (set only on the `live_browser`
service) makes every crawl's browser headed and changes nothing else, and the backend's
session task takes the same profile lock the scans and `pnpm session` take."""

import importlib
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import django_setup

django_setup.setup()  # live_browser imports the backend's models

from scrapy import Spider  # noqa: E402
from scrapy.utils.test import get_crawler  # noqa: E402

from realestate_spiders import browser_session as bs  # noqa: E402
from realestate_spiders import settings as project_settings  # noqa: E402


def _settings_with(env: dict[str, str]):
    """The project settings module as a process with this environment would load it."""
    with mock.patch.dict(os.environ, env, clear=False):
        if "BROWSER_HEADED" not in env:
            os.environ.pop("BROWSER_HEADED", None)
        module = importlib.reload(project_settings)
    return {name: getattr(module, name) for name in dir(module) if name.isupper()}


class HeadedSwitchTest(unittest.TestCase):
    def tearDown(self) -> None:
        # Leave the module as this process's own environment has it.
        importlib.reload(project_settings)

    def test_headless_by_default(self) -> None:
        settings = _settings_with({})
        self.assertFalse(settings["BROWSER_HEADED"])
        self.assertEqual(settings["PLAYWRIGHT_LAUNCH_OPTIONS"], {"headless": True})
        self.assertTrue(settings["BROWSER_SESSION_HEADLESS"])

    def test_headed_in_the_live_browser(self) -> None:
        settings = _settings_with({"BROWSER_HEADED": "1"})
        self.assertTrue(settings["BROWSER_HEADED"])
        self.assertEqual(settings["PLAYWRIGHT_LAUNCH_OPTIONS"], {"headless": False})
        self.assertFalse(settings["BROWSER_SESSION_HEADLESS"])

    def test_only_exactly_1_switches_it_on(self) -> None:
        for value in ("0", "", "true", "yes"):
            with self.subTest(value=value):
                self.assertFalse(project_settings.browser_headed({"BROWSER_HEADED": value}))

    def test_nothing_else_changes(self) -> None:
        """No user agent, flag, header or politeness setting differs between the two."""
        headless = _settings_with({})
        headed = _settings_with({"BROWSER_HEADED": "1"})
        changed = {name for name in headless if headless[name] != headed.get(name)}
        self.assertEqual(
            changed, {"BROWSER_HEADED", "PLAYWRIGHT_LAUNCH_OPTIONS", "BROWSER_SESSION_HEADLESS"}
        )
        self.assertEqual(set(headed["PLAYWRIGHT_LAUNCH_OPTIONS"]), {"headless"})

    def test_a_session_crawl_opens_its_profile_headed(self) -> None:
        settings = _settings_with({"BROWSER_HEADED": "1"})
        crawler = get_crawler(
            HeadedDemoSpider,
            settings_dict={
                "BROWSER_SESSION_SOURCES": ["demo"],
                "BROWSER_SESSION_HEADLESS": settings["BROWSER_SESSION_HEADLESS"],
                "BROWSER_PROFILES_DIR": tempfile.gettempdir(),
            },
        )
        middleware = bs.BrowserSessionMiddleware.from_crawler(crawler)
        self.assertFalse(middleware.context_kwargs["headless"])


class HeadedDemoSpider(bs.BrowserSessionSpider, Spider):
    name = "demo"


class SessionLockTest(unittest.TestCase):
    """apps/listings/live_browser.profile_lock: the scrapers' ProfileLock, one format."""

    def test_the_live_browser_holds_the_same_lock_as_a_scan(self) -> None:
        from apps.listings import live_browser
        from django.test import override_settings

        with tempfile.TemporaryDirectory() as root, override_settings(BROWSER_PROFILES_DIR=root):
            lock = live_browser.profile_lock("domoplius", 30)
            self.assertIsInstance(lock, bs.ProfileLock)
            self.assertEqual(lock.directory, Path(root) / "domoplius")
            self.assertEqual(lock.holder, "session-view")
            self.assertGreater(lock.hold_s, 30 * 60)
            lock.acquire()
            scan = bs.ProfileLock(lock.directory, "domoplius", "scan", 60)
            with self.assertRaises(bs.ProfileLocked):
                scan.acquire()
            lock.release()
            scan.acquire()  # free again once the owner's browser closed
            scan.release()

    def test_the_profile_path_is_checked(self) -> None:
        from apps.listings import live_browser

        with self.assertRaises(ValueError):
            live_browser.profile_path("../etc")


if __name__ == "__main__":
    unittest.main()
