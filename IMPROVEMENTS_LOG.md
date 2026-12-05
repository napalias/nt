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
  partly tested; *merged later, e03c35d, and land is scanned by default now*). Once merged,
  land is switched on with one line in `.env`:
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
- **D10. Three places in the older code still delete, against your "never delete" rule.** I
  searched every deletion in the code. This run's code deletes only derived rows (an emptied
  duplicate-group row after its ads move to the surviving group; every decision stays in the
  pair table) and lock files. Three older paths remain, untouched because they are outside the
  20 items and changing them changes old screens:
  (1) the nightly backup keeps the newest 7 dumps and removes older ones
  (`apps/listings/tasks.py`); (2) "un-exclude" on the old search page hard-deletes the
  exclusion with its reason (`DELETE /api/exclude/{id}`); (3) giving feedback on an ad deletes
  that ad's stored AI evaluations so it is judged again (`classifier/services.py`).
  *You decide:* I would keep all backups (they are 170 KB each), and turn (2) and (3) into
  "switched off" and "superseded" rows. Each is a small migration plus a few lines.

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
| 21 Nov 11:22 | Merge T16 | Orchestrator | Opus. A tripped mass-miss guard now opens one needs-attention item with the numbers and the exact `retire_listings` command, and closes by itself after a normal scan without queueing another. The guard itself is unchanged. 2,014 backend tests pass. Seen on `/scans` with a seeded item. |
| 21 Nov 11:24 | Two safety nets | Orchestrator | A global test guard so no test can message Telegram (the container's `.env` may hold a real token); attention items and session state are refused for any source that is not in the registry. After this the scraper suite leaves the database untouched. |
| 21 Nov 11:25 | Real database | Orchestrator | Backup `backups/realestate-pre-migrate-20261121-1121.dump`, then 8 migrations, the backfill (30 address keys, 20 first price rows) and a re-score. 30 ads before and after, all still active. `retire_listings --dry-run` on the scratch copy listed exactly the 20 domoplius and 10 skelbiu leftovers; I did not run it for real (D7). |
| 21 Nov 11:28 | Geometry cleanup | Haiku, finished by orchestrator | Haiku stopped because my brief said both "swap the circle formula" and "change no behaviour". Right call. Done by hand in two commits: the locations map now draws the same accurate circle as the main map, then the three helpers moved into `lib/geo.ts`. |
| 21 Nov 11:35 | Merge D1 docs | Orchestrator | Sonnet. README, CLAUDE.md (every existing rule kept) and `.env.example` describe the app as it is. The docs agent found that the scan-problem e-mail broke when `NOTIFY_EMAIL` held more than one address: fixed with a test. 2,017 backend tests pass. |
| 21 Nov 11:38 | Cleanup | Orchestrator | Every worktree and branch of this run removed after its merge; 19 throwaway test databases and the dependency caches of removed worktrees dropped; my private copy of the app stopped. Left: `postgres` and `realestate` databases, three backups, four older unmerged branches from 16 Nov. |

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

## 7. Final summary (21 Nov, 11:40)

**All 20 items are built and merged into `main`.** 165 commits since the run started, about
38,000 lines added. On `main` now: 2,017 backend tests and 585 scraper tests pass, lint is
clean, the frontend type check reports 0 errors and builds. Your real database is migrated
(backup first, 30 ads before and after, nothing switched off, nothing deleted).

**What that does not mean.** Almost everything was proven with tests, saved pages and seeded
data in a private copy of the app. In real operation I ran exactly one source (realu.lt
houses, twice, politely). Nothing has yet run on a schedule with the new code. Expect a week
of small breakages once it does; the new `/scans` page is where you will see them.

### Your 20 items, honestly

| # | Item | State | What is not proven |
|---|---|---|---|
| 1 | One schema | Done. One normalisation module and one write path for every source | Seen on 31 real realu ads only |
| 2 | Cross-source dedup | Done. Address, distance, price, area and photo hashes; one card with several source links; `/duplicates` to decide unsure pairs and undo a wrong merge | Merged one seeded pair on its own. Never met a real pair (only one source was scanned). Photo hashing has never fetched a real photo. Without `ANTHROPIC_API_KEY` unsure pairs wait for you |
| 3 | Price history, "price dropped" | Done. History table on the ad page, badge, sort by biggest drop | Seen with a seeded drop. Real drops need days of scans |
| 4 | Removed or sold ads | Done. Inactive after 3 complete scans without the ad, never deleted, back on if sighted again | Proven by playing whole crawls in tests. Never on a real schedule. Jammed by the old rows until you act on D7 (the app now tells you). A source whose result list is longer than its page cap never counts misses (skelbiu and alio are the likely ones; nobody has checked) |
| 5 | Geocode + cache | Done. Cache with a retry of failed rows, off the event loop | Nominatim was never started in this run (it needs about 8 GB), so the live geocoder path ran only in tests. The fallback path ran for real |
| 6 | "Nepatinka ši vieta" | Done, with undo. Refused for an ad whose place is only known to town level | Click-tested by me |
| 7 | Radius settings, locations page | Done: default radius, per-location radius, view, edit, switch off, bring back | Address search against a live geocoder not tested |
| 8 | Hide in disliked radius, "show hidden" | Done | Click-tested |
| 9 | Distance from home | Done: home point in settings, filter in the list and in saved filters | Seen with a seeded home point |
| 10 | Seen / unseen, new since last visit | Done | Seen working: ads lost their "Naujas" badge after being on screen |
| 11 | Saved filters | Done: price, type, plot size, keywords, distance | Create, edit, switch off driven against the real API. "Open the list from a filter" was never clicked |
| 12 | Favourites and notes | Done | Click-tested |
| 13 | Map | Done: pins by status, clusters, shaded disliked areas, home point | Seen. Tablet width not looked at |
| 14 | Keyword scoring | Done: 20 starter rules with Lithuanian word stems, editable, sort by score | Seen on real ads |
| 15 | Daily digest | Built: e-mail or Telegram from `.env`, status card with preview on the settings page | **Never delivered to a real inbox or chat.** No channel was configured in any test |
| 16 | Isolation, retries, back-off, timeouts, health page | Done | Retries and catch-up were tested with a mocked crawl. The retry ladder has never run on a live worker |
| 17 | Official channels | Researched: no feed or API worth using. Saved-search e-mail alerts are the lawful route for aruodas and skelbiu (D4) | Needs two sample e-mails from you |
| 18 | Persistent browser profile | Built: one profile per source, a browser you open on localhost to log in or pass a check once | **No human has used it.** Only aruodas is wired to it, and aruodas stays off (robots.txt) |
| 19 | Needs-attention queue | Done: list on `/scans`, count in the header, "fixed, scan again" and "dismiss" | Clicked through. The notification has never reached a real inbox |
| 20 | CAPTCHA handler interface | Done. Two handlers ship: ask the human, or do nothing. No solver service, no solver dependency. Options, prices and terms risk in section 5 | — |

### What the reviews and the real runs caught

Agents' reports were honest, but each saw only its own corner. These surfaced when the parts
met, or when real data went through:

- **Your 30 existing ads are leftovers** (D7). Found by rehearsing the migration on a copy.
- **The first real scan saved nothing**: 110 ads found, 110 dropped, because the geocoder was
  off and the town fallback did not understand "Kretingos m.". Fixed, second scan saved 31 of 31.
- **Scraper tests wrote fake needs-attention items into the database they were pointed at**,
  and with a channel configured could have messaged you. Fixed three ways: the tests, a rule
  that only registry sources can have items, and a global "tests never use Telegram" guard.
- **Removed-ad detection would have jammed silently** on the leftover rows. It now opens a
  needs-attention item with the exact command to run (T16).
- **Docker's disk filled up** mid-run (D9).
- **The scan-problem e-mail broke with more than one address in `NOTIFY_EMAIL`** (found by the
  docs agent while reading the settings). Fixed.
- **Three older deletion paths** that predate this run (D10). Reported, not changed.
- Smaller ones: a test that assumed keyword scores are never recomputed, a test fixture that
  collided with the new plot targets, the list and the map disagreeing about disliking a
  town-level pin, English advice texts on a Lithuanian page, two circle formulas.

### Who did what

| Model | Tasks |
|---|---|
| Orchestrator (Fable 5.2) | T0 baseline, T1 schema (planned for Opus; done by me to unblock nine tasks), the frontend API client, every merge and review, the acceptance click-through, both real scans, the migration rehearsal and the real migration, the fixes listed above, this log |
| Opus | T2a query helpers, T2b feed and personal API, T3 normalisation and price history, T5 removed-ad detection, T6 dedup, T7 reliability, T9 browser sessions and attention queue, T14 plot targets, T16 visible mass-miss and `retire_listings` |
| Sonnet | T4 geocode cache, T8 channel research, T10 digest, T11 keyword scoring, T13 scrub speed, T15 Lithuanian texts; with the `impeccable` design skill: U0 design foundation, U1 list, U2 locations and settings, U3 filters and keywords, U4 map, U5 health page, U6 duplicates; D1 docs (planned for Haiku, given to Sonnet because wrong docs cost more than the saving) |
| Haiku | One job, a small geometry refactor. It stopped and told me my brief contradicted itself, which was right. I finished it by hand |

No task had to be redone with a stronger model.

### Skipped or left, and why

- **T12, a spider on an official feed**: there is no such feed (T8).
- **aruodas**: not scraped. robots.txt forbids it and it is behind PerimeterX. The spider is
  kept, switched off, with its evasion flags removed.
- **Undo of a duplicate decision after it is sent, and of splitting a group of 3 or more**: the
  API has no "put this pair back to undecided". The page works around the first with a
  6-second hold before sending; the second asks you to confirm instead.
- **Frontend tests**: there are none. The pages are covered by the type check and by clicking.
- **The old pages** (`/search`, `/finder`, `/searches`, `/preferences`, `/property`): untouched.
- **B11** (a slow query in the developer summary): outside this run.
- **Plot size on realu house ads**: empty on most of the 31 real ads. I did not check whether
  the site shows it or the spider misses it.
- **Starting the whole stack**: I did not. It would launch catch-up scans of every source while
  you are away, on a nearly full Docker disk.

### What you must do next, in order

1. **Free Docker disk space first** (D9). Do not start the stack on 5 GB free.
2. `pnpm start`. Give Docker about 8 GB of memory for Nominatim. Migrations are already
   applied. About a minute after the workers start, every scheduled source that has not been
   scanned for 26 hours gets one catch-up scan, a few minutes apart, at its normal polite rate.
3. Open `/scans` and watch the first runs. Then deal with the old rows (D7), dry run first:
   `docker compose exec backend python manage.py retire_listings --source domoplius --not-seen-since 2026-11-21 --dry-run`
   and the same for `--source skelbiu`. On the copy of your data this listed exactly the 20
   and the 10 leftovers.
4. In the app: set your home point in Nustatymai, look through Raktažodžiai (20 starter rules
   are my guesses at what matters to you), save one filter.
5. In `.env`: `SCAN_PROPERTY_TYPES=house,plot` to switch land on (D1); the e-mail or Telegram
   variables for the digest. Then Nustatymai, "Peržiūrėti", then "Siųsti dabar", and check it
   arrives.
6. Decide D2 to D6, D8 and D10 in section 3. D3 matters most: domoplius and skelbiu forbid bots in
   their terms, and they are two of the four sources in your default scan list.
7. After a few days of scans, open `/duplicates`.
8. The first `pnpm session <source>` builds one more Docker image.

Nothing else needs rebuilding: no new dependencies were added to the existing images.

### What I left behind

- `backups/`: three dumps, the newest from minutes before the migration.
- Four old branches that are not merged into `main` and are not from this run
  (`worktree-agent-a388fe…`, `a9a61c…`, `ae284e…`, `ae2d84…`). I did not touch them.
- The 31 real realu ads from my two scans are in a private test database, which I removed.
  Your real database has none of them; your own first scan will find them.

### My honest opinion of the biggest weakness

Three, in order.

**It still runs on a laptop.** It scans when the lid is open. This run stalled once on a
battery, once on a dead container engine and once on a full disk. A small always-on box
(section 6, the first idea) would do more for you than any feature here.

**It is unproven in real use, and large.** About 38,000 lines in under a day of working
time, written by agents, reviewed by me at the joins and at the risky rules (dedup merges, switching ads off,
anything that deletes or sends), not line by line. The dedup scorer and the removed-ad logic
are the best tested. The screens are the least: no automated tests at all. The two real scans
found two real defects in ten minutes, which tells you what the first week of scheduled scans
will be like.

**The data is thin and partly on shaky ground.** Zero useful ads in the database today. The
biggest portal is out of reach. Two main sources forbid bots in their terms. Land is one line
in `.env` away but has never been crawled for real. The tool will be worth having when it holds
a few hundred current Kretinga ads from five or six sources, and not before.

---

## 8. Ten more improvements (found after the run, not built)

Each was checked against the code or the real scan before it went on this list. Ordered by
what I think it is worth to you. Effort is my estimate for one agent with review.

| # | Improvement | Evidence | Effort |
|---|---|---|---|
| 1 | **Merge duplicates inside one portal.** Dedup only pairs ads from different sources, and refuses a merge that would join two active ads of one portal. Two brokers posting the same house on one site stay two cards. | `classifier/dedup.py` module docstring. The real realu scan held what looks like one house twice: Žibininkų k., 64 m², built 1964, at 90,000 € and 95,000 €. | Medium. Needs a strict rule (same address key, area and year) and the same manual undo |
| 2 | **Stop storing sold houses as for sale.** Only the pamario-nt plot branch skips an ad carrying a "Parduotas" badge. | Search of `spiders/listings/`: `pamario_nt.py` is the only spider that mentions it. | Small per spider, after a look at each site's sold marker |
| 3 | **Make a page cap visible.** A scan that stops at `max_pages` is "not complete", so removed-ad detection never counts for that source, silently and for good. | Registry caps: capital 3, kretingosskelbimai 3, alio 5, alginosnt 5, the rest 10. Nobody has measured the live page counts. | Small: show "capped N scans in a row" on `/scans`, raise the caps that need it |
| 4 | **One path for "something needs you".** The scan-problem notifier still sends its own e-mail: no Telegram, and the first block of a source can produce two messages (the queue's and the hourly e-mail). | `listings/notify.py` calls `send_mail` directly; everything else goes through `listings/channels.py`. | Small to medium: send through `channels`, then fold its problems into the attention queue |
| 5 | **Frontend smoke tests.** There are none. The pages were proven by type checks and by clicking once. | `frontend/package.json` has no test script. A link that was never clicked was broken: "Atidaryti sąrašą" on `/filters` sent `?saved_search=` while the list reads `?saved=` (fixed today, one line). | Medium: ten to fifteen Playwright flows against a seeded private database, run through `scripts/wt.sh` |
| 6 | **Disk and backup safety.** `pnpm start` checks Docker memory but not disk; backups stay on this laptop; there is no restore command and nobody has practised a restore. | `scripts/stack.sh` (memory check only); the nightly dump goes to `backend/backups/` and keeps the newest 7. The disk filled once during this run and Postgres refused writes. | Small: a disk check in `pnpm start` and on `/scans`, `pnpm backup` and `pnpm restore`, a copy to a second disk |
| 7 | **Fill the city from the address.** Sources that give only an address leave `city` empty. The card falls back to the raw address, the dedup "same city" rule cannot use those ads, the digest and the map's town grouping lose the town. | All 31 real realu ads have an empty city; their address key already holds the settlement. | Small to medium, in `listings/normalize.py`, plus a backfill |
| 8 | **Real undo for duplicate decisions.** The API cannot put a pair back to "undecided", so a sent verdict and the split of a group of three or more cannot be undone. The pair payload lacks photos and year, so the page makes two extra requests per pair. | Found by the U6 agent while clicking; `classifier/api.py`. | Small: one endpoint, two fields |
| 9 | **List the ads a scan dropped.** A dropped ad is counted by reason, but you cannot see which ad it was. An ad whose address the geocoder never finds is dropped on every scan and is invisible for good. | `ScrapeRun.drop_reasons` holds counts only; the first real scan dropped 110 ads and showed a number. | Small: keep the URL and reason of dropped ads per run (capped), show them in the run detail |
| 10 | **One app, not two.** The old pages (`/search`, `/finder`, `/searches`, `/preferences`, `/property`) sit beside the new ones with their own style and five type-check warnings, and there are two ways to say "not interested" (the old exclude and AI feedback, the new marks and disliked areas) and two ways to rank (AI criteria, keyword rules; see D2). | The route folders; `search/api.py` exclude endpoints; D2 and D10. | Medium, and it needs your decisions first: what survives. Nothing gets deleted, the old ones are switched off |

Also noticed, smaller: the map page loads every point on each filter change although the API
accepts a bounding box (fine below a few thousand ads); no page has had a keyboard-only
walkthrough; the queue's notification is sent while a database transaction is open (a slow
Telegram answer holds it for up to 10 s); `DEBUG` in `.env.example` is read by nothing.

---

## 9. Second round (21 Nov, 13:15): building the items from section 8

You asked me to start on them with the right model for each. Item 10 is not started: it needs
your decisions first (what survives of the old pages and features).

| Task | Items | What | Model | Owns |
|---|---|---|---|---|
| T20 | 1, 8 (API) | Same-portal duplicates under strict rules; "back to undecided"; photo and year in the pair payload | Opus (dedup, high risk) | `classifier/dedup.py`, `fuzzy.py`, `api.py` |
| T21 | 2 | Sold ads are not stored as for sale; a held ad seen as sold is switched off | Opus (scraper design) | spiders, `pipelines.py`, `listings/store.py` |
| T22 | 3, 9 | Dropped ads listed per run; a page cap that blocks removed-ad detection shown on `/scans` | Sonnet + impeccable | `listings/models.py` (the one migration), recorder, scans API, `/scans` |
| T23 | 4 | Scan-problem messages go through the shared channels (Telegram too), never twice for one problem | Sonnet | `listings/notify.py` |
| T24 | 5 | End-to-end smoke tests in a headless browser against a seeded private copy | Sonnet | `e2e/`, `scripts/wt.sh` |
| T25 | 6 | Disk check in `pnpm start` and on `/scans`; `pnpm backup`; a restore drill that never touches the live database | Sonnet | `scripts/stack.sh`, `package.json`, a small system API |
| T26 | 7 | City filled from the address when the source gives none, plus a backfill | Opus (normalisation feeds dedup) | `listings/normalize.py`, `geo/lt_address.py` |
| U7 | 8 (UI) | `/duplicates` uses the real undo | Sonnet + impeccable | after T20 |

### Result of the second round (21 Nov, 14:10)

Nine of the ten items are built and merged. On `main` now: 2,269 backend tests, 636 scraper
tests and 29 browser tests pass, lint is clean, the frontend type-checks and builds. Your real
database was backed up, migrated (one add-only migration) and backfilled: 30 ads before and
after, all still active, 20 of them now with a city (15 before).

| Item | State | What was seen working | Not proven |
|---|---|---|---|
| 1 Same-portal duplicates (T20, Opus) | Merged | The realu pair from the real scan ends "unsure" in tests built with the real normaliser; twin houses in a development are not merged; cross-portal rules unchanged | Never run on real data: how many same-portal pairs will reach your queue is unknown (new ones are capped at 100 a run) |
| 2 Sold ads (T21, Opus, two review rounds) | Merged | A sold ad is not stored; a held one is switched off when the scan finishes; refused when three or more and over half of a source's active ads would go at once | No real crawl. "Sold" was only ever seen on one pamario-nt plot page; capital and pamario houses are inferred from the template. alio, meguvosbustas, alginosnt and kretingosskelbimai are unchanged (no marker found). Reserved ads stay active and the UI does not show the reservation yet |
| 3 Page caps (T22, Sonnet) | Merged | Warning on `/scans` after two capped scheduled scans in a row, seen in screenshots with seeded runs | No real scan; no cap was changed |
| 4 One notification path (T23, Sonnet) | Merged | Scan-problem messages go through the shared channels; no second message for a problem the queue already told you about, or one you just closed | Real delivery |
| 5 Browser tests (T24, Sonnet) | Merged | 29 flows, about 65 to 90 s; the broken filter link fails the suite when put back | Old pages, editing a filter or rule, paging, keyboard use |
| 6 Disk and backups (T25, Sonnet) | Merged | 66 shell checks; **the first real restore drill**: `pnpm backup`, then `pnpm restore-check` matched the live database in all 47 tables | `pnpm start` itself was not run; the disk notice on `/scans` was not seen (disk is above the line); still no copy of backups on a second disk |
| 7 City from the address (T26, Opus) | Merged | 12 of 13 real address shapes resolve; unsure endings stay empty; no address key changed | Not run on the 31 scanned realu ads (they were in a test database) |
| 8 Real undo (T20 + U7, Sonnet) | Merged | Same, different, split and "Keisti sprendimą" each undone and checked through the API; no confirm dialogs left | Three of the six undo outcomes were never provoked in the page; phone-width clicks |
| 9 Dropped ads (T22, Sonnet) | Merged | Listed per run, grouped by a Lithuanian reason, each linking to the ad | A real crawl |
| 10 One app, not two | **Not started** | — | Needs your decision on what survives |

**What review changed.** The scan-problem notifier would still have messaged you about a
problem you had just closed (fixed). The sold-ads guard was redesigned twice: first there was
none, then it measured the feed and would have left pamario-nt partial for good; it now
measures the active ads that would be switched off. The restore drill's test script could
have swept up a scratch copy left by someone else (guarded). Three villages added to the city
table from map labels. The saved-filter link bug that started this round is pinned by a test.

**Left open, on purpose:**
- A village keys two ways ("Kretingsodžio k." and "Kretingsodyje"), so those forms never match
  in dedup. Fixing it re-keys stored rows: your call.
- If a sold marker breaks on a source you hold nothing from yet, its ads are dropped and only
  the drop count on `/scans` shows it.
- The ad page finds its duplicate group by walking the group list; a `cluster_id` on the ad
  detail would be cleaner.
- Decisions made before this round carry no merge record, so undoing one only returns the pair
  to the queue.

**Models.** Opus: T20, T21, T26. Sonnet: T22, T23, T24, T25, U7 (UI work with the `impeccable`
skill). Nothing here was mechanical enough for Haiku. Orchestrator (Fable 5.2): every merge
and review, the real-database migration and backfill, the restore drill, the docs.

---

## 10. Third round (21 Nov, 14:15): ten new features

You asked me to add ten features I find useful. My honest view first: the app is still
unproven in real use, and the most valuable next step is running it, not growing it. So I
chose features that help the daily work of a house and land search and that only read what
scans already store, or add to it. None changes how a scan fetches pages.

| # | Feature | Why |
|---|---|---|
| 1 | Triage mode: new ads one at a time, with keyboard shortcuts | The daily job is deciding on what is new, fast |
| 2 | Viewing tracker: a stage per property (call, viewing planned, viewed, negotiating, rejected), a viewing date, a reminder, and a board page | A search is a process; favourites and notes do not show where each house stands |
| 3 | Compare up to four ads side by side | The decision is always between a few |
| 4 | Market context: €/m² against similar ads, days on market, how often and how much the price was cut | Tells you what is cheap or stale, with the sample size shown |
| 5 | Similar ads on the ad page | The obvious next click |
| 6 | Reserved badge and "hide reserved" | Scans already record a reservation; the UI does not show it |
| 7 | Land fields: purpose (house plot, farm, forest) and utilities, with filters | Land is half of your search and has no filters of its own |
| 8 | Change log: what the seller changed besides the price | An edited description or new photos are a signal |
| 9 | Instant alert when a new ad matches a saved filter | Good houses go in days; a daily digest can be late |
| 10 | Export: CSV of a list, and a print sheet for a viewing | To share with family or a bank, and to take along |

Not chosen: the plot dossier from government layers (I do not know that those tables hold
data, and it belongs with your decision on the old pages), a statistics page (needs months
of data first), routing times and nearby-places data (need outside services).

| Task | What | Model | Depends on |
|---|---|---|---|
| T29 | Schema for all ten (add-only) and the list API contract: new fields, filters, sort, mark fields | Opus | — |
| T30 | Market context and similar ads API (features 4, 5) | Sonnet | T29 |
| T31 | Scan side: reserved flag, land purpose and utilities, change log (6, 7, 8) | Opus | T29 |
| T33 | Instant alerts and reminders in the digest, with the switch on the filters page (9, 2) | Sonnet | T29 |
| U9 | Triage page (1) | Sonnet + impeccable | T29 |
| U10 | Compare page (3) | Sonnet + impeccable | T29 |
| U11 | Progress board (2) | Sonnet + impeccable | T29 |
| U12 | CSV export and print sheet (10) | Sonnet | T29 |
| U8 | Card, ad page and list toolbar: places everything above, plus browser tests | Sonnet + impeccable | all of the above |

### Result of the third round (21 Nov, 15:50)

**All ten features are built and merged into `main`.** 49 commits and about 12,700 lines
added in this round. On `main` now: 2,629 backend
tests, 653 scraper tests and 97 browser tests pass, the frontend type check reports 0
errors and builds. Your real database is migrated (backup first, three add-only migrations,
30 ads before and after, nothing switched off, nothing deleted).

**What that does not mean.** Like the first two rounds, this was proven with tests and seeded
data in a private copy of the app. No feature here has met a real scan, a real inbox or a
real spreadsheet program. Four of the ten (market context, similar ads, land fields, change
log) show little or nothing until the database holds current ads from real scans.

| # | Feature | State | What is not proven |
|---|---|---|---|
| 1 | Triage (`/triage`, "Peržiūra") | Done. One unseen ad at a time; keys F like, S skip, X reject, N note, V dislike the place, O original, Z back with undo; a summary at the end | Paging past the first 50 ads (the test data has 10). A failed save and its "try again". Real photos |
| 2 | Viewing tracker (`/progress`, "Mano eiga") | Done. Five stages, a viewing date and a reminder per property, a strip with what is next; viewings and due reminders at the top of the daily digest | The native date pickers in Safari and Firefox. More than 200 staged properties. A reminder reaching a real inbox |
| 3 | Compare (`/compare`) | Done. Two to four ads, one row per fact, best price and size marked, "Tik skirtumai" | Keyboard-only use of the table. A real phone |
| 4 | Market context | Done. €/m² (plots: € per are) against similar active ads within 10 km and ±30 % of the size, with the sample size; no verdict under 5 comparables | Never run on real data. With today's 30 leftover ads almost every ad will say "too few to compare" |
| 5 | Similar ads | Done, on the ad page | Same |
| 6 | Reserved badge, "hide reserved" | Done: the scan stores it, the list, triage, compare and the ad page show it, the list can hide it | Which portals really mark a reservation in a way the spiders read was not checked on live pages |
| 7 | Land purpose and utilities | Done: stored by the scan, shown, with filters | Land has never been crawled for real (D1), so the mapping from the portals' own words is tested on saved samples only |
| 8 | Change log | Done: title, description, areas, rooms, year, address, photo count, reserved, purpose, utilities, type. Price stays in the price history | Played through tests. The first real scans will show whether portals churn these fields and make it noisy |
| 9 | Instant alerts | Built: a switch per saved filter, optional minimum keyword score, e-mail or Telegram, once per filter and property | **Never delivered to a real inbox or chat**, and the scheduler entry has not fired on a live stack |
| 10 | Export | Done: CSV of the current list (Lithuanian Excel settings: semicolon, decimal comma) and a print sheet per ad | The CSV was not opened in a real Excel or Numbers. The print sheet was not printed |

#### Where the pieces sit now

- **Header:** Skelbimai, Peržiūra, Eiga, Žemėlapis. "Filtrai" moved under "Daugiau" so the
  row still fits a phone.
- **List card:** "Rezervuotas" badge, land purpose and utilities, how long the ad has been up
  and how often the price was cut, your stage (changeable on the card), a viewing date as
  text, "Lyginti".
- **List filters:** hide reserved, stage, and for plots purpose and utilities behind one
  "Sklypo savybės" button; sort by longest on the market; "Eksportuoti CSV"; "Peržiūrėti
  naujus" opens triage with the same filters.
- **Ad page:** reserved badge, land facts, "Mano eiga" (stage, viewing date, reminder), market
  context, similar ads, price history, "Pakeitimų istorija", compare and print. On a phone
  the price now comes before the description. The link to the original ad is still the one
  filled button.
- **Rejected properties** leave the list, triage, the export and the map. "Rodyti atmestus" on
  the list and "Rodyti paslėptus" on the map bring them back; `/progress` always shows them.

Not proven here: "Skelbiama N d." has no browser test (the test data is zero days old; the
number itself is covered by backend tests and I saw it once by hand). Nothing was looked at
with real portal photos. No keyboard-only or screen-reader pass was done on any new page.


#### What the review at the merges changed

- **Market context called a town-level pin "exact".** An ad whose precision was never recorded
  was treated as exactly placed, so its distance to the comparables looked better than it is.
  Fixed for the ad and for the comparables.
- **An alert flood.** As built, a burst of new ads (the first scan of a new source, or land
  switched on) would have sent five ads every five minutes for up to six hours. Now more than
  15 waiting ads for one filter is one message with the best five and a count.
- **Reminders for rejected properties** kept repeating in the digest. They stop now; a viewing
  that is still booked is listed all the same.
- **A filter was missing.** Nothing could hide rejected properties from the list. Added
  (`hide_rejected`), and the list uses it by default.
- The digest's link into the app pointed at an address no page reads. Fixed by the alerts task.

#### Who did what

| Model | Tasks |
|---|---|
| Orchestrator (Fable 5.2) | The plan and the feature choice, the `hide_rejected` filter, every merge and review, the fixes above, the browser-test data for the new fields, the migration of the real database, docs, this log |
| Opus | T29 schema and list contract, T31 scan side (reserved, land fields, change log) |
| Sonnet | T30 market context and similar ads, T33 instant alerts and reminders, U12 export and print; with the `impeccable` design skill: U9 triage, U10 compare, U11 progress board, U8a list side, U8b ad page |

U8 was planned as one task and run as two (list side, ad page) because their files do not
overlap. No task had to be redone with a stronger model.

#### Decisions that are yours (I chose a default for each)

- **Rejected properties leave the list** by default and stay on `/progress` under "Atmesta".
  A switch brings them back. On the map they return with "Rodyti paslėptus", together with
  the ads in disliked areas; the map has no switch of its own for them.
- **"Filtrai" is no longer in the header row.** Five entries did not fit a phone. If you use
  saved filters more than the map, swap them: it is two lines in `+layout.svelte`.
- **The stage filter "Eigoje"** (everything that has a stage) does not include rejected ones.
- **"Patinka" is the one filled button in triage.** Skip or reject will be pressed more often;
  swapping is one line.
- **Two copies of a brand-new property on two portals are announced twice**, because the
  duplicate check runs at night. Running it after every scan would fix that and costs more
  database work per scan.
- **An alert switched on announces up to six hours of matches** that are already in the list.
  There is no record of when a switch was turned on.
- **The market numbers are settings in code** (`MARKET_*` in `backend/config/settings/base.py`:
  10 km, ±30 %, at least 5 ads), not `.env` variables. The same goes for the export row cap.
- **Reminders repeat daily for 7 days**, then stop without a word.

#### Left as it is

- `scrapers/recon/` and two old scraper test files have 21 lint findings (long lines,
  formatting). Not from this round, not touched.
- Item 10 of section 8 (retiring the old pages) still waits for you.
- The 30 leftover ads (D7) are still there. I did not retire them.

#### What you do next

1. Everything in "What you must do next" of section 7 still stands: free Docker disk space
   (5.3 GB free now), `pnpm start`, watch `/scans`, deal with the old rows.
2. Migrations are applied. `pnpm start` restarts the scheduler, which the instant alerts need.
3. In `.env`: an e-mail or Telegram channel. Without one, alerts and reminders are silent
   and `/filters` says so next to the switch.
4. On `/filters`, switch "Pranešti iškart" on for one narrow filter first, and see what a day
   of it feels like before widening it.
5. Backup from before this migration: `backups/realestate_20261121_151819.dump`. The restore
   drill on it passed (row counts match).

## 11. After the third round (21 Nov, 22:40): three changes you asked for

- **Land and houses look different on the map.** A house is a round pin, land is a square;
  the colour still shows the status. The legend names both. Seen in a screenshot of the
  test data, not yet on your real ads.
- **House size filter on the list:** "Namo plotas nuo" (m²). It narrows the houses and
  leaves land alone, because a plot has no living area. A house whose ad gives no area is
  dropped by it. The same rule now holds for the area range of a saved filter, so a filter
  "houses from 100 m², any type" keeps the plots in the digest and in alerts.
- **Missed scans.** The old rule waited until a source had no scan for 26 hours. After a
  late scan one evening, a morning scan slept through would have waited until the next
  evening. Now a source is behind when it has not been scanned since its last scheduled
  time, and that is checked every 10 minutes and when the workers start. Proven by tests
  with a frozen clock. Your stack caught up seven sources tonight under the old rule; the
  new rule has not yet met a real sleep and wake.

Scans still run once a day per source. More scan times per day is a separate, small change.

---

## 12. Fourth round (27 Nov, evening): review of code and UI, then fixes

You asked for a review of the code and the UI, improvements, and each task on the right
model. Orchestrator: Claude Fable 5.2. I am writing this section while the run is going, so
it survives if the laptop battery runs out: it fell from 97% to 54% in the first half hour,
and your 40% rule stops new agents. Parts marked "pending" are filled in as they land.

### How the review was run

Nine reviewers, all read-only, one lens each. A reviewer's word alone built nothing: every
finding I acted on I first confirmed in the code, or it is being proven by a failing test.

| Lens | Model | Result |
|---|---|---|
| Ingest, lifecycle and scan health (`apps/listings`, the write pipeline) | Opus, xhigh | 9 findings: 3 wrong behaviour, the backup among them |
| Your layer: feed, marks, search, digest and alerts, dedup, geocoder | Opus, xhigh | 12 findings: 1 lost data, 2 wrong behaviour |
| Scrapers | Opus, xhigh | 15 findings: 3 rule breaches, 3 wrong data |
| Frontend code | Opus, xhigh | 14 findings: 4 that can lose your input |
| Security and operations boundary | Opus, xhigh | 12 findings: the backups, and what a web page in your browser can reach |
| Pages of the triage flow at 1440, 820 and 390 px | Opus, xhigh | 15 findings |
| Settings and health pages and the shell, same widths | Opus, xhigh | 15 findings |
| Tests and tooling | Sonnet | coverage map of your rules, 10 gaps ranked, 14 tooling defects |
| Docs against code | Haiku | 7 mismatches |

The two page reviews worked from 51 screenshots of a private copy of the app on the e2e seed
data, not from your live app, which holds your home point and notes. No reviewer from another
vendor was used: `.env` sits in the repo and a codex sandbox could read it.

Baseline on `main` before any change (2530197): backend 3082 passed, 2 skipped; ruff clean;
no migration drift; frontend check 0 errors (5 warnings, all in the old `/search` page).

### What the review found

"Checked" means I confirmed it in the code myself. State: **building** (an agent is on it),
**merged**, **planned** (next wave; the page fixes need power for the browser checks),
**yours** (your decision, listed below).

**Your data and the guard rails around it**

| # | Finding | Checked | State |
|---|---|---|---|
| A1 | A note can be lost when two cards merge. Each card had its own note; after the merge only the newer one shows, and the next edit overwrites the other on every listing. Notes have no history. (`personal/marks.py` `fold_marks`, `personal/services.py` `apply_mark`) | yes | merged (Opus) |
| A2 | After a merge the card and the filters disagree. Filters mean "any listing has this stage", the card shows the latest stage. A property with a planned viewing on one copy and "rejected" on the other shows on `/progress` and vanishes from the list, favourites, map and export. | yes | merged (Opus) |
| A3 | The digest and the instant alerts still announce ads you rejected or set aside with Slėpti, announce price cuts on them, and ignore the distance limit from your settings. Similar ads has the same gap. | yes | merged (Sonnet); the default is yours, see D11 |
| A4 | The Django admin can delete a listing, and the delete takes its price history, change log, photo hashes and dedup pairs with it. Only an ad with a mark is protected. Saved filters, digest logs and dedup verdicts are deletable there too. | yes | merged (Sonnet) |
| A5 | The e2e seed can wipe a live database. Its guard accepts any name starting with `realestate_`, and the restore steps in `pnpm restore-check` tell you to restore into `realestate_restored_<date>` and use it. After a restore your live database passes the guard. | yes | merged (Sonnet) |
| A6 | Tests could reach Anthropic: `conftest.py` blanks the TypeSafe, Telegram and Brave keys but not that one. Only `scripts/wt.sh` blanks it. | yes | merged (Sonnet) |
| A7 | A private copy started by `wt.sh` (and the scraper tests) carries your real Telegram and e-mail settings, so a click there could message you. | yes | merged (Sonnet) |
| A8 | No test fails when someone adds a delete path, a DELETE route, a model change without a migration, a pipeline order that stores before scrubbing, an impolite scraper default, or a spider without `async def start()`. | yes | merged (Sonnet ×2) |
| A9 | A re-post makes an old property "new": the card's "Naujas", the newest sort and "first seen" come from the copy with the most photos, not from the first sighting. | by the builder's failing test | merged (Opus). The digest and the alerts still judge "new" per listing, so a re-post can still be announced: planned |
| A10 | A Telegram digest goes out in parts. If a later part fails, the whole digest counts as failed and the hourly catch-up sends the first parts again. | from the report | merged 28 Nov (4a8b006) |
| A11 | A failed instant alert is only a line in the worker log. After the 6 hour window those ads are never announced and nothing tells you. | from the report | planned; the visible record needs one new column |
| A12 | A geocode fallback query drops the municipality, is not bounded, and a hit is kept for good, so a village name that exists twice can pin an ad in another district. | plausible, not reproduced | planned, test first |
| A13 | Smaller: no timeout or retry limit on Claude calls; a photo that timed out once is never fetched again; the first mark on an ad can collide with the "seen" batch (a 500); a few endpoints run one query per row. | from the report | merged 28 Nov (e00d1f6, 493d121); two small one-query-per-row places left |
| A14 | Making history undeletable in the database too (`PROTECT` on the foreign keys from price history and the change log). | yes | yours, D13 |

**Tests and tooling**

| # | Finding | Checked | State |
|---|---|---|---|
| B1 | Four tests can never fail in the normal run: they skip when a path or a package is missing (`classifier/tests/test_criteria.py:267`, `listings/tests/test_sites_file.py:100`, `listings/tests/test_live_browser.py:729`, `classifier/tests/test_judge_sdk.py:12`). The baseline's "2 skipped" is part of this. | from the report | merged 28 Nov (2876eb7) |
| B2 | Both project hooks have never fired. `scripts/hooks/*.sh` read `$TOOL_INPUT` and `$TOOL_OUTPUT`, which nothing sets; the hook input arrives on stdin. | yes | merged 28 Nov (2876eb7) |
| B3 | `/project:scrape` and `/project:update` pass `-a property_type=` and `-a region=`, which the spider ignores, so they run the same house crawl three times against the portal. | from the report | merged 28 Nov (2876eb7) |
| B4 | `.claude/settings.local.json` is committed, and it pre-approves `docker compose *` (so `down -v` too), `docker volume *`, `git *` and a byte dump of `.env`. | yes | yours, D12 |
| B5 | `BUILD_PLAN.md` has 0 of 98 boxes ticked, so `/project:next` and `/project:build` always pick Phase 0; `build.md` says stop at phase boundaries, `CLAUDE.md` says never wait. | from the report | yours, D15 |
| B6 | `wt.sh`: two checkouts whose folder names differ only in punctuation share one database and containers; nothing ever drops a checkout's database or volume; `--create-db` after a new migration is not documented. | from the report | merged 28 Nov (2876eb7) |
| B7 | The e2e suite never tests a failed request on any page, and the instant-alert switch on `/filters` is untested. | from the report | merged 28 Nov (444f701) |
| B8 | Small: `frontend/package.json` has a `lint` script with no eslint; `scripts/wt_shot.py` returns 0 after a console error or an HTTP 500. | from the report | merged 28 Nov (2876eb7) |

**Docs against code** (all merged, cdbb57f)

`CLAUDE.md` and `scrapers/recon/SITES.md` gave `house` as the default of
`SCAN_PROPERTY_TYPES` (it is `house,plot`); README and `.env.example` said the scan-problem
e-mail takes one address (it takes several); the list of typed clients in `CLAUDE.md` lacked
`lan.ts`, `sites.ts`, `system.ts`; `.env.example` shipped a placeholder Anthropic key that the
dedup code treats as a real one; the e2e README listed 10 of 19 test modules; three commands
(`build`, `tdd`, `review-improve`) told agents to run tests in the shared containers. Left
for you: `PUBLIC_API_URL` is set in `docker-compose.yml` and `prod.yml` and read by nothing.

**Pages of the triage flow** (list, ad page, triage, progress, compare, map)

| # | Page | Finding | Kind | State |
|---|---|---|---|---|
| U1 | triage | A plot's land purpose and utilities are never shown, so farm land looks like a building plot (`lib/triage/AdView.svelte`). | defect | merged 27 Nov (b8733a9) |
| U2 | list | Eight buttons and a stage select on every card. At 1440 px "Nepatinka ši vieta" sits alone on a second row; on a phone the actions take four rows. | rule breach | the layout: planned; which buttons stay: yours, D14 |
| U3 | list | About 405 px of header and filters before the first ad on a laptop: one and a half ads per screen. | taste | yours, D14 |
| U4 | map | Opens on the home point at a fixed zoom. A phone shows 1 of 10 ads while the bar says "10 skelbimų". | defect | merged 27 Nov (b8733a9) |
| U5 | map | Builds its own query instead of `toFeedQuery`, so most list filters do not exist there, and it names the shared ones differently. | rule breach | merged 28 Nov (faaafad); what stays yours is D31 |
| U6 | map, list (phone) | Controls sit off-screen in a sideways scroller with no cue; the view tabs are 32 px tall (your rule is 40). | defect | merged 27 Nov (b8733a9) |
| U7 | compare, ad page | A photo that fails to load is drawn three different ways. | defect | merged 27 Nov (b8733a9) |
| U8 | ad page | No Slėpti or Atmesti, though the card has both; the note is a section and also a button. | rule breach | merged 27 Nov (b8733a9) |
| U9 | ad page (phone) | The description starts about 1,750 px down; "not enough similar ads" fills a whole card. | taste | yours, D14 |
| U10 | map | In the legend the home swatch is the same blue dot as "Naujas", and "Namas" and "Skelbimas" look identical. | defect | merged 27 Nov (b8733a9) |
| U11 | list | Two blue "new" markers (the badge, and a dot with a bold title) that disappear at different moments. | taste | yours, D14 |
| U12 | list, triage, compare, print | Days on market is worded four ways; triage says it twice on one line. | defect | merged 27 Nov (b8733a9) |
| U13 | list, triage | Plots read "Sklypas · 25 a sklypas". | defect | merged 27 Nov (b8733a9) |
| U14 | compare (phone) | Only 1.3 ads fit; "Pašalinti" jumps between two places. | taste | yours, D14 |
| U15 | progress, menu | A decorative icon on the empty board; a "Pradžia" menu entry that is just Skelbimai; `DESIGN.md` describes a nav that no longer exists. | rule breach | merged 27 Nov (b8733a9), in part |

State of this table after the page work of 27 Nov, 22:25: **merged** (b8733a9) are U1, U4, U6,
U7, U8, U10, U12, U13 and the icon in U15. An Opus that did not build them compared before
and after screenshots at the three widths (its report asked for one fix, a note link 37 px
wide, and ten small ones; all went in), and I looked at the phone and tablet shots at full
size myself. Still open: U5 (the map builds its own query; aligning it changes old map
links, so it is yours; *built on the evening of 28 Nov with the old links kept, faaafad*),
the rest of U15 (with the shell batch), U2's lone "Nepatinka ši
vieta" row (it cannot be fixed by spacing alone, and which actions the card keeps is D14),
and the taste calls. Before and after screenshots: `.shots/r4-ui-a/`.

**Settings and health pages, and the shell**

| # | Page | Finding | Kind | State |
|---|---|---|---|---|
| V1 | scans, activity | A source with an open "its scan is broken" item still shows green "Veikia", and its run green "Sėkminga". | defect | planned, after I check `listings/health.py` |
| V2 | scans | The steps of a needs-attention item are loose paragraphs; the command wraps mid-flag, cannot be copied, and the address is not a link. | defect | merged 28 Nov (a1430b8) |
| V3 | activity, scans | The same item has two sets of buttons with different words; on Veikla "Išspręsta" closes it with no steps and no confirm. | rule breach | merged 28 Nov (a1430b8) |
| V4 | shell (phone) | Touch targets under 40 px: a nav item about 33, the menu button 36, the attention pill 32. | rule breach | merged 28 Nov (a1430b8) |
| V5 | activity, sites (phone) | The pinned page header takes 244 of 844 px. | rule breach | merged 28 Nov (a1430b8) |
| V6 | settings | A disabled number field looks enabled. | defect | merged 28 Nov (a1430b8) |
| V7 | settings | Two identical switches: one waits for Išsaugoti, the Wi-Fi one applies at once. Nothing warns about unsaved changes. | defect | merged 28 Nov (444f701) |
| V8 | activity | "The workers do not answer" is a grey 12 px footnote, with no error notice and no retry. | rule breach | merged 28 Nov (a1430b8) |
| V9 | sites | English notes from `sites.yml` show in the Lithuanian page ("Off. Ads need a login."). | defect | yours: it is your file, I do not rewrite your text. Say the word and I translate the seven notes |
| V10 | sites | The config-error card uses the price-drop green; the page has its own copy of `plural`. | rule breach | merged 28 Nov (a1430b8) |
| V11 | locations | "Keisti / Atšaukti / Grąžinti" here, "Redaguoti / Išjungti / Įjungti" on filters and keywords; "Atšaukti" means both cancel and undo. | rule breach | merged 28 Nov (a1430b8) |
| V12 | duplicates (phone, tablet) | The two ads stack about 550 px apart, and their differences are not highlighted. | taste | yours, D14 |
| V13 | scans, sites | "Atnaujinti" and "Atmesti" each mean two things on one page; "Sustabdyta" and "Išjungta" for the same state. | rule breach | merged 28 Nov (a1430b8) |
| V14 | settings, duplicates, activity | Copy slips: "Kanalai: Nenustatyta", a stale page description, "(live_browser)" shown to you. | defect | merged 28 Nov (a1430b8) |
| V15 | menu | Five of the thirteen menu entries are the old pages; "Paieška" is both a heading and a link. | defect | yours (section 8, item 10 is still open) |

**Ingest, lifecycle and scan health**

| # | Finding | Checked | State |
|---|---|---|---|
| I1 | A crawl that is killed (`pnpm stop` or `restart`, Docker quitting) leaves its row "running". Catch-up counts that row as a scan, so that day's scan never happens and nothing reports it. Catch-up is also judged per source, not per target (house, plot). (`listings/tasks.py`, `extensions.py`) | yes, in the code before the brief | merged (Opus) |
| I2 | Health and the scan-problem message read only a source's newest finished run. The plot crawl always runs after the house crawl, so a good plot run hides a house target that comes back empty or blocked every day. This is the cause behind V1. (`listings/health.py`, `notify.py`) | yes, in the code before the brief | merged (Opus) |
| I3 | **The nightly backup fails open.** `pg_dump … \| gzip > file` runs through a shell, so a failed dump still exits 0, leaves a 20-byte file, is logged as completed, and the rotation then removes a real dump. Seven failed nights and no backup is left. Two reviewers found it independently. (`listings/tasks.py`) | yes | merged (Opus) |
| I4 | When an ad is re-seen "unchanged", every column outside the content hash is frozen: location and its precision, cadastral number, energy class, floors. The write path can also replace a street-level pin with a town fallback. (`listings/store.py`) | from the report | merged 28 Nov (1875f60) |
| I5 | A field the spider failed to read is stored as if the seller removed it. A price that fails to parse writes false price-history rows and wipes the previous price; an empty description blanks the cleaned text. (`pipelines.py`, `store.py`) | mechanism confirmed by the reviewer, how often is unknown | planned, test first |
| I6 | The README tells you to run `seed_listings` on the live database. It writes made-up ads under real source names. | from the report | merged 28 Nov (493d121) |
| I7 | No `EMAIL_TIMEOUT`: an SMTP server that stalls can block a database transaction or a crawl without limit. | plausible | merged 28 Nov (4a8b006) |
| I8 | Smaller: removed-ad detection compares ad addresses as raw strings; `sites.yml` is rewritten in place with no lock. | plausible | merged 28 Nov (493d121) |

**Security and operations**

| # | Finding | Who could use it | Checked | State |
|---|---|---|---|---|
| S1 | **The nightly dumps do not pass your own restore drill.** They are written by `pg_dump` 17.12 (the backend image) from a 16.4 server and start with `\restrict` and `SET transaction_timeout`, which the 16.4 tools reject. | nobody; it is your safety net | I read the header of tonight's dump: 17.12 from 16.4, both lines present. The drill itself refused to run: Docker's disk is too full | planned: pin the client in `backend/Dockerfile` to the server's version, then rebuild. See D17 |
| S2 | The same fail-open backup as I3. | nobody | yes | merged |
| S3 | No origin check on the API's write routes (only the live-browser and sites routes have one). Any web page open in your browser can post to `127.0.0.1:8000`: start paid Claude calls, send the digest, queue scans, rotate the Wi-Fi key. | a web page in your browser, also ad scripts on a portal page | reviewer confirmed for routes with no body | planned (Opus); needs the phone-gateway tests, so it needs power |
| S4 | `ALLOWED_HOSTS = ["*"]` with debug on: a DNS-rebinding page could read and write the whole API, your home point and notes included. | a web page in your browser | plausible | planned, with S3 |
| S5 | The older session browser serves its screen with no password and no origin check. Any page could drive a Chromium that holds your portal logins, while that fallback runs. | a web page, only while the fallback runs | plausible | yours, D18 |
| S6 | The live browser runs Chromium as root without a sandbox on third-party pages, in a container that holds every `.env` secret and write access to `backend/` and `scrapers/`. | a malicious ad page plus a browser bug | plausible | not built: D21 |
| S7 | The photo fetcher follows a redirect to any host, private addresses included. | a malicious ad | code confirmed | merged 28 Nov (e00d1f6) |
| S8 | Server-side fetches in the frontend skip the gateway header; a future page load on a phone-allowed route would run with the Mac's rights. | nobody today | confirmed by the reviewer | fixed 28 Nov (cf267f6) |
| S9 | No `.dockerignore`: every image build copies `backend/backups/*.sql.gz` (your notes, your home point) into an image layer. | nobody today | confirmed by the reviewer | fixed 28 Nov (6964b82) |
| S10 | The phone join link is the cookie itself: it never expires and cannot be taken back from one device. `prod.yml` is unsafe if it is ever used. | someone who once saw the QR | by design | yours |

**Frontend code**

| # | Finding | Checked | State |
|---|---|---|---|
| C1 | The note dialog opens with focus on its close button, not the text field. In triage, typing a note closes it at the first space and the next letters run as decisions. (`lib/ui/Dialog.svelte`, `lib/listings/NoteDialog.svelte`) | plausible, and the existing browser test `test_keys_do_nothing_while_the_note_is_typed` passes, so it needs a repro before anyone touches it | planned, with a browser test first |
| C2 | Every opening of the list or of triage moves the visit clock. Thirty minutes after a visit began, the next opening starts a new visit, and ads you had not looked at yet leave "Nauji" and triage. | reviewer confirmed | yours, D19 |
| C3 | Viewing and reminder dates save on every change. Editing by keyboard sends one request per keystroke in no fixed order, and clearing one part of the date sends an empty value and wipes the booked viewing. (`lib/progress/ViewingFields.svelte`) | plausible | planned, with a browser test first |
| C4 | Unsaved edits on Nustatymai, a filter being edited and Raktažodžiai are thrown away without a word when you leave. | reviewer confirmed | merged 28 Nov (22ca100) |
| C5 | Once Veikla has data on screen it hides every failed refresh, also after your own click on "Atnaujinti". Old state is shown as now. | reviewer confirmed | merged 28 Nov (22ca100) |
| C6 | Address search on the current pages still uses the old client. When the geocoder is down the page says "nerasta, pabandykite tikslesnį adresą". | reviewer confirmed | merged 28 Nov (444f701) |
| C7 | Undo toasts last a fixed 8 seconds, do not pause on hover or focus, and on a phone sit over the bottom bars. | timer confirmed | merged 28 Nov (444f701) |
| C8 | Smaller: a late answer on the ad page can land on the next ad; a failed triage decision stays counted and its retry can resend one you undid; ads seen in the last half second before leaving stay unseen; map pins cannot be reached by keyboard. | mixed | merged 28 Nov (444f701) |

**Scrapers**

| # | Finding | Checked | State |
|---|---|---|---|
| P1 | The 3 second minimum between requests was not a minimum. Scrapy's default spreads each wait over half to one and a half times the delay: 1.5 s on a 3 s source, 5 s on pamario-nt, whose robots.txt asks for 10. | yes: a test failed first (`True is not False`) | merged (my own two-line fix: `RANDOMIZE_DOWNLOAD_DELAY = False`, pinned by the test) |
| P2 | `infostatyba` sets `ROBOTSTXT_OBEY: False` and runs every day. Round 1 removed the same override from aruodas. | yes | yours, D16 |
| P3 | Descriptions keep the broker's name, licence number, web address and "call me" lines; only phones and e-mails are scrubbed (your rule 6). Confirmed for skelbiu and alio; the builder found the same gap in realu, domoplius, capital and aruodas. | yes, in the code | built and tested (7 tests failed on the old code), **held on a branch**: yours, D20 |
| P4 | Plot sizes are parsed by four different number rules. Plots of 10 ha or more are stored a thousand times too small on capital and realu; "x ha" on a house ad a hundred times too small. | yes, in the code; 8 new tests failed on the old code. One part of the claim was wrong: realu's plot pages were read correctly, its house pages were not; "x ha" on a house ad was wrong on alginosnt, pamario-nt and meguvosbustas. No saved page shows a plot of 1000 a or more, so those strings are each site's own number format applied to a bigger value | merged (Opus): one reader, `fields.number` and `fields.plot_ares`, for all 11 listing spiders; "1,000" is read by each site's decimal mark, taken from its saved pages, and is `None` where no page settles it (kretingosskelbimai, aruodas) |
| P5 | Both government spiders (`infostatyba`, `tpdris`) are scheduled but were never checked against the sites: no saved page, no test, guessed selectors, and a key match that can merge different permits into one row. | plausible | yours, D16 |
| P6 | pamario-nt: when the category redirects to its single object the walk never ends, so removed-ad detection can never run for it. | reviewer confirmed | merged 28 Nov (6f80779) |
| P7 | A broken page after page 1, or a pager selector that stops matching, counts as the natural end, so a cut walk is marked complete and removed-ad detection trusts it. | plausible | merged 28 Nov (6f80779) |
| P8 | Disguise beyond D8: the `curl_cffi` handler imitates Chrome's TLS fingerprint with our user agent removed, and the recon browser says it is Chrome 131 on a Mac. `CLAUDE.md` bans fingerprint spoofing in rule 13 and names `curl_cffi` in the stack table. | reviewer confirmed | yours, with D8 |
| P9 | `scrapy crawl test` calls httpbin.org and writes a made-up "Test Listing — Kretinga" into whichever database it is pointed at; in the containers that is the real one, and your rule 8 means it then stays. | reviewer confirmed | planned (switch the spider's write off) |
| P10 | Smaller: skelbiu fetches every card though the card already names its district (9 of 24 fetched only to be skipped); capital never fetches house shares, which four other sources keep as houses; realu ignores its "Statusas" row; aruodas is not built on the shared base; a race in the browser-profile lock. | mixed | planned; house shares are yours |

**Docker's disk.** At 20:16 it had 0.8 GB free, the state that stops your database (D9, a
week ago). My own run had added to it: every worktree gets a dependency cache of several
hundred MB. I removed six unused caches, five of them from worktrees whose branches were
merged days ago, and it has 1.9 GB free now. That is still far under the 5 GB line. The big
items are yours to judge: 28 GB of images (6 GB unused) and 13 GB of build cache.

### Tasks and models

| Task | What | Model | State |
|---|---|---|---|
| R4-D1 | Eight doc fixes | Haiku | merged (cdbb57f); I read the diff |
| R4-B1 | Backend guard rails: A4, A6, half of A8. One mixin on every admin class of the four apps, 30 new tests | Sonnet | merged (d1f49f9); I read the diff |
| R4-B2 | Tooling guard rails: A5, A7, the scraper half of A8. The seed now needs a marker only `wt.sh up` sets; 16 new scraper tests, 6 seed-guard tests | Sonnet | merged (5522b5d); I read the diff |
| R4-M2 | Digest, alerts and similar ads leave out what the list leaves out: A3. 24 new tests, 19 of them failed on the old code | Sonnet | merged (50be1dd); I read the diff |
| R4-P1 | The download delay is a fixed minimum: P1 | me, two lines, test first | merged (cbdbdf6) |
| R4-M1 | Marks and notes on merge: A1, A2, A9. Notes are joined, not replaced; dedup gives every listing of a property the folded mark when it joins them; "new" and the newest sort use the property's first sighting. 17 new tests, each failed first | Opus | merged (c3e7b87); I read the whole diff, as no second model could be started below 40% battery |
| R4-K1 | The nightly backup fails closed: I3. No shell pipeline, the dump is verified before it takes its name, rotation only after a verified dump, a Lithuanian notice on failure. 9 new tests, all failed on the old code | Opus | merged (ddc688a); I read the diff and ran one real dump of a test copy with its exact flags (exit 0, completion marker present) |
| R4-U1 | Triage-flow page fixes: U1, U4, U6, U7, U8, U10, U12, U13, part of U15, plus eleven items from the independent check. 16 new browser tests | Sonnet with the design skill; checked by Opus from screenshots at three widths | merged (b8733a9). On `main` after it: type check 0 errors, browser suite 183 pass |
| R4-U2 | Health pages and the shell: V1 to V6, V8, V10, V11, V13, V14, the shell text in `DESIGN.md` | Sonnet with the design skill; checked by Opus from screenshots at three widths | merged 28 Nov (a1430b8), after your "do all" and my look at the fix-pass screenshots at full size (entry of 08:55 below). Built on branch `worktree-agent-a2dd8881e6d28c309`, 12 commits; the check said merge after three fixes, and all three and seven small ones went in first. The whole browser run this row was waiting for: 300 pass on `main` after the day's last code commit (8a50951) |
| R4-I1 | Scan bookkeeping: I1, I2 and the cause of V1. A crawl that never finished is not the day's scan; a row left running past the source's time limit is closed as interrupted at every catch-up check; catch-up and health are judged per target, the worst target stands for the source and `last_error` names it. No schema or API change. 30 new tests, the expected ones failed first | Opus | merged (4f3c6d7) after you plugged in; I read the whole diff. Suites on `main` after it: backend 3192 passed, 2 skipped |
| R4-P2 | Scraper data: P4 (one number and plot-size reader) and P3 (broker signatures cut from descriptions). 36 new or rewritten scraper tests | Opus | P4 merged (7f9bc8c, 948157f). P3 merged 28 Nov by option (b) of D20, which your "do all" chose: the filter (bfdfb13) with the store's side (ff850be), then four corrections from that day's live scans (27179a7, 5951d20, f0fa43d, 8a50951), and in the evening a fifth, the largest: the filter cut whole lines and with them facts; it now judges by the sentence (b51d938, entries of 19:10 and 21:00). Scrapers on `main` after the fourth: 822 pass, 1 skipped by design. A real broker's name, phone and e-mail in one saved test page are replaced by placeholders on `main` (25e110b); the old page remains in git history, and it is what GitHub still shows until `main` is pushed (entry of 17:15 on 28 Nov). P6 and P7 merged 28 Nov (6f80779) |
| R4-C1 | Frontend input safety: note dialog focus, viewing dates, unsaved-edit guard: C1, C3, C4 (C5 went to R4-U2). I confirmed C3 and C4 in the source; C1 had to be shown by a failing browser test first | Sonnet | merged 28 Nov (22ca100), after your "do all" and an independent Opus audit that said "merge after fixes" (entry of 09:20 below). Built on branch `worktree-agent-ab0dfb9d0820fd63b`, 7 commits. All three were shown by failing browser tests and fixed: typing a note in triage right after opening it left the field empty (4 of 5 tests red); emptying one part of a viewing date sent an empty value, and three key presses sent three saves (8 of 14 red); leaving a changed form asked nothing (9 of 15 red). The whole browser run this row was waiting for: 300 pass on `main` after the day's last code commit (8a50951) |
| R4-S1 | Origin check on every write and a real `ALLOWED_HOSTS`: S3, S4 | Opus | merged 28 Nov (e3fc4c5), after your "do all". Built on branch `worktree-agent-afd10706c6b81aa16`, 2 commits; before the fix a cross-site POST created a row (201). I read the middleware and its 65 tests. Both things this row was waiting for are done (entry of 09:10 below): the suites on `main` (backend 3258 passed right after the merge) and probes against your live app (a foreign Host gets 400, a write from another site 403, a write from the app's own page and from a tool pass). Your live backend knows the Mac's Wi-Fi address, which phones need under the new rule |

**Final state of `main` (c3e7b87, all six fix sets merged):** backend 3162 passed, 2 skipped
(3082 before; 30 + 24 + 9 + 17 new); ruff and format clean; no migration drift; the browser
suite 167 tests pass (161 before, plus the 6 seed-guard tests); scrapers 686 pass, 1 skipped
by design (run at 07ec5dd; no scraper file changed after it). No frontend file changed in
this round, so the baseline type check stands and I did not run the build. I did not take a
scraper baseline before the changes: 669 is the count two agents reported. Your live app
after the merges: health, settings, the admin login and the feed in five view and sort
combinations all answer 200, and the web server's log shows no error.

Model rule, the same as in round 1: Opus where owner data is written or where judgment is
still open, Sonnet once the approach is set, Haiku for exact mechanical edits. Each task has
its own worktree; I read every diff and rerun the suites on `main` before and after a merge.

### Decisions that are yours

- **D11. What the messages leave out.** I am building the list's rule into the digest and the
  alerts: a property you rejected or set aside is not announced, also not when its price
  drops, and the distance limit from your settings applies. If you do want price cuts on
  set-aside (Slėpti) houses, say so: the rule lives in one helper.
- **D12. `.claude/settings.local.json`.** It is in git and pre-approves broad commands,
  among them a byte dump of `.env`. I would untrack it, add it to `.gitignore`, and drop the
  `.env` and `docker volume` lines. It is a permission file, so I did not touch it.
- **D13. `PROTECT` on history.** With A4 the admin can no longer delete. Making the database
  refuse too is two small migrations that change no data. I would do it.
- **D14. The taste calls on the pages** (U2, U3, U9, U11, U14, V12). The biggest is the card:
  the reviewer counts eight actions and would fold some away. You asked for Atmesti and
  Plačiau yourself on 21 Nov, so nothing is removed without you. My pick: keep them, put the
  rarely used three (Lyginti, Pastaba, Nepatinka ši vieta) behind one "Daugiau" button.
- **D15. `BUILD_PLAN.md` and the build commands.** The plan has never been ticked, so
  `/project:next` always answers Phase 0. Either tick what is built or retire the plan.
- **D16. The two government spiders.** `infostatyba` ignores robots.txt and runs daily; both
  it and `tpdris` were never checked against the real sites. Round 1 took the same robots
  override out of aruodas. I would switch both off in the registry until someone has looked
  at the sites and saved a page for a test. I changed nothing: it is a source you chose.
- **D17. Backups you can restore.** Two steps, both yours to start. First free Docker disk
  (D9 again: 1.9 GB free tonight), because the restore drill refuses to run below 5 GB and a
  full disk stops the database. Then `pnpm backup` and `pnpm restore-check` on the file it
  writes: that dump is made inside the 16.4 container, so it restores. The nightly files
  need the client version pinned in `backend/Dockerfile` and one `pnpm start --build`; say
  the word and I prepare that change. Until then a nightly file restores only by hand with
  errors ignored (drop `-v ON_ERROR_STOP=1`; the two rejected lines are harmless).
- **D18. The older session browser** (`docker compose --profile session`). It has no
  password. `pnpm session` no longer uses it. I would retire it.
- **D20. How to roll out the broker-signature scrubbing.** The fix is built: descriptions
  from skelbiu, alio, realu, domoplius, capital and aruodas lose the broker's name, licence
  number, web address and "call me" lines before they are stored (your rule 6). I did not
  merge it, because of what the first scan after it would do to what is already stored: every
  ad whose old description holds a signature would be seen as changed. The store would write
  a "description changed" row into the change log for each (rows that are never deleted, and
  that read as the seller's doing), clear the AI-cleaned text, and send those ads through
  the paid cleanup again. Three ways: (a) accept that once; (b) first teach the store that a
  description which differs only by lines this filter cuts is not a seller's change, then
  merge (my pick: it needs the filter moved where both the backend and the scrapers can use
  it); (c) a one-time command that scrubs the stored descriptions quietly, which you run
  before `pnpm restart`. Until you choose, signatures keep being stored as before. The plot
  size fix has the same effect on a much smaller scale: an ad whose stored size was wrong
  gets one honest-looking "plot size changed" row at its next scan.
- **D19. What a visit is.** Today a new visit starts 30 minutes after the last one began, and
  ads you had not looked at then stop being "Nauji". The alternative: an ad stays new until
  it has been on your screen. I would take the alternative; it is what triage already assumes.

### Execution log

Times in this list are UTC; your clock in Vilnius is two hours ahead.

- 19:42 Start. `main` clean at 2530197, stack up, battery 97%.
- 19:50 Seven code reviewers started. A private copy of the app on seed data, 51 screenshots.
- 19:56 Two page reviewers started on the screenshots. Baseline taken (numbers above).
- 19:58 Docs review back (Haiku). 20:04 tests and tooling review back (Sonnet).
- 20:07 Both page reviews and the review of your layer back (Opus).
- 20:08 Build wave 1 at 62% battery, only from findings already checked: R4-B1, R4-B2, R4-D1.
- 20:11 Build wave 2 at 56%: R4-M1, R4-M2. Page fixes held back: they need the browser checks.
- 20:13 R4-D1 merged after I read its diff.
- 20:14 The last four reviews in. Tonight's nightly dump read: written by pg_dump 17.12 from
  a 16.4 server.
- 20:16 The restore drill refused to run: Docker's disk had 0.8 GB free. Private copy
  stopped, six unused dependency caches removed (five from worktrees merged days ago),
  1.9 GB free.
- 20:17 R4-K1 started at 47% battery. R4-B1, R4-B2, R4-M2 back, diffs read, merged.
- 20:20 Suites on `main` after the merges: all pass (numbers above). R4-P1 written by me
  test-first and merged.
- 20:24 Battery under 40%: no new agents from here. R4-K1 back, diff read, one real dump run
  with its flags, merged.
- 20:27 R4-M1 back, whole diff read, merged. Final run of the backend suite and the browser
  suite on `main` started.
- 20:33 Final run green (numbers under "Tasks and models"). The live app answers 200 on the
  routes the merges touched.
- 20:34 Cleanup. The private copy is down. This round's six worktree folders are removed;
  their branches are merged and kept (`worktree-agent-a2bb8da91183b7eb9`,
  `-afdfc4808d1b4ec01`, `-a464b7ac51db51b22`, `-a3ae830474cd85e0a`, `-a271f35074131f1bf`,
  `-acb825f616cacd7f0`; `git branch -d` each when you like). Five throwaway test databases
  of this round are dropped. Left as I found them: the five older worktrees from earlier
  sessions and their databases.
- Stopped here at 32% battery. Not started: every "planned" row above. The page fixes are
  the largest block, and they are the half of your request this round did not build.
- 21:11 You asked whether it was all done. It was not. The laptop was on power by then, so
  the work went on once the battery read above 40%.
- 21:16 I checked ten findings of the triage-flow page review in the source (all ten hold)
  and started the first page builder (Sonnet, with the design skill). One page builder at a
  time: each needs a private copy of the app, and Docker's disk is still at 1.9 GB.
- 21:20 I1, I2, P3 and P4 confirmed in the code. Two Opus builders started: scan
  bookkeeping, and the scrapers' size parser and contact lines.
- 21:37 R4-I1 back, whole diff read, merged. Two descriptions it made stale are corrected
  (the catch-up comment in `base.py`, the gotcha in `CLAUDE.md`).
- 21:45 The findings of the second page review (settings, health pages, the shell) checked
  in the source: they hold. Its builder starts when the first one is merged and cleaned up.
- 21:51 First page builder back: all outcomes built, 14 new browser tests, 181 pass in its
  copy. Sent to an Opus that did not build it, with the before and after screenshots at
  three widths.
- 22:04 Its verdict: merge after fixes. All nine outcomes hold; one required fix (the new
  note link is 37 px wide on a phone, under the 40 px rule) and ten small ones. All sent
  back to the builder. I read the code diff myself and found nothing more.
- 22:05 Second page builder started (health pages and the shell). Two private copies were
  up together for a while; the disk stayed at 1.8 GB free.
- 22:06 Scraper builder back. I read the new number reader and merged the plot-size half
  onto `main` (scrapers 707 pass). The description half is held: see D20.
- 22:16 The fix pass on the first page batch back: all eleven items done, 183 browser tests
  pass in its copy. I read the fix diff and looked at the after screenshots at full size.
- 22:18 R4-U1 merged. Your live app serves the changed pages (200 on the list, the map and
  triage). Its leftovers are cleaned up; the screenshots are kept in `.shots/r4-ui-a/`.
- 22:19 Third page builder started (forms and dialogs that can lose input).
- 22:25 On `main` after the merge: type check 0 errors, browser suite 183 tests pass.
- 22:43 Second page builder back: all twelve outcomes built, 181 browser tests pass in its
  copy on the second whole run (on the first, six `test_progress` tests failed and then
  passed alone; cause not found, possibly load). Sent to an Opus that did not build it.
- 22:45 Origin-check builder started (Opus): one rule for every write to the API, and a
  real `ALLOWED_HOSTS`.
- 22:57 Verdict on the second page batch: merge after fixes. All ten outcomes hold. Three
  required: the backend's step text still names the old button (and one that no longer
  exists), "Atmesti" dropped to its own line on a phone, and "Tikrinama" turned grey on
  Svetainės. Sent back to the builder with six small ones.
- 23:08 Three private copies up at once, disk at 1.3 GB free. Nothing more started; a
  watcher ran for 90 minutes and the disk never went under 900 MB.
- About 23:15 the Mac went to sleep on battery (you were away). **Everything in flight
  froze where it was, and by your pause rule I started nothing new.** Where each stood:
  - R4-U2 fix pass (branch `worktree-agent-a2dd8881e6d28c309`): five commits from the
    first pass; the fix pass has 19 files changed in its worktree, **not committed yet**.
  - R4-C1, forms and dialogs (branch `worktree-agent-ab0dfb9d0820fd63b`): seven commits,
    nothing uncommitted; it was in its final checks.
  - R4-S1, origin check (branch `worktree-agent-afd10706c6b81aa16`): two commits, nothing
    uncommitted; it was waiting on its browser run.
  None of the three is merged. Their private copies are still up (three, paused with the
  machine). When the Mac wakes they carry on; each merges only after its check, like the
  ones before.
- 28 Nov, 08:00 (10:00 your time). The Mac is awake again, on battery at 46% with about half
  an hour left, and you are away. The origin-check builder reported in the night: built,
  backend 3257 pass and the browser suite 187 pass in its copy, `test_lan` included.
  **I did not merge it.** It is the one change that can lock a real page or your phone out
  (it refuses every write from an unknown origin and every unknown Host), and proving it
  against your live app takes about twenty minutes of heavy work the battery does not have.
  It waits on branch `worktree-agent-afd10706c6b81aa16` (4a5b627, 285b4bd). One thing to
  know before it lands: with it, a phone on the Wi-Fi can mark ads only while the backend
  knows the Mac's Wi-Fi address (`LAN_HOST`, set by `pnpm start` and `pnpm restart`); after
  a plain `docker compose up` a phone could still read, and every mark would be refused.
- 08:03 The two builders still working (health pages fix pass; forms and dialogs) were told
  to commit what is green, stop their private copies and report: your pause rule. The
  origin-check builder's dependency cache and test databases are removed; disk 1.6 GB.
- 08:10 Both stopped with everything committed and their private copies down. The night
  cost them: Docker hung for hours while the Mac slept, runs were left half-finished, and
  neither has a clean whole browser run for its final commit. Their caches and test
  databases are removed (disk 2.0 GB free), the screenshots of the health pages are kept in
  `.shots/r4-ui-b/`. **I stopped here at 43% battery with you away**: the three finished
  branches each need ten to twenty minutes of heavy checking before they may merge, and the
  battery had half an hour.

### Where round 4 stands (28 Nov, 08:10 UTC)

*(A snapshot of that hour, kept as the record. It was overtaken the same day: everything it
lists as "not merged" or "not started" was merged or decided after your "do all". The next
section and the closing table say how each item ended.)*

**On `main`, each with its test and my read of the diff:** the doc fixes; the admin delete
lock and the guard tests; the seed guard and test isolation; the digest and alert rule; the
fail-closed nightly backup; notes and marks on merge; the fixed scraper delay; scan
bookkeeping per target; the one number and plot-size reader; the first page batch
(triage-flow pages). Last suites on `main`: backend 3192 pass, scrapers 707 pass, browser
183 pass, type check 0 errors.

**Built, on branches, not merged** (in the order I would take them when there is power):

1. `worktree-agent-ab0dfb9d0820fd63b`: forms and dialogs that lose input. Needs an
   independent look and a whole browser run.
2. `worktree-agent-a2dd8881e6d28c309`: health pages and the shell. Needs a whole browser
   run on a quiet machine and my look at the fix-pass screenshots.
3. `worktree-agent-afd10706c6b81aa16`: the origin check. Needs the suites on `main` and
   probes against the live app, last, because the other two change pages that write.
4. `worktree-agent-a2a01b4d7602c4afb` (8c00b99, 7b56682): broker signatures cut from
   descriptions. Waits for your choice in D20.

**Open, with a cause still to find:** `test_progress` failed in whole browser runs in two
builders' copies during the night and passed alone and in every run on `main`. It looks
like state left by an earlier test, or by a half-killed run on a machine that had slept. It
needs one deliberate look before the next merge.

**Not started:** the rows still marked "planned" in the tables above (A10 to A13, B1 to B3,
B6 to B8, I4 to I8, P6, P7, P9, S6 to S9, C6 to C8, V7), and everything marked "yours".

Two worktree folders (`agent-ab0dfb9d0820fd63b`, `agent-afd10706c6b81aa16`) are still on
disk because the session holds a lock on them; they are clean and hold nothing the branches
do not.

### 28 Nov, after your "do all" (times UTC; yours are two hours later)

You answered "do all" at 08:50 to three open items: free Docker disk, merge the three built
branches, roll out the signature scrubbing by option (b). The night before you had been told
the planned rows were unbuilt, so I read it as: finish the round. I took in the merge queue,
D20 by option (b) and every row marked "planned". I left as yours: D12 to D19, the real runs
of `reconcile_marks` and of the new description scrub on your database (dry runs only), and
the live browser's move to a sandboxed Chromium (S6, see below).

- 08:51 On mains, 87%. **Docker disk 2.0 GB → 7.5 GB free**: I removed the build cache
  (13 GB; it holds no data) and one image an old agent build had left. No volume and no
  image in use was touched. The price: the next `pnpm start --build` downloads its
  dependencies again.
- 08:52 Found: **the scheduler (`celery_beat`) had stopped at 08:28** with "failed to resolve
  host 'postgres'", the network blink of a wake. Nothing has been scheduled since. It comes
  back with the one restart at the end of this run (see the last entry).
- 08:53 Your Mac sleeps after one idle minute even on mains (`pmset`: `sleep 1`). That is
  what stalled the night's runs. While this run works a `caffeinate` holds it awake; it ends
  by itself.
- 08:55 **Health pages and shell merged** (a1430b8) after I looked at the fix-pass
  screenshots at full size. One change of mine on top: a command now wraps at its spaces;
  it used to break anywhere and cut a flag in half (`--no` / `t-seen-since`).
- 09:04 The first whole browser run on `main` after it: 198 of 200. The two failures were
  new tests of that branch which required the page to scroll more than 100 px to reach a
  needs-attention item. That was true only while the "disk nearly full" notice sat above
  the item, and it sat there in every run the builder made. Fixed in the tests (they check
  that the page scrolled and where the item ends up, not how far), 15540b9.
- 09:10 **Origin check merged** (e3fc4c5) after I read the middleware, its 65 tests, and
  which Host each real caller sends (the dev proxy and the phone gateway both send
  `backend:8000`; pages call `/api` relatively). Probes against your live app the moment it
  reloaded, on a route that does not exist so nothing could change: a foreign Host now gets
  400 (it was answered before), a write from another site 403, a write marked cross-site by
  the browser 403 (both reached the router before); a write from the app's own page and
  from a tool pass. The same through the dev server. On `main`: backend 3258 passed.
- 09:12 A trap for anyone probing your app: **`localhost:5173` can be another project.**
  A dev server of another project (started 11:10 your time by another session) listens on the
  IPv6 side of that port, and `localhost` picks IPv6 first. `http://127.0.0.1:5173` is
  always this app. My earlier "the live /listings page answers 200" lines went through
  `localhost`, so they may have asked the wrong server; redone at `127.0.0.1`: 200.
- 09:15 **Backups you can restore (S1, D17): fixed, and my plan for it was wrong.** I had
  written that the Postgres client must be pinned to version 16 in the backend image. That
  would not have helped: every 2025 release of `pg_dump` writes `\restrict`, and only a
  16.10 server reads it; yours is 16.4. The fix is in the drill instead: `pnpm restore-check`
  and the restore command it prints leave out the three lines only newer tools know (none
  carries data) and say so. I ran the drill on last night's real file first and saw it fail
  ("invalid command \restrict"), then pass: restored without errors, and its row counts
  differ from the live database only in the three tables the scans wrote since 03:23.
  `scripts/test_stack.sh` has the case. No image was rebuilt. (766aa88)
- 09:17 Image builds leave your backups out (S9): neither build folder had a
  `.dockerignore`, so every build copied `backend/backups/` into an image layer. (6964b82)
- 09:18 A miss of mine: I merged the health pages without running the linter; one line was
  105 characters. Fixed (007219a); lint now runs after every merge.
- From 08:55 on, in their own worktrees, each told "failing test first, and 'did not
  reproduce' is a good answer": Opus audits the forms branch (read-only); Opus builds the
  signature rollout; Opus on message delivery (A9, A10, A11, I7); Opus on geocoding and
  small races (A12, A13, I6, I8); Opus on the photo fetcher and Claude call limits (S7,
  A13); Sonnet on tooling (B1 to B3, B6, B8, P9).
- 09:20 The audit of the forms branch: "merge after fixes". All three fixes hold on the main
  paths; the new unsaved-changes guard got two cases wrong (confirming a Back added a
  history entry instead of going back; confirming on an outside link stuck with an error),
  and the date fields could send two saves at once or paint a save onto the next ad. The
  list (two required, eight smaller) went back to its builder.
- 09:28 **A miss of mine, and a rule from it.** The whole browser run on `main` after the
  origin check failed in 49 places, almost all "the API answered 500 with an empty body".
  That is the dev proxy saying the backend was not there: I had edited a backend file (the
  lint fix) and a server hook while the suite ran, and each edit restarts the app under
  test. Nothing is edited in the checkout while a suite runs on it any more; the clean
  rerun is below.
- 09:33 **A page built for a phone fetches with the phone's rights (S8)**, cf267f6. Shown on
  the private copy first: `/search`, asked for the way the phone gateway passes a page on,
  came back with the seeded ads in its HTML; with the fix the backend answers its three
  server-side fetches 401 and the HTML holds none. No page a phone may open does such a
  fetch today, so nothing had leaked.
- 09:35 **Photo fetcher and Claude limits merged** (e00d1f6; S7, A13). The fetcher resolves
  a name once, checks every answer and opens the socket to the checked address, so it can
  never be led to the machine, the Docker network or your router, also not by a redirect
  or by a name that answers differently the second time; each redirect hop gets its own
  robots.txt and its own 3 s pacing; a photo that failed for a passing reason is tried
  again (at most 4 times, 4 hours apart) instead of never. Claude calls have a 120 s limit
  (the library's own is 600 s); a duplicate pair whose question fails three runs in a row
  is left to you as undecided. I read the code and added one range it missed (the old IPv6
  site-local range, which Python calls public; 42a7871).
- 09:40 **Signature rollout merged** (ff850be; P3, D20 by option b). Descriptions lose the
  broker's signature before they are stored, and the store takes a description that
  differs only by those lines for the parser's change: no change-log row, the AI-cleaned
  text kept, no paid cleanup again. Proven on nine signed saved pages (each wrote a
  "description changed" row before, none after). One fix I asked for before merging: a
  line that says who sells ("Parduoda savininkas", "be tarpininkų") is a fact about the
  offer, not a job title, and stays. `manage.py scrub_descriptions --dry-run` covers ads no
  scan sees again; I ran nothing on your database yet.
- 09:44 **Geocoding and small races merged** (493d121; A12, A13, I6, I8). A geocode hit
  from a query that leaves the municipality out counts only within 50 km of it
  (`GEOCODE_FALLBACK_MAX_KM`), also for hits already cached; a catch-up mode of
  `regeocode_listings` finds ads pinned wrong before (it was `--far-pins` at this point and
  became `--wrong-pins` at 10:38, see below). The first mark on an ad can no
  longer collide with the "seen" batch. `sites.yml` is replaced by a rename under a lock,
  never written in place. Removed-ad detection compares links in the stored form.
  `seed_listings` refuses your real database. The keywords list makes 2 queries, not one
  per rule; the two other one-query-per-row places were left (no real saving).
- 09:47 **Message delivery merged** (4a8b006; A9, A10, A11, I7), with no change to the
  data model. A Telegram digest that arrives in part is recorded as what arrived, and the
  hourly retry sends only the rest, as "(tęsinys)"; an ad is never split over two messages.
  The one case nobody can know (Telegram took a part but never answered) counts as
  arrived, so nothing is posted twice. Instant alerts that never went out are now said in
  the next digest ("SKUBŪS PRANEŠIMAI", per filter, counted from rows that already exist).
  A re-post of an old property is not announced as new. E-mail gives up after 15 s.
- 09:50 Started: Opus on what the store freezes or falsely removes (I4, I5); Opus on how a
  scraper's walk ends (P6, P7, P10).
- 09:56 **The clean rerun: the whole browser suite passes on `main`, 206 tests**, with no
  restart of the app under test (I touched nothing while it ran). With it on `main`
  (4a8b006): backend 3437 passed, scrapers 725, lint clean, no migration drift. Your live
  app at `127.0.0.1`: health, the list page, the feed through the dev server and keywords
  all answer 200.
- 09:58 **Tooling merged** (B1, B2, B3, B6, B8, P9). Two tests skipped in every normal run
  and one passed without asserting anything; they now run, and a skip that is not on a
  short named list fails the run. Both hooks read their input from stdin and report so the
  model sees it (they had never fired). `wt.sh` labels what it makes with the checkout's
  path and refuses, naming both folders, when two checkouts would share a database or
  containers; `bash scripts/wt.sh clean` removes a finished checkout's containers, its two
  test databases and its dependency cache, and cannot touch `realestate`, a restored copy
  or a drill's scratch copy. The two slash commands scan once through `pnpm scrape`. The
  `lint` script that called a tool that is not installed is gone. `scrapy crawl test`
  writes nothing. On `main` after it: backend 3444 passed and none skipped, scrapers 732,
  lint clean, type check 0 errors.
- 10:05 **Dry runs on your real database. Nothing was written, and the text of your notes
  was never printed.**
  - `reconcile_marks --dry-run`: 21 fields on 21 listings in 17 groups, every one of them
    "seen" (a copy of a property you have already looked at). No stage, viewing time,
    reminder or note would change.
  - `scrub_descriptions --dry-run`: 2 inactive ads still hold a broker's signature (alio 1,
    skelbiu 1). Counting active ads it is 202 (skelbiu 73, realu 54, alio 27, domoplius 27,
    capital 21); those lose it quietly at their next scan.
  - `regeocode_listings --far-pins --dry-run`: 81 of 328 pinned ads lie more than 50 km
    from the municipality their address names.
- 10:10 **That 81 was too high to believe, so I looked, and it is worse than the review
  thought (A12).** The address parser sends the geocoder bare abbreviations, and the
  geocoder finds *something* for them:
  - `k.` (village) is answered with "Taxiway K" at Šiauliai airport. **70 active ads** from
    villages of Kretinga district (Vydmantai, Jokūbavas, Rubuliai, Kūlupėnai, Padvariai…)
    sit on that taxiway, 133 km from where they are.
  - `m., Kretingos, …` (town) is answered with M. Valančiaus street in Salantai. **50 active
    ads** of Kretinga town are pinned there, 25 km off; this morning's 50 km rule does not
    catch that one.
  - `mstl.` gives a cemetery in Rozalimas, `vs.` a shop in Šiauliai, `km.` a riding trail
    in Anykščiai; a bare "5" or "12" gives a house in Vilnius.
  The ads come from alginosnt, capital and realu. What it means for you: about 120 ads in
  the very area you search are pinned somewhere else, so the map shows them wrong and your
  distance limit leaves them out of the list, the digest and the alerts. The geocoding
  builder has the evidence and is fixing the parser, the geocoder's guard and the catch-up
  command. Moving the pins of your stored ads is a write to your database: I will give you
  the dry-run numbers and do it on your word.
- 10:14 The forms builder finished its fix pass: all ten items, each seen failing first; the
  type check, the build and the whole browser suite (264 tests) pass in its copy. The same
  auditor is reading the changes before I merge.
- 10:18 **Store merged** (1875f60; I4, I5). A field the spider did not read this time keeps
  its stored value and writes nothing: no false price-history row from a price that failed
  to parse, no blanked description. Eleven columns that the hash does not cover (floors,
  building and heating type, energy class, new build, city, municipality, district, address
  key, cadastral number) and the pin now follow a better reading, without a change-log row.
  A pin never gets less precise for the same address. On `main` after it: backend 3493
  passed, scrapers 751, lint clean, no migration drift.
  Gaps the builder named, and what I do with them: (1) on nine spiders "Kaina sutartinė"
  reaches the pipeline as an empty price, exactly like a missed selector, so a price the
  seller really withdraws would now keep the last price; the spiders must pass the price
  text on, which is the next task. (2) A missed "reserved" badge still logs "taip → ne"
  (kept as it was). (3) A municipality-centre fallback carries the same precision label as
  a village hit, so it can replace one; telling them apart needs a new precision value,
  which is a change to the data model and so yours.
- 10:22 The geocoding fix came back: the parser sends place names only ("Kluonalių k."
  becomes "Kluonaliai", a house number stays with its street, a part that is only an
  abbreviation or a number is dropped), the geocoder refuses a query that names no place
  even when an old answer is cached (no cache row is deleted), and `regeocode_listings
  --wrong-pins` sorts the geocoder's pins into junk, stale and far. One refinement went back
  before I merge: a "stale" pin (made by an old spelling of a query) is not known to be
  wrong, so it may only move to an answer at least as precise, never down to a district
  centre.
- 10:25 **Forms and dialogs merged** after the second audit said "merge" and my own read of
  the rewritten guard and date fields. The note dialog opens with focus in the field;
  viewing and reminder dates save once, one after another, never a half-typed or emptied
  value, and a save belongs to the ad it was started for; leaving a changed form asks, and
  a confirmed Back, Forward or outside link really goes there; an explicit "Atšaukti" on a
  form closes it without asking. What that audit left (a stage save that can land on the
  next ad, a repaint while a newer save waits, two weak tests) is in the last frontend
  batch, started now with Sonnet: late answers, undo toasts, a failed triage decision,
  "seen" lost on leaving, the settings switches, address search, two map timing bugs, and
  two flows nobody tested (a failed save; the instant-alert switch).
- 10:27 The scraper-walks branch came back (P6, P7, P10), all five findings shown first:
  pamario-nt's walk now ends (its removed ads can be detected for the first time); a walk
  counts as complete only when a page itself says it is the last (a pager, a result count),
  not when a page merely brings nothing new; skelbiu stops fetching cards that name a place
  outside the area (9 of 24 on the saved page); realu passes its status row on; and the
  browser-profile lock, where the builder got up to six processes holding one profile at
  once, can no longer be held twice. **One part I did not take as built:** with the new
  rule skelbiu and alio would never be complete, because no saved page of theirs shows
  where their list ends, so ads those two portals remove would have stayed active in your
  list for ever. I sent it back: those two keep today's rule (the end is inferred) until a
  last page of each is saved; the other seven sources get the stricter rule. The same
  builder also closes the store's gap: every spider hands on what the page said about the
  price when it read no number, so "Kaina sutartinė" is told from a missed selector.
- 10:34 The whole browser suite on `main` with the forms branch in: **266 tests pass**, the
  type check has 0 errors and the build is done; no restart of the app under test.
- 10:38 **Geocoder fix merged** (262adba). On `main`: backend 3566 passed, scrapers 751,
  lint clean, no migration drift. Its dry run on your real database, nothing written:
  **of 514 active ads, 143 sit on a pin made by a query that names no place** ("junk"), and
  10 on a pin made by an old spelling of a query ("stale"; these may well be right and
  only move to an answer at least as precise). From now on new ads are geocoded by place
  name only. The 143 stored ones keep their wrong pin until
  `manage.py regeocode_listings --wrong-pins` runs for real, because the store now (rightly)
  refuses to swap a stored pin for a less precise one. That run is a write to your
  database, so it waits for your word.
- 10:39 A fresh backup of your real database, `backups/realestate_20261128_123907.dump`,
  and the restore drill on it: counts match in all 52 tables. (The drill restores into a
  scratch database and drops only that.)
- 10:46 **Scraper walks merged** (6f80779; P6, P7, P10 and the store's price gap). As
  described at 10:27, with the two things I asked for: skelbiu and alio keep the inferred
  end of their lists, flagged in the code and in the crawl log, and every listing spider
  now hands on what its price place says when it holds no number, so the pipeline can tell
  "Kaina sutartinė" from a selector that missed. On `main`: scrapers 820 pass, backend
  3566, lint clean, no migration drift. What nobody could settle from saved pages, said
  plainly: no saved page of any portal shows a negotiable price (the tests rewrite a saved
  page); domoplius has no text beside its price, so it cannot say "negotiable";
  meguvosbustas shows "0 €", which is treated as unread (the last price stays); and the
  last-page shape of meguvosbustas, kretingosskelbimai and alginosnt is inferred from their
  first page. The first real scans after the restart are the test of that; I watch them
  below.
- 10:50 **The scheduler is back and the workers run today's code.** No scan and no worker
  task was running. I restarted the three worker containers (`celery_worker`,
  `scraper_worker`, `live_browser`) and started the stopped `celery_beat`; the database,
  Redis and the web servers were not touched (a full `pnpm restart` takes the database down
  for a moment, and a builder was still testing against it).
  **A slip of mine, fixed within two minutes:** I used plain `docker compose up -d
  celery_beat` for that, and compose recreated the backend container as well, without the
  Mac's Wi-Fi address (`LAN_HOST`), which a phone needs under the new origin rule. Your own
  gotcha in `CLAUDE.md` says exactly this. I saw it in the container list, ran `pnpm start`
  (it sets the address; nothing was rebuilt, no migration was pending) and checked that the
  backend carries the address again.
  At its start the scheduler sent what was due: the scans of capital, meguvosbustas,
  pamario-nt, alginosnt and kretingosskelbimai, the daily digest check, the dedup run, photo
  hashing, the daily re-geocode of city-level pins, classification and description cleanup.
  These are your app's own scheduled jobs, now on the merged code.
- 10:56 to 11:20 **Your app was down for 24 minutes, and that is on me.** At 10:56:43
  (12:56 your time) Docker Desktop's backend crashed: its monitor log ends in a crash dump
  at that second, the VM's console log stops there, and from then on `docker ps` and every
  published port hung. What I had set up: the restart released every overdue job at once
  (five scans, dedup, photo hashing, the re-geocode, classification, the digest check)
  while a builder was running a browser suite against its private copy, on a Docker VM
  with 2 CPUs, 8 GB and no swap. Docker's own log shows that VM had already killed
  processes for memory at 23:13 last night and at 06:28 this morning; the second is the
  very second your scheduler died, so that outage was memory too, not a network blink as I
  wrote above. I noticed at 11:12, when a one-line database query did not come back.
  Recovery: I quit Docker Desktop (it did not exit by itself, so I stopped its backend
  process), started it again, and ran `pnpm start`. At 11:20 everything was running
  again. Checks afterwards:
  - Postgres did a normal crash recovery ("not properly shut down; automatic recovery",
    then "ready to accept connections"), and so did the geocoder's database; the geocoder
    answers and did not start a re-import.
  - Against the backup taken at 10:39, no table lost a row: every count is the same or
    higher (one new ad, three scan runs, the dedup run's pairs and groups, 50 AI
    evaluations).
  - Health, the list page and the feed answer 200 at `127.0.0.1`; the backend has the
    Wi-Fi address; no migration is pending.
  - The alio scan that was running when Docker died is the case this morning's bookkeeping
    fix was written for (a row left "running" is closed as interrupted at the next check
    and scanned again).
  Other projects' containers on this Mac were stopped by that restart as well; those with
  no restart policy stay stopped until you start them.
  What I changed in how I work: after a restart that releases a backlog, nothing else heavy
  runs here until it has drained, and agents use Docker one at a time. What I would change
  on the machine, and it is yours to decide: give Docker's VM swap (it has 0 MB) or more
  memory; 8 GB with a geocoder, two databases, three workers and a headed browser leaves
  no room. (Measured at 11:36: the containers hold 5.5 of 7.75 GB with one browser suite
  running; your app takes 2.7 GB of that and another project's Supabase stack 1.75 GB.)
- 11:40 **The first real scans on today's code, read from your database** (times yours):

  | Scan | Result | Walk complete | Found / new / updated / unchanged / dropped |
  |---|---|---|---|
  | domoplius houses 12:51 | ok | yes | 40 / 1 / 10 / 29 / 0 |
  | domoplius plots 12:53 | ok | yes | 24 / 0 / 7 / 17 / 0 |
  | skelbiu houses 13:22 | ok | yes (inferred end, as decided) | 96 / 0 / 57 / 39 / 0 |
  | meguvosbustas houses 13:36 | ok | yes | 7 / 0 / 2 / 5 / 0 |
  | meguvosbustas plots 13:37 | ok | yes | 7 / 0 / 5 / 2 / 0 |

  No worker logged an error. So the stricter "last page" rule works on domoplius and on
  meguvosbustas (one of the three whose last page was only inferred), skelbiu stays
  complete, and the 57 skelbiu ads that lost a broker's signature were rewritten quietly.
  The duplicate check, on its first run since the plot sizes were corrected, joined 29 new
  groups: 23 of plots (47 ads) and 6 of houses (12 ads), each across two or three portals.
  That is what the plot-size fix was for, but they are new merges: `/duplicates` lists them
  and can split one.
- 11:44 **A leak in the new description rule, caught on those scans, and what it cost.**
  The scans wrote four "description changed" rows. One is a real edit (an alio seller
  changed the renovation year and the area). **Three are false**: change-log rows 22 and 23
  (alio) and 24 (skelbiu) record a scrubbing leftover as the seller's change (a stray ",.",
  a full stop at the end, and "telefonu Nr." left after the number was cut). They are in
  your change log now and, by your rule that nothing is deleted, they stay unless you
  remove them yourself. Against that: about 66 ads were rewritten quietly, which without
  option (b) would have been 66 such rows. I paused the scan worker at once
  (`scraper_worker` stopped; scans wait and nothing is lost) so that alio, capital and
  realu are not rescanned before the rule is tightened, and sent the three shapes to the
  builder of that rule.
- 11:50 The rule is tightened and merged (27179a7): when the stored text and the new one
  have the same words and differ in punctuation only where a piece was cut or after the
  last word, it is the parser's change; a contact cue left with "Nr." or "numeriu" counts
  as a cut contact line. A punctuation change anywhere else, or a changed word, still logs
  (tested with a real edit next to a leftover). Listings tests 1651 pass, lint clean. The
  scan worker runs again; I read every change-log row the next scans write.
  One thing that rule does not solve, seen in row 23: a broker's role and name at the end
  of a longer line ("…; Pardavimų vadovė <name>") survive the filter. No saved page has
  that shape, so no safe rule could be derived; it needs that alio page saved first.
- 12:03 More real scans, and two more things they showed (times yours):

  | Scan | Result | Walk complete | Found / new / updated / unchanged / dropped |
  |---|---|---|---|
  | pamario-nt houses 13:43 | ok | **yes, for the first time** | 1 / 0 / 0 / 1 / 0 |
  | pamario-nt plots 13:44 | empty (no plots listed) | no, as before | 0 |
  | alginosnt houses and plots 13:52 | ok | yes | 3 and 1 |
  | capital plots 13:55 | ok | **no** | 15 / 0 / 11 / 4 / 0 |
  | kretingosskelbimai houses 13:56 | ok | yes | 9 / 0 / 0 / 9 / 0 |

  - **capital stopped being complete.** Its new rule ends a walk when the page's result count
    is reached. On the live site it was not: 15 cards walked, the count never confirmed
    them, the next page brought nothing new, and the walk ended "failed"; yesterday the
    same walk counted as complete. A scan that is never complete never detects removed ads.
    Fixed by me, tests first (6aa4d2a): capital keeps the count and otherwise infers the
    end, as before, like skelbiu and alio. Why the count did not match needs a saved page
    of that live list. Scrapers 820 pass.
  - **A fourth false row, id 25 (alio), of a different kind.** The page says "Parduoda
    savininkas, tel. <number>". The filter cut the whole line as a contact line, so the
    fact that the owner sells went with it, and the store logged the difference. Scan
    worker paused again; the rule's builder is making a line that says who sells keep the
    fact and lose only the contact. 11 capital ads were rewritten quietly in the same hour.
- 12:10 That fix merged (5951d20): a line that names the owner and has a selling verb keeps
  the fact and loses only the number and the words that introduced it. Listings tests
  1,656 pass, scrapers 820.
- 12:10 to 14:03 **My mistake: the scan worker stayed off for two hours, and I told you
  twice that scans were running.** I restarted it from a watcher script that held the
  compose command in a shell variable; zsh does not split such a variable into words, so
  every command in the watcher failed, the worker never started, and I did not read the
  watcher's output before reporting. (A usage limit then cut my session for 100 minutes,
  so nobody noticed.) Nothing was lost: the app queued the missed scans (alio, capital
  houses, skelbiu). Since then a start is followed by reading the container's state, and
  a watcher's output is read before its result is reported.
- 14:04 Worker started and verified ("running, up 13 seconds"). **capital houses: ok and
  complete**, the first complete capital walk today, so the fix of 12:03 holds on the
  real site: 12 found, 10 rewritten quietly, 2 unchanged. One new row, id 26: a capital
  house went from not reserved to reserved. I take it for real: the code that reads that
  label is a week old, and capital's other reserved house logged nothing.
- 14:06 The queue emptied by itself: the catch-up had queued alio and capital six times
  each while the worker was off, and every duplicate skipped itself ("scanned since the
  catch-up was queued"). alio's scan was cut short a third time today (my watcher stopped
  the worker to let me read row 26). The app retries it once its row passes the one-hour
  limit, at about 15:10 (17:10 yours).
- 14:07 **The last frontend batch merged (444f701)**, after its audit ("merge after
  fixes"), the five fixes (29dc8e9: a triage retry that lands while Back is pressed is
  undone on the server; the digest card says "„Peržiūrėti“ ir „Siųsti dabar“ veikia iš
  karto"; Alt+Z stays out of text fields; DESIGN.md says what the toasts do; two test
  waits) and my read of the whole diff. On main after the merge: type check 0 errors,
  build done, search tests 316 pass, **whole backend suite 3,581 pass**, lint clean, no
  migration drift. One over-long line in a new test fixed (0e3fc8f). The builder's whole
  browser suite passed on the branch (300 tests).
- 14:20 **The class behind all four false rows, and a decision.** The page side cuts a
  line when it has a number next to a contact word; the stored text holds what the scrub
  left of that line, and the scrub removes the label with the number ("Daugiau
  informacijos tel. <number>" was stored as "Daugiau informacijos"). No rule can know such
  a leftover for a contact line, so each new wording is one more false row. alio (three of
  the four rows) and realu (54 ads with signatures, one-paragraph texts) have not had a
  full scan on this rule yet. Instead of one shape at a time: for a week (until 5 Dec, a
  setting) a description that only lost a few short runs of words, with nothing added or
  replaced, is rewritten without a row. Cost: a seller who only deletes a short line in
  that week is not logged. The builder has it; the worker is held from 17:01 your time
  until it is loaded, and a timer starts the worker again by 18:20 whatever happens.
- 14:28 **That rule merged (f0fa43d), after my read.** `signature.only_short_cuts` compares
  words only (punctuation and spacing never count): true when the new text is the stored
  one with runs of words deleted, each run at most 25 words (the longest line the filter
  cuts whole on the saved pages has 18) and all of them at most half the text. Anything
  added, replaced or moved is logged as before, and so is a text that loses everything.
  `SIGNATURE_ROLLOUT_QUIET_UNTIL` (default 5 Dec; empty switches it off) ends it. It can
  only err toward logging: it never hides a text that gained or changed a word. Proof on
  real text: every saved detail page of the nine spiders (22 pages, 753 lines) with three
  made-up contact lines at three places, stored both old ways, against today's reading:
  396 cases, no row. Listings tests 1,666 pass, scrapers 822, lint clean. CLAUDE.md has
  the rule as a known gotcha.
- 14:38 **The suites on the final code** (f0fa43d; later commits are documents only):
  whole backend **3,591 pass**, none skipped; scrapers **822 pass** (the one allowed skip);
  the whole browser suite **300 pass** in 498 s, run on main after the last merge; type
  check 0 errors and build done (at 444f701, no frontend change since); lint clean; the
  migrations are in step with the models.
- 14:39 **One restart** with `pnpm restart`, 29 seconds, with nothing else running. After
  it: all eleven containers up; the phone-sharing address reached the backend; the list,
  the settings and the pages answer 200 at `127.0.0.1`; a write from another site's page
  gets 403 and an unknown Host 400; the geocoder answers; the scan worker reports the new
  rule ("quiet until 2026-12-05"). The hold timer ended without stopping anything.
- 14:40 **Backup and drill:** `backups/realestate_20261128_164023.dump` (1.31 MB) restored
  into a scratch database: counts match in all 52 tables; only the scratch copy was
  dropped. Docker's disk: 7.2 GB free of 46.9.
- 14:41 **Cleanup.** Eight worktree folders of this round removed, each after the
  project's own `wt.sh clean` dropped its test databases and volume; the branches stay.
  Three folders of this round remain, with nothing of theirs left in Postgres or Docker:
  `agent-a1b406b7f4c6e87e7` (this session runs inside it), `agent-ab0dfb9d0820fd63b` and
  `agent-afd10706c6b81aa16` (locked by the agent tool while this session lives). The five
  older folders (26 Nov) and their databases are yours and untouched.
- 15:08 **alio's first full scan on the final rule (17:06 to 17:08 yours), started by the
  app's own catch-up: ok and complete.** 37 found, 13 rewritten, 24 unchanged, none
  dropped, no worker error. **One new row, id 27, the one announced above:** ad 189 got
  "Parduoda savininkas" back at the end of its text. The other 12 rewritten ads logged
  nothing. alio wrote three of the four false rows earlier today, so this is the live
  evidence that the cause is closed there.
- 15:10 **Where every source stands.** First scan on today's filter done: domoplius,
  skelbiu, alio, capital, meguvosbustas, pamario-nt, alginosnt, kretingosskelbimai (every
  target each has). **Not yet: realu, 217 active ads, houses and plots.** Its last scans
  were this morning at 08:00 and 09:41, before the filter; the next is tomorrow at 07:10,
  with nobody watching. The rule was proven on realu's saved pages, never on its live
  ones. capital's plots read "not complete" once more in the list (the 13:55 scan ran
  before its fix); tomorrow's scan is the first on the fixed code.
- 15:15 **A trap found before you could step into it, and fixed (8a50951).** I asked,
  read-only, what the next scans will do to the texts stored today, with this morning's
  12:39 backup restored into a scratch database of its own (dropped afterwards). Two
  questions. *Will another ad get a "Parduoda savininkas" line back, as ad 189 did?* None
  will. *What if you ran `scrub_descriptions --all`?* On 37 active ads (skelbiu 24,
  domoplius 11, alio 1, capital 1) the next scan would have logged a false change: the
  command reads a line such as "Visą platesnę informaciją suteiksiu telefonu." as what the
  scrub left of a contact line and cuts it; the page has no number there, so the scan keeps
  the line and would have put it back as "added". Fix, tests first (two failed): two
  descriptions that are equal once the filter has read both are no change, whichever text
  has the piece. The same simulation after the fix: 0 of 37. This rule is permanent, not
  part of the rollout week. The scan worker and the live browser were restarted, idle, to
  load it, and the worker was asked whether it has it.
- 15:20 **The final rule replayed on today's real rewrites.** For each of the 120 active
  ads whose text changed today (alio 25, capital 21, domoplius 17, skelbiu 57): the text
  from the 12:39 backup against the text stored now, through the store's own comparison.
  119 are quiet, the ads of rows 22 to 25 among them. The one still logged is ad 198, whose
  text its seller really changed today ("renovuotas 2010" became "2021"): that is row 21,
  written at 12:56. On your real data the final rule logs the one true edit and nothing
  else.
- 15:30 **End state.** Suites on the last code commit (8a50951): whole backend 3,595 pass,
  none skipped; scrapers 822 (the one allowed skip); the whole browser suite 300 pass in
  512 s, run after that commit; type check 0 errors and build done (at 444f701, no
  frontend change since); lint clean; migrations in step. Nothing is pushed: `main` is
  about 170 commits ahead of origin. All eleven containers run the final code (the scan worker
  and the live browser since 17:20 your time, the rest since 16:39); the app answers at
  `127.0.0.1`; no private copy of the app is left running; no scan is queued or running
  and no needs-attention item is open. Change-log rows written since the merged code
  started running at 12:51 your time: 21 real (a seller's edit), 22 to 25 false (the
  cause is fixed), 26 real, 27 the announced echo of 25. (Rows 19 and 20 are from the
  morning's realu scans on the old code: a photo count and a reserved flag.)
- 15:58 **You asked me to merge everything. Everything already is: all work is on
  `main`.** I checked every branch. Of 49 local branch names, 43 are fully merged, and no
  remote branch has anything `main` lacks. Five names are not ancestors of `main`, yet
  their content is on it, in its final form:
  - `worktree-agent-a2a01b4d7602c4afb` (night of 27 Nov, the scrapers' number reader and
    the first signature filter): three of its four commits are on `main` as identical
    patches, the fourth as its rebased copy (bfdfb13).
  - `worktree-agent-a388fe9f08ec2bc11`, `-ae284e1b83c397c84`, `-ae2d8487a8b809c88`
    (16 Nov): the "Dedup on Jev" commit, on `main` as an identical patch; two of them add
    an empty checkpoint commit ("no spider code written yet").
  - `worktree-agent-a9a61c9f8b7478664` (16 Nov): a work-in-progress checkpoint of
    ScrapeRun v2. Its finished version (08167cf, `origin/t7-scraperun-v2`) is merged, and
    all eight files it added are on `main`.
  I computed the merge of each without touching a file: all five only conflict with the
  final versions of the same files, so I merged none, and I deleted none (that is yours).
  Not done, because "merge" is not "push": `main` is still only on this Mac.
- 17:05 **You asked again whether all is done and all is merged. Yes; what was wrong was
  this file.** Read again from git and the running app: `main` clean, 49 branch names, the
  same 43 merged and the same five stale ones, no branch on GitHub with anything `main`
  lacks; 11 containers up, no scan queued or running, no needs-attention item, the newest
  change row still 27. But four rows of the round-4 table (R4-U2, R4-P2, R4-C1, R4-S1)
  still read "built, not merged", as I wrote them at 08:10 before your "do all", and the
  08:10 snapshot below them said the same with no word that it was overtaken. All four were
  merged that morning (a1430b8, ff850be, 22ca100, e3fc4c5). The rows now say so with what
  each was waiting for, the snapshot is marked as overtaken, and the D1 note of 21 Nov
  names its merge. My mistake: I rewrote the "planned" cells and the closing sections and
  never read these four again.
- 17:15 **Before a push: your repository on GitHub is public, so I read what a push would
  publish.** `gh` answers `PUBLIC`, last pushed 27 Nov. The unpushed commits (251 files,
  18 169 lines added) add no `.env`, dump, key, screenshot or other binary file; nothing
  shaped like a token; no address of this Mac (compared by count, never printed) and no
  path with your user folder; every e-mail they add is on an example domain and every
  phone number is made up; the home-network addresses in two test files are textbook
  examples (`192.168.1.x`, `10.0.0.x`) and the other addresses in the photo fetcher's
  tests are reserved blocks. I also read both ends as whole trees, with every Lithuanian
  number shape and scrambled e-mails included: **GitHub today shows one real broker's
  mobile number and e-mail, in one saved realu page; `main` shows none.** A push replaces
  that page with its placeholder version; the old one stays in history (D32). The four
  scripts are read-only and print counts and file names, never a real number, e-mail or
  address.
- 18:02 **You asked a fourth time, and my last two answers were too round.** Merged: yes,
  all of it (read again: nothing changed). Done: one review row was never built, U5, the
  map building its own query. I had parked it as your decision (D31) and written "all done"
  beside it. Reading the code again changed my view: the map's API route already takes the
  list's filters, so the rule breach needs no page decision. One shared mapping in
  `query.ts`, the map honours the list's parameter names, its old names keep working, and a
  map narrowed by a filter it has no control for says so. That is inside your "do all", so
  a Sonnet builder started on it at 18:12 in its own worktree. An Opus that did not build
  it checks the diff and the screenshots at three widths; I read the diff and rerun the
  suites on `main` before it merges. Held out and still yours (D31, now narrower): a link
  from the list to the map, and filter controls on the map.
- 18:33 **You answered: push yes, catch-ups yes, realu scan yes.** What I did, in order:
  - **A backup first:** `backups/realestate_20261128_203812.dump`, proven by the restore
    drill (counts match in all 52 tables; the scratch copy dropped).
  - **Wrong pins:** 137 today (133 made by a query that named no place, 4 by an old
    spelling of a query). The run moved 131, found 2 already where they belong, kept 2
    old-spelling pins it cannot better, and left 2 that nothing answers. A dry run after it
    lists those last 4 and no other. Measured against the backup copy: 122 of the 131 are
    realu ads. They had sat on 10 points (70 on one, 45 on another), a median of 124 km
    from where they are now, the farthest 289 km. Now they are on 51 points: 14 at street
    level, 117 as approximate pins at their settlement or municipality, which the map
    draws as "exact place unknown" and the daily job asks about again. **A correction:** I
    told you these ads were left out of the list, the digest and the alerts by your
    distance limit. They were not. No home point and no limit are set, and the list holds
    425 properties before and after. What was wrong, and is right now, is the map.
  - **Marks:** "seen" written on 21 listings in 17 merged groups (mark rows 176 to 189).
    Favourites (4), hidden (2), stages (59) and notes (none) are as they were. A dry run
    after it finds nothing left.
  - **Old descriptions:** 3 ads no scan sees again (alio 2, skelbiu 1; one more than this
    afternoon) lost their signature lines, 422 characters in all. No change-log row was
    written. A dry run after it finds 0.
  - **realu:** queued at 18:43 through the app's own task, both targets with the
    registry's ten pages: the scan tomorrow's schedule would run. A watcher of mine only
    reads. The result is in the next entry.
  - **A slip of mine, undone:** to compare the pins I ran `create extension dblink` on your
    live database. It was not in the backup copy and nothing depended on it; I dropped it
    two minutes later and the list of extensions is what it was. The comparison was then
    made from Python over two read-only connections, and my scratch copy
    (`nt_pins_check_20261128`) is dropped.
  - **Push: not yet.** The unpushed log named two of your other projects, one line each. I
    reworded both lines (5789952), but the old wording is in the history a push publishes.
    That is yours to decide, so I asked before pushing.
- 18:55 **realu's first scan on the new rule, read.** Both targets closed complete: houses
  20:43 to 20:49 your time (102 found, 22 updated, 1 dropped), plots to 20:55 (101 found, 2
  new, 41 updated). realu has 218 active ads now: two new plots, one house switched off. 50
  stored descriptions changed. Replayed through the store's rule against the backup copy,
  49 are quiet and one was logged: row 28, ad 465.
- 19:10 **Row 28 is false, and it showed a real defect in the description filter.** The
  seller of ad 465 changed nothing. The filter cut the sentence saying the neighbouring
  plots can be bought too (1.6188 ha), because it ends "susisiekite, aptarsime galimybes!".
  The rule cuts every whole line that holds a call-me word (kreiptis, skambinkite,
  susisiekite, teiraukitės), and on a real page such a line can be a factual sentence or a
  whole paragraph. So I read every run of words the filter cut today, in all 173 ads whose
  text changed (the morning backup against the live text). Signatures, contact lines and
  agency pitches are almost all of it, as meant. But six more ads lost facts, and no row
  showed it, because the store takes whatever the filter cuts for the parser's change:
  - ad 263: a 233-word paragraph. It opens "SKAMBINKIT, DERĖKIMĖS…" and then describes the
    homestead: fruit trees, outbuildings, the well, the renovation.
  - ad 356: its utilities line. "Reikia kreiptis į Kretingos savivaldybę" is about the
    municipality, not about calling the seller.
  - ads 493 and 391: "Namas bus priduotas 100 proc."
  - ad 239: that the price is negotiable and that the owner sells.
  - ad 465: the neighbouring plots, above.
  The three inactive ads cleaned tonight lost signature lines only. **What is being done:**
  an Opus builder fixes the rule test-first on those real sentences. A call-me is judged
  by the sentence, a fact that happens to hold such a word stays, and no contact or
  person's name comes back. The store gets one more rollout rule, so the text that returns
  at the next scan is not logged as the seller's change. I read the diff, replay it on the
  day's 173 real pairs and run the suites before it merges; then the scan worker restarts,
  and tomorrow morning's scans put the facts back. Until then those seven ads show a
  shorter description here; the original ad behind each link is whole.
- 19:25 **The map row (U5) is merged** (faaafad). Sonnet built it in its own worktree. An
  Opus that did not build it read the diff and the screenshots at three widths and said
  "merge after fixes": with both types ticked the map would have shown more than the list;
  a click on an option already selected reloaded the pins and closed the open ad; focus
  was lost after "Valyti"; a mistyped type narrowed the map silently. My own read added
  one: the new redirect read `url.hash` inside `load`, which SvelteKit forbids in the dev
  server, so a link inside the app to such an address would have shown an error page. All
  five went back to the builder, each shown by a failing test first. I read the fix pass,
  ran the branch at its final commit myself (the map's 30 browser tests and the type
  check), merged, and probed your live app: `/map` answers, `/map?types=plot` is rewritten
  to `/map?type=plot`, the list and triage answer, the dev server shows no error.
- 19:38 On `main` after it: type check 0 errors, build done, and the whole browser suite
  ran 320 tests with one error. The error was in the setup of an older camera test, not in
  the app: it paused the page's clock "10 ms from now", and on a busy machine (the filter
  builder's tests ran beside it) the command arrived later than that. The test now takes
  the instant from the page's own clock and tries again (b64cd4d). After that it ran clean
  five times alone, and the whole map file ran clean (30 tests). A whole run with no error
  is still owed; it comes after the filter fix merges, on the final code.
- 20:31 **Docker's virtual machine crashed again and your app was down for 11 minutes**
  (22:31 to 22:42 your time). Docker's own log says its Linux kernel crashed, the same
  kind of stop as at midday. You were away, so I brought it back as I did then: Docker
  Desktop sat on its crash dialog (its two buttons are "Quit" and "Reset to factory
  defaults"; the second would erase every volume and is never an option), I asked the app
  to quit, started it again and ran `pnpm start`. After it: 11 containers up, list, map,
  triage and API answer, Postgres ran its automatic recovery and is ready, and the row
  counts are what they were (521 ads, 28 change rows, 115 scans) or higher (marks: the
  duplicate check joined listings after the realu scan). No scan and no write of mine was
  in flight. What was running: a builder's test runs and a read-only scan of mine. For the
  rest of the night I ran one Docker job at a time. The lasting fix is item 2 below.
- 21:00 **The description filter fix is merged** (b51d938), after three passes and my own
  checks of each. The rule now:
  - A call-me and a contact are judged by the **sentence**, not the line. A paragraph that
    also holds "skambinkite" or a phone number loses that sentence only. "Kaina derinama,
    skambinkite." stays, because real content comes before the call-me and nobody is named.
  - A sentence that names a person, a job title, an agency or a contact still goes whole,
    whatever fact it holds: no contact and no name is stored, even at the cost of a fact.
  - Older gaps closed on the way, found by scanning all 521 stored descriptions: a phone
    number typed "0+370…" or "06…" that the scrub missed (one ad had one stored), "Telefonu :"
    as a contact label, "vadovas / vadovė" as a job title, and a name on the line *under* a
    job title, also in capital letters. The next scan cuts those lines; no write to your
    data was needed.
  - The text that comes back at the next scan logs no "description changed". For a call-me
    sentence the filter now keeps, until 5 Dec; for whole lines, only until 30 Nov
    (`SIGNATURE_RETIRED_LINES_QUIET_UNTIL`), because a line a seller adds looks the same.
  What I checked myself, not from the builder's word: 25 page-shaped lines through the
  filter; the day's 173 real before-and-after texts through the store's own comparison in
  both directions (the first scan logs nothing; of the returns one row is a seller's real
  edit, ad 198, and one is a known false row to come, ad 468, a slogan in a text with no
  line breaks); all six ads get their facts back (ad 263 from 92 words to 320); no text the
  filter keeps holds an e-mail or a phone number; its own tests and the saved-pages proof,
  which now also appends a contact to an existing line (384 more cases). The first version
  the builder handed back failed my probes (a paragraph with a phone number was still cut
  whole) and went back twice.
- 21:10 **Every suite on the final code, then one restart.** On `main` after the filter
  merge: backend 3664 passed; the scrapers' suite had one failure, in a test from before
  this round. It caught a slip the builder's own test files had not: an e-mail address
  with "agent" in it ("agent@…") made a short factual line look like a job title, and the
  line went whole. I fixed it from that failing test and one more of my own (8c2b6ea: a
  job-title word inside an e-mail or web address is no job title). After it, on 8c2b6ea:
  backend 3665 passed, scrapers 823 pass with the one skip by design, lint and format
  clean, no migration drift, and my replay of the 173 real texts unchanged. The whole
  browser suite ran 320 tests with no failure (at b51d938; only the filter's job-title
  check changed after it, which that suite does not run), type check 0 errors.
  `pnpm restart` at 23:06 your time: I checked inside the scan worker and the live browser
  that both load the new filter, with its two dates (5 Dec, 30 Nov). 11 containers up,
  pages answer, a write from a foreign site is refused. A backup taken after the restart,
  `backups/realestate_20261128_230711.dump`, passes the restore drill (counts match in all
  52 tables). Left clean: no private copy running, my scratch databases dropped, the two
  builders' worktrees and their throwaway databases removed (their branches are merged
  and stay). **What no test can show is the first live scan on this rule: that is the
  morning of 29 Nov, from 06:00.** The seven ads get their facts back then, ad 468 logs
  its one known false row, and the stored phone number and names leave.
- 22:25 **Pushed, by you.** At 00:17 on 29 Nov your time you pushed `main` yourself:
  GitHub's `main` is this Mac's `main` (a771a10), 199 commits newer than before. Only
  `main` moved; GitHub's 16 older branches are as they were, and it has no tags. I then
  read what the push made public, every line the 199 commits added and every current
  file: no key, no `.env`, no path or network address of this Mac, no real phone number
  (the number shapes found are made-up test values), no real e-mail address, no dump or
  backup. Two things are readable in history only, as you were told before you pushed:
  one old version of this log that names two of your other projects, and the saved page
  with a broker's contact (D32).
  You asked two more things. The agent "build-ui-manage" is not working: it built R4-U2
  (health pages and the shell, merged in a1430b8 at 10:55 your time on 28 Nov), it last
  wrote at 10:03 that day, and the agent list shows it completed. Docker needs no
  restart: 11 containers up since the restart at 23:06, none restarted or killed for
  memory since, the database accepts connections, the pages answer, and the containers
  use 4.2 of the machine's 7.75 GB. The Mac is on mains power again.

### What you need to do after this round

*(Rewritten on 28 Nov. The list of 27 Nov is done except its last line: Docker's disk has
7.2 GB free, every worker and the scheduler run the final code since the restart at 16:39
your time, a backup taken after it restored in the drill, and the catch-up of marks has
its dry-run numbers below.)*

1. **The three catch-ups of your stored data are done** (28 Nov, on your "yes"; the entry
   of 18:33 has the numbers). Nothing was deleted, and the backup taken just before is
   `backups/realestate_20261128_203812.dump`.
   - **Wrong pins:** 131 moved to where their ads are. They had shown up to 289 km away on
     the map ("k." is a taxiway at Šiauliai airport, "m." a street in Salantai). 117 of
     them are approximate pins now; 4 are left that the geocoder cannot settle:
     `docker compose exec backend python manage.py regeocode_listings --wrong-pins --dry-run`
     lists them. My earlier line that a distance limit kept these ads out of your list was
     wrong: you have no home point and no limit set.
   - **Marks of ads merged before 27 Nov:** "seen" is on the 21 copies of properties you
     had already looked at.
   - **Broker signatures in ads no scan sees again:** cut from 3 inactive ads.
2. **Give Docker's virtual machine room** (Docker Desktop, Settings, Resources): it has 8 GB
   and no swap. In two days it killed processes for memory three times, and on 28 Nov its
   kernel crashed twice under load, at midday (the app was down 24 minutes) and at 22:31
   (11 minutes). Each time the app comes back only when someone restarts Docker; I did,
   both times, but at night nobody would. Swap of 2 GB or more, or more memory, either
   helps. Your app uses about 2.7 GB of it; another project's Supabase stack 1.75 GB.
3. **Six false rows in your change log** (ids 22, 23, 24, 25, 27 and 28), and one more to
   come. They stay unless you remove them; removing them is yours, by your own rule.
   - 22 to 25: three scrubbing leftovers and one "Parduoda savininkas" lost with its phone
     number. 27 is the echo of 25: the fact came back at the next scan of ad 189.
   - 28 (ad 465, realu): the filter cut a sentence about the neighbouring plots. That row
     is how I found that the filter was cutting facts; the entries of 19:10 and 21:00 say
     what was done.
   - Still to come, once: ad 468 (realu). A slogan comes back into a text with no line
     breaks, where it cannot be told from a sentence a seller added.
   - Row 26 (a capital house marked reserved) and row 21 (ad 198) are real changes.
   The morning scans of 29 Nov are the first on the final rule, on every source. If an
   ad's history then shows a "description changed" you do not believe, tell me the row.
4. **Look at `/duplicates`:** the duplicate check joined 29 new groups on 28 Nov (23 of
   plots), the effect of the corrected plot sizes. A wrong one can be split there.
5. **Save a last page of three lists**, so their end need not be inferred:
   `pnpm inspect skelbiu`, `pnpm inspect alio`, `pnpm inspect capital`, each on a search
   that has more than one page. These ask the portals, so they are yours to run.
6. **Other projects' containers** on this Mac were stopped when Docker went down and I
   restarted it, at 13:20 and at 22:41 on 28 Nov. Those with a restart policy came back
   (another project's Supabase stack did); start the others when you need them.
7. **Pushed, by you**, at 00:17 on 29 Nov your time: GitHub's `main` was this Mac's `main`
   (a771a10) at that moment. I never push on my own, so what I commit after it stays on
   this Mac until you push again or say "push". The first such commit is the note of
   your push in this log (entry of 22:25 on 28 Nov).
8. The decisions above that are still open: D12 (the committed permission file), D13
   (`PROTECT` on history), D14 (the taste calls), D15 (the build plan), D16 (the two
   government spiders), D18 (the older session browser), D19 (what a visit is), and the
   new ones listed under "Decisions from 28 Nov" below.
9. **Three empty worktree folders of this round** are left under `.claude/worktrees/`
   (`agent-a1b406b7f4c6e87e7`, `agent-ab0dfb9d0820fd63b`, `agent-afd10706c6b81aa16`): the
   agent tool held them while the session ran. `git worktree remove <folder>` for each once
   it has ended; their work is on `main` and their branches stay.
10. **What your push made public.** The repository on GitHub is public, so I read it again
    after the push (entry of 22:25 on 28 Nov): no secret, no address of this Mac, no real
    contact detail in any current file. Readable in history only: one old version of this
    log that names two of your other projects, and the saved page with a real broker's
    number (D32). The 50 branch names besides `main` on this Mac (45 merged, the five
    stale ones of the 15:58 entry) can go whenever you like: nothing on them is missing
    from `main`. GitHub's 16 older branches were not touched by the push.

### What is not proven

*(Rewritten on 28 Nov.)*

- **Messages.** The new digest and alert logic (a partial Telegram digest continued, the
  "SKUBŪS PRANEŠIMAI" section, the e-mail timeout) is proven by tests with mocked channels.
  No real message was sent or looked at by me; the first real digest is the test.
- **Backups.** The fail-closed nightly task has not yet run at 03:00 on the merged code
  (tonight's is the first), and its failure notice has never been sent for real. What is
  proven: last night's nightly file and two fresh `pnpm backup` files, the second taken
  after the last restart, all restore in the drill.
- **Phones.** The origin check and the phone gateway were tested against the private
  gateway in the browser suite and probed on your live app at `127.0.0.1`. No real phone
  on your Wi-Fi was used.
- **Scans on the real sites.** Seen on 28 Nov with the merged code of their hour:
  domoplius, skelbiu, meguvosbustas, pamario-nt, alginosnt, kretingosskelbimai, capital,
  alio and, in the evening, realu (both targets complete). **The final description rule,
  merged at 23:00 your time, has been on no live scan yet.** The morning scans of 29 Nov
  are its first, on every source. What it is proven on: 22 saved pages (396 cases with a
  contact on its own line, 384 with a contact appended to a line), and the day's 173 real
  before-and-after texts read from the stored side, which stands in for the pages I do
  not have. Never seen on any real or saved page: a negotiable price ("Kaina sutartinė");
  the tests rewrite a saved page for it. Tomorrow's scans are also the first for
  capital's plots on the fixed end-of-list rule.
- **The description filter's limits**, known and accepted:
  - A sentence that holds a person's name, a job title, an agency or a contact goes whole,
    with any fact in it. Where the two goals meet, no stored contact wins.
  - A short line with a job title in it goes as a signature: "Statybos darbų vadovas
    prižiūrėjo visus darbus." would be cut. None is in your data today.
  - Until 5 Dec a line a seller adds that holds a call-me word, and until 30 Nov any whole
    line a seller adds with nothing else changed, logs no "description changed", and an
    AI-cleaned text of that ad stays as it was. That is the price of putting the cut facts
    back without false rows.
  - Where the scrub removed a number long ago, a name that stood beside it cannot be told
    from other words and stays.
  - Noise that now stays because cutting it would risk a fact: "Susitarsime dėl apžiūros."
    (13 ads of one broker), an agency's photo notice, a few slogans. None holds a contact.
- **Pins.** The parser is proven by tests built from the queries found in your geocode
  cache. The catch-up ran on your data on 28 Nov and moved 131 pins; I measured where
  they went, not whether each is the right place: 117 of them are approximate pins at a
  settlement or municipality. The guessed name endings ("Kluonalių k." becomes
  "Kluonaliai") were never checked one by one against the real geocoder.
- **Pages.** Every page that changed was compared before and after at three widths by a
  model that did not build it, on seed data; photos and map tiles do not load there, by
  design of the seed. Not checked on a real phone: the date pickers of iOS Safari. The five
  fixes the last audit asked for were read by me and pass the browser suite; the auditor
  did not look at them again. One of them the builder did not see fail first: Alt+Z
  staying out of a text field (its test passes; it was never run against the old code).
- **The lock on a browser profile** was tested between processes in one container, not
  across the real containers that share the profile volume.
- **The review itself.** Of the 90-odd findings of 27 Nov I checked about 25 in the code
  before anything was built. On 28 Nov every item that was built started from a test that
  failed first, or was reported as not reproducing; the builders' reports say which.

### Decisions from 28 Nov

- **D21. The live browser runs Chromium as root with no sandbox (S6), in a container that
  holds every `.env` secret and can write `backend/` and `scrapers/`.** Not built. The fix
  changes the container your portal logins live in: a non-root user, the browser's sandbox
  switched on (it needs a seccomp profile in Docker), the profile volume's files handed to
  that user, the code mounted read-only, and an image rebuild. Its proof is a person
  watching the screen stream and solving one CAPTCHA through it, which I cannot do while
  you are away. I would do it with you at the Mac, in that order.
- **D22. Where the end of a list is inferred.** skelbiu, alio and capital end a walk by
  inference (a later page that brings nothing new), as all sources did before 28 Nov; the
  other six end on the site's own word. Item 5 of the list above replaces the inference
  with evidence, one saved page each.
- **D23. A town-centre fallback and a village hit carry the same precision label** ("city"),
  so one can replace the other. Telling them apart needs one more precision value: a change
  to the data model, which is yours. I would add it.
- **D24. A failed instant alert has no record of its own.** The digest now counts the ads
  an alert filter never announced, from rows that exist. A count next to "Pranešti iškart"
  on `/filters` would be more direct; it needs a read-only field in the API, no new column.
- **D25. Photo rows that failed for a passing reason before 28 Nov are still marked as
  failed for good.** The new fetcher retries only failures it records itself. Marking the
  old ones for another try is a one-line update of your data; say so and I prepare it with
  a dry run.
- **D26. The two project hooks now fire** (a syntax check after an edit, a reminder after a
  failing test run). Their registration in `.claude/settings.json` uses a relative path,
  which breaks when a session starts in a subfolder; `"$CLAUDE_PROJECT_DIR"/scripts/hooks/…`
  would not. It is a settings file, so I did not touch it.
- **D27. A broker's role and name at the end of a longer line** ("…; Pardavimų vadovė
  <name>") survive the signature filter (seen in change-log row 23). No saved page has the
  shape; saving that alio page would let a safe rule be written.
- **D28. Keyboard reach of map pins.** Not built. The small honest version is a visually
  hidden list of the ads in view, each a button that opens the same card as its pin.
- **D29. Decided by me, yours to undo: for one week a description that only lost a few
  short runs of words logs no change** (the 14:20 and 14:28 entries above say why). It ends
  by itself after 5 Dec. To end it sooner, put `SIGNATURE_ROLLOUT_QUIET_UNTIL=` (empty) in
  `.env` and run `pnpm restart`; to cover a source that was blocked this week and comes back
  later, set a later date there. What you lose while it is on: a seller who only deletes a
  short line, or only changes punctuation, is not logged that week.
- **D30. Three sources end a list by inference, and one of them changed on the day.**
  capital went from "ends on its result count" to "the count, else inferred" at noon,
  because the count never confirmed the list on the real site (D22). If you would rather
  have a capital scan read "not complete" until a saved page explains the count, set
  `infers_last_page = False` in `capital.py`; its removed ads then stop being detected.
- **D31. Whether the list should open on the map, and whether the map should show the
  list's filter controls.** The rule breach behind it (review row U5) is fixed since the
  evening of 28 Nov (faaafad): the map builds its query with the list's own mapping, a map
  address takes every filter of the list under the list's names, the map's older names
  (`type`, `hidden`, `inactive`, `saved`, `view`) keep working, and a filter the map has
  no control for is told in one quiet row, "Sąrašo filtrai: N", with "Valyti". Nothing in
  the app writes such an address yet. Two page decisions are left, both yours: a link on
  the list that opens the same filters on the map, and filter controls on the map itself.
  Say "map link" or "map filters" and I build that one.
- **D32. A real broker's contact details are in the public repository's history.** The
  repository on GitHub is public. The saved realu page
  `scrapers/tests/fixtures/realu_detail_site_vydmantai.html`, as it stood on GitHub from a
  commit of 21 Nov, holds a broker's name, mobile number and an e-mail in the site's
  lightly scrambled form. On `main` they are placeholders since 25e110b, and since your
  push of 29 Nov that is the version GitHub shows: no current file holds a real number or
  e-mail (read again after the push). The old version stays readable in history. Taking
  it out of history means rewriting every commit since 21 Nov and a forced push: every
  commit id from those days that this log cites would change. I would not: it is the
  contact a broker printed in a public ad, and your push took it off every current file.
  If you want it gone for good, the lighter way is yours: make the repository private in
  GitHub's settings.

### The rows that were "planned" on 27 Nov, one by one

| Rows | What happened on 28 Nov |
|---|---|
| A9 (second half), A10, A11, I7 | Merged (messages). A11 without a schema change: the digest reports alerts that never went out. D24 is the more direct version |
| A12 | Merged, twice: the 50 km rule, then the real cause found in your data (queries that name no place) with a catch-up command. The catch-up waits for you |
| A13 | Merged: Claude call limits and the retry cap on a duplicate pair; photo retries; the first-mark collision; the keywords list in 2 queries. Left: two other one-query-per-row places (no real saving) |
| B1, B2, B3, B6, B8 | Merged (tooling) |
| B7 | Merged with the last frontend batch (444f701): a failed save and the instant-alert switch are tested in the browser suite now |
| C6, C7, C8, V7 | Merged (444f701), the last frontend batch: audited by a model that did not build it, five fixes, then my read |
| I4, I5 | Merged (store), and the gap it named (a withdrawn price) closed in the spiders the same day. Left, named: a missed "reserved" badge still logs a change; D23 |
| I6, I8 | Merged |
| P6, P7 | Merged; the rule that a list ends only on the site's word holds on six sources, and three infer (D22) |
| P9 | Merged (tooling) |
| P10 | Merged: skelbiu's cards, realu's status row, the profile lock. Not touched: aruodas on the shared base (blocked source), capital's house shares (yours) |
| S1 | Fixed in the restore drill; the plan to pin the client would not have worked |
| S6 | Not built: D21 |
| S7 | Merged (photo fetcher) |
| S8 | Fixed by me, leak shown first |
| S9 | Fixed by me |

## 13. Fifth round (4 to 5 Dec): review, more sources, Facebook

You asked: "review and find what you can fix and improve, tray finde more sources and need
check facebook as well". Times are UTC; yours are two hours later. Nothing was pushed.
The round ended early on your battery rule (sleep below 16%): what that cut is named in
"What is not proven" below.

### What the app showed on the evening of 4 Dec

| Source | What /scans showed | Cause | What happened |
|---|---|---|---|
| aruodas | every scan empty with `TargetClosedError`; your live-browser window died at once (runs 235, 236, 252, 253) | A killed Chromium left `SingletonLock` in the profile; under a new container hostname Chromium refused the profile (exit 21). A window that died at launch was recorded as "solved" and queued a rescan | Fixed, failing tests first (3e134af). Seen live: run 254 at 23:09 opened the profile, fetched 2 pages, no `TargetClosedError`. It ended `blocked` on a captcha at page 2 and the live browser opened session 11 for you |
| aruodas, second cause | every run logs "Oxylabs API returned HTTP 401" | The Oxylabs credentials are refused, so the crawl falls back to its own browser and meets the captcha | Yours (D33). I never read the two values |
| pamario-nt | "failing": every scan `empty` | The site lists nothing for the district ("Rasti: 0") and the app holds no active ad from it | Fixed (7537cda): a scan is `ok` when the site itself says it lists nothing (a marker read from a saved empty page) and no active ad of that source and type is held. An empty first page is still never a complete walk (28 Nov rule kept) |
| realu | two house ads dropped at every scan as "Cannot geocode" | Their titles are not the portal's "place, size" form, so the whole title went to the geocoder. And only the plot path read the page's map box, so most realu houses sat on a village centre | Fixed with tests (10c5ada) |
| infostatyba | failing | HTTP 404 at its search address | Not fixed: D16 (government data) is still open |
| tpdris | failing | `ERR_CONNECTION_REFUSED` | Not fixed: D16 |

Also found: the 23:00 aruodas retry started 8 min 49 s late. A Celery countdown keeps a
deadline that stops while Docker's VM is paused. Logged, not fixed.

### The review: two audits of a771a10..a5ca54c (49 files) by Opus, which wrote none of it

Aruodas route (11 findings):

| # | Finding | Disposition |
|---|---|---|
| S1 | The profile's page cap counted pages fetched by Oxylabs (30 of 78 would be refused) | Confirmed in code; fixed, failing test first (375753c) |
| S2 | The reserved strip on an ad page was never read | Confirmed; fixed (375753c) |
| S3 | Page copies saved under `scrapers/recon/out/aruodas-pages/` keep brokers' phone numbers and grow without limit | Not touched: deleting files is yours (D34) |
| S4 | One Oxylabs failure moves the whole crawl to the browser and nothing records that the provider failed | Not built. The 401 above is this case |
| S5 | Oxylabs pages were credited to the profile | Partly closed by 375753c |
| S6 | Retries multiply paid calls | Not built |
| S7 | `DECIMAL_MARK = "."` is wrong for the comma plot field ("1,125 a" would read 1125) | Not confirmed by me, not fixed |
| S8 | A page that is not an ad can become a stored listing (list-page fallbacks for title, address and pin) | Not fixed |
| S9 | Price, rooms and year are read outside `fields.py` | Not fixed |
| S10 | Test gaps: no real routing test, a `unittest.main()` in the middle of a file, a fixture that is not a true trim | Not fixed |
| S11 | CLAUDE.md "Don't scrape Aruodas without scrapy-playwright + curl_cffi" contradicts the Oxylabs route | Not changed: that file's wording is yours |

App (no serious finding; 2 medium, 5 small):

| # | Finding | Disposition |
|---|---|---|
| A1 | A scan started by hand is followed by the scheduled crawl of the same source that day (`tasks._skip_reason` skips only for a backoff or a scheduled run inside `SCAN_DUPLICATE_WINDOW_MINUTES`) | Confirmed by reading. Not changed: the simple fix lets a 2-page hand scan cancel the day's full scan (D35) |
| A2 | The "Eilėje" mark clears on any run of the source | Not fixed |
| A3 | A queued hand scan never expires | Not fixed |
| A4 | `manual_queued_at` is saved before the task is published | Not fixed |
| A5 | Opening `/scans?spresti=<n>` makes the page send "open live browser" | Not fixed |
| A6 | Some tests pass only because `wt.sh` blanks `OXYLABS_*` | Not fixed |
| A7 | `googleMaps.ts` restates API fields by hand | Not fixed |
| Q | Do scheduled scans fire on Vilnius time? | Yes, read from the scan history: realu's 07:10 slot ran at 07:10 and 07:15 Vilnius on 3 Dec; the 4 Dec runs at 10:23 to 10:32 were late catch-ups |

Docs now follow your 2 Dec decisions (robots.txt not read, rule 13 removed, Oxylabs for
aruodas): `add-sites.md`, `docs/BROWSER_SESSIONS.md`, the `sources.py` docstring (983dd23).
`pnpm inspect` got `--ignore-robots` so a disallowed site can be mapped (a7148dc).

### Sources (full notes in NT_SOURCES.md, "Source search of 5 Dec 2026")

| Site | What it has | State |
|---|---|---|
| vakarurenta.lt | a Kretinga agency, houses, homesteads and plots | Built, proved, switched on (a05b19d, 3a03f4d). One district search for both scans. Proof: one page each on the throwaway database, runs 391 and 392 `ok` with a complete walk; a homestead and a plot stored with street-level pins, 27 and 16 photos. Limits: plot size in whole ares (4 a where the text says 4,31); the headings "Sodas" and "Namo dalis" are expected, not yet seen; page 2 was never requested |
| kampas.lt | 30 houses, 8 homesteads, 76 plots for Kretinga, plain HTML: the biggest find | Half built. The builder wrote six redacted saved pages and the tests, then the Mac slept and it died before the spider. Saved on branch `worktree-agent-a6b518a6a0751a0c3`; in `sites.yml` as waiting |
| naminta.lt | district filter sent as a form | Waiting, in `sites.yml` |
| eaukcionai.lt | the official auction portal, 1 active lot in the municipality | Not built: an auction lot is not an ad (D36) |
| arasnt, avitera, rinka, duprocentai, and the dropped ones | small or stale | Not built, reasons in NT_SOURCES.md |

### Facebook

Measured on 4 Dec with no account and no cookie of yours. The public group "NT Kretinga"
shows its newest 10 posts, then a login wall. None of the 10 was a house or plot for sale
in the district. Marketplace does not answer for the town without an account. No other
Kretinga group was found by search. A broker's page was not measured.

No reader was built. The sample held nothing you would want, Facebook's terms forbid
automated collection, and the only route past the wall is your own signed-in account, so
the risk would be your account for little gain (D37). No fake account, stealth plugin,
fingerprint change or captcha solver was added, and your Chrome's Facebook session was
never used.

### Who built what

- Me: the profile lock and the failed-window rule, realu's pins, the empty-list rule,
  the aruodas strip and cap, the docs, and the rework and proof of vakarurenta.
- A Sonnet builder: the vakarurenta spider. I read its diff and reworked it, because its
  walk per kind of object could never be complete, so removed ads would never be detected.
- A Sonnet builder: kampas, cut off by the Mac's sleep (above).
- Two Opus audits and two Sonnet source searches; none read its own work. One search was
  refused a call to an undocumented Turto bankas address; I did not make it for it.

### What is not proven

- The whole backend suite, the frontend type check and the browser suite were not run on
  `main` after the last merge: the battery ran out first. The backend files each change
  touched were run green when it was made. `labels.ts` got one line (the vakarurenta name).
- No test counts were taken before the first change, so "nothing got worse" rests on the
  scraper suite alone (see the closing lines below).
- pamario-nt reading `ok` has not been seen on /scans: it needs its next scan.
- vakarurenta has never run on the real database or on its 08:30 schedule.
- aruodas is still blocked: the captcha and the 401 are both outside the code.
- kampas, naminta: no spider.

### Decisions that are yours

- **D16** (still open). Government data: infostatyba answers 404 and tpdris refuses the
  connection. Fix the two crawlers, or switch both off so /scans stops showing them.
- **D33. Oxylabs answers 401.** Check `OXYLABS_USERNAME` and `OXYLABS_PASSWORD` in `.env`,
  or the account. Until then aruodas runs through its own browser and stops at the captcha.
- **D34. The saved aruodas pages** in `scrapers/recon/out/aruodas-pages/` hold brokers'
  phone numbers and nothing prunes them. Delete them, or say "prune samples" and I add a cap.
- **D35. A hand scan and the scheduled scan of the same day.** Keep both (today), or let
  a full hand scan stand in for the scheduled one. Say "hand scan counts".
- **D36. Auction lots** (eaukcionai.lt): show them as ads with a "varžytynės" mark, as
  their own list, or not at all.
- **D37. Facebook through your own account.** I would not. If you want it, it is the live
  browser with a profile you sign in yourself, read at a person's pace: say "facebook reader".
- **kampas.** Say "build kampas" with the Mac on power: the tests and saved pages are ready.

### Closing lines (5 Dec, 09:00 UTC)

- Scraper suite on `main` after the last merge: 920 tests, OK, 1 skipped (858 when the
  round began).
- `pnpm sites`: 21 sites, 13 scanned, 2 off, 4 skipped, 2 waiting for a crawler, no problem
  reported; `apps/listings/tests/test_sites_file.py` passes with the two new items.
- Whole backend suite on `main`, 5 Dec 11:37 UTC: 3701 passed, 2 failed. One was mine: the
  empty-list rule (7537cda) added a `none_listed` count to a scan's walk numbers and
  `test_scan_visibility.py` pins that list; the test now names the new count. The other
  (`test_the_root_link_points_at_the_same_file`) failed because I edited `sites.yml` while
  the suite ran, which takes the mounted file away. Both files rerun: 99 passed.
- Not run: the frontend type check and the browser suite (battery at 20%).
- You said on 5 Dec that not every crawler agreed at the start is built. Right: of the
  sources found, vakarurenta is built; kampas (pages and tests only) and naminta are not.

### Afternoon of 5 Dec: after "complete build everything"

This part replaces the Sources table, the Facebook text, "Who built what" and "What is not
proven" above. Times are UTC. No commit ids are given: the unpushed history was rewritten
twice to keep private values out of it (below), so ids from earlier in this section are stale.

**Where every found source stands**

| Source | State | Proof (full real crawl of both scans on the throwaway database) |
|---|---|---|
| vakarurenta | on | runs 391, 392 (above) |
| kampas | on | run 393: 30 houses stored of 30 cards, 33 requests; run 394: 76 plots of 76, 81 requests |
| avitera | on, Monday and Thursday | its builder's crawl in its own worktree; I read the spider, the saved pages and the stored rows |
| naminta | on | run 396: 84 houses of 84 cards; run 398: 47 plots of 47 |
| remax | on | run 409: 2 houses of 2; run 410: 6 plots of 6 |
| savasbustas | on | run 403: 4 house records over three lists; run 404: 2 plot records |
| ntkomanda | on | run 405: 63 cards, the 1 district house stored; run 406: 11 cards, none of the district |
| ortusnt | on | run 399: no house (2 plot cards turned away); run 400: 1 plot stored, 1 turned away as sold |
| duprocentai | on | run 401: the 1 homestead stored; run 402: no plot |
| arasnt | on | run 407: 17 cards, no house; run 408: 3 plots stored |
| rinka | on | run 411: 46 ads, 13 houses stored; run 412: 46 ads, 10 plots stored |
| eaukcionai | built, off (D36) | saved pages and tests only |
| Facebook group reader | built, off (D37) | saved signed-out pages and hand-made pages; it never stored a row |
| ehaus.lt | not built | a different template that re-lists naminta's and ntpulsas's ads |
| 1partner.lt | not built | 2 district ads (a reserved homestead, a commercial building) |

All sixteen runs of the eight small crawlers (395 to 412) ended `ok` with a complete walk and
no error line. Runs 395 and 397 (rinka) first ended `partial`: see "The rinka find".

**How it was checked**

- Builders were Sonnet agents, each in its own worktree. None graded its own build.
- Opus audits, read-only, by agents that built none of it: one of kampas (which I wrote),
  four over nine small crawlers, one of the Facebook reader, a re-audit of the eight fix
  commits, and a check of the five small fixes I wrote myself after that re-audit. avitera
  had no Opus audit: I read it, and I did not build it.
- The last check earned its keep: it cleared four of my fixes and caught the fifth. My rule
  for "Sodyba ieško naujų šeimininkų" also let "Ieškau savininko, kuris parduotų sodybą"
  through as a sale. Fixed before the switch-on.
- The audit reports are in the round's private work folder, not in this public repo (they
  quote what the saved pages used to hold).

**What the audits found, in one line each (all fixed, each with a test)**

- kampas: a walk ended on the site's "last page" words without the cards being read; the
  district check passed a heading it did not understand.
- ntkomanda: the count line in the genitive ("skelbimų") was not read; an unreadable address
  was counted as a page turned away on purpose.
- ortusnt: rentals were stored as sales ("Nuomojama", then "Išnuomojama"); "Kretingalės"
  passed as the district.
- rinka: rental, wanted and swap ads filed under a sale category were stored; a page with no
  district was counted as turned away.
- naminta: a results page drawn for another filter was trusted; a short page in the middle of
  a list ended the walk.
- duprocentai: the broker's signature survived behind Cloudflare's e-mail protection.
- arasnt: an address with no municipality was skipped without a word; sizes were read from the
  text, not the facts block; a short address stored its street as the town.
- remax: a rental that the type filter let through was followed.
- savasbustas: call-me and licence lines were stored; a village written with its kind was
  passed on as the town.
- eaukcionai: a share was stored with the whole plot's size; the list's own filters were not
  checked; lines naming the debtor were stored.
- Facebook reader: a flat in a house and a wanted post passed the filter; a login wall at the
  first load was not counted as a block.

**Three small findings of the re-audit, left open.** None was met on a saved or a live page,
and no run's status depends on one.

- ntkomanda and duprocentai: a list inside a list item of a description. ntkomanda would
  store the inner items twice, glued to the parent's words; duprocentai would lose the
  parent's words.
- arasnt: every scan warns about the same four cards outside the district (Klaipėda twice,
  Palanga, Liepoja). A warning does not change a run's status, but a new warning is easy to
  miss among four known ones.
- arasnt: a size line that holds both units ("6 a sklypas, namas 80 m²") would give the
  plot's number as the living area. A made-up input: no page has it.

**The rinka find.** The first full crawl logged `Unknown category 'Perka garažus'`: a wanted
ad sits in a sub-category that is in no menu and in none of the saved pages. The spider now
takes the first breadcrumb name it knows. Only a full real crawl could show this, which is
why nothing was switched on from saved pages alone.

**The stored rows, read (153 rows of the eight small crawlers).** Every row has a price, a
pin within 30 km of Kretinga and the municipality. A search for phone and e-mail shapes found
none. What is odd is the sites' own data:

- naminta: one house with "1988 m²" (the seller typed the year) and one plot of "0.4 a".
- remax: one house with no text (its page has none).
- Six rows name no town (three naminta ads name only the district, two remax ads a village in
  the genitive, one savasbustas ad). The three naminta ones are pinned at the district's
  centre.
- 14 rinka texts end with a broker's name alone, and some remax texts with the office address.
  The shared signature filter cuts a lone name only beside a contact line, and a second filter
  in a spider is not allowed.
- savasbustas keeps one garden house under three ids (the site lists it in three categories).
  Whether the app's dedup joins the three was not run on these rows.

**Private values in the unpushed history (this repo is public)**

- The eaukcionai saved pages held real street addresses, registry and cadastral numbers of
  private debtors' sales. They are made-up values now, and the build commit was rewritten so
  that no commit on `main` holds the originals.
- Five other crawlers' saved pages held a phone-shaped image name, member dates, broker
  record ids and office roles before their audit fixes, and one test comment held a seller's
  phone number. The 60 unpushed commits were rewritten tree by tree: those saved pages have
  their redacted form in every commit, the number is a placeholder. Checked: the last commit's
  tree is identical, authors, dates and messages are identical, and of 52 known values none
  is left in any commit's diff (`git log -S`).
- Still holding the old commits, on this Mac only: the branches `fix/arasnt`,
  `fix/duprocentai`, `fix/eaukcionai`, `fix/naminta`, `fix/ntkomanda`, `fix/ortusnt`,
  `fix/rinka` and this round's `worktree-agent-*` branches, and git's reflog. Never push those
  branches. Deleting them is your call (D40).
- One saved Facebook page holds real members' public post texts (no names, numbers or
  addresses that identify a person). Left as it is; see D37.

**What is not proven**

- No new source has run in its own schedule slot yet: those are tomorrow morning, 05:10 to
  06:10; avitera on Monday. Their first real scans ran today as catch-up after the restart
  ("On the real database" below), and five sources had not had their turn when this was
  written.
- rinka's ads are years old and the site never expires one: on the real database its 23 ads
  arrive once as new.
- eaukcionai's check of the list's own filters has met saved pages only, never the live site.
- The Facebook reader has never read a signed-in page. A login wall sets the block numbers of
  the run but opens no needs-attention item. A scan of a feed with no sale in it ends `empty`,
  because a feed's walk never "ends": that needs a shared rule for feed sources, not built.
- ortusnt's own word for a rental and for an empty place list were never seen on the site.
- arasnt's short address forms and remax's pager on a district list were tested on edited
  pages only: the live site shows neither today.
- The browser suite was not run: no page flow changed (one line per new source in
  `labels.ts`).

**On the real database (5 Dec, from 14:55 UTC)**

- `pnpm restart` at 14:55 UTC; all eleven containers running. The catch-up rule queued the
  first real scan of ten sources (the eight new ones, kampas and avitera), house and plot
  each, one source every ten minutes (`SCAN_CATCH_UP_SPACING_MINUTES`).
- Runs 275 to 284, all `ok`, 0 errors, no needs-attention item: kampas 30 houses and 76 plots
  stored; avitera 7 houses opened and none in the district, 5 plots stored of 75 opened;
  ntkomanda 1 house of 63 listed, none of 11 plots; ortusnt lists 2 ads and both are plots:
  1 stored, 1 dropped as sold; duprocentai lists 1 ad, a homestead: stored on the house scan,
  turned away on the plot scan.
- arasnt, rinka, naminta, remax and savasbustas had not run yet when this was written (their
  turns: 15:48 to 16:28 UTC). `/scans` shows each one's result.
- No saved filter has the instant alert on, so the new ads sent no message; they reach
  tomorrow's digest.
- **A sold plot that the site does not mark.** The one plot ortusnt stored (Lazdininkai,
  24 500 EUR) has "PARDUOTA" stamped into its cover photo, an image from 2023. The ad's own
  status block is empty and it has no "Objekto būklė" fact, so the scan had nothing to read
  and the list shows the plot as new. No rule was built: it would have to read pixels or
  guess from a file name.
- **A badge that ran over a link (fixed).** On `/scans`, in the aruodas row, "Sesija: reikia
  žmogaus" ran out of the name column and over "1 laukia". The badge now sits under the state
  badge and that column is wider. Seen and checked on the real page at 1440 px and 390 px;
  the scan page's 7 browser tests pass.

**Kept on purpose.** An empty first page never completes a walk. So ortusnt, rinka and
savasbustas count no removed ad on a day one of their lists is empty. Their registry notes
say so.

**Decisions that are yours (new or changed)**

- **D36** (changed). The eaukcionai crawler is built and off. A lot is stored with its start
  price, end time and share; a share stores the share's own size. Say how lots are shown, or
  leave it off.
- **D37** (changed). The Facebook reader is built and off. Signing in is your act and your
  account's risk; I would still not. If you want it, it also needs the feed rule above.
- **D38. avitera's cost.** A scan opens every ad of the agency (about 85 requests) to find the
  district's two or three. It runs twice a week. Keep it, or say "drop avitera".
- **D39. rinka.** Keep it with its old ads arriving once as new and broker names at the end of
  14 texts, or say "rinka off".
- **D40. The side branches** that still hold the old commits: say "delete the side branches".
- **D41. Pushing (done on your word, 5 Dec: "merge everything push and pull").** `main` went
  to `origin/main` as a fast-forward. Every commit was scanned once more before it: of the 52
  known private values none is left, the only phone-like and e-mail-like strings are made-up
  test inputs, there is no secret-shaped string and no `.env` file. Nothing was left to
  merge: every remote branch is merged, and the work of the older local branches is in `main`
  under other commits. No side branch was pushed.
- **D42. The sold-stamped plot from ortusnt.** Reject it in the list, or say "build a rule".
- **D43. A Facebook agency page was not read.** Facebook's robots.txt disallows it, and the
  run that sets robots.txt aside (how the group was measured on 4 Dec) was refused by the
  working session's permission layer. The two pages stay `skip` in `sites.yml`.

**Closing lines (5 Dec, 15:00 UTC)**

- Scraper suite on `main`: 1679 tests, OK, 1 skipped (858 when the round began, 920 at 09:00).
- Backend suite on `main` with the eight sources switched on: 3795 passed, 1 failed. The one
  failure was a test that hard-coded how many sources can be queued (20; the test run
  schedules 22 now). It is count-independent now and its file passes (87). The whole suite again afterwards:
  3796 passed.
- `ruff`: backend clean. Scrapers: 24 findings in 7 files this round did not touch (25 in 8
  on `origin/main`).
- `makemigrations --check`: no changes. Frontend type check: 0 errors, 5 warnings in 1 file.
