"""Perceptual photo hashes (dHash) for cross-source matching.

A photo is fetched once, decoded in memory, reduced to a 64-bit difference hash and thrown
away: it is never written to disk (CLAUDE.md: link photos, never re-host). Two portals that
show the same photo, re-encoded, resized or lightly watermarked, give hashes a few bits apart
(fuzzy.matching_photos).

Every photo leaves a ListingPhotoHash row (rows are updated, never deleted):
- a hash; or
- a permanent error (404, 410, not an image, too large, disallowed by robots.txt, a refused
  address): never fetched again; or
- a passing error ("transient N: ...": a timeout, a connection error, 429, 408, 5xx): tried
  again on a later run, at least DEDUP_PHOTO_RETRY_AFTER_HOURS after the last try, and given
  up for good ("gave up after N tries: ...") at DEDUP_PHOTO_MAX_ATTEMPTS.
A host whose robots.txt cannot be read leaves no row at all: its photos wait for the next run
without spending a try (a whole network outage looks like that).

Only public addresses: photo addresses come from ad pages, which anyone can write. The
fetcher never connects to a loopback, private, link-local, multicast, reserved or otherwise
non-public address (refusal_reason). The check that decides runs at connect time on the
address the socket is opened to (PublicOnlyAdapter): the name is resolved once there, every
answer is checked, and the socket goes to that checked address, so a name that resolves to a
public address for the first look and to a private one later (DNS rebinding) is still
refused. An up-front check of each hop gives the clear reason and keeps robots.txt and the
pacer from ever asking such a host. No proxy is used (trust_env is off).

Redirects are followed by hand, at most DEDUP_PHOTO_MAX_REDIRECTS hops, http and https only.
Each hop is a host in its own right: its robots.txt is read and obeyed, and the pacer keeps
requests to it at least DEDUP_PHOTO_HOST_DELAY_S apart (never under 3 s). Each fetch has a
timeout, a body deadline and a byte cap. No browser, no fingerprinting, one plain user agent.
"""

from __future__ import annotations

import io
import ipaddress
import logging
import re
import socket
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Protocol
from urllib.parse import SplitResult, urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import requests
from django.conf import settings
from django.db.models import Exists, OuterRef, Q
from django.utils import timezone
from PIL import Image, UnidentifiedImageError
from requests.adapters import HTTPAdapter
from urllib3.connection import HTTPConnection, HTTPSConnection
from urllib3.connectionpool import HTTPConnectionPool, HTTPSConnectionPool
from urllib3.exceptions import ConnectTimeoutError, NameResolutionError, NewConnectionError
from urllib3.util.connection import create_connection

from apps.listings.models import Listing, ListingPhotoHash

logger = logging.getLogger(__name__)

USER_AGENT = "Mozilla/5.0 (compatible; NTBot/1.0)"
ROBOTS_AGENT = "NTBot"
MIN_HOST_DELAY_S = 3.0
ERROR_MAX_LENGTH = 100  # ListingPhotoHash.error
_CHUNK_BYTES = 64 * 1024
_SCHEMES = ("http", "https")
_DEFAULT_PORTS = {"http": 80, "https": 443}
_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
# A passing failure's row: "transient <tries so far>: <reason>".
TRANSIENT_PREFIX = "transient "
_TRANSIENT_ROW = re.compile(r"^transient (\d+): (.*)$", re.DOTALL)
# NAT64 (RFC 6052) embeds an IPv4 address in its last 32 bits.
_NAT64 = ipaddress.ip_network("64:ff9b::/96")


class PhotoError(Exception):
    """The photo cannot be hashed, for good. The message is stored on the row."""


class TransientPhotoError(PhotoError):
    """A passing failure (timeout, connection error, 429, 408, 5xx): try again later."""


class DisallowedByRobots(PhotoError):
    """robots.txt of one hop's host disallows the address."""


class HostUnavailable(Exception):
    """The first host's robots.txt or name could not be read: try it again next run."""


class AddressRefused(Exception):
    """The address is not a public one, so it is never connected to. Permanent for the photo.

    Deliberately not an OSError or a requests exception: urllib3 and requests pass it through
    unchanged, so it cannot be mistaken for a passing connection error."""


# --- Only public addresses ---


