"""The personal API at /api/me/: settings, the visit clock, disliked locations, marks."""

from datetime import timedelta

import pytest
from django.contrib.gis.geos import Point
from django.test import Client
from django.utils import timezone
from model_bakery import baker

from apps.listings.models import Listing
from apps.personal import services
from apps.personal.models import DislikedLocation, ListingMark, UserSettings

pytestmark = pytest.mark.django_db

KRETINGA = (55.8835, 21.2420)  # lat, lng
PALANGA = (55.9175, 21.0686)


@pytest.fixture
def client():
    return Client()


def _listing(lat_lng=KRETINGA, **kwargs) -> Listing:
    lat, lng = lat_lng
    kwargs.setdefault("is_active", True)
    return baker.make(Listing, location=Point(lng, lat, srid=4326), **kwargs)


def _patch(client, url, body):
    return client.patch(url, data=body, content_type="application/json")


def _post(client, url, body):
    return client.post(url, data=body, content_type="application/json")


def _put(client, url, body):
    return client.put(url, data=body, content_type="application/json")


# --- Settings ---


class TestSettings:
    def test_get_returns_defaults(self, client, settings):
        settings.DEFAULT_DISLIKE_RADIUS_M = 3000

        data = client.get("/api/me/settings").json()

        assert data == {
            "default_dislike_radius_m": 3000,
            "home": None,
            "max_home_distance_m": None,
            "last_visit_at": None,
            "previous_visit_at": None,
        }

    def test_patch_sets_home_and_limit(self, client):
        resp = _patch(
            client,
            "/api/me/settings",
            {"home": {"lat": 55.88, "lng": 21.24, "label": "Darbas"}, "max_home_distance_m": 20000},
        )

        assert resp.status_code == 200
        data = resp.json()
        assert data["home"] == {"lat": 55.88, "lng": 21.24, "label": "Darbas"}
        assert data["max_home_distance_m"] == 20000
        row = UserSettings.load()
        assert row.home_location.y == pytest.approx(55.88)
        assert row.home_location.x == pytest.approx(21.24)
        assert row.home_label == "Darbas"

    def test_patch_leaves_unsent_fields_alone(self, client):
        _patch(client, "/api/me/settings", {"home": {"lat": 55.88, "lng": 21.24}})

        data = _patch(client, "/api/me/settings", {"default_dislike_radius_m": 1500}).json()

        assert data["default_dislike_radius_m"] == 1500
        assert data["home"]["lat"] == 55.88

    def test_patch_home_null_clears_it_and_its_label(self, client):
        _patch(client, "/api/me/settings", {"home": {"lat": 55.88, "lng": 21.24, "label": "X"}})

        data = _patch(client, "/api/me/settings", {"home": None}).json()

        assert data["home"] is None
        row = UserSettings.load()
        assert row.home_location is None
        assert row.home_label == ""

    def test_patch_limit_null_removes_it(self, client):
        _patch(client, "/api/me/settings", {"max_home_distance_m": 20000})

        data = _patch(client, "/api/me/settings", {"max_home_distance_m": None}).json()

        assert data["max_home_distance_m"] is None

    @pytest.mark.parametrize(
        "body",
        [
            {"default_dislike_radius_m": 99},
            {"default_dislike_radius_m": 100_001},
            {"default_dislike_radius_m": None},
            {"home": {"lat": 21.24, "lng": 55.88}},  # swapped
            {"home": {"lat": 52.0, "lng": 21.0}},  # Poland
            {"home": {"lat": 55.88}},
            {"max_home_distance_m": 50},
            {"max_home_distance_m": 10_000_000},
        ],
    )
    def test_patch_rejects_out_of_range_values(self, client, body):
        resp = _patch(client, "/api/me/settings", body)

        assert resp.status_code == 422
        assert resp.json()["detail"]
        assert UserSettings.load().home_location is None

    def test_radius_bounds_are_inclusive(self, client):
        for radius in (100, 100_000):
            resp = _patch(client, "/api/me/settings", {"default_dislike_radius_m": radius})
            assert resp.status_code == 200


# --- The visit clock ---


