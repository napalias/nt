"""The one place that delivers a message to the owner: e-mail and Telegram.

    from apps.listings import channels
    channels.configured_channels()            # ["email", "telegram"]
    channels.send("Subject", "Plain text")    # {"email": "sent", "telegram": "sent"}

Used by the daily digest, the instant alerts and the scrapers' needs-attention queue. The
interface is deliberately small and stable: `configured_channels()`, `send()`, `deliver()`,
`scrub()` and the two channel names.

Rules this module keeps:

- `send()` never raises for a delivery failure. Each channel answers "sent" or
  "error: <short reason>", and one channel failing never stops the other.
- `deliver()` is `send()` with the detail a multi-item message needs: how much of the text
  arrived (`Delivery.delivered`). Telegram posts a long text in parts, and when a later part
  fails the earlier ones have already arrived; the digest and the alerts record only the
  items in those, so a retry neither repeats them nor drops the rest.
- The Telegram bot token is part of the Bot API URL, so it is scrubbed from every error text
  and from the log lines `urllib3` writes. Nothing here puts it in a message, a log line or a
  return value. Settings are read at call time, never at import time.
- E-mail goes through Django's mail API (SMTP settings come from the environment; with the
  defaults mail only reaches the local Mailpit inbox).

Configuration (settings, from the environment): NOTIFY_EMAIL (one address or several,
comma-separated), TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID, DIGEST_CHANNELS (comma-separated
names that narrow the list), TELEGRAM_TIMEOUT_S, EMAIL_TIMEOUT (read by Django's SMTP backend).
"""

from __future__ import annotations

import html as html_lib
import logging
from collections.abc import Iterable
from dataclasses import dataclass

import requests
from django.conf import settings
from django.core.mail import EmailMultiAlternatives

logger = logging.getLogger(__name__)

EMAIL = "email"
TELEGRAM = "telegram"
ALL_CHANNELS = (EMAIL, TELEGRAM)

TELEGRAM_API = "https://api.telegram.org/bot{token}/sendMessage"
# Telegram refuses a message over 4096 characters (counted after entity parsing).
TELEGRAM_LIMIT = 4096
_MAX_REASON = 200
_REDACTED = "[hidden]"


# --- Secrets ----------------------------------------------------------------------------------


def _secrets() -> list[str]:
    """Every secret value that must never reach a log line or an error text. Read at call
    time. Longest first, so a secret that contains another is replaced whole."""
    values = [
        getattr(settings, "TELEGRAM_BOT_TOKEN", ""),
        getattr(settings, "EMAIL_HOST_PASSWORD", ""),
    ]
    return sorted({v for v in values if v}, key=len, reverse=True)


def scrub(text: object) -> str:
    """`text` as a string with the bot token (and the SMTP password) replaced. Use it on any
    text that came from a library or a remote service before it is stored or shown."""
    result = str(text)
    for secret in _secrets():
        result = result.replace(secret, _REDACTED)
    return result


class _ScrubLogFilter(logging.Filter):
    """urllib3 logs `POST /bot<token>/sendMessage` at DEBUG. Scrub the token from such
    records, so turning on debug logging never prints it."""

    def filter(self, record: logging.LogRecord) -> bool:
        if not _secrets():
            return True
        record.msg = scrub(record.getMessage()) if record.args else scrub(record.msg)
        record.args = ()
        return True


logging.getLogger("urllib3.connectionpool").addFilter(_ScrubLogFilter())


def _reason(exc: BaseException) -> str:
    """A short, scrubbed one-line reason for an exception."""
    text = " ".join(scrub(exc).split())
    if len(text) > _MAX_REASON:
        text = text[: _MAX_REASON - 1] + "…"
    return f"{type(exc).__name__}: {text}" if text else type(exc).__name__


# --- Which channels are set up ---------------------------------------------------------------


def _split(value: object) -> list[str]:
    if isinstance(value, str):
        value = value.split(",")
    return [item.strip() for item in (value or []) if str(item).strip()]


def email_recipients() -> list[str]:
    """The addresses in NOTIFY_EMAIL: one, or several separated by commas."""
    return _split(getattr(settings, "NOTIFY_EMAIL", ""))


def _is_configured(channel: str) -> bool:
    if channel == EMAIL:
        return bool(_split(getattr(settings, "NOTIFY_EMAIL", "")))
    if channel == TELEGRAM:
        return bool(
            getattr(settings, "TELEGRAM_BOT_TOKEN", "")
            and getattr(settings, "TELEGRAM_CHAT_ID", "")
        )
    return False


