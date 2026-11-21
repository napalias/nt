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


def _verdict(api, a, b, decision):
    return _post(
        api, "/dedup/verdict", {"listing_a": a.pk, "listing_b": b.pk, "decision": decision}
    )


@pytest.mark.django_db
class TestUndo:
    def test_unsure_undoes_a_same(self, api):
        a = _listing("domoplius", address_raw="Vilniaus g. 12")
        b = _listing("skelbiu", address_raw="Vilniaus g. 14")
        cluster_id = _verdict(api, a, b, "same").json()["cluster"]["id"]

        response = _verdict(api, a, b, "unsure")

        assert response.status_code == 200
        body = response.json()
        assert (body["pair"]["decision"], body["pair"]["decided_by"]) == ("unsure", "manual")
        assert body["pair"]["signals"]["undo"] == {"from": "same", "regrouped": "restored"}
        history = body["pair"]["history"]
        assert [(h["decision"], h["decided_by"]) for h in history] == [("same", "manual")]
        assert set(history[0]) == {"decision", "decided_by", "score", "at"}
        assert body["cluster"] is None
        assert body["clusters"] == []
        assert not ListingCluster.objects.get(pk=cluster_id).listings.exists()
        assert api.get(f"{BASE}/dedup/pairs?decision=unsure").json()[0]["id"] == body["pair"]["id"]

    def test_unsure_undoes_a_different_and_returns_the_group(self, api):
        a, b = _listing("domoplius"), _listing("skelbiu")
        run_dedup()
        _verdict(api, a, b, "different")

        body = _verdict(api, a, b, "unsure").json()

        assert body["cluster"]["listing_ids"] == [a.pk, b.pk]
        assert [c["id"] for c in body["clusters"]] == [body["cluster"]["id"]]
        assert not DedupPair.objects.filter(decision="different").exists()

    def test_an_ad_removed_from_a_group_of_three_can_be_put_back(self, api):
        a, b, c = _listing("domoplius"), _listing("skelbiu"), _listing("aruodas")
        run_dedup()
        cluster = ListingCluster.objects.get()
        _post(api, f"/clusters/{cluster.pk}/remove", {"listing_id": c.pk})

        response = _verdict(api, a, c, "same")

        assert response.status_code == 200
        assert response.json()["cluster"]["listing_ids"] == [a.pk, b.pk, c.pk]
        run_dedup()
        assert set(ListingCluster.objects.get(pk=cluster.pk).listings.all()) == {a, b, c}

    def test_every_verdict_lists_the_clusters_it_changed(self, api):
        a, b = _listing("domoplius"), _listing("skelbiu")
        body = _verdict(api, a, b, "same").json()
        assert [c["id"] for c in body["clusters"]] == [body["cluster"]["id"]]


@pytest.mark.django_db
class TestPayload:
    def test_a_pair_carries_the_first_photo_and_the_year(self, api):
        a = _listing(
            "domoplius",
            address_raw="",
            year_built=1964,
            photo_urls=["https://img.example.test/1.jpg", "https://img.example.test/2.jpg"],
        )
        b = _listing("skelbiu", address_raw="", year_built=None, photo_urls=[])
        run_dedup()

        pair = api.get(f"{BASE}/dedup/pairs").json()[0]

        by_id = {
            pair["listing_a"]["id"]: pair["listing_a"],
            pair["listing_b"]["id"]: pair["listing_b"],
        }
        assert (by_id[a.pk]["photo_url"], by_id[a.pk]["year_built"]) == (
            "https://img.example.test/1.jpg",
            1964,
        )
        assert (by_id[b.pk]["photo_url"], by_id[b.pk]["year_built"]) == (None, None)

    def test_odd_photo_data_gives_the_first_usable_url_or_none(self, api):
        a = _listing("domoplius", photo_urls={"not": "a list"})
        b = _listing("skelbiu", photo_urls=["", None, "https://img.example.test/x.jpg"])
        run_dedup()

        members = api.get(f"{BASE}/clusters").json()[0]["members"]

        photos = {m["id"]: m["photo_url"] for m in members}
        assert photos == {a.pk: None, b.pk: "https://img.example.test/x.jpg"}

    def test_pairs_cost_one_query_however_many(self, api, django_assert_num_queries):
        for city in ("Kretinga", "Palanga", "Klaipėda", "Šilutė"):
            _listing("domoplius", city=city, address_raw="", content_hash=f"d-{city}")
            _listing("skelbiu", city=city, address_raw="", content_hash=f"s-{city}")
        run_dedup()
        assert DedupPair.objects.count() == 4

        with django_assert_num_queries(1):
            assert len(api.get(f"{BASE}/dedup/pairs").json()) == 4

    def test_clusters_cost_two_queries_however_many(self, api, django_assert_num_queries):
        for city in ("Kretinga", "Palanga", "Klaipėda"):
            _listing("domoplius", city=city, content_hash=f"d-{city}")
            _listing("skelbiu", city=city, content_hash=f"s-{city}")
        run_dedup()
        assert ListingCluster.objects.count() == 3

        with django_assert_num_queries(2):
            assert len(api.get(f"{BASE}/clusters").json()) == 3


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
