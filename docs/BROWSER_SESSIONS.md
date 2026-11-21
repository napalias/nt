# Browser sessions and the needs-attention queue

Some sites only show their pages to a browser that has logged in or passed a check. For
those, a source can scan through a **persistent browser profile**: one Chromium profile per
source, kept on the Docker volume `browser_profiles` (`/profiles/<source>`). You open that
same profile in a browser you can see, log in or pass the check yourself, close it, and the
next scan reuses its cookies. The app never sees or stores your password. It lives only in
the profile, on a local Docker volume.

When a scan meets a CAPTCHA, a bot check or a login wall, it does not fail silently. It
opens an item in the **needs-attention queue**, tells you once (e-mail and/or Telegram, whichever is configured), and stops that
source's crawl politely. You solve the block by hand and press "Išspręsta" (solved). The
source is then scanned again with the same profile.

No CAPTCHA solver is wired in, paid or free. The interface for one exists
(`scrapers/realestate_spiders/captcha.py`). Why none is plugged in, and what each would cost
and risk, is in `scrapers/recon/CAPTCHA_OPTIONS.md`.

## What this can and cannot do (read first)

- **Logins work best.** A login cookie usually lasts days or weeks, and the scan browser
  sends the profile's cookies like any browser. This has not been tried on a real site yet
  (see "Unverified" below).
- **A Cloudflare check may or may not carry over.** Its `cf_clearance` cookie lasts about
  30 minutes, and Cloudflare ties it to the browser that solved it. The scan browser is
  the same Chromium build, but headless, and its user agent says `HeadlessChrome`. The app
  does not hide that, so the site may ask again.
- **aruodas (PerimeterX) will not work this way, and stays off.** The research
  (`scrapers/recon/ACCESS_OPTIONS.md`) found that a solved PerimeterX session cookie
  (`_px3`) lives about **5.5 minutes** and is tied to the browser's user agent. A solve only
  helps while the solved browser itself does the fetching, soon after the solve. Here the
  scan starts its own (headless) browser after you close the session browser, so expect
  aruodas to ask again at once. Two more things keep it out:
  - aruodas's robots.txt disallows every crawler. All spiders obey robots.txt, so an
    aruodas crawl stops at the start URL with a `robots` block before it ever reaches a
    challenge.
  - aruodas stays `enabled=False` in `backend/apps/listings/sources.py` (your earlier
    decision).

  The clean route to aruodas listings is its own saved-search e-mail alert (decision D4 in
  `IMPROVEMENTS_LOG.md`).
- Nothing here hides automation. There is no stealth plugin, no fingerprint or user-agent
  change and no proxy. The scan browser sends its own headers.

## Switching a source to a session

Two switches, both needed, so nothing changes by accident:

1. **The spider can do it.** Its class mixes in `BrowserSessionSpider`
   (`scrapers/realestate_spiders/browser_session.py`) and fetches with Playwright, like
   `aruodas.py`:

   ```python
   class MySpider(BrowserSessionSpider, scrapy.Spider):
   ```

2. **You turn it on.** Add the source to `BROWSER_SESSION_SOURCES` in `.env`
   (comma-separated), then `pnpm restart`:

   ```
   BROWSER_SESSION_SOURCES=mysource
   ```

   The backend (messages, the queue page) and the scrapers both read this variable. By
   default it is empty and no source uses a session.

While a source is a session source, every crawl of it:

- fetches only through the profile `/profiles/<source>`, in a headless Chromium (the full
  build, the same one the session browser runs);
- sends one request at a time. The gap between two requests is the source's delay from the
  registry (never under 3 s) plus a random 2 to 8 s;
- stops after `BROWSER_SESSION_MAX_PAGES` pages per crawl (30) and
  `BROWSER_SESSION_MAX_PAGES_PER_DAY` per profile and Vilnius day (60). The day count is in
  `/profiles/<source>/.nt-pages.json`;
- takes the profile lock first. If the session browser is open, the crawl sends nothing and
  says why in its log (stat `nt/session/profile_locked`);
- afterwards records on the source's health row (`SourceState.session_status`) whether the
  profile still got real pages: `ok`, or `needs_human` when a CAPTCHA, check or login wall
  came back. A crawl that fetched nothing changes nothing. No extra request is made for this
  check.

Settings, all optional, in `.env` (read by `scrapers/realestate_spiders/settings.py`):

