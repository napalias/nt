"""Photo hashing (apps/classifier/photo_hash.py). HTTP and DNS are always faked: no test
fetches a real image or robots.txt, and no test asks a real name server (the `dns` fixture
answers every lookup). The connection guard tests run the real requests/urllib3 stack over an
in-process socket pair."""

from __future__ import annotations

import io
import socket
import threading
from datetime import timedelta
from unittest.mock import patch

import pytest
import requests
from django.contrib.gis.geos import Point
from django.utils import timezone
from model_bakery import baker
from PIL import Image, ImageDraw

from apps.classifier import photo_hash
from apps.classifier.fuzzy import hamming
from apps.classifier.photo_hash import dhash_bytes, dhash_image, hash_listing_photos
from apps.classifier.tasks import hash_listing_photos as hash_task
from apps.listings.models import Listing, ListingPhotoHash

HOST = "https://img.example.test"
PUBLIC_IP = "93.184.216.34"


class FakeDNS:
    """socket.getaddrinfo stand-in. A name not in `table` answers PUBLIC_IP; an IP literal
    answers itself; a name in `missing` fails like NXDOMAIN. A list of lists answers each
    lookup of that name with the next entry (the last one repeats): DNS rebinding."""

    def __init__(self):
        self.table: dict[str, list] = {}
        self.missing: set[str] = set()
        self.lookups: list[str] = []
        self._served: dict[str, int] = {}

    def __call__(self, host, port, family=0, type=0, proto=0, flags=0):
        host = host.decode() if isinstance(host, bytes) else host
        self.lookups.append(host)
        if host in self.missing:
            raise socket.gaierror(socket.EAI_NONAME, "Name or service not known")
        try:
            photo_hash.ipaddress.ip_address(host)
            answers = [host]
        except ValueError:
            entry = self.table.get(host, [PUBLIC_IP])
            if entry and isinstance(entry[0], list):
                served = self._served.get(host, 0)
                self._served[host] = served + 1
                answers = entry[min(served, len(entry) - 1)]
            else:
                answers = entry
        port = int(port or 0)
        result = []
        for address in answers:
            if ":" in address:
                result.append((socket.AF_INET6, socket.SOCK_STREAM, 6, "", (address, port, 0, 0)))
            else:
                result.append((socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, port)))
        return result


@pytest.fixture(autouse=True)
def dns():
    fake = FakeDNS()
    with patch.object(photo_hash.socket, "getaddrinfo", side_effect=fake):
        yield fake


def _scene(width: int = 320, height: int = 240) -> Image.Image:
    """A photo-like test picture: blocks of different greys, so the hash is not flat."""
    image = Image.new("RGB", (width, height), (200, 200, 200))
    draw = ImageDraw.Draw(image)
    w, h = width / 8, height / 6
    shades = [30, 220, 90, 160, 60, 250, 120, 10]
    for i, shade in enumerate(shades):
        x = int(i * w)
        draw.rectangle([x, int(h), x + int(w), int(h * (2 + i % 4))], fill=(shade, shade, 80))
    draw.ellipse([int(w * 2), int(h * 3), int(w * 5), int(h * 5.5)], fill=(40, 120, 200))
    return image


def _encoded(image: Image.Image, fmt: str = "JPEG", **kwargs) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format=fmt, **kwargs)
    return buffer.getvalue()


JPEG = _encoded(_scene())


class FakeReply:
    def __init__(self, status=200, body=b"", headers=None, text=""):
        self.status_code = status
        self._body = body or text.encode()
        self.headers = {"Content-Type": "image/jpeg", **(headers or {})}
        self.encoding = None
        self.closed = False

    def iter_content(self, size):
        for start in range(0, len(self._body), size):
            yield self._body[start : start + size]

    def close(self):
        self.closed = True


def redirect(location: str, status: int = 302) -> FakeReply:
    return FakeReply(status, headers={"Location": location, "Content-Type": "text/html"})


