# The live browser, browser sessions and the needs-attention queue

Some sites only show their pages to a browser that has logged in or passed a check. For
those, a source can scan through a **persistent browser profile**: one Chromium profile per
source, kept on the Docker volume `browser_profiles` (`/profiles/<source>`). You open that
same profile in the **live browser**, a real Chromium on the server that you watch and drive
on http://localhost:5173/activity ("Veikla", block "Gyva naršyklė"). You log in or pass the
check there yourself, close it, and the next scan reuses its cookies. The app never sees or
stores your password. It lives only in the profile, on a local Docker volume.

When a scan meets a CAPTCHA, a bot check or a login wall, it does not fail silently. It
opens an item in the **needs-attention queue**, tells you once (e-mail and/or Telegram,
whichever is configured), stops that source's crawl politely, and, for a session source,
opens the blocked page in the live browser for you. You solve it there and press "Uždaryti"
(or "Sutvarkyta, nuskaityti"). The source is then scanned again, in the same browser, with the same
profile.

No CAPTCHA solver is plugged in; its interface is `scrapers/realestate_spiders/captcha.py`, and
what each option would cost is in `scrapers/recon/CAPTCHA_OPTIONS.md`. Aruodas skips the
browser while the Oxylabs credentials are set (README, "Oxylabs Web Scraper API").

## The live browser

The compose service `live_browser` (image `nt-live-browser`, `scrapers/Dockerfile.live`)
starts with the stack. Inside it:

- a virtual screen, 1366×900 (Xvfb);
- its stream (x11vnc) on the container's own loopback, no password;
- a websocket bridge to that stream (websockify) on port 6080 of the compose network only.
  No port is published to the Mac;
- the Celery worker of the `browser` queue, one task at a time.

Two kinds of thing appear on that screen, one after the other:

- **Scans of browser sources**: fetch mode `playwright` (Infostatyba, TPDRIS, aruodas while
  it is off) and every source in `BROWSER_SESSION_SOURCES`. A Celery router
  (`backend/apps/listings/routing.py`) sends their `run_spider` to `browser`; every other
  source still goes to `scraping` (`scraper_worker`, headless). Here the crawl's Chromium is
  headed (`BROWSER_HEADED=1` on this service only), so you can watch what it does. Nothing
  else about the browser changes: no flag, user agent or header is added.
- **A profile opened for you**: a `LiveBrowserSession` row, run by the `open_live_browser`
  task. It takes the profile lock, starts Playwright's Chromium (the same build the scans use)
  as an ordinary browser on the profile, at the page asked for, and keeps it until you close
  it, close its window, or `BROWSER_SESSION_VIEW_MINUTES` (30) pass. Then it stops Chromium and
  releases the lock.

Because the worker takes one task at a time, a scan and an open profile never share the
screen: a profile you open while a scan runs opens when the scan ends ("Jūsų naršyklė
atsidarys, kai baigsis šis nuskaitymas"), and a scan queued while your profile is open waits
for you to close it.

### Opening a profile

- On `/activity`: pick the source, optionally give an address on its site, "Atidaryti
  naršyklę".
- On an item in "Reikia jūsų": "Spręsti naršyklėje" opens that item's page.
- In a terminal: `pnpm session <source> [url]` (same checks, prints the `/activity` address).

The rules (`backend/apps/listings/live_browser.py`, `POST /api/live-browser/open`):

- only a source of the registry (`apps/listings/sources.py`); anything else is a 422;
- only `http(s)` pages of that source's own site: the host of one of its start URLs (with
  `www.` dropped) or a subdomain of it, no user name or password in the address (422);
- one session at a time (409 while one is queued or open; a unique column guarantees it);
- at most `BROWSER_SESSION_VIEW_MINUTES` minutes;
- 503 when no live browser worker answers (`pnpm restart`);
- a POST that carries an `Origin` other than the app's own (`LIVE_BROWSER_ALLOWED_ORIGINS`,
  `APP_BASE_URL`) is refused (403), so another web site open in your browser cannot open
  one. Tools without an Origin (curl, `pnpm session`) pass.

