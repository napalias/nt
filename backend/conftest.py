import pytest
from django.contrib.gis.geos import Point


@pytest.fixture
def kretinga_point():
    return Point(21.2420, 55.8835, srid=4326)


@pytest.fixture
def vilnius_point():
    return Point(25.2797, 54.6872, srid=4326)


@pytest.fixture(autouse=True)
def no_live_jev(monkeypatch, settings):
    """Tests never reach TypeSafe: no key, no cached client, Jev off unless a test opts in.

    The containers carry a real TYPESAFE_API_KEY, so without this a test that forgets to pass
    a fake client would make a paid network call.
    """
    from apps.classifier import judge

    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    monkeypatch.setattr(judge, "_default_client", None)
    settings.JEV_MODE = "off"


@pytest.fixture(autouse=True)
def no_live_anthropic(settings):
    """Tests never reach Anthropic: the containers' .env carries a real ANTHROPIC_API_KEY, and
    the evaluation, description cleanup, dedup judge and planning extraction all read it from
    settings. Only scripts/wt.sh blanked it before. A test of that path sets a fake key itself
    and mocks the client."""
    settings.ANTHROPIC_API_KEY = ""


@pytest.fixture(autouse=True)
def houses_only_scans(settings):
    """Scan tests start from one target per source (houses), whatever the code default or the
    containers' env says, so a test counts one crawl per source. A test of plot scans sets
    SCAN_PROPERTY_TYPES itself; the default is pinned by test_sources."""
    settings.SCAN_PROPERTY_TYPES = ["house"]


@pytest.fixture(autouse=True)
def signature_rollout_window_closed(settings):
    """The change log's tests describe the rule outside the signature rollout window (a seller
    who deletes a line is logged), whatever today's date. A test of the window opens it with
    SIGNATURE_ROLLOUT_QUIET_UNTIL (and SIGNATURE_RETIRED_LINES_QUIET_UNTIL, the return of whole
    lines) itself (apps/listings/tests/test_store_signature.py)."""
    settings.SIGNATURE_ROLLOUT_QUIET_UNTIL = ""
    settings.SIGNATURE_RETIRED_LINES_QUIET_UNTIL = ""


@pytest.fixture(autouse=True)
def notify_recipient(settings):
    """Digest emails need a recipient. Tests use a placeholder, never a real address."""
    settings.NOTIFY_EMAIL = "digest@example.test"


@pytest.fixture(autouse=True)
def no_live_telegram(settings):
    """Tests never message the owner: the containers' .env may carry a real bot token, and the
    digest, the scan-problem notifier and the needs-attention queue all send through Telegram
    when one is set. A test of the Telegram path sets fake values and mocks the request."""
    settings.TELEGRAM_BOT_TOKEN = ""
    settings.TELEGRAM_CHAT_ID = ""


@pytest.fixture(autouse=True)
def no_live_celery(monkeypatch):
    """Tests never ask the real Celery workers: the live browser and the activity page see
    no worker (offline) unless a test sets a snapshot itself. The cached answer is cleared, so
    one test's snapshot never leaks into the next."""
    from django.core.cache import cache

    from apps.listings import live_browser

    monkeypatch.setattr(live_browser, "_inspect_celery", lambda: live_browser.OFFLINE)
    cache.delete(live_browser.SNAPSHOT_CACHE_KEY)
    yield
    cache.delete(live_browser.SNAPSHOT_CACHE_KEY)


@pytest.fixture(autouse=True)
def no_live_browser_publish(monkeypatch):
    """Opening a live browser session publishes a Celery task after the commit; no test may
    reach the real broker with it. Tests that check the publish read this mock."""
    from unittest.mock import MagicMock

    from apps.listings.tasks import open_live_browser

    publish = MagicMock(name="open_live_browser.apply_async")
    monkeypatch.setattr(open_live_browser, "apply_async", publish)
    return publish


@pytest.fixture(autouse=True)
def no_live_brave(settings):
    """Tests never call Brave Search: the containers' .env may carry a real key. A test of site
    discovery sets a fake key and mocks the HTTP session."""
    settings.BRAVE_SEARCH_API_KEY = ""


# ---------------------------------------------------------------------------------------------
# No silent skips. A test that skips never fails, so a skip nobody sees is a check that is gone
# (scripts/wt.sh used to skip four checks in every normal run because a file or package was not
# in the container). Every skip must be on this list, each with its reason; any other skip fails
# the run at the end, with its reason printed. Fix the cause (mount the file in scripts/wt.sh,
# move the test to the suite that has the package) rather than adding to the list: an entry is
# for a skip that is right by design, a condition the owner sets on purpose.
# ---------------------------------------------------------------------------------------------
ALLOWED_SKIPS = {
    "apps/classifier/tests/test_llm.py::TestSettings::test_defaults": (
        "the owner overrides CLAUDE_EVAL_MODEL or CLAUDE_FAST_MODEL in the environment on "
        "purpose, so the defaults are not what runs"
    ),
}

_unlisted_skips: list[tuple[str, str]] = []


def _skip_reason(report) -> str:
    longrepr = report.longrepr
    if isinstance(longrepr, tuple) and len(longrepr) == 3:
        return str(longrepr[2]).removeprefix("Skipped: ")  # (file, line, "Skipped: reason")
    return str(longrepr)


def _note_skip(report) -> None:
    # An expected failure (xfail) is reported as skipped too, but it is not a skip.
    if report.skipped and not hasattr(report, "wasxfail") and report.nodeid not in ALLOWED_SKIPS:
        _unlisted_skips.append((report.nodeid, _skip_reason(report)))


def pytest_runtest_logreport(report):
    _note_skip(report)


def pytest_collectreport(report):
    """A module that skips itself at import (pytest.importorskip at the top) lands here."""
    _note_skip(report)


def pytest_sessionfinish(session, exitstatus):
    if _unlisted_skips and exitstatus == 0:
        session.exitstatus = pytest.ExitCode.TESTS_FAILED


def pytest_terminal_summary(terminalreporter):
    if not _unlisted_skips:
        return
    terminalreporter.section("unlisted skips (the run fails)", red=True, bold=True)
    for nodeid, reason in _unlisted_skips:
        terminalreporter.write_line(f"{nodeid}: {reason}", red=True)
    terminalreporter.write_line(
        "A skipped test never fails. Fix why it cannot run here, or, if the skip is right by "
        "design, list it with its reason in ALLOWED_SKIPS (backend/conftest.py).",
        red=True,
    )
