"""Open scan problems (/api/scrapes/attention) and the message that tells the principal.

Delivery goes through `channels.send`: e-mail to Django's locmem backend (pytest-django swaps
it in, never Mailpit or SMTP), Telegram to a faked `requests.post`. conftest sets NOTIFY_EMAIL
to a placeholder address and blanks the Telegram settings; a test of Telegram sets fake ones.
"""

from datetime import timedelta
from unittest.mock import patch

import pytest
from django.test import Client
from django.utils import timezone
from model_bakery import baker

from apps.listings import attention, channels
from apps.listings.blocks import BlockKind
from apps.listings.models import AttentionItem, ScrapeRun
from apps.listings.notify import ProblemKind, open_problems, send_problem_notifications
from apps.listings.tasks import notify_scrape_problems

pytestmark = pytest.mark.django_db

S = ScrapeRun.Status


def _run(spider: str, hours_ago: float, status: str, **kw) -> ScrapeRun:
    started = timezone.now() - timedelta(hours=hours_ago)
    return baker.make(
        ScrapeRun,
        spider=spider,
        status=status,
        started_at=started,
        finished_at=None if status == S.RUNNING else started + timedelta(minutes=5),
        **kw,
    )


class FakeTelegram:
    """Stands in for requests.post: records every call; `fail` makes Telegram refuse."""

    def __init__(self, fail: bool = False):
        self.calls: list[dict] = []
        self.fail = fail

    def __call__(self, url, **kwargs):
        self.calls.append({"url": url, **kwargs})
        fail = self.fail

        class Response:
            status_code = 500 if fail else 200

            def json(self):
                return {"ok": False, "description": "boom"} if fail else {"ok": True}

        return Response()

    @property
    def texts(self) -> list[str]:
        return [call["json"]["text"] for call in self.calls]


@pytest.fixture(autouse=True)
def no_real_network(monkeypatch):
    """Any test that reaches requests.post without the `telegram` fixture fails loudly."""

    def refuse(*args, **kwargs):
        raise AssertionError("a test reached the network")

    monkeypatch.setattr(channels.requests, "post", refuse)


@pytest.fixture
def telegram(settings, monkeypatch, no_real_network) -> FakeTelegram:
    """Telegram configured with fake values and a mocked HTTP call."""
    settings.TELEGRAM_BOT_TOKEN = "123456:fake-token-for-tests"
    settings.TELEGRAM_CHAT_ID = "424242"
    fake = FakeTelegram()
    monkeypatch.setattr(channels.requests, "post", fake)
    return fake


def _item(spider: str, kind: str = "captcha", **kw) -> AttentionItem:
    kw.setdefault("status", "open")
    return baker.make(AttentionItem, spider=spider, kind=kind, **kw)


def _by_spider() -> dict:
    return {p.source.spider: p for p in open_problems()}


