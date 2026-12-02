"""Base settings shared across all environments."""

from pathlib import Path

import environ

# backend/config/settings/base.py → backend/
BASE_DIR = Path(__file__).resolve().parent.parent.parent

env = environ.Env()

# In Docker, env vars come from docker-compose env_file. Locally, read .env from repo root.
_env_file = BASE_DIR.parent / ".env"
if _env_file.is_file():
    env.read_env(_env_file, overwrite=False)

# --- Security ---
SECRET_KEY = env("SECRET_KEY")

# --- Applications ---
INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.gis",
    # Third-party
    "django_celery_beat",
    "django_extensions",
    "ninja",
    # Local apps
    "apps.listings",
    "apps.geo",
    "apps.personal",
    "apps.search",
    "apps.classifier",
    "apps.developers",
    "apps.cadastre",
    "apps.permits",
    "apps.planning",
    "apps.documents",
]

# --- Middleware ---
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    # Only the app's own names as Host, and no write from another site's page
    # (apps/personal/origin.py; settings block "Who may call the app"). Before anything else
    # reads the request or the database.
    "apps.personal.origin.OriginMiddleware",
    # Second lock on the LAN door: requests from the home-Wi-Fi gateway (apps/personal/lan.py).
    "apps.personal.lan.LanGatewayMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

# --- Templates ---
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

# --- Database ---
DATABASES = {"default": env.db("DATABASE_URL")}
DATABASES["default"]["ENGINE"] = "django.contrib.gis.db.backends.postgis"

# --- Auth password validators ---
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# --- Internationalization ---
LANGUAGE_CODE = "en-us"
TIME_ZONE = "Europe/Vilnius"
USE_I18N = True
USE_TZ = True

# --- Static files ---
STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

# --- Default primary key ---
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# --- Cache ---
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
    }
}

# --- Celery ---
CELERY_BROKER_URL = env("CELERY_BROKER_URL", default="redis://redis:6379/0")
CELERY_RESULT_BACKEND = CELERY_BROKER_URL
CELERY_ACCEPT_CONTENT = ["json"]
CELERY_TASK_SERIALIZER = "json"
# run_spider shells out to `scrapy`, which only exists in the scrapers image. A router
# (apps/listings/routing.py) sends it to `browser` for sources that scan in a browser (the
# `live_browser` service, headed, on the screen /activity shows) and to `scraping` for the
# rest (`scraper_worker`). open_live_browser goes to `browser` too. Every other task: `celery`.
CELERY_TASK_ROUTES = ("apps.listings.routing.route_task",)

# --- App-specific ---
DEFAULT_SEARCH_RADIUS_M = 5000
# Which listing targets of the source registry (apps/listings/sources.py) scheduled scans
# run. Listing.PropertyType values, comma-separated in the env. Scope: houses and land plots
# for sale (principal, 2026-11-26).
SCAN_PROPERTY_TYPES = env.list("SCAN_PROPERTY_TYPES", default=["house", "plot"])
# Saved-search digest recipient. Empty means digest emails are skipped.
NOTIFY_EMAIL = env("NOTIFY_EMAIL", default="")
NOMINATIM_URL = env("NOMINATIM_URL", default="http://nominatim:8080")

# Each block below belongs to one feature. Add a setting inside its own block, never at the
# end of the file: parallel branches that all append to the end conflict on merge.

# --- Personal layer (apps/personal): disliked areas, home point, visits ---
# Radius of a new "don't like this location" entry, until the owner changes it in settings.
DEFAULT_DISLIKE_RADIUS_M = 3000
# A visit counts as a new one after this long away; reloads inside it keep "new" ads new.
VISIT_GAP_MINUTES = 30
# What the personal API and saved filters accept for a radius around a point (metres), for a
# distance-from-home limit, and for a point at all: Lithuania's rough bounding box
# (west, south, east, north), so a swapped lat/lng is refused instead of saved.
AREA_RADIUS_MIN_M = 100
AREA_RADIUS_MAX_M = 100_000
HOME_DISTANCE_MAX_M = 500_000
LITHUANIA_BBOX = (20.9, 53.85, 26.9, 56.5)
# The listing feed (apps/personal/feed.py): page sizes and the point cap of the map view.
FEED_PAGE_SIZE = 30
FEED_MAX_PAGE_SIZE = 200
FEED_MAP_MAX_POINTS = 2000

