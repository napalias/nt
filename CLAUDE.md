# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this project is

A property research / due diligence web app for Lithuania. Given a location (address, city, district), it shows everything within a 5 km radius across multiple layers:

1. **Real estate listings** — aggregated from Aruodas, Domoplius, Skelbiu, etc.
2. **Real estate developers** — companies active in the area, their other projects
3. **Building permits** — what's being built, by whom, when (from Infostatyba)
4. **Territorial planning documents** — master plans, detailed plans, zoning, height limits (from TPDRIS)
5. **Cadastral data** — plot boundaries, purpose, area (from GeoPortal NTKR)
6. **Restrictions** — cultural heritage zones, water protection, special land use conditions

The differentiator vs. existing Lithuanian sites: nobody combines listings with permits + planning + restrictions on one map. Aruodas only shows listings; gov sites are siloed and have bad UX.

It is a single-owner tool with a personal layer on top (`apps/personal`): one card per property across portals (`/listings`), favourites, notes, disliked places, a home point, saved filters, keyword scores, a daily digest, and a health page for the scans (`/scans`). On top of that: a triage page for new ads (`/triage`), a stage, viewing date and reminder per property with a board (`/progress`), side-by-side comparison (`/compare`), market context and similar ads on the ad page, instant alerts from a saved filter, a CSV export and a print sheet. Houses and land plots are both scanned by default (`SCAN_PROPERTY_TYPES`, default `house,plot`; set `house` for houses only). `README.md` is the owner's guide to the pages and commands.

**See `GOV_DATA_SOURCES.md` for the full breakdown of Lithuanian data sources** and how each feeds into the app.

**`sites.yml` (`backend/sites.yml`, linked at the repo root) is the owner's list of every site the app checks and the ones he wants checked.** An item with no `spider` and no `status: skip` waits for a crawler: `/project:add-sites` builds those (`.claude/commands/add-sites.md`), `pnpm sites` and the `/sites` page show the list with each site's state; pasted links (the `/sites` box, `pnpm sites add`) are appended by `apps/listings/sites_file.add_links`, one item per site (host without www.; a Facebook-style shared host by full address), never rewriting the owner's text. Every registry source must be listed there (`apps/listings/tests/test_sites_file.py` fails otherwise), so a new source means a `sites.yml` item with its `spider`. An optional top-level `searches:` list (written above `sites:`) holds the phrases of site discovery: with `BRAVE_SEARCH_API_KEY` in `.env`, a weekly beat task, `pnpm discover` and the "Ieškoti dabar" button on `/sites` send them to the official Brave Search API and store unknown hosts as `DiscoveredSite` suggestions (shown on `/sites`; "Pridėti į sąrašą" appends to sites.yml through `add_links`, "Nedomina" dismisses). `NT_SOURCES.md` keeps the background notes on Lithuanian portals, local agencies and brokers.

## Stack — non-negotiable choices

| Layer | Choice |
|-------|--------|
| Scraping | **Scrapy** (Python) with `scrapy-playwright` + `curl_cffi` for hard sites |
| Backend | **Django 5 + GeoDjango + Django Ninja** |
| Database | **PostgreSQL 16 + PostGIS 3.4** |
| Queue | **Celery + Redis** (with `django-celery-beat` for scheduling) |
| Frontend | **SvelteKit** (Svelte 5 syntax) + **MapLibre GL** + Tailwind |
| Geocoder | **Nominatim** (self-hosted, Lithuania extract only for local) |
| Local dev | **Docker Compose** — everything runs in containers |
| Package mgmt | `uv` for Python, `pnpm` for Node |

Do not propose alternatives unless the user asks. The choices above were made deliberately for this domain (heavy scraping + heavy geo queries).

## Repository layout

