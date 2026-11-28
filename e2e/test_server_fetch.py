"""A page built for a phone fetches with the phone's rights, not the Mac's.

SvelteKit runs a page's server-side `load` on the Mac. `frontend/src/hooks.server.ts` sends that
load's `/api/...` fetches on to the backend. The LAN gateway marks every request it lets through;
if the hook dropped the mark, the backend would take the fetch for the Mac's own, and its answer
would go out in the HTML a phone receives.

No page a phone may open has a server-side load today, so this asks for one that has: `/search`,
a Mac-only page the gateway itself would refuse. It is asked for the way the gateway passes a
page request on (with the mark) and with no joined phone's cookie.
"""

from support import BASE, E2ETestCase

SEARCH = "/search?lat=55.8894&lng=21.2420&radius_m=20000"
SEEDED_STREET = "Vilniaus g. 12"
SEEDED_PORTAL = "e2e.invalid"


class ServerSideFetch(E2ETestCase):
    def test_the_macs_own_request_is_built_with_the_ads(self):
        reply = self.page.request.get(BASE + SEARCH)

        self.assertEqual(200, reply.status)
        self.assertIn(SEEDED_STREET, reply.text())

    def test_a_request_with_the_gateways_mark_is_not_built_with_the_macs_data(self):
        reply = self.page.request.get(BASE + SEARCH, headers={"X-NT-Lan-Gateway": "1"})

        html = reply.text()
        self.assertNotIn(SEEDED_STREET, html)
        self.assertNotIn(SEEDED_PORTAL, html)
