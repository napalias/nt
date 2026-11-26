# End-to-end smoke tests

A small suite that drives the real frontend in a headless Chromium against a private copy of
the app with known data, and asserts on what the owner sees: text, counts and the URL. It
exists because a link nobody clicked was broken (`/filters` "Atidaryti sąrašą" sent
`?saved_search=`, the list page reads `?saved=`), and type checks cannot see that.

Python, stdlib `unittest`, Playwright's sync API. No new dependency: it runs inside the
scrapers image (`nt-scraper_worker`), which already has Playwright and Chromium and has no
pytest.

## Run it

```bash
bash scripts/wt.sh up        # the private app: throwaway database, backend and frontend dev servers
bash scripts/wt.sh e2e       # reseed the private database, then run every test (about 1.5 minutes)
bash scripts/wt.sh down      # when you are done
```

`e2e` exits non-zero when a test fails. More forms:

```bash
bash scripts/wt.sh e2e seed                       # only reseed (e2e/seed.py)
bash scripts/wt.sh e2e -v test_scans              # one module
bash scripts/wt.sh e2e -v test_listings.QuickFilters.test_the_plot_chip_filters_to_plots
```

Everything after `e2e` goes to `python -m unittest` (working directory `e2e/`). A failed test
leaves a screenshot in `.shots/e2e/`. `E2E_TIMEOUT_MS` (default 20000) is the per-assertion
wait: the dev server compiles a page on first use.

The seed runs through `manage.py shell` in the private backend and **clears the owner's tables
first** (listings, marks, areas, rules, filters, attention items, scan runs). It refuses to run
unless the database name starts with `realestate_` and is not `realestate`, which is the real
one. Run twice it gives the same state. Each `e2e` run reseeds, so every run starts equal.

## What the seed gives (the tests rely on these numbers)

| Thing | State |
|---|---|
| Listings | 13 ads from Aruodas, Domoplius and Skelbiu, saved through `save_scraped`, so signals, price history and keyword scoring run as in a crawl; `run_dedup()` ran afterwards |
| The list ("Visi") | 10 properties: the Vilniaus g. 12 house is one property from two portals (merged by the matcher), a house with a price drop, two houses 300 m apart in Kurmaičiai, three plots, a house with a town-level pin, and the two Kalnalio ads |
| Hidden / inactive | 1 house hidden by a disliked area (Salantai), 1 ad that left its portal |
| Unsure pair | the two Kalnalio ads: the matcher scored them in the grey band, no AI key, so they wait for the owner |
| Home point | Kretinga, centre; default dislike radius 3 km |
| Keyword rule | "Miškas šalia" (+2, stem "mišk"): matches 2 ads |
| Needs attention | one open `mass_miss` item for `capital`, made directly (no notification is sent) |
| Not there | marks, saved filters, digest history, any notification channel |

Portal URLs and photos use the reserved `.invalid` domain. The browser never reaches them: the
harness answers photo and map-tile requests with a grey image and fails any test that asks for
another outside host.

## What every test is held to (`support.py`)

A test fails on any of these even if it never looks:

- a console error, or an uncaught page error;
- an HTTP 4xx or 5xx from `/api/` that the test did not announce (`expect_api_error`);
- a request to a host that is not the app (so no real site, geocoder, mailbox or tile server
  is ever called).

`test_harness.py` proves the three rules fire. Locators are roles and labels, not CSS classes.

## Coverage

| File | Flows |
|---|---|
| `test_listings.py` | list with cards and view tabs; favourite and the "Mėgstami" count; a note on the card; "Nepatinka ši vieta" hides the ads nearby at once and "Atšaukti" brings them back; the hidden view and why an ad is hidden; the inactive view; the action disabled for a town-level pin; keyword in the filter and the URL; plot chip; sort by price; the merged ad's page with both portals and the price history |
| `test_filters.py` | create a saved filter, "Atidaryti sąrašą" opens a list that is really filtered (URL parameter and result count) |
| `test_keywords.py` | create a rule, live preview count, switch it off |
| `test_locations.py` | add an area by clicking the map, switch it off, bring it back |
| `test_settings.py` | change the default radius and save; the digest card names the missing channel variables |
| `test_map.py` | the canvas renders (live WebGL); its count equals the list's count for the same filters |
| `test_duplicates.py` | the unsure pair shows both ads; answer, then "Atšaukti" in the hold: nothing is sent (checked through the API); the merged group |
| `test_scans.py` | the needs-attention item with its steps; dismiss asks first; the header count follows; sources and history |
| `test_phone.py` | 390 px wide: list (also with the filter panel open), map and scans do not scroll sideways |
| `test_lan.py` | the LAN door through the real nginx gateway (`wt.sh up` starts a private one, reachable here as http://localhost): sharing off refuses everything; join with the right, wrong and old key; the cookie's flags; a new key signs devices out; Mac-only pages and API refused; path tricks, forged headers, the websocket and big bodies refused; marks go through, drawing an area does not; the join link is rate-limited; a 390 px phone joins and uses the list, an ad, the map, compare, triage and progress with no refused call and no Mac-only link; the /settings card: on, new key, off |

## Deliberately not covered

- **Real sites.** No portal is visited; photos and tiles are stubs. Spiders have their own tests.
- **A real mailbox or Telegram.** No channel is configured, nothing is sent: "Siųsti dabar" and
  "Sutvarkyta, tęsti skenavimą" (which queues a scan) are never pressed.
- **A real geocoder.** Address search (Nominatim) is not exercised; the suite adds areas by
  clicking the map.
- **Sending a duplicate verdict.** It is a permanent decision with no undo in the API. Only the
  cancelled path is tested.
- The older pages (`/`, `/search`, `/finder`, `/searches`, `/preferences`, `/property`), editing
  a filter or rule, the home point picker, paging, map pin clicks and clusters, and keyboard-only
  use.
- Scale: twelve ads cannot show a slow list.

## Writing a test

Subclass `E2ETestCase` (`self.page`, `self.api`, `self.open(path)`, `self.card(title)`,
`self.toast(text)`). Rules that keep the suite stable:

- **Undo what you change, through the API,** with `addCleanup` (a favourite, a note, a disliked
  area via `snapshot_locations()`, a setting). The API never deletes, so an "undone" row stays:
  assert counts relative to a snapshot, and give anything with a unique name (rule label, area
  label) a name that is new each run.
- A change the API cannot undo (dismissing the attention item) needs a reseed:
  `bash scripts/wt.sh e2e seed`. The test says so when it finds the item gone.
- Do not pin the "Nauji" tab: cards are marked seen as they scroll into view, so it falls during a run.
- Wait with `expect(...)`, never with a fixed sleep, except where time is the thing tested
  (the duplicates undo window).
- A step that can land before a page piece is ready (the map's click handler) goes in
  `self.retry`.
- If a test exposes a real bug, mark it `@unittest.expectedFailure` with a one-line reason
  and report the bug; do not fix application code from here.