class TestOpenProblems:
    def test_no_runs_no_problems(self):
        assert open_problems() == []

    def test_ok_latest_run_closes_an_older_problem(self):
        _run("domoplius", 30, S.FAILED)
        _run("domoplius", 2, S.OK)
        assert open_problems() == []

    def test_blocked_captcha_needs_a_human(self):
        _run("aruodas", 1, S.BLOCKED, block_kind=BlockKind.CAPTCHA, needs_human=True)
        problem = _by_spider()["aruodas"]
        assert problem.kind == ProblemKind.NEEDS_HUMAN
        assert problem.label == "Aruodas.lt"  # registry label
        assert "išspręskite captcha naršyklėje" in problem.what_to_do.lower()
        assert problem.notifies is True

    def test_blocked_without_a_human_step(self):
        _run("domoplius", 1, S.BLOCKED, block_kind=BlockKind.RATE_LIMITED)
        problem = _by_spider()["domoplius"]
        assert problem.kind == ProblemKind.BLOCKED
        assert "pauz" in problem.what_to_do.lower()

    def test_failed(self):
        _run("domoplius", 1, S.FAILED, finish_reason="timeout")
        problem = _by_spider()["domoplius"]
        assert problem.kind == ProblemKind.FAILED
        assert "timeout" in problem.what_to_do

    def test_one_empty_run_is_not_a_problem(self):
        _run("domoplius", 30, S.OK)
        _run("domoplius", 1, S.EMPTY)
        assert open_problems() == []

    def test_two_empty_runs_in_a_row(self):
        _run("domoplius", 30, S.EMPTY)
        _run("domoplius", 1, S.EMPTY)
        problem = _by_spider()["domoplius"]
        assert problem.kind == ProblemKind.EMPTY_TWICE
        assert problem.notifies is True

    def test_partial_is_listed_but_does_not_mail(self):
        _run("domoplius", 1, S.PARTIAL, errors=3)
        problem = _by_spider()["domoplius"]
        assert problem.kind == ProblemKind.PARTIAL
        assert problem.notifies is False

    def test_running_run_is_skipped_for_the_last_finished_one(self):
        _run("domoplius", 2, S.FAILED)
        _run("domoplius", 0, S.RUNNING)
        assert _by_spider()["domoplius"].kind == ProblemKind.FAILED

    def test_running_run_does_not_break_an_empty_streak(self):
        _run("domoplius", 30, S.EMPTY)
        _run("domoplius", 2, S.EMPTY)
        _run("domoplius", 0, S.RUNNING)
        assert _by_spider()["domoplius"].kind == ProblemKind.EMPTY_TWICE

    def test_unregistered_spider_is_ignored(self):
        _run("test", 1, S.FAILED)
        assert open_problems() == []

    def test_problems_follow_registry_order(self):
        _run("tpdris", 1, S.FAILED)
        _run("aruodas", 1, S.BLOCKED, block_kind=BlockKind.CAPTCHA, needs_human=True)
        assert [p.source.spider for p in open_problems()] == ["aruodas", "tpdris"]

    @pytest.mark.parametrize(
        ("kind", "phrase"),
        [
            (BlockKind.CAPTCHA, "captcha"),
            (BlockKind.CHALLENGE, "roboto patikr"),
            (BlockKind.LOGIN, "prisijungti"),
            (BlockKind.ROBOTS, "robots.txt"),
            (BlockKind.FORBIDDEN, "403"),
            (BlockKind.RATE_LIMITED, "429"),
        ],
    )
    def test_every_block_kind_has_a_what_to_do_line(self, kind, phrase):
        _run("domoplius", 1, S.BLOCKED, block_kind=kind)
        assert phrase in _by_spider()["domoplius"].what_to_do.lower()


@pytest.fixture
def two_targets(settings):
    """domoplius scans houses and plots; the plot crawl runs after the house crawl."""
    settings.SCAN_PROPERTY_TYPES = ["house", "plot"]


class TestPerTargetProblems:
    def test_a_good_plot_run_does_not_hide_a_blocked_house_target(self, two_targets):
        house = _run(
            "domoplius", 3, S.BLOCKED, property_type="house", block_kind=BlockKind.FORBIDDEN
        )
        _run("domoplius", 2, S.OK, property_type="plot")
        problem = _by_spider()["domoplius"]
        assert (problem.kind, problem.run, problem.target_label) == (
            ProblemKind.BLOCKED,
            house,
            "Namas",
        )

    def test_house_empty_twice_under_good_plot_runs(self, two_targets):
        for hours in (30, 3):
            _run("domoplius", hours, S.EMPTY, property_type="house")
            _run("domoplius", hours - 1, S.OK, property_type="plot")
        problem = _by_spider()["domoplius"]
        assert problem.kind == ProblemKind.EMPTY_TWICE
        assert problem.run.property_type == "house"

    def test_a_single_empty_house_run_is_still_not_a_problem(self, two_targets):
        _run("domoplius", 30, S.OK, property_type="house")
        _run("domoplius", 3, S.EMPTY, property_type="house")
        _run("domoplius", 2, S.OK, property_type="plot")
        assert open_problems() == []

    def test_the_worst_target_speaks(self, two_targets):
        _run("domoplius", 3, S.PARTIAL, property_type="house", errors=2)
        plot = _run("domoplius", 2, S.FAILED, property_type="plot", finish_reason="exit 1")
        problem = _by_spider()["domoplius"]
        assert (problem.kind, problem.run, problem.target_label) == (
            ProblemKind.FAILED,
            plot,
            "Sklypas",
        )

    def test_one_target_names_no_target(self):
        _run("domoplius", 1, S.FAILED, property_type="house")
        assert _by_spider()["domoplius"].target_label == ""

    def test_a_switched_off_target_is_not_a_problem(self):
        _run("domoplius", 3, S.OK, property_type="house")
        _run("domoplius", 2, S.FAILED, property_type="plot")
        assert open_problems() == []

    def test_the_message_names_the_target(self, mailoutbox, two_targets):
        _run("domoplius", 3, S.BLOCKED, property_type="house", block_kind=BlockKind.FORBIDDEN)
        _run("domoplius", 2, S.OK, property_type="plot")
        result = send_problem_notifications()
        assert result["notified"] == ["domoplius"]
        assert "Domoplius.lt (domoplius), Namas: užblokuota" in mailoutbox[0].body