class FakeWeb:
    """requests.Session stand-in: robots.txt and images by URL, every call recorded.

    `robots` is the robots.txt of every host, unless `robots_by_host` names the host. A
    value in `images` may be a list: each request of that URL gets the next item (the last
    one repeats)."""

    def __init__(
        self,
        robots="User-agent: *\nAllow: /\n",
        images=None,
        robots_error=None,
        robots_by_host=None,
    ):
        self.robots = robots
        self.robots_error = robots_error
        self.robots_by_host = robots_by_host or {}
        self.images = images or {}
        self.calls: list[tuple[str, dict]] = []
        self._served: dict[str, int] = {}

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        if url.endswith("/robots.txt"):
            if self.robots_error:
                raise self.robots_error
            robots = self.robots_by_host.get(photo_hash.urlsplit(url).netloc, self.robots)
            if isinstance(robots, FakeReply):
                return robots
            if isinstance(robots, int):
                return FakeReply(robots, text="")
            return FakeReply(200, text=robots, headers={"Content-Type": "text/plain"})
        reply = self.images.get(url, FakeReply(200, JPEG))
        if isinstance(reply, list):
            served = self._served.get(url, 0)
            self._served[url] = served + 1
            reply = reply[min(served, len(reply) - 1)]
        if isinstance(reply, Exception):
            raise reply
        return reply

    def image_calls(self):
        return [url for url, _ in self.calls if not url.endswith("/robots.txt")]

    def robots_calls(self):
        return [url for url, _ in self.calls if url.endswith("/robots.txt")]

    def close(self):
        self.closed = True


class Clock:
    """A clock that only moves when the code sleeps."""

    def __init__(self):
        self.now = 1000.0
        self.sleeps: list[float] = []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


def _listing(urls, **kwargs):
    defaults = {
        "photo_urls": urls,
        "is_active": True,
        "location": Point(21.242, 55.8835, srid=4326),
        "property_type": Listing.PropertyType.HOUSE,
    }
    defaults.update(kwargs)
    return baker.make(Listing, **defaults)


def _run(web: FakeWeb, limit=10, clock: Clock | None = None):
    clock = clock or Clock()
    return hash_listing_photos(limit, clock=clock, sleep=clock.sleep, session=web)


def _age_rows(hours: float) -> None:
    """Move every photo row's last try `hours` into the past (the retry window)."""
    ListingPhotoHash.objects.update(fetched_at=timezone.now() - timedelta(hours=hours))


class TestDhash:
    def test_left_to_right_brighter_is_all_zero_bits(self):
        gradient = Image.linear_gradient("L").rotate(90, expand=True)  # dark left, bright right
        assert dhash_image(gradient.transpose(Image.Transpose.FLIP_LEFT_RIGHT)) == "f" * 16
        assert dhash_image(gradient) == "0" * 16

    def test_sixteen_hex_characters(self):
        digest = dhash_bytes(JPEG)
        assert len(digest) == 16
        int(digest, 16)

    def test_resized_and_reencoded_copy_is_near_identical(self):
        original = int(dhash_bytes(_encoded(_scene(), "PNG")), 16)
        copy = int(dhash_bytes(_encoded(_scene().resize((160, 120)), quality=60)), 16)
        assert hamming(original, copy) <= 4

    def test_another_picture_is_far_away(self):
        other = _scene().transpose(Image.Transpose.FLIP_TOP_BOTTOM)
        assert hamming(int(dhash_bytes(JPEG), 16), int(dhash_bytes(_encoded(other)), 16)) > 4

    def test_garbage_is_a_photo_error(self):
        with pytest.raises(photo_hash.PhotoError):
            dhash_bytes(b"<html>not an image</html>")