# --- LAN sharing (apps/personal/lan.py, the lan_gateway compose service) ---
# The Mac's address on the home Wi-Fi and the gateway's port, for the join link and its QR code.
# A container cannot see the Mac's address: `pnpm start` reads it on the host and passes it in.
# Empty means unknown; the settings card then says how to find it.
LAN_HOST = env("LAN_HOST", default="")
LAN_PORT = env.int("LAN_PORT", default=5180)
# How long a device stays signed in after opening the join link (the `nt_lan` cookie).
LAN_COOKIE_MAX_AGE_DAYS = 365

# --- Who may call the app (apps/personal/origin.py, OriginMiddleware) ---
# No login on localhost, on purpose; instead only the app's own pages may change anything.
# Every request that is not GET, HEAD, OPTIONS or TRACE (and the GETs that queue work,
# origin.WRITING_GETS) is refused with 403 when it comes from another site: its Origin is not
# one of the app's own, or it says `Sec-Fetch-Site: cross-site`. A request with neither header
# passes (curl, tests, SvelteKit's server-side fetch, the workers): a browser always sends Origin
# with a cross-site write. The app's own origins: APP_ORIGINS, APP_BASE_URL,
# LIVE_BROWSER_ALLOWED_ORIGINS, the LAN gateway's http://LAN_HOST:LAN_PORT once LAN_HOST is set,
# and the backend's own address (the admin, /api/docs). Opening the live browser and writing
# sites.yml accept only APP_BASE_URL and LIVE_BROWSER_ALLOWED_ORIGINS, as before.
# The dev server's addresses; add any other address you open the app at.
APP_ORIGINS = env.list("APP_ORIGINS", default=["http://localhost:5173", "http://127.0.0.1:5173"])
# The Host names the backend answers (ALLOWED_HOSTS in dev.py; LAN_HOST is added when set).
# Any other Host gets 400, so a page that points its own domain at 127.0.0.1 (DNS rebinding)
# cannot read the API. `backend` is the compose service name the Vite proxy, SvelteKit's
# server-side fetch and the LAN gateway reach Django by; tests add `testserver` themselves.
APP_HOSTS = env.list("APP_HOSTS", default=["localhost", "127.0.0.1", "backend"])

# --- Market context and similar ads (apps/personal/market.py) ---
# "Similar" to an ad: same property and listing type, active, one row per property, within
# MARKET_RADIUS_M of the ad, and a size within plus or minus MARKET_SIZE_TOLERANCE_PCT of its
# size (living area for everything but plots, plot size for plots). Fewer than
# MARKET_MIN_SAMPLE such ads: no verdict, only the count. The verdict reads "about the same"
# while the ad's price per size is within MARKET_VERDICT_BAND_PCT of the comparables' median.
MARKET_RADIUS_M = 10_000
MARKET_SIZE_TOLERANCE_PCT = 30
MARKET_MIN_SAMPLE = 5
MARKET_VERDICT_BAND_PCT = 10
# Similar-ads endpoint: rows when `limit` is not given, and the most it will return.
MARKET_SIMILAR_DEFAULT_LIMIT = 6
MARKET_SIMILAR_MAX_LIMIT = 20

# --- Listing lifecycle (apps/listings/lifecycle.py): price history, removed ads ---
# Complete, healthy scans in a row that must miss an ad before it is marked inactive.
INACTIVE_AFTER_MISSED_SCANS = env.int("INACTIVE_AFTER_MISSED_SCANS", default=3)
# Mass-miss guard: when a scan misses more than this share of a source's active ads (and at
# least LIFECYCLE_MASS_MISS_MIN_COUNT of them), it is taken for a broken scan (a redesign, a
# changed search URL) and no miss is counted at all.
LIFECYCLE_MAX_MISSED_SHARE = 0.5
LIFECYCLE_MASS_MISS_MIN_COUNT = 3
# Mass-sold guard (apps/listings/store.settle_sold): when one crawl would switch off more than
# this share of the source's active rows of its property type (and at least SOLD_GUARD_MIN_COUNT
# of them), the marker is taken for broken (a redesign, a selector matching a label every card
# carries) and nothing is switched off. Sold ads we do not hold, or hold inactive, do not count.
# Below the minimum the share is not judged, so one or two sold ads on a small source work.
SOLD_GUARD_MAX_SHARE = 0.5
SOLD_GUARD_MIN_COUNT = 3
# How long after a price cut the "price dropped" badge stays on an ad.
PRICE_DROP_BADGE_DAYS = 30