def refusal_reason(address: str) -> str | None:
    """Why an IP address must not be connected to, or None for a public one."""
    ip = ipaddress.ip_address(address.split("%", 1)[0])  # drop an IPv6 zone ("fe80::1%eth0")
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:  # ::ffff:127.0.0.1 is 127.0.0.1
            return refusal_reason(str(ip.ipv4_mapped))
        if ip in _NAT64 and refusal_reason(str(ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF))):
            return "reserved"
    if ip.is_unspecified:
        return "unspecified"
    if ip.is_loopback:
        return "loopback"
    if ip.is_link_local:
        return "link-local"
    if getattr(ip, "is_site_local", False):  # fec0::/10: deprecated, yet "global" to ipaddress
        return "site-local"
    if ip.is_multicast:  # 224.0.1.0/24 and ff0e::/16 count as "global" in ipaddress
        return "multicast"
    if ip.is_reserved:
        return "reserved"
    if ip.is_private:
        return "private"
    if not ip.is_global:  # 100.64.0.0/10 (carrier-grade NAT) and the like
        return "not public"
    return None


def public_address(host: str, port: int) -> str:
    """Resolve `host` and return the address to connect to. Every answer must be public: a
    name with one private answer among public ones is refused, since the connection could be
    steered to it. Raises AddressRefused, or socket.gaierror when the name does not resolve."""
    answers = socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM)
    addresses: list[str] = []
    for *_, sockaddr in answers:
        address = str(sockaddr[0])
        if address not in addresses:
            addresses.append(address)
    if not addresses:
        raise socket.gaierror(socket.EAI_NONAME, f"no address for {host}")
    for address in addresses:
        reason = refusal_reason(address)
        if reason is not None:
            raise AddressRefused(f"refused: {reason} address {address}")
    return addresses[0]


def _public_socket(conn: HTTPConnection) -> socket.socket:
    """HTTPConnection._new_conn with the address check: resolve once, check every answer,
    open the socket to the checked address. The connection keeps the name, so the Host
    header, TLS SNI and the certificate check still use it."""
    if conn.proxy is not None or conn._tunnel_host is not None:
        raise AddressRefused("refused: proxy")
    try:
        address = public_address(conn._dns_host, conn.port)
    except socket.gaierror as exc:
        raise NameResolutionError(conn.host, conn, exc) from exc
    try:
        return create_connection(
            (address, conn.port),
            conn.timeout,
            source_address=conn.source_address,
            socket_options=conn.socket_options,
        )
    except TimeoutError as exc:
        raise ConnectTimeoutError(
            conn, f"Connection to {conn.host} timed out. (connect timeout={conn.timeout})"
        ) from exc
    except OSError as exc:
        raise NewConnectionError(conn, f"Failed to establish a new connection: {exc}") from exc


class _PublicOnlyHTTPConnection(HTTPConnection):
    def _new_conn(self) -> socket.socket:
        return _public_socket(self)


class _PublicOnlyHTTPSConnection(HTTPSConnection):
    def _new_conn(self) -> socket.socket:
        return _public_socket(self)


class _PublicOnlyHTTPPool(HTTPConnectionPool):
    ConnectionCls = _PublicOnlyHTTPConnection


class _PublicOnlyHTTPSPool(HTTPSConnectionPool):
    ConnectionCls = _PublicOnlyHTTPSConnection


class PublicOnlyAdapter(HTTPAdapter):
    """A requests adapter whose every connection goes through _public_socket."""

    def init_poolmanager(self, *args: Any, **kwargs: Any) -> None:
        super().init_poolmanager(*args, **kwargs)
        self.poolmanager.pool_classes_by_scheme = {
            "http": _PublicOnlyHTTPPool,
            "https": _PublicOnlyHTTPSPool,
        }

    def proxy_manager_for(self, proxy: str, **proxy_kwargs: Any) -> Any:
        raise AddressRefused("refused: proxy")


def public_session() -> requests.Session:
    """The one session the photo fetcher uses: public addresses only, no proxy from the
    environment, no retries inside urllib3 (a failed photo is retried on a later run)."""
    session = requests.Session()
    session.trust_env = False
    adapter = PublicOnlyAdapter(max_retries=0)
    session.mount("http://", adapter)
    session.mount("https://", adapter)
    return session


class _Session(Protocol):
    def get(self, url: str, **kwargs: Any) -> Any: ...


# --- Pacing and robots.txt ---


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


@dataclass
class _Fetcher:
    """What every request of one run shares."""

    session: _Session
    pacer: HostPacer
    timeout_s: float
    max_bytes: int
    max_redirects: int