A future source (a Facebook login, say) needs nothing new here: a registry entry with its
start URL, `fetch_mode=PLAYWRIGHT` or a place in `BROWSER_SESSION_SOURCES`, and its profile
opens and scans in the live browser like any other.

### When a scan meets a wall (take-over)

The `human` CAPTCHA handler calls `attention.open_for_block`. For a session source and a
CAPTCHA, check or login, that opens (or refreshes) the attention item, marks the source's
session `needs_human`, and then queues a **block** session at the blocked page
(`live_browser.take_over_block`). The crawl stops politely as before; once it has ended, the
browser opens on the screen. The message and the item point to `APP_BASE_URL/activity`.

- Close it ("Uždaryti", or close the window) and the item is resolved: the scan is queued
  again and runs in the same browser on the same profile.
- "Sutvarkyta, nuskaityti" on the item does the same, and also closes the browser opened for it.
  "Atmesti" closes the item and the browser, with no scan.
- A block session that runs out of time leaves the item open.
- If another session already holds the screen, nothing is opened; the item and the message
  are still there. `LIVE_BROWSER_TAKE_OVER=false` switches the take-over off.

Sources without a session are not taken over: their scans do not read the profile, so solving
a check there would not help them. Their items still offer "Spręsti naršyklėje" to look.

### The screen in the page

The page connects to `ws://localhost:5173/live-browser/socket`. The SvelteKit dev server
proxies that path to `ws://live_browser:6080` (`LIVE_BROWSER_SOCKET_TARGET` overrides it) and
refuses any upgrade whose `Origin` is not `http://localhost:5173` or `http://127.0.0.1:5173`
or whose `Host` is not `localhost:5173` or `127.0.0.1:5173`, before it dials the live browser.
A websocket has no CORS, so without the Origin check any page open in your browser could
drive a browser that holds your logins; the Host check stops DNS rebinding (a site whose name
points at 127.0.0.1). The screen client is noVNC's core (`@novnc/novnc`, pinned 1.7.0),
bundled into the frontend and loaded only when the screen is first shown. It scales the screen
to fit, has "Visas ekranas" (full screen) and "Tik žiūrėti" (watch only, off by default), and
reconnects every 1.5 s while shown. The page never names the protocol.

### The Chromium policy

`scrapers/live/start.sh` writes `scrapers/live/chromium-policy.json` as a managed policy before
any Chromium starts, in `/etc/opt/chrome_for_testing/policies/managed/` (the folder
Playwright's Chromium reads in this image: Playwright 1.65, chromium-1255, a Chrome for
Testing build, checked on arm64) and `/etc/chromium/policies/managed/` (for a build that reads
that one). Every Chromium in the container reads it, the scans' too. It blocks:

- `file://`, `chrome://`, `chrome-untrusted://`, `chrome-extension://`, `devtools://` and
  `view-source:` pages;
- `localhost`, `127.0.0.1`, `[::1]`, `0.0.0.0`, `169.254.169.254` and other metadata hosts,
  `host.docker.internal`, and the compose services by service and container name (`backend`,
  `postgres`, `redis`, `nominatim`, `frontend`, `mailpit`, the workers, `live_browser`, ...);
- downloads, the password manager, autofill, browser sign-in and sync.

DevTools themselves stay on: Playwright drives the browser through them, and the policy that
turns them off breaks it. Checked in the image: a headed Playwright page still opens, a public
page loads, and each blocked kind above answers `ERR_BLOCKED_BY_ADMINISTRATOR`.

### What is enforced, and what is not

Enforced:

- the screen has no port on the Mac; the page reaches it only through the dev server, with
  the Origin and Host check above;
- only registry sources, only their own sites, one session at a time, a time limit, only the
  app's own pages may open or close it;
- the policy above, for whatever is typed or clicked in the browser;
- the profile lock: a scan, the live browser and the older session browser never open one
  profile at once.

Not enforced:

- Any process on your own Mac can reach the screen through `localhost:5173` by sending the
  app's Origin and Host itself (a browser cannot fake them; a local program can). Any container
  on the compose network can reach websockify on 6080 directly, without a check.
- In the browser you can follow links, or type addresses, to any public host except the
  blocked ones. The policy cannot block raw private IP addresses (the compose network's
  172.x addresses, say); only the names listed.