# --- Change log (apps/listings/store.py, ListingChange): what a seller changed ---
# The longest old or new value one change row keeps, in characters (a description keeps the
# part around what changed), and how much unchanged text is kept on each side of a change.
LISTING_CHANGE_TEXT_MAX = 300
LISTING_CHANGE_TEXT_CONTEXT = 40
# Signature rollout (apps/listings/signature.only_short_cuts, store._changes): until this ISO
# date (inclusive) a description that only lost a few short runs of words is the parser's
# change, not the seller's: the scrubbed leftover of a contact line the spiders now cut whole
# ("Daugiau informacijos" of "Daugiau informacijos tel. +370 ..."). Empty switches it off;
# after the date the code path is dead. Each run at most MAX_CUT_WORDS words, all of them at
# most MAX_CUT_SHARE of the stored text's words.
SIGNATURE_ROLLOUT_QUIET_UNTIL = env("SIGNATURE_ROLLOUT_QUIET_UNTIL", default="2026-12-05")
SIGNATURE_ROLLOUT_MAX_CUT_WORDS = env.int("SIGNATURE_ROLLOUT_MAX_CUT_WORDS", default=25)
SIGNATURE_ROLLOUT_MAX_CUT_SHARE = env.float("SIGNATURE_ROLLOUT_MAX_CUT_SHARE", default=0.5)
# Until this ISO date (inclusive) whole lines that come back in a description with line breaks,
# nothing else changed, are the parser's change: lines the retired whole-line call-me rule cut
# on 28 Nov, back less the call-me sentence (signature.back_from_retired_rule). A line the
# seller adds looks the same, so the date is short: every over-cut ad is active in a source
# scanned each morning. Empty switches it off.
SIGNATURE_RETIRED_LINES_QUIET_UNTIL = env(
    "SIGNATURE_RETIRED_LINES_QUIET_UNTIL", default="2026-11-30"
)

# --- Geocoding (apps/geo/geocoder.py) ---
# A "not found" answer is trusted this long, then the geocoder is asked again.
GEOCODE_NEGATIVE_TTL_DAYS = 7
# One request to Nominatim: its timeout, the pause before the single retry, and how long a
# process fails fast after a lookup failed twice (so a dead Nominatim costs one wait, not one
# per ad).
GEOCODE_TIMEOUT_S = 5
GEOCODE_RETRY_BACKOFF_S = 0.5
GEOCODE_BREAKER_S = 30
# Threads the scraper's GeocodePipeline uses for lookups (also the most parallel requests it
# sends to Nominatim).
GEOCODE_THREADS = 2
# The search box (/api/geocode): results shown, and how long an answer is reused.
GEOCODE_SEARCH_RESULTS = 5
GEOCODE_SEARCH_CACHE_S = 24 * 60 * 60
# regeocode_listings: listings with a city-level or blank precision tried again per run.
REGEOCODE_BATCH_SIZE = 50
# An address that names a municipality ("Kretingos r. sav., Stančiuose") is also tried without
# it, and village and street names repeat across Lithuania. Such a hit is kept only this close
# to the municipality's own point (the largest district municipalities reach about 45 km from
# theirs), so it can never land in a far district and stay there for good.
GEOCODE_FALLBACK_MAX_KM = env.float("GEOCODE_FALLBACK_MAX_KM", default=50.0)

# --- Keyword scoring (apps/personal/scoring.py) ---
# A rule's weight must lie in [-KEYWORD_WEIGHT_LIMIT, +KEYWORD_WEIGHT_LIMIT]; the seeded rules use
# -3..+3, the rest is headroom for the owner.
KEYWORD_WEIGHT_LIMIT = 10
# A stem shorter than this folds to something that starts too many words ("up", "ir").
KEYWORD_MIN_TERM_LENGTH = 3
KEYWORD_MAX_TERM_LENGTH = 60
KEYWORD_MAX_TERMS = 30
# Sample ads shown when the owner tests a stem before saving it.
KEYWORD_PREVIEW_SAMPLES = 10
# Listings read and written per step of a full re-score.
KEYWORD_RESCORE_BATCH_SIZE = 500