def _pacer_key(parts: SplitResult) -> str:
    """The pacer's name for a host: its lower-case name, whatever the port, scheme or
    credentials in the address, so no spelling of one host skips the wait."""
    return parts.hostname or parts.netloc.lower()


def _origin(parts: SplitResult) -> str:
    """scheme://host[:port] with no credentials: the robots.txt key (RFC 9309: one file per
    scheme, host and port)."""
    scheme = parts.scheme.lower()
    host = parts.hostname or ""
    if ":" in host:
        host = f"[{host}]"
    port = parts.port
    if port and port != _DEFAULT_PORTS.get(scheme):
        host = f"{host}:{port}"
    return f"{scheme}://{host}"


class RobotsCache:
    """robots.txt per origin, read once per run through the pacer and the address check."""

    def __init__(self, fetcher: _Fetcher) -> None:
        self._fetcher = fetcher
        self._parsers: dict[str, RobotFileParser | AddressRefused | None] = {}

    def allowed(self, url: str) -> bool:
        """Raises HostUnavailable (try next run) or AddressRefused (the host is refused)."""
        parts = urlsplit(url)
        origin = _origin(parts)
        if origin not in self._parsers:
            self._parsers[origin] = self._load(origin)
        parser = self._parsers[origin]
        if parser is None:
            raise HostUnavailable(_pacer_key(parts))
        if isinstance(parser, AddressRefused):
            raise parser
        return parser.can_fetch(ROBOTS_AGENT, url)

    def _load(self, origin: str) -> RobotFileParser | AddressRefused | None:
        parser = RobotFileParser()
        host = origin
        try:
            reply, final_host = _open(
                self._fetcher, f"{origin}/robots.txt", robots=None, accept="text/plain"
            )
        except AddressRefused as exc:
            logger.warning("robots.txt of %s leads to a refused address (%s)", host, exc)
            return exc
        except (HostUnavailable, TransientPhotoError) as exc:
            logger.warning("robots.txt of %s unreadable (%s): its photos wait", host, exc)
            return None
        except PhotoError as exc:
            # Too many redirects or a redirect off http(s): RFC 9309 treats an unreachable
            # robots.txt like a missing one.
            logger.warning("robots.txt of %s unusable (%s): no rules", host, exc)
            parser.allow_all = True
            return parser
        try:
            # The usual robots rules: 401/403 = everything disallowed, other 4xx = no rules,
            # 5xx = try again later.
            status = reply.status_code
            if status in (401, 403):
                parser.disallow_all = True
            elif 400 <= status < 500:
                parser.allow_all = True
            elif status >= 500:
                logger.warning("robots.txt of %s answered %s: its photos wait", host, status)
                return None
            elif status != 200:
                parser.allow_all = True  # a 3xx with no Location, a 204: no rules given
            else:
                body = _read_body(reply, self._fetcher.max_bytes, self._fetcher.timeout_s)
                parser.parse(body.decode(reply.encoding or "utf-8", "replace").splitlines())
        except TransientPhotoError as exc:
            logger.warning("robots.txt of %s cut off (%s): its photos wait", host, exc)
            return None
        except PhotoError:
            parser.allow_all = True  # over the size cap: treated as no rules
        finally:
            reply.close()
            self._fetcher.pacer.done(final_host)
        return parser


# --- Fetching, hop by hop ---


def _request_failure(exc: requests.RequestException) -> PhotoError:
    """A requests exception as a photo error: a timeout or a broken connection passes, an
    address requests cannot use does not."""
    message = f"fetch failed: {type(exc).__name__}"
    if isinstance(exc, requests.Timeout | requests.ConnectionError):
        return TransientPhotoError(message)
    return PhotoError(message)


