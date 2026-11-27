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
