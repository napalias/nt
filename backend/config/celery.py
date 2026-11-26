import logging
import os
from collections.abc import Iterable
from datetime import timedelta

from celery import Celery
from celery.schedules import crontab
from celery.signals import beat_init, worker_ready
from django.conf import settings

from apps.listings.sources import RUN_SPIDER_TASK, beat_entry_name, scheduled_sources

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.dev")

logger = logging.getLogger(__name__)

CATCH_UP_TASK = "apps.listings.tasks.catch_up_missed_scans"
# A worker that just started waits this long before checking for missed scans, so beat and
# the other worker are up too.
CATCH_UP_ON_START_DELAY_S = 60

app = Celery("realestate")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()

# Scrape schedules are owned by the source registry (apps/listings/sources.py): edit it,
# not the admin. Spider args, delays and property types are read by run_spider at run time.
SCAN_ENTRIES = {
    beat_entry_name(source.spider): {
        "task": RUN_SPIDER_TASK,
        "schedule": crontab(**source.schedule.crontab_kwargs()),
        "args": [source.spider],
        "kwargs": {"trigger": "beat"},  # recorded on the ScrapeRun, not sent to the spider
    }
    for source in scheduled_sources()
}

OTHER_ENTRIES = {
    "nightly-db-backup": {
        "task": "apps.listings.tasks.nightly_db_backup",
        "schedule": crontab(hour=3, minute=0),
    },
    "classify-new-listings": {
        "task": "apps.classifier.tasks.classify_new_listings",
        "schedule": crontab(hour=9, minute=0),
        "kwargs": {"limit": 50},
    },
    "cleanup-descriptions": {
        "task": "apps.classifier.tasks.cleanup_descriptions",
        "schedule": crontab(hour=9, minute=30),
        "kwargs": {"limit": 50},
    },
    "dedup-nightly": {
        "task": "apps.classifier.tasks.cluster_listings",
        "schedule": crontab(hour=10, minute=0),
    },
    # Photo hashes for dedup: small batches a few times a day, ahead of the 10:00 dedup run.
    "hash-listing-photos": {
        "task": "apps.classifier.tasks.hash_listing_photos",
        "schedule": crontab(hour="8,14,20", minute=20),
        "kwargs": {"limit": 15},
    },
    "check-listing-validity": {
        "task": "apps.listings.tasks.check_listing_validity",
        "schedule": crontab(hour=11, minute=0),
        "kwargs": {"batch_size": 100},
    },
    # Listings left on a city-centre point by a geocoder outage: ask again, through the cache.
    "regeocode-listings": {
        "task": "apps.geo.tasks.regeocode_listings",
        "schedule": crontab(hour=11, minute=30),
    },
    # The daily digest (apps/search/digest.py) replaced the old 30-minute saved-search e-mail.
    # The first entry fires at DIGEST_HOUR; the hourly one catches up when the laptop was
    # asleep then. Both are safe to repeat: a channel never gets a second digest in a day.
    "send-daily-digest": {
        "task": "apps.search.tasks.send_daily_digest",
        "schedule": crontab(hour=settings.DIGEST_HOUR, minute=0),
    },
    "send-digest-if-due": {
        "task": "apps.search.tasks.send_digest_if_due",
        "schedule": crontab(minute=20),
    },
    # Instant alerts (apps/search/alerts.py): new ads that match a filter with the alert on.
    # Safe to repeat: an ad is announced once per filter, and two overlapping runs are locked.
    "send-instant-alerts": {
        "task": "apps.search.tasks.send_instant_alerts",
        "schedule": timedelta(minutes=settings.INSTANT_ALERT_EVERY_MINUTES),
    },
    # Blocked / needs-human / failed / twice-empty scans: e-mail, once per source per 24 h.
    "notify-scrape-problems": {
        "task": "apps.listings.tasks.notify_scrape_problems",
        "schedule": crontab(minute=45),
    },
    # Site discovery (apps/listings/discovery.py): once a week, Brave Search suggests ad sites
    # the app does not scan yet. A quiet no-op until BRAVE_SEARCH_API_KEY is in .env.
    "discover-sites": {
        "task": "apps.listings.tasks.discover_sites",
        "schedule": crontab(
            day_of_week=settings.SITE_DISCOVERY_DAY_OF_WEEK,
            hour=settings.SITE_DISCOVERY_HOUR,
            minute=settings.SITE_DISCOVERY_MINUTE,
        ),
    },
    # Scans whose time passed while the laptop slept or the stack was off get one late run.
    # Checked every few minutes and on worker start, so it follows a wake-up closely.
    "catch-up-missed-scans": {
        "task": CATCH_UP_TASK,
        "schedule": crontab(minute=f"*/{settings.SCAN_CATCH_UP_EVERY_MINUTES}"),
    },
}

app.conf.beat_schedule = {**SCAN_ENTRIES, **OTHER_ENTRIES}

# Tasks whose beat rows the registry owns. The two gov tasks were folded into run_spider and
# notify_saved_searches was replaced by the daily digest; their names stay here only so their
# old rows get pruned (a row for a task that no longer exists would fail on every run).
MANAGED_SCAN_TASKS = (
    RUN_SPIDER_TASK,
    "apps.permits.tasks.run_infostatyba_spider",
    "apps.planning.tasks.scrape_tpdris",
    "apps.search.tasks.notify_saved_searches",
)


def prune_stale_scan_tasks(keep: Iterable[str]) -> list[str]:
    """Delete scan rows from the DatabaseScheduler table that are not in `keep`.

    django-celery-beat copies beat_schedule into the DB but never removes entries dropped
    from it, so a disabled or renamed source would keep firing. Returns the deleted names.
    """
    from django_celery_beat.models import PeriodicTask, PeriodicTasks

    stale = PeriodicTask.objects.filter(task__in=MANAGED_SCAN_TASKS).exclude(name__in=set(keep))
    names = sorted(stale.values_list("name", flat=True))
    if names:
        stale.delete()
        # The running scheduler reloads from the DB when this timestamp moves.
        PeriodicTasks.update_changed()
        logger.info("Pruned stale scan schedules: %s", ", ".join(names))
    return names


@beat_init.connect
def _prune_on_beat_start(sender: object = None, **kwargs: object) -> None:
    try:
        prune_stale_scan_tasks(app.conf.beat_schedule)
    except Exception:
        # Beat must keep running the backups and other jobs; say loudly what is left.
        logger.exception("Could not prune stale scan schedules; removed sources may still run")


@worker_ready.connect
def _catch_up_on_worker_start(sender: object = None, **kwargs: object) -> None:
    """The laptop was off: queue the check for scans whose time passed meanwhile.

    Both workers send it; the check locks each source's state, so the second finds the runs
    the first queued and adds none."""
    try:
        app.send_task(CATCH_UP_TASK, countdown=CATCH_UP_ON_START_DELAY_S)
    except Exception:
        # The worker must still start; the hourly beat entry runs the check later.
        logger.exception("Could not queue the missed-scan check on worker start")