class TestVisit:
    def test_first_visit_sets_last_and_leaves_previous_empty(self, client):
        data = _post(client, "/api/me/visit", {}).json()

        assert data["last_visit_at"] is not None
        assert data["previous_visit_at"] is None
        assert data["started_new_visit"] is True

    def test_reload_inside_the_gap_moves_nothing(self, settings):
        settings.VISIT_GAP_MINUTES = 30
        start = timezone.now() - timedelta(days=1)
        services.record_visit(start)
        first = services.record_visit(start + timedelta(hours=2))

        again = services.record_visit(start + timedelta(hours=2, minutes=29))

        assert again.started_new_visit is False
        assert again.last_visit_at == first.last_visit_at
        assert again.previous_visit_at == first.previous_visit_at == start

    def test_visit_after_the_gap_moves_last_into_previous(self, settings):
        settings.VISIT_GAP_MINUTES = 30
        start = timezone.now() - timedelta(days=1)
        services.record_visit(start)

        later = services.record_visit(start + timedelta(minutes=31))

        assert later.started_new_visit is True
        assert later.previous_visit_at == start
        assert later.last_visit_at == start + timedelta(minutes=31)

    def test_visit_is_visible_in_settings(self, client):
        visit = _post(client, "/api/me/visit", {}).json()

        data = client.get("/api/me/settings").json()

        assert data["last_visit_at"] == visit["last_visit_at"]


# --- Disliked locations ---