@pytest.mark.django_db
class TestHashListingPhotos:
    def test_first_photos_are_hashed_and_stored(self, settings):
        settings.DEDUP_PHOTOS_PER_LISTING = 4
        urls = [f"{HOST}/p{i}.jpg" for i in range(6)]
        listing = _listing(urls)
        web = FakeWeb()

        report = _run(web)

        rows = ListingPhotoHash.objects.filter(listing=listing).order_by("url")
        assert [r.url for r in rows] == urls[:4]
        assert all(len(r.dhash) == 16 and r.error == "" for r in rows)
        assert web.image_calls() == urls[:4]
        assert (report.listings, report.hashed, report.failed) == (1, 4, 0)

    def test_requests_to_one_host_are_three_seconds_apart(self, settings):
        settings.DEDUP_PHOTO_HOST_DELAY_S = 1.0  # never under the 3 s floor
        _listing([f"{HOST}/p{i}.jpg" for i in range(3)])
        clock = Clock()

        _run(FakeWeb(), clock=clock)

        # robots.txt, then three photos: three waits of 3 s.
        assert clock.sleeps == [3.0, 3.0, 3.0]

    def test_timeout_and_user_agent_are_sent(self, settings):
        settings.DEDUP_PHOTO_TIMEOUT_S = 10.0
        _listing([f"{HOST}/p.jpg"])
        web = FakeWeb()

        _run(web)

        url, kwargs = web.calls[-1]
        assert kwargs["timeout"] == 10.0
        assert kwargs["stream"] is True
        assert "NTBot" in kwargs["headers"]["User-Agent"]
        # Redirects are followed by hand, one checked hop at a time, for robots.txt too.
        assert all(kw["allow_redirects"] is False for _, kw in web.calls)

    def test_a_failed_photo_gets_an_error_row_and_is_not_fetched_again(self):
        listing = _listing([f"{HOST}/gone.jpg", f"{HOST}/ok.jpg"])
        web = FakeWeb(images={f"{HOST}/gone.jpg": FakeReply(404)})

        report = _run(web)
        _run(web)

        gone = ListingPhotoHash.objects.get(listing=listing, url=f"{HOST}/gone.jpg")
        assert (gone.dhash, gone.error) == ("", "http 404")
        assert web.image_calls().count(f"{HOST}/gone.jpg") == 1
        assert report.errors == {"http 404": 1}

    @pytest.mark.parametrize(
        ("reply", "error"),
        [
            (FakeReply(200, b"<html/>", {"Content-Type": "text/html"}), "not an image: text/html"),
            (FakeReply(200, JPEG, {"Content-Length": "999999999"}), "image over the size cap"),
            (FakeReply(200, b"x" * 2_000), "image over the size cap"),
            (FakeReply(200, b"not really a jpeg"), "not a readable image"),
            (FakeReply(410), "http 410"),
            (FakeReply(403), "http 403"),
        ],
    )
    def test_bad_photos_are_recorded(self, settings, reply, error):
        settings.DEDUP_PHOTO_MAX_BYTES = 1_000
        listing = _listing([f"{HOST}/bad.jpg"])

        _run(FakeWeb(images={f"{HOST}/bad.jpg": reply}))

        assert ListingPhotoHash.objects.get(listing=listing).error.startswith(error)

    def test_robots_txt_is_obeyed(self):
        listing = _listing([f"{HOST}/private/p.jpg"])
        web = FakeWeb(robots="User-agent: *\nDisallow: /private/\n")

        report = _run(web)

        assert web.image_calls() == []
        assert ListingPhotoHash.objects.get(listing=listing).error == "disallowed by robots.txt"
        assert report.disallowed == 1

    def test_robots_403_disallows_everything(self):
        _listing([f"{HOST}/p.jpg"])
        web = FakeWeb(robots=403)

        _run(web)

        assert web.image_calls() == []

    def test_missing_robots_txt_allows_everything(self):
        _listing([f"{HOST}/p.jpg"])
        web = FakeWeb(robots=404)

        _run(web)

        assert web.image_calls() == [f"{HOST}/p.jpg"]

    def test_unreadable_robots_txt_defers_the_host(self):
        listing = _listing([f"{HOST}/p.jpg"])
        web = FakeWeb(robots_error=requests.ConnectionError("down"))

        report = _run(web)

        assert web.image_calls() == []
        assert not ListingPhotoHash.objects.filter(listing=listing).exists()  # retried later
        assert report.deferred_hosts == ["img.example.test"]

    def test_robots_txt_is_read_once_per_host(self):
        _listing([f"{HOST}/a.jpg"])
        _listing([f"{HOST}/b.jpg"])
        web = FakeWeb()

        _run(web)

        assert [u for u, _ in web.calls if u.endswith("robots.txt")] == [f"{HOST}/robots.txt"]

    def test_an_invalid_url_is_recorded_without_a_request(self):
        listing = _listing(["not a url"])
        web = FakeWeb()

        _run(web)

        assert web.calls == []
        assert ListingPhotoHash.objects.get(listing=listing).error == "invalid url"

    def test_only_active_listings_with_photos_and_no_hashes(self):
        _listing([f"{HOST}/inactive.jpg"], is_active=False)
        _listing([])
        done = _listing([f"{HOST}/done.jpg"])
        ListingPhotoHash.objects.create(listing=done, url=f"{HOST}/done.jpg", dhash="0" * 16)
        todo = _listing([f"{HOST}/todo.jpg"])
        web = FakeWeb()

        report = _run(web)

        assert web.image_calls() == [f"{HOST}/todo.jpg"]
        assert report.listings == 1
        assert ListingPhotoHash.objects.filter(listing=todo).count() == 1

    def test_the_limit_caps_the_batch(self):
        for i in range(3):
            _listing([f"{HOST}/{i}.jpg"])

        assert _run(FakeWeb(), limit=2).listings == 2

    def test_the_celery_task_returns_the_report(self):
        _listing([f"{HOST}/p.jpg"])
        web = FakeWeb()
        with (
            patch.object(photo_hash, "public_session", return_value=web),
            patch.object(photo_hash.time, "sleep"),
        ):
            result = hash_task(limit=5)

        assert result["hashed"] == 1
        assert result["listings"] == 1

    def test_a_run_uses_the_public_only_session(self):
        session = photo_hash.public_session()
        try:
            assert session.trust_env is False  # no proxy from the environment
            assert isinstance(session.get_adapter("http://x.test/"), photo_hash.PublicOnlyAdapter)
            assert isinstance(session.get_adapter("https://x.test/"), photo_hash.PublicOnlyAdapter)
        finally:
            session.close()


