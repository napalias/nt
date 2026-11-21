"""apps/listings/channels.py: e-mail through Django's test mail backend, Telegram through a
mocked `requests.post`. No test reaches Telegram or an SMTP server."""

from __future__ import annotations

import logging
import smtplib

import pytest
import requests
from django.core.mail import EmailMultiAlternatives

from apps.listings import channels

TOKEN = "123456:ABC-secret-token-value"
CHAT = "424242"


class FakeResponse:
    def __init__(self, status: int = 200, body: object = None):
        self.status_code = status
        self._body = {"ok": True} if body is None else body

    def json(self):
        if isinstance(self._body, Exception):
            raise self._body
        return self._body


class FakePost:
    """Stands in for requests.post: records every call, answers from a queue or a default."""

    def __init__(self):
        self.calls: list[dict] = []
        self.answers: list[object] = []

    def __call__(self, url, **kwargs):
        self.calls.append({"url": url, **kwargs})
        answer = self.answers.pop(0) if self.answers else FakeResponse()
        if isinstance(answer, Exception):
            raise answer
        return answer

    @property
    def texts(self) -> list[str]:
        return [call["json"]["text"] for call in self.calls]


@pytest.fixture(autouse=True)
def clean_channels(settings, monkeypatch, notify_recipient):
    """Nothing is configured unless a test says so, and any real network call fails loudly."""
    settings.NOTIFY_EMAIL = ""
    settings.TELEGRAM_BOT_TOKEN = ""
    settings.TELEGRAM_CHAT_ID = ""
    settings.DIGEST_CHANNELS = []
    settings.EMAIL_HOST_PASSWORD = ""

    def no_network(*args, **kwargs):
        raise AssertionError("a test reached the network")

    monkeypatch.setattr(channels.requests, "post", no_network)


@pytest.fixture
def post(monkeypatch) -> FakePost:
    fake = FakePost()
    monkeypatch.setattr(channels.requests, "post", fake)
    return fake


@pytest.fixture
def email_on(settings):
    settings.NOTIFY_EMAIL = "me@example.test"


@pytest.fixture
def telegram_on(settings):
    settings.TELEGRAM_BOT_TOKEN = TOKEN
    settings.TELEGRAM_CHAT_ID = CHAT


# --- configured_channels -----------------------------------------------------------------------


def test_nothing_configured():
    assert channels.configured_channels() == []


def test_email_needs_a_recipient(email_on):
    assert channels.configured_channels() == ["email"]


def test_telegram_needs_token_and_chat(settings):
    settings.TELEGRAM_BOT_TOKEN = TOKEN
    assert channels.configured_channels() == []
    settings.TELEGRAM_CHAT_ID = CHAT
    assert channels.configured_channels() == ["telegram"]
    settings.TELEGRAM_BOT_TOKEN = ""
    assert channels.configured_channels() == []


def test_both_configured(email_on, telegram_on):
    assert channels.configured_channels() == ["email", "telegram"]


def test_digest_channels_narrows_the_list(settings, email_on, telegram_on):
    settings.DIGEST_CHANNELS = ["telegram"]
    assert channels.configured_channels() == ["telegram"]
    settings.DIGEST_CHANNELS = "Email, telegram"  # a raw env string works too
    assert channels.configured_channels() == ["email", "telegram"]


def test_digest_channels_cannot_add_an_unconfigured_channel(settings, email_on):
    settings.DIGEST_CHANNELS = ["telegram"]
    assert channels.configured_channels() == []


# --- e-mail ------------------------------------------------------------------------------------


def test_email_is_sent_through_djangos_mail(settings, email_on, mailoutbox):
    settings.DEFAULT_FROM_EMAIL = "nt@example.test"

    result = channels.send("Tema", "Tekstas", html="<p>Tekstas</p>")

    assert result == {"email": "sent"}
    (message,) = mailoutbox
    assert message.subject == "Tema"
    assert message.body == "Tekstas"
    assert message.from_email == "nt@example.test"
    assert message.to == ["me@example.test"]
    assert message.alternatives == [("<p>Tekstas</p>", "text/html")]