| Variable | Default | What it does |
|---|---|---|
| `BROWSER_SESSION_SOURCES` | empty | Sources that scan through their profile |
| `BROWSER_SESSION_EXTRA_WAIT_MIN_S` / `_MAX_S` | 2 / 8 | Random extra wait on top of the source's delay |
| `BROWSER_SESSION_MAX_PAGES` | 30 | Pages per crawl |
| `BROWSER_SESSION_MAX_PAGES_PER_DAY` | 60 | Pages per profile per day |
| `BROWSER_SESSION_VIEW_MINUTES` | 30 | The session browser closes itself after this |
| `BROWSER_SESSION_VIEW_URL` | `http://localhost:6080/vnc.html?autoconnect=1&resize=scale` | The address put in messages |
| `CAPTCHA_HANDLER` | `human` | `human` queues blocks for you; `noop` only records them |

## Solving a block by hand, step by step

1. You get a message "[NT] <site>: reikia jūsų (...)" by e-mail or Telegram, or you see the item in the queue
   (`GET /api/attention/`, shown on /scans once the UI page is built). It says what happened,
   on which page, and the exact steps.
2. In a terminal, in the repo:

   ```bash
   pnpm session <source>            # opens the source's first start URL
   pnpm session <source> <url>      # or a page of your choice, e.g. the blocked URL
   ```

   The first run builds the small session image (see "What must be rebuilt").
3. Open **http://localhost:6080/vnc.html?autoconnect=1&resize=scale** in your own browser.
   You see a Chromium window. It is the source's profile.
4. Log in or pass the check yourself, like on any website. Type your password there only.
5. Close the Chromium window, or press Ctrl-C in the terminal. The session browser also
   closes itself after 30 minutes. Closing it releases the profile lock.
6. Mark the item solved: the "Išspręsta" button, or

   ```bash
   curl -X POST "http://localhost:8000/api/attention/<id>/resolve?note=prisijungiau"
   ```

   The item closes, and the source is queued for one scan through the same profile
   (`tasks.resume_after_attention` → `run_spider`). "Atmesti" (`/dismiss`) closes it
   without a scan. Nothing is ever deleted.

If a message says the profile is in use: `pnpm session-status <source>` shows who holds it.
`pnpm session-release <source>` removes a lock left behind by a process that died. Every
lock also expires by itself: after 2 hours for a scan, 30 minutes for the session browser.

## The needs-attention queue

- The scrapers' `BlockDetectionMiddleware` hands every CAPTCHA, check or login block to the
  CAPTCHA handler, once per crawl and kind (not once per page). The `human` handler calls
  `apps.listings.attention.open_for_block`. That opens, or refreshes, the one open
  `AttentionItem` for that source and kind (`last_seen_at` moves; rows never pile up). It
  then stops the crawl: queued requests are dropped before they are sent, and the run is
  marked `needs_human`.
- 403, 429 and robots.txt blocks are not handed over: waiting or a registry change fixes
  them, not a person in a browser. They still show on /scans and in the hourly scan
  e-mail.
- You are told once per item (`notified_at`), through `apps.listings.channels.send`
  (`NOTIFY_EMAIL`, `TELEGRAM_BOT_TOKEN` + `TELEGRAM_CHAT_ID`). With no channel configured
  nothing is claimed, so the message still goes out once one is. A send no channel took is
  tried again the next time the block is seen.
- The run is marked `needs_human`, so source health shows it as blocked and the automatic
  retry ladder (10/30/90 min, apps/listings/health.py) never repeats it. It also counts no
  missed scans for the listing lifecycle: only `ok` runs with a complete walk do.
- The hourly scan-problem e-mail (apps/listings/notify.py) also reports a needs-human run,
  at most once a day per source, so the first time you may get two messages about the same
  block.

### API (for the queue page)

`GET /api/attention/?status=open|resolved|dismissed|all` (default `all`): open items first,
then the most recently seen. At most 200 items. Each item:

```json
{
  "id": 3, "spider": "mysource", "source_label": "My source",
  "kind": "login", "kind_label": "Reikia prisijungti",
  "status": "open", "status_label": "Laukia",
  "url": "https://...", "message": "Svetainė prašo prisijungti. Puslapis: https://...",
  "what_to_do": "1. Terminale paleiskite: pnpm session mysource\n2. ...",
  "session_source": true, "session_command": "pnpm session mysource",
  "session_url": "http://localhost:6080/vnc.html?autoconnect=1&resize=scale",
  "scrape_run_id": 812,
  "created_at": "...", "last_seen_at": "...", "notified_at": "...",
  "resolved_at": null, "resume_requested_at": null, "resolution_note": ""
}
```

