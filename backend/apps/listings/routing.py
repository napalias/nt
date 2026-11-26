"""Which Celery queue a task goes to (settings.CELERY_TASK_ROUTES names `route_task`).

Two workers run crawls, both built from the scrapers image, each one task at a time:

- `scraper_worker` consumes `scraping`: plain HTTP and curl_cffi sources, headless.
- `live_browser` consumes `browser`: every source that scans in a real browser (fetch mode
  PLAYWRIGHT, or a session source in BROWSER_SESSION_SOURCES), headed, on the virtual screen
  the owner watches on /activity, plus `open_live_browser`, the profile opened for him. One
  queue and concurrency 1 mean a scan and an open profile never share the screen.

The router decides per call from the source name, so every way a scan is queued lands in
the right place: beat entries, catch-up runs, retries, the resume after an attention item and
a hand-queued run all pass the name as the task's first argument. No Django models here: the
router runs in every process that publishes a task, the crawls included.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from django.conf import settings

from apps.listings.sources import RUN_SPIDER_TASK, FetchMode, get_source

SCRAPING_QUEUE = "scraping"
BROWSER_QUEUE = "browser"
OPEN_LIVE_BROWSER_TASK = "apps.listings.tasks.open_live_browser"


def scans_in_browser(spider: str) -> bool:
    """Does this registry source scan in a real browser? False for a name not in it."""
    try:
        source = get_source(spider)
    except ValueError:
        return False
    return source.fetch_mode == FetchMode.PLAYWRIGHT or spider in settings.BROWSER_SESSION_SOURCES


def queue_for_source(spider: str) -> str:
    """The queue a scan of `spider` goes to. An unknown name goes to `scraping`, where
    run_spider refuses it with the registry's error."""
    return BROWSER_QUEUE if scans_in_browser(spider) else SCRAPING_QUEUE


def _spider_name(args: Sequence[object] | None, kwargs: Mapping[str, object] | None) -> str:
    if args:
        return str(args[0])
    if kwargs and "name" in kwargs:
        return str(kwargs["name"])
    return ""


def route_task(
    name: str,
    args: Sequence[object] | None = None,
    kwargs: Mapping[str, object] | None = None,
    options: Mapping[str, object] | None = None,
    task: object = None,
    **kw: object,
) -> dict[str, str] | None:
    """Celery router: `run_spider` by its source, `open_live_browser` to the browser queue,
    anything else to the default queue (None)."""
    if name == RUN_SPIDER_TASK:
        return {"queue": queue_for_source(_spider_name(args, kwargs))}
    if name == OPEN_LIVE_BROWSER_TASK:
        return {"queue": BROWSER_QUEUE}
    return None