def configured_channels() -> list[str]:
    """The channels that can deliver now: "email" when NOTIFY_EMAIL is set, "telegram" when
    both TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID are. DIGEST_CHANNELS, when not empty, narrows
    the list to the names it holds (a name that is not configured stays out)."""
    channels = [name for name in ALL_CHANNELS if _is_configured(name)]
    wanted = {name.lower() for name in _split(getattr(settings, "DIGEST_CHANNELS", []))}
    if wanted:
        channels = [name for name in channels if name in wanted]
    return channels


# --- Delivery ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class Delivery:
    """How one message went on one channel.

    `delivered` is how many characters of the plain text reached the owner, always at the end
    of a whole line: len(text) when all of it did, 0 when nothing did. E-mail is all or
    nothing; Telegram posts a long text in parts, so a failure on a later part leaves the
    earlier parts delivered. A caller that put several items in one message (the digest, an
    instant alert) can tell which of them arrived: those that end within `delivered`.

    `error` is "" when every part was confirmed. `unconfirmed` is the one case nobody can
    know: Telegram took a part but its answer never came (a read timeout). That part is
    counted in `delivered`, so a retry never posts it again, and nothing after it is tried."""

    delivered: int
    error: str = ""
    unconfirmed: bool = False

    @property
    def outcome(self) -> str:
        """The `send()` answer: "sent" only when everything was confirmed."""
        return "sent" if not self.error else f"error: {self.error}"


class _Stopped(Exception):
    """A Telegram message stopped after `delivered` characters of its text."""

    def __init__(self, reason: str, delivered: int, *, unconfirmed: bool = False):
        super().__init__(reason)
        self.reason = reason
        self.delivered = delivered
        self.unconfirmed = unconfirmed


def send(
    subject: str,
    text: str,
    *,
    html: str | None = None,
    channels: Iterable[str] | None = None,
) -> dict[str, str]:
    """Deliver one message to each channel and say how it went, per channel: "sent" or
    "error: <short reason>". Never raises for a delivery failure.

    `text` is plain text. E-mail carries it (plus `html` as the alternative part when given);
    Telegram shows the subject in bold above the text, escaped, and splits a long message on
    line boundaries. `channels` None means every configured channel; a name that is not
    configured answers "error: not configured" without trying anything. A message that
    arrived only in part is an error here; `deliver()` says how much of it arrived."""
    return {
        name: delivery.outcome
        for name, delivery in deliver(subject, text, html=html, channels=channels).items()
    }


def deliver(
    subject: str,
    text: str,
    *,
    html: str | None = None,
    channels: Iterable[str] | None = None,
) -> dict[str, Delivery]:
    """`send()`, answering per channel with a `Delivery`: how much of `text` arrived and why
    the rest did not. Never raises for a delivery failure."""
    names = configured_channels() if channels is None else list(dict.fromkeys(channels))
    result: dict[str, Delivery] = {}
    for name in names:
        if name not in ALL_CHANNELS:
            result[name] = Delivery(delivered=0, error="unknown channel")
        elif not _is_configured(name):
            result[name] = Delivery(delivered=0, error="not configured")
        else:
            result[name] = _deliver_one(name, subject, text, html)
    return result


def _deliver_one(name: str, subject: str, text: str, html: str | None) -> Delivery:
    try:
        if name == EMAIL:
            _send_email(subject, text, html)
        else:
            _send_telegram(subject, text)
    except _Stopped as stop:
        delivery = Delivery(stop.delivered, stop.reason, stop.unconfirmed)
    except Exception as exc:  # delivery must never take the caller down
        delivery = Delivery(delivered=0, error=_reason(exc))
    else:
        return Delivery(delivered=len(text))
    logger.warning("Could not deliver to %s: %s", name, delivery.error)
    return delivery


def _send_email(subject: str, text: str, html: str | None) -> None:
    recipients = _split(settings.NOTIFY_EMAIL)
    message = EmailMultiAlternatives(
        subject=subject.replace("\n", " "),
        body=text,
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=recipients,
    )
    if html:
        message.attach_alternative(html, "text/html")
    message.send(fail_silently=False)