`session_command` and `session_url` are null unless the source is a session source and the
kind is captcha, challenge or login. `what_to_do` is numbered lines separated by `\n`.

- `POST /api/attention/{id}/resolve?note=...` returns 200 with the item and queues the
  resume scan. It returns 409 if the item is not open and 404 if there is no such item.
- `POST /api/attention/{id}/dismiss?note=...` returns 200 with the item and queues nothing.
  It returns 409 or 404 the same way.
- No body is needed. `note` is optional, up to 200 characters.

`/api/scrapes/attention` (the banner feed of problem runs) is a separate, older view and is
unchanged.

## Why a browser in Docker, seen through noVNC

The scans run headless in Docker on a Mac, so you need a way to see and use that same
profile. The options weighed:

- **Chosen: a headed Chromium in the same image family, in a virtual display, shown
  through noVNC** (`session_browser` service, compose profile `session`). It uses the same
  Playwright Chromium build and the same Linux profile format as the scans, on the same
  volume. The view is only reachable from your Mac: x11vnc listens on the container's own
  loopback, and noVNC's port 6080 is published on `127.0.0.1` only. The browser is started
  directly, not through Playwright, so it is an ordinary browser that you drive. It needs
  no database and no secrets, so it gets no `.env`.
- **Rejected: Chrome on the Mac sharing a mounted profile.** A macOS Chrome profile encrypts
  its cookies with a key in the macOS Keychain. Chromium on Linux in a container has no
  Keychain and uses its own key, so it cannot read those cookies, and the reverse fails
  too. The two Chrome versions also differ, and Chrome refuses or migrates a profile from
  another version. A bind mount of a macOS folder would also be slow, with file-locking
  quirks.
- **Rejected: letting the scan drive the solved browser over a debugging port (CDP).** This
  is the only pattern that would keep a 5.5-minute PerimeterX session alive. But an open
  DevTools port gives full control of a browser holding your logins to anything that
  reaches it. Driving a browser whose automation is invisible also comes close to the
  evasion you ruled out.

The profile lock (`/profiles/<source>/.nt-profile.lock`) is a small JSON file created
atomically. It says who holds the profile (`scan` or `session-view`), from which container
and until when. Both sides respect it, and its message says what to do. Chromium's own
`SingletonLock` would also refuse a second user, but with a crash or a dialog and without
saying who holds the profile. Across the two containers only the expiry can prove a lock
stale, because their process ids mean nothing to each other. Two processes taking over the
same stale lock at the same moment could in theory both win. That needs a lock that has
already expired, which is rare at this scale.

## What must be rebuilt after the merge

- The **session image**, once, the first time you run `pnpm session <source>`. Docker
  Compose builds it from `scrapers/Dockerfile.session`. Its first layers are those of the
  scrapers image (cached), plus x11vnc, novnc and websockify. Or build it ahead of time:
  `docker compose --profile session build session_browser`.
- **Nothing else.** The scrapers image is unchanged. The new `browser_profiles` volume is
  created by `pnpm restart`, which also restarts `scraper_worker` with the volume mounted.

## Unverified: how to test it by hand

None of the following ran in this build: no display, no live site (a rule of this run).
The unit tests cover the lock, the pacing, the caps, the settings, the handler flow and the
API. These steps are for you:

1. `pnpm restart`, then `pnpm session domoplius https://example.org`. Check that
   http://localhost:6080/vnc.html?autoconnect=1&resize=scale shows Chromium with
   example.org. Domoplius is used only for its profile name: example.org is not a listing
   site.
2. While it is open, in a second terminal: `pnpm session-status domoplius` should name
   `session-view`. Then `pnpm session domoplius` again should refuse with the lock message.
3. Close the window. `pnpm session-status domoplius` should say `free`.
4. From another device on your Wi-Fi, http://<your-mac-ip>:6080 must **not** answer.
5. A real login: only on a site whose terms you have read and whose robots.txt allows it.
   Put its source in `BROWSER_SESSION_SOURCES`, log in through `pnpm session`, close the
   window, run `pnpm scrape <source> 1`, and check the run on /scans and
   `SourceState.session_status`.
