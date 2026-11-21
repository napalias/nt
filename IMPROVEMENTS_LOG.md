# IMPROVEMENTS_LOG

Autonomous run started 2026-11-20 (evening, Europe/Vilnius). Orchestrator: Claude Fable 5.2.
Sub-agents: Opus, Sonnet, Haiku, each in its own git worktree and branch.

Sections, in order: the review (Step 1), the task plan (Step 2), decisions and blockers that
need you, the execution log, CAPTCHA options, futuristic ideas, and the final summary.

---

## 1. Honest review of what is here now

### The short version

The engineering is better than the product. You have about 13,000 lines of careful Python, 843
backend tests, 395 scraper tests, a typed source registry, block detection, a judgment layer
with shadow mode, and a scan dashboard. And the database holds **30 listings from 2 sources**
(20 domoplius, 10 skelbiu), all houses, last scraped on 16 November. Six of the ten built
spiders have never written a row. There are 0 clusters, 0 evaluations, 0 saved searches and 0
feedback entries. The tool does not yet save you any time, because it has almost nothing in it
and almost none of the "my list" features exist. Most of the effort so far went into scraping
politely and judging with AI, very little into the thing you look at every day.

Second honest point: the app's scope does not match what you say you want. The registry scans
**houses for sale in Kretinga district only**, and `HOUSE_CRITERIA.md` says new builds only,
95 to 120 m². You now describe "homes and land plots". No source has a plot target. Until
plots are added to the registry, "land" is not in the app at all. This is logged as decision
D1 below, because it is your call, and it matters more than most of the 20 items.

### Architecture

- **Scrapers** (`scrapers/`, Scrapy 2.20): one spider per site, a shared `ListingSpider` base
  that walks paged index pages. Three fetch modes: plain HTTP, curl_cffi (Chrome TLS
  fingerprint) and Playwright. Config comes from one typed registry,
  `backend/apps/listings/sources.py`, which also drives the celery-beat schedule and the
  /scans page.
- **Item pipeline** (`scrapers/realestate_spiders/pipelines.py`): Scrub (remove contact data)
  → Jev screen (is it a house ad, is it a new build) → Validate → Normalize + content hash →
  Geocode (Nominatim, then a hardcoded city-centre table) → Django upsert on
  `(source, source_id)`.
- **Backend** (Django 5 + GeoDjango + Django Ninja): apps `listings` (Listing, ScrapeRun,
  block kinds, notifier, validity checker), `search` (radius search, saved searches, the
  multi-layer gov search), `classifier` (Claude evaluation against HOUSE_CRITERIA, AI dedup,
  description cleanup, the Jev judgment layer), plus `cadastre`, `permits`, `planning`,
  `developers`, `documents` for government data.
- **Queue**: Celery + Redis. One `scraper_worker` (concurrency 1) runs `scrapy crawl` as a
  subprocess per source with a timeout. Beat schedules each source once a day.
- **Frontend** (SvelteKit, Svelte 5, Tailwind, MapLibre): pages `/` (home), `/finder`
  (AI-evaluated matches), `/search` (map + radius search), `/searches`, `/preferences`,
  `/scans` (scan history and status), `/property/[id]`.

### Data flow

`beat → run_spider (celery, scraping queue) → scrapy crawl <spider> (subprocess) → pipelines
→ Listing upsert`. A `ScrapeRunRecorder` extension writes one `ScrapeRun` row per crawl.
Afterwards, daily tasks classify new listings with Claude, clean descriptions, cluster
duplicates with AI, check 100 listings for removal, and e-mail scan problems. The frontend
reads everything through `/api/*`.

### Data model (before this run)

- `Listing`: source, source_url, source_id, content_hash, title, three description fields,
  property_type, listing_type, price, price_per_sqm, currency, area_sqm, plot_area_ares, rooms,
  building details, address_raw, city, municipality, district, `location` (geography point),
  location_precision, cadastral_number, photo_urls, first_seen_at, last_seen_at, scraped_at,
  is_active, last_checked_at, last_check_result, raw_data. Unique on `(source, source_id)`.
- `ExcludedListing` (one per listing, "hide this ad"), `ScrapeRun` (one per crawl).
- `SavedSearch`: point + radius + price, rooms, type. No plot size, no keywords.
- `ListingEvaluation`, `UserFeedback`, `LearnedPreference`, `ListingCluster` (M2M to
  listings + a canonical listing), `JudgmentLog`.

So item 1's field list already exists on `Listing`. What is missing is everything around it:
no price history, no missed-scan counter, no geocode cache, no personal layer (seen,
favourite, note, disliked areas, home point), no keyword scoring.

### Bugs found