REFUSED_ADDRESSES = [
    ("127.0.0.1", "loopback"),
    ("127.8.9.1", "loopback"),
    ("::1", "loopback"),
    ("10.0.0.5", "private"),
    ("172.17.0.1", "private"),  # the Docker host from a container
    ("192.168.1.1", "private"),  # the home router
    ("fd12:3456::1", "private"),
    ("169.254.169.254", "link-local"),
    ("fe80::1", "link-local"),
    ("fec0::1", "site-local"),  # the old IPv6 site-local range, which ipaddress calls global
    ("100.64.0.1", "not public"),  # carrier-grade NAT
    ("0.0.0.0", "unspecified"),
    ("::", "unspecified"),
    ("224.0.1.1", "multicast"),
    ("ff02::1", "multicast"),
    ("240.0.0.1", "reserved"),
    ("255.255.255.255", "reserved"),
    ("192.0.2.10", "private"),  # documentation range
    ("::ffff:127.0.0.1", "loopback"),  # IPv4-mapped IPv6
    ("::ffff:192.168.1.1", "private"),
    ("64:ff9b::7f00:1", "reserved"),  # NAT64 of 127.0.0.1
    ("2002:7f00:1::", "private"),  # 6to4 of 127.0.0.1
]


class TestPublicAddressPolicy:
    @pytest.mark.parametrize(("address", "kind"), REFUSED_ADDRESSES)
    def test_non_public_addresses_are_refused(self, address, kind):
        assert photo_hash.refusal_reason(address) == kind

    @pytest.mark.parametrize("address", [PUBLIC_IP, "2606:4700::1111", "::ffff:93.184.216.34"])
    def test_public_addresses_pass(self, address):
        assert photo_hash.refusal_reason(address) is None

    def test_a_name_with_one_private_answer_is_refused(self, dns):
        dns.table["mixed.example.test"] = [PUBLIC_IP, "10.1.2.3"]
        with pytest.raises(photo_hash.AddressRefused, match="private address 10.1.2.3"):
            photo_hash.public_address("mixed.example.test", 443)

    def test_a_public_name_gives_the_address_to_connect_to(self, dns):
        dns.table["cdn.example.test"] = [PUBLIC_IP]
        assert photo_hash.public_address("cdn.example.test", 443) == PUBLIC_IP


