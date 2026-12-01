"""Per-source health (apps/listings/health.py), the retry policy and GET /api/scrapes/health."""

from datetime import timedelta
from itertools import count

import pytest
from django.test import Client
from django.utils import timezone
from model_bakery import baker

from apps.listings import health
from apps.listings.models import AttentionItem, ScrapeRun, SourceState
from apps.listings.sources import SOURCES

pytestmark = pytest.mark.django_db

Health = SourceState.Health
_minutes = count(1)
PHONE = "+370 600 00001"  # fake


def _run(status: str, spider: str = "domoplius", **fields: object) -> ScrapeRun:
    """A finished run, each one later than the last."""
    started = timezone.now() - timedelta(days=1) + timedelta(minutes=next(_minutes))
    finished = None if status == ScrapeRun.Status.RUNNING else started + timedelta(seconds=30)
    defaults = {"spider": spider, "status": status, "started_at": started, "finished_at": finished}
    return baker.make(ScrapeRun, **{**defaults, **fields})


def _health_after(*statuses: str, spider: str = "domoplius") -> SourceState:
    for status in statuses:
        _run(status, spider=spider)
    return health.refresh_state(spider)


OK, PARTIAL, EMPTY, FAILED, BLOCKED = "ok", "partial", "empty", "failed", "blocked"


class TestTransitions:
    def test_never_ran_is_unknown(self) -> None:
        assert health.refresh_state("domoplius").health == Health.UNKNOWN

    def test_ok_is_healthy(self) -> None:
        state = _health_after(OK)
        assert (state.health, state.consecutive_failures) == (Health.HEALTHY, 0)

    def test_partial_is_degraded(self) -> None:
        state = _health_after(OK, PARTIAL)
        assert (state.health, state.consecutive_failures) == (Health.DEGRADED, 0)

    def test_one_failure_is_degraded(self) -> None:
        state = _health_after(OK, FAILED)
        assert (state.health, state.consecutive_failures) == (Health.DEGRADED, 1)

    def test_failures_at_the_threshold_are_failing(self, settings) -> None:
        settings.SCAN_FAILING_AFTER = 3
        assert _health_after(OK, FAILED, FAILED).health == Health.DEGRADED
        state = _health_after(FAILED)
        assert (state.health, state.consecutive_failures) == (Health.FAILING, 3)

    def test_one_empty_run_is_degraded(self) -> None:
        assert _health_after(OK, EMPTY).health == Health.DEGRADED

    def test_empty_twice_is_failing(self) -> None:
        state = _health_after(OK, EMPTY, EMPTY)
        assert (state.health, state.consecutive_failures) == (Health.FAILING, 2)

    def test_blocked_is_blocked(self) -> None:
        state = _health_after(OK, BLOCKED)
        assert (state.health, state.consecutive_failures) == (Health.BLOCKED, 1)

    def test_needing_a_person_is_blocked_whatever_the_status(self) -> None:
        _run(OK)
        _run(PARTIAL, needs_human=True, block_kind="captcha")
        state = health.refresh_state("domoplius")
        assert (state.health, state.consecutive_failures) == (Health.BLOCKED, 1)

    def test_ok_right_after_failures_is_degraded_then_healthy(self) -> None:
        state = _health_after(FAILED, FAILED, OK)
        assert (state.health, state.consecutive_failures) == (Health.DEGRADED, 0)
        assert _health_after(OK).health == Health.HEALTHY

    def test_ok_after_partial_is_healthy(self) -> None:
        assert _health_after(PARTIAL, OK).health == Health.HEALTHY

    def test_partial_ends_a_failure_streak(self) -> None:
        state = _health_after(FAILED, FAILED, PARTIAL, FAILED)
        assert state.consecutive_failures == 1

    def test_disabled_source_is_paused(self) -> None:
        assert health.refresh_state("aruodas").health == Health.PAUSED  # never ran
        assert _health_after(OK, spider="aruodas").health == Health.PAUSED
        assert _health_after(BLOCKED, spider="aruodas").health == Health.PAUSED

    def test_a_running_row_says_nothing_yet(self) -> None:
        _run(OK)
        _run(ScrapeRun.Status.RUNNING)
        assert health.refresh_state("domoplius").health == Health.HEALTHY


