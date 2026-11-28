"""Removed and sold ads: what a complete, healthy scan did not see.

`apply_scan_result(run)` runs once when a crawl closes (the scrapers' ScrapeRunRecorder). An
active ad of the run's source and property type that the scan did not see gets one more
`missed_scans`; at settings.INACTIVE_AFTER_MISSED_SCANS it becomes inactive, reason
"not_seen". A sighting (the scrapers' write pipeline) resets the count and reactivates the ad.
Nothing is ever deleted: an inactive ad keeps the owner's marks, notes and its history.

The danger is the opposite mistake: switching off live ads because a scan saw less than is
there. So every doubt means "do nothing", and the step changes nothing unless all hold:

- the source is a listing source in the registry, and the run's property type is one of its
  targets, scanned with the registry's spider args (`max_pages` aside: with a complete walk a
  different cap changed nothing);
- the run is ok (no logged error, no block, few drops), saved at least one item, and its walk
  was complete: every start URL reached its natural end, none stopped at `max_pages`, failed,
  or found an empty first page, and the crawl closed as "finished" (ScrapeRun.walk_complete);
- mass-miss guard: the unseen ads are not more than LIFECYCLE_MAX_MISSED_SHARE of the active
  ads in scope (below LIFECYCLE_MASS_MISS_MIN_COUNT unseen ads the share is not judged). A
  redesign or a changed search URL must not switch off a whole source.

"Seen" is generous on purpose. An ad counts as seen when it was sighted after the previous
scan of the same scope finished (by this run or by a sibling target's run of the same source),
and as present when its URL was on an index page of this run or belonged to an item this run
dropped (a screen, a missing field, a geocoding failure): it is on the portal, so it is no miss.

Cases considered:

- Mixed feeds (alio, skelbiu, kretingosskelbimai): a screen may drop an ad in one run and keep
  it in the next. The dropped item's URL and its index link count as present, and a miss needs
  N complete scans in a row (a sighting resets the count), so one odd verdict switches nothing
  off. An ad the spider keeps skipping on its detail page but still lists stays active.
- An ad whose property type changed: scope is the type stored on the listing. A write that
  moves it to another type hands it to that type's scans. An ad of type A found through target
  B's feed is sighted by B's run, which counts as seen for A's scan of the same round.
- Two targets of one source: separate scopes, so a house scan never counts misses for flats.
- A manual `scrapy crawl x -a max_pages=1`: the walk stops at the cap (unless the site says
  there is no next page), so it is not complete and nothing is counted. A manual run with
  other args than the registry's (a different region) counts nothing either.
- A run retried after a failure: the failed attempt is not ok and counts nothing; the retry is
  judged on its own. Sightings the failed attempt made are real sightings.
- A registry edit that narrows the search area (or old rows from a wider early search): ads
  outside the area are never seen again. If they are more than the guard's share, every scan
  of that scope trips the guard until the owner switches them off; if fewer, they go inactive
  "not_seen" after N scans.

A tripped guard is never silent. It opens (or refreshes) the source's one open `mass_miss`
item in the needs-attention queue (apps/listings/attention.py), which tells the owner once,
with the numbers and the run, and whose steps say: check the scan still finds ads; if it does
and the unseen ads are just old ones, switch them off with
`python manage.py retire_listings --source <source> --not-seen-since <date>` (inactive
"manual", never deleted; a later sighting switches an ad back on); then press resolve, which
queues a new scan. The item closes by itself (resolved, with a note, no scan queued) after a
normally applied scan, but only once every property type that could still be tripping has
passed the guard since the item was last refreshed: each type the source scans on schedule
(SCAN_PROPERTY_TYPES), the type of the scan that last tripped, and the closing run's own. A
scan that reached the guard and closed after that refresh passed it, since a trip would have
refreshed the item again. A type whose scans never qualify keeps the item open for the owner
to resolve. The queue is told outside the counting transaction and never raises.

Idempotent per run, without a marker column: a miss is counted only while the ad's
`missed_scans` is below Q, the number of qualifying runs of its scope (ok, complete, saved
something) that started after the ad was last seen, up to and including this run. The first
application always counts (earlier ones counted at most Q - 1); applying the same run again
finds `missed_scans == Q` and counts nothing. The one gap: when an earlier qualifying run since
the ad's last sighting counted nothing for it (its guard tripped, or the ad was present but
dropped), a repeat can count that run once. Even then `missed_scans` never exceeds the number
of complete, healthy scans that ran without the ad since it was last seen. The run row is
locked while the step runs, so two applications of one run cannot interleave.
"""

