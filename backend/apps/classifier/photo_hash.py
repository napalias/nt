"""Perceptual photo hashes (dHash) for cross-source matching.

A photo is fetched once, decoded in memory, reduced to a 64-bit difference hash and thrown
away: it is never written to disk (CLAUDE.md: link photos, never re-host). Two portals that
show the same photo, re-encoded, resized or lightly watermarked, give hashes a few bits apart
(fuzzy.matching_photos). A photo that cannot be hashed leaves a ListingPhotoHash row with
`error` set, so it is not fetched again.

Politeness: robots.txt of each photo host is read first and obeyed; requests to one host are
at least DEDUP_PHOTO_HOST_DELAY_S apart (never under 3 s); each fetch has a timeout, a total
deadline and a byte cap. No browser, no fingerprinting, one plain user agent.
"""

from __future__ import annotations

import io
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import requests
from django.conf import settings
from PIL import Image, UnidentifiedImageError

from apps.listings.models import Listing, ListingPhotoHash

logger = logging.getLogger(__name__)

USER_AGENT = "Mozilla/5.0 (compatible; NTBot/1.0)"
ROBOTS_AGENT = "NTBot"
MIN_HOST_DELAY_S = 3.0
ERROR_MAX_LENGTH = 100
_CHUNK_BYTES = 64 * 1024


class PhotoError(Exception):
    """The photo could not be fetched or hashed. The message is stored on the row."""


class HostUnavailable(Exception):
    """The host's robots.txt could not be read: try the host again next run."""


def dhash_image(image: Image.Image) -> str:
    """64-bit difference hash: shrink to 9x8 grey, compare each pixel with its right-hand
    neighbour. 16 lower-case hex characters."""
    grey = image.convert("L").resize((9, 8), Image.Resampling.LANCZOS)
    pixels = grey.tobytes()
    bits = 0
    for row in range(8):
        for col in range(8):
            left = pixels[row * 9 + col]
            right = pixels[row * 9 + col + 1]
            bits = (bits << 1) | (1 if left > right else 0)
    return f"{bits:016x}"


def dhash_bytes(data: bytes) -> str:
    """dHash of an encoded image held in memory."""
    try:
        with Image.open(io.BytesIO(data)) as image:
            image.draft("L", (64, 64))  # JPEG: decode at a fraction of the size, much faster
            image.load()
            return dhash_image(image)
    except Image.DecompressionBombError as exc:
        raise PhotoError("image too large to decode") from exc
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise PhotoError(f"not a readable image: {type(exc).__name__}") from exc


def fetch_image(url: str, *, timeout_s: float, max_bytes: int) -> bytes:
    """GET `url` into memory. Raises PhotoError on any HTTP, size, type or time problem."""
    deadline = time.monotonic() + timeout_s
    try:
        with requests.get(
            url,
            timeout=timeout_s,
            stream=True,
            allow_redirects=True,
            headers={"User-Agent": USER_AGENT, "Accept": "image/*"},
        ) as reply:
            if reply.status_code != 200:
                raise PhotoError(f"http {reply.status_code}")
            content_type = reply.headers.get("Content-Type", "")
            if content_type and not content_type.lower().startswith("image/"):
                raise PhotoError(f"not an image: {content_type[:40]}")
            declared = reply.headers.get("Content-Length", "")
            if declared.isdigit() and int(declared) > max_bytes:
                raise PhotoError("image over the size cap")
            body = bytearray()
            for chunk in reply.iter_content(_CHUNK_BYTES):
                body.extend(chunk)
                if len(body) > max_bytes:
                    raise PhotoError("image over the size cap")
                if time.monotonic() > deadline:
                    raise PhotoError("timeout")
            return bytes(body)
    except requests.RequestException as exc:
        raise PhotoError(f"fetch failed: {type(exc).__name__}") from exc


class HostPacer:
    """Keeps requests to one host at least `delay_s` apart."""

    def __init__(
        self,
        delay_s: float,
        *,
        clock: Callable[[], float] | None = None,
        sleep: Callable[[float], None] | None = None,
    ) -> None:
        self.delay_s = max(delay_s, MIN_HOST_DELAY_S)
        self._clock = clock or time.monotonic  # resolved per run, so tests can patch time
        self._sleep = sleep or time.sleep
        self._last: dict[str, float] = {}

    def wait(self, host: str) -> None:
        last = self._last.get(host)
        if last is not None:
            remaining = self.delay_s - (self._clock() - last)
            if remaining > 0:
                self._sleep(remaining)

    def done(self, host: str) -> None:
        self._last[host] = self._clock()