class TestNotifications:
    def test_mails_the_principal_once(self, mailoutbox, settings):
        _run("aruodas", 1, S.BLOCKED, block_kind=BlockKind.CAPTCHA, needs_human=True)
        _run("domoplius", 1, S.FAILED, finish_reason="shutdown")
        result = send_problem_notifications()
        assert sorted(result["notified"]) == ["aruodas", "domoplius"]
        assert len(mailoutbox) == 1
        mail = mailoutbox[0]
        assert mail.to == [settings.NOTIFY_EMAIL]
        assert mail.subject == "[NT] Nuskaitymams reikia dėmesio: Aruodas.lt, Domoplius.lt"
        assert mail.body.startswith("Šiems nuskaitymams reikia dėmesio:")
        assert "Domoplius.lt (domoplius): nepavyko [Nepavyko]" in mail.body
        assert "Aruodas.lt (aruodas): reikia žmogaus [Užblokuota, Captcha]" in mail.body
        assert "Ką daryti:" in mail.body
        assert "puslapyje /scans" in mail.body
        assert "išspręskite captcha naršyklėje" in mail.body.lower()
        assert ScrapeRun.objects.filter(notified_at__isnull=False).count() == 2

    def test_several_addresses_all_get_the_mail(self, mailoutbox, settings):
        # NOTIFY_EMAIL may hold several addresses, as it does for the digest.
        settings.NOTIFY_EMAIL = "one@example.test, two@example.test"
        _run("domoplius", 1, S.FAILED, finish_reason="shutdown")

        send_problem_notifications()

        assert mailoutbox[0].to == ["one@example.test", "two@example.test"]

    def test_same_problem_is_not_mailed_twice(self, mailoutbox):
        _run("domoplius", 1, S.FAILED)
        send_problem_notifications()
        assert send_problem_notifications()["notified"] == []
        assert len(mailoutbox) == 1

    def test_at_most_once_per_source_per_24h(self, mailoutbox):
        _run("domoplius", 5, S.FAILED, notified_at=timezone.now() - timedelta(hours=4))
        _run("domoplius", 1, S.FAILED)  # a new problem run, but within the 24 h window
        assert send_problem_notifications()["notified"] == []
        assert mailoutbox == []

    def test_mails_again_after_24h(self, mailoutbox):
        _run("domoplius", 30, S.FAILED, notified_at=timezone.now() - timedelta(hours=25))
        _run("domoplius", 1, S.FAILED)
        assert send_problem_notifications()["notified"] == ["domoplius"]
        assert len(mailoutbox) == 1

    def test_throttle_is_per_source(self, mailoutbox):
        _run("domoplius", 5, S.FAILED, notified_at=timezone.now() - timedelta(hours=4))
        _run("domoplius", 1, S.FAILED)
        _run("tpdris", 1, S.FAILED)
        assert send_problem_notifications()["notified"] == ["tpdris"]

    def test_two_empty_runs_mail(self, mailoutbox):
        _run("domoplius", 30, S.EMPTY)
        _run("domoplius", 1, S.EMPTY)
        assert send_problem_notifications()["notified"] == ["domoplius"]

    def test_partial_does_not_mail(self, mailoutbox):
        _run("domoplius", 1, S.PARTIAL)
        assert send_problem_notifications()["notified"] == []
        assert mailoutbox == []

    def test_nothing_configured_sends_nothing_and_keeps_the_problem_pending(
        self, mailoutbox, settings, caplog
    ):
        settings.NOTIFY_EMAIL = ""
        run = _run("domoplius", 1, S.FAILED)
        with caplog.at_level("INFO", logger="apps.listings.notify"):
            result = send_problem_notifications()
        assert result["notified"] == []
        assert result["skipped"] == "no notification channel is configured"
        assert "channel" in caplog.text
        assert mailoutbox == []
        run.refresh_from_db()
        assert run.notified_at is None

    def test_pending_problem_is_sent_once_a_channel_is_configured(self, mailoutbox, settings):
        settings.NOTIFY_EMAIL = ""
        _run("domoplius", 1, S.FAILED)
        assert send_problem_notifications()["skipped"]
        settings.NOTIFY_EMAIL = "later@example.test"
        assert send_problem_notifications()["notified"] == ["domoplius"]
        assert mailoutbox[0].to == ["later@example.test"]

    def test_delivery_failure_does_not_raise_and_leaves_the_problem_pending(self, mailoutbox):
        run = _run("domoplius", 1, S.FAILED)
        with patch("apps.listings.channels.EmailMultiAlternatives.send", side_effect=OSError("x")):
            result = send_problem_notifications()
        assert result["notified"] == []
        assert result["channels"]["email"].startswith("error:")
        run.refresh_from_db()
        assert run.notified_at is None

    def test_celery_task_runs_the_check(self, mailoutbox):
        _run("domoplius", 1, S.FAILED)
        assert notify_scrape_problems()["notified"] == ["domoplius"]
        assert len(mailoutbox) == 1