from __future__ import annotations

import logging
from collections.abc import Collection
from datetime import datetime
from enum import StrEnum

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.db import transaction
from django.db.models import Count, F, IntegerField, Max, OuterRef, QuerySet, Subquery
from django.db.models.functions import Coalesce
from django.utils import timezone

from apps.listings import attention
from apps.listings.models import AttentionItem, Listing, ScrapeRun
from apps.listings.normalize import stored_source_url
from apps.listings.sources import Kind, Source, get_source

logger = logging.getLogger(__name__)

# Spider args a run may set unlike the registry and still count (see the module docstring).
IGNORED_ARGS = frozenset({"max_pages"})


class Outcome(StrEnum):
    APPLIED = "applied"
    UNKNOWN_SOURCE = "unknown_source"
    NOT_LISTING_SOURCE = "not_listing_source"
    NOT_OK = "status_not_ok"
    WALK_NOT_COMPLETE = "walk_not_complete"
    NO_PROPERTY_TYPE = "no_property_type"
    NOT_A_TARGET = "not_a_target"
    NOTHING_SAVED = "nothing_saved"
    ARGS_DIFFER = "args_differ_from_registry"
    MASS_MISS = "mass_miss"


def apply_scan_result(run: ScrapeRun, present_urls: Collection[str] = ()) -> dict:
    """Count one miss for every active ad in the run's scope the run did not see, and switch
    off those that reach settings.INACTIVE_AFTER_MISSED_SCANS. Changes nothing unless every
    condition in the module docstring holds; the returned dict says what happened and why.

    `present_urls` are URLs this run found on the portal without saving them (index links,
    dropped items): ads with one of these as `source_url` are not missed.
    """
    threshold, max_share, min_count = _config()
    run, result = _count_misses(run, present_urls, threshold, max_share, min_count)
    _report_to_attention(run, result, max_share)
    return result


def _count_misses(
    run: ScrapeRun,
    present_urls: Collection[str],
    threshold: int,
    max_share: float,
    min_count: int,
) -> tuple[ScrapeRun, dict]:
    """The step itself, in one transaction. Returns the freshly read run and the result."""
    with transaction.atomic():
        # Locked, so one run is never applied twice at once; read fresh, so the checks below
        # judge the same row the qualifying-run count reads.
        run = ScrapeRun.objects.select_for_update().get(pk=run.pk)
        skipped = _skip_reason(run)
        if skipped is not None:
            outcome, detail = skipped
            logger.info("Lifecycle: run %s counts no misses (%s: %s)", run.pk, outcome, detail)
            return run, _result(run, outcome, detail)

        active = Listing.objects.filter(
            source=run.spider, property_type=run.property_type, is_active=True
        )
        unseen = active.filter(last_seen_at__lt=_seen_since(run))
        # Links reach this step as found on the page (tracking parameters, a fragment, any
        # length); stored URLs are in the stored form. The raw link stays in the set for rows
        # saved before URLs were stored canonical.
        present = {form for url in present_urls if url for form in (url, stored_source_url(url))}
        if present:
            unseen = unseen.exclude(source_url__in=present)
        active_count = active.count()
        unseen_count = unseen.count()

        if unseen_count >= min_count and unseen_count > max_share * active_count:
            detail = (
                f"{unseen_count} of {active_count} active {run.property_type} ads unseen, more "
                f"than {max_share:.0%}: taken for a broken scan, nothing counted"
            )
            logger.warning("Lifecycle: run %s of %s: %s", run.pk, run.spider, detail)
            return run, _result(run, Outcome.MASS_MISS, detail, active_count, unseen_count)

        counted = unseen.filter(missed_scans__lt=_qualifying_runs_since_sighting(run)).update(
            missed_scans=F("missed_scans") + 1
        )
        deactivated = unseen.filter(missed_scans__gte=threshold).update(
            is_active=False,
            inactive_since=timezone.now(),
            inactive_reason=Listing.InactiveReason.NOT_SEEN,
        )

    detail = f"{counted} misses counted, {deactivated} ads switched off after {threshold} misses"
    logger.info(
        "Lifecycle: run %s of %s (%s): %d active, %d unseen; %s",
        run.pk,
        run.spider,
        run.property_type,
        active_count,
        unseen_count,
        detail,
    )
    return run, _result(
        run, Outcome.APPLIED, detail, active_count, unseen_count, counted, deactivated
    )