class RobotsCache:
    """robots.txt per host, read once per run through the pacer."""

    def __init__(self, pacer: HostPacer, timeout_s: float) -> None:
        self._pacer = pacer
        self._timeout_s = timeout_s
        self._parsers: dict[str, RobotFileParser | None] = {}

    def allowed(self, url: str) -> bool:
        parts = urlsplit(url)
        host = parts.netloc
        if host not in self._parsers:
            self._parsers[host] = self._load(parts.scheme, host)
        parser = self._parsers[host]
        if parser is None:
            raise HostUnavailable(host)
        return parser.can_fetch(ROBOTS_AGENT, url)

    def _load(self, scheme: str, host: str) -> RobotFileParser | None:
        parser = RobotFileParser()
        self._pacer.wait(host)
        try:
            reply = requests.get(
                f"{scheme}://{host}/robots.txt",
                timeout=self._timeout_s,
                headers={"User-Agent": USER_AGENT},
            )
        except requests.RequestException as exc:
            logger.warning("robots.txt of %s unreadable (%s): its photos wait", host, exc)
            return None
        finally:
            self._pacer.done(host)
        # The usual robots rules: 401/403 = everything disallowed, other 4xx = no rules,
        # 5xx = try again later.
        if reply.status_code in (401, 403):
            parser.disallow_all = True
        elif 400 <= reply.status_code < 500:
            parser.allow_all = True
        elif reply.status_code >= 500:
            logger.warning("robots.txt of %s answered %s: its photos wait", host, reply.status_code)
            return None
        else:
            parser.parse(reply.text.splitlines())
        return parser


@dataclass
class HashReport:
    listings: int = 0
    hashed: int = 0
    failed: int = 0
    disallowed: int = 0
    deferred_hosts: list[str] = field(default_factory=list)
    errors: dict[str, int] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "listings": self.listings,
            "hashed": self.hashed,
            "failed": self.failed,
            "disallowed": self.disallowed,
            "deferred_hosts": sorted(set(self.deferred_hosts)),
            "errors": self.errors,
        }


def _photo_urls(listing: Listing, per_listing: int) -> list[str]:
    """The listing's first `per_listing` distinct photo URLs, as stored."""
    urls: list[str] = []
    for url in listing.photo_urls if isinstance(listing.photo_urls, list) else []:
        if isinstance(url, str) and url.strip() and url.strip() not in urls:
            urls.append(url.strip())
        if len(urls) >= per_listing:
            break
    return urls


def listings_to_hash(limit: int):
    """Active listings with photo URLs and no hash rows yet, newest first."""
    return (
        Listing.objects.filter(is_active=True, photo_hashes__isnull=True)
        .exclude(photo_urls=[])
        .order_by("-first_seen_at", "-pk")[:limit]
    )


def hash_listing_photos(
    limit: int,
    *,
    clock: Callable[[], float] | None = None,
    sleep: Callable[[float], None] | None = None,
) -> HashReport:
    """Hash the first few photos of up to `limit` listings that have none hashed yet."""
    per_listing = settings.DEDUP_PHOTOS_PER_LISTING
    timeout_s = settings.DEDUP_PHOTO_TIMEOUT_S
    max_bytes = settings.DEDUP_PHOTO_MAX_BYTES
    pacer = HostPacer(settings.DEDUP_PHOTO_HOST_DELAY_S, clock=clock, sleep=sleep)
    robots = RobotsCache(pacer, timeout_s)
    report = HashReport()

    for listing in listings_to_hash(limit):
        report.listings += 1
        rows: list[ListingPhotoHash] = []
        for url in _photo_urls(listing, per_listing):
            row = _hash_one(url, pacer, robots, timeout_s, max_bytes, report)
            if row is not None:
                row.listing = listing
                rows.append(row)
        ListingPhotoHash.objects.bulk_create(rows, ignore_conflicts=True)

    logger.info("Photo hashes: %s", report.as_dict())
    return report


def _hash_one(
    url: str,
    pacer: HostPacer,
    robots: RobotsCache,
    timeout_s: float,
    max_bytes: int,
    report: HashReport,
) -> ListingPhotoHash | None:
    """A row for one photo (hash or error), or None when its host must wait for next run."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc or len(url) > 1000:
        return _error_row(url[:1000], "invalid url", report)
    try:
        if not robots.allowed(url):
            report.disallowed += 1
            return _error_row(url, "disallowed by robots.txt", report)
    except HostUnavailable:
        report.deferred_hosts.append(parts.netloc)
        return None

    pacer.wait(parts.netloc)
    try:
        data = fetch_image(url, timeout_s=timeout_s, max_bytes=max_bytes)
    except PhotoError as exc:
        return _error_row(url, str(exc), report)
    finally:
        pacer.done(parts.netloc)

    try:
        digest = dhash_bytes(data)
    except PhotoError as exc:
        return _error_row(url, str(exc), report)
    report.hashed += 1
    return ListingPhotoHash(url=url, dhash=digest)


def _error_row(url: str, message: str, report: HashReport) -> ListingPhotoHash:
    message = message[:ERROR_MAX_LENGTH] or "error"
    report.failed += 1
    kind = message.split(":")[0]
    report.errors[kind] = report.errors.get(kind, 0) + 1
    return ListingPhotoHash(url=url, error=message)