# --- Scan reliability (apps/listings/health.py, tasks.run_spider) ---
# A run that failed (crash, timeout, non-zero exit) or came back empty with errors is retried
# automatically, unless it was blocked or needs a person. The n-th retry waits
# SCAN_RETRY_BASE_MINUTES * SCAN_RETRY_FACTOR ** (n - 1): 10, 30, 90 minutes by default.
SCAN_RETRY_BASE_MINUTES = env.int("SCAN_RETRY_BASE_MINUTES", default=10)
SCAN_RETRY_FACTOR = env.int("SCAN_RETRY_FACTOR", default=3)
SCAN_RETRY_MAX_RETRIES = env.int("SCAN_RETRY_MAX_RETRIES", default=3)
# Failures in a row (failed, empty or blocked runs) at which a source counts as failing.
SCAN_FAILING_AFTER = env.int("SCAN_FAILING_AFTER", default=3)
# Missed schedules (the laptop slept, the stack was off, or the crawl died with its worker at
# a source's scan time): each target of a scheduled source with no finished crawl since its
# last scan time gets one catch-up run (apps/listings/tasks.missed_since; a row left running
# past the source's time limit is closed as interrupted first and does not count). The check
# runs when a worker starts and every
# SCAN_CATCH_UP_EVERY_MINUTES (a divisor of 60), so a missed scan starts within minutes of
# the machine being back.
SCAN_CATCH_UP_EVERY_MINUTES = 10
# A scan time younger than this is not "missed" yet: its scheduled run may still be queued.
SCAN_CATCH_UP_GRACE_MINUTES = 30
# A run started up to this long before a scan time counts for it (a scan by hand at 05:00
# covers the 06:00 one).
SCAN_CATCH_UP_SLACK_HOURS = 2
# Catch-up runs start this long after the check, then one every SCAN_CATCH_UP_SPACING_MINUTES,
# so the single scraper worker gets them one by one.
SCAN_CATCH_UP_FIRST_DELAY_S = 120
SCAN_CATCH_UP_SPACING_MINUTES = 10
# A scheduled run is skipped when the same source started a run less than this long ago (a
# catch-up or a retry got there first).
SCAN_DUPLICATE_WINDOW_MINUTES = 120
# A scan queued by hand on /scans counts as waiting (no second one is queued) until a run of
# the source starts, or for at most this long, so a task lost with its worker stops blocking.
SCAN_MANUAL_QUEUED_MAX_HOURS = env.int("SCAN_MANUAL_QUEUED_MAX_HOURS", default=6)

# --- Scan visibility (apps/listings/scrape_runs.py, health.py) ---
# Ads a run dropped that are kept on its ScrapeRun row (URL, reason, title); the rest are only
# counted (`dropped_items_cut`).
SCAN_DROPPED_ITEMS_MAX = env.int("SCAN_DROPPED_ITEMS_MAX", default=200)
# A source shows the "scans stop at the page cap" warning once this many of its latest scheduled
# scans in a row (per property type) were cut at `max_pages`. Only the latest SCAN_CAP_LOOKBACK
# scans of a source are looked at.
SCAN_CAP_WARN_AFTER = env.int("SCAN_CAP_WARN_AFTER", default=2)
SCAN_CAP_LOOKBACK = env.int("SCAN_CAP_LOOKBACK", default=40)

# --- Browser sessions and the needs-attention queue (apps/listings/attention.py) ---
# Sources that scan through a persistent browser profile. The scrapers read the same env var
# (scrapers/realestate_spiders/settings.py), with the same default: aruodas, whose captcha the
# owner solves in the live browser (owner, 2 Dec 2026). Set it empty for no session at all.
BROWSER_SESSION_SOURCES = env.list("BROWSER_SESSION_SOURCES", default=["aruodas"])
# Messages and attention items point the owner at the activity page (APP_BASE_URL/activity),
# where the live browser shows the source's profile (apps/listings/live_browser.py).
# Most items GET /api/attention/ returns.
ATTENTION_LIST_LIMIT = 200
# Where the profiles live in the scrapers containers (the `browser_profiles` volume).
BROWSER_PROFILES_DIR = env("BROWSER_PROFILES_DIR", default="/profiles")
# How long a profile opened for the owner stays open at most (live browser and
# `pnpm session`); also the cap on the minutes POST /api/live-browser/open accepts.
BROWSER_SESSION_VIEW_MINUTES = env.int("BROWSER_SESSION_VIEW_MINUTES", default=30)