- The `/api/` itself has no login (a single-owner local app): the Origin check covers the
  open and close calls, not the rest of the API.
- The address bar and tab strip are visible, and Chromium shows its "unsupported flag:
  --no-sandbox" and "Chrome for Testing" bars: it is the scans' own build, started as
  `pnpm session` always started it.
- No paste helper: typing works, pasting from your Mac's clipboard does not.

### API

`GET /api/live-browser/`:

```json
{
  "available": true, "state": "manual",
  "source": "skelbiu", "label": "Skelbiu.lt", "url": "https://www.skelbiu.lt/paieska/",
  "started_at": "...", "ends_at": "...",
  "session_id": 7, "session_status": "open", "purpose": "manual",
  "attention_item_id": null, "running_run_id": null
}
```

`state` is what the screen shows: `offline` (no worker answers), `idle`, `scan` (a browser
scan runs; `running_run_id`), `manual` or `block` (a session is open), `queued` (a session
waits for a free screen). `url` has no query. `available` comes from one Celery ping
(`LIVE_BROWSER_PING_TIMEOUT_S`), reused for `LIVE_BROWSER_STATUS_CACHE_S`.

`POST /api/live-browser/open` with `{"source": "skelbiu", "url": "https://...",
"minutes": 15, "attention_item_id": 3}` (only `source` is required) returns the session
(200) or 403 / 409 / 422 / 503 with a Lithuanian `detail`. `POST /api/live-browser/close`
closes the session that holds the screen (an open one within `LIVE_BROWSER_POLL_S`, a queued
one at once); 409 when there is none.

`GET /api/activity/` is everything `/activity` shows in one answer: `live_browser` (as
above), `running` (running scans, at most `ACTIVITY_RUNNING_MAX_HOURS` old), `queued` (what
the workers hold, from Celery's `reserved` and `scheduled`; `queue_known` is false when they
did not answer; tasks still waiting in Redis are not listed), `attention_open`, `recent` (the
latest `ACTIVITY_RECENT_RUNS` finished runs), `today` (the Vilnius day: runs, ok, failed or
blocked, needs a person, new ads, running), `sessions` (the latest `ACTIVITY_SESSIONS` live
browser sessions) and `sources` (the registry, for the open form). The page polls it every
3 s while its tab is visible.

## What this can and cannot do (read first)

- **Logins work best.** A login cookie usually lasts days or weeks, and the scan browser
  sends the profile's cookies like any browser. This has not been tried on a real site yet
  (see "Unverified" below).
- **A Cloudflare check may or may not carry over.** Its `cf_clearance` cookie lasts about
  30 minutes, and Cloudflare ties it to the browser that solved it. In the live browser the
  scan's browser is the same Chromium build, headed now, on the same machine, so it is as
  close as this gets without driving the solved browser itself; the site may still ask again.
- **aruodas (PerimeterX) does not get through this way.** (This part was written before
  2 Dec 2026. Since then aruodas is fetched through the Oxylabs API and is on the schedule
  while both `OXYLABS_*` variables are set, and robots.txt is no longer read. The measurements
  below still hold for its own browser, which is what runs when the API refuses the
  credentials: on 4 Dec every run logged "Oxylabs API returned HTTP 401" and met the captcha
  on page 2.) The research
  (`scrapers/recon/ACCESS_OPTIONS.md`) found that a solved PerimeterX session cookie
  (`_px3`) lives about **5.5 minutes** and is tied to the browser's user agent. A solve only
  helps while the solved browser itself does the fetching, soon after the solve. Here the
  scan starts its own browser after you close yours, so expect aruodas to ask again at once.
  Two more things keep it out:
  - aruodas's robots.txt disallows every crawler. Until 2 Dec 2026 all spiders obeyed
    robots.txt and aruodas was `enabled=False`; both were changed by your decisions of that
    day (`ROBOTSTXT_OBEY = False`; aruodas enabled while the Oxylabs variables are set).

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

   The backend (routing, messages, the pages) and the scrapers both read this variable. By
   default it is empty and no source uses a session.

While a source is a session source, every crawl of it:

- runs in the live browser (the `browser` queue), headed, on the screen `/activity` shows;
- fetches only through the profile `/profiles/<source>`, in the full Chromium build (the same
  one the owner's browser there runs);
- sends one request at a time. The gap between two requests is the source's delay from the
  registry (never under 3 s) plus a random 2 to 8 s;
- stops after `BROWSER_SESSION_MAX_PAGES` pages per crawl (30) and
  `BROWSER_SESSION_MAX_PAGES_PER_DAY` per profile and Vilnius day (60). The day count is in
  `/profiles/<source>/.nt-pages.json`;
- takes the profile lock first. If your browser has the profile open, the crawl sends nothing
  and says why in its log (stat `nt/session/profile_locked`);
- afterwards records on the source's health row (`SourceState.session_status`) whether the
  profile still got real pages: `ok`, or `needs_human` when a CAPTCHA, check or login wall
  came back. A crawl that fetched nothing changes nothing. No extra request is made for this
  check.

Settings, all optional, in `.env` (`backend/config/settings/base.py` and
`scrapers/realestate_spiders/settings.py` read them):

| Variable | Default | What it does |
|---|---|---|
| `BROWSER_SESSION_SOURCES` | empty | Sources that scan through their profile (in the live browser) |
| `BROWSER_SESSION_EXTRA_WAIT_MIN_S` / `_MAX_S` | 2 / 8 | Random extra wait on top of the source's delay |
| `BROWSER_SESSION_MAX_PAGES` | 30 | Pages per crawl |
| `BROWSER_SESSION_MAX_PAGES_PER_DAY` | 60 | Pages per profile per day |
| `BROWSER_SESSION_VIEW_MINUTES` | 30 | A profile opened for you closes itself after this; the most you can ask for |
| `CAPTCHA_HANDLER` | `human` | `human` queues blocks for you; `noop` only records them |
| `LIVE_BROWSER_TAKE_OVER` | `true` | A blocked session crawl opens the blocked page in the live browser |
| `LIVE_BROWSER_PING_TIMEOUT_S` / `LIVE_BROWSER_STATUS_CACHE_S` | 1.0 / 5 | How long "is it there" waits, and how long the answer is reused |
| `LIVE_BROWSER_POLL_S` / `LIVE_BROWSER_STOP_GRACE_S` | 2 / 10 | How often an open browser checks for "Uždaryti"; how long Chromium gets to quit |
| `LIVE_BROWSER_QUEUE_MAX_MINUTES` | 180 | A browser still queued after this is not opened (marked failed) |
| `LIVE_BROWSER_STALE_GRACE_MINUTES` | 5 | An open browser this long past its end lost its worker (marked failed) |
| `LIVE_BROWSER_ALLOWED_ORIGINS` | `http://localhost:5173,http://127.0.0.1:5173` | Pages allowed to open or close it |
| `ACTIVITY_RECENT_RUNS` / `ACTIVITY_SESSIONS` / `ACTIVITY_RUNNING_MAX_HOURS` | 30 / 10 / 6 | What `/activity` lists |

## Facebook: signing in yourself

The `facebook` source (the group "Nekilnojamas turtas Kretinga") is built and switched off.
Switched on and signed out, it reads what Facebook shows anyone: the newest posts, about 5 to
10 of them, before a login wall locks the page (`scrapers/recon/SITES.md`, "facebook"). Nothing
in the app signs in, types a password or copies cookies from your own Chrome, and nothing will.

**What signing in would change.** If you open the source's profile with
`pnpm session facebook` and sign in there yourself, with your own account, then add `facebook`
to `BROWSER_SESSION_SOURCES` and `pnpm restart`, every scan runs in that profile: no prompt and
no wall, so the same three slow scroll steps read further down the feed than the newest few
posts. It still loads the group page once a scan; it does not open posts, comments or profiles.

**What it risks.**

- **It is your personal account.** Facebook's terms forbid automated collection. If Facebook
  notices a browser reading the group on a schedule, it may ask that account for a check
  (a checkpoint), limit it or close it. That is your Facebook account, with your friends,
  messages and everything else on it, not a throwaway.
- **Your identity rides along.** Every scan is then seen by Facebook as you, reading the group.
- **Unproven.** No account was used while building this. Whether the signed-in feed has the same
  markup, how many posts three steps read, and how Facebook treats a scheduled signed-in reader
  are not known. The first signed-in scan is the test; watch `/activity` and `/scans`.
- **If Facebook asks for a check.** A redirect to `/checkpoint/...` or `/login/...` is counted
  as a block (`challenge` or `login`): the scan stops, and with `CAPTCHA_HANDLER=human` it opens
  a needs-attention item. Solve it yourself in `pnpm session facebook`, or switch the source
  off again. Nothing tries to get around it.

**What the source does not do yet.** Three things to know before it is switched on:

- Posts that are removed are never switched off. A feed has no last page, so no scan counts as
  complete; an old post stays active until you run `manage.py retire_listings --source facebook`.
- The house scan and the plot scan each load the group page, so that is two loads a day (a
  scan caught up after a missed slot loads it again).
- Before the source can be switched on, a rule for feed sources has to be built. Today a scan
  that finds no sale among the newest posts (the normal case) is recorded "empty", two in a
  row message you "nothing found twice", and the scan-cap warning on `/scans` would show for
  every scan, because every walk ends cut.

Photo links are stored as Facebook gave them, with its expiry (`oe=`) and signature (`oh=`), and
stop loading after some days or weeks; the link to the post itself keeps working.

**Undo.** Take `facebook` out of `BROWSER_SESSION_SOURCES` and `pnpm restart`: the scans are
signed out again. Signing out inside the profile (`pnpm session facebook`, then Facebook's own
"Atsijungti") removes the session from the profile too.

## Solving a block by hand, step by step

1. You get a message "[NT] <site>: reikia jūsų (...)" by e-mail or Telegram, or you see the
   item under "Reikia jūsų" on `/activity` (and on `/scans`). It says what happened, on
   which page, and the exact steps.
2. Open **http://localhost:5173/activity**. For a session source the live browser already
   shows the source's profile at the blocked page ("Laukia jūsų: ..."). If not (the screen
   was busy, or the browser ran out of time), press "Spręsti naršyklėje" on the item, or run
   `pnpm session <source> [url]`.