| # | Where | Bug | Status |
|---|---|---|---|
| B1 | `listings/tests/test_validity.py` | 4 tests on `main` fail. They use `alio`, which became a curl_cffi source, but mock only `requests.get`, so they try a real network call. | Fixed in this run (tests now use a plain-HTTP source). |
| B2 | `Listing.last_seen_at` | `auto_now=True`: any `save()` (admin edit, description cleanup, classification) moves "last seen on the portal". The validity checker already works around it with `.update()`. "Not seen for N runs" cannot be built on this field as it is. | Fixed in T1. |
| B3 | `NormalizePipeline._parse_number` | `"1.250.000"` and `"125,000.50"` become `None`, so the price is silently lost. `_parse_int("3 kamb.")` is `None`. | Fixed in T3. |
| B4 | `NormalizePipeline._extract_source_id` | When a spider gives no id and the URL has no `-123.html`, the id is an md5 of the URL. A portal that changes a slug creates a second row for the same ad. | Fixed in T3 (stable id rules, query and fragment stripped). |
| B5 | `GeocodePipeline` | When Nominatim is down, the item silently gets city-centre coordinates. The row is never geocoded again, because an unchanged ad skips the write. You then filter by distance on a wrong point. | Fixed in T4 (cache + retry of fallback rows). |
| B6 | `GeocodePipeline` | A blocking `requests.get` with a 5 s timeout inside the Twisted reactor, repeated for every query variant of every item, with no cache. Slow and impolite to your own Nominatim. | Fixed in T4. |
| B7 | `docker-compose.yml` | Every port (Postgres with `postgres/postgres`, Redis, backend, Nominatim, Mailpit) is published on all interfaces, so anyone on your Wi-Fi can reach the database. This breaks your own localhost-only rule. | Fixed in T0 (bound to 127.0.0.1). |
| B8 | `POST /api/check-validity` | Runs up to 50 polite fetches (3 s apart) inside one HTTP request: about 150 s, well past any proxy timeout. | Fixed in T7 (queued as a task). |
| B9 | `frontend /finder` | Hardcodes `lat=55.8835&lng=21.242&radius_m=50000` (CLAUDE.md forbids hardcoded radii) and silently shows at most 200 listings. | Replaced by the new feed in T2/U1. |
| B10 | `aruodas.py` | Docstring says Cloudflare (it is PerimeterX); the spider sets `ROBOTSTXT_OBEY: False`, rotates user agents and passes `--disable-blink-features=AutomationControlled`. That is evasion code for a source you decided not to run. | Cleaned up in T9. |
| B11 | `search/api.py::_developer_summary` | One extra query per developer (N+1). | Left: gov layer is out of scope for this run. |
| B12 | `scripts/stack.sh scrape` | Default spider list still includes `aruodas`, which is disabled and blocked. | Fixed in T0. |

### Fragile code and missing error handling

- **The schedule only runs while your Mac and Docker are up.** The stack had been down for 25
  hours when I started. Beat does not catch up missed scans. A daily scan that needs a laptop
  to be awake at 06:00 is not a daily scan. (Addressed partly in T7: a catch-up check on
  start. A real fix is a small always-on machine, see "next steps".)
- **Price changes overwrite the old price.** No history at all (item 3).
- **Listings only go inactive through the validity checker**, 100 a day, and it skips every
  browser, login and blocked source. A removed ad on such a source stays "active" for ever
  (item 4).
- **Dedup is AI-only and has never produced a cluster.** Candidate pairs need coordinates
  within 50 m, but most pins are street or city level, so true duplicates rarely become
  candidates. It also costs a Claude call per pair (item 2).
- **Retries are Scrapy defaults** (2 immediate retries, no backoff). A failed crawl is not
  retried until the next day (item 16).
- **`finder` swallows errors** (`catch { /* silently fail */ }`), so a failed "hide" looks
  like success.
- **Hard deletes of your own data**: `DELETE /searches/{id}` and `DELETE /preferences/{id}`
  really delete. New features in this run use soft delete (an `is_active` flag) instead.
- **`nightly_db_backup`** builds a shell string and keeps only 7 dumps. Fine for now.
- **No authentication on the API.** Acceptable for a localhost-only personal tool once B7 is
  fixed. Not acceptable if this is ever exposed.
- **Backend test suite takes over 6 minutes** for 843 tests. Slow feedback makes people skip
  tests.

### What is good (briefly, so you know what not to touch)

The source registry, block detection (`blocks.py`), the `ScrapeRun` record and the /scans
page are solid and are the right base for items 16 and 19. The contact-data scrub is real.
The spiders have proper unit tests with saved pages.

---

## 2. Task plan

### How the work is split

The 20 items overlap heavily in a few files (`Listing`, the write pipeline, the listing card).
Running 20 agents on 20 items would produce merge conflicts and three different listing APIs.
So the plan is:

1. **One schema task first (T1)** that adds every table and column all 20 items need, in one
   migration set. After T1 no other task touches `listings`, `personal`, `search` or
   `classifier` migrations.
2. **Backend tasks in parallel**, split by file ownership, not by item number.
3. **One UI foundation task (U0)**, then UI pages in parallel, each owning its own route.

Model rule used: Opus for architecture, dedup, anything that writes or deactivates data, and
scraper/session design. Sonnet for standard feature work and all UI (with the design skill).
Haiku for config, docs and small fixes. If a cheaper model's work fails review, the task is
redone with a stronger one, and the log says so.

**Design skill:** `impeccable` (your installed product-UI skill, "Operate" mode). Every UI
task loads it first. U0 writes `PRODUCT.md` and `DESIGN.md` so the parallel UI agents share
one direction. Your saved preferences are in the brief: one dominant primary action, quiet
secondary controls, consistent styling, sticky header, works on tablet and phone.

### Tasks

