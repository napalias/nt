"""The one place that delivers a message to the owner: e-mail and Telegram.

    from apps.listings import channels
    channels.configured_channels()            # ["email", "telegram"]
    channels.send("Subject", "Plain text")    # {"email": "sent", "telegram": "sent"}

Used by the daily digest and, later, by the scrapers' needs-attention queue. The interface is
deliberately small and stable: `configured_channels()`, `send()`, `scrub()` and the two
channel names.

Rules this module keeps:

- `send()` never raises for a delivery failure. Each channel answers "sent" or
  "error: <short reason>", and one channel failing never stops the other.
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
    configured answers "error: not configured" without trying anything."""
    names = configured_channels() if channels is None else list(dict.fromkeys(channels))
    result: dict[str, str] = {}
    for name in names:
        if name not in ALL_CHANNELS:
            result[name] = "error: unknown channel"
        elif not _is_configured(name):
            result[name] = "error: not configured"
        else:
            sender = _send_email if name == EMAIL else _send_telegram
            try:
                sender(subject, text, html)
            except Exception as exc:  # delivery must never take the caller down
                result[name] = f"error: {_reason(exc)}"
                logger.warning("Could not deliver to %s: %s", name, _reason(exc))
            else:
                result[name] = "sent"
    return result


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


def _send_telegram(subject: str, text: str, html: str | None) -> None:
    token = settings.TELEGRAM_BOT_TOKEN
    url = TELEGRAM_API.format(token=token)
    parts = telegram_parts(subject, text)
    for number, part in enumerate(parts, start=1):
        payload = {
            "chat_id": settings.TELEGRAM_CHAT_ID,
            "text": part,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        timeout = getattr(settings, "TELEGRAM_TIMEOUT_S", 10)
        response = requests.post(url, json=payload, timeout=timeout)
        problem = _telegram_problem(response)
        if problem:
            where = f" (part {number} of {len(parts)})" if len(parts) > 1 else ""
            raise RuntimeError(f"{problem}{where}")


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

    Lines are packed whole into a part. A single line longer than `limit` is cut into pieces
    first, before escaping, so an entity such as `&amp;` is never cut in half. The limit is
    checked on the escaped text, which is the safe side (Telegram counts after parsing)."""
    subject = subject.strip()[:300]
    lines: list[str] = []
    if subject:
        lines += [f"<b>{_escape(subject)}</b>", ""]
    for raw in text.splitlines():
        lines += [_escape(piece) for piece in _cut(raw, limit)]

    parts: list[str] = []
    current = ""
    for line in lines:
        candidate = line if not current else f"{current}\n{line}"
        if len(candidate) <= limit:
            current = candidate
            continue
        if current:
            parts.append(current)
        current = line
    if current.strip():
        parts.append(current)
    return parts or ["(empty)"]


def _cut(line: str, limit: int) -> list[str]:
    """Pieces of a raw line whose escaped length stays within `limit`. `&` grows to five
    characters when escaped, the worst case, so pieces are cut at limit // 5 characters."""
    if len(_escape(line)) <= limit:
        return [line]
    size = max(limit // 5, 1)
    return [line[i : i + size] for i in range(0, len(line), size)]