@pytest.mark.django_db
class TestOnlyPublicAddressesAreFetched:
    def test_a_private_address_is_refused_without_any_request(self):
        listing = _listing(["http://10.0.0.5/a.jpg"])
        web = FakeWeb()

        report = _run(web)

        assert web.calls == []  # not even robots.txt
        row = ListingPhotoHash.objects.get(listing=listing)
        assert (row.dhash, row.error) == ("", "refused: private address 10.0.0.5")
        assert report.errors == {"refused": 1}

    def test_a_name_that_resolves_to_a_private_address_is_refused(self, dns):
        dns.table["photos.evil.test"] = ["192.168.1.1"]
        listing = _listing(["https://photos.evil.test/a.jpg"])
        web = FakeWeb()

        _run(web)

        assert web.calls == []
        error = ListingPhotoHash.objects.get(listing=listing).error
        assert error == "refused: private address 192.168.1.1"

    def test_decimal_and_hex_spellings_of_loopback_are_refused(self, dns):
        # getaddrinfo reads these as 127.0.0.1; the check is on what the name resolves to.
        dns.table["2130706433"] = ["127.0.0.1"]
        dns.table["0x7f.1"] = ["127.0.0.1"]
        listing = _listing(["http://2130706433/a.jpg", "http://0x7f.1/b.jpg"])
        web = FakeWeb()

        _run(web)

        assert web.calls == []
        errors = {r.error for r in ListingPhotoHash.objects.filter(listing=listing)}
        assert errors == {"refused: loopback address 127.0.0.1"}

    def test_a_redirect_to_a_private_address_is_refused(self):
        listing = _listing([f"{HOST}/a.jpg"])
        web = FakeWeb(images={f"{HOST}/a.jpg": redirect("http://127.0.0.1:8000/api/x")})

        _run(web)

        assert web.image_calls() == [f"{HOST}/a.jpg"]
        assert web.robots_calls() == [f"{HOST}/robots.txt"]
        error = ListingPhotoHash.objects.get(listing=listing).error
        assert error == "refused: loopback address 127.0.0.1"

    def test_a_redirect_to_a_name_of_a_private_address_is_refused(self, dns):
        dns.table["router.lan"] = ["192.168.1.1"]
        listing = _listing([f"{HOST}/a.jpg"])
        web = FakeWeb(images={f"{HOST}/a.jpg": redirect("http://router.lan/reboot.cgi")})

        _run(web)

        assert web.image_calls() == [f"{HOST}/a.jpg"]
        error = ListingPhotoHash.objects.get(listing=listing).error
        assert error == "refused: private address 192.168.1.1"

    @pytest.mark.parametrize("location", ["ftp://img.example.test/a.jpg", "file:///etc/passwd"])
    def test_a_redirect_to_another_scheme_is_refused(self, location):
        listing = _listing([f"{HOST}/a.jpg"])
        web = FakeWeb(images={f"{HOST}/a.jpg": redirect(location)})

        _run(web)

        assert web.image_calls() == [f"{HOST}/a.jpg"]
        assert ListingPhotoHash.objects.get(listing=listing).error.startswith("refused: scheme")

    def test_a_redirect_to_another_host_reads_and_obeys_that_hosts_robots_txt(self):
        other = "https://cdn.other.test"
        listing = _listing([f"{HOST}/a.jpg"])
        web = FakeWeb(
            images={f"{HOST}/a.jpg": redirect(f"{other}/private/a.jpg")},
            robots_by_host={"cdn.other.test": "User-agent: *\nDisallow: /private/\n"},
        )

        report = _run(web)

        assert web.robots_calls() == [f"{HOST}/robots.txt", f"{other}/robots.txt"]
        assert web.image_calls() == [f"{HOST}/a.jpg"]  # the disallowed hop is never asked
        error = ListingPhotoHash.objects.get(listing=listing).error
        assert error == "disallowed by robots.txt"
        assert report.disallowed == 1

    def test_each_hop_is_paced_as_its_own_host(self):
        other = "https://cdn.other.test"
        _listing([f"{HOST}/a.jpg", f"{HOST}/b.jpg"])
        web = FakeWeb(
            images={
                f"{HOST}/a.jpg": redirect(f"{other}/a.jpg"),
                f"{HOST}/b.jpg": redirect(f"{other}/b.jpg"),
            }
        )
        clock = Clock()

        report = _run(web, clock=clock)

        assert report.hashed == 2
        # img robots, wait 3 s, img/a; cdn robots, wait 3 s, cdn/a; img/b needs no wait (cdn's
        # 3 s passed since img/a); cdn/b waits 3 s after cdn/a. With one pacer for the first
        # host only, cdn would have been asked three times with no wait at all.
        assert clock.sleeps == [3.0, 3.0, 3.0]
        assert web.image_calls() == [
            f"{HOST}/a.jpg",
            f"{other}/a.jpg",
            f"{HOST}/b.jpg",
            f"{other}/b.jpg",
        ]

    def test_spellings_of_one_host_share_its_pacer_and_robots_txt(self):
        urls = [f"{HOST}/a.jpg", "https://u@IMG.example.test/b.jpg", f"{HOST}:443/c.jpg"]
        _listing(urls)
        web = FakeWeb()
        clock = Clock()

        report = _run(web, clock=clock)

        assert report.hashed == 3
        assert web.robots_calls() == [f"{HOST}/robots.txt"]
        assert clock.sleeps == [3.0, 3.0, 3.0]

    def test_a_relative_redirect_on_the_same_host_is_followed(self):
        listing = _listing([f"{HOST}/old/a.jpg"])
        web = FakeWeb(images={f"{HOST}/old/a.jpg": redirect("/new/a.jpg", status=301)})

        _run(web)

        assert web.image_calls() == [f"{HOST}/old/a.jpg", f"{HOST}/new/a.jpg"]
        assert len(ListingPhotoHash.objects.get(listing=listing).dhash) == 16

    def test_the_number_of_hops_is_capped(self, settings):
        settings.DEDUP_PHOTO_MAX_REDIRECTS = 2
        listing = _listing([f"{HOST}/0.jpg"])
        web = FakeWeb(images={f"{HOST}/{i}.jpg": redirect(f"/{i + 1}.jpg") for i in range(5)})

        _run(web)

        assert web.image_calls() == [f"{HOST}/0.jpg", f"{HOST}/1.jpg", f"{HOST}/2.jpg"]
        error = ListingPhotoHash.objects.get(listing=listing).error
        assert error == "too many redirects (over 2)"

    def test_a_robots_txt_redirect_to_a_private_address_refuses_the_host(self):
        listing = _listing([f"{HOST}/a.jpg"])
        web = FakeWeb(robots=redirect("http://10.9.9.9/robots.txt"))

        _run(web)

        assert web.image_calls() == []
        error = ListingPhotoHash.objects.get(listing=listing).error
        assert error == "refused: private address 10.9.9.9"

    def test_an_unknown_name_on_the_first_hop_defers_the_host(self, dns):
        # A whole network outage looks like this: nothing is recorded, all is retried.
        dns.missing.add("img.example.test")
        listing = _listing([f"{HOST}/a.jpg"])
        web = FakeWeb()

        report = _run(web)

        assert web.calls == []
        assert not ListingPhotoHash.objects.filter(listing=listing).exists()
        assert report.deferred_hosts == ["img.example.test"]


