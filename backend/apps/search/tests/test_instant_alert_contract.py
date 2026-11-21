"""The instant-alert contract: the two saved-filter fields (create, patch, output, checked)
and the InstantAlert record. No sending here; another module sends and writes the rows."""

import json

import pytest
from django.contrib.admin.sites import site
from django.db import IntegrityError, transaction
from django.db.models import ProtectedError
from django.test import Client, RequestFactory
from model_bakery import baker

from apps.listings.models import Listing
from apps.search.models import InstantAlert, SavedSearch

pytestmark = pytest.mark.django_db


@pytest.fixture
def client():
    return Client()


def _post(client, url, body):
    raw = body if isinstance(body, str) else json.dumps(body)
    return client.post(url, data=raw, content_type="application/json")


def _patch(client, url, body):
    raw = body if isinstance(body, str) else json.dumps(body)
    return client.patch(url, data=raw, content_type="application/json")


class TestSavedFilterAlertFields:
    def test_off_by_default(self, client):
        data = _post(client, "/api/searches", {"name": "Visur"}).json()

        assert data["instant_alert"] is False
        assert data["alert_min_score"] is None

    def test_create_stores_both(self, client):
        resp = _post(
            client, "/api/searches", {"name": "x", "instant_alert": True, "alert_min_score": 2.5}
        )

        assert resp.status_code == 201
        data = resp.json()
        assert data["instant_alert"] is True
        assert data["alert_min_score"] == 2.5
        stored = SavedSearch.objects.get(pk=data["id"])
        assert stored.instant_alert is True
        assert stored.alert_min_score == 2.5

    def test_a_negative_score_is_a_valid_threshold(self, client):
        resp = _post(client, "/api/searches", {"name": "x", "alert_min_score": -1})

        assert resp.status_code == 201
        assert resp.json()["alert_min_score"] == -1

    def test_patch_switches_and_clears(self, client):
        created = _post(
            client, "/api/searches", {"name": "x", "instant_alert": True, "alert_min_score": 3}
        ).json()
        url = f"/api/searches/{created['id']}"

        data = _patch(client, url, {"instant_alert": False}).json()
        assert data["instant_alert"] is False
        assert data["alert_min_score"] == 3

        data = _patch(client, url, {"alert_min_score": None}).json()
        assert data["alert_min_score"] is None
        assert SavedSearch.objects.get(pk=created["id"]).alert_min_score is None

    @pytest.mark.parametrize(
        "raw",
        [
            '{"name": "x", "alert_min_score": NaN}',
            '{"name": "x", "alert_min_score": Infinity}',
            '{"name": "x", "alert_min_score": -Infinity}',
            '{"name": "x", "alert_min_score": "a lot"}',
            '{"name": "x", "instant_alert": null}',
            '{"name": "x", "instant_alert": "maybe"}',
        ],
    )
    def test_create_rejects_bad_values(self, client, raw):
        resp = _post(client, "/api/searches", raw)

        assert resp.status_code == 422
        assert SavedSearch.objects.count() == 0

    @pytest.mark.parametrize(
        "raw", ['{"alert_min_score": NaN}', '{"instant_alert": null}', '{"alert_min_score": "x"}']
    )
    def test_patch_rejects_bad_values(self, client, raw):
        created = _post(client, "/api/searches", {"name": "x", "alert_min_score": 1}).json()

        resp = _patch(client, f"/api/searches/{created['id']}", raw)

        assert resp.status_code == 422
        assert SavedSearch.objects.get(pk=created["id"]).alert_min_score == 1

    def test_list_carries_them(self, client):
        SavedSearch.objects.create(name="x", instant_alert=True, alert_min_score=1.5)

        [row] = client.get("/api/searches").json()

        assert row["instant_alert"] is True
        assert row["alert_min_score"] == 1.5


class TestInstantAlertRecord:
    def test_one_per_filter_and_ad(self):
        search = SavedSearch.objects.create(name="x")
        listing = baker.make(Listing)
        InstantAlert.objects.create(saved_search=search, listing=listing, channels=["telegram"])

        with pytest.raises(IntegrityError), transaction.atomic():
            InstantAlert.objects.create(saved_search=search, listing=listing)

        other = SavedSearch.objects.create(name="y")
        InstantAlert.objects.create(saved_search=other, listing=listing)
        assert InstantAlert.objects.count() == 2

    def test_defaults(self):
        alert = InstantAlert.objects.create(
            saved_search=SavedSearch.objects.create(name="x"), listing=baker.make(Listing)
        )

        assert alert.sent_at is not None
        assert alert.channels == []

    def test_nothing_is_deleted_through_it(self):
        search = SavedSearch.objects.create(name="x")
        listing = baker.make(Listing)
        InstantAlert.objects.create(saved_search=search, listing=listing)

        with pytest.raises(ProtectedError), transaction.atomic():
            listing.delete()
        with pytest.raises(ProtectedError), transaction.atomic():
            search.delete()

        assert InstantAlert.objects.count() == 1

    def test_admin_is_read_only(self):
        admin = site._registry[InstantAlert]
        request = RequestFactory().get("/admin/")

        assert admin.has_add_permission(request) is False
        assert admin.has_change_permission(request) is False
        assert admin.has_delete_permission(request) is False