# --- Live browser and the activity page (apps/listings/live_browser.py, activity_api.py) ---
# A crawl in the live browser that meets a CAPTCHA, check or login wall opens the blocked page
# there for the owner (a "block" session). Off: only the attention item and the message.
LIVE_BROWSER_TAKE_OVER = env.bool("LIVE_BROWSER_TAKE_OVER", default=True)
# Is a worker consuming the `browser` queue? Celery's ping waits this long for answers, and
# the answer (with the queue snapshot) is reused for this long.
LIVE_BROWSER_PING_TIMEOUT_S = env.float("LIVE_BROWSER_PING_TIMEOUT_S", default=1.0)
LIVE_BROWSER_STATUS_CACHE_S = env.int("LIVE_BROWSER_STATUS_CACHE_S", default=5)
# How often an open session checks for a close request or its end time.
LIVE_BROWSER_POLL_S = env.float("LIVE_BROWSER_POLL_S", default=2.0)
# Chromium gets this long to quit after being asked, then it is killed.
LIVE_BROWSER_STOP_GRACE_S = env.int("LIVE_BROWSER_STOP_GRACE_S", default=10)
# A session still queued after this long is not opened any more (it waited behind scans for
# hours, or no worker took it): it is marked failed and frees the screen.
LIVE_BROWSER_QUEUE_MAX_MINUTES = env.int("LIVE_BROWSER_QUEUE_MAX_MINUTES", default=180)
# An open session this long past its end time lost its worker (a restart): marked failed.
LIVE_BROWSER_STALE_GRACE_MINUTES = env.int("LIVE_BROWSER_STALE_GRACE_MINUTES", default=5)
# Origins allowed to open or close the live browser: a POST from any other web page in the
# owner's own browser is refused. The dev server's screen proxy keeps the same rule
# (frontend/vite.config.ts).
LIVE_BROWSER_ALLOWED_ORIGINS = env.list(
    "LIVE_BROWSER_ALLOWED_ORIGINS",
    default=["http://localhost:5173", "http://127.0.0.1:5173"],
)
# The activity page: how many finished runs and live browser sessions it lists, and how old
# a "running" row may be before it counts as a leftover of a killed crawl, not a scan.
ACTIVITY_RECENT_RUNS = env.int("ACTIVITY_RECENT_RUNS", default=30)
ACTIVITY_SESSIONS = env.int("ACTIVITY_SESSIONS", default=10)
ACTIVITY_RUNNING_MAX_HOURS = env.int("ACTIVITY_RUNNING_MAX_HOURS", default=6)

# --- Site discovery (apps/listings/discovery.py): Brave Search finds ad sites not scanned yet ---
# The official Brave Search API. Empty key = the feature is off: no request, no row, and /sites
# says how to turn it on. Only the search phrases from sites.yml and the key leave the machine;
# no result page is ever fetched.
BRAVE_SEARCH_API_KEY = env("BRAVE_SEARCH_API_KEY", default="")
BRAVE_SEARCH_URL = env("BRAVE_SEARCH_URL", default="https://api.search.brave.com/res/v1/web/search")
# Where and in which language the results are wanted (Brave's `country` and `search_lang`).
SITE_DISCOVERY_COUNTRY = env("SITE_DISCOVERY_COUNTRY", default="LT")
SITE_DISCOVERY_LANGUAGE = env("SITE_DISCOVERY_LANGUAGE", default="lt")
# Results asked for per search (Brave's maximum is 20).
SITE_DISCOVERY_RESULTS_PER_SEARCH = env.int("SITE_DISCOVERY_RESULTS_PER_SEARCH", default=20)
# Most search phrases sent in one run (the rest of sites.yml's `searches:` wait for the next).
SITE_DISCOVERY_MAX_SEARCHES = env.int("SITE_DISCOVERY_MAX_SEARCHES", default=10)
# Longest `searches:` list sites.yml may hold.
SITE_DISCOVERY_MAX_SEARCHES_LISTED = env.int("SITE_DISCOVERY_MAX_SEARCHES_LISTED", default=30)
# Seconds between two requests (Brave's free plan allows about one request a second).
SITE_DISCOVERY_GAP_S = env.float("SITE_DISCOVERY_GAP_S", default=1.1)
SITE_DISCOVERY_TIMEOUT_S = env.float("SITE_DISCOVERY_TIMEOUT_S", default=15.0)
# Most suggestions /sites lists at once (newest first).
SITE_DISCOVERY_LIST_MAX = env.int("SITE_DISCOVERY_LIST_MAX", default=100)
# Result pages kept per suggested site, as examples.
SITE_DISCOVERY_EXAMPLES = env.int("SITE_DISCOVERY_EXAMPLES", default=5)
# Hosts that are never ad sites (and their subdomains); a result there is skipped.
SITE_DISCOVERY_IGNORE_HOSTS = env.list(
    "SITE_DISCOVERY_IGNORE_HOSTS",
    default=[
        "google.com",
        "wikipedia.org",
        "youtube.com",
        "registrucentras.lt",
        "rekvizitai.vz.lt",
        "lrs.lt",
        "lrt.lt",
        "delfi.lt",
        "15min.lt",
        "tiktok.com",
        "pinterest.com",
        "reddit.com",
    ],
)
# Weekly run, local time (Europe/Vilnius). Day 1 = Monday.
SITE_DISCOVERY_DAY_OF_WEEK = env.int("SITE_DISCOVERY_DAY_OF_WEEK", default=1)
SITE_DISCOVERY_HOUR = env.int("SITE_DISCOVERY_HOUR", default=6)
SITE_DISCOVERY_MINUTE = env.int("SITE_DISCOVERY_MINUTE", default=30)