class _CannedServer:
    """One end of a socket pair that answers one HTTP request with a fixed reply: the real
    urllib3 stack runs, nothing leaves the process."""

    def __init__(self, reply: bytes):
        self.client, self._server = socket.socketpair()
        self.request = b""
        self._reply = reply
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self):
        while b"\r\n\r\n" not in self.request:
            chunk = self._server.recv(4096)
            if not chunk:
                return
            self.request += chunk
        self._server.sendall(self._reply)
        self._server.close()

    def join(self):
        self._thread.join(timeout=5)


def _http_reply(body: bytes) -> bytes:
    head = f"HTTP/1.1 200 OK\r\nContent-Type: image/jpeg\r\nContent-Length: {len(body)}\r\n"
    return head.encode() + b"Connection: close\r\n\r\n" + body


class TestConnectionGuard:
    """The check that decides: the address the socket is opened to, at connect time."""

    def test_it_connects_to_the_checked_address_and_keeps_the_name(self, dns):
        dns.table["cdn.example.test"] = [PUBLIC_IP]
        server = _CannedServer(_http_reply(JPEG))
        opened: list[tuple] = []

        def create_connection(address, *args, **kwargs):
            opened.append(address)
            return server.client

        session = photo_hash.public_session()
        with patch.object(photo_hash, "create_connection", side_effect=create_connection):
            reply = session.get("http://cdn.example.test/p.jpg", timeout=5, allow_redirects=False)
            body = reply.content
        server.join()
        session.close()

        assert opened == [(PUBLIC_IP, 80)]
        assert body == JPEG
        assert b"Host: cdn.example.test" in server.request

    def test_a_private_answer_at_connect_time_is_never_connected_to(self, dns):
        dns.table["rebind.example.test"] = ["127.0.0.1"]
        session = photo_hash.public_session()

        with (
            patch.object(photo_hash, "create_connection") as create_connection,
            pytest.raises(photo_hash.AddressRefused, match="loopback address 127.0.0.1"),
        ):
            session.get("http://rebind.example.test/p.jpg", timeout=5, allow_redirects=False)
        session.close()

        create_connection.assert_not_called()

    def test_https_keeps_the_name_for_tls(self, dns):
        dns.table["cdn.example.test"] = [PUBLIC_IP]
        conn = photo_hash._PublicOnlyHTTPSConnection("cdn.example.test", 443, timeout=5)
        fake_socket = object()

        with patch.object(photo_hash, "create_connection", return_value=fake_socket) as create:
            assert conn._new_conn() is fake_socket

        assert create.call_args.args[0] == (PUBLIC_IP, 443)
        assert conn.host == "cdn.example.test"  # SNI and the certificate check use the name

    def test_a_proxy_is_refused(self):
        session = photo_hash.public_session()
        with pytest.raises(photo_hash.AddressRefused, match="proxy"):
            session.get(
                "http://cdn.example.test/p.jpg",
                proxies={"http": "http://10.0.0.1:3128"},
                timeout=5,
                allow_redirects=False,
            )
        session.close()


