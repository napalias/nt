"""The suite's own rules: a test that never looks at the console still fails when the page
logs an error, an /api/ call answers 4xx/5xx, or something asks for a site outside the app."""

from support import E2ETestCase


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
