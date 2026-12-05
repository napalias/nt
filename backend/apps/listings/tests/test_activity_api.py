"""/api/live-browser/ and /api/activity/ (apps/listings/activity_api.py). Celery is faked:
the workers are offline unless a test says one answers (backend/conftest.py)."""

from datetime import datetime, time, timedelta

import pytest
from django.core.cache import cache
from django.test import Client
from django.utils import timezone
from model_bakery import baker

from apps.listings import live_browser
from apps.listings.live_browser import CelerySnapshot, QueuedTask
from apps.listings.models import AttentionItem, LiveBrowserSession, ScrapeRun
from apps.listings.sources import SOURCES

pytestmark = pytest.mark.django_db

S = LiveBrowserSession.Status
SKELBIU = "https://www.skelbiu.lt/paieska/namai-kretingoje/"
APP = "http://localhost:5173"


def _set_snapshot(monkeypatch, snapshot: CelerySnapshot) -> None:
    monkeypatch.setattr(live_browser, "_inspect_celery", lambda: snapshot)
    cache.delete(live_browser.SNAPSHOT_CACHE_KEY)


@pytest.fixture
def online(monkeypatch):
    _set_snapshot(monkeypatch, CelerySnapshot(available=True, queue_known=True))


@pytest.fixture
def client():
    return Client()


def _post(client, path, body=None, origin: str | None = APP):
    headers = {"HTTP_ORIGIN": origin} if origin else {}
    return client.post(
        f"/api/live-browser/{path}",
        data=body if body is not None else {},
        content_type="application/json",
        **headers,
    )


class TestLiveBrowser:
    def test_offline(self, client):
        body = client.get("/api/live-browser/").json()
        assert body["available"] is False and body["state"] == "offline"
        for key in (
            "source",
            "label",
            "url",
            "started_at",
            "ends_at",
            "session_id",
            "session_status",
            "purpose",
            "attention_item_id",
            "running_run_id",
        ):
            assert body[key] is None, key

    def test_open_then_close(
        self, client, online, no_live_browser_publish, django_capture_on_commit_callbacks
    ):
        with django_capture_on_commit_callbacks(execute=True):
            opened = _post(client, "open", {"source": "skelbiu", "minutes": 10})
        assert opened.status_code == 200, opened.content
        session = opened.json()
        assert session["source"] == "skelbiu" and session["label"] == "Skelbiu.lt"
        assert session["url"] == SKELBIU and session["minutes"] == 10
        assert session["status"] == "queued" and session["purpose"] == "manual"
        assert session["status_label"] == "Eilėje"
        no_live_browser_publish.assert_called_once_with(args=[session["id"]])

        status = client.get("/api/live-browser/").json()
        assert status["state"] == "queued" and status["session_id"] == session["id"]

        closed = _post(client, "close")
        assert closed.status_code == 200
        assert closed.json()["status"] == "closed"
        assert client.get("/api/live-browser/").json()["state"] == "idle"
        assert LiveBrowserSession.objects.count() == 1  # closed, never deleted

    def test_open_with_no_body_fields_is_refused(self, client, online):
        assert _post(client, "open", {}).status_code == 422

    def test_open_an_unknown_source(self, client, online):
        response = _post(client, "open", {"source": "nera-tokio"})
        assert response.status_code == 422
        assert "Nežinomas šaltinis" in response.json()["detail"]

    def test_open_a_page_off_the_site(self, client, online):
        response = _post(client, "open", {"source": "skelbiu", "url": "https://evil.example/"})
        assert response.status_code == 422
        assert not LiveBrowserSession.objects.exists()

    def test_open_twice_conflicts(self, client, online):
        assert _post(client, "open", {"source": "skelbiu"}).status_code == 200
        second = _post(client, "open", {"source": "domoplius"})
        assert second.status_code == 409
        assert "jau atidaryta" in second.json()["detail"]

    def test_open_while_offline(self, client):
        response = _post(client, "open", {"source": "skelbiu"})
        assert response.status_code == 503
        assert "pnpm restart" in response.json()["detail"]

    def test_another_sites_page_may_not_drive_it(self, client, online):
        response = _post(client, "open", {"source": "skelbiu"}, origin="https://evil.example")
        assert response.status_code == 403
        assert _post(client, "close", origin="https://evil.example").status_code == 403
        assert not LiveBrowserSession.objects.exists()

    def test_tools_without_an_origin_pass(self, client, online):
        assert _post(client, "open", {"source": "skelbiu"}, origin=None).status_code == 200

    def test_the_app_base_url_is_an_own_origin(self, client, online, settings):
        settings.APP_BASE_URL = "http://nt.local:5173/"
        response = _post(client, "open", {"source": "skelbiu"}, origin="http://nt.local:5173")
        assert response.status_code == 200

    def test_close_with_nothing_open(self, client):
        response = _post(client, "close")
        assert response.status_code == 409
        assert response.json()["detail"] == "Gyva naršyklė neatidaryta"

    def test_open_an_attention_items_page(self, client, online, settings):
        settings.BROWSER_SESSION_SOURCES = ["skelbiu"]
        item = baker.make(AttentionItem, spider="skelbiu", kind="login", url=SKELBIU + "?p=2")
        response = _post(client, "open", {"source": "skelbiu", "attention_item_id": item.pk})
        assert response.status_code == 200
        body = response.json()
        assert body["purpose"] == "block" and body["attention_item_id"] == item.pk
        assert body["url"] == SKELBIU  # shown without its query


