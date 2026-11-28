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
bash scripts/wt.sh clean     # when the worktree itself is finished: drops its databases and volume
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
unless the backend carries `NT_PRIVATE_APP=1` (only `scripts/wt.sh up` sets it, on the private
backend), the database is named `realestate_<checkout>`, and that name is neither the real
`realestate` nor a restored copy (`realestate_restored_*`, `realestate_restorecheck_*`).
Run twice it gives the same state. Each `e2e` run reseeds, so every run starts equal.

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
| `test_listings.py` | list with cards and view tabs; favourite and the "Mėgstami" count; a note on the card; "Nepatinka ši vieta" hides the ads nearby at once and "Atšaukti" brings them back; the hidden view and why an ad is hidden; the inactive view; the action disabled for a town-level pin; keyword in the filter and the URL; plot chip; sort by price; the merged ad's page with both portals and the price history; a refused favourite or stage write rolls back on screen and shows an error toast (route the write to 500, `expect_api_error`) |
| `test_filters.py` | create a saved filter, "Atidaryti sąrašą" opens a list that is really filtered (URL parameter and result count); the instant-alert switch ("Pranešti iškart"): on, reload, still on, off; the place search tells a geocoder that does not answer (503) from "nothing found" |
| `test_keywords.py` | create a rule, live preview count, switch it off |
| `test_locations.py` | add an area by clicking the map, switch it off, bring it back; the address search tells a geocoder that does not answer (503) and the rate limit (429) from "Nieko nerasta" |
| `test_settings.py` | change the default radius and save; the digest card names the missing channel variables; the cards that act at once say so in one quiet line and the form does not |
| `test_map.py` | the canvas renders (live WebGL); its count equals the list's count for the same filters; the legend; a rejected property stays off the map; the camera write in `?at=`: a chip or a segment keeps the camera it was clicked at, and a write still waiting is dropped when he leaves; the list's filter parameters on a map address (`q`, `types`, `min_price`, `stage`, ...): the count equals the API's and the list's, the map's API request carries the same filter parameters as the list's, `types` and `show_hidden` are turned into the map's `type` and `hidden` (also when the router takes the link inside the app), several types in `types` stay a filter, `type` narrows only when it is `house` or `plot`; the bar's `Sąrašo filtrai: N` note and its "Valyti" (removes only the list-only filters, focus stays in the bar, at most one extra row at 390 px); the empty state's "Pašalinti filtrus"; a click on an already selected option reloads nothing and keeps the open card |
| `test_duplicates.py` | the unsure pair shows both ads; answer, then "Atšaukti" in the hold: nothing is sent (checked through the API); the merged group |
| `test_scans.py` | the needs-attention item with its steps; dismiss asks first; the header count follows; sources and history |
| `test_phone.py` | 390 px wide: list (also with the filter panel open), map and scans do not scroll sideways |
| `test_lan.py` | the LAN door through the real nginx gateway (`wt.sh up` starts a private one, reachable here as http://localhost): sharing off refuses everything; join with the right, wrong and old key; the cookie's flags; a new key signs devices out; Mac-only pages and API refused; path tricks, forged headers, the websocket and big bodies refused; marks go through, drawing an area does not; the join link is rate-limited; a 390 px phone joins and uses the list, an ad, the map, compare, triage and progress with no refused call and no Mac-only link; the /settings card: on, new key, off |
| `test_activity.py` | `/activity` (Veikla): the offline line, the attention item's buttons and the finished runs; no live browser, since the private app has none |
| `test_ad_page.py` | `/listings/<id>`: the reserved badge, land facts, days and price cuts, "Mano eiga" (stage and viewing date), compare and print, market context and similar ads, and the change log; a stage answered or undone after another ad opened stays with the ad it was for (held request), a slow load of an ad he left is dropped, a refused stage or favourite rolls back |
| `test_compare.py` | `/compare`: up to four ads side by side with the ids in the URL, and the selection toggle and tray shown on `/ui` |
| `test_export.py` | the CSV export downloads what the list shows (a filtered export is shorter); `/listings/<id>/print` is a paper page without the app's navigation; the export button is driven on `/ui`, since the list does not carry it yet |
| `test_list_round3.py` | `/listings` after round 3: the reserved badge and switch, land and stage filters, rejected properties, the "longest on the market" sort, the compare tray, the export and triage links, and the header (also at phone width) |
| `test_photos.py` | `/listings/<id>`: the photo arrows, counter, arrow keys, swipe and a thumbnail strip that keeps the selected thumbnail in view |
| `test_progress.py` | `/progress` ("Mano eiga"): the board of properties, the stage control on a card, viewing and reminder dates, and the strip of what is coming up |
| `test_server_fetch.py` | a page the server builds for a phone-marked request is not built with the Mac's data: the frontend's server hook passes the LAN gateway's mark on to the backend |
| `test_sites.py` | `/sites` ("Svetainės"): the owner's site list and the box to paste links into; the paste is answered in the browser, so `sites.yml` is not written |
| `test_triage.py` | `/triage` ("Peržiūra"): the unseen ads one at a time, a decision on each, "Atgal" to undo it; the keys decide, go back and browse too; a refused decision is not counted and its retry never resends what Back undid |
| `test_toasts.py` | the toasts: an undo toast waits while the pointer or focus is on it (the page clock is held still), Alt+Z reaches its action and Esc closes it, and at 390 px it stays clear of the pinned bottom bar (the design page, the list's compare tray, triage's keys) |
| `test_seen.py` | the list marks cards seen after a moment on screen; leaving inside the batch wait still sends the batch |

## Deliberately not covered

- **Real sites.** No portal is visited; photos and tiles are stubs. Spiders have their own tests.
- **A real mailbox or Telegram.** No channel is configured, nothing is sent: "Siųsti dabar" and
  "Sutvarkyta, nuskaityti" (which queues a scan) are never pressed.
- **A real geocoder.** Nominatim is never called (the address search is tested with routed 503, 429 and empty answers); the suite adds areas by
  clicking the map.
- **Sending a duplicate verdict.** It is a permanent decision with no undo in the API. Only the
  cancelled path is tested.
- The older pages (`/`, `/search`, `/finder`, `/searches`, `/preferences`, `/property`), editing
  a filter or rule, the home point picker, paging, map pin clicks and clusters, and keyboard use
  outside the two flows below. The keys are tested on `/triage` (`test_triage.py`: f, x, s, z,
  Backspace, n, o and the arrows) and in the photo lightbox (`test_photos.py`: the arrows and Escape).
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
