"""The dedup and cluster endpoints under /api/classifier/."""

import json
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from django.contrib.gis.geos import Point
from django.test import Client
from kombu.exceptions import OperationalError
from model_bakery import baker

from apps.classifier.dedup import run_dedup
from apps.classifier.models import DedupPair, ListingCluster
from apps.listings.models import Listing

BASE = "/api/classifier"


@pytest.fixture
def api():
    return Client()


@pytest.fixture(autouse=True)
def no_ai(settings):
    settings.ANTHROPIC_API_KEY = ""


def _listing(source, **kwargs):
    defaults = {
        "source": source,
        "property_type": Listing.PropertyType.HOUSE,
        "listing_type": Listing.ListingType.SALE,
        "location": Point(21.242, 55.8835, srid=4326),
        "location_precision": Listing.LocationPrecision.CITY,
        "address_raw": "Vilniaus g. 12",
        "address_key": "",
        "city": "Kretinga",
        "price": Decimal("185000"),
        "area_sqm": Decimal("120"),
        "rooms": 4,
        "is_active": True,
        "source_url": f"https://{source}.example.test/ad",
        "content_hash": f"h-{source}",
    }
    defaults.update(kwargs)
    return baker.make(Listing, **defaults)


def _post(api, path, body):
    return api.post(f"{BASE}{path}", data=json.dumps(body), content_type="application/json")


@pytest.mark.django_db
class TestClusters:
    def test_list_shows_members_method_and_signals(self, api):
        a, b = _listing("domoplius"), _listing("skelbiu")
        run_dedup()

        data = api.get(f"{BASE}/clusters").json()

        assert len(data) == 1
        cluster = data[0]
        assert cluster["method"] == "fuzzy"
        assert cluster["listing_ids"] == [a.pk, b.pk]
        assert cluster["signals"]["verdict"] == "same"
        assert cluster["signals"]["signals"]["address"]["match"] == "full"
        assert {m["source_url"] for m in cluster["members"]} == {a.source_url, b.source_url}
        assert sum(m["is_canonical"] for m in cluster["members"]) == 1
        assert cluster["members"][0]["price"] == 185000.0

    def test_single_member_clusters_are_hidden_by_default(self, api):
        lone = baker.make(ListingCluster, confidence=1.0, reasoning="")
        lone.listings.add(_listing("domoplius"))

        assert api.get(f"{BASE}/clusters").json() == []
        assert len(api.get(f"{BASE}/clusters?min_members=1").json()) == 1

    def test_get_one(self, api):
        _listing("domoplius"), _listing("skelbiu")
        run_dedup()
        cluster = ListingCluster.objects.get()

        assert api.get(f"{BASE}/clusters/{cluster.pk}").json()["id"] == cluster.pk
        assert api.get(f"{BASE}/clusters/999999").status_code == 404

    def test_remove_a_member(self, api):
        a, b, c = _listing("domoplius"), _listing("skelbiu"), _listing("aruodas")
        run_dedup()
        cluster = ListingCluster.objects.get()

        response = _post(api, f"/clusters/{cluster.pk}/remove", {"listing_id": c.pk})

        assert response.status_code == 200
        assert response.json()["listing_ids"] == [a.pk, b.pk]
        assert DedupPair.objects.filter(decided_by="manual", decision="different").count() == 2
        assert Listing.objects.filter(pk=c.pk).exists()

    def test_remove_a_listing_that_is_not_a_member(self, api):
        a, b = _listing("domoplius"), _listing("skelbiu")
        other = _listing("aruodas", city="Palanga", address_raw="Taikos g. 1")
        run_dedup()
        cluster = ListingCluster.objects.get()
        assert a.pk and b.pk

        response = _post(api, f"/clusters/{cluster.pk}/remove", {"listing_id": other.pk})

        assert response.status_code == 422