# --- Daily digest (apps/search/digest.py, apps/listings/channels.py) ---
# Where mail goes. The defaults are the local Mailpit container, so with them nothing leaves
# this machine: read it in the Mailpit inbox at http://localhost:8025. For a real mailbox set
# all of these in .env (host, port, user, password, TLS, sender).
EMAIL_HOST = env("EMAIL_HOST", default="mailpit")
EMAIL_PORT = env.int("EMAIL_PORT", default=1025)
EMAIL_HOST_USER = env("EMAIL_HOST_USER", default="")
EMAIL_HOST_PASSWORD = env("EMAIL_HOST_PASSWORD", default="")
EMAIL_USE_TLS = env.bool("EMAIL_USE_TLS", default=False)
DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL", default="noreply@nt.local")
# Seconds to wait for the SMTP server. Django's default is no limit, so a server that stalls
# after the connect would hold a send (and the crawl or the locks around it) forever.
EMAIL_TIMEOUT = env.int("EMAIL_TIMEOUT", default=15)
# Telegram bot (make one with @BotFather). Both are needed. The token is read from settings at
# call time and scrubbed from every log line and error text (channels.scrub).
TELEGRAM_BOT_TOKEN = env("TELEGRAM_BOT_TOKEN", default="")
TELEGRAM_CHAT_ID = env("TELEGRAM_CHAT_ID", default="")
TELEGRAM_TIMEOUT_S = env.int("TELEGRAM_TIMEOUT_S", default=10)
# Narrow the channels that are set up to these (comma-separated: email,telegram). Empty = all.
DIGEST_CHANNELS = env.list("DIGEST_CHANNELS", default=[])
# Local hour (Europe/Vilnius) from which today's digest goes out.
DIGEST_HOUR = env.int("DIGEST_HOUR", default=8)
# Most ads in one digest; the rest are only counted ("dar N skelbimų").
DIGEST_MAX_ADS = env.int("DIGEST_MAX_ADS", default=30)
# Look-back of the very first digest on a channel (there is no earlier digest to start from).
DIGEST_FIRST_RUN_HOURS = env.int("DIGEST_FIRST_RUN_HOURS", default=24)
# Where the app's pages live, for the links in a digest.
APP_BASE_URL = env("APP_BASE_URL", default="http://localhost:5173")

# --- Instant alerts and reminders (apps/search/alerts.py, apps/search/reminders.py) ---
# How often beat looks for new ads that match a filter with "Pranešti iškart" on.
INSTANT_ALERT_EVERY_MINUTES = env.int("INSTANT_ALERT_EVERY_MINUTES", default=5)
# Only ads first seen within this many hours can be announced. Switching an alert on (or a
# long pause of the stack) therefore never sends the whole backlog: older ads are left to the
# daily digest, which lists them anyway.
INSTANT_ALERT_WINDOW_HOURS = env.int("INSTANT_ALERT_WINDOW_HOURS", default=6)
# Most ads in one instant message (one message per filter per pass). The ads cut by this cap
# are not marked as announced, so the next pass sends them in a message of their own.
INSTANT_ALERT_MAX_ADS = env.int("INSTANT_ALERT_MAX_ADS", default=5)
# A burst (the first scan of a new source, land switched on) can match far more ads than
# that. Above this many waiting ads for one filter, one message lists the best
# INSTANT_ALERT_MAX_ADS and says how many more there are; the rest are recorded as announced
# without being listed, so they do not follow as dozens of messages five minutes apart.
INSTANT_ALERT_FLOOD_AFTER = env.int("INSTANT_ALERT_FLOOD_AFTER", default=15)
# A reminder (ListingMark.remind_at) is listed in each daily digest from its date until this
# many days after it, then it stops being repeated (the mark itself is kept).
REMINDER_REPEAT_DAYS = env.int("REMINDER_REPEAT_DAYS", default=7)
# Viewings (ListingMark.viewing_at) are listed for today and this many days ahead.
REMINDER_VIEWING_DAYS_AHEAD = env.int("REMINDER_VIEWING_DAYS_AHEAD", default=1)
# A note is clipped to this many characters on a reminder line.
REMINDER_NOTE_CHARS = env.int("REMINDER_NOTE_CHARS", default=80)

