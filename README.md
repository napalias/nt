# NT Paieška — Real Estate Research for Lithuania

A private tool for finding a house or a land plot in the Kretinga area. It scrapes listing portals every day, puts the same property from different portals on one card, and keeps your own marks on top: favourites, notes, places you do not like, saved filters, keyword scores. Government data (permits, planning documents, cadastre, restrictions) sits behind the same map. It runs on your own computer in Docker and listens on `127.0.0.1` only, with one exception you switch on yourself: phones and other devices on your home Wi-Fi can read and mark ads (see [Phones and other devices on the home Wi-Fi](#phones-and-other-devices-on-the-home-wi-fi)).

Nothing is ever deleted. "Remove" always means "switch off" (an inactive flag with a reason), so a mistake can be undone. The UI is in Lithuanian.

## Pages

Open http://localhost:5173. The header shows the four pages used most (Skelbimai, Peržiūra, Eiga, Žemėlapis); the rest, saved filters included, are under **Daugiau** (More).

| Page | Name in the UI | What it is for |
|------|----------------|----------------|
| `/listings` | Skelbimai | The main list. One card per property, with a link to every portal that has it. Views: all, new, favourites, hidden, inactive, rejected ("Atmesta"). Sort by newest, keyword score, price, biggest price drop, distance from home. Favourite, note, "Nepatinka ši vieta" (hide ads near a place). Filters in the address bar, or a saved filter. Also on each card: a "Rezervuotas" badge, land purpose and utilities, how long it has been advertised and how often the price was cut, your stage (changeable in place) and "Lyginti". More filters: house size from (m²; it narrows the houses and leaves land in the list), hide reserved, stage, and for plots purpose and utilities; sort by longest on the market. "Atmesti" on a card (or the stage "Atmesta") takes a property off the list, triage, the map and the export; it shows only in the "Atmesta" tab, where "Grąžinti" brings it back. "Slėpti" is the softer one, for "not now, maybe later" (the price, say): the property leaves the list, triage, the map and the export the same way, but waits in the "Paslėpti" tab beside the ads a disliked place hides, keeps its stage, and comes back with "Rodyti". "Google Maps" (on every card, the ad page, triage and the map card) opens the place in a new tab: the exact pin when the portal gave one, otherwise the address as written with the town and municipality, so a street or town is found even when our pin is only approximate. "Eksportuoti CSV" downloads the current list for Excel; "Peržiūrėti naujus" opens triage with the same filters. |
| `/listings/<id>` | (ad page) | One property: all its portals, photos, facts, your note, your stage with a viewing date and a reminder, the price against similar ads nearby (with how many it was compared to), similar ads, price history, and what else the seller changed ("Pakeitimų istorija"). "Spausdinimo lapas" is a one-page sheet to take to a viewing. |
| `/triage` | Peržiūra | The new, unseen ads one at a time, with keys: F like, S skip, X reject, N note, V dislike the place, O open the original, Z back (undoes the decision). It uses the list's filters. Reject sets the stage "Atmesta"; nothing is deleted. |
| `/progress` | Mano eiga | Where each property stands: Skambinti, Suplanuota apžiūra, Apžiūrėta, Derybos, Atmesta. A viewing date and a reminder per property, and a strip with the next viewings and due reminders. |
| `/compare` | Palyginimas | Two to four ads side by side, one row per fact, the best price and size marked, "Tik skirtumai" hides equal rows. You get there from the "Lyginti" buttons and the bar they open. |
| `/map` | Žemėlapis | The same ads as pins: a house is round, land is a square, the colour is the status (new, favourite, price dropped...). Disliked areas are shaded and the home point is shown. Rejected properties are off the map unless "Rodyti paslėptus" is on. |
| `/filters` | Filtrai | Saved filters: price, property type, plot size, keywords. A filter is switched off, never deleted. The digest uses them, and "Pranešti iškart" on a filter sends a new matching ad within minutes. |
| `/keywords` | Raktažodžiai | Word-stem rules with weights. An ad's score is the sum of the weights of the rules it matches. Changing a rule re-scores every ad. |
| `/locations` | Nemėgstamos vietos | Places whose ads you do not want to see: radius, undo. |
| `/settings` | Nustatymai | Default radius, home point, maximum distance from home, the daily digest card (status, preview, send now), and "Telefonas ir kiti įrenginiai" (let phones on the home Wi-Fi in, their link and QR code, sign them all out). |
| `/duplicates` | Dublikatai | The same property on several portals. Clear matches are merged by the system; unsure pairs wait for you. A wrong merge can be undone. |
| `/activity` | Veikla | What runs now and what waits, what needs you, and what got done today. On top, the **live browser** ("Gyva naršyklė"): a real Chromium on the server that you watch and drive. The scans of browser sources run there where you can see them; "Atidaryti naršyklę" opens a source's profile for you (log in, pass a check); a scan that meets a CAPTCHA opens the blocked page there by itself. "Uždaryti" or "Sutvarkyta, nuskaityti" then scans the source again in the same browser. |
| `/scans` | Nuskaitymai | Is each source working, when it ran and runs next, a button to scan one source or all now, what needs your attention (CAPTCHA, login), and the history of every scan with its drop reasons. |

Undo: an action that can be taken back (a stage, a hidden ad, a disliked place) shows a message at the bottom with **Atšaukti** for ten seconds. The clock waits while the pointer or the keyboard focus is on the message, and **Alt+Z** jumps to its button from anywhere outside a text field (Esc closes it and puts the focus back). A form with unsaved edits asks before you leave it.

Older pages that still exist (under **Ankstesni puslapiai**): `/` (dashboard), `/finder` (Atranka, ads evaluated by the AI against `HOUSE_CRITERIA.md`), `/search` (Paieška, full-screen map with radius search and the government layers), `/searches` (Paieškos, old saved searches), `/preferences` (Prioritetai, what the AI learned from your likes and dislikes), `/property/<id>` (plot report). `/ui` is the design-system page used while building; it is not in the menu.

## First start

```bash
pnpm start          # starts Docker if needed, boots every container, migrates, prints URLs
```

`pnpm start` creates `.env` from `.env.example` if `.env` is missing. Open `.env` and check it before the first scan; every variable is explained in `.env.example`.

- **Docker memory.** Nominatim (the geocoder) needs about 8 GB for its first import. With less, the import dies and Nominatim never answers. `pnpm start` prints a warning when Docker has under 6 GB (Docker Desktop, Settings, Resources, Memory).
- **First boot is slow.** The first boot builds the images and Nominatim downloads and indexes the Lithuania extract, about 5 to 10 minutes. Follow it with `pnpm logs nominatim`.
- **Without Nominatim.** A scraped ad whose address names a town the scraper knows gets that town's centre as an approximate pin (precision "city") instead of being lost. The daily job `regeocode_listings` asks again later and moves the pin when the answer is better. An ad whose address names no known town is dropped and counted as such on `/scans`.

## Day-to-day commands

All from the repo root.

```bash
pnpm start            # boot everything, migrate, print URLs
pnpm start --build    # rebuild images first (after a Dockerfile or dependency change)
pnpm stop             # stop every container (data volumes are kept)
pnpm restart          # stop, then start
pnpm logs             # follow the logs of every service; pnpm logs scraper_worker for one
pnpm status           # list containers
pnpm scrape           # scan the main portals now (domoplius, skelbiu, alio, realu), 2 pages each
pnpm scrape alio 5    # one spider, 5 pages (a browser source is queued for the live browser)
pnpm inspect domoplius            # map a site before writing or fixing a spider
pnpm session <source> [url]       # open a source's profile in the live browser (/activity)
pnpm session-status <source>      # who holds that profile
pnpm session-release <source>     # remove a lock left behind by a process that died
pnpm lan              # the phones' join link and QR code in the terminal (only while sharing is on)
pnpm sites            # every site in sites.yml and its state: on, off, skip, NEW (no crawler yet)
pnpm discover         # search for ad sites you do not scan yet now (needs BRAVE_SEARCH_API_KEY)
```

**Adding a site.** `sites.yml` in the repo root lists every site the app checks; the **Svetainės** page (`/sites`, Sistema menu) shows it with each site's state. Found some that are missing? Paste the links (any text, one or many) into the box on that page, or copy them and run `pnpm sites add`; a site already listed is named, not added twice. Or add an item to the file by hand with its `name` and `url` (no `spider`). Then type `/project:add-sites` in Claude Code: it checks robots.txt and the terms, maps the site, builds and tests the crawler, and links it in the file, or marks it `status: skip` with the reason (a login wall, Facebook, a page with no ads).

**Finding more sites (site discovery).** The app can search for ad sites you do not scan yet, through the official [Brave Search API](https://brave.com/search/api/). It is off until you turn it on:

1. Get an API key at https://brave.com/search/api/. Check Brave's current plan and price first; the free plan is rate limited to about one request a second, and the app waits 1.1 s between requests.
2. Put `BRAVE_SEARCH_API_KEY=<your key>` in `.env` and run `pnpm restart`.

Then every Monday at 06:30 (Vilnius), and whenever you press "Ieškoti dabar" on `/sites` or run `pnpm discover`, the app sends the phrases from the `searches:` list at the top of `sites.yml` (houses, farmsteads and land plots in the Kretinga district; edit them in the file, at most 10 are sent per run) to Brave. Sites that are not in `sites.yml`, not on the built-in ignore list (`SITE_DISCOVERY_IGNORE_HOSTS`) and not dismissed before appear under "Pasiūlymai iš paieškos" on `/sites`, each with a few example ads. "Pridėti į sąrašą" puts the site into `sites.yml` as a site waiting for a crawler (then `/project:add-sites`, as above); "Nedomina" dismisses it for good. **Only the search phrases and the key are sent to Brave.** The app fetches no result page, and it only suggests: nothing is added or crawled by itself. A rejected key or a rate limit is shown on the page ("Raktas netinka", "Per daug užklausų"). Without a key it does nothing at all. After changing the schedule variables, run `pnpm restart` (beat reads them on start).

URLs:

| Service | URL |
|---------|-----|
| Frontend | http://localhost:5173 |
| Activity and the live browser | http://localhost:5173/activity |
| Scan health and history | http://localhost:5173/scans |
| Backend API | http://localhost:8000/api |
| API docs | http://localhost:8000/api/docs |
| Admin | http://localhost:8000/admin |
| Mailpit (local mail inbox) | http://localhost:8025 |

Every port is bound to `127.0.0.1` except one: the LAN gateway on port 5180 (`LAN_PORT`), which lets nothing through until you switch sharing on (next section). Postgres is on `localhost:5433`. The live browser's screen has no port of its own: it reaches `/activity` through the frontend only, and the LAN gateway refuses it.

## Phones and other devices on the home Wi-Fi

A phone, tablet or another computer on the same Wi-Fi as the Mac can open the list, an ad, the map, compare, triage and progress, and mark ads: favourite, note, stage, viewing date and reminder, "Slėpti" / "Rodyti", "Atmesti", seen, "Nepatinka ši vieta" and its undo. Everything else stays on the Mac: settings, saved filters and keywords (a device can pick a saved filter, not edit one), disliked places, duplicates, scans and the needs-attention list, the CSV export and print sheet, the API docs and admin, and anything that starts a scan or sends the digest. A device does not move the "new since the last visit" clock; that stays the Mac's.

**Turn it on.** On the Mac open **Nustatymai → Telefonas ir kiti įrenginiai** and switch on "Leisti namų Wi-Fi įrenginiams". The card shows a link and its QR code. Scan the QR code with the phone's camera (or open the link): the phone lands on the list and stays signed in for a year. `pnpm lan` prints the same link and QR code in the terminal. The first time a device connects, macOS may ask whether to allow incoming connections for Docker: allow it.

**Who can use it.** Anyone on the home Wi-Fi who gets this link can see and mark ads, so share it only with people you trust. The connection is plain HTTP inside your home network. Never forward port 5180 on your router: that would put the door on the internet.

**The link changes when the Mac's address changes** (for example after the router restarts). `pnpm start` and `pnpm restart` read the Mac's current address; after a change, run `pnpm restart` and scan the new QR code. If the card says the address is unknown, find it in System Settings → Wi-Fi → Details → IP address and open `http://<address>:5180` followed by the path the card shows.

**Sign every device out** with "Naujas raktas" on the same card: the old link and every device's sign-in stop working at once, and devices you still want need to scan the new QR code. Switching sharing off refuses every device until you switch it back on; the same link then works again.

**How it works.** The `lan_gateway` container (nginx, `lan_gateway/`) is the only way in from the network. Before it passes on any request it asks the backend, which checks three things: sharing is on, the device holds the sign-in cookie from the current link, and the page or API call is on the allowlist in `backend/apps/personal/lan.py`. Everything else is refused, so a page or API route added later stays Mac-only until it is added there. Hot reload is off for devices, so after a code change reload the page on the phone.

Your real database needs no fake data, and never gets any: `seed_listings` (made-up ads under real portal names) refuses to run anywhere but a private test copy of the app (`bash scripts/wt.sh up`, then `bash scripts/wt.sh app python manage.py seed_listings 20`). Nothing is ever deleted, so fake ads in the real database would stay in your list, the digest and the alerts for good.

## Scanning websites

Scans run by themselves once the stack is up. Celery beat queues one scan per enabled source every day (times and start URLs are in `backend/apps/listings/sources.py`, the one registry that also drives `/scans`), and the `scraper_worker` container runs them one at a time. Sources that need a real browser (Infostatyba, TPDRIS, and any source in `BROWSER_SESSION_SOURCES`) run in the `live_browser` container instead, also one at a time, in a visible browser you can watch on `/activity`. A failed scan is retried after 10, 30 and 90 minutes; a scan whose time passed while the computer slept or the stack was off is run late: every 10 minutes, and when a worker starts, each source that has not been scanned since its last scheduled time gets one scan, queued 10 minutes apart. So after you open the lid in the morning the missed scans start within minutes. Watch with `pnpm logs scraper_worker`.

Every run is recorded: pages, ads found, new, updated, dropped and why. See them on `/scans`.

`/scans` also shows, per source, when it last ran and when it runs next ("rytoj 06:00, po 9 val.", or "Vyksta dabar" / "Eilėje"). "Skenuoti" starts one source now and "Skenuoti visus" starts every source on the schedule. The scan takes the normal road (the right worker, recorded on the page, polite delays kept), and a source that is running or already waiting is not queued twice. A paused source cannot be started from the page. The phone (LAN) view cannot start scans.

An ad that is missing from 3 complete, healthy scans in a row is switched off with a reason (`INACTIVE_AFTER_MISSED_SCANS`). A scan that was blocked, failed, capped at its page limit or that lost most known ads at once counts as no scan. When the ad shows up again it is switched back on with your favourite and note intact.

`pnpm inspect` writes `scrapers/recon/out/<site>-<time>/report.md` (selectors, forms, card containers, pagination, JSON endpoints, bot-check flag), `pages.json` and screenshots. Presets are listed in `scrapers/recon/SITES.md`. It honours robots.txt, waits between requests and blocks every non-GET request.

Raw spider runs:

```bash
docker compose run --rm scrapers scrapy crawl domoplius -a max_pages=2
docker compose run --rm scrapers scrapy crawl infostatyba -a max_pages=5
docker compose run --rm scrapers scrapy crawl tpdris -a max_pages=5
```

### Oxylabs Web Scraper API

Copy the Oxylabs block from `.env.example` into your local `.env` and fill in
`OXYLABS_USERNAME` and `OXYLABS_PASSWORD` with your Web Scraper API user credentials.
Keep `OXYLABS_SOURCES` empty while testing the credentials. Rebuild the scraper image to
pick up the required Scrapy version. The smoke test fetches one sample page without writing listings.

```bash
docker compose build scrapers
docker compose run --rm --no-deps scrapers python -m realestate_spiders.oxylabs
```

To use Oxylabs for a listing spider, add its name to `OXYLABS_SOURCES` in `.env`. Use commas for
multiple spiders. This routes public GET requests through Oxylabs after Scrapy checks robots.txt.
Scans use the spider's default downloader when credentials are missing. If Oxylabs fails during
a scan, the scraper retries the affected request through the default downloader and uses it
for the rest of that scan. For scheduled scans, apply the new environment with
`docker compose up -d --build scraper_worker`. The Aruodas spider uses Playwright and is
disabled in the source registry. Its [robots.txt](https://www.aruodas.lt/robots.txt) disallows
this crawler.

## Land plots

Scheduled scans cover houses and land plots. To scan houses only, add this line to `.env` and run `pnpm restart`:

```
SCAN_PROPERTY_TYPES=house
```

The list, triage and the map each have a Namai / Sklypai switch to show one type or both.

Six sources have a plot target: realu, domoplius, capital, meguvosbustas, pamario-nt and alginosnt. The mixed-feed sources (alio, skelbiu, kretingosskelbimai) have none.

## Management commands

Run them as `docker compose exec backend python manage.py <command>`. Add `--help` to any of them.

| Command | What it does |
|---------|--------------|
| `backfill_listing_fields [--dry-run]` | Fills a blank address key and gives every priced ad without price history its first price row. Safe to run again; never deletes and never overwrites a value that is there. |
| `retire_listings --source <spider> --not-seen-since <date> [--property-type <type>] [--dry-run]` | Switches off (never deletes) the active ads of one source that no scan has sighted since a date. `--source` and `--not-seen-since` are required. The date is ISO (`2026-11-01`, the start of that day, or `2026-11-01T08:00`), not in the future. `--property-type` is one of `house`, `flat`, `plot`, `commercial`, `cottage`, `part_of_house` (default: every type of the source). `--dry-run` shows what would go and writes nothing. Retired ads get the reason "manual", show under **Neaktualūs**, and a later sighting by a scan switches them back on. Favourites, notes and price history are untouched. |
| `send_digest [--dry-run] [--force]` | Sends the daily digest now, or only prints it with `--dry-run`. `--force` sends even if one already went out today (an ad is still never sent twice). |
| `regeocode_listings [--limit N]` | Geocodes again the active ads that only have a city-level or blank pin. Default limit is `REGEOCODE_BATCH_SIZE`. Also runs daily from beat. |
| `regeocode_listings --wrong-pins [--dry-run]` | Finds active ads sitting on a wrong geocoder pin and counts them by kind: **junk** (the address was looked up as a bare abbreviation such as "k." or "m.", which landed on an airfield taxiway in Šiauliai or a street in Salantai), **stale** (a lookup the app no longer makes for that address) and **far** (more than `GEOCODE_FALLBACK_MAX_KM`, 50 km, from the municipality the address names). Without `--dry-run` it looks each one up again. A junk or far pin moves to the new answer, or to its municipality (shown as approximate) when nothing answers; an ad with neither is left and counted as unresolved. A stale pin may still be right, so it moves only to an answer at least as precise as the pin it has; otherwise it stays and is counted as kept (the dry run cannot tell which will be kept, since it asks nothing). Run it with `--dry-run` first. Never deletes anything. |
| `reconcile_marks [--dry-run]` | Gives every copy of a merged property the same mark: the latest stage, viewing time and reminder, "seen" on all copies, notes joined. For groups merged before 27 Nov 2026; newer merges do it themselves. Never clears a field. Dry run first. |
| `scrub_descriptions [--dry-run] [--all]` | Cuts the broker's signature, contact lines and "call me" sentences from stored descriptions of ads no scan sees again (inactive ads). A "call me" word takes its sentence, never the whole paragraph around it. `--all` takes the active ads too; they lose theirs at their next scan anyway. Logs no "description changed". Dry run first. |
| `import_jar_dump <file> [--no-geocode] [--dry-run]` | Imports developers from a JAR open-data dump (CSV or JSON). |
| `seed_listings [count]` | Adds fake listings around Kretinga (default 20), only in a private test copy started by `bash scripts/wt.sh up` (run it there with `bash scripts/wt.sh app python manage.py seed_listings`). It refuses your real database and a restored copy of it. |
| `dump_unclassified [--limit N] [--city C]` | Dumps unclassified active ads as JSON for evaluation with Claude Code. |
| `save_evaluation [--data JSON] [--listing-id N --verdict V --score S --summary T]` | Saves a listing evaluation from Claude Code (JSON on stdin or `--data`). |

## Daily digest

Once a day the app sends the new matching ads and price drops by e-mail and/or Telegram. It never sends the same ad twice. Set it up in `.env`, then `pnpm restart`:

- E-mail: `NOTIFY_EMAIL` (recipient). With the default `EMAIL_HOST=mailpit` mail only reaches the local Mailpit inbox (http://localhost:8025). For a real mailbox set `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `EMAIL_USE_TLS` and `DEFAULT_FROM_EMAIL`.
- Telegram: `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` (both needed).
- Tuning: `DIGEST_CHANNELS`, `DIGEST_HOUR`, `DIGEST_MAX_ADS`, `DIGEST_FIRST_RUN_HOURS`, `APP_BASE_URL`.

Check the result without sending anything: the card on `/settings`, or `docker compose exec backend python manage.py send_digest --dry-run`. The needs-attention messages go through the same e-mail and Telegram settings. `NOTIFY_EMAIL` takes several comma-separated addresses for the digest, the needs-attention messages and the hourly scan-problem e-mail alike.

### Instant alerts and reminders

- **Instant alert.** On `/filters`, switch on "Pranešti iškart" for a filter (and, if you want, a minimum keyword score). A new ad that matches is sent a few minutes after the scan that found it, through the same e-mail and Telegram settings, once per filter. Only ads first seen in the last `INSTANT_ALERT_WINDOW_HOURS` (6) are sent, at most `INSTANT_ALERT_MAX_ADS` (5) per message. When more than `INSTANT_ALERT_FLOOD_AFTER` (15) wait at once, for example after the first scan of a new source, you get one message with the best ones and a count; the rest are in the list. The digest still lists such an ad, marked "jau pranešta iškart".
- **Reminders.** A reminder date or a viewing date set on a property (on `/progress` or the ad page) appears at the top of the daily digest: viewings for today and tomorrow, reminders from their day until `REMINDER_REPEAT_DAYS` (7) later. A rejected property gets no reminder.
- **An alert that never went out is not lost silently.** When every send failed or the app was not running until the ad left the alert window, the next daily digest opens with a section "SKUBŪS PRANEŠIMAI": one line per filter, how many ads were not announced, and a link to them.
- **A Telegram digest that arrived only in part** is not sent again from the start: the ads that arrived count as sent, and the next hourly run sends the rest as "(tęsinys)".
- Two copies of a brand-new property on two portals are announced separately until the nightly duplicate check links them.
- After changing `INSTANT_ALERT_EVERY_MINUTES`, restart the stack so the scheduler picks it up.

## The live browser (CAPTCHA, login)

Some sites only answer a browser that has logged in or passed a check. For a source that is switched on in `BROWSER_SESSION_SOURCES`, a scan uses a persistent browser profile, in the live browser. When it meets a CAPTCHA, a bot check or a login wall it opens a needs-attention item, tells you once (the message links to `/activity`), stops that source politely, and opens the blocked page in the live browser for you. On http://localhost:5173/activity you log in or pass the check yourself in that browser, then press "Uždaryti" (or "Sutvarkyta, nuskaityti"): the source is scanned again, in the same browser, with the same profile. To open a profile yourself: "Atidaryti naršyklę" on `/activity`, or `pnpm session <source> [url]`. No CAPTCHA solver is plugged in. Full steps, what is and is not enforced, and the variables: `docs/BROWSER_SESSIONS.md`.

## AI classification

```bash
# Classify all unclassified listings
curl -X POST http://localhost:8000/api/classifier/classify/batch \
  -H 'Content-Type: application/json' -d '{"limit": 50}'

# Give feedback
curl -X POST http://localhost:8000/api/classifier/feedback/1 \
  -H 'Content-Type: application/json' \
  -d '{"feedback_type": "like", "reason": "didelis sklypas, geoterminis sildymas"}'

# View learned preferences
curl http://localhost:8000/api/classifier/preferences
```

These need `ANTHROPIC_API_KEY` in `.env`. Daily jobs also classify new ads, clean marketing text from descriptions, group duplicates and check that old ads still exist.

## Backups

At 03:00 every night the `celery_worker` container runs `pg_dump` into `/app/backups/`, which is `backend/backups/` on your disk (git-ignored). Files are named `realestate_<date>_<time>.sql.gz`; the last 7 are kept. It only runs while the stack is up. Dumps you make by hand are your own: `backups/` in the repo root is git-ignored too.

`pnpm backup` writes a custom-format dump to `backups/` (never overwriting a file). `pnpm restore-check <dump>` practises a restore: it restores the dump into a throwaway database, compares row counts with the live one, removes only that throwaway database, and prints the manual steps for a real restore. There is deliberately no command that restores over the live database. The nightly `.sql.gz` files can be checked the same way: they are written by a newer `pg_dump` than the database server, so the drill (and the restore command it prints) leaves out three lines only newer tools understand, and says so. None of them carries data. `pnpm disk` shows the free space on Docker's disk and warns below `DISK_WARN_FREE_GB` (default 5); `pnpm start` runs the same check. A database on a full disk stops accepting writes.

## Tests

These use a throwaway database for the checkout you are in (never the real `realestate` one) and blank the AI keys, so no test can make a paid call. They need only Postgres and Redis up: `docker compose up -d postgres redis`.

```bash
bash scripts/wt.sh backend pytest -q --reuse-db           # backend
bash scripts/wt.sh scrapers python -m unittest discover -s tests   # scrapers
bash scripts/wt.sh frontend pnpm check                    # frontend type check
bash scripts/wt.sh frontend pnpm build                    # frontend build
bash scripts/wt.sh backend ruff check . && bash scripts/wt.sh backend ruff format .
bash scripts/wt.sh openapi                                # regenerate frontend/src/lib/api/schema.d.ts
bash scripts/wt.sh up && bash scripts/wt.sh e2e && bash scripts/wt.sh down   # browser smoke suite, about 90 s
bash scripts/test_stack.sh                                # disk, backup and restore-check, on a throwaway database
```

The browser suite (`e2e/`, see `e2e/README.md`) drives the pages in a headless Chromium against a seeded private copy of the app. It reaches no real site, mailbox or geocoder.

Do not run the scraper tests with `docker compose exec scraper_worker python -m unittest ...`: that container has the real `DATABASE_URL`, and the tests would run against your real database. `scripts/wt.sh` also has `up`, `app`, `shot` and `down` for a private copy of the app (see the header of the script).

## Stack

| Layer | Choice |
|-------|--------|
| Scraping | Scrapy + scrapy-playwright + curl_cffi |
| Backend | Django 5 + GeoDjango + Django Ninja |
| Database | PostgreSQL 16 + PostGIS 3.4 |
| AI | Claude API (Sonnet for classification, Haiku for dedup/cleanup) |
| Frontend | SvelteKit (Svelte 5) + MapLibre GL + Tailwind |
| Scheduling | Celery + Redis + django-celery-beat |
| Geocoding | Nominatim (Lithuania extract) |

## Project structure

```
backend/apps/
├── listings/     # Listing model, source registry, store, lifecycle, health, attention queue, channels,
│                 #   live browser (live_browser.py, routing.py) and the activity API
├── personal/     # your layer: marks, notes, disliked places, home point, keyword rules, the listing feed
├── search/       # radius search, saved filters, daily digest
├── classifier/   # AI classification, feedback, duplicate matching, description cleanup
├── geo/          # geocoder with cache, Lithuanian address parsing
├── cadastre/     # GeoPortal WFS + Kretinga ArcGIS integration
├── developers/   # JAR open data import
├── permits/      # Infostatyba building permits
├── planning/     # TPDRIS territorial planning + LLM extraction
└── documents/    # PDF storage for planning docs

scrapers/realestate_spiders/     # spiders, pipelines, middlewares, browser_session.py, captcha.py
scrapers/recon/                  # pnpm inspect and the research notes on each site
scrapers/Dockerfile.live, live/  # the live browser container: screen, stream, Chromium policy
frontend/src/routes/             # pages (see the table above)
frontend/src/lib/                # api/ (typed clients), ui/ (shared components), geo.ts, per-page modules
docs/BROWSER_SESSIONS.md         # the live browser, browser sessions and the needs-attention queue
scripts/                         # stack.sh (pnpm commands), wt.sh (tests and private app copy)
```

## Production

```bash
docker compose -f docker-compose.yml -f prod.yml up -d
```

See `CLAUDE.md` for conventions, `BUILD_PLAN.md` for the build sequence, `DESIGN.md` and `PRODUCT.md` for the UI rules, and `IMPROVEMENTS_LOG.md` for what changed in the last run and what is still open.
