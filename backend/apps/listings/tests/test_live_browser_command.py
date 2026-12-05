"""manage.py live_browser: what `pnpm session` and `pnpm scrape` call (scripts/stack.sh)."""

from io import StringIO
from unittest.mock import MagicMock, patch

import pytest
from django.core.cache import cache
from django.core.management import CommandError, call_command

from apps.listings import live_browser
from apps.listings.live_browser import CelerySnapshot
from apps.listings.models import LiveBrowserSession
from apps.listings.tasks import run_spider

pytestmark = pytest.mark.django_db


def _run(*args: str) -> str:
    out = StringIO()
    call_command("live_browser", *args, stdout=out)
    return out.getvalue()


@pytest.fixture
def online(monkeypatch):
    monkeypatch.setattr(
        live_browser, "_inspect_celery", lambda: CelerySnapshot(available=True, queue_known=True)
    )
    cache.delete(live_browser.SNAPSHOT_CACHE_KEY)


def test_open_prints_the_activity_page(online, settings):
    settings.APP_BASE_URL = "http://localhost:5173"
    out = _run("open", "skelbiu", "https://www.skelbiu.lt/x?q=1", "--minutes", "5")
    session = LiveBrowserSession.objects.get()
    assert session.url == "https://www.skelbiu.lt/x?q=1" and session.minutes == 5
    assert "https://www.skelbiu.lt/x atidaroma gyvoje naršyklėje (5 min.)" in out
    assert "http://localhost:5173/activity" in out


def test_open_refuses_like_the_page(online):
    with pytest.raises(CommandError, match="šaltinio svetainės"):
        _run("open", "skelbiu", "https://evil.example/")
    with pytest.raises(CommandError, match="Nežinomas šaltinis"):
        _run("open", "nera-tokio")


def test_open_while_offline():
    with pytest.raises(CommandError, match="pnpm restart"):
        _run("open", "skelbiu")


@pytest.mark.parametrize(("source", "queue"), [("infostatyba", "browser"), ("alio", "scraping")])
def test_queue(source, queue):
    assert _run("queue", source).strip() == queue


def test_scan_queues_a_manual_run():
    with patch.object(run_spider, "apply_async", return_value=MagicMock(id="t-1")) as apply_async:
        out = _run("scan", "tpdris", "--max-pages", "2")
    args, kwargs = apply_async.call_args.args
    assert args == ("tpdris",) and kwargs == {"max_pages": 2}
    assert "„browser“" in out and "t-1" in out


def test_scan_of_an_unknown_source():
    with pytest.raises(CommandError):
        _run("scan", "nera-tokio")