class TestDislikedLocations:
    def test_create_from_a_point_uses_the_settings_radius(self, client):
        _patch(client, "/api/me/settings", {"default_dislike_radius_m": 2500})

        resp = _post(
            client, "/api/me/disliked-locations", {"lat": 55.88, "lng": 21.24, "label": "Ne"}
        )

        assert resp.status_code == 201
        data = resp.json()
        assert data["radius_m"] == 2500
        assert data["lat"] == pytest.approx(55.88)
        assert data["lng"] == pytest.approx(21.24)
        assert data["label"] == "Ne"
        assert data["is_active"] is True
        assert data["listing_id"] is None
        assert data["deactivated_at"] is None

    def test_create_from_a_listing_takes_its_point_and_city(self, client):
        listing = _listing(PALANGA, city="Palanga", address_raw="Palanga, Vytauto g.")

        data = _post(
            client, "/api/me/disliked-locations", {"listing_id": listing.pk, "radius_m": 500}
        ).json()

        assert data["listing_id"] == listing.pk
        assert data["lat"] == pytest.approx(PALANGA[0])
        assert data["lng"] == pytest.approx(PALANGA[1])
        assert data["label"] == "Palanga"
        assert data["radius_m"] == 500
        assert data["hidden_count"] == 1

    def test_label_falls_back_to_the_address(self, client):
        listing = _listing(city="", address_raw="Kretingos r. sav., Darbėnai")

        data = _post(client, "/api/me/disliked-locations", {"listing_id": listing.pk}).json()

        assert data["label"] == "Kretingos r. sav., Darbėnai"

    @pytest.mark.parametrize(
        "body",
        [
            {},
            {"lat": 55.88},
            {"listing_id": 1, "lat": 55.88, "lng": 21.24},
            {"lat": 55.88, "lng": 21.24, "radius_m": 50},
            {"lat": 55.88, "lng": 21.24, "radius_m": 200_000},
            {"lat": 40.0, "lng": 21.24},
        ],
    )
    def test_create_rejects_bad_bodies(self, client, body):
        resp = _post(client, "/api/me/disliked-locations", body)

        assert resp.status_code == 422
        assert resp.json()["detail"]
        assert DislikedLocation.objects.count() == 0

    def test_create_with_an_unknown_listing_is_422(self, client):
        resp = _post(client, "/api/me/disliked-locations", {"listing_id": 999_999})

        assert resp.status_code == 422
        assert "999999" in resp.json()["detail"]

    def test_hidden_count_counts_active_listings_inside_the_radius(self, client):
        _listing(KRETINGA)
        _listing((55.8840, 21.2425))  # ~60 m away
        _listing(KRETINGA, is_active=False)
        _listing(PALANGA)  # ~12 km away

        data = _post(
            client,
            "/api/me/disliked-locations",
            {"lat": KRETINGA[0], "lng": KRETINGA[1], "radius_m": 1000},
        ).json()

        assert data["hidden_count"] == 2

    def test_list_hides_inactive_unless_asked(self, client):
        active = baker.make(DislikedLocation, location=Point(21.24, 55.88, srid=4326))
        undone = baker.make(
            DislikedLocation, location=Point(21.07, 55.92, srid=4326), is_active=False
        )

        default = client.get("/api/me/disliked-locations").json()
        everything = client.get("/api/me/disliked-locations?include_inactive=true").json()

        assert [d["id"] for d in default] == [active.pk]
        assert {d["id"] for d in everything} == {active.pk, undone.pk}

    def test_list_counts_in_one_query(self, client, django_assert_num_queries):
        for lat, lng in (KRETINGA, PALANGA, (55.7, 21.3)):
            baker.make(DislikedLocation, location=Point(lng, lat, srid=4326), radius_m=1000)
        _listing(KRETINGA)
        _listing(PALANGA)

        with django_assert_num_queries(1):  # locations with a hidden_count subquery each
            data = client.get("/api/me/disliked-locations").json()

        assert sorted(d["hidden_count"] for d in data) == [0, 1, 1]

    def test_inactive_entry_hides_nothing(self, client):
        _listing(KRETINGA)
        baker.make(
            DislikedLocation,
            location=Point(KRETINGA[1], KRETINGA[0], srid=4326),
            radius_m=1000,
            is_active=False,
        )

        data = client.get("/api/me/disliked-locations?include_inactive=true").json()

        assert data[0]["hidden_count"] == 0

    def test_undo_and_restore(self, client):
        _listing(KRETINGA)
        place = _post(
            client,
            "/api/me/disliked-locations",
            {"lat": KRETINGA[0], "lng": KRETINGA[1], "radius_m": 1000},
        ).json()
        url = f"/api/me/disliked-locations/{place['id']}"

        undone = _patch(client, url, {"is_active": False}).json()
        assert undone["is_active"] is False
        assert undone["deactivated_at"] is not None
        assert undone["hidden_count"] == 0
        assert DislikedLocation.objects.filter(pk=place["id"]).exists()

        restored = _patch(client, url, {"is_active": True}).json()
        assert restored["is_active"] is True
        assert restored["deactivated_at"] is None
        assert restored["hidden_count"] == 1

    def test_undo_twice_keeps_the_first_stamp(self, client):
        place = baker.make(DislikedLocation, location=Point(21.24, 55.88, srid=4326))
        url = f"/api/me/disliked-locations/{place.pk}"

        first = _patch(client, url, {"is_active": False}).json()["deactivated_at"]
        second = _patch(client, url, {"is_active": False}).json()["deactivated_at"]

        assert first == second

    def test_patch_edits_radius_label_and_note(self, client):
        place = baker.make(
            DislikedLocation, location=Point(21.24, 55.88, srid=4326), radius_m=3000, label="A"
        )

        data = _patch(
            client,
            f"/api/me/disliked-locations/{place.pk}",
            {"radius_m": 800, "label": "B", "note": "Triukšminga"},
        ).json()

        assert (data["radius_m"], data["label"], data["note"]) == (800, "B", "Triukšminga")
        assert data["is_active"] is True

    @pytest.mark.parametrize(
        "body", [{"radius_m": 10}, {"radius_m": None}, {"is_active": None}, {"label": "x" * 201}]
    )
    def test_patch_rejects_bad_values(self, client, body):
        place = baker.make(DislikedLocation, location=Point(21.24, 55.88, srid=4326))

        resp = _patch(client, f"/api/me/disliked-locations/{place.pk}", body)

        assert resp.status_code == 422

    def test_patch_unknown_id_is_404(self, client):
        resp = _patch(client, "/api/me/disliked-locations/999999", {"label": "x"})

        assert resp.status_code == 404
        assert resp.json()["detail"]


# --- Marks ---