class TestActivity:
    def test_shape_when_empty(self, client):
        body = client.get("/api/activity/").json()
        assert set(body) == {
            "live_browser",
            "running",
            "queued",
            "queue_known",
            "attention_open",
            "recent",
            "today",
            "sessions",
            "sources",
        }
        assert body["live_browser"]["state"] == "offline"
        assert body["running"] == body["queued"] == body["attention_open"] == []
        assert body["recent"] == body["sessions"] == []
        assert body["queue_known"] is False
        assert body["today"]["runs"] == 0 and body["today"]["new_ads"] == 0
        assert [s["spider"] for s in body["sources"]] == [s.spider for s in SOURCES]
        infostatyba = next(s for s in body["sources"] if s["spider"] == "infostatyba")
        assert infostatyba["in_browser"] is True
        assert infostatyba["start_url"].startswith("https://www.planuojustatyti.lt/")

    def test_running_queued_attention_recent_today_and_sessions(
        self, client, monkeypatch, settings
    ):
        settings.BROWSER_SESSION_SOURCES = ["skelbiu"]
        now = timezone.now()
        today_start = timezone.make_aware(datetime.combine(timezone.localdate(now), time.min))
        running = baker.make(
            ScrapeRun,
            spider="infostatyba",
            status=ScrapeRun.Status.RUNNING,
            started_at=max(today_start, now - timedelta(minutes=5)),
            pages_crawled=3,
            items_found=2,
        )
        ok = baker.make(
            ScrapeRun,
            spider="domoplius",
            status=ScrapeRun.Status.OK,
            property_type="house",
            started_at=max(today_start, now - timedelta(hours=1)),
            finished_at=now - timedelta(minutes=50),
            items_new=4,
            items_updated=1,
        )
        blocked = baker.make(
            ScrapeRun,
            spider="skelbiu",
            status=ScrapeRun.Status.BLOCKED,
            needs_human=True,
            started_at=max(today_start, now - timedelta(minutes=40)),
            finished_at=now - timedelta(minutes=39),
        )
        baker.make(  # yesterday: listed among recent runs, not in today's numbers
            ScrapeRun,
            spider="realu",
            status=ScrapeRun.Status.FAILED,
            started_at=today_start - timedelta(hours=2),
            finished_at=today_start - timedelta(hours=1),
            items_new=9,
        )
        item = baker.make(AttentionItem, spider="skelbiu", kind="captcha", url=SKELBIU + "?page=2")
        baker.make(AttentionItem, spider="capital", kind="mass_miss", url="https://evil.example/")
        baker.make(AttentionItem, spider="domoplius", kind="login", status="resolved")
        session = LiveBrowserSession.objects.create(
            source="skelbiu", url=SKELBIU, minutes=30, status=S.CLOSED, holds_screen=None
        )
        _set_snapshot(
            monkeypatch,
            CelerySnapshot(
                available=True,
                queue_known=True,
                queued=(
                    QueuedTask("scan", "tpdris", "browser"),
                    QueuedTask("live_browser", "", "browser", None, session.pk),
                    QueuedTask("scan", "domoplius", "scraping", now + timedelta(minutes=10)),
                ),
            ),
        )

        body = client.get("/api/activity/").json()

        assert body["live_browser"]["state"] == "scan"
        assert body["live_browser"]["running_run_id"] == running.pk
        [run] = body["running"]
        assert run["id"] == running.pk and run["label"] == "Infostatyba"
        assert run["in_browser"] is True and run["pages_crawled"] == 3

        assert body["queue_known"] is True
        assert [(q["task"], q["label"], q["queue"]) for q in body["queued"]] == [
            ("scan", "TPDRIS", "browser"),
            ("live_browser", "Skelbiu.lt", "browser"),
            ("scan", "Domoplius.lt", "scraping"),
        ]
        assert body["queued"][2]["eta"] is not None

        attention_rows = {row["spider"]: row for row in body["attention_open"]}
        assert set(attention_rows) == {"skelbiu", "capital"}  # open ones only
        assert attention_rows["skelbiu"]["id"] == item.pk
        assert attention_rows["skelbiu"]["browser_url"] == SKELBIU + "?page=2"
        assert attention_rows["skelbiu"]["solves_in_browser"] is True
        assert attention_rows["skelbiu"]["kind_label"] == "Captcha"
        # A page off the source's site is never opened: its start URL is.
        assert attention_rows["capital"]["browser_url"].startswith("https://www.capital.lt/")
        assert attention_rows["capital"]["solves_in_browser"] is False

        assert [r["id"] for r in body["recent"][:2]] == [blocked.pk, ok.pk]
        assert running.pk not in [r["id"] for r in body["recent"]]
        assert body["recent"][1]["items_new"] == 4
        assert body["recent"][1]["status_label"] == "Sėkminga"

        assert body["today"] == {
            "date": timezone.localdate(now).isoformat(),
            "runs": 3,
            "ok": 1,
            "failed": 1,
            "needs_human": 1,
            "new_ads": 4,
            "running": 1,
        }
        assert [s["id"] for s in body["sessions"]] == [session.pk]

    def test_leftover_running_rows_are_not_listed(self, client, settings):
        settings.ACTIVITY_RUNNING_MAX_HOURS = 6
        baker.make(
            ScrapeRun,
            spider="domoplius",
            status=ScrapeRun.Status.RUNNING,
            started_at=timezone.now() - timedelta(hours=7),
        )
        assert client.get("/api/activity/").json()["running"] == []

    def test_lists_are_capped(self, client, settings):
        settings.ACTIVITY_RECENT_RUNS = 2
        settings.ACTIVITY_SESSIONS = 1
        for minutes in (1, 2, 3):
            baker.make(
                ScrapeRun,
                spider="domoplius",
                status=ScrapeRun.Status.OK,
                started_at=timezone.now() - timedelta(minutes=minutes),
            )
            LiveBrowserSession.objects.create(
                source="skelbiu", url=SKELBIU, minutes=5, status=S.CLOSED, holds_screen=None
            )
        body = client.get("/api/activity/").json()
        assert len(body["recent"]) == 2 and len(body["sessions"]) == 1