def test_email_goes_to_every_address(settings, mailoutbox):
    settings.NOTIFY_EMAIL = "a@example.test, b@example.test"
    channels.send("Tema", "Tekstas")
    assert mailoutbox[0].to == ["a@example.test", "b@example.test"]


def test_email_failure_is_reported_not_raised(monkeypatch, email_on):
    def boom(self, fail_silently=False):
        raise smtplib.SMTPException("connection refused")

    monkeypatch.setattr(EmailMultiAlternatives, "send", boom)

    assert channels.send("Tema", "Tekstas") == {"email": "error: SMTPException: connection refused"}


def test_smtp_password_is_scrubbed_from_an_error(monkeypatch, settings, email_on):
    settings.EMAIL_HOST_PASSWORD = "hunter2-very-secret"

    def boom(self, fail_silently=False):
        raise smtplib.SMTPAuthenticationError(535, b"bad login hunter2-very-secret")

    monkeypatch.setattr(EmailMultiAlternatives, "send", boom)

    result = channels.send("Tema", "Tekstas")["email"]
    assert result.startswith("error:")
    assert "hunter2-very-secret" not in result


# --- Telegram ----------------------------------------------------------------------------------


def test_telegram_message_shape(settings, telegram_on, post):
    settings.TELEGRAM_TIMEOUT_S = 7

    result = channels.send("Tema", "Pirma eilutė\nAntra eilutė")

    assert result == {"telegram": "sent"}
    (call,) = post.calls
    assert call["url"] == f"https://api.telegram.org/bot{TOKEN}/sendMessage"
    assert call["timeout"] == 7
    assert call["json"] == {
        "chat_id": CHAT,
        "text": "<b>Tema</b>\n\nPirma eilutė\nAntra eilutė",
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }


def test_telegram_text_is_html_escaped(telegram_on, post):
    channels.send("A & B <i>", "x < y & z > w <script>")
    assert post.texts == ["<b>A &amp; B &lt;i&gt;</b>\n\nx &lt; y &amp; z &gt; w &lt;script&gt;"]


def test_telegram_token_is_read_at_call_time(settings, telegram_on, post):
    channels.send("Tema", "Tekstas")
    settings.TELEGRAM_BOT_TOKEN = "999:another-token"
    channels.send("Tema", "Tekstas")
    assert post.calls[0]["url"].endswith(f"bot{TOKEN}/sendMessage")
    assert post.calls[1]["url"].endswith("bot999:another-token/sendMessage")


def test_long_message_is_split_on_line_boundaries(telegram_on, post):
    lines = [f"Eilutė {i:04d} " + "x" * 70 for i in range(200)]  # ~16 000 characters

    result = channels.send("Tema", "\n".join(lines))

    assert result == {"telegram": "sent"}
    assert len(post.calls) > 1
    assert all(len(text) <= channels.TELEGRAM_LIMIT for text in post.texts)
    sent_lines = [line for text in post.texts for line in text.split("\n")]
    # Every original line arrives whole and in order; none was cut.
    assert [line for line in sent_lines if line.startswith("Eilutė")] == lines


def test_one_enormous_line_is_cut_without_breaking_an_entity():
    parts = channels.telegram_parts("", "&" * 10_000)

    assert len(parts) > 1
    assert all(len(part) <= channels.TELEGRAM_LIMIT for part in parts)
    assert "".join(parts).replace("\n", "") == "&amp;" * 10_000


def test_telegram_api_error_is_reported(telegram_on, post):
    post.answers = [FakeResponse(400, {"ok": False, "description": "Bad Request: chat not found"})]
    assert channels.send("Tema", "Tekstas") == {
        "telegram": "error: RuntimeError: Telegram answered 400: Bad Request: chat not found"
    }