def _send_telegram(subject: str, text: str) -> None:
    """Post the parts in order. Raises `_Stopped` at the first part that fails, saying how
    much of `text` the parts before it (or, after a read timeout, up to it) carried."""
    token = settings.TELEGRAM_BOT_TOKEN
    url = TELEGRAM_API.format(token=token)
    plan = _telegram_plan(subject, text)
    delivered = 0
    for number, (part, done) in enumerate(plan, start=1):
        where = f" (part {number} of {len(plan)})" if len(plan) > 1 else ""
        payload = {
            "chat_id": settings.TELEGRAM_CHAT_ID,
            "text": part,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        timeout = getattr(settings, "TELEGRAM_TIMEOUT_S", 10)
        try:
            response = requests.post(url, json=payload, timeout=timeout)
        except requests.exceptions.ReadTimeout as exc:
            # Sent, but no answer: Telegram may well show it. Count it as arrived, so a retry
            # never posts it twice, and stop: the connection is not to be trusted now.
            raise _Stopped(_reason(exc) + where, done, unconfirmed=True) from exc
        except Exception as exc:
            raise _Stopped(_reason(exc) + where, delivered) from exc
        problem = _telegram_problem(response)
        if problem:
            raise _Stopped(_reason(RuntimeError(f"{problem}{where}")), delivered)
        delivered = done


def _telegram_problem(response: requests.Response) -> str:
    """ "" when Telegram accepted the message, else a short description without secrets."""
    try:
        body = response.json()
    except ValueError:
        body = None
    if response.status_code == 200 and isinstance(body, dict) and body.get("ok"):
        return ""
    description = body.get("description", "") if isinstance(body, dict) else ""
    return f"Telegram answered {response.status_code}" + (f": {description}" if description else "")


# --- Telegram message building -----------------------------------------------------------------


def _escape(text: str) -> str:
    """Telegram's HTML mode needs only &, < and > escaped."""
    return html_lib.escape(text, quote=False)


def telegram_parts(subject: str, text: str, limit: int = TELEGRAM_LIMIT) -> list[str]:
    """The messages to post: HTML, subject in bold, each at most `limit` characters.

    Lines are packed whole into a part, and a part ends at a blank line whenever the block
    after it fits in a part of its own. A single line longer than `limit` is cut into pieces
    first, before escaping, so an entity such as `&amp;` is never cut in half. The limit is
    checked on the escaped text, which is the safe side (Telegram counts after parsing)."""
    return [part for part, _ in _telegram_plan(subject, text, limit)]


def _telegram_plan(subject: str, text: str, limit: int = TELEGRAM_LIMIT) -> list[tuple[str, int]]:
    """The parts of `telegram_parts`, each with how many characters of `text` are complete
    once it and every part before it have arrived. A line cut into pieces is complete only
    with its last piece; the last part completes the whole text (blank lines at the end are
    not posted, and nothing is lost with them)."""
    subject = subject.strip()[:300]
    # (escaped line, characters of `text` complete once this line has arrived)
    lines: list[tuple[str, int]] = []
    if subject:
        lines += [(f"<b>{_escape(subject)}</b>", 0), ("", 0)]
    offset = 0
    for raw in text.splitlines(keepends=True):
        pieces = _cut(raw.splitlines()[0], limit)
        end = offset + len(raw)
        lines += [
            (_escape(piece), end if number == len(pieces) else offset)
            for number, piece in enumerate(pieces, start=1)
        ]
        offset = end

    # Blocks end at a blank line (one ad of a digest is one block). A block that fits in a
    # part is never split over two, so an ad arrives, or does not, as a whole.
    blocks: list[list[tuple[str, int]]] = [[]]
    for line, line_done in lines:
        blocks[-1].append((line, line_done))
        if line == "":
            blocks.append([])

    parts: list[tuple[str, int]] = []
    current, done = "", 0
    for block in blocks:
        if not block:
            continue
        joined = "\n".join(line for line, _ in block)
        candidate = joined if not current else f"{current}\n{joined}"
        if len(candidate) <= limit:
            current, done = candidate, block[-1][1]
            continue
        if len(joined) <= limit:
            if current:
                parts.append((current, done))
            current, done = joined, block[-1][1]
            continue
        for line, line_done in block:  # a block longer than a part: line by line
            candidate = line if not current else f"{current}\n{line}"
            if len(candidate) <= limit:
                current, done = candidate, line_done
                continue
            if current:
                parts.append((current, done))
            current, done = line, line_done
    if current.strip():
        parts.append((current, done))
    if not parts:
        return [("(empty)", len(text))]
    parts[-1] = (parts[-1][0], len(text))
    return parts


def _cut(line: str, limit: int) -> list[str]:
    """Pieces of a raw line whose escaped length stays within `limit`. `&` grows to five
    characters when escaped, the worst case, so pieces are cut at limit // 5 characters."""
    if len(_escape(line)) <= limit:
        return [line]
    size = max(limit // 5, 1)
    return [line[i : i + size] for i in range(0, len(line), size)]