# --- AI Classification ---
ANTHROPIC_API_KEY = env("ANTHROPIC_API_KEY", default="")
# Narrative evaluation and planning-document extraction.
CLAUDE_EVAL_MODEL = env("CLAUDE_EVAL_MODEL", default="claude-sonnet-5-5")
# Cleanup, preference extraction and the dedup fallback.
CLAUDE_FAST_MODEL = env("CLAUDE_FAST_MODEL", default="claude-haiku-5-5")
# Time limit of one Claude call, in seconds, and how often the SDK retries a failed one
# (apps/classifier/llm.get_client). The anthropic 2.14 defaults are a 600 s read timeout and
# 2 retries, so one hung call could hold a worker for about 30 minutes. The longest calls ask
# for 4096 tokens, which take well under a minute.
CLAUDE_TIMEOUT_S = env.float("CLAUDE_TIMEOUT_S", default=120.0)
CLAUDE_MAX_RETRIES = env.int("CLAUDE_MAX_RETRIES", default=2)

# --- Jev (TypeSafe System One) judgment layer: apps/classifier/judge.py ---
# off: today's path, Jev is never called. shadow: the current decider decides, Jev is asked
# too and both are logged. on: Jev decides when its probability clears the question's
# threshold, otherwise the fallback decides. TYPESAFE_API_KEY is read from os.environ at
# call time, never from settings.
JEV_MODE = env("JEV_MODE", default="off")
# A versioned ID. Aliases (jev-latest, jev-preview) move between releases and shift
# confidence, so judge.py refuses them.
JEV_MODEL = env("JEV_MODEL", default="jev-1.14.0")
# Per-HTTP-operation timeout, and retries after the first attempt. The worst case for one
# request is about (1 + retries) x timeout plus a short backoff, then the fallback decides.
JEV_TIMEOUT_S = env.float("JEV_TIMEOUT_S", default=10.0)
JEV_MAX_RETRIES = env.int("JEV_MAX_RETRIES", default=1)
# Yes/no questions: Jev decides "yes" at P(yes) >= yes and "no" at P(yes) <= no.
# Choice and score questions: Jev decides when its top option has P >= min_probability.
JEV_DEFAULT_THRESHOLD = {"yes": 0.90, "no": 0.10, "min_probability": 0.90}
# Dedup's "same property?" question (apps/classifier/dedup.py). P(same) between the two bounds
# is the grey band: Claude decides. At or above the high bound, or at or below the low one,
# Jev decides (JEV_MODE=on); in shadow Claude always decides and Jev is only logged.
DEDUP_GREY_BAND_LOW = env.float("DEDUP_GREY_BAND_LOW", default=0.2)
DEDUP_GREY_BAND_HIGH = env.float("DEDUP_GREY_BAND_HIGH", default=0.8)
# Most pairs one dedup run sends to a judge. Pairs already judged do not count.
DEDUP_MAX_PAIRS_PER_RUN = env.int("DEDUP_MAX_PAIRS_PER_RUN", default=200)
# A grey-band pair whose question failed this many runs in a row (timeout, API error, an
# answer that does not validate) is not asked again while its content holds: it stays
# "unsure" for the owner. New content (the seller edits an ad) is a new question.
DEDUP_AI_MAX_FAILURES = env.int("DEDUP_AI_MAX_FAILURES", default=3)
# Per-question overrides keyed by question name, e.g. {"same_property": {"yes": 0.95}}.
# Missing keys inherit JEV_DEFAULT_THRESHOLD.
JEV_THRESHOLDS: dict[str, dict[str, float]] = {
    "same_property": {"yes": DEDUP_GREY_BAND_HIGH, "no": DEDUP_GREY_BAND_LOW},
}

