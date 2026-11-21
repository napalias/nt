"""Photo hashing (apps/classifier/photo_hash.py). HTTP is always mocked: no test fetches a
real image or robots.txt."""

from __future__ import annotations

import io
from unittest.mock import patch

import pytest
import requests
from django.contrib.gis.geos import Point
from model_bakery import baker
from PIL import Image, ImageDraw

from apps.classifier import photo_hash
from apps.classifier.fuzzy import hamming
from apps.classifier.photo_hash import dhash_bytes, dhash_image, hash_listing_photos
from apps.classifier.tasks import hash_listing_photos as hash_task
from apps.listings.models import Listing, ListingPhotoHash

HOST = "https://img.example.test"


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
        self._body = body
        self.headers = {"Content-Type": "image/jpeg", **(headers or {})}
        self.text = text

    def iter_content(self, size):
        for start in range(0, len(self._body), size):
            yield self._body[start : start + size]

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeWeb:
    """requests.get stand-in: robots.txt and images by URL, every call recorded."""

    def __init__(self, robots="User-agent: *\nAllow: /\n", images=None, robots_error=None):
        self.robots = robots
        self.robots_error = robots_error
        self.images = images or {}
        self.calls: list[tuple[str, dict]] = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        if url.endswith("/robots.txt"):
            if self.robots_error:
                raise self.robots_error
            if isinstance(self.robots, int):
                return FakeReply(self.robots, text="")
            return FakeReply(200, text=self.robots, headers={"Content-Type": "text/plain"})
        reply = self.images.get(url, FakeReply(200, JPEG))
        if isinstance(reply, Exception):
            raise reply
        return reply

    def image_calls(self):
        return [url for url, _ in self.calls if not url.endswith("/robots.txt")]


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
    with patch.object(photo_hash.requests, "get", side_effect=web.get):
        return hash_listing_photos(limit, clock=clock, sleep=clock.sleep)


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
            (requests.Timeout("slow"), "fetch failed: Timeout"),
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
            patch.object(photo_hash.requests, "get", side_effect=web.get),
            patch.object(photo_hash.time, "sleep"),
        ):
            result = hash_task(limit=5)

        assert result["hashed"] == 1
        assert result["listings"] == 1
