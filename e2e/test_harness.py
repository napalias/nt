"""The suite's own rules: a test that never looks at the console still fails when the page
logs an error, an /api/ call answers 4xx/5xx, or something asks for a site outside the app.
Also the seed's guard: it clears the owner's tables, so it must refuse anything but a private
app copy."""

import unittest
from pathlib import Path

from support import E2ETestCase

SEED = Path(__file__).with_name("seed.py")
GUARD = Path(__file__).parents[1] / "backend" / "apps" / "listings" / "private_copy.py"


def load_guard() -> dict:
    """Run the guard the seed imports (backend/apps/listings/private_copy.py, also behind
    `manage.py seed_listings`) and return its names.

    The seed itself needs Django and a database and is fed to `manage.py shell` inside the
    private backend; this suite runs elsewhere. The guard file is plain Python with no
    imports on purpose, so the very text the seed executes is what is tested here."""
    namespace: dict = {}
    exec(compile(GUARD.read_text(), str(GUARD), "exec"), namespace)  # noqa: S102
    return namespace


class SeedGuard(unittest.TestCase):
    PRIVATE = {"NT_PRIVATE_APP": "1"}

    @classmethod
    def setUpClass(cls) -> None:
        cls.refusal = staticmethod(load_guard()["refusal"])

    def test_a_private_copy_with_the_marker_may_run(self) -> None:
        self.assertIsNone(self.refusal("realestate_agent_a464b7ac51db51b22", self.PRIVATE))
        self.assertIsNone(self.refusal("realestate_main", self.PRIVATE))

    def test_no_marker_is_refused_whatever_the_name(self) -> None:
        for name in ("realestate_agent_x", "realestate_restored_20261127", "realestate"):
            with self.subTest(name=name):
                self.assertTrue(self.refusal(name, {}))
                self.assertTrue(self.refusal(name, {"NT_PRIVATE_APP": ""}))
                self.assertTrue(self.refusal(name, {"NT_PRIVATE_APP": "0"}))

    def test_the_live_database_is_refused_even_with_the_marker(self) -> None:
        self.assertTrue(self.refusal("realestate", self.PRIVATE))

    def test_a_restored_copy_is_refused_even_with_the_marker(self) -> None:
        # scripts/stack.sh tells the owner to point DATABASE_URL at this name after a restore.
        self.assertTrue(self.refusal("realestate_restored_20261127", self.PRIVATE))
        self.assertTrue(self.refusal("realestate_restorecheck_20261127_101500", self.PRIVATE))

    def test_a_name_outside_the_private_pattern_is_refused(self) -> None:
        for name in ("postgres", "test_realestate_x", "other", ""):
            with self.subTest(name=name):
                self.assertTrue(self.refusal(name, self.PRIVATE))

    def test_the_seed_calls_the_guard_before_it_wipes_anything(self) -> None:
        source = SEED.read_text()
        self.assertIn("from apps.listings.private_copy import refusal\n", source)
        self.assertNotIn("def refusal(", source)  # the shared guard, not a copy
        call = source.index("refusal(db_name, os.environ)")
        self.assertLess(call, source.index("def wipe()"))
        self.assertLess(call, source.index("wipe()\n", source.index("def main()")))
        self.assertIn("raise SystemExit", source[call : call + 200])


class HarnessRules(E2ETestCase):
    def test_the_failure_rules_catch_what_they_promise(self):
        self.open("/listings")
        self.expect_api_error(404, "/api/listings/99999991")
        self.page.evaluate(
            """async () => {
                console.error('boom from the page');
                setTimeout(() => { throw new Error('late page error'); }, 0);
                await fetch('/api/listings/99999991');              // expected 404: allowed
                await fetch('/api/listings/99999992');              // unexpected 404: a problem
                await fetch('https://example.com/outside').catch(() => null);  // outside host
            }"""
        )
        self.page.wait_for_timeout(500)

        text = "\n".join(self.problems)
        self.assertIn("console error: boom from the page", text)
        self.assertIn("page error: late page error", text)
        self.assertIn("HTTP 404 from GET /api/listings/99999992", text)
        self.assertNotIn("99999991", text)
        self.assertIn("request to an outside host: https://example.com/outside", text)
        # They were all expected here: clear them so the verdict at the end passes.
        self.problems.clear()