def test_telegram_non_json_answer_is_reported(telegram_on, post):
    post.answers = [FakeResponse(502, ValueError("not json"))]
    assert channels.send("Tema", "Tekstas") == {
        "telegram": "error: RuntimeError: Telegram answered 502"
    }


def test_telegram_timeout_is_reported_not_raised(telegram_on, post):
    post.answers = [requests.Timeout("read timed out")]
    assert channels.send("Tema", "Tekstas") == {"telegram": "error: Timeout: read timed out"}


def test_failure_on_a_later_part_says_which(telegram_on, post):
    post.answers = [FakeResponse(), FakeResponse(429, {"ok": False, "description": "Too Many"})]
    text = "\n".join("y" * 100 for _ in range(60))  # two parts

    result = channels.send("Tema", text)["telegram"]

    assert "part 2 of 2" in result


# --- The token never leaks ---------------------------------------------------------------------


def test_token_is_scrubbed_from_a_connection_error(telegram_on, post):
    post.answers = [
        requests.ConnectionError(
            f"HTTPSConnectionPool(host='api.telegram.org', port=443): Max retries exceeded "
            f"with url: /bot{TOKEN}/sendMessage (Caused by NameResolutionError)"
        )
    ]

    result = channels.send("Tema", "Tekstas")["telegram"]

    assert TOKEN not in result
    assert "/bot[hidden]/sendMessage" in result


def test_token_is_scrubbed_from_a_telegram_description(telegram_on, post):
    post.answers = [FakeResponse(401, {"ok": False, "description": f"bad token {TOKEN}"})]
    assert TOKEN not in channels.send("Tema", "Tekstas")["telegram"]


def test_token_never_reaches_the_log(telegram_on, post, caplog):
    caplog.set_level(logging.DEBUG)
    post.answers = [requests.ConnectionError(f"failed for /bot{TOKEN}/sendMessage")]

    channels.send("Tema", "Tekstas")

    assert caplog.records  # something was logged...
    assert TOKEN not in caplog.text  # ...without the token


def test_urllib3_debug_lines_are_scrubbed(telegram_on, caplog):
    """urllib3 logs the request path, which holds the token, at DEBUG."""
    caplog.set_level(logging.DEBUG, logger="urllib3.connectionpool")
    log = logging.getLogger("urllib3.connectionpool")

    log.debug(
        '%s://%s:%s "%s %s %s" %s %s',
        "https",
        "api.telegram.org",
        443,
        "POST",
        f"/bot{TOKEN}/sendMessage",
        "HTTP/1.1",
        200,
        55,
    )

    assert "/bot[hidden]/sendMessage" in caplog.text
    assert TOKEN not in caplog.text


def test_scrub_leaves_other_text_alone():
    assert channels.scrub("nothing secret here") == "nothing secret here"


# --- Misc --------------------------------------------------------------------------------------


def test_one_channel_failing_does_not_stop_the_other(email_on, telegram_on, post, mailoutbox):
    post.answers = [FakeResponse(500, {"ok": False})]

    result = channels.send("Tema", "Tekstas")

    assert result["email"] == "sent"
    assert result["telegram"].startswith("error:")
    assert len(mailoutbox) == 1


def test_channels_argument_picks_channels(email_on, telegram_on, post, mailoutbox):
    assert channels.send("Tema", "Tekstas", channels=["email"]) == {"email": "sent"}
    assert post.calls == []


def test_a_channel_that_is_not_configured_is_an_error_not_an_attempt(post, mailoutbox):
    assert channels.send("Tema", "Tekstas", channels=["email", "telegram", "fax"]) == {
        "email": "error: not configured",
        "telegram": "error: not configured",
        "fax": "error: unknown channel",
    }
    assert post.calls == [] and mailoutbox == []


def test_nothing_configured_sends_nothing(post, mailoutbox):
    assert channels.send("Tema", "Tekstas") == {}
    assert post.calls == [] and mailoutbox == []
