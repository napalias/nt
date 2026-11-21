"""The needs-attention queue (item 19): open/refresh, notify once, resolve and dismiss, the
resume task, and /api/attention/. Celery is mocked; mail goes to Django's locmem backend."""

from datetime import timedelta
from unittest.mock import patch

import pytest
from django.core import mail
from django.test import Client
from django.utils import timezone
from model_bakery import baker

from apps.listings import attention
from apps.listings.models import AttentionItem, ScrapeRun, SourceState
from apps.listings.tasks import resume_after_attention

pytestmark = pytest.mark.django_db

URL = "https://www.aruodas.lt/namai/kretingoje/"
OPEN = AttentionItem.Status.OPEN


@pytest.fixture
def session_on(settings):
    settings.BROWSER_SESSION_SOURCES = ["aruodas"]
    settings.BROWSER_SESSION_VIEW_URL = "http://localhost:6080/vnc.html"


def _open(spider="aruodas", kind="captcha", url=URL, run=None, message="m"):
    return attention.open_item(spider, kind, url, run, message)


class TestOpenItem:
    def test_creates_one_item_and_refreshes_it_after(self):
        item, created = _open(message="first")
        assert created
        first_seen = item.last_seen_at
        again, created_again = _open(url=URL + "2/", message="second")
        assert not created_again
        assert again.pk == item.pk
        assert AttentionItem.objects.count() == 1
        again.refresh_from_db()
        assert again.url == URL + "2/"
        assert again.message == "second"
        assert again.last_seen_at >= first_seen

    def test_other_kind_or_source_gets_its_own_item(self):
        _open()
        _open(kind="login")
        _open(spider="skelbiu")
        assert AttentionItem.objects.count() == 3

    def test_closed_item_does_not_absorb_a_new_block(self):
        item, _ = _open()
        attention.dismiss(item)
        new, created = _open()
        assert created and new.pk != item.pk
        assert AttentionItem.objects.count() == 2  # the old one is kept, never deleted

    def test_links_the_run(self):
        run = baker.make(ScrapeRun, spider="aruodas", started_at=timezone.now())
        item, _ = _open(run=run)
        assert item.scrape_run == run

    def test_long_url_is_clipped(self):
        item, _ = _open(url="https://x.lt/" + "a" * 2000)
        item.refresh_from_db()
        assert len(item.url) == attention.URL_MAX_LENGTH

    def test_unknown_kind_is_refused(self):
        with pytest.raises(ValueError):
            _open(kind="solver")


class TestNotify:
    def test_owner_is_told_once_per_item(self, session_on):
        _open()
        _open()
        _open()
        assert len(mail.outbox) == 1
        message = mail.outbox[0]
        assert message.to == ["digest@example.test"]
        assert "Aruodas.lt" in message.subject
        assert "pnpm session aruodas" in message.body
        assert "http://localhost:6080/vnc.html" in message.body
        assert AttentionItem.objects.get().notified_at is not None

    def test_no_recipient_claims_nothing(self, settings):
        settings.NOTIFY_EMAIL = ""
        item, _ = _open()
        assert mail.outbox == []
        item.refresh_from_db()
        assert item.notified_at is None
        settings.NOTIFY_EMAIL = "digest@example.test"
        _open()
        assert len(mail.outbox) == 1

    def test_failed_send_is_tried_again_on_the_next_refresh(self):
        with patch("apps.listings.attention.send_mail", side_effect=OSError("smtp down")):
            item, _ = _open()
        item.refresh_from_db()
        assert item.notified_at is None
        _open()
        assert len(mail.outbox) == 1

    def test_mail_for_a_source_without_session_says_so(self):
        _open(spider="skelbiu", url="https://www.skelbiu.lt/x")
        assert "nenaudoja naršyklės sesijos" in mail.outbox[0].body
        assert "pnpm session" not in mail.outbox[0].body


class TestOpenForBlock:
    def test_finds_the_run_by_id(self):
        run = baker.make(ScrapeRun, spider="aruodas", started_at=timezone.now())
        item = attention.open_for_block("aruodas", "captcha", URL, run.pk)
        assert item.scrape_run == run
        assert URL in item.message

    def test_hand_started_crawl_uses_the_newest_running_run(self):
        now = timezone.now()
        baker.make(ScrapeRun, spider="aruodas", status="running", started_at=now - timedelta(1))
        newest = baker.make(ScrapeRun, spider="aruodas", status="running", started_at=now)
        baker.make(ScrapeRun, spider="aruodas", status="ok", started_at=now + timedelta(1))
        item = attention.open_for_block("aruodas", "login", URL, None)
        assert item.scrape_run == newest

    def test_session_source_is_marked_as_needing_a_human(self, session_on):
        attention.open_for_block("aruodas", "captcha", URL, None)
        state = SourceState.objects.get(spider="aruodas")
        assert state.session_status == SourceState.Session.NEEDS_HUMAN
        assert state.session_checked_at is not None

    def test_other_sources_get_no_session_status(self):
        attention.open_for_block("skelbiu", "challenge", URL, None)
        assert not SourceState.objects.filter(spider="skelbiu").exists()


class TestRecordSessionStatus:
    def test_updates_only_the_session_fields(self):
        baker.make(SourceState, spider="aruodas", health=SourceState.Health.BLOCKED)
        attention.record_session_status("aruodas", "ok")
        state = SourceState.objects.get(spider="aruodas")
        assert state.session_status == "ok"
        assert state.health == SourceState.Health.BLOCKED

    def test_unknown_status_is_refused(self):
        with pytest.raises(ValueError):
            attention.record_session_status("aruodas", "great")