def _report_to_attention(run: ScrapeRun, result: dict, max_share: float) -> None:
    """Tell the needs-attention queue: a tripped guard opens (or refreshes) the source's
    mass_miss item, a normally applied scan may close it. Never raises: the queue is how the
    owner hears about the guard, never a reason to fail the step or the crawl close. In a
    savepoint, so a database error here cannot poison a caller's transaction either."""
    try:
        with transaction.atomic():
            if result["reason"] == Outcome.MASS_MISS:
                attention.open_for_mass_miss(run, result["active"], result["unseen"], max_share)
            elif result["applied"]:
                _clear_mass_miss_item(run)
    except Exception:
        logger.warning(
            "Lifecycle: run %s: the needs-attention queue was not updated", run.pk, exc_info=True
        )


def _clear_mass_miss_item(run: ScrapeRun) -> None:
    """Close the source's open mass_miss item by itself once no property type of the source
    can still be tripping the guard (the rule in the module docstring). Queues no scan."""
    item = (
        AttentionItem.objects.select_related("scrape_run")
        .filter(spider=run.spider, kind=AttentionItem.Kind.MASS_MISS)
        .filter(status=AttentionItem.Status.OPEN)
        .first()
    )
    if item is None:
        return
    waiting = [
        property_type
        for property_type in _types_to_clear(run, item)
        if not _passed_guard_since(run.spider, property_type, item.last_seen_at)
    ]
    if waiting:
        logger.info(
            "Lifecycle: run %s: attention item %s stays open until a scan of %s passes the guard",
            run.pk,
            item.pk,
            ", ".join(waiting),
        )
        return
    attention.clear(
        item,
        f"Užsidarė savaime: nuskaitymas #{run.pk} vėl rado skelbimus įprastai. "
        "Naujas nuskaitymas nepaleistas.",
    )
    logger.info("Lifecycle: run %s closed attention item %s by itself", run.pk, item.pk)


def _types_to_clear(run: ScrapeRun, item: AttentionItem) -> list[str]:
    """Property types that must each pass the guard after the item's last refresh: every
    type the source scans on schedule, the type of the scan that last tripped, and this run's."""
    types = {
        target.property_type
        for target in get_source(run.spider).active_targets(settings.SCAN_PROPERTY_TYPES)
    }
    types.add(run.property_type)
    tripped = item.scrape_run
    if tripped is not None and tripped.spider == run.spider:
        types.add(tripped.property_type)
    return sorted(t for t in types if t)


def _passed_guard_since(spider: str, property_type: str, since: datetime) -> bool:
    """Did a scan of this scope that reached the guard close after `since`? One that tripped
    would have refreshed the item past its own close, so such a scan passed it."""
    runs = ScrapeRun.objects.filter(
        spider=spider,
        property_type=property_type,
        status=ScrapeRun.Status.OK,
        walk_complete=True,
        items_saved__gte=1,
        finished_at__gt=since,
    ).order_by("-finished_at")
    return any(_skip_reason(candidate) is None for candidate in runs)


