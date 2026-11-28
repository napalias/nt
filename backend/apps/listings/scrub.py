"""Strip contact data from scraped listings. Pure Python, no Django imports.

CLAUDE.md rule 6: phone numbers and contact info are never stored. Used by the scrapers'
ScrubPipeline (at ingest) and by the listings data migration (existing rows), so the same
rules apply to both. Every function is idempotent: scrubbing scrubbed data changes nothing.
"""

from __future__ import annotations

import json
import re
from typing import Any

# A key is contact data if its lowercased name contains any of these.
CONTACT_KEY_PARTS = (
    "contact",
    "seller",
    "phone",
    "telephone",
    "telefon",
    "mobile",
    "mobil",
    "email",
    "e-mail",
    "e_mail",
    "kontakt",
    "pardav",  # pardavėjas = seller
)
# Short keys that would be too loose as substrings ("tel" is inside "hotel").
CONTACT_KEYS_EXACT = {"tel", "tel.", "mob", "mob.", "agent", "owner", "advertiser"}

# Lithuanian numbers: +370 / 00370 / bare 370 followed by 8 digits, or national 8 xxx xxxxx.
# Separators (space - . parentheses) may sit between any two digits.
_SEP = r"[\s\-.()]*"
_PHONE_PATTERNS = (
    # +370 or 00370; the digit tail is optional so a truncated "+370" never survives
    rf"(?<!\d)(?:\+\s*|00\s*)370(?:{_SEP}\d){{0,8}}",
    # 370 without the plus, only when a full 8-digit tail follows
    rf"(?<![\d+])370(?:{_SEP}\d){{8}}(?!\d)",
    # national format: 8 then 8 more digits (8 6xx xxxxx, 8 5 xxx xxxx, 861234567)
    rf"(?<![\d.,+])8(?:{_SEP}\d){{8}}(?!\d)",
    # a national 8 or 0 typed before the international prefix ("8+37060000000",
    # "0+37060000000": stored ads): only with the plus and a full 8-digit tail, so
    # "8 370 000 Eur" or "8+370 m2" stay
    rf"(?<![\d.,+])[08]\s*\+\s*370(?:{_SEP}\d){{8}}(?!\d)",
    # a mobile typed with 0 for the national 8 ("060000000"-shaped, stored ads): 06 then
    # exactly 7 more digits, 9 in all, so cadastre numbers and prices stay
    rf"(?<![\d.,+])06(?:{_SEP}\d){{7}}(?!\d)",
)
# An optional "tel.:" style label is removed with the number it introduced. The tail is
# ``\s*(?::\s*)?`` and not ``\s*:?\s*``: two blank runs around an optional colon can split one
# long run of blanks n ways, which is quadratic when no number follows the label.
_LABEL = r"(?:\b(?:tel|mob|telefonas|tel\.?\s*nr|kontaktai|kreiptis)\b\.?\s*(?::\s*)?)?"
PHONE_RE = re.compile(
    _LABEL + "(?:" + "|".join(f"(?:{p})" for p in _PHONE_PATTERNS) + ")", re.IGNORECASE
)
# Local part, optional blank, "@", optional blank, dotted domain.
_EMAIL_CORE = r"[\w.+\-]+\s?@\s?[\w\-]+(?:\.[\w\-]+)+"
# The bare core retried the long local part from every character of a long word, so a line of
# 200 kB without an "@" cost n^2/2 steps. The lookbehind lets a match start only at the start of
# a run of local-part characters, the one start that can succeed when any can.
# A match can end on a character that is also a local-part character ("+", or a "." that no
# domain label follows); the bare core then began its next match right there, mid-run. The
# trailing group does the same, so sub("") removes exactly what the bare core removed.
EMAIL_RE = re.compile(rf"(?<![\w.+\-]){_EMAIL_CORE}(?:[.+][\w.+\-]*\s?@\s?[\w\-]+(?:\.[\w\-]+)+)*")

MAX_RAW_DATA_BYTES = 20_000
TRUNCATED_KEY = "_truncated_keys"


def scrub_text(text: str | None) -> str:
    """Remove phone numbers and email addresses from free text."""
    if not text:
        return text or ""
    cleaned = PHONE_RE.sub("", text)
    cleaned = EMAIL_RE.sub("", cleaned)
    if cleaned == text:
        return text
    # tidy the gaps the removals left, without touching line breaks
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    cleaned = re.sub(r"[ \t]+([,.;:!?])", r"\1", cleaned)
    cleaned = re.sub(r"[ \t]+$", "", cleaned, flags=re.MULTILINE)
    cleaned = re.sub(r"^[ \t]*[,;:]\s*", "", cleaned, flags=re.MULTILINE)
    return cleaned.strip()


def is_contact_key(key: Any) -> bool:
    name = str(key).lower().strip()
    return name in CONTACT_KEYS_EXACT or any(part in name for part in CONTACT_KEY_PARTS)


def scrub_value(value: Any) -> Any:
    """Recursively drop contact keys and scrub every string inside a JSON-like value."""
    if isinstance(value, dict):
        return {k: scrub_value(v) for k, v in value.items() if not is_contact_key(k)}
    if isinstance(value, list):
        return [scrub_value(v) for v in value]
    if isinstance(value, str):
        return scrub_text(value)
    return value


def _size(value: Any) -> int:
    return len(json.dumps(value, ensure_ascii=False, default=str).encode())


def cap_size(data: dict, max_bytes: int = MAX_RAW_DATA_BYTES) -> dict:
    """Drop the largest top-level keys until the JSON fits in max_bytes.

    The dropped key names are kept under ``_truncated_keys`` so the loss is visible.
    Every value is serialised once: re-serialising the whole dict per dropped key was
    quadratic in the number of keys. A JSON object is ``{`` + items joined by ``, `` + ``}``,
    so its size is the sum of its item sizes plus a fixed overhead.
    """
    if _size(data) <= max_bytes:
        return data
    kept = dict(data)
    dropped = list(kept.pop(TRUNCATED_KEY, []))
    value_size = {key: _size(value) for key, value in kept.items()}
    # an item is '"key": value'; _size({key: None}) is '{"key": null}', hence the 6
    item_size = {key: _size({key: None}) - 6 + value_size[key] for key in kept}
    items_total = sum(item_size.values())
    count = len(kept)
    trunc_key_size = _size({TRUNCATED_KEY: None}) - 6
    dropped_total = sum(_size(name) for name in dropped)

    def total() -> int:
        names = 2 + dropped_total + 2 * max(len(dropped) - 1, 0)  # '[' names joined by ', ' ']'
        return 2 + items_total + trunc_key_size + names + 2 * count  # count + 1 items

    # largest first; the stable sort keeps insertion order among equals, like max() did
    for key in sorted(kept, key=lambda k: -value_size[k]):
        if total() <= max_bytes:
            break
        kept.pop(key)
        items_total -= item_size[key]
        count -= 1
        dropped.append(str(key))
        dropped_total += _size(str(key))
    kept[TRUNCATED_KEY] = dropped
    return kept


def scrub_raw_data(data: Any, max_bytes: int = MAX_RAW_DATA_BYTES) -> dict:
    """Contact keys removed, phones/emails scrubbed from values, size capped."""
    if not isinstance(data, dict):
        return {}
    return cap_size(scrub_value(data), max_bytes)