class TestChannels:
    """The message goes through channels.send; delivered means one channel said "sent"."""

    def test_email_only(self, mailoutbox):
        _run("domoplius", 1, S.FAILED, finish_reason="shutdown")
        result = send_problem_notifications()
        assert result["notified"] == ["domoplius"]
        assert result["channels"] == {"email": "sent"}
        assert len(mailoutbox) == 1
        assert mailoutbox[0].subject == "[NT] Nuskaitymams reikia dėmesio: Domoplius.lt"

    def test_telegram_only(self, mailoutbox, settings, telegram):
        settings.NOTIFY_EMAIL = ""
        run = _run("domoplius", 1, S.FAILED, finish_reason="shutdown")
        result = send_problem_notifications()
        assert result["notified"] == ["domoplius"]
        assert result["channels"] == {"telegram": "sent"}
        assert mailoutbox == []
        assert len(telegram.calls) == 1
        assert telegram.calls[0]["url"].startswith("https://api.telegram.org/bot")
        text = telegram.texts[0]
        assert "Nuskaitymams reikia dėmesio: Domoplius.lt" in text
        assert "Domoplius.lt (domoplius): nepavyko" in text
        run.refresh_from_db()
        assert run.notified_at is not None

    def test_both_channels_get_the_same_message(self, mailoutbox, telegram):
        _run("domoplius", 1, S.FAILED, finish_reason="shutdown")
        result = send_problem_notifications()
        assert result["channels"] == {"email": "sent", "telegram": "sent"}
        assert len(mailoutbox) == 1
        assert len(telegram.calls) == 1
        assert "Domoplius.lt (domoplius): nepavyko" in mailoutbox[0].body

    def test_one_channel_failing_while_the_other_succeeds_counts_as_delivered(
        self, mailoutbox, telegram
    ):
        telegram.fail = True
        run = _run("domoplius", 1, S.FAILED)
        result = send_problem_notifications()
        assert result["notified"] == ["domoplius"]
        assert result["channels"]["email"] == "sent"
        assert result["channels"]["telegram"].startswith("error:")
        run.refresh_from_db()
        assert run.notified_at is not None
        assert len(mailoutbox) == 1
        assert send_problem_notifications()["notified"] == []  # not sent again

    def test_email_failing_while_telegram_succeeds_counts_as_delivered(self, telegram):
        run = _run("domoplius", 1, S.FAILED)
        with patch("apps.listings.channels.EmailMultiAlternatives.send", side_effect=OSError("x")):
            result = send_problem_notifications()
        assert result["notified"] == ["domoplius"]
        assert result["channels"]["email"].startswith("error:")
        assert result["channels"]["telegram"] == "sent"
        run.refresh_from_db()
        assert run.notified_at is not None

    def test_all_channels_failing_leaves_it_pending_and_the_next_pass_retries(
        self, mailoutbox, telegram
    ):
        telegram.fail = True
        run = _run("domoplius", 1, S.FAILED)
        with patch("apps.listings.channels.EmailMultiAlternatives.send", side_effect=OSError("x")):
            result = send_problem_notifications()  # does not raise
        assert result["notified"] == []
        assert set(result["channels"]) == {"email", "telegram"}
        assert all(answer.startswith("error:") for answer in result["channels"].values())
        run.refresh_from_db()
        assert run.notified_at is None

        telegram.fail = False  # next hourly pass: Telegram is back
        result = send_problem_notifications()
        assert result["notified"] == ["domoplius"]
        run.refresh_from_db()
        assert run.notified_at is not None

    def test_the_bot_token_never_reaches_the_result(self, telegram):
        telegram.fail = True
        _run("domoplius", 1, S.FAILED)
        assert "fake-token-for-tests" not in str(send_problem_notifications())

    def test_the_throttle_still_holds_with_two_channels(self, mailoutbox, telegram):
        _run("domoplius", 5, S.FAILED, notified_at=timezone.now() - timedelta(hours=4))
        _run("domoplius", 1, S.FAILED)
        assert send_problem_notifications()["notified"] == []
        assert mailoutbox == [] and telegram.calls == []