class TestFields:
    def test_timestamps(self) -> None:
        ok = _run(OK)
        failed = _run(FAILED)
        state = health.refresh_state("domoplius")
        assert state.last_run_at == failed.finished_at
        assert state.last_ok_at == ok.finished_at

    def test_last_error_is_short_and_scrubbed(self) -> None:
        log = f"INFO: start\nERROR: Spider error processing page, call {PHONE}\nINFO: closed"
        _run(FAILED, finish_reason="exit 1", errors=1, log_tail=log + "x" * 500)
        error = health.refresh_state("domoplius").last_error
        assert error.startswith("Nepavyko, exit 1 (išsaugota 0, atmesta 0, klaidų 1)")
        assert "Spider error processing page" in error
        assert PHONE not in error
        assert len(error) <= 200

    def test_last_error_of_a_failed_run_is_lithuanian_and_fits(self) -> None:
        log = "INFO: start\nERROR: Spider error processing page\nINFO: closed\n" + "x" * 500
        _run(FAILED, finish_reason="exit 1", errors=2, items_saved=5, items_dropped=1, log_tail=log)
        error = health.refresh_state("domoplius").last_error
        assert error.startswith("Nepavyko, exit 1 (išsaugota 5, atmesta 1, klaidų 2)")
        for english in ("failed", "saved", "dropped", "errors", "needs a person"):
            assert english not in error.split("|")[0]
        assert len(error) <= health.LAST_ERROR_CHARS == 200

    def test_longest_last_error_still_fits_with_every_part_in_it(self) -> None:
        big = 2_147_483_647  # a PositiveIntegerField at its maximum (PostgreSQL integer)
        run = _run(
            BLOCKED,
            finish_reason="r" * 64,
            block_kind="login",
            needs_human=True,
            items_saved=big,
            items_dropped=big,
            errors=big,
            log_tail="ERROR: " + "e" * 400,
        )
        error = health.short_error(run)
        head = error.split(" | ")[0]
        assert head == (
            f"Užblokuota, {'r' * 64}, Reikia prisijungti, reikia žmogaus "
            f"(išsaugota {big}, atmesta {big}, klaidų {big})"
        )
        assert len(error) == 200  # only the log line is cut

    def test_last_error_names_the_block(self) -> None:
        _run(BLOCKED, block_kind="forbidden")
        error = health.refresh_state("domoplius").last_error
        assert error.startswith("Užblokuota, Draudžiama (403)")

    def test_ok_run_clears_the_last_error(self) -> None:
        _health_after(FAILED)
        assert _health_after(OK).last_error == ""

    def test_refresh_is_idempotent(self) -> None:
        _run(FAILED)
        first = health.record_run(ScrapeRun.objects.get())
        second = health.record_run(ScrapeRun.objects.get())
        assert (first.health, first.consecutive_failures) == (
            second.health,
            second.consecutive_failures,
        )
        assert SourceState.objects.filter(spider="domoplius").count() == 1

    def test_backoff_is_left_alone_by_a_refresh(self) -> None:
        until = timezone.now() + timedelta(minutes=10)
        health.set_backoff("domoplius", until)
        _run(FAILED)
        assert health.refresh_state("domoplius").backoff_until == until


class TestLazyCatchUp:
    def test_hand_started_runs_are_caught_up_on_read(self) -> None:
        _health_after(OK)
        # `scrapy crawl` by hand: the recorder writes the row, nobody calls record_run.
        _run(FAILED, trigger="manual")
        _run(FAILED, trigger="manual")
        state = health.sync_states()["domoplius"]
        assert (state.health, state.consecutive_failures) == (Health.DEGRADED, 2)

    def test_up_to_date_states_are_not_rewritten(self) -> None:
        _health_after(OK)
        before = SourceState.objects.get(spider="domoplius").updated_at
        health.sync_states()
        assert SourceState.objects.get(spider="domoplius").updated_at == before

    def test_every_registry_source_gets_a_state(self) -> None:
        states = health.sync_states()
        assert set(states) == {s.spider for s in SOURCES}
        assert states["aruodas"].health == Health.PAUSED
        assert states["domoplius"].health == Health.UNKNOWN


@pytest.fixture
def two_targets(settings):
    """domoplius scans houses and plots; the plot crawl always runs after the house crawl."""
    settings.SCAN_PROPERTY_TYPES = ["house", "plot"]


def _house(status: str, **fields: object) -> ScrapeRun:
    return _run(status, property_type="house", **fields)


def _plot(status: str, **fields: object) -> ScrapeRun:
    return _run(status, property_type="plot", **fields)