3. Log in or pass the check yourself in that browser, like on any website. Type your
   password there only. "Visas ekranas" makes it bigger; Esc leaves full screen.
4. Press "Uždaryti" (or close the browser window, or "Sutvarkyta, nuskaityti" on the item). The item
   closes, and the source is queued for one scan through the same profile, in the same
   browser (`tasks.resume_after_attention` → `run_spider` → the `browser` queue). Watch it
   under "Dabar". "Atmesti" closes the item without a scan. Nothing is ever deleted.

The same from a terminal: `curl -X POST "http://localhost:8000/api/attention/<id>/resolve?note=prisijungiau"`.

If a message says the profile is in use: `pnpm session-status <source>` shows who holds it
(`scan` or `session-view`). `pnpm session-release <source>` removes a lock left behind by a
process that died. Every lock also expires by itself: after 2 hours for a scan, the session's
minutes plus a little for an opened profile.

## The needs-attention queue

- The scrapers' `BlockDetectionMiddleware` hands every CAPTCHA, check or login block to the
  CAPTCHA handler, once per crawl and kind (not once per page). The `human` handler calls
  `apps.listings.attention.open_for_block`. That opens, or refreshes, the one open
  `AttentionItem` for that source and kind (`last_seen_at` moves; rows never pile up). It
  then stops the crawl: queued requests are dropped before they are sent, and the run is
  marked `needs_human`. For a session source it also opens the blocked page in the live
  browser (above).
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
  "what_to_do": "1. Atsidarykite http://localhost:5173/activity: ...\n2. ...",
  "session_source": true, "session_command": "pnpm session mysource",
  "session_url": "http://localhost:5173/activity",
  "scrape_run_id": 812,
  "created_at": "...", "last_seen_at": "...", "notified_at": "...",
  "resolved_at": null, "resume_requested_at": null, "resolution_note": ""
}
```

`session_command` and `session_url` are null unless the source is a session source and the
kind is captcha, challenge or login. `session_url` is the activity page (`APP_BASE_URL` +
`/activity`); `session_command` is the terminal way to open the same profile there.
`what_to_do` is numbered lines separated by `\n`.

- `POST /api/attention/{id}/resolve?note=...` returns 200 with the item, queues the resume
  scan and closes a live browser session opened for the item. It returns 409 if the item is
  not open and 404 if there is no such item.
- `POST /api/attention/{id}/dismiss?note=...` returns 200 with the item, queues nothing and
  also closes such a session. It returns 409 or 404 the same way.
- No body is needed. `note` is optional, up to 200 characters.

`/api/scrapes/attention` (the banner feed of problem runs) is a separate, older view and is
unchanged.

## Why a browser in Docker, shown in the page

The scans run in Docker on a Mac, so you need a way to see and use that same profile. The
options weighed:

- **Chosen: the live browser.** A headed Chromium in the scrapers image family, in a virtual
  display, streamed to `/activity` through the app's own dev server (the same design as the
  funnel-inspector project's live browser). It uses the same Playwright Chromium build and the
  same Linux profile format as the scans, on the same volume, and the browser scans run on
  that very screen, so you see what they do. Before it, the `session_browser` service did the
  same with noVNC's own page on `127.0.0.1:6080`, started in a terminal; it is still in
  `docker-compose.yml` (compose profile `session`) as a fallback, unused by `pnpm session`.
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
and until when. Every holder respects it, and its message says what to do. Chromium's own
`SingletonLock` would also refuse a second user, but with a crash or a dialog and without
saying who holds the profile. Across containers only the expiry can prove a lock stale,
because their process ids mean nothing to each other. Two processes taking over the same
stale lock at the same moment could in theory both win. That needs a lock that has already
expired, which is rare at this scale; with browser scans and opened profiles both in the
live browser now, they also share one host, where a dead holder is found at once.

## What must be rebuilt after the merge

- **The live browser image**, once: `pnpm restart` (or `pnpm start`) builds `nt-live-browser`
  from `scrapers/Dockerfile.live` the first time, because the image does not exist yet, and
  starts the `live_browser` container. Its first layers are those of the scrapers image (cached
  when Docker still has them), plus x11vnc and websockify.
- **The frontend's packages**: the `frontend` container runs `pnpm install` on start, which
  adds `@novnc/novnc` 1.7.0 from the lockfile.
- `pnpm restart` is also what makes the workers and beat use the new routes: the `browser`
  queue only exists for the workers started after it.
- Nothing else. The scrapers image and `scraper_worker` are unchanged; browser sources simply
  stop arriving there.

## Unverified: how to test it by hand

What ran in this build: the unit tests (routing, the open and close rules, the session's life
with the lock and Chromium faked, the take-over, the activity payload, the headed switch), the
end-to-end page tests of `/activity` with no live browser, and checks on a throwaway build of
the image: websockify answers on 6080 from the compose network and x11vnc's 5900 does not;
the policy blocks what it should while a headed Playwright page still opens; and a private copy
of the whole chain (page, dev server proxy, websockify, a real `open_live_browser` worker with
Chromium at example.org) showed the browser on `/activity`, refused upgrades with a foreign
Origin or Host, closed on "Uždaryti" and on its time limit, and released the profile lock.

Not run: a scan of a real portal in the live browser, a real block take-over against a real
site, and the stack's own `live_browser` service under `pnpm restart` on your Mac. These steps
are for you:

1. `pnpm restart`. `/activity` should say "Laisva" within a few seconds.
2. `pnpm session domoplius https://domoplius.lt/` (one page of a site we already scan). The
   screen should show Chromium with that page; click in it and type. "Uždaryti" closes it, and
   `pnpm session-status domoplius` says `free`.
3. Wait for Infostatyba's 05:00 scan, or `pnpm scrape infostatyba 1`: it runs on the same
   screen, visible under "Dabar".
4. From another device on your Wi-Fi, http://<your-mac-ip>:6080 must **not** answer, nor must
   the screen through http://<your-mac-ip>:5173 (both are bound to 127.0.0.1).
5. A real login: only on a site whose terms you have read and whose robots.txt allows it.
   Put its source in `BROWSER_SESSION_SOURCES`, `pnpm restart`, log in through "Atidaryti
   naršyklę", close it, run `pnpm scrape <source> 1`, and check the run on /scans and
   `SourceState.session_status`.