def _open(
    fetcher: _Fetcher, url: str, *, robots: RobotsCache | None, accept: str
) -> tuple[Any, str]:
    """GET `url`, following redirects one checked hop at a time. Returns the open final reply
    and its host; the caller reads it, closes it and calls `fetcher.pacer.done(host)`.

    Each hop: http(s) only, a public address, its own robots.txt (when `robots` is given) and
    its own place in the pacer. On the first hop an unknown name or an unreadable robots.txt
    is HostUnavailable (nothing recorded); on a later hop it is a passing failure."""
    headers = {"User-Agent": USER_AGENT, "Accept": accept}
    for hop in range(fetcher.max_redirects + 1):
        parts = urlsplit(url)
        scheme = parts.scheme.lower()
        if scheme not in _SCHEMES:
            raise PhotoError(f"refused: scheme {scheme[:20] or 'none'}")
        try:
            port = parts.port or _DEFAULT_PORTS[scheme]
        except ValueError as exc:
            raise PhotoError("invalid url") from exc
        if not parts.hostname:
            raise PhotoError("invalid url")
        try:
            public_address(parts.hostname, port)  # the clear reason; the connection rechecks
        except socket.gaierror as exc:
            if hop == 0:
                raise HostUnavailable(_pacer_key(parts)) from exc
            raise TransientPhotoError("name not resolved") from exc
        if robots is not None:
            try:
                if not robots.allowed(url):
                    raise DisallowedByRobots("disallowed by robots.txt")
            except HostUnavailable:
                if hop == 0:
                    raise
                raise TransientPhotoError("robots.txt unreadable") from None

        host = _pacer_key(parts)
        fetcher.pacer.wait(host)
        try:
            reply = fetcher.session.get(
                url,
                timeout=fetcher.timeout_s,
                stream=True,
                allow_redirects=False,
                headers=headers,
            )
        except requests.RequestException as exc:
            fetcher.pacer.done(host)
            raise _request_failure(exc) from exc
        except BaseException:
            fetcher.pacer.done(host)
            raise
        location = (
            reply.headers.get("Location") if reply.status_code in _REDIRECT_STATUSES else None
        )
        if not location:
            return reply, host
        reply.close()
        fetcher.pacer.done(host)
        url = urljoin(url, location)
    raise PhotoError(f"too many redirects (over {fetcher.max_redirects})")


def _read_body(reply: Any, max_bytes: int, timeout_s: float) -> bytes:
    """The reply body into memory, under the byte cap and a deadline."""
    declared = str(reply.headers.get("Content-Length", ""))
    if declared.isdigit() and int(declared) > max_bytes:
        raise PhotoError("image over the size cap")
    deadline = time.monotonic() + timeout_s
    body = bytearray()
    try:
        for chunk in reply.iter_content(_CHUNK_BYTES):
            body.extend(chunk)
            if len(body) > max_bytes:
                raise PhotoError("image over the size cap")
            if time.monotonic() > deadline:
                raise TransientPhotoError("timeout")
    except requests.RequestException as exc:
        raise _request_failure(exc) from exc
    return bytes(body)


def fetch_image(url: str, fetcher: _Fetcher, robots: RobotsCache) -> bytes:
    """GET a photo into memory. Raises PhotoError (permanent), TransientPhotoError,
    DisallowedByRobots, AddressRefused or HostUnavailable."""
    reply, host = _open(fetcher, url, robots=robots, accept="image/*")
    try:
        status = reply.status_code
        if status != 200:
            if status in (408, 429) or status >= 500:
                raise TransientPhotoError(f"http {status}")
            raise PhotoError(f"http {status}")
        content_type = reply.headers.get("Content-Type", "")
        if content_type and not content_type.lower().startswith("image/"):
            raise PhotoError(f"not an image: {content_type[:40]}")
        return _read_body(reply, fetcher.max_bytes, fetcher.timeout_s)
    finally:
        reply.close()
        fetcher.pacer.done(host)


# --- Hashing ---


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


@dataclass
class HashReport:
    listings: int = 0
    hashed: int = 0
    failed: int = 0
    disallowed: int = 0
    # Photos that failed for a passing reason this run and will be tried again.
    retry_later: int = 0
    deferred_hosts: list[str] = field(default_factory=list)
    errors: dict[str, int] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "listings": self.listings,
            "hashed": self.hashed,
            "failed": self.failed,
            "disallowed": self.disallowed,
            "retry_later": self.retry_later,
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


def _retry_before() -> datetime:
    return timezone.now() - timedelta(hours=settings.DEDUP_PHOTO_RETRY_AFTER_HOURS)


def _tries(row: ListingPhotoHash | None) -> int:
    """Passing failures so far: 0 for no row, -1 for a final row (hash or permanent)."""
    if row is None:
        return 0
    match = _TRANSIENT_ROW.match(row.error)
    return int(match.group(1)) if match else -1