class TestPerTarget:
    def test_a_healthy_plot_run_does_not_hide_a_blocked_house_target(self, two_targets) -> None:
        _house(OK)
        _plot(OK)
        _house(BLOCKED, block_kind="forbidden")
        _plot(OK)  # newest run of the source
        state = health.refresh_state("domoplius")
        assert (state.health, state.consecutive_failures) == (Health.BLOCKED, 1)
        assert state.last_error.startswith("Namas: Užblokuota, Draudžiama (403)")

    def test_a_healthy_plot_run_does_not_hide_an_empty_house_target(self, two_targets) -> None:
        _house(OK)
        _plot(OK)
        _house(EMPTY)
        _plot(OK)
        state = health.refresh_state("domoplius")
        assert state.health == Health.DEGRADED
        assert state.last_error.startswith("Namas: Nieko nerasta")

    def test_a_house_target_empty_twice_is_failing(self, two_targets) -> None:
        for _ in range(2):
            _house(EMPTY)
            _plot(OK)
        state = health.refresh_state("domoplius")
        assert (state.health, state.consecutive_failures) == (Health.FAILING, 2)
        assert state.last_error.startswith("Namas: ")

    def test_the_plot_target_is_named_when_it_is_the_problem(self, two_targets) -> None:
        _house(OK)
        _plot(FAILED, finish_reason="exit 1")
        _house(OK)  # newest run of the source
        state = health.refresh_state("domoplius")
        assert state.health == Health.DEGRADED
        assert state.last_error.startswith("Sklypas: Nepavyko, exit 1")

    def test_every_target_fine_is_healthy(self, two_targets) -> None:
        _house(OK)
        plot = _plot(OK)
        state = health.refresh_state("domoplius")
        assert (state.health, state.last_error) == (Health.HEALTHY, "")
        assert state.last_run_at == plot.finished_at  # the source's newest finished run

    def test_a_target_that_never_ran_does_not_make_a_working_source_unknown(
        self, two_targets
    ) -> None:
        _house(OK)
        assert health.refresh_state("domoplius").health == Health.HEALTHY

    def test_last_ok_is_the_problem_target_s(self, two_targets) -> None:
        house_ok = _house(OK)
        _plot(OK)
        _house(FAILED)
        _plot(OK)
        assert health.refresh_state("domoplius").last_ok_at == house_ok.finished_at

    def test_a_target_switched_off_no_longer_counts(self) -> None:
        # conftest scans houses only: an old plot crawl says nothing about today's scans.
        _house(OK)
        _plot(BLOCKED, block_kind="forbidden")
        state = health.refresh_state("domoplius")
        assert (state.health, state.last_error) == (Health.HEALTHY, "")

    def test_one_target_names_no_target(self) -> None:
        _house(BLOCKED, block_kind="forbidden")
        assert health.refresh_state("domoplius").last_error.startswith("Užblokuota")

    def test_hand_started_runs_without_a_target_count_for_every_target(self, two_targets) -> None:
        _house(OK)
        _plot(OK)
        _run(FAILED)  # property_type ""
        state = health.refresh_state("domoplius")
        assert (state.health, state.consecutive_failures) == (Health.DEGRADED, 1)
        assert state.last_error.startswith("Nepavyko")

    def test_up_to_date_states_are_not_rewritten_with_two_targets(self, two_targets) -> None:
        _house(BLOCKED, block_kind="forbidden")
        _plot(OK)
        health.sync_states()
        before = SourceState.objects.get(spider="domoplius").updated_at
        health.sync_states()
        assert SourceState.objects.get(spider="domoplius").updated_at == before

    def test_the_api_names_the_target(self, two_targets) -> None:
        _house(BLOCKED, block_kind="forbidden")
        _plot(OK)
        rows = {r["spider"]: r for r in Client().get("/api/scrapes/health").json()}
        assert rows["domoplius"]["health"] == "blocked"
        assert rows["domoplius"]["last_error"].startswith("Namas: ")


