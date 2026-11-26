"""The owner's "Slėpti": a property set aside for later leaves the main lists, waits in the
"Paslėpti" tab beside the ones a disliked place hides, and comes back with "Rodyti"."""

import pytest
from django.test import Client

from apps.personal import services
from apps.personal.models import ListingMark
from apps.personal.tests.test_feed import cluster, feed, ids, make
from apps.personal.tests.test_round3_contract import _put_mark, _row

pytestmark = pytest.mark.django_db


@pytest.fixture
def client():
    return Client()


def test_hiding_takes_a_property_off_the_main_list_and_into_the_hidden_tab(client):
    kept, hidden = make(), make()

    mark = _put_mark(client, hidden.pk, {"hidden": True})

    assert mark["hidden_at"] is not None
    body = feed(client)
    assert ids(body) == [kept.pk]
    assert body["counts"]["all"] == 1
    assert body["counts"]["hidden"] == 1
    assert ids(feed(client, view="hidden")) == [hidden.pk]
    row = _row(client, hidden, view="hidden")
    assert row["is_hidden"] is True
    assert row["hidden_by"] == []
    assert row["hidden_at"] == mark["hidden_at"]


def test_show_brings_it_back(client):
    listing = make()
    _put_mark(client, listing.pk, {"hidden": True})

    mark = _put_mark(client, listing.pk, {"hidden": False})

    assert mark["hidden_at"] is None
    assert ids(feed(client)) == [listing.pk]
    assert _row(client, listing)["is_hidden"] is False
    assert ids(feed(client, view="hidden")) == []


def test_hiding_is_not_a_stage_and_changes_nothing_else(client):
    listing = make()
    services.apply_mark(listing, is_favourite=True, note="pigiau?", seen=True, stage="call")

    _put_mark(client, listing.pk, {"hidden": True})

    mark = ListingMark.objects.get(listing=listing)
    assert (mark.stage, mark.is_favourite, mark.note) == ("call", True, "pigiau?")
    assert mark.seen_at is not None
    # A hidden favourite still shows among favourites, flagged.
    assert ids(feed(client, view="favourites")) == [listing.pk]


def test_hiding_again_keeps_the_first_time(client):
    listing = make()
    first = _put_mark(client, listing.pk, {"hidden": True})["hidden_at"]

    assert _put_mark(client, listing.pk, {"hidden": True})["hidden_at"] == first


def test_a_mark_without_hidden_leaves_it_alone(client):
    listing = make()
    _put_mark(client, listing.pk, {"hidden": True})

    assert _put_mark(client, listing.pk, {"note": "vėliau"})["hidden_at"] is not None


def test_hiding_reaches_every_portal_of_the_property(client):
    one, other = make(), make(source="skelbiu")
    cluster(one, other)

    _put_mark(client, one.pk, {"hidden": True})

    assert ListingMark.objects.get(listing=other).hidden_at is not None
    assert ids(feed(client)) == []
    assert feed(client, view="hidden")["counts"]["hidden"] == 1


def test_show_hidden_lists_it_flagged_and_the_map_leaves_it_out(client):
    kept, hidden = make(), make()
    _put_mark(client, hidden.pk, {"hidden": True})

    assert sorted(ids(feed(client, show_hidden="1"))) == sorted([kept.pk, hidden.pk])
    points = client.get("/api/listings/map").json()["points"]
    assert [p["id"] for p in points] == [kept.pk]


def test_a_rejected_property_is_not_counted_as_hidden_twice(client):
    listing = make()
    _put_mark(client, listing.pk, {"hidden": True, "stage": "rejected"})

    body = feed(client, hide_rejected="true")
    assert body["counts"]["hidden"] == 0
    assert body["counts"]["rejected"] == 1