```
nt/
├── docker-compose.yml          # local dev orchestration (prod.yml is the production overlay)
├── .env / .env.example         # .env.example lists every variable, with defaults
├── CLAUDE.md                   # this file
├── BUILD_PLAN.md               # phased build sequence
├── GOV_DATA_SOURCES.md         # Lithuanian gov data sources reference
├── NT_SOURCES.md               # Lithuanian portals, agencies and brokers
├── sites.yml -> backend/sites.yml  # the owner's site list (pnpm sites, /project:add-sites)
├── HOUSE_CRITERIA.md           # what the AI evaluator judges ads against
├── PRODUCT.md, DESIGN.md       # UI product context and the design rules for every page
├── IMPROVEMENTS_LOG.md         # the 20 Nov improvements run: review, decisions, execution log
├── README.md                   # owner's guide: pages, commands, digest, backups, tests
├── docs/                       # BROWSER_SESSIONS.md: manual browser sessions, attention queue
├── scripts/
│   ├── stack.sh                # behind `pnpm start|stop|logs|status|scrape|inspect|session*`
│   ├── wt.sh                   # tests and a private app copy for THIS checkout (see Testing)
│   └── hooks/                  # check-syntax.sh, post-test-report.sh (see Hooks)
├── lan_gateway/                # nginx config of the LAN door for phones (policy: apps/personal/lan.py)
├── .claude/                    # settings, custom commands, agent-rules.md (rules for parallel agents)
├── backend/                    # Django project
│   ├── config/                 # settings (base/dev/prod), celery (beat schedule), urls, wsgi
│   ├── apps/
│   │   ├── listings/           # Listing, ScrapeRun, PriceChange, ListingChange (what else the
│   │   │                       #   seller changed), SourceState, AttentionItem;
│   │   │                       #   sources.py (the source registry: targets, schedules, enabled),
│   │   │                       #   store.py (save one scraped ad), normalize.py, textnorm.py,
│   │   │                       #   scrub.py, lifecycle.py (removed ads), health.py (retries,
│   │   │                       #   source health), attention.py + attention_api.py (needs-attention
│   │   │                       #   queue), channels.py (e-mail/Telegram), blocks.py, notify.py,
│   │   │                       #   live_browser.py (LiveBrowserSession: a profile opened for the
│   │   │                       #   owner; take-over on a block), routing.py (Celery queue per
│   │   │                       #   source), activity_api.py (/api/activity, /api/live-browser),
│   │   │                       #   sites_file.py + sites_api.py (sites.yml, /api/sites),
│   │   │                       #   discovery.py (site discovery: Brave Search API suggestions
│   │   │                       #   DiscoveredSite/DiscoveryRun; `pnpm discover`, weekly beat)
│   │   ├── personal/           # the owner's layer: marks (favourite, note, stage, viewing date,
│   │   │                       #   reminder; marks.py folds a property's marks), disliked places,
│   │   │                       #   home point, keyword rules + scoring; feed.py = GET /api/listings,
│   │   │                       #   facts.py (days on market, price cuts), market.py + market_api.py
│   │   │                       #   (market context, similar ads), export_api.py (CSV of the list)
│   │   ├── geo/                # geocoder.py (Nominatim + cache), lt_address.py, regeocode job
│   │   ├── search/             # radius search, saved filters (filters.py), daily digest (digest.py),
│   │   │                       #   instant alerts (alerts.py), reminders in the digest (reminders.py)
│   │   ├── classifier/         # AI evaluation, feedback, description cleanup, dedup (fuzzy.py,
│   │   │                       #   dedup.py, photo_hash.py), judge.py (Jev layer), ingest.py
│   │   ├── developers/         # Companies, NACE filter, projects link (Phase 7)
│   │   ├── permits/            # Building permits from Infostatyba (Phase 8)
│   │   ├── planning/           # TPDRIS documents, polygons, extracted facts (Phase 9)
│   │   ├── cadastre/           # NTKR plots, SŽNS, heritage, environmental (Phase 7)
│   │   └── documents/          # PDF blob storage, indexing, full-text search
│   ├── conftest.py             # shared fixtures; also keeps tests off Jev and Telegram
│   ├── pyproject.toml
│   ├── Dockerfile
│   └── manage.py
├── scrapers/                   # Scrapy project (separate Python project)
│   ├── realestate_spiders/
│   │   ├── spiders/
│   │   │   ├── listings/       # one spider per portal, base.py, plots.py (plot targets)
│   │   │   ├── infostatyba.py  # building permits (Phase 8)
│   │   │   └── tpdris.py       # planning docs (Phase 9)
│   │   ├── pipelines.py        # scrub, validate, normalise, geocode, write (Django ORM)
│   │   ├── items.py, middlewares.py, extensions.py, retry.py, settings.py
│   │   ├── browser_session.py  # persistent browser profile per source
│   │   └── captcha.py          # CaptchaHandler: "human" (needs-attention item) or "noop"
│   ├── recon/                  # `pnpm inspect` and the research notes on each site (SITES.md)
│   ├── live/                   # the live browser container: start.sh (screen, stream, worker),
│   │                           #   chromium-policy.json (what its Chromium may open)
│   ├── session/                # view.sh: the older session browser (compose profile `session`)
│   ├── tests/                  # stdlib unittest
│   ├── pyproject.toml
│   ├── Dockerfile, Dockerfile.live, Dockerfile.session
│   └── scrapy.cfg
└── frontend/                   # SvelteKit
    ├── src/
    │   ├── routes/             # listings (+ [id], [id]/print), triage, progress, compare, map,
    │   │                       #   filters, keywords, locations, settings, duplicates, scans,
    │   │                       #   activity (Veikla: live browser, running, needs you, done);
    │   │                       #   older: /, finder, search, searches,
    │   │                       #   preferences, property; ui = design-system page
    │   ├── lib/
    │   │   ├── api/            # typed clients: activity.ts, app.ts, dedup.ts, digest.ts,
    │   │   │                   #   keywords.ts, lan.ts, market.ts, scrapes.ts, sites.ts,
    │   │   │                   #   system.ts, http.ts (fetch helpers),
    │   │   │                   #   older client.ts; schema.d.ts is generated from OpenAPI
    │   │   ├── ui/             # shared primitives (Button, Card, Dialog, Field, Badge, Toaster,
    │   │   │                   #   LiveScreen, ...), imported as `from '$lib/ui'`
    │   │   ├── geo.ts          # the one geometry module (distance, circle polygon, bounds)
    │   │   └── listings/, map/, locations/, filters/, duplicates/, scans/, settings/,
    │   │       triage/, progress/, compare/, market/, export/, activity/
    │   │                       # per-page components and helpers
    │   └── app.html
    ├── package.json
    └── svelte.config.js
```

## Common commands

All run from repo root.

```bash
# One-command boot / stop / restart (scripts/stack.sh: starts Docker, ups all, migrates)
pnpm start
pnpm stop
pnpm restart
pnpm logs [service]       # follow logs
pnpm status               # list containers

# Scan now through the long-running scraper_worker (default: domoplius skelbiu alio realu, 2 pages)
pnpm scrape
pnpm scrape alio 5        # one spider, 5 pages (a browser source is queued for live_browser)

# Map a site before writing or fixing a spider (report in scrapers/recon/out/)
pnpm inspect domoplius

# Join link + QR code for phones on the home Wi-Fi (only while sharing is on in /settings)
pnpm lan

# Open a source's profile in the live browser (docs/BROWSER_SESSIONS.md); see it on /activity
pnpm session <source> [url]
pnpm session-status <source>
pnpm session-release <source>

# Bring up everything (raw compose)
docker compose up -d

# Bring up everything and watch logs
docker compose up

# View logs for one service
docker compose logs -f backend

# Django management
docker compose exec backend python manage.py migrate
docker compose exec backend python manage.py createsuperuser
docker compose exec backend python manage.py shell_plus
docker compose exec backend python manage.py backfill_listing_fields --dry-run
docker compose exec backend python manage.py retire_listings --source <spider> --not-seen-since 2026-11-01 --dry-run
docker compose exec backend python manage.py send_digest --dry-run

# Run a Scrapy spider once (manual profile, not auto-started)
docker compose run --rm scrapers scrapy crawl domoplius
docker compose run --rm scrapers scrapy crawl domoplius -a max_pages=2  # debug run

# Regenerate the frontend's API types (straight from Django, no running server needed)
bash scripts/wt.sh openapi
# Same, from the running main stack:
docker compose exec frontend pnpm exec openapi-typescript http://backend:8000/api/openapi.json -o src/lib/api/schema.d.ts

# Tests, lint and a private app copy for THIS checkout: scripts/wt.sh (see Testing)
bash scripts/wt.sh backend pytest -q --reuse-db
bash scripts/wt.sh scrapers python -m unittest discover -s tests
bash scripts/wt.sh frontend pnpm check
bash scripts/wt.sh frontend pnpm build
bash scripts/wt.sh backend ruff check .
bash scripts/wt.sh backend ruff format .
bash scripts/wt.sh up && bash scripts/wt.sh e2e && bash scripts/wt.sh down   # browser smoke suite (e2e/), about 90 s

# Disk, backup and the restore drill (scripts/stack.sh; none can overwrite or drop the live database)
pnpm disk                                   # free space on Docker's disk; warns below DISK_WARN_FREE_GB (default 5); never prunes
pnpm backup                                 # backups/realestate_<time>.dump, custom format, never overwrites
pnpm restore-check backups/realestate_<time>.dump   # restore into a scratch DB, compare row counts, drop only that scratch DB
bash scripts/test_stack.sh                  # tests those three commands against a throwaway database

# The main checkout's containers also run them (see Testing for when that is safe)
docker compose exec frontend pnpm check
docker compose exec backend pytest
docker compose exec backend pytest apps/listings/tests/test_models.py  # single file
docker compose exec backend pytest -k test_search_radius               # single test by name
docker compose exec backend ruff check .
docker compose exec backend ruff format .

# Database access
docker compose exec postgres psql -U postgres -d realestate

# Reset everything (nuclear)
docker compose down -v
```