class TestNoDoubleMessage:
    """One message per problem: the attention queue's, or the hourly notifier's, not both."""

    def test_a_source_the_queue_already_told_is_not_sent_again(self, mailoutbox, telegram):
        _run("aruodas", 1, S.BLOCKED, block_kind=BlockKind.CAPTCHA, needs_human=True)
        _item("aruodas", notified_at=timezone.now())
        result = send_problem_notifications()
        assert result["notified"] == []
        assert mailoutbox == [] and telegram.calls == []
        # The run is not claimed, and the problem still shows on the list.
        assert ScrapeRun.objects.filter(notified_at__isnull=False).count() == 0
        assert "aruodas" in _by_spider()

    def test_other_sources_are_still_sent(self, mailoutbox):
        _run("aruodas", 1, S.BLOCKED, block_kind=BlockKind.CAPTCHA, needs_human=True)
        _run("domoplius", 1, S.FAILED)
        _item("aruodas", notified_at=timezone.now())
        assert send_problem_notifications()["notified"] == ["domoplius"]
        assert "Aruodas" not in mailoutbox[0].body

    def test_end_to_end_with_the_real_queue(self, mailoutbox):
        # A crawl meets a captcha: the queue opens an item and messages once. The hourly pass
        # for the same blocked run then stays quiet.
        run = _run("aruodas", 1, S.BLOCKED, block_kind=BlockKind.CAPTCHA, needs_human=True)
        attention.open_for_block("aruodas", "captcha", "https://aruodas.lt/x", run.pk)
        assert len(mailoutbox) == 1
        assert send_problem_notifications()["notified"] == []
        assert len(mailoutbox) == 1

    def test_a_closed_item_no_longer_covers_the_problem(self, mailoutbox):
        _run("aruodas", 1, S.BLOCKED, block_kind=BlockKind.CAPTCHA, needs_human=True)
        _item("aruodas", status="dismissed", notified_at=timezone.now())
        assert send_problem_notifications()["notified"] == ["aruodas"]

    @pytest.mark.parametrize("status", ["resolved", "dismissed"])
    def test_a_problem_the_owner_just_handled_is_not_sent(self, mailoutbox, status):
        # Closed after the blocked run began: until the next scan finishes that run is still
        # the source's latest, and a message about it would be stale news.
        _run("aruodas", 1, S.BLOCKED, block_kind=BlockKind.CAPTCHA, needs_human=True)
        _item("aruodas", status=status, notified_at=None, resolved_at=timezone.now())
        assert send_problem_notifications()["notified"] == []
        assert mailoutbox == []

    def test_an_item_closed_before_the_run_does_not_silence_a_new_problem(self, mailoutbox):
        _run("aruodas", 1, S.BLOCKED, block_kind=BlockKind.CAPTCHA, needs_human=True)
        _item(
            "aruodas",
            status="resolved",
            notified_at=None,
            resolved_at=timezone.now() - timedelta(hours=5),
        )
        assert send_problem_notifications()["notified"] == ["aruodas"]

    def test_a_removed_ad_item_does_not_cover_a_crawl_problem(self, mailoutbox):
        _run("domoplius", 1, S.FAILED)
        _item("domoplius", kind="mass_miss", notified_at=timezone.now())
        assert send_problem_notifications()["notified"] == ["domoplius"]

    def test_the_hourly_notifier_carries_it_when_the_queue_could_not_tell_the_owner(
        self, mailoutbox
    ):
        # Item open, notified_at empty: the queue's own send failed.
        _run("aruodas", 1, S.BLOCKED, block_kind=BlockKind.CAPTCHA, needs_human=True)
        item = _item("aruodas", notified_at=None)
        assert send_problem_notifications()["notified"] == ["aruodas"]
        assert len(mailoutbox) == 1
        # The item is marked told, so the queue's next refresh does not repeat the message.
        item.refresh_from_db()
        assert item.notified_at is not None
        assert attention.notify_item(item) is False
        assert len(mailoutbox) == 1

    def test_a_failed_hourly_send_leaves_the_item_untold(self, telegram, settings):
        settings.NOTIFY_EMAIL = ""
        telegram.fail = True
        _run("aruodas", 1, S.BLOCKED, block_kind=BlockKind.CAPTCHA, needs_human=True)
        item = _item("aruodas", notified_at=None)
        assert send_problem_notifications()["notified"] == []
        item.refresh_from_db()
        assert item.notified_at is None