# --- Dedup: deterministic cross-source matching (apps/classifier/fuzzy.py, dedup.py) ---
# Score at or above AUTO_SAME (with two kinds of evidence, one a full address or photo
# match) clusters the pair without AI; at or below AUTO_DIFFERENT it is "different"; between
# them the judge above decides. Pinned by apps/classifier/tests/test_fuzzy.py
# (TestThresholds): the weakest true duplicate in the table (same address and area; price 4%,
# rooms one and year two apart: 0.85) clears 0.80, while the strongest anchored near miss
# (same address and price, area 20% apart: 0.75) does not. Same price and area in another
# village (0.38, 0.47 with rooms and year) falls under 0.50, while a real duplicate with a
# stale price and area on one portal (0.55) stays above it and goes to the judge.
DEDUP_AUTO_SAME = env.float("DEDUP_AUTO_SAME", default=0.80)
DEDUP_AUTO_DIFFERENT = env.float("DEDUP_AUTO_DIFFERENT", default=0.50)
# Candidate pairs: two precise pins this close, or same city with price and area (plots:
# plot size) within this fraction.
DEDUP_CANDIDATE_RADIUS_M = 150
DEDUP_CANDIDATE_TOLERANCE = 0.10
# Hard vetoes: area (plots: plot size) apart by more than this fraction; precise pins
# further apart than this.
DEDUP_VETO_AREA_DIFF = 0.25
DEDUP_VETO_DISTANCE_M = 1000
# Two photo dHashes at most this many bits apart are the same photo (re-encoded, resized).
DEDUP_PHOTO_MAX_HAMMING = 4
# A photo found in more listings than this is an agency logo or placeholder, not evidence.
DEDUP_PHOTO_COMMON_MAX = 4
# An AI "same" below this confidence is recorded as unsure and not clustered.
DEDUP_AI_MIN_CONFIDENCE = 0.7
# Two ads of one portal (fuzzy.same_portal_verdict): a development of identical houses looks
# like a repost, so an automatic merge needs at least this many near-identical photos (plus a
# "same" score, a matching size, no third ad with those photos, not new construction). Under
# REVIEW_MIN the pair is "different" (both cards stay); between it and a merge, the owner
# decides. Pinned by test_fuzzy.py (TestSamePortal): the real realu pair (0.78) is unsure,
# two houses that only share a town and a price band (0.55) are not shown to the owner.
DEDUP_SAME_SOURCE_MIN_PHOTOS = 2
DEDUP_SAME_SOURCE_REVIEW_MIN = 0.70
# Most new same-portal "unsure" pairs one run adds to the owner's queue (most alike first);
# the rest wait for the next run. They never go to the AI judge.
DEDUP_MAX_SAME_SOURCE_UNSURE_PER_RUN = 100
# Canonical ad of a cluster, after active, photos and completeness: earlier source wins.
DEDUP_SOURCE_PRIORITY = ["aruodas", "domoplius", "skelbiu"]
# Photo hashing (apps/classifier/photo_hash.py): first N photos per ad, polite fetches.
DEDUP_PHOTOS_PER_LISTING = 4
DEDUP_PHOTO_HOST_DELAY_S = 3.0
DEDUP_PHOTO_TIMEOUT_S = 10.0
DEDUP_PHOTO_MAX_BYTES = 5_000_000
# Most redirects one photo (or robots.txt) fetch follows. Each hop is checked like the first:
# http(s) only, a public address, its own robots.txt and its own place in the 3 s pacer.
DEDUP_PHOTO_MAX_REDIRECTS = env.int("DEDUP_PHOTO_MAX_REDIRECTS", default=3)
# A photo that failed for a passing reason (timeout, connection error, 429, 408, 5xx) is tried
# again on a later run, no sooner than RETRY_AFTER_HOURS after its last try, and given up for
# good after MAX_ATTEMPTS tries. A 404, 410, a non-image, a too-large file, robots.txt or a
# refused address is permanent at once.
DEDUP_PHOTO_MAX_ATTEMPTS = env.int("DEDUP_PHOTO_MAX_ATTEMPTS", default=4)
DEDUP_PHOTO_RETRY_AFTER_HOURS = env.float("DEDUP_PHOTO_RETRY_AFTER_HOURS", default=4.0)

# --- Disk space warning (apps/listings/system_api.py; scripts/stack.sh reads the same name) ---
# Free space, in GB, on the Docker disk below which the app warns that the database is about to
# stop accepting writes. A warning only: nothing is ever pruned or deleted because of it.
DISK_WARN_FREE_GB = env.float("DISK_WARN_FREE_GB", default=5)

# --- CSV export (apps/personal/export_api.py) ---
# Most properties one /api/export/listings.csv file holds. When more match, the file stops here
# and its last line says so; narrow the filters to get the rest.
EXPORT_CSV_MAX_ROWS = 5000

# --- Rate limiting ---
RATELIMIT_USE_CACHE = "default"
RATELIMIT_VIEW_RATE = "60/m"  # default fallback rate

# --- GeoPortal WFS ---
GEOPORTAL_WFS_URL = env("GEOPORTAL_WFS_URL", default="https://www.geoportal.lt/mapproxy/wfs")
GEOPORTAL_LAYER_CADASTRE = env("GEOPORTAL_LAYER_CADASTRE", default="geoportal:NTKR_SKLYPAI")
GEOPORTAL_LAYER_HERITAGE = env("GEOPORTAL_LAYER_HERITAGE", default="geoportal:KVR_OBJEKTAI")
GEOPORTAL_LAYER_RESTRICTIONS = env("GEOPORTAL_LAYER_RESTRICTIONS", default="geoportal:SZNS_ZONOS")