class TestMark:
    def test_first_mark_creates_the_row(self, client):
        listing = _listing()

        resp = _put(client, f"/api/me/listings/{listing.pk}/mark", {"is_favourite": True})

        assert resp.status_code == 200
        data = resp.json()
        assert data["listing_id"] == listing.pk
        assert data["is_favourite"] is True
        assert data["favourited_at"] is not None
        assert data["seen_at"] is None
        assert ListingMark.objects.filter(listing=listing).count() == 1

    def test_partial_update_keeps_other_fields(self, client):
        listing = _listing()
        url = f"/api/me/listings/{listing.pk}/mark"
        _put(client, url, {"is_favourite": True})

        data = _put(client, url, {"note": "Skambinti"}).json()

        assert data["is_favourite"] is True
        assert data["note"] == "Skambinti"
        assert data["note_updated_at"] is not None

    def test_stamps_move_only_when_the_value_changes(self):
        listing = _listing()
        t1 = timezone.now() - timedelta(hours=2)
        t2 = timezone.now()
        services.apply_mark(listing, is_favourite=True, note="a", seen=True, now=t1)

        mark = services.apply_mark(listing, is_favourite=True, note="a", seen=True, now=t2)

        assert mark.favourited_at == t1
        assert mark.note_updated_at == t1
        assert mark.seen_at == t1

    def test_unfavourite_and_unseen_clear_their_stamps(self, client):
        listing = _listing()
        url = f"/api/me/listings/{listing.pk}/mark"
        _put(client, url, {"is_favourite": True, "seen": True})

        data = _put(client, url, {"is_favourite": False, "seen": False}).json()

        assert data["is_favourite"] is False
        assert data["favourited_at"] is None
        assert data["seen_at"] is None

    def test_clearing_the_note_is_a_change(self, client):
        listing = _listing()
        url = f"/api/me/listings/{listing.pk}/mark"
        _put(client, url, {"note": "a"})

        data = _put(client, url, {"note": ""}).json()

        assert data["note"] == ""
        assert data["note_updated_at"] is not None
        assert ListingMark.objects.get(listing=listing).note == ""

    def test_empty_body_on_an_unmarked_ad_creates_nothing(self, client):
        listing = _listing()

        data = _put(client, f"/api/me/listings/{listing.pk}/mark", {}).json()

        assert data["is_favourite"] is False
        assert not ListingMark.objects.exists()

    def test_inactive_ads_can_be_marked(self, client):
        listing = _listing(is_active=False)

        resp = _put(client, f"/api/me/listings/{listing.pk}/mark", {"is_favourite": True})

        assert resp.status_code == 200

    def test_unknown_listing_is_404(self, client):
        resp = _put(client, "/api/me/listings/999999/mark", {"is_favourite": True})

        assert resp.status_code == 404

    @pytest.mark.parametrize(
        "body", [{"is_favourite": None}, {"seen": "maybe"}, {"note": "x" * 5001}]
    )
    def test_rejects_bad_values(self, client, body):
        listing = _listing()

        resp = _put(client, f"/api/me/listings/{listing.pk}/mark", body)

        assert resp.status_code == 422
        assert not ListingMark.objects.exists()


class TestSeenBatch:
    def test_marks_new_and_unseen_ads_and_counts_the_rest(self, client):
        fresh = _listing()
        marked_unseen = _listing()
        ListingMark.objects.create(listing=marked_unseen, is_favourite=True)
        seen_before = _listing()
        earlier = timezone.now() - timedelta(days=3)
        ListingMark.objects.create(listing=seen_before, seen_at=earlier)

        resp = _post(
            client,
            "/api/me/listings/seen",
            {"ids": [fresh.pk, marked_unseen.pk, seen_before.pk, 999_999, fresh.pk]},
        )

        assert resp.status_code == 200
        assert resp.json() == {"marked": 2, "already_seen": 1, "unknown": 1}
        assert ListingMark.objects.get(listing=fresh).seen_at is not None
        kept = ListingMark.objects.get(listing=marked_unseen)
        assert kept.seen_at is not None
        assert kept.is_favourite is True
        assert ListingMark.objects.get(listing=seen_before).seen_at == earlier

    def test_query_count_does_not_grow_with_the_batch(self, client, django_assert_max_num_queries):
        ids = [_listing().pk for _ in range(20)]

        with django_assert_max_num_queries(8):
            resp = _post(client, "/api/me/listings/seen", {"ids": ids})

        assert resp.json()["marked"] == 20

    def test_empty_batch(self, client):
        assert _post(client, "/api/me/listings/seen", {"ids": []}).json() == {
            "marked": 0,
            "already_seen": 0,
            "unknown": 0,
        }

    def test_rejects_an_oversized_batch(self, client):
        resp = _post(client, "/api/me/listings/seen", {"ids": list(range(501))})

        assert resp.status_code == 422