class TestAttentionApi:
    def test_lists_open_problems_with_what_to_do(self):
        _run("aruodas", 1, S.BLOCKED, block_kind=BlockKind.CAPTCHA, needs_human=True)
        _run("domoplius", 1, S.OK)
        data = Client().get("/api/scrapes/attention").json()
        assert [row["spider"] for row in data] == ["aruodas"]
        row = data[0]
        assert row["label"] == "Aruodas.lt"
        assert row["problem"] == "needs_human"
        assert row["severity"] == "error"
        assert "išspręskite captcha naršyklėje" in row["what_to_do"].lower()
        assert row["run"]["block_kind"] == "captcha"
        assert row["run"]["needs_human"] is True
        assert row["notified_at"] is None

    def test_what_to_do_is_lithuanian_for_a_failed_and_a_blocked_run(self):
        _run("domoplius", 1, S.FAILED, finish_reason="exit 1")
        _run("aruodas", 1, S.BLOCKED, block_kind=BlockKind.FORBIDDEN)
        rows = {r["spider"]: r for r in Client().get("/api/scrapes/attention").json()}
        failed, blocked = rows["domoplius"]["what_to_do"], rows["aruodas"]["what_to_do"]
        assert failed.startswith("Nuskaitymas nepavyko (exit 1): ")
        assert "paleiskite iš naujo" in failed
        assert blocked.startswith("Svetainė atsako 403: ")
        assert "pradinį URL" in blocked
        for text in (failed, blocked):  # no English left over
            assert "the " not in text.lower()
            assert "crawl" not in text.lower()

    def test_partial_is_a_warning(self):
        _run("domoplius", 1, S.PARTIAL)
        row = Client().get("/api/scrapes/attention").json()[0]
        assert row["severity"] == "warning"

    def test_nothing_open(self):
        assert Client().get("/api/scrapes/attention").json() == []


class TestRunsApi:
    def test_runs_carry_the_new_fields(self):
        _run(
            "domoplius",
            1,
            S.PARTIAL,
            trigger=ScrapeRun.Trigger.BEAT,
            args={"region": "kretinga", "max_pages": "10"},
            start_url="https://domoplius.lt/x",
            links_seen=30,
            items_unchanged=4,
            log_tail="secret-free log",
        )
        row = Client().get("/api/scrapes/runs").json()[0]
        assert row["trigger"] == "beat"
        assert row["args"] == {"region": "kretinga", "max_pages": "10"}
        assert row["start_url"] == "https://domoplius.lt/x"
        assert row["links_seen"] == 30
        assert row["items_unchanged"] == 4
        assert row["block_kind"] == ""
        assert row["needs_human"] is False
        assert "log_tail" not in row  # the list stays light; the detail has it

    def test_runs_carry_property_type_attempt_and_retry_of(self, django_assert_num_queries):
        first = _run("domoplius", 10, S.FAILED, property_type="butas")
        retry = _run("domoplius", 1, S.OK, property_type="butas", attempt=2, retry_of=first)
        with django_assert_num_queries(1):  # retry_of reads the column, not the related row
            rows = {r["id"]: r for r in Client().get("/api/scrapes/runs").json()}
        assert rows[first.id]["property_type"] == "butas"
        assert rows[first.id]["attempt"] == 1
        assert rows[first.id]["retry_of"] is None
        assert rows[retry.id]["attempt"] == 2
        assert rows[retry.id]["retry_of"] == first.id

    def test_run_detail_and_attention_run_carry_them_too(self):
        first = _run("domoplius", 10, S.FAILED)
        retry = _run("domoplius", 1, S.FAILED, attempt=2, retry_of=first)
        detail = Client().get(f"/api/scrapes/runs/{retry.id}").json()
        assert (detail["attempt"], detail["retry_of"]) == (2, first.id)
        row = Client().get("/api/scrapes/attention").json()[0]
        assert row["run"]["retry_of"] == first.id

    def test_run_detail_has_the_log_tail(self):
        run = _run("domoplius", 1, S.OK, log_tail="INFO: Spider closed (finished)")
        data = Client().get(f"/api/scrapes/runs/{run.id}").json()
        assert data["log_tail"] == "INFO: Spider closed (finished)"
        assert Client().get("/api/scrapes/runs/999999").status_code == 404
