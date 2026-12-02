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


@pytest.fixture(autouse=True)
def email_only(settings):
    """Notifications go to the locmem mailbox only: Telegram is never configured here, so no
    test can reach the real bot even when the container's .env holds its token."""
    settings.TELEGRAM_BOT_TOKEN = ""
    settings.TELEGRAM_CHAT_ID = ""
    settings.DIGEST_CHANNELS = []


@pytest.fixture
def session_on(settings):
    settings.BROWSER_SESSION_SOURCES = ["aruodas"]
    settings.APP_BASE_URL = "http://app.test/"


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
        # The live browser on the activity page is the way to solve it, not a terminal.
        assert "http://app.test/activity" in message.body
        assert "pnpm session" not in message.body
        item = AttentionItem.objects.get()
        assert item.notified_at is not None
        # One click from the message opens the blocked page in the live browser.
        assert f"Atidaryti naršyklėje: http://app.test/activity?spresti={item.pk}" in message.body

    def test_message_of_a_non_session_source_has_no_browser_link(self, settings):
        settings.BROWSER_SESSION_SOURCES = []
        _open()
        assert "spresti=" not in mail.outbox[0].body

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
        with patch(
            "apps.listings.channels.send", return_value={"email": "error: smtp down"}
        ) as send:
            item, _ = _open()
        send.assert_called_once()
        item.refresh_from_db()
        assert item.notified_at is None
        _open()
        assert len(mail.outbox) == 1

    def test_goes_through_the_delivery_channels(self):
        with patch("apps.listings.channels.send", return_value={"email": "sent"}) as send:
            _open()
        subject, text = send.call_args.args
        assert "Aruodas.lt" in subject
        assert "Ką daryti" in text

    def test_telegram_alone_is_enough(self, settings):
        settings.NOTIFY_EMAIL = ""
        settings.TELEGRAM_BOT_TOKEN = "123:test"
        settings.TELEGRAM_CHAT_ID = "42"
        with patch("apps.listings.channels.send", return_value={"telegram": "sent"}) as send:
            item, _ = _open()
        send.assert_called_once()
        item.refresh_from_db()
        assert item.notified_at is not None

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
        run.assert_called_once_with("aruodas")  # a normal manual run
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


class TestWithHealthAndLifecycle:
    """A run a person must unblock is never retried by T7's ladder and never counts misses
    in T5's lifecycle; the resume run is a manual one, which a backoff does not hold back."""

    def _stopped_run(self, **kw):
        started = timezone.now() - timedelta(minutes=10)
        fields = {
            "spider": "domoplius",
            "property_type": "house",
            "status": ScrapeRun.Status.PARTIAL,  # saved a few pages, then met the wall
            "block_kind": "login",
            "needs_human": True,
            "walk_complete": True,
            "items_saved": 3,
            "started_at": started,
            "finished_at": started + timedelta(minutes=5),
            "args": {"region": "kretinga", "max_pages": "10", "property_type": "namai"},
        }
        fields.update(kw)
        return baker.make(ScrapeRun, **fields)

    def test_needs_human_run_is_not_retried(self):
        from apps.listings import health

        for status in (ScrapeRun.Status.FAILED, ScrapeRun.Status.EMPTY, ScrapeRun.Status.BLOCKED):
            assert health.retry_delay(self._stopped_run(status=status, errors=2)) is None

    def test_needs_human_run_counts_no_misses(self):
        from apps.listings.lifecycle import apply_scan_result
        from apps.listings.models import Listing

        ad = baker.make(
            Listing,
            source="domoplius",
            source_id="att-1",
            source_url="https://domoplius.lt/skelbimai/att-1.html",
            property_type="house",
            listing_type="sale",
            is_active=True,
            last_seen_at=timezone.now() - timedelta(days=5),
            scraped_at=timezone.now() - timedelta(days=5),
        )
        result = apply_scan_result(self._stopped_run())
        assert result["applied"] is False
        assert result["reason"] == "status_not_ok"
        ad.refresh_from_db()
        assert ad.missed_scans == 0 and ad.is_active

    def test_manual_resume_is_not_held_back_by_a_backoff(self):
        from apps.listings.sources import get_source
        from apps.listings.tasks import _skip_reason

        now = timezone.now()
        baker.make(SourceState, spider="domoplius", backoff_until=now + timedelta(hours=1))
        assert _skip_reason(get_source("domoplius"), ScrapeRun.Trigger.MANUAL, False, now) == ""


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
        # The terminal path still works; the page points at the live browser.
        assert row["session_command"] == "pnpm session aruodas"
        # The link that opens this item's blocked page in the live browser.
        assert row["session_url"] == f"http://app.test/activity?spresti={item.pk}"
        assert "http://app.test/activity" in row["what_to_do"]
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


class TestOnlyRegistrySources:
    """A crawl of a made-up spider (a test, a typo) must leave no trace in the queue."""

    def test_an_unknown_source_opens_no_item_and_sends_nothing(self, mailoutbox) -> None:
        with pytest.raises(ValueError, match="Unknown source"):
            attention.open_for_block("default", "captcha", "https://example.test/", None)

        assert AttentionItem.objects.count() == 0
        assert mailoutbox == []

    def test_an_unknown_source_gets_no_session_state(self) -> None:
        with pytest.raises(ValueError, match="Unknown source"):
            attention.record_session_status("session-probe", SourceState.Session.OK)

        assert not SourceState.objects.filter(spider="session-probe").exists()