## URLs (local)

| Service | URL |
|---------|-----|
| Frontend | http://localhost:5173 |
| Listings (main list) | http://localhost:5173/listings (ad page: `/listings/<id>`) |
| Triage of new ads (keyboard) | http://localhost:5173/triage |
| Progress board (stages, viewings, reminders) | http://localhost:5173/progress |
| Compare 2 to 4 ads | http://localhost:5173/compare?ids=1,2 |
| Map | http://localhost:5173/map |
| Site list (sites.yml), the paste-links box and the site-discovery suggestions | http://localhost:5173/sites |
| Saved filters (with the instant-alert switch) | http://localhost:5173/filters |
| Keyword rules | http://localhost:5173/keywords |
| Disliked places | http://localhost:5173/locations |
| Settings (radius, home point, digest card) | http://localhost:5173/settings |
| Duplicates review | http://localhost:5173/duplicates |
| Activity: live browser, running and queued scans, needs you, done today | http://localhost:5173/activity (the screen comes through the dev server's `/live-browser/socket` proxy; the `live_browser` container publishes no port) |
| Scan health, next scheduled scan, "Skenuoti" / "Skenuoti visus" (`POST /api/scrapes/run`, `apps/listings/manual_scan.py`), needs-attention list and history | http://localhost:5173/scans (ScrapeRun rows written by `realestate_spiders.extensions.ScrapeRunRecorder`) |
| Older pages | `/` (dashboard), `/finder`, `/search`, `/searches`, `/preferences`, `/property/<id>`; `/ui` is the design-system page, not in the menu |
| Backend API | http://localhost:8000/api |
| Backend admin | http://localhost:8000/admin |
| OpenAPI docs | http://localhost:8000/api/docs |
| Nominatim | http://localhost:7070 |
| Mailpit UI | http://localhost:8025 |
| Older session browser (noVNC) | http://localhost:6080/vnc.html?autoconnect=1&resize=scale, only while `docker compose --profile session run --rm --service-ports session_browser <source>` runs; 127.0.0.1 only |
| Postgres | localhost:5433 (user: postgres / pass: postgres); every port is bound to 127.0.0.1 only, except the LAN gateway |
| LAN gateway (phones on the home Wi-Fi) | http://<Mac's Wi-Fi address>:5180 (`LAN_PORT`), the one 0.0.0.0 port; join link and QR on /settings or `pnpm lan`; refuses everything until sharing is on |

## Environment variables

The `.env` file (copied from `.env.example`) must define:

| Variable | Example | Notes |
|----------|---------|-------|
| `DJANGO_SETTINGS_MODULE` | `config.settings.dev` | Always `dev` locally |
| `DATABASE_URL` | `postgis://postgres:postgres@postgres:5432/realestate` | Note `postgis://` scheme, not `postgres://` |
| `CELERY_BROKER_URL` | `redis://redis:6379/0` | |
| `NOMINATIM_URL` | `http://nominatim:8080` | Internal Docker hostname, **not** `localhost:7070` |
| `SECRET_KEY` | (any random string) | Django secret key; with `DATABASE_URL`, one of the two settings with no default |
| `DEBUG` | `True` | Listed in `.env.example` but not read: `dev.py` sets `DEBUG = True`, `prod.py` sets `False` |

Everything else is optional and documented, with its default, in `.env.example`: `SCAN_PROPERTY_TYPES` (`house,plot`; set `house` for houses only), `INACTIVE_AFTER_MISSED_SCANS`, the scan retry variables, the e-mail (`EMAIL_*`, `NOTIFY_EMAIL`) and Telegram variables, the daily digest (`DIGEST_*`, `APP_BASE_URL`), instant alerts and reminders (`INSTANT_ALERT_*`, `REMINDER_*`), browser sessions (`BROWSER_SESSION_*`, `CAPTCHA_HANDLER`), the AI keys (`ANTHROPIC_API_KEY`, `TYPESAFE_API_KEY`, `JEV_*`), site discovery (`BRAVE_SEARCH_API_KEY`, `SITE_DISCOVERY_*`), Oxylabs (`OXYLABS_USERNAME`, `OXYLABS_PASSWORD`: aruodas is fetched through the Oxylabs Web Scraper API and is on the schedule only while both are set, `realestate_spiders/oxylabs.py`; no other source uses it, `scripts/wt.sh` blanks both), the dedup thresholds (`DEDUP_*`) and production settings. Every setting is read in `backend/config/settings/base.py` (scrapers: `scrapers/realestate_spiders/settings.py`), except `TYPESAFE_API_KEY`, which `apps/classifier/judge.py` reads from the environment at call time; a new tunable goes into `base.py` in its feature's block, with its variable added to `.env.example`. Never read or print the real `.env`.

## Testing