| Task | Items | What | Depends on | Main files | Model |
|---|---|---|---|---|---|
| T0 | — | Baseline: fix failing tests (B1), bind ports to localhost (B7), fix `stack.sh` (B12), worktree test helper `scripts/wt.sh`, this log | — | `docker-compose.yml`, `scripts/`, `test_validity.py` | Orchestrator (Fable) + Haiku |
| T1 | 1, 3, 4, 5, 6, 7, 10, 11, 12, 14, 16, 19 (schema only) | All new columns and tables in one go; new `apps/personal` app; fix `last_seen_at` (B2); admin + baker recipes | T0 | `apps/*/models.py`, `apps/*/migrations/`, `apps/personal/` | Opus |
| T2 | 2, 3, 4, 6, 7, 8, 9, 10, 11, 12 (API) | Unified listing feed `GET /api/listings` (one row per property with all source links, price drop, new/seen, favourite, note, hidden-by-disliked-area, home distance, saved-filter application) and the personal API: disliked locations, settings, marks, saved filters | T1 | `apps/personal/api.py`, `apps/personal/feed.py`, `apps/search/api.py` (saved filters) | Opus |
| T3 | 1, 3 | One normalisation module shared by all spiders (numbers, currency, plot size in ares from a/ha/m², property type, photos, address key), stable source ids (B3, B4), price history written on every price change, reactivation of returning ads | T1 | `apps/listings/normalize.py`, `scrapers/.../pipelines.py` (Normalize + DjangoWrite classes) | Opus |
| T4 | 5 | Geocode cache (positive and negative), retry of city-fallback rows (B5, B6), cached `/api/geocode` | T1 | `apps/geo/geocoder.py`, `pipelines.py` (GeocodePipeline class only) | Sonnet |
| T5 | 4 | Removed/sold detection: after a complete, healthy scan, ads of that source and type that were not seen get a missed-scan count; at N (default 3) they become inactive with a reason; never deleted; never counted on a blocked, failed, partial or page-capped scan | T1 | `apps/listings/lifecycle.py`, `scrapers/.../extensions.py`, `spiders/listings/base.py` | Opus |
| T6 | 2 | Cross-source dedup: fuzzy score on address, price, area, plot and photo perceptual hashes; clear matches cluster without AI, grey-band pairs go to the existing judge; manual split/merge respected | T1 | `apps/classifier/dedup.py`, `apps/classifier/fuzzy.py`, `apps/classifier/photo_hash.py` | Opus |
| T7 | 16 | Per-source isolation with run-level retries and exponential backoff, request timeouts and retry backoff in Scrapy, a health state per source (healthy, degraded, failing, blocked, paused), missed-schedule catch-up, health API; async validity check (B8) | T1 | `apps/listings/tasks.py`, `apps/listings/health.py`, `apps/listings/api.py`, `scrapers/.../settings.py` | Opus |
| T8 | 17, 20 (research) | For each blocked or fragile site: official API, RSS, sitemap, e-mail or saved-search alerts. Live checks limited to robots.txt, sitemaps and feeds. Also current CAPTCHA-solver prices and terms | — | `scrapers/recon/OFFICIAL_CHANNELS.md` | Sonnet |
| T9 | 18, 19, 20 | Persistent Playwright profile per source in a headed browser you can reach on localhost to log in or solve a CAPTCHA once; needs-attention queue with resume; notification; pluggable `CaptchaHandler` interface with only a "ask the human" handler (no paid solver) | T7 | `scrapers/.../browser_session.py`, `scrapers/.../captcha.py`, `apps/listings/attention.py`, `docker-compose.yml` | Opus |
| T10 | 15 | Daily digest of new matching ads by e-mail or Telegram, configured by env vars, never sends the same ad twice | T1 (uses saved filters from T2's model) | `apps/search/digest.py`, `config/celery.py`, `.env.example` | Sonnet |
| T11 | 14 | Keyword rules (Lithuanian word stems with weights), score stored on each listing, re-scored on ingest and when rules change, rules API | T1 | `apps/personal/scoring.py`, `apps/personal/keywords_api.py` | Sonnet |
| T12 | 17 (build) | Only if T8 finds a real feed or sitemap: a source that uses it instead of scraping | T8, T3 | `scrapers/.../spiders/listings/` | Opus |
| U0 | 6–15 (base) | Design foundation with the design skill: `PRODUCT.md`, `DESIGN.md`, tokens, app shell with sticky header and all nav links, shared primitives | — | `frontend/src/routes/+layout.svelte`, `frontend/src/lib/ui/` | Sonnet + impeccable |
| U1 | 2, 3, 4, 6, 8, 9, 10, 12, 14 (UI) | The main list `/listings`: cards with all source links, price-drop badge, inactive marker, "don't like this location" button, show-hidden toggle, distance-from-home filter, views All / New since last visit / Favourites, notes, keyword score, saved-filter picker | T2, U0 | `frontend/src/routes/listings/` | Sonnet + impeccable |
| U2 | 7, 9 | `/locations` (view, edit radius, undo disliked locations) and `/settings` (default radius, home point) | T2, U0 | `frontend/src/routes/locations/`, `routes/settings/` | Sonnet + impeccable |
| U3 | 11, 14 | `/filters` (saved filters: price, type, plot size, keywords) and keyword-rule editing | T2, T11, U0 | `frontend/src/routes/filters/`, `routes/keywords/` | Sonnet + impeccable |
| U4 | 13 | `/map`: ad pins, disliked areas shaded, home point | T2, U0 | `frontend/src/routes/map/`, `lib/map/` | Sonnet + impeccable |
| U5 | 16, 19 | Health dashboard and needs-attention queue on `/scans` | T7, T9, U0 | `frontend/src/routes/scans/` | Sonnet + impeccable |
| D1 | — | Docs: README, CLAUDE.md, `.env.example`, this log's final tables | all | docs | Haiku |

Waves: T0 → T1 → {T2, T3, T4, T5, T6, T7, T8, T10, T11, U0} → {T9, T12, U1, U2, U3, U4} → U5 →
D1. Each branch is reviewed, tested (`scripts/wt.sh`), then merged into `main` one at a time.

---

## 3. Decisions and blockers that need you

(Filled in as the run goes. Each entry says what I chose meanwhile, so nothing waits on you.)

- **D1. Scope: region and property types.** The registry scans Kretinga district houses only.
  You asked for "homes and land". Plot targets need verified start URLs for each site and
  spider changes for plot pages. *Meanwhile:* every new feature (schema, filters, plot size in
  ares/ha, dedup) handles plots, so adding plot targets later is registry work, not a rebuild.
  *You decide:* which regions, and whether plots are in.
- **D2. `HOUSE_CRITERIA.md` says new builds only, 95–120 m², 8–12 a.** The AI evaluator skips
  everything else. That contradicts "home or land plot to live on". *Meanwhile:* untouched;
  the new list does not depend on AI verdicts.
- **D3. Two portals you scrape forbid it in their terms.** T8 read them: Domoplius ("Draudžiama
  naudoti automatizuotas sistemas (robotus, programas) Svetainės turinio rinkimui") and
  Skelbiu (clause 8.2.3). Domoplius is your best-working source, and its robots.txt and
  sitemap invite crawlers, so the two contradict each other. For a private, single-user tool
  at a few dozen requests a day the practical risk is small, but it is your risk, not mine.
  *Meanwhile:* both spiders stay as they were, at the same polite rate; nothing new was
  pointed at them. *You decide:* keep, pause, or e-mail them for permission (drafts are a
  five-minute job, ask me).
- **D4. The cleanest way to get aruodas ads is its own saved-search e-mail alert.** No API,
  no feed, robots.txt forbids everything. T8 could not verify the alert (aruodas pages are
  off-limits to us), only that Skelbiu has one ("Gauti naujus skelbimus: El. paštu"). *You
  do:* create a saved search for Kretinga on aruodas and skelbiu with e-mail alerts, and
  forward me one sample e-mail of each. A parser can then be built from real text. I did not
  guess at a format.
- **D5. RaskNT sells an API that includes aruodas: EUR 484 a month.** Out of proportion for a
  personal search. Not built, not recommended.
- **D6. capital.lt names Claude in its robots.txt.** It disallows `ClaudeBot` and
  `anthropic-ai` by name and allows everyone else. The plot-recon agent (T14) fetched 3 pages
  there with a generic user agent, which the file's `*` rule allows, so no rule was broken
  on paper. But a site that singles out Anthropic's crawlers has said what it thinks about
  AI agents reading it, and I would rather respect that than lean on the wording.
  *Meanwhile:* no agent of mine fetches capital.lt again. Your own Scrapy spider for capital
  is a different thing (it is your tool, not an AI crawler) and is unchanged. *You decide:*
  whether to keep the capital source at all.
- **D1, update.** Plot targets now exist on the T14 branch for six sources (not merged,
  partly tested). Once merged, land is switched on with one line in `.env`:
  `SCAN_PROPERTY_TYPES=house,plot`. Two things T14 found on the way: pamario-nt lists no
  Kretinga plots today, and the existing house spiders still store ads carrying a "sold"
  badge as if they were for sale (only the new plot branch skips them).
- **D1, update 2 (21 Nov).** T14 is merged and tested. Plots are off until you add
  `SCAN_PROPERTY_TYPES=house,plot` to `.env`.
- **D7. The 30 ads in your database today are leftovers, and none is from the Kretinga
  area.** I rehearsed the migrations on a copy of your real data and looked at the rows:
  20 domoplius houses from all over Lithuania (Kėdainiai, Vilnius, Kaunas, Druskininkai,
  Utena) and 10 skelbiu rows that are not real estate at all (car ads and building services,
  with the category path where the address should be, and no price). They come from early
  test runs. So the honest count of useful ads you own right now is zero.
  I deleted nothing and changed nothing in those rows. Left alone they do two things: they
  show up in the new list as if they were current, and they jam removed-ad detection for
  domoplius and skelbiu (every scan sees "most of the known ads are missing", takes itself
  for broken, and switches nothing off). *You decide:* switch them off with one command
  (they stay in the database and under "Neaktualūs"; a later sighting switches an ad back on):
  `docker compose exec backend python manage.py retire_listings --source domoplius --not-seen-since 2026-11-21 --dry-run`
  then the same without `--dry-run`, and again with `--source skelbiu`. Until you do, the
  app tells you about the jam in the needs-attention list instead of staying silent (T16).
- **D8. Every ordinary spider introduces itself as Chrome 124 on Windows.** That is the
  project-wide `USER_AGENT` in `scrapers/realestate_spiders/settings.py`, from before this
  run. It is a disguise, a mild one, and it is why some sites answer at all. The new pieces
  from this run do not disguise themselves: the photo fetcher says `NTBot/1.0`, the session
  browser sends its own real user agent, and the evasion flags in the aruodas spider are
  gone. I left the old setting alone because changing it can break working scans while you
  are away. *You decide:* keep it, or switch to an honest name and see which sites still
  answer. For a personal tool at one request every three seconds I would try the honest name.
- **D9. Docker's disk is almost full.** 47 GB, of which your databases use under 1 GB; the
  rest is images (25 GB) and build cache from all your projects. It hit 100% during this run
  and Postgres stopped accepting writes for a few minutes. I freed about 5 GB (dependency
  caches of merged worktrees and unused build cache; no data). *You do:* raise the disk limit
  in Docker Desktop (Settings, Resources) or run `docker system prune` yourself after
  checking what it lists. A full disk under a database is the fastest way to lose data here.

---

## 4. Execution log

| When | Task | Agent / model | Result |
|---|---|---|---|
| 20 Nov 23:20 | T0 baseline | Orchestrator (Fable 5.2) | DB backed up to `backups/realestate-pre-improvements-20261120-2324.dump`. Backend baseline: 4 failed, 839 passed (B1). Scrapers: 395 passed. 17 old agent worktrees were all merged and clean: removed. |
| 20 Nov 23:50 | T0 fixes | Orchestrator | B1, B7, B12 fixed. Found a local Postgres already holding 127.0.0.1:5432, so the container's host port is now 5433. `scripts/wt.sh` added: per-worktree tests, a private app copy and screenshots. |
| 21 Nov 00:00 | (event) | — | Laptop went onto battery. You raised the cap to 20 agents, then asked for about 20% CPU. `scripts/wt.sh` now lets one checkout run containers at a time, each with a hard `--cpus` limit (about 1.3 to 1.7 of 12 cores in Docker). Tests queue instead of running side by side: slower, cool, quiet. |
| 21 Nov 00:05 | T1 schema | Orchestrator (Fable 5.2), not Opus as planned | Done by me to unblock nine tasks sooner on battery. One migration set in five apps, new `apps/personal`. 859 fast tests pass. Bug B2 fixed. |
| 21 Nov 00:15 | T8 research | Sonnet | Merged. `scrapers/recon/OFFICIAL_CHANNELS.md`, `CAPTCHA_OPTIONS.md`. Live checks: robots.txt, sitemaps and feeds only, 8 or fewer requests per host. See D3 to D5. No real feed worth a new spider, so T12 is dropped (reason in the final summary). |
| 21 Nov 00:15 | U0 design foundation | Sonnet + impeccable | Merged. `PRODUCT.md`, `DESIGN.md`, tokens, sticky app shell, 20 UI primitives, `/ui` kitchen sink. `pnpm check` and `build` pass (agent's run). Not verified by the agent: dialogs, toasts and menus were never clicked, two late layout tweaks were not re-screenshotted. |
| 21 Nov 10:20 | (event) | — | You said to continue without the CPU and one-agent limits, up to 15 agents. Laptop on mains. Docker restarted (`docker desktop restart`), CPU caps removed from `scripts/wt.sh`. Seven paused agents resumed. |
| 21 Nov 10:30 | Merge T3 normalise | Orchestrator | Merged. One import conflict resolved, one lost test import restored. Scrapers 421, backend 1,385 pass. |
| 21 Nov 10:35 | Merge T11 keywords | Orchestrator | Merged. One T3 test assumed the store's rows keep a hand-set score; with T11's scoring signal the score is recomputed, so the test now asserts that. 1,513 pass. |
| 21 Nov 10:38 | Merge T7 reliability | Orchestrator | Merged, one import conflict. Backend 1,598, scrapers 452 pass. |
| 21 Nov 10:41 | Merge T10 digest | Orchestrator | Merged. Three conflicts: the old 30-minute notifier and its tests are gone (the digest replaces it), both sides' beat entries kept. 1,684 pass. |
| 21 Nov 10:45 | Merge T5 removed ads | Orchestrator | Merged. Checked against T7 (a retry carries registry arguments, so its scan still counts) and against T3 with a new test that plays whole crawls through the store and the removal step together: an ad missing from 3 complete scans goes inactive, a sighting brings it back with its favourite and note intact. 1,749 pass, scrapers 489. |
| 21 Nov 10:48 | Merge T6 dedup | Orchestrator | Merged after reading the merge rules. One deletion path audited: an emptied duplicate-group row is removed after its ads move to the surviving group; every decision stays in `DedupPair`. 1,879 pass. |
| 21 Nov 10:50 | Merge T14 plots | Orchestrator | Merged. T7's isolation tests built a fake plot target that now exists for real: fixture simplified. Backend 1,923, scrapers 520 pass. Plots stay off until `SCAN_PROPERTY_TYPES=house,plot`. |
| 21 Nov 10:52 | API types | Orchestrator | `schema.d.ts` regenerated from the merged backend. |
| 21 Nov 10:53 | Merge U1, U2, U4 | Orchestrator | Listings page, locations + settings, map. Each agent ran type check, build and screenshots first (U2 and U4 also clicked through). `pnpm check` 0 errors and `pnpm build` pass on `main`. |
| 21 Nov 10:55 | Merge U3 | Orchestrator | Filters and keywords, after the agent switched to generated types and drove create, edit, switch-off and re-score against the real API. |
| 21 Nov 10:56 | Acceptance click-through | Orchestrator | Private copy of `main`, 12 ads seeded through the real store. Seen working in a headless browser: the same house on two portals merged on its own (score 1.0), favourite, note, "Nepatinka ši vieta" with undo, keyword search in the URL, hidden and inactive views, plot filter, price-drop badge and sort, detail page with both portals and price history, map with pins and the shaded area, locations, settings, filters, keywords. |
| 21 Nov 10:57 | (incident) | — | **Docker's disk filled up** (47 GB, 100%): Postgres answered "No space left on device". Your databases are tiny (22 MB); the space is Docker images (25 GB) and build cache (14 GB) from all your projects. I removed four dependency caches of merged worktrees and unused build cache: 5 GB free again. Your real database answered throughout (30 ads). See "What you must do next". |
| 21 Nov 11:00 | U5 health page, U6 duplicates page | Sonnet + impeccable (running) | Started: `/scans` health dashboard and attention list; `/duplicates` review of unsure pairs, undo of a wrong merge, digest card on settings. |
| 21 Nov 11:05 | Cleanup | Orchestrator | The judge's e-mail redaction had the same slow pattern shape as the scrub fixed in T13: made linear, with tests. |
| 21 Nov 11:00 | Merge T9 sessions | Orchestrator | Merged. Backend 1,960, scrapers 583 pass. Checked by hand: no solver service anywhere in the code, the session viewer is published on 127.0.0.1 only, the evasion flags are gone from the aruodas spider. |
| 21 Nov 11:02 | Migration rehearsal | Orchestrator | Copied your real database to a scratch copy and ran everything on the copy: 7 migrations apply, the backfill fills 30 address keys and 20 first price rows and changes nothing on a second run, 30 ads before and after. This is where I saw what the 30 ads are (decision D7). |
| 21 Nov 11:07 | Merge T15 texts | Orchestrator | Sonnet. Scan-problem advice, the scan-problem e-mail and the last-error line are Lithuanian now; the scans API returns attempt, retried run and property type. 1,965 pass. |
| 21 Nov 11:09 | Merge U5, U6 | Orchestrator | `/scans` health page with one needs-attention list (resolve and dismiss click-tested by the agent against the real API) and `/duplicates` (27 of 27 click checks by the agent). Type check and build pass on `main`. |
| 21 Nov 11:10 | First real scan | Orchestrator | One polite scan of realu.lt houses into the private test database: 117 requests in 7 min 15 s (one every 3.7 s), robots.txt read and obeyed, all answers 200, 110 ads found, the walk ended naturally. **All 110 were dropped**: Nominatim was not running and the town fallback did not understand "Kretingos m." (genitive). The run was correctly marked empty and removal detection correctly refused it. |
| 21 Nov 11:13 | Fix: geocode fallback | Orchestrator | An address that names its municipality ("… Kretingos r. sav.") now gets that municipality's centre as an approximate pin when the geocoder cannot answer, instead of being dropped; a street named after a town does not count. Tests added. |
| 21 Nov 11:16 | Second real scan | Orchestrator | One page of realu.lt, 34 requests: 31 real ads saved, 0 dropped, prices, areas, rooms, years, address keys and keyword scores filled, photos linked. Removal detection refused the capped walk, as designed. The list, sort by score and keyword matches were then seen on screen with these real ads. |
| 21 Nov 11:14 | Fix: tests wrote to the database | Orchestrator | The health page showed two fake needs-attention items: scraper tests with the default CAPTCHA handler had opened them in the database they were pointed at. In your setup that is the real database, and with a channel configured it could have sent you a message. The tests now use the no-op handler. |
| 21 Nov 11:20 | UI consistency | Orchestrator | "Nepatinka ši vieta" is refused for a city-level pin on the list, the ad page and the map alike; the list shows the address when a source gives no city; no "0 m from home" for an approximate pin. |

---

## 5. CAPTCHA handling: your options (item 20)

The code gets one pluggable interface (`CaptchaHandler`) and one handler: **ask you**. No paid
solver is wired in. Full research with sources and dates: `scrapers/recon/CAPTCHA_OPTIONS.md`.
The short version:

**Which of your sites show a challenge at all:** aruodas (PerimeterX, a hard wall), alio
(Cloudflare "Just a moment" for a plain client; the curl_cffi spider gets through today),
skelbiu (Cloudflare on some paths). Nothing on the other nine. No reCAPTCHA, hCaptcha or
DataDome anywhere.

| Option | Cost at your volume (about 30 pages a day) | Works on aruodas? | Terms and legal risk |
|---|---|---|---|
| **You solve it in the browser** (built) | Free; 30 seconds of your time when it happens | Only while that browser stays open: the PerimeterX session cookie lives about 5.5 minutes, a Cloudflare one about 30 | Lowest. You are a person using a browser. The site's robots.txt and terms still say no to automated collection afterwards |
| CapSolver, Cloudflare challenge | about $1 a month ($1.20 per 1,000) | No (PerimeterX not offered) | Their terms make you solely responsible. On skelbiu it adds circumvention to a terms breach. On alio: read alio's terms first |
| CapMonster Cloud, Cloudflare | about $1 a month ($1.30 per 1,000) | No | Terms not read: unverified |
| 2Captcha, Turnstile | about EUR 1.30 a month | No | Terms page was a 404: unverified |
| Anti-Captcha, Turnstile | about $2 a month | No | API agreement not read: unverified |
| Niche PerimeterX vendors (EzCaptcha and similar) | about $2 to $4 a month, plus a Lithuanian residential proxy | They claim so; untested, and the cookie must be replayed from the same IP and user agent | Highest. Deliberate circumvention of a site that says no in robots.txt and blocks bots. This is the pattern that loses database-right and unfair-competition cases |
| Paid unblockers (Bright Data and others) | under $10 a month | Very likely | Same act, someone else's IP. See `scrapers/recon/ACCESS_OPTIONS.md` |

**My honest recommendation:** keep the human handler only. Money is not the issue (every
option costs less than a coffee a month). The issue is that the one wall that matters,
aruodas, is on a site that has said no twice, and a solver there buys you evidence of
circumvention rather than reliable coverage. If you want aruodas ads, the e-mail alert (D4)
is the clean route. If a Cloudflare challenge ever blocks alio for good, a $1 solver is a
reasonable thing to add then, after you have read alio's terms. Not legal advice.

---

## 6. Futuristic ideas (proposed, not built)

Ratings are 1 to 5. Value is for you, one buyer looking for a home or a plot. Effort is build
plus upkeep (5 is a lot). Realistic is how sure I am it would work as described.

| # | Idea | Value | Effort | Realistic | Honest note |
|---|---|---|---|---|---|
| 1 | **Plot dossier in one click.** For any ad with a cadastral number or a precise pin: land purpose, protection zones, flood risk, planned roads, permits on neighbouring plots, all from the government layers the app already imports (`cadastre`, `permits`, `planning`). | 5 | 3 | 4 | The best idea on this list, and half built: the gov apps exist and are barely used. Weak point: most ads have no cadastral number, so it needs a "pick the plot on the map" step. |
| 2 | **Fair-price estimate.** Compare an ad with similar ones (area, plot, year, distance) and with Registrų centras sold-price statistics; show "about 12% above similar". | 4 | 3 | 3 | With 30 ads a comparison is noise. Needs a few hundred ads per district first, so it follows wider coverage (D1). Asking prices are not sold prices: say so in the UI. |
| 3 | **AI reads the ad and the photos.** Flags: "needs a new roof", "plot is agricultural, not for a house", "photos are renders", "price is for a share, not the whole house". | 4 | 2 | 4 | Cheap to add: the classifier and the Jev layer are already there. Photo reading must stay transient (no storing images). Good at spotting issues, poor at spotting "great deals". |
| 4 | **Learn my taste.** Rank new ads from your favourites, hides and notes. | 3 | 2 | 3 | Needs about 50 to 100 marks before it beats keyword rules. Start by suggesting keyword rules from your favourites, which is transparent, not a black box. |
| 5 | **Surroundings score.** Forest, water, sea distance, road and rail noise, shops, school, travel time to Klaipėda, from OpenStreetMap, which you already host for geocoding. | 5 | 3 | 4 | High value for a plot buyer and no new data source. Only as good as the pin: city-level pins must be shown as "unknown", not scored. |
| 6 | **Ask in plain language.** "Anything new near the sea under €50k?" turned into the same filters the list uses. | 3 | 2 | 4 | Easy once saved filters exist (they do after this run). Nice, but a good filter bar does the same in two clicks. Build it last. |
| 7 | **Time on market and seller behaviour.** How long each ad has been listed, how often it was re-posted, price cuts over time; "this seller has dropped twice in 60 days". | 4 | 1 | 5 | Nearly free after this run: price history and first-seen dates are now recorded. A real negotiating tool. |
| 8 | **Morning brief by Telegram with one-tap actions.** "3 new, 1 price drop" with buttons: favourite, hide area, open. | 4 | 2 | 4 | The digest from this run is the first half. Buttons need a small bot that talks back to the app, which must stay on your machine (no public webhook: long polling). |
| 9 | **Alert e-mails as a source.** The app reads the saved-search alerts that aruodas and skelbiu send you and files the ads. | 5 | 2 | 3 | The only clean way to get aruodas. Blocked on you: I need one real alert e-mail of each (D4). Format changes will break it now and then. |
| 10 | **Always-on mini server.** Move the stack from the laptop to a small box at home (an old Mac mini or a €100 mini PC). | 5 | 2 | 5 | Not futuristic, just necessary: a daily scan cannot depend on a laptop being awake. Without it, every "new ads" feature is late by however long the lid was closed. |

If I had to pick three for you: 10, 1 and 9, in that order.

---

## 7. Where the run stopped (21 Nov, 00:55) and how to resume

**The run is not finished.** It was paused on purpose, at a safe point, for three reasons that
arrived together: you asked for one agent at a time, the battery fell below your 40% line
(no new agents), and Docker's engine stopped answering (Docker Desktop is open, `docker info`
hangs), so no test can run. Nothing was lost: every agent's work is in a commit on its own
branch, `main` is at its last fully tested commit, and your real database was never touched
(no migration has been applied to it; the backup from the start is in `backups/`).

**Final stop, 01:25.** After the first pause you allowed one agent to work, so the four
screens were written one after another with Docker still down (rows U1 to U4 below: written,
never run). You then asked for a full stop. At that moment every branch and `main` had no
uncommitted change. Nothing is running. The table below is the state to resume from.

### State of every task

| Task | Items | State | Branch (`worktree-agent-…`) | What is left |
|---|---|---|---|---|
| T0 baseline, T1 schema | — | **Merged, tested** | — | — |
| T8 channels research | 17, 20 | **Merged** | — | Your decisions D3 to D5 |
| U0 design foundation | 6–15 base | **Merged**, type-check and build pass | — | Dialogs, toasts and menus were never clicked |
| T13 scrub speed | — | **Merged, tested** (suite: 6 min 19 s → 8 s) | — | — |
| T2a query helpers | 2, 8, 9, 11 | **Merged, tested** | — | — |
| T4 geocode cache | 5 | **Merged, tested** | — | Never run against the real Nominatim |
| T2b feed and personal API | 2, 3, 4, 6–12 (API) | **Merged, tested** (1,161 tests) | — | Only test data, never real data |
| T3 normalise + price history | 1, 3 | Finished by the agent, **not merged** | `a71f12ee2af9c8b11` | My merge had one import conflict (resolved) and the backend suite passed (1,385), but the scraper suite showed 4 errors I could not read before Docker stopped. I aborted the merge. Redo it and fix those 4 |
| T11 keyword scoring | 14 | Finished by the agent, **not merged** | `aa0d1804394fa83c0` | Merge, test. Its seed adds 20 rules to every test database: watch for tests that assume none |
| T7 scan reliability | 16 | Finished by the agent, **not merged** | `ab56c0430381884d2` | Merge, test. Second commit is named "WIP" but is complete |
| T10 daily digest | 15 | Finished by the agent, **not merged** | `a6172d2b6623ae83e` | One confirming test run (the agent restored files after a mutation check and did not re-run), then merge |
| T5 removed-ad detection | 4 | Code finished and tested by the agent (116 focused backend tests, 432 scraper tests), **not merged** | `a83a3aa830c76fa74` | Lint, format and the migration check never ran (Docker went down). Run them, then the full suite, review, merge |
| T6 cross-source dedup | 2 | **Half done** | `a45b2fabe5b9f8a24` | Scoring module tested (77 tests). The matcher, photo hashing, tasks and API are written but have never been run |
| T14 land-plot targets | (D1) | **Mostly written, partly tested** (the agent reported after the stop) | `ac7de6897f7cd7f22` | Plot targets and spider branches exist for domoplius, realu, capital, meguvosbustas, pamario-nt and alginosnt, from polite live recon (3 to 5 requests per site, no 403s). One scraper run passed (261 tests, including the new plot tests). Never run: the backend registry and ingest tests, the full scraper suite, ruff. Not written: the `SITES.md` section. Note: it changed `Source.target(None)` to return the house target when a source has several |
| U2 locations + settings | 7, 9 | **Written, never run** (finished after the pause, with Docker down) | `aae966c11631b1a61` | Type check, build, screenshots, then fixes. The agent is least sure of the MapLibre typings in its map component. No click was ever tested |
| U3 filters + keywords | 11, 14 | **Written, never run** (finished after the pause, with Docker down) | `a2f309d8bd63e57cd` | Type check, build, screenshots, then fixes. The keywords page was written against T11's reported API shapes with hand-written types: swap them for generated ones after T11 merges. It also adds a `TagInput` primitive and touches `lib/ui/index.ts`, `/ui`, `DESIGN.md` and `Icon.svelte`, so expect a small merge conflict |
| U1 main list page | 2–4, 6, 8–10, 12, 14 | **Written, never run** (9 commits, 13 files; done after the pause, when you allowed one agent to work, with Docker down) | `worktree-u1-listings` (not an `agent-…` name) | Type check, build, screenshots, then fixes. The agent listed 6 places where it expects type errors. No click was ever tested |
| U4 map page | 13 | **Written, never run** (finished after the pause, with Docker down) | `worktree-u4-map` (not an `agent-…` name) | Type check, build, screenshots, then fixes. The riskiest of the four pages: the agent could not even read the MapLibre typings (no `node_modules` on disk), so it assumed several type names and method signatures. Expect errors in `AdMap.svelte` first |
| T9 browser sessions, attention queue, CAPTCHA interface | 18, 19, 20 | **Not built** (design settled, nothing written) | `a9732546930e73d75` | Everything. Needs T7 and T10 merged first |
| U5 health dashboard + attention queue page | 16, 19 | **Never started** | — | Needs T7 and T9 |
| D1 docs (README, CLAUDE.md, `.env.example`) | — | **Never started** | — | — |

### Against your 20 items, honestly

- **Done and on `main`:** 5 (geocode cache), 17 (research), and the write-up half of 20.
- **API done on `main`, no screen yet:** 6, 7, 8, 9, 10, 11, 12, 13 and the read side of 2, 3, 4.
  You cannot use any of them yet: there is no page.
- **Built and tested on a branch, not merged:** 1, 3 (T3), 4 (T5), 14 (T11), 15 (T10),
  16 (T7).
- **Half built:** 2 (T6).
- **Not built:** 18, 19, the code half of 20, and every screen.

So today the app looks exactly as it did this morning, plus a new header and placeholder
pages. The foundations are in; the visible product is not.

### To resume

1. Plug the laptop in.
2. Make Docker answer: `docker info` must print a version. If it hangs, restart Docker
   Desktop. Then `docker compose up -d postgres redis` in the repo.
3. Tell me to continue (`c`). I will, one at a time: merge T3 (fix the 4 scraper errors),
   T11, T7, T10, T5; regenerate the API types; then resume the paused agents one by one
   (each keeps its notes and branch): T6, T14, U1, U2, U3, U4, T9, then U5 and the docs.
4. Only after all of that: back up, run `migrate` on the real database, run
   `backfill_listing_fields`, and rebuild nothing (no new dependencies were added).

Two things to check while merging, because the branches were written apart:

- **T5 against T7.** Removed-ad detection (T5) ignores a scan whose spider arguments differ
  from the registry's. T7 rewrote how `run_spider` starts a crawl. If T7's runs carry any
  extra argument, every scheduled scan is refused with reason `args_differ_from_registry`
  and nothing ever goes inactive. Needs one test that runs both together.
- **T5 against T3.** T5 only counts misses. Resetting the count and reactivating an ad that
  comes back is in T3's store. Both must be merged for item 4 to be right.

T5 also says honestly which sources will never get removal detection as built: aruodas, any
source whose result pages exceed its `max_pages` cap (skelbiu and alio are the likely ones),
and pamario-nt while it lists exactly one house. Nobody has checked the live page counts.

### Model and agent per task (so far)

| Task | Model | Notes |
|---|---|---|
| T0, T1, the frontend client module, all merges and reviews | Orchestrator (Fable 5.2) | T1 was planned for Opus; I did it myself to save battery time |
| T2a, T2b, T3, T5, T6, T7, T9, T14 | Opus | T9 wrote nothing before the pause |
| T4, T8, T10, T11, T13, U0, U1, U2, U3, U4 | Sonnet (UI tasks with the `impeccable` design skill) | U1 and U4 wrote nothing before the pause |
| Haiku | — | Not used. The mechanical jobs I had planned for it (config, the client module, the log) were small enough that I did them inline |

No task was redone with a stronger model: nothing reviewed so far failed review.

### My honest opinion of the biggest weakness right now

Unchanged from the first page of this log, and tonight proved it twice. **The app runs on a
laptop.** It scans only when the lid is open, and tonight the whole build stalled on a
battery and a container engine. Second: **there is still almost no data** (30 ads, 2 sources)
and no land at all. A beautiful list of 30 houses saves you no time. Finish the list page,
then put the stack on a small always-on box and switch plots on, before anything clever.
