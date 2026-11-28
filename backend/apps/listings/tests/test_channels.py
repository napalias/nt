"""apps/listings/channels.py: e-mail through Django's test mail backend, Telegram through a
mocked `requests.post`. No test reaches Telegram or an SMTP server."""

from __future__ import annotations

import logging
import smtplib
import socket
import time

import pytest
import requests
from django.core.mail import EmailMultiAlternatives, get_connection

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


def test_a_part_ends_between_blocks_when_the_block_fits():
    """Blocks are separated by blank lines (an ad in the digest). A block that fits in one
    part is never split over two, so each ad arrives, or does not, as a whole."""
    blocks = [f"{i}. Skelbimas\n" + "\n".join("z" * 90 for _ in range(4)) for i in range(40)]
    text = "\n\n".join(blocks) + "\n"

    parts = channels.telegram_parts("Tema", text)

    assert len(parts) > 1
    assert all(len(part) <= channels.TELEGRAM_LIMIT for part in parts)
    for part in parts:
        body = part.removeprefix("<b>Tema</b>\n\n").strip("\n")
        assert all(block in blocks for block in body.split("\n\n"))
    assert "\n".join(parts).count("Skelbimas") == 40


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


# --- deliver(): how much of the text arrived ---------------------------------------------------


def _numbered(count: int, width: int = 100) -> str:
    return "\n".join(f"{i:03d} " + "y" * width for i in range(count)) + "\n"


def test_deliver_says_all_of_it_arrived(email_on, telegram_on, post, mailoutbox):
    text = _numbered(90)  # three Telegram parts

    result = channels.deliver("Tema", text)

    assert result["email"] == channels.Delivery(delivered=len(text))
    assert result["telegram"] == channels.Delivery(delivered=len(text))
    assert result["telegram"].outcome == "sent"
    assert len(post.calls) == 3


def test_deliver_counts_the_parts_before_a_failed_one(telegram_on, post):
    text = _numbered(90)
    post.answers = [FakeResponse(), FakeResponse(500, {"ok": False, "description": "Oops"})]

    delivery = channels.deliver("Tema", text)["telegram"]

    assert len(post.calls) == 2  # nothing is tried after the failed part
    arrived = text[: delivery.delivered]
    assert 0 < delivery.delivered < len(text)
    assert arrived.endswith("\n")  # always a whole line
    first_part_lines = [line for line in post.texts[0].split("\n") if line[:3].isdigit()]
    assert arrived.splitlines() == first_part_lines
    assert "Oops" in delivery.error and "part 2 of 3" in delivery.error
    assert delivery.unconfirmed is False
    assert delivery.outcome == f"error: {delivery.error}"


def test_deliver_counts_nothing_when_the_first_part_fails(telegram_on, post):
    post.answers = [requests.ConnectionError("no route")]

    delivery = channels.deliver("Tema", _numbered(90))["telegram"]

    assert delivery.delivered == 0
    assert "no route" in delivery.error
    assert len(post.calls) == 1


def test_a_read_timeout_counts_the_part_as_arrived_and_stops(telegram_on, post):
    """Telegram may have shown a part whose answer never came. Counting it as arrived means a
    retry never posts it again; the delivery says it was not confirmed."""
    text = _numbered(90)
    post.answers = [FakeResponse(), requests.exceptions.ReadTimeout("read timed out")]

    delivery = channels.deliver("Tema", text)["telegram"]

    assert len(post.calls) == 2  # the third part is not tried
    second_part_lines = [line for line in post.texts[1].split("\n") if line[:3].isdigit()]
    assert text[: delivery.delivered].splitlines()[-1] == second_part_lines[-1]
    assert delivery.unconfirmed is True
    assert "ReadTimeout" in delivery.error and "part 2 of 3" in delivery.error


def test_a_read_timeout_on_the_only_part_counts_it_but_send_still_says_error(telegram_on, post):
    post.answers = [requests.exceptions.ReadTimeout("read timed out")]

    delivery = channels.deliver("Tema", "Tekstas\n")["telegram"]

    assert delivery.delivered == len("Tekstas\n") and delivery.unconfirmed
    post.answers = [requests.exceptions.ReadTimeout("read timed out")]
    assert channels.send("Tema", "Tekstas")["telegram"] == "error: ReadTimeout: read timed out"


def test_a_connect_timeout_counts_nothing(telegram_on, post):
    post.answers = [requests.exceptions.ConnectTimeout("connect timed out")]

    delivery = channels.deliver("Tema", "Tekstas\n")["telegram"]

    assert delivery.delivered == 0 and not delivery.unconfirmed


def test_a_cut_line_counts_only_when_all_its_pieces_arrived(telegram_on, post):
    long_line = "&" * 10_000  # cut into several parts
    text = f"pradžia\n{long_line}\npabaiga\n"
    post.answers = [FakeResponse(), FakeResponse(500, {"ok": False})]

    delivery = channels.deliver("", text)["telegram"]

    assert text[: delivery.delivered] == "pradžia\n"


def test_trailing_blank_lines_count_as_arrived(telegram_on, post):
    text = "Tekstas\n\n\n"

    assert channels.deliver("Tema", text)["telegram"].delivered == len(text)


def test_a_failed_email_counts_nothing(email_on, monkeypatch):
    def smtp_down(self, fail_silently=False):
        raise smtplib.SMTPException("down")

    monkeypatch.setattr(EmailMultiAlternatives, "send", smtp_down)

    delivery = channels.deliver("Tema", "Tekstas\n")["email"]

    assert delivery == channels.Delivery(delivered=0, error="SMTPException: down")


def test_deliver_reports_unconfigured_and_unknown_channels(post, mailoutbox):
    result = channels.deliver("Tema", "Tekstas", channels=["email", "fax"])

    assert result["email"] == channels.Delivery(delivered=0, error="not configured")
    assert result["fax"] == channels.Delivery(delivered=0, error="unknown channel")
    assert post.calls == [] and mailoutbox == []


def test_the_parts_are_the_same_as_before(telegram_on, post):
    """`telegram_parts` is what `deliver` posts, part for part."""
    text = _numbered(90)

    channels.deliver("Tema & co", text)

    assert post.texts == channels.telegram_parts("Tema & co", text)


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


def test_an_smtp_connection_has_a_timeout_from_settings(settings):
    """Django's own default EMAIL_TIMEOUT is None: a server that stalls after the connect would
    block a send, and the crawl or the locks around it, without limit."""
    assert isinstance(settings.EMAIL_TIMEOUT, int) and settings.EMAIL_TIMEOUT > 0

    settings.EMAIL_TIMEOUT = 7
    connection = get_connection("django.core.mail.backends.smtp.EmailBackend")

    assert connection.timeout == 7


def test_a_mail_server_that_never_answers_is_an_error_within_the_timeout(settings, email_on):
    """A local socket that accepts and never speaks stands in for a stalled server (no SMTP
    server is reached): the send gives up after EMAIL_TIMEOUT and reports it."""
    settings.EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
    settings.EMAIL_TIMEOUT = 1
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as silent:
        silent.bind(("127.0.0.1", 0))
        silent.listen(1)
        settings.EMAIL_HOST, settings.EMAIL_PORT = silent.getsockname()
        settings.EMAIL_USE_TLS = False

        started = time.monotonic()
        result = channels.send("Tema", "Tekstas", channels=["email"])
        took = time.monotonic() - started

    assert result["email"].startswith("error: ")
    assert "timed out" in result["email"]
    assert took < 5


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