- Backend uses **pytest** with `pytest-django` and `model-bakery` for factories
- Test files go in `apps/<app>/tests/` (not a top-level `tests/` directory)
- Use `baker.make(Listing)` to create model instances in tests — don't write manual factory functions
- `conftest.py` at `backend/conftest.py` for shared fixtures (db, client, etc.); it also keeps every test away from Anthropic, TypeSafe, Telegram and Brave Search
- **Run tests through `scripts/wt.sh`.** It runs the suite for the checkout you are in (the main repo or a worktree of it) against a throwaway database named for that checkout (`realestate_<slug>`, pytest's test database `test_realestate_<slug>`), never the real `realestate` one, and blanks `ANTHROPIC_API_KEY` and `TYPESAFE_API_KEY` so no test can make a paid call. It also blanks the Telegram token and chat and `NOTIFY_EMAIL` and points SMTP at Mailpit, so a private app copy cannot message the owner. Its Celery uses Redis database 15, which no worker reads, so a task a test or private app queues never runs on the real workers; a private frontend's live browser socket points at `nt-wt-<checkout>-live`, never the stack's `live_browser`. It needs only `docker compose up -d postgres redis`.

```bash
bash scripts/wt.sh backend pytest -q --reuse-db                        # backend (whole suite)
bash scripts/wt.sh backend pytest -q --reuse-db apps/<app>/tests/test_x.py   # one file
bash scripts/wt.sh scrapers python -m unittest discover -s tests       # scrapers
bash scripts/wt.sh frontend pnpm check                                 # type check
bash scripts/wt.sh frontend pnpm build
bash scripts/wt.sh backend python manage.py makemigrations --check --dry-run
bash scripts/wt.sh backend pytest -q --create-db                       # once after a branch adds a migration
bash scripts/wt.sh up && bash scripts/wt.sh e2e && bash scripts/wt.sh down   # browser smoke suite
bash scripts/wt.sh clean                                               # when a worktree is finished
```

- **After a branch adds a migration, run `bash scripts/wt.sh backend pytest -q --create-db` once.** `--reuse-db` keeps the old `test_realestate_<slug>` schema, so tests fail on a missing column until it is rebuilt; then go back to `--reuse-db`.
- **`bash scripts/wt.sh clean` when a worktree is finished** (after `down`): it stops this checkout's containers, drops `realestate_<slug>` and `test_realestate_<slug>` and removes its `nt_wt_node_modules_<slug>` volume, and prints what it removed. It only touches what carries this checkout's path (or no path), and refuses the owner's `realestate`, `realestate_restored*`, `realestate_restorecheck*` and `realestate_drilltest*` names. Without it every worktree leaves two databases and a volume behind.
- **Two folders can flatten to one slug** (`feat-x` and `feat_x` are both `feat_x`). `wt.sh` labels every container and volume it starts with the checkout's absolute path and stores that path as the comment of each database it creates, and refuses (naming both paths) when a name it needs carries another path. Rename one folder when it says so. `bash scripts/test_wt.sh` proves the refusals and `clean` against throwaway names of its own.
- **A skipped test fails the run.** `backend/conftest.py` fails the session when a test skips that is not in `ALLOWED_SKIPS` (each entry with its reason). Fix why it cannot run: `wt.sh` mounts the two repo files outside `backend/` that tests read (`.claude/commands/evaluate.md`, `sites.yml`) read-only, and never the repository root or `.env`; a check that needs the scrapers package belongs in `scrapers/tests/`. Run these tests through `wt.sh`: with only `./backend` mounted they fail on a missing file.
- `bash scripts/test_hooks.sh` tests the two Claude Code hooks (below) with hook-shaped JSON; `bash scripts/test_wt.sh` tests `wt.sh`; both need no setup beyond the running Postgres for the second.

- Frontend smoke tests live in `e2e/` (stdlib `unittest` + Playwright, run in the scrapers image, no new dependency). `bash scripts/wt.sh e2e` reseeds the private database from `e2e/seed.py` (it refuses to run without the `NT_PRIVATE_APP=1` marker that only `wt.sh up` sets on the private backend, on any database not named `realestate_<slug>`, and on a restored copy's name) and exits non-zero on a failure. Run it after a frontend change that touches a page flow, and update the test when you change a flow on purpose.

- The long-running containers mount the main checkout and carry the real `.env`. In a worktree never use `docker compose exec|up|down|build|run` and never rebuild a shared image (`.claude/agent-rules.md`). `bash scripts/wt.sh up` gives a worktree its own private app copy (throwaway migrated DB, dev servers, no host ports); `shot` screenshots a page of it into `.shots/`; `down` stops it, always run it when done.
- **Scraper tests are stdlib `unittest`, and they run against whatever database `DATABASE_URL` names.** In the `scraper_worker` container that is the real database. Run them through `bash scripts/wt.sh scrapers ...` (a throwaway database), never with `docker compose exec scraper_worker python -m unittest ...`.

## Coding conventions

### Python (backend + scrapers)
- Python 3.12, type hints everywhere
- `ruff` for lint + format (line length 100, rules: E/F/I/B/DJ — see `backend/pyproject.toml`)
- Django apps go under `apps/`, never at project root
- Models declared with explicit `verbose_name` for admin clarity
- Use `gis_models.PointField(geography=True, srid=4326)` for all locations — geography type, not geometry
- Spatial queries use the ORM (`location__dwithin=...`), never raw SQL unless there's a real reason
- Tasks live in `apps/<app>/tasks.py` and are decorated with `@shared_task`

### Svelte / TypeScript
- Svelte 5 runes syntax (`$state`, `$derived`, `$effect`) — not the legacy `$:` syntax
- All API types come from `src/lib/api/schema.d.ts` (generated, never hand-edited). Regenerate it with `bash scripts/wt.sh openapi` after any backend API change; never write an API type by hand
- Calls to the API go through the typed clients in `src/lib/api/` (`activity.ts`, `app.ts`, `dedup.ts`, `digest.ts`, `keywords.ts`, `lan.ts`, `market.ts`, `scrapes.ts`, `sites.ts`, `system.ts`, built on the `http.ts` helpers `getJson`/`sendJson`). Add a call there when a page needs one; do not copy a call into a page. `client.ts` is the older client and stays as it is
- UI text is Lithuanian. Build pages from the primitives in `src/lib/ui` (`import ... from '$lib/ui'`), shown in every state on the `/ui` route; if one is missing, add it there and to `/ui`. `DESIGN.md` holds the rules
- Ground geometry (distance between points, a circle as a polygon, a circle's bounding box) lives in one module, `src/lib/geo.ts`. Import from it; do not write a second copy in a page or component
- URL is the source of truth for filter state — use SvelteKit's `$page.url` and load functions
- A page that lists ads builds its query with `toFeedQuery` and `Filters` from `src/lib/listings/query.ts` (the list, triage and the CSV export do; the map does through `toMapQuery`, which shares the one filters-to-API mapping), so a new filter works everywhere at once; the map's address takes the list's parameter names, with `type` and `hidden` as its own names for two of them (`src/lib/map/params.ts`)
- Tailwind for styling; no component libraries unless absolutely needed

### Scrapy
- One spider per source, named after the domain (`aruodas`, `domoplius`, ...)
- Spiders only extract; pipelines validate, geocode, and persist
- `DOWNLOAD_DELAY` minimum 3s, `CONCURRENT_REQUESTS_PER_DOMAIN: 1` — be polite. `RANDOMIZE_DOWNLOAD_DELAY` is off, so the delay is a true minimum (`scrapers/tests/test_polite_defaults.py` pins all three). robots.txt is not read (`ROBOTSTXT_OBEY = False`, the owner's decision of 2 Dec 2026; the same test pins it)
- HTTPCACHE is off by default so scheduled scans always fetch fresh pages. Set `SCRAPY_HTTPCACHE=1` to enable it for dev iteration without re-hitting sites
- Use `scrapy-playwright` only when the site requires JS rendering — default to plain Scrapy
- Before writing or fixing a spider, run `pnpm inspect <site>` and read `scrapers/recon/out/<site>-*/report.md` for real selectors, card containers, pagination and JSON endpoints
- Scraper unit tests are stdlib `unittest` in `scrapers/tests/` (no pytest in that image): `bash scripts/wt.sh scrapers python -m unittest discover -s tests`. They run against whatever database `DATABASE_URL` names, so run them through `scripts/wt.sh` (a throwaway database). `docker compose exec scraper_worker python -m unittest discover -s tests` also works but points at the real database: do not use it
- Numbers and plot sizes are read in one place: `spiders/listings/fields.py` (`number`, `whole_number`, `plot_ares`). A spider states its site's decimal mark (`DECIMAL_MARK`, taken from its saved pages) and passes it; "1,000" with no known mark is `None`, never a guess. Do not write another number regex in a spider
- Which sites are scanned, with which start URLs, schedule and property types, lives in the source registry `backend/apps/listings/sources.py`, not in the spiders or in the beat config. The registry is plain Python (no Django imports) because the scraper containers import it. A new site is a registry entry plus a spider; plots are a `plot` target switched on by `SCAN_PROPERTY_TYPES`
- A walk ends complete only on what was read, never on the site's words alone. A site that shows its result count ends a walk with `count_reached` (`base.py`: the walk has seen at least that many links); a pager must name the page that was asked for as the last. A walk that ends early counts live ads as removed
- Every ad page a spider reads and turns away on purpose (another kind, another district, a rental) adds exactly 1 to the stat `nt/details_skipped` (`self.crawler.stats.inc_value("nt/details_skipped")`), and nothing else adds to it. A kind the spider was never shown is logged as an error and skipped, never guessed
- A place written with its kind ("Laukžemės k.", "Darbėnų mstl.") is the genitive, not a town. Pass `city=fields.town_name(place)`: it gives "" for such a place, and `NormalizePipeline` then reads the settlement's own name from the address (`normalize.listing_city`). Do not strip the kind word in a spider
- A new spider is registered `enabled=False` and listed in `BUILT_NOT_YET_ENABLED` (`apps/listings/tests/test_sources.py`) until a real crawl's stored rows were read and someone who did not build it audited it. Every built source holds a schedule slot of its own (the same file tests it); agency scans sit before `DIGEST_HOUR` so their ads reach that morning's digest

## Conventions Claude Code should follow

1. **Run tests / migrations before declaring a task done.** `docker compose exec backend python manage.py migrate --check` should pass.
2. **Don't commit secrets.** `.env` is gitignored; only `.env.example` is committed.
3. **Don't pin to `latest` Docker tags.** Use specific versions (already set in `docker-compose.yml`).
4. **Geographic data is in EPSG:4326** (lat/lng). If you ever see EPSG:3857, that's web mercator — only for tile rendering, never for storage.
5. **Listing photos: link, don't re-host.** Store the source URL of each image; the frontend can hot-link via a thumbnail proxy if needed. Avoids copyright issues.
6. **Phone numbers / contact info: don't store.** Link to original listing for contact.
7. **Migrations are sacred.** Never edit a migration that's been applied. Create a new one.
8. **Nothing is ever deleted.** No code path deletes listings, marks, notes, price history, disliked places or saved filters. "Remove" and "undo" mean an `is_active=False` flag or a status change, with a reason (`inactive_reason`: `not_seen`, `gone`, `stale`, `manual`). Ads the scans can no longer reach are switched off with `manage.py retire_listings`, which never deletes either; a later sighting switches an ad back on. Migrations only add tables and columns. The Django admin cannot delete either (`NoDeleteAdminMixin` in `apps/listings/admin.py`, on every admin class of the listings, personal, search and classifier apps), and `apps/listings/tests/test_guard_rails.py` fails on a new ORM delete call or a new DELETE route that is not on its known list.
9. **Only registry sources can have attention items or session state.** In `apps/listings/attention.py`, `open_item` (behind `open_for_block`) and `record_session_status` call `get_source(name)` and raise `ValueError` for a name that is not in `apps/listings/sources.py`, so a test spider or a mistyped name never opens an item, writes a state row or sends a message.
10. **Tests never reach Anthropic, TypeSafe, Telegram, SMTP or a portal.** Mock at the boundary. `backend/conftest.py` turns Jev off and blanks the Anthropic key and the Telegram settings for every test; `scripts/wt.sh` blanks the AI keys, the Telegram settings and the e-mail recipient.
11. **No hard-coded radii or thresholds.** Put them in `backend/config/settings/base.py`, in the block of their feature, and read `settings.X`.
12. **Code, comments and commit messages are English; UI text is Lithuanian.**
14. **In zsh never name a shell variable `path`.** `path` is tied to `PATH` in zsh: assigning to it overwrites the command search path, and later commands fail with "command not found". Use another name (`p`, `file_path`).
15. **In zsh a command kept in a variable is not split into words.** `C="docker compose -f x.yml"; $C ps` runs nothing and says "no such file or directory" (on 28 Nov a watcher written that way left the scan worker off for two hours while its author reported it running). Use a function (`dc() { docker compose -f x.yml "$@"; }`) or a `bash` script, and after any start or stop read the container's state (`docker compose ps`) before saying what it is.

## Known gotchas

- **Site discovery only suggests.** `apps/listings/discovery.py` calls the Brave Search API and nothing else: it never fetches a result page, never adds a site to `sites.yml` and never starts a crawl by itself. Only the owner's "Pridėti į sąrašą" writes the file, and `DiscoveredSite` rows are never deleted (dismissed ones are not suggested again). With no `BRAVE_SEARCH_API_KEY` it is a silent no-op (no request, no `DiscoveryRun` row). Tests mock the HTTP session (`conftest.py` blanks the key); `scripts/wt.sh` blanks it too. The `sites.yml` `searches:` list must stay above `sites:` (`add_links` also copes with the other order). The `discover-sites` beat entry needs a `celery_beat` restart (`pnpm restart`) to pick up a changed schedule.

- **Nominatim import needs ~8 GB Docker memory.** With less, osm2pgsql dies with "server closed the connection unexpectedly" and Nominatim never answers, so every scraped listing whose address names no town the scraper knows is dropped as "Cannot geocode". Ads that name a known town (or a municipality: "Kretingos r. sav.") are kept with an approximate city-level pin, and the daily `regeocode_listings` job moves them once Nominatim answers. `pnpm start` warns below 6 GB.
- **Spiders use `async def start()`, not `start_requests()`.** Scrapy 2.20 no longer calls `start_requests()`; a spider that defines only that sends zero requests and still exits 0.
- **Nominatim's volume must be mounted at `/var/lib/postgresql/16/main`** (mediagis 4.5 runs PG 16). The old `/14/main` path left the DB in the container layer, so every `pnpm restart` silently re-imported for ~20 min and all scraped items were dropped meanwhile. The /scans page shows that as "Cannot geocode" drops.
- **Nominatim first boot is slow.** It downloads + indexes the Lithuania OSM extract, ~5–10 min. Watch logs with `docker compose logs -f nominatim`. Subsequent boots are instant.
- **GeoDjango on Apple Silicon / Linux ARM** can have GDAL version mismatches. The Dockerfile pins a working combo; don't change `python:3.12-slim` casually.
- **Scrapy from inside Docker network**: it talks to `nominatim:8080`, not `localhost:7070`. Use the `NOMINATIM_URL` env var.
- **The scrapers container shares the backend volume** (`./backend:/backend`) so it can import Django models for the write pipeline. Don't break this.
- **Scrapers container uses `profiles: ["manual"]`** — it doesn't start with `docker compose up`. You must explicitly run it with `docker compose run --rm scrapers ...`. The scheduled scans and `pnpm scrape` use the other scrapers-image services, `scraper_worker` and `live_browser`, which do start with `docker compose up` (concurrency 1 each: one spider at a time per worker).
- **Browser scans run in `live_browser`, on the `browser` queue, not in `scraper_worker`.** `CELERY_TASK_ROUTES` is a router (`apps/listings/routing.py`): `run_spider` for a source with fetch mode playwright or in `BROWSER_SESSION_SOURCES` goes to `browser`, the rest to `scraping`; `open_live_browser` goes to `browser`. That worker has concurrency 1 and one screen, so a scan and a profile opened for the owner wait for each other on purpose. A new route, a new queue or a new beat entry needs `pnpm restart` (the workers and beat read them at start); the `live_browser` image is built by the first `pnpm start` after it appears (`pnpm start --build` after a Dockerfile.live change). Its websocket (6080) is on the compose network only; the browser reaches it through the dev server proxy (`frontend/vite.config.ts`, Origin and Host checked), never a published port.
- **The older `session_browser` service (compose profile `session`) is not started by `docker compose up`.** `pnpm session` no longer uses it (it opens the profile in the live browser); run it by hand only as a fallback. It, the live browser and the scans share the `browser_profiles` volume through a lock file, so two of them never open one profile at once.
- **Scraper tests write to the database `DATABASE_URL` names.** In the containers that is the real one (a past test run opened fake needs-attention items there). Use `bash scripts/wt.sh scrapers ...`.
- **Old rows can jam removed-ad detection.** When a scan misses more than `LIFECYCLE_MAX_MISSED_SHARE` of a source's active ads, the mass-miss guard takes it for a broken scan, counts no misses, and opens a `mass_miss` needs-attention item that names the fix: `manage.py retire_listings --source <spider> --not-seen-since <date> --dry-run`, then without `--dry-run`.
- **A full Docker disk stops Postgres.** At 100% the database answers "No space left on device" and takes no writes. Images and build cache are what fill it, not the databases.
- **There is no command that restores over the live database, on purpose.** `pnpm restore-check <dump>` proves a dump restores (into `realestate_restorecheck_<time>`, dropped afterwards) and prints the manual steps: create a new database from the dump and change the database name in `DATABASE_URL`, so the old database survives.
- **A sold badge switches ads off only when a scan finishes, and never most of a source at once.** Spiders pass badge texts, `AvailabilityPipeline` drops a sold ad, and `store.settle_sold` applies the switch-offs at close unless the ads at risk are at least `SOLD_GUARD_MIN_COUNT` and more than `SOLD_GUARD_MAX_SHARE` of the source's active ads (a broken marker); then nothing is switched off and the run is partial.
- **A missed scan is judged by the schedule, not by elapsed hours.** `catch_up_missed_scans` (every `SCAN_CATCH_UP_EVERY_MINUTES` and on worker start) queues each target (house, plot) of a source that has no finished crawl since its last scheduled time (`tasks.missed_since`: the slot must be `SCAN_CATCH_UP_GRACE_MINUTES` old; a run up to `SCAN_CATCH_UP_SLACK_HOURS` before it counts). A crawl killed with its worker does not count: `tasks.close_dead_runs` closes a row left running past the source's time limit as `interrupted` at every check. Sleep, a stopped stack, a lost task and a killed crawl are all covered by that one rule. Health and the scan-problem message are judged per target too (`health.compute`, `notify.open_problems`): the worst target stands for the source, and `last_error` names it.
- **A living-area bound judges buildings only.** `min_area_sqm`/`max_area_sqm` in the list, the map, the export and saved filters go through `apps/search/filters.living_area_q`: a plot passes, a house with no area given does not.
- **On the map the shape is the type and the colour is the status.** Land is a square (small images made in `lib/map/AdMap.svelte`, symbol layers `ads-plot` and `approx-plot`), every building is round; add a status colour in `lib/map/pins.ts` and both shapes get it.
- **A scan cut at `max_pages` never counts removed ads.** `/scans` warns after `SCAN_CAP_WARN_AFTER` such scheduled scans in a row; the fix is a higher `max_pages` for that source in `apps/listings/sources.py`.
- **A scan that reads its lists to the end and finds none of ours is ok, not empty.** A small agency often has nothing in the district. `apps/listings/scrape_runs.lists_none_of_ours` records such a run ok when the crawl finished, every walk ended (or met the site's own "nothing listed"), and every ad page that was followed was stored or counted in `nt/details_skipped`; without it two such scans in a row sent the "nothing found twice" message. When the source still holds an active ad of that type the run stays `empty` (`holds_active_ads`): no page can tell a sold ad from a filter that drifted, so the last ad of a small source is retired by a person with `manage.py retire_listings`.
- **Stage, viewing date and reminder belong to the property, not to one portal's ad.** They live on `ListingMark`; read them folded over the property's listings (`apps/personal/marks.fold_marks`), write them with `PUT /api/me/listings/{id}/mark` (a partial body; `null` or `""` clears). "Rejected" is a stage, never a delete. "Slėpti" is not a stage: it is `ListingMark.hidden_at` (`hidden` in the mark body), folded like the reminder, and the feed's `is_hidden` is "in a disliked place OR hidden by the owner", so every view that leaves hidden ads out leaves both out. The list, triage, the export and the map leave rejected properties out by default (`hide_rejected`, set in the shared filters mapping of `lib/listings/query.ts`, so `toFeedQuery` and `toMapQuery` both send it unless the stage filter names "rejected"); `/progress` always shows them.
- **The listings of one property carry one mark, and notes are joined, never replaced.** When dedup joins listings (`classifier/dedup.py` `file_same`, `_rejoin`) it calls `personal.services.reconcile_property_marks`, which writes the folded mark to every listing and never clears a field; `marks.fold_notes` shows every distinct note, newest edit first. Groups merged before 27 Nov are caught up with `manage.py reconcile_marks --dry-run`, then without the flag. "Naujas", the newest sort and a row's `first_seen_at` use the property's earliest sighting (`feed._property_first_seen`), so a re-post is not new.
- **The messages leave out what the list leaves out.** The digest, instant alerts and similar ads go through `apps/personal/queries.not_dismissed`: a property set aside with Slėpti, rejected, or beyond the settings distance limit is not announced, also not when its price drops. Change that rule in that one function.
- **The nightly backup fails closed.** `listings/tasks.py` runs `pg_dump` from an argument list (no shell pipeline), writes `realestate_<time>.sql.gz.partial`, and renames it only after the gzip stream decompresses and holds pg_dump's completion marker; the rotation runs only then, and a failure sends a notice through `channels.send`. The backend image's `pg_dump` (17) is newer than the server (16.4), so a nightly file opens with `\restrict`, sets `transaction_timeout` and closes with `\unrestrict`, which the server's own tools reject. `pnpm restore-check` and the restore steps it prints leave out exactly those three lines (`NEWER_ONLY_LINES` in `scripts/stack.sh`; none carries data), so nightly files pass the drill. Pinning the client to major 16 would not remove `\restrict` (every 2025 minor release writes it); only a server at 16.10 or newer reads it.
- **The change log is not the price history.** `ListingChange` (written in `store._record_changes`) holds what else the seller changed; prices stay in `PriceChange`. For reserved, land purpose and utilities the old value is re-read from the stored `raw_data`, so a column that was never filled is not logged as a change.
- **One signature filter, and a parser's cut is never the seller's change.** `apps/listings/signature.py` is the one filter for broker signatures and contact lines: the spiders call `clean_lines` (through `spiders/listings/text.py`), and the store compares a stored description without the pieces the filter now cuts (`without_cut_signature`), so a rewritten text logs no "description changed". Whole lines go for a contact label, a separator and a short job title with the name above it (measured without its contact); contacts and "call me"s are judged by their sentence, never their line (on 28 Nov the whole-line rule took a 233-word paragraph that opened with "SKAMBINKIT, ..." and "reikia kreiptis į savivaldybę" with it). A contact sentence (a cue with a number or e-mail; in a stored text what the scrub left of one) goes, with a lone name beside it; one that also holds a number with a unit keeps the fact and loses the number and its cue word, unless a capitalised word stands beside the contact (it may be a name): then it goes whole. A line that is one contact sentence goes whole, as always. A call-me sentence goes with the pitch's questions before it, unless it names no one and no contact and states a fact (an authority to apply to, a number with a unit, who sells) or follows real content ("Kaina derinama, skambinkite."; one that opens with the call-me or a lead-in such as "Dėl …", "Daugiau informacijos", "Jei …", "Kviečiame …" still goes); a name with its job title and a signature glued into a kept sentence go too. What a removed number leaves (",," ",.") reads as plain punctuation on both sides. A lone name line (two or three words, Title Case or capitals, no heading word, no closing colon) goes when it stands directly above or below a line cut as a job title or a contact, and so does a line that is only a name and a number; "Telefonu :", "Telefonai:" and one agency's "e.l.;" are labels, and "vadovas / vadovė" (the noun, not "vadovaujantis") is a job title. The scrub also knows the "8+370…", "0+370…" and "06…" (nine digits) spellings stored ads used. A full stop after an abbreviation or an initial ("kv.m.", "proc.", "val.", "J.") does not end a sentence. The retired whole-line rule is kept in `signature.py` for one comparison only (`signature.back_from_retired_rule`, `store._retired_rule_quiet`): until `SIGNATURE_ROLLOUT_QUIET_UNTIL` a call-me sentence it cut that comes back (kept today as a fact) is the parser's change; until the shorter `SIGNATURE_RETIRED_LINES_QUIET_UNTIL` (default 2026-11-30: every over-cut ad is active in a source scanned each morning) so is a whole line coming back in a text with line breaks, which the two texts cannot tell from a line the seller added; a sentence added to a text with no line breaks is always logged. `backend/conftest.py` closes both windows for every test. Delete the retired rule and its caller after the later date. Two descriptions that are equal once the filter has read both (`strip_signature`, in `store._changes`) are no change either: the stored-side reading cuts a line that only looks like what the scrub left of a contact line ("... suteiksiu telefonu.", no number on the page) while the page side keeps it, so such a line may leave with `scrub_descriptions` and come back with the next scan. A line that says who sells ("Parduoda savininkas, tel. ...") keeps the fact and loses only the contact. The page side cuts a contact line by its number, which the stored text no longer has (the scrub also removes the label: "Daugiau informacijos tel. ..." was stored as "Daugiau informacijos"), so no stored-side rule can know every leftover: until `SIGNATURE_ROLLOUT_QUIET_UNTIL` (default 2026-12-05) a description that only lost a few short runs of words, nothing added or replaced, logs no change either (`signature.only_short_cuts`, `store._rollout_quiet`; `backend/conftest.py` closes that window for every test). After the date that path is dead; a source first scanned later (one that was blocked) can then log such a cut as a change. `manage.py scrub_descriptions [--dry-run] [--all]` applies the filter to stored texts of ads no scan sees again. Do not add a second contact or signature regex in a spider.
- **An instant alert row is written only after a channel delivered the message.** `InstantAlert` rows with empty `channels` were only counted in a flood message (`INSTANT_ALERT_FLOOD_AFTER`), not listed; the digest tags only listed ones. A new beat entry or interval needs a restart of `celery_beat` (`pnpm restart`).
- **Django settings split**: `config/settings/base.py`, `dev.py`, `prod.py`. Use `DJANGO_SETTINGS_MODULE=config.settings.dev` in `.env`.
- **Only the app's own pages may change things, and only its own Host names are answered.** There is no login on localhost; `apps/personal/origin.py` (`OriginMiddleware`, right after `SecurityMiddleware`) is the wall instead. A Host that is not in `APP_HOSTS` (plus `LAN_HOST`) gets a plain 400. Every request that is not GET, HEAD, OPTIONS or TRACE, and the GETs listed in `WRITING_GETS`, gets 403 when its `Origin` is not one of the app's own (`APP_ORIGINS`, `APP_BASE_URL`, `LIVE_BROWSER_ALLOWED_ORIGINS`, `http://LAN_HOST:LAN_PORT`, the backend's own address) or it says `Sec-Fetch-Site: cross-site`. A request with neither header passes (curl, tests, the workers). Opening the app at another address, or reaching the backend by another name, needs that address in `APP_ORIGINS` or `APP_HOSTS` (`.env`); a new GET route that changes something goes into `WRITING_GETS`; after the Mac's Wi-Fi address changes, a phone's writes are refused until `pnpm restart` re-reads `LAN_HOST`. Probe the live app at `127.0.0.1`, not `localhost`: another project's dev server may hold `[::1]:5173`.
- **The LAN gateway is the one port on 0.0.0.0, and every new API route or page is denied there until it is on the allowlist.** `lan_gateway` (nginx, `lan_gateway/`, off in `prod.yml`) lets phones on the home Wi-Fi read and mark ads; it asks `GET /api/lan/auth` about every request, and `backend/apps/personal/lan.py` decides (sharing on, the `nt_lan` cookie equal to the current key, method + path on `API_RULES`/`PAGE_RULES`/`ASSET_RULES`). `LanGatewayMiddleware` applies the same rules to every gateway API request. A page a phone should use needs its route and every API call it makes added there, with tests in `apps/personal/tests/test_lan.py` and `e2e/test_lan.py`; hide links to Mac-only pages with `macOnlyShown()` from `src/lib/lan.svelte.ts`. Never add a route to the allowlist that changes settings, filters, keywords, scans or sends anything. The Mac's address reaches the backend as `LAN_HOST`, read on the host by `pnpm start`/`restart`; a plain `docker compose up` leaves it empty.

## Data principles

- **Every listing must link to the original ad** (`source_url`). This is shown in every UI context: listing cards, detail panels, property reports. Never display scraped data without a link back to source.
- **Clean up marketing BS** from listing descriptions using the AI cleanup service (`apps/classifier/services.cleanup_description`). Remove fake urgency, exaggerated praise, agent self-promotion. Keep only factual property information.
- **Cite government data sources** in the UI: "Šaltinis: GeoPortal NTKR", "Šaltinis: Infostatyba", etc.

## Don't do

- Don't add Node dependencies for things that have Python equivalents (and vice versa).
- Don't create Django apps for tiny features — extend existing ones first.
- Don't bypass the Scrapy item pipeline by writing directly to the DB from a spider.
- Don't hardcode 5000 (5 km) — read from `settings.DEFAULT_SEARCH_RADIUS_M`.
- Don't scrape Aruodas without `scrapy-playwright` + `curl_cffi`. Plain Scrapy will get you blocked instantly.
- Don't editorialize about developers in the UI. Stick to facts (permit counts, dates, sizes). Don't claim quality / reputation unless sourced.
- Don't republish gov PDFs. Link to source. Cache locally for our extraction pipeline only.
- Don't pay for Registrų centras NTR API in MVP. Use only free GeoPortal cadastre + Infostatyba.

## Government data — guiding principles

Phase 7+ adds Lithuanian government data sources. Read `GOV_DATA_SOURCES.md` first.

- **GeoPortal WFS layers** are real OGC services. Use a proper WFS client (e.g., `OWSLib`), not bespoke scraping.
- **JAR open data dump** is downloaded as a CSV/JSON file and bulk-imported. Refresh monthly. Filter to NACE codes 41.10, 41.20, 68.10, 68.20, 68.31.
- **Infostatyba and TPDRIS need scraping** (no official API). Same Scrapy patterns as listing sites, same throttling rules. Cite sources in UI.
- **PDF extraction**: territorial plans are mostly PDFs. Use `pymupdf` for text, `tesseract` (via `pytesseract`) for scanned ones. Then run an LLM extraction pass to pull structured facts (max height, allowed uses, density). Store extracted data with `extraction_confidence`.
- **Cite everything in the UI**: "Source: TPDRIS, last synced 2024-12-01". Trust matters when surfacing gov data.
- **Polish and incomplete data is normal**. Some plans have no shapefile, only a PDF map. Flag missing data rather than guessing.

## Build process — The Loom

Development follows a TDD loop called "the loom": RED → GREEN → REFACTOR → REVIEW → IMPROVE → REPEAT.

### Custom commands

| Command | Purpose |
|---------|---------|
| `/project:build` | Main build loop — finds next task, runs TDD loom, self-improves |
| `/project:build Task 0.2` | Build a specific task |
| `/project:tdd <description>` | Single RED→GREEN→REFACTOR cycle for one behavior |
| `/project:review-improve` | Review recent work + improve the build process itself |
| `/project:next` | Show the next task from BUILD_PLAN.md |
| `/loop /project:build` | Continuous mode — keeps building tasks until phase is done |

### How the loom works

1. **Orient** — read BUILD_PLAN.md, check services, break task into testable units
2. **RED** — write one failing test (must fail, not error)
3. **GREEN** — write minimum code to pass (nothing extra)
4. **REFACTOR** — clean up while all tests stay green
5. **REVIEW** — check against CLAUDE.md conventions
6. **IMPROVE** — update skills/hooks/settings if the process had friction
7. **Repeat** — next unit, next task

### Self-improvement

The build process updates itself. After each task, the loom checks:
- Were there permission prompts for safe commands? → updates `.claude/settings.json`
- Was a convention missing? → proposes CLAUDE.md addition
- Was a build step unhelpful? → edits `.claude/commands/build.md`
- Was there a non-obvious learning? → saves to memory

### Hooks (automatic)

| Trigger | Hook | What it does |
|---------|------|-------------|
| After editing `.py` file | `check-syntax.sh` | Fast syntax check (no Docker, catches errors before test run) |
| After running `pytest` | `post-test-report.sh` | Reminds which loom phase you're in if tests fail |

### Decision policy

The build loop runs **fully autonomously** across phases. Do NOT ask the user for confirmation to move to the next phase — just proceed. The only things that require user input:
- Data model design (fields, relationships)
- Ambiguous BUILD_PLAN.md requirements
- Trade-offs between valid approaches

### Commit policy

**Commit after every completed phase.** After all tests pass and lint is clean for a phase:
1. Stage all changed files
2. Create a descriptive commit (what was built, not just "phase X")
3. Then immediately continue to the next phase

Never wait for user confirmation to commit or to start the next phase.

### Parallelism

**Use parallel agents and worktrees wherever possible.** When two tasks are independent (e.g. backend + frontend, two different Django apps, spider + API), launch them as parallel agents. Use `isolation: "worktree"` for agents that modify the same files. This is the preferred way to work — serial execution is only for dependent tasks. Each worktree tests through `scripts/wt.sh` (see Testing); `.claude/agent-rules.md` has the rules for agents working in parallel.

## When in doubt

Read `BUILD_PLAN.md` for the current phase's scope.