class TestResolveDismissResume:
    def test_resolve_closes_and_queues_the_resume(self, django_capture_on_commit_callbacks):
        item, _ = _open()
        with (
            patch("apps.listings.tasks.resume_after_attention.delay") as delay,
            django_capture_on_commit_callbacks(execute=True),
        ):
            closed = attention.resolve(item, "išspręsta")
        delay.assert_called_once_with(item.pk)
        assert closed.status == AttentionItem.Status.RESOLVED
        assert closed.resolved_at is not None
        assert closed.resume_requested_at is not None
        assert closed.resolution_note == "išspręsta"

    def test_dismiss_closes_and_queues_nothing(self, django_capture_on_commit_callbacks):
        item, _ = _open()
        with (
            patch("apps.listings.tasks.resume_after_attention.delay") as delay,
            django_capture_on_commit_callbacks(execute=True),
        ):
            closed = attention.dismiss(item)
        delay.assert_not_called()
        assert closed.status == AttentionItem.Status.DISMISSED
        assert closed.resume_requested_at is None

    def test_only_an_open_item_can_be_closed(self):
        item, _ = _open()
        attention.dismiss(item)
        with pytest.raises(attention.InvalidTransition):
            attention.resolve(item)

    def test_resume_task_runs_the_source_again(self):
        item, _ = _open()
        with patch("apps.listings.tasks.resume_after_attention.delay"):
            attention.resolve(item)
        with patch("apps.listings.tasks.run_spider.delay") as run:
            result = resume_after_attention(item.pk)
        run.assert_called_once_with("aruodas", trigger=ScrapeRun.Trigger.MANUAL)
        assert result == {"queued": True, "spider": "aruodas"}

    def test_resume_refuses_items_that_were_not_resolved(self):
        item, _ = _open()
        with patch("apps.listings.tasks.run_spider.delay") as run:
            assert resume_after_attention(item.pk)["queued"] is False
            attention.dismiss(item)
            assert resume_after_attention(item.pk)["queued"] is False
            assert resume_after_attention(999_999)["queued"] is False
        run.assert_not_called()

    def test_resume_refuses_a_source_without_a_spider(self):
        item, _ = _open(spider="rasknt")
        with patch("apps.listings.tasks.resume_after_attention.delay"):
            attention.resolve(item)
        with patch("apps.listings.tasks.run_spider.delay") as run:
            assert resume_after_attention(item.pk)["queued"] is False
        run.assert_not_called()


class TestApi:
    def setup_method(self):
        self.client = Client()

    def test_list_open_items_first(self, session_on):
        old, _ = _open(kind="login")
        attention.dismiss(old)
        item, _ = _open()
        body = self.client.get("/api/attention/").json()
        assert [row["id"] for row in body] == [item.pk, old.pk]
        row = body[0]
        assert row["source_label"] == "Aruodas.lt"
        assert row["kind"] == "captcha" and row["kind_label"] == "Captcha"
        assert row["status"] == "open" and row["status_label"] == "Laukia"
        assert row["url"] == URL
        assert row["session_source"] is True
        assert row["session_command"] == "pnpm session aruodas"
        assert row["session_url"] == "http://localhost:6080/vnc.html"
        assert "pnpm session aruodas" in row["what_to_do"]
        for key in ("created_at", "last_seen_at", "notified_at", "resolved_at"):
            assert key in row

    def test_status_filter(self):
        old, _ = _open(kind="login")
        attention.dismiss(old)
        _open()
        assert len(self.client.get("/api/attention/?status=open").json()) == 1
        dismissed = self.client.get("/api/attention/?status=dismissed").json()
        assert [row["id"] for row in dismissed] == [old.pk]
        assert self.client.get("/api/attention/?status=bogus").status_code == 422

    def test_non_session_source_has_no_session_fields(self):
        _open(spider="skelbiu")
        row = self.client.get("/api/attention/").json()[0]
        assert row["session_source"] is False
        assert row["session_command"] is None and row["session_url"] is None

    def test_resolve(self, django_capture_on_commit_callbacks):
        item, _ = _open()
        with (
            patch("apps.listings.tasks.resume_after_attention.delay") as delay,
            django_capture_on_commit_callbacks(execute=True),
        ):
            response = self.client.post(f"/api/attention/{item.pk}/resolve?note=ok")
        assert response.status_code == 200
        assert response.json()["status"] == "resolved"
        assert response.json()["resolution_note"] == "ok"
        assert response.json()["resume_requested_at"] is not None
        delay.assert_called_once_with(item.pk)

    def test_resolve_without_a_body(self):
        item, _ = _open()
        with patch("apps.listings.tasks.resume_after_attention.delay"):
            response = self.client.post(f"/api/attention/{item.pk}/resolve")
        assert response.status_code == 200, response.content

    def test_dismiss_then_resolve_conflicts(self):
        item, _ = _open()
        response = self.client.post(f"/api/attention/{item.pk}/dismiss")
        assert response.status_code == 200
        assert response.json()["status"] == "dismissed"
        again = self.client.post(f"/api/attention/{item.pk}/resolve")
        assert again.status_code == 409
        assert AttentionItem.objects.filter(pk=item.pk).exists()

    def test_missing_item_is_404(self):
        assert self.client.post("/api/attention/999999/dismiss").status_code == 404

    def test_old_banner_feed_still_answers(self):
        assert self.client.get("/api/scrapes/attention").status_code == 200