def listings_to_hash(limit: int):
    """Active listings with photo URLs that have no hash rows yet, newest first, then the ones
    with a passing failure due for another try."""
    rows = ListingPhotoHash.objects.filter(listing=OuterRef("pk"))
    due = rows.filter(error__startswith=TRANSIENT_PREFIX, fetched_at__lte=_retry_before())
    return (
        Listing.objects.filter(is_active=True)
        .exclude(photo_urls=[])
        .annotate(has_rows=Exists(rows), retry_due=Exists(due))
        .filter(Q(has_rows=False) | Q(retry_due=True))
        .order_by("has_rows", "-first_seen_at", "-pk")[:limit]
    )


def hash_listing_photos(
    limit: int,
    *,
    clock: Callable[[], float] | None = None,
    sleep: Callable[[float], None] | None = None,
    session: _Session | None = None,
) -> HashReport:
    """Hash the first few photos of up to `limit` listings: new ones first, then passing
    failures due for another try. `session` is for tests; a run uses public_session()."""
    own_session = public_session() if session is None else None
    fetcher = _Fetcher(
        session=session if session is not None else own_session,
        pacer=HostPacer(settings.DEDUP_PHOTO_HOST_DELAY_S, clock=clock, sleep=sleep),
        timeout_s=settings.DEDUP_PHOTO_TIMEOUT_S,
        max_bytes=settings.DEDUP_PHOTO_MAX_BYTES,
        max_redirects=max(settings.DEDUP_PHOTO_MAX_REDIRECTS, 0),
    )
    robots = RobotsCache(fetcher)
    per_listing = settings.DEDUP_PHOTOS_PER_LISTING
    max_attempts = max(settings.DEDUP_PHOTO_MAX_ATTEMPTS, 1)
    retry_before = _retry_before()
    report = HashReport()

    try:
        for listing in listings_to_hash(limit):
            report.listings += 1
            known = {row.url: row for row in listing.photo_hashes.all()}
            new_rows: list[ListingPhotoHash] = []
            for url in _photo_urls(listing, per_listing):
                row = known.get(url)
                tries = _tries(row)
                if tries < 0 or (row is not None and row.fetched_at > retry_before):
                    continue  # final, or tried too recently
                result = _hash_one(url, fetcher, robots, report)
                if result is None:
                    continue  # the host waits for the next run
                dhash, error, passing = result
                if passing:
                    error = _passing_error(error, tries + 1, max_attempts, report)
                if row is None:
                    new_rows.append(
                        ListingPhotoHash(listing=listing, url=url[:1000], dhash=dhash, error=error)
                    )
                else:
                    row.dhash, row.error, row.fetched_at = dhash, error, timezone.now()
                    row.save(update_fields=["dhash", "error", "fetched_at"])
            ListingPhotoHash.objects.bulk_create(new_rows, ignore_conflicts=True)
    finally:
        if own_session is not None:
            own_session.close()

    logger.info("Photo hashes: %s", report.as_dict())
    return report


def _hash_one(
    url: str, fetcher: _Fetcher, robots: RobotsCache, report: HashReport
) -> tuple[str, str, bool] | None:
    """(dhash, error, passing) for one photo, or None when its host must wait for next run.
    A permanent error is counted here; a passing one by _passing_error."""
    parts = urlsplit(url)
    if parts.scheme not in _SCHEMES or not parts.netloc or len(url) > 1000:
        return "", _count_error("invalid url", report), False
    try:
        data = fetch_image(url, fetcher, robots)
        digest = dhash_bytes(data)
    except HostUnavailable:
        report.deferred_hosts.append(_pacer_key(parts))
        return None
    except AddressRefused as exc:
        return "", _count_error(str(exc), report), False
    except DisallowedByRobots as exc:
        report.disallowed += 1
        return "", _count_error(str(exc), report), False
    except TransientPhotoError as exc:
        return "", str(exc), True
    except PhotoError as exc:
        return "", _count_error(str(exc), report), False
    report.hashed += 1
    return digest, "", False


def _passing_error(reason: str, tries: int, max_attempts: int, report: HashReport) -> str:
    """The row text of a passing failure: another try later, or given up at the cap."""
    if tries >= max_attempts:
        return _count_error(f"gave up after {tries} tries: {reason}", report)
    report.retry_later += 1
    return f"{TRANSIENT_PREFIX}{tries}: {reason}"[:ERROR_MAX_LENGTH]


def _count_error(message: str, report: HashReport) -> str:
    """Count a permanent error and return its stored text."""
    message = message[:ERROR_MAX_LENGTH] or "error"
    report.failed += 1
    kind = message.split(":")[0]
    report.errors[kind] = report.errors.get(kind, 0) + 1
    return message