@pytest.mark.django_db
class TestRunNow:
    def test_queues_the_task(self, api):
        with patch(
            "apps.classifier.api.cluster_listings.delay", return_value=SimpleNamespace(id="t-1")
        ) as delay:
            response = api.post(f"{BASE}/dedup")

        assert response.status_code == 202
        assert response.json() == {"queued": True, "task_id": "t-1"}
        delay.assert_called_once_with()

    def test_queue_down_is_a_503(self, api):
        with patch(
            "apps.classifier.api.cluster_listings.delay", side_effect=OperationalError("down")
        ):
            response = api.post(f"{BASE}/dedup")

        assert response.status_code == 503


@pytest.mark.django_db
class TestVerdicts:
    def test_same_merges(self, api):
        a = _listing("domoplius", address_raw="Vilniaus g. 12")
        b = _listing("skelbiu", address_raw="Vilniaus g. 14")

        response = _post(
            api, "/dedup/verdict", {"listing_a": a.pk, "listing_b": b.pk, "decision": "same"}
        )

        assert response.status_code == 200
        body = response.json()
        assert body["pair"]["decided_by"] == "manual"
        assert body["pair"]["decision"] == "same"
        assert body["cluster"]["method"] == "manual"
        assert body["cluster"]["listing_ids"] == [a.pk, b.pk]

    def test_different_splits_and_keeps_apart(self, api):
        a, b = _listing("domoplius"), _listing("skelbiu")
        run_dedup()

        response = _post(
            api, "/dedup/verdict", {"listing_a": a.pk, "listing_b": b.pk, "decision": "different"}
        )
        run_dedup()

        assert response.status_code == 200
        assert response.json()["cluster"]["listing_ids"] == [a.pk]
        assert list(ListingCluster.objects.get().listings.all()) == [a]

    def test_conflict_is_a_409(self, api):
        a, b, c = _listing("domoplius"), _listing("skelbiu"), _listing("aruodas")
        _post(
            api, "/dedup/verdict", {"listing_a": a.pk, "listing_b": b.pk, "decision": "different"}
        )
        _post(api, "/dedup/verdict", {"listing_a": a.pk, "listing_b": c.pk, "decision": "same"})

        response = _post(
            api, "/dedup/verdict", {"listing_a": c.pk, "listing_b": b.pk, "decision": "same"}
        )

        assert response.status_code == 409
        assert "skirtingi" in response.json()["detail"]

    def test_same_listing_twice_is_a_422(self, api):
        a = _listing("domoplius")
        response = _post(
            api, "/dedup/verdict", {"listing_a": a.pk, "listing_b": a.pk, "decision": "same"}
        )
        assert response.status_code == 422

    def test_unknown_listing_is_a_404(self, api):
        a = _listing("domoplius")
        response = _post(
            api, "/dedup/verdict", {"listing_a": a.pk, "listing_b": 999999, "decision": "same"}
        )
        assert response.status_code == 404

    def test_unknown_decision_is_rejected(self, api):
        a, b = _listing("domoplius"), _listing("skelbiu")
        response = _post(
            api, "/dedup/verdict", {"listing_a": a.pk, "listing_b": b.pk, "decision": "maybe"}
        )
        assert response.status_code == 422


@pytest.mark.django_db
class TestPairs:
    def test_unsure_pairs_wait_for_a_verdict(self, api):
        a = _listing("domoplius", address_raw="")
        b = _listing("skelbiu", address_raw="")
        _listing("aruodas", address_raw="Taikos g. 1", city="Palanga")
        run_dedup()

        data = api.get(f"{BASE}/dedup/pairs?decision=unsure").json()

        assert len(data) == 1
        pair = data[0]
        assert {pair["listing_a"]["id"], pair["listing_b"]["id"]} == {a.pk, b.pk}
        assert pair["decided_by"] == "fuzzy"
        assert 0 < pair["score"] < 1
        assert pair["signals"]["verdict"] == "grey"

    def test_filter_by_listing(self, api):
        a = _listing("domoplius", address_raw="")
        _listing("skelbiu", address_raw="")
        run_dedup()

        assert len(api.get(f"{BASE}/dedup/pairs?listing_id={a.pk}").json()) == 1
        assert api.get(f"{BASE}/dedup/pairs?listing_id=999999").json() == []