def _config() -> tuple[int, float, int]:
    """The three lifecycle settings, checked before anything is written."""
    threshold = settings.INACTIVE_AFTER_MISSED_SCANS
    max_share = settings.LIFECYCLE_MAX_MISSED_SHARE
    min_count = settings.LIFECYCLE_MASS_MISS_MIN_COUNT
    if not isinstance(threshold, int) or threshold < 1:
        raise ImproperlyConfigured(f"INACTIVE_AFTER_MISSED_SCANS must be >= 1, got {threshold!r}")
    if not 0 < max_share <= 1:
        raise ImproperlyConfigured(f"LIFECYCLE_MAX_MISSED_SHARE must be in (0, 1], got {max_share}")
    if not isinstance(min_count, int) or min_count < 0:
        raise ImproperlyConfigured(f"LIFECYCLE_MASS_MISS_MIN_COUNT must be >= 0, got {min_count!r}")
    return threshold, max_share, min_count


def _skip_reason(run: ScrapeRun) -> tuple[Outcome, str] | None:
    """Why this run must count no misses, or None when it may."""
    try:
        source = get_source(run.spider)
    except ValueError:
        return Outcome.UNKNOWN_SOURCE, f"{run.spider!r} is not in the source registry"
    if source.kind != Kind.LISTING:
        return Outcome.NOT_LISTING_SOURCE, f"{run.spider} is a {source.kind} source"
    if run.status != ScrapeRun.Status.OK:
        return Outcome.NOT_OK, f"status {run.status}"
    if run.walk_complete is not True:
        return Outcome.WALK_NOT_COMPLETE, f"walk_complete={run.walk_complete}"
    if not run.property_type:
        return Outcome.NO_PROPERTY_TYPE, "the run did not record a property type"
    if run.items_saved < 1:
        return Outcome.NOTHING_SAVED, "the run saved no item"
    return _args_mismatch(source, run)


def _args_mismatch(source: Source, run: ScrapeRun) -> tuple[Outcome, str] | None:
    """A run scanned with other args than the registry's covered something else."""
    try:
        target = source.target(run.property_type)
    except ValueError:
        return Outcome.NOT_A_TARGET, f"{run.spider} has no {run.property_type!r} target"
    if not isinstance(run.args, dict):
        return Outcome.ARGS_DIFFER, f"args are not a mapping: {run.args!r}"
    expected = source.crawl_args(target, {})
    differing = sorted(
        name
        for name, value in run.args.items()
        if name not in IGNORED_ARGS and expected.get(name) != str(value)
    )
    if differing:
        return Outcome.ARGS_DIFFER, f"{', '.join(differing)} differ from the registry"
    return None


def _seen_since(run: ScrapeRun) -> datetime:
    """Sightings at or after this time count as seen: when the previous run of the same scope
    ended (a sibling target's run may have sighted the ad since), else this run's start."""
    previous_end = (
        ScrapeRun.objects.filter(
            spider=run.spider,
            property_type=run.property_type,
            started_at__lt=run.started_at,
        )
        .exclude(pk=run.pk)
        .aggregate(end=Max(Coalesce("finished_at", "started_at")))["end"]
    )
    if previous_end is None:
        return run.started_at
    return min(previous_end, run.started_at)


def _qualifying_runs_since_sighting(run: ScrapeRun) -> Coalesce:
    """Per listing: runs of this scope that could count a miss and started after the listing
    was last seen, up to and including `run` (the idempotency bound in the module docstring)."""
    runs: QuerySet = (
        ScrapeRun.objects.filter(
            spider=run.spider,
            property_type=run.property_type,
            status=ScrapeRun.Status.OK,
            walk_complete=True,
            items_saved__gte=1,
            started_at__gt=OuterRef("last_seen_at"),
            started_at__lte=run.started_at,
        )
        .order_by()
        .values("spider")
        .annotate(n=Count("pk"))
        .values("n")
    )
    return Coalesce(Subquery(runs, output_field=IntegerField()), 0)


def _result(
    run: ScrapeRun,
    outcome: Outcome,
    detail: str,
    active: int = 0,
    unseen: int = 0,
    counted: int = 0,
    deactivated: int = 0,
) -> dict:
    return {
        "run_id": run.pk,
        "applied": outcome == Outcome.APPLIED,
        "reason": outcome.value,
        "detail": detail,
        "active": active,
        "unseen": unseen,
        "counted": counted,
        "deactivated": deactivated,
    }