@pytest.mark.django_db
class TestDnsRebindingDuringARun:
    def test_a_name_that_turns_private_after_the_checks_is_not_connected_to(self, dns):
        # The photo's and robots.txt's up-front checks see a public answer; the lookup made
        # when the robots.txt socket is opened sees loopback. Real requests/urllib3 stack.
        dns.table["img.example.test"] = [[PUBLIC_IP], [PUBLIC_IP], ["127.0.0.1"]]
        listing = _listing([f"{HOST}/a.jpg"])
        opened: list[tuple] = []

        def create_connection(address, *args, **kwargs):
            opened.append(address)
            raise OSError("no network in tests")

        with patch.object(photo_hash, "create_connection", side_effect=create_connection):
            hash_listing_photos(5, clock=Clock(), sleep=lambda s: None)

        assert dns.lookups == ["img.example.test"] * 3
        assert opened == []
        error = ListingPhotoHash.objects.get(listing=listing).error
        assert error == "refused: loopback address 127.0.0.1"


@pytest.mark.django_db
class TestPassingFailuresAreRetried:
    @pytest.mark.parametrize(
        ("reply", "reason"),
        [
            (FakeReply(503), "http 503"),
            (FakeReply(500), "http 500"),
            (FakeReply(429), "http 429"),
            (FakeReply(408), "http 408"),
            (requests.Timeout("slow"), "fetch failed: Timeout"),
            (requests.ConnectionError("reset"), "fetch failed: ConnectionError"),
        ],
    )
    def test_a_passing_failure_is_tried_again_on_a_later_run(self, reply, reason):
        url = f"{HOST}/flaky.jpg"
        listing = _listing([url])
        web = FakeWeb(images={url: [reply, FakeReply(200, JPEG)]})

        first = _run(web)
        row = ListingPhotoHash.objects.get(listing=listing)
        assert (row.dhash, row.error) == ("", f"transient 1: {reason}")
        assert (first.retry_later, first.failed) == (1, 0)

        _age_rows(hours=24)
        second = _run(web)

        again = ListingPhotoHash.objects.get(listing=listing)
        assert again.pk == row.pk  # the same row, updated: nothing is deleted
        assert (len(again.dhash), again.error) == (16, "")
        assert second.hashed == 1
        assert web.image_calls() == [url, url]

    def test_it_waits_for_the_retry_window(self, settings):
        settings.DEDUP_PHOTO_RETRY_AFTER_HOURS = 6
        url = f"{HOST}/flaky.jpg"
        _listing([url])
        web = FakeWeb(images={url: FakeReply(503)})

        _run(web)
        _age_rows(hours=1)
        assert _run(web).listings == 0
        _age_rows(hours=7)
        assert _run(web).listings == 1

        assert web.image_calls() == [url, url]

    def test_it_gives_up_after_the_cap(self, settings):
        settings.DEDUP_PHOTO_MAX_ATTEMPTS = 3
        url = f"{HOST}/dead.jpg"
        listing = _listing([url])
        web = FakeWeb(images={url: FakeReply(503)})

        for _ in range(5):
            _run(web)
            _age_rows(hours=24)

        assert web.image_calls() == [url, url, url]
        row = ListingPhotoHash.objects.get(listing=listing)
        assert row.error == "gave up after 3 tries: http 503"

    def test_only_the_photo_that_failed_is_fetched_again(self):
        ok, flaky = f"{HOST}/ok.jpg", f"{HOST}/flaky.jpg"
        gone = f"{HOST}/gone.jpg"
        listing = _listing([ok, flaky, gone])
        web = FakeWeb(images={flaky: [FakeReply(503), FakeReply(200, JPEG)], gone: FakeReply(404)})

        _run(web)
        _age_rows(hours=24)
        _run(web)

        assert web.image_calls() == [ok, flaky, gone, flaky]
        rows = {r.url: r for r in ListingPhotoHash.objects.filter(listing=listing)}
        assert rows[gone].error == "http 404"
        assert rows[flaky].error == "" and len(rows[flaky].dhash) == 16

    def test_new_listings_go_before_retries(self, settings):
        flaky = _listing([f"{HOST}/flaky.jpg"])
        web = FakeWeb(images={f"{HOST}/flaky.jpg": FakeReply(503)})
        _run(web)
        _age_rows(hours=24)
        fresh = _listing([f"{HOST}/fresh.jpg"])
        Listing.objects.filter(pk=fresh.pk).update(first_seen_at=flaky.first_seen_at)

        report = _run(web, limit=1)

        assert report.listings == 1
        assert ListingPhotoHash.objects.filter(listing=fresh).exists()

    def test_an_unreadable_robots_txt_on_a_redirect_hop_is_a_passing_failure(self):
        listing = _listing([f"{HOST}/a.jpg"])
        web = FakeWeb(
            images={f"{HOST}/a.jpg": redirect("https://cdn.other.test/a.jpg")},
            robots_by_host={"cdn.other.test": 503},
        )

        _run(web)

        error = ListingPhotoHash.objects.get(listing=listing).error
        assert error == "transient 1: robots.txt unreadable"

    def test_a_transient_row_is_no_photo_evidence(self):
        from apps.classifier.dedup import build_photo_index

        listing = _listing([f"{HOST}/flaky.jpg"])
        _run(FakeWeb(images={f"{HOST}/flaky.jpg": FakeReply(503)}))

        index = build_photo_index({listing.pk: listing}, 4, 10)
        assert index.raw.get(listing.pk, []) == []