class TestRetryPolicy:
    @pytest.mark.parametrize(("attempt", "minutes"), [(1, 10), (2, 30), (3, 90)])
    def test_backoff_grows(self, attempt: int, minutes: int) -> None:
        run = _run(FAILED, attempt=attempt)
        assert health.retry_delay(run) == timedelta(minutes=minutes)

    def test_no_retry_after_the_last_attempt(self, settings) -> None:
        settings.SCAN_RETRY_MAX_RETRIES = 3
        assert health.retry_delay(_run(FAILED, attempt=4)) is None

    def test_settings_drive_the_numbers(self, settings) -> None:
        settings.SCAN_RETRY_BASE_MINUTES = 5
        settings.SCAN_RETRY_FACTOR = 2
        assert health.retry_delay(_run(FAILED, attempt=3)) == timedelta(minutes=20)

    @pytest.mark.parametrize(
        ("status", "fields", "retried"),
        [
            (FAILED, {}, True),
            (EMPTY, {"errors": 1}, True),
            (EMPTY, {"errors": 0}, False),
            (BLOCKED, {"block_kind": "forbidden"}, False),
            (FAILED, {"needs_human": True}, False),
            (FAILED, {"block_kind": "rate_limited"}, False),
            (PARTIAL, {"errors": 5}, False),
            (OK, {}, False),
        ],
    )
    def test_what_is_retried(self, status: str, fields: dict, retried: bool) -> None:
        assert (health.retry_delay(_run(status, **fields)) is not None) is retried

    def test_paused_or_unknown_sources_are_not_retried(self) -> None:
        assert health.retry_delay(_run(FAILED, spider="aruodas")) is None
        assert health.retry_delay(_run(FAILED, spider="gone-spider")) is None


class TestBackoff:
    def test_clear_lifts_a_due_backoff_only(self) -> None:
        health.set_backoff("domoplius", timezone.now())
        health.set_backoff("realu", timezone.now() + timedelta(hours=1))
        health.clear_backoff("domoplius")
        health.clear_backoff("realu")
        assert SourceState.objects.get(spider="domoplius").backoff_until is None
        assert SourceState.objects.get(spider="realu").backoff_until is not None


class TestHealthAPI:
    def _rows(self) -> dict[str, dict]:
        response = Client().get("/api/scrapes/health")
        assert response.status_code == 200
        return {row["spider"]: row for row in response.json()}

    def test_one_row_per_registry_source_with_registry_fields(self) -> None:
        rows = self._rows()
        assert list(rows) == [s.spider for s in SOURCES]
        aruodas = rows["aruodas"]
        assert aruodas["label"] == "Aruodas.lt"
        assert aruodas["state"] == "paused"
        assert aruodas["enabled"] is False
        assert aruodas["health"] == "paused"
        assert aruodas["health_label"] == "Sustabdyta"

    def test_shape(self) -> None:
        row = self._rows()["domoplius"]
        assert set(row) == {
            "spider",
            "label",
            "state",
            "enabled",
            "health",
            "health_label",
            "last_run_at",
            "last_ok_at",
            "consecutive_failures",
            "backoff_until",
            "next_retry_at",
            "last_error",
            "session_status",
            "open_attention",
            "capped",
            "schedule",
            "next_scan_at",
            "running_since",
            "manual_queued_at",
            "can_run",
        }
        assert row["capped"] == []
        assert row["health"] == "unknown"
        assert row["session_status"] == "none"
        assert row["open_attention"] == 0

    def test_failing_source_with_a_queued_retry(self) -> None:
        _run(FAILED, finish_reason="timeout")
        health.refresh_state("domoplius")
        until = timezone.now() + timedelta(minutes=10)
        health.set_backoff("domoplius", until)
        row = self._rows()["domoplius"]
        assert row["health"] == "degraded"
        assert row["consecutive_failures"] == 1
        assert row["last_error"].startswith("Nepavyko, timeout")
        assert row["backoff_until"] is not None
        assert row["next_retry_at"] == row["backoff_until"]

    def test_backoff_for_a_catch_up_is_not_a_retry(self) -> None:
        _run(OK)
        health.set_backoff("domoplius", timezone.now() + timedelta(minutes=10))
        row = self._rows()["domoplius"]
        assert row["backoff_until"] is not None
        assert row["next_retry_at"] is None

    def test_reading_catches_up_hand_started_runs(self) -> None:
        _run(OK)
        assert self._rows()["domoplius"]["health"] == "healthy"

    def test_open_attention_items_are_counted(self) -> None:
        baker.make(AttentionItem, spider="alio", kind="captcha", status="open")
        baker.make(AttentionItem, spider="alio", kind="login", status="open")
        baker.make(AttentionItem, spider="alio", kind="forbidden", status="resolved")
        assert self._rows()["alio"]["open_attention"] == 2

    def test_summary_keeps_its_fields_and_adds_health(self) -> None:
        _run(FAILED)
        rows = {r["spider"]: r for r in Client().get("/api/scrapes/summary").json()}
        row = rows["domoplius"]
        for key in ("label", "state", "last_run", "last_ok_at", "runs_7d", "listings_total"):
            assert key in row
        assert row["health"] == "degraded"
