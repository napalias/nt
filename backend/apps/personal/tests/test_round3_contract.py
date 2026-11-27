"""The third round's read and write contract on the feed and the marks: reservation, land
purpose, utilities, the search stage of a property, and three market facts (days on market,
price cuts). Other features code against these shapes, so the names are tested here."""

import json
from datetime import date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from django.test import Client
from django.utils import timezone

from apps.classifier.dedup import Match, file_same
from apps.classifier.models import ListingCluster
from apps.listings.models import Listing, ListingChange, PriceChange
from apps.personal import services
from apps.personal.facts import PriceFacts, price_facts_for, utility_codes
from apps.personal.models import ListingMark, UserSettings
from apps.personal.tests.test_feed import KRETINGA, PALANGA, cluster, dislike, feed, ids, make

pytestmark = pytest.mark.django_db


@pytest.fixture
def client():
    return Client()


def _put_mark(client, listing_id: int, body) -> dict:
    raw = body if isinstance(body, str) else json.dumps(body)
    resp = client.put(
        f"/api/me/listings/{listing_id}/mark", data=raw, content_type="application/json"
    )
    assert resp.status_code == 200, resp.content
    return resp.json()


def _put_mark_status(client, listing_id: int, body) -> int:
    url = f"/api/me/listings/{listing_id}/mark"
    return client.put(url, data=json.dumps(body), content_type="application/json").status_code


def _row(client, listing: Listing, **params) -> dict:
    data = feed(client, **params)
    [row] = [r for r in data["results"] if r["id"] == listing.pk]
    return row


def _history(listing: Listing, *prices: int | None, days_ago: float = 30) -> None:
    """Record a first sighting and one change per further price, a day apart."""
    start = timezone.now() - timedelta(days=days_ago)
    previous = None
    for i, price in enumerate(prices):
        PriceChange.objects.create(
            listing=listing,
            old_price=previous,
            new_price=price,
            changed_at=start + timedelta(days=i),
        )
        previous = price


# --- The mark write ---------------------------------------------------------------------------


class TestStageWrite:
    def test_setting_a_stage_stamps_it(self, client):
        listing = make()

        data = _put_mark(client, listing.pk, {"stage": "call"})

        assert data["stage"] == "call"
        assert data["stage_label"] == "Skambinti"
        assert data["stage_changed_at"] is not None
        assert ListingMark.objects.get(listing=listing).stage == "call"

    def test_a_repeat_does_not_move_the_stamp_and_a_change_does(self):
        listing = make()
        t1 = timezone.now() - timedelta(days=2)
        t2 = t1 + timedelta(days=1)
        t3 = t2 + timedelta(days=1)
        services.apply_mark_to_property(
            listing, is_favourite=None, note=None, seen=None, stage="call", now=t1
        )

        mark = services.apply_mark_to_property(
            listing, is_favourite=None, note=None, seen=None, stage="call", now=t2
        )
        assert mark.stage_changed_at == t1

        mark = services.apply_mark_to_property(
            listing, is_favourite=None, note=None, seen=None, stage="viewed", now=t3
        )
        assert mark.stage == "viewed"
        assert mark.stage_changed_at == t3

    @pytest.mark.parametrize("empty", [None, ""])
    def test_null_or_empty_clears_the_stage_and_that_is_a_change(self, client, empty):
        listing = make()
        first = _put_mark(client, listing.pk, {"stage": "negotiating"})

        data = _put_mark(client, listing.pk, {"stage": empty})

        assert data["stage"] == ""
        assert data["stage_label"] == ""
        assert data["stage_changed_at"] >= first["stage_changed_at"]
        assert ListingMark.objects.get(listing=listing).stage == ""

    def test_viewing_and_reminder_set_and_clear(self, client):
        listing = make()

        data = _put_mark(
            client,
            listing.pk,
            {"viewing_at": "2026-12-01T15:30:00+02:00", "remind_at": "2026-11-30"},
        )
        assert data["viewing_at"].startswith("2026-12-01T")
        assert data["remind_at"] == "2026-11-30"
        mark = ListingMark.objects.get(listing=listing)
        assert mark.remind_at == date(2026, 11, 30)
        assert mark.viewing_at == datetime(2026, 12, 1, 13, 30, tzinfo=ZoneInfo("UTC"))

        data = _put_mark(client, listing.pk, {"viewing_at": None, "remind_at": ""})
        assert data["viewing_at"] is None
        assert data["remind_at"] is None

        _put_mark(client, listing.pk, {"viewing_at": "2026-12-02T10:00:00Z"})
        data = _put_mark(client, listing.pk, {"viewing_at": ""})
        assert data["viewing_at"] is None

    def test_a_viewing_time_without_a_zone_is_local_time(self, client):
        listing = make()

        _put_mark(client, listing.pk, {"viewing_at": "2026-12-01T15:30:00"})

        stored = ListingMark.objects.get(listing=listing).viewing_at
        assert stored == datetime(2026, 12, 1, 15, 30, tzinfo=ZoneInfo("Europe/Vilnius"))

    def test_fields_left_out_are_kept(self, client):
        listing = make()
        _put_mark(
            client,
            listing.pk,
            {"stage": "viewing_planned", "viewing_at": "2026-12-01T10:00:00Z"},
        )

        data = _put_mark(client, listing.pk, {"is_favourite": True})

        assert data["stage"] == "viewing_planned"
        assert data["viewing_at"] is not None
        assert data["is_favourite"] is True

    @pytest.mark.parametrize(
        "body",
        [
            {"stage": "bought"},
            {"stage": 3},
            {"viewing_at": "tomorrow"},
            {"remind_at": "2026-13-01"},
            {"remind_at": "soon"},
        ],
    )
    def test_bad_values_are_422_and_write_nothing(self, client, body):
        listing = make()

        assert _put_mark_status(client, listing.pk, body) == 422
        assert not ListingMark.objects.exists()

    def test_applies_to_every_listing_of_the_property(self, client):
        a = make()
        b = make(source="skelbiu")
        cluster(a, b)

        _put_mark(
            client,
            b.pk,
            {"stage": "viewed", "viewing_at": "2026-12-01T10:00:00Z", "remind_at": "2026-12-03"},
        )

        marks = {m.listing_id: m for m in ListingMark.objects.all()}
        assert marks[a.pk].stage == marks[b.pk].stage == "viewed"
        assert marks[a.pk].viewing_at == marks[b.pk].viewing_at is not None
        assert marks[a.pk].remind_at == marks[b.pk].remind_at == date(2026, 12, 3)
        assert marks[a.pk].stage_changed_at == marks[b.pk].stage_changed_at

    def test_the_property_stage_decides_whether_the_stamp_moves(self):
        """An ad that joined the property later has no stage of its own; giving the
        property the stage it already has is no change, so the old stamp stays."""
        a = make()
        t1 = timezone.now() - timedelta(days=3)
        services.apply_mark(a, is_favourite=None, note=None, seen=None, stage="viewed", now=t1)
        b = make(source="skelbiu")
        cluster(a, b)

        services.apply_mark_to_property(b, is_favourite=None, note=None, seen=None, stage="viewed")

        marks = {m.listing_id: m for m in ListingMark.objects.all()}
        assert marks[b.pk].stage == "viewed"
        assert marks[a.pk].stage_changed_at == marks[b.pk].stage_changed_at == t1

    def test_a_stage_hides_nothing(self, client):
        listing = make()

        _put_mark(client, listing.pk, {"stage": "rejected"})

        row = _row(client, listing)
        assert row["stage"] == "rejected"
        assert row["is_hidden"] is False
        assert feed(client)["counts"]["all"] == 1

    def test_old_mark_fields_still_work_beside_the_new_ones(self, client):
        listing = make()

        data = _put_mark(client, listing.pk, {"note": "a", "stage": "call", "seen": True})

        assert data["note"] == "a"
        assert data["seen_at"] is not None
        assert set(data) >= {
            "listing_id",
            "is_favourite",
            "favourited_at",
            "note",
            "note_updated_at",
            "seen_at",
            "stage",
            "stage_label",
            "viewing_at",
            "remind_at",
            "stage_changed_at",
        }


# --- Rows: the new fields ---------------------------------------------------------------------


class TestRowFields:
    def test_defaults(self, client):
        listing = make()

        row = _row(client, listing)

        assert row["is_reserved"] is False
        assert row["land_purpose"] == ""
        assert row["land_purpose_label"] == ""
        assert row["utilities"] == []
        assert row["utility_labels"] == []
        assert row["stage"] == ""
        assert row["stage_label"] == ""
        assert row["viewing_at"] is None
        assert row["remind_at"] is None
        assert row["stage_changed_at"] is None
        assert row["price_drop_count"] == 0
        assert row["price_drop_total_pct"] is None
        assert row["days_on_market"] == 0

    def test_land_fields_carry_labels_and_unknown_codes_show_as_themselves(self, client):
        listing = make(
            property_type="plot",
            is_reserved=True,
            land_purpose="house_plot",
            utilities=["electricity", "paved_road", "wifi"],
        )

        row = _row(client, listing)

        assert row["is_reserved"] is True
        assert row["land_purpose"] == "house_plot"
        assert row["land_purpose_label"] == "Namų valda"
        assert row["utilities"] == ["electricity", "paved_road", "wifi"]
        assert row["utility_labels"] == ["Elektra", "Asfaltuotas privažiavimas", "wifi"]

    def test_stage_fields_are_the_property_s(self, client):
        a = make()
        b = make(source="skelbiu")
        cluster(a, b)
        _put_mark(client, b.pk, {"stage": "viewing_planned", "remind_at": "2026-12-03"})

        row = _row(client, a)

        assert row["stage"] == "viewing_planned"
        assert row["stage_label"] == "Suplanuota apžiūra"
        assert row["remind_at"] == "2026-12-03"
        assert row["stage_changed_at"] is not None

    def test_the_most_recent_stage_wins_when_listings_disagree(self, client):
        a = make()
        b = make(source="skelbiu")
        old = timezone.now() - timedelta(days=5)
        services.apply_mark(b, is_favourite=None, note=None, seen=None, stage="call", now=old)
        services.apply_mark(a, is_favourite=None, note=None, seen=None, stage="negotiating")
        cluster(a, b)

        assert _row(client, a)["stage"] == "negotiating"

    def test_two_notes_survive_a_merge_and_an_edit(self, client):
        a = make()
        b = make(source="skelbiu")
        old = timezone.now() - timedelta(days=5)
        services.apply_mark(a, is_favourite=None, note="Šlapias rūsys", seen=None, now=old)
        services.apply_mark(b, is_favourite=None, note="Skambinau, apžiūra penktadienį", seen=None)
        cluster(a, b)

        shown = _row(client, a)["note"]
        assert shown == "Skambinau, apžiūra penktadienį\n\nŠlapias rūsys"
        assert client.get(f"/api/listings/{b.pk}").json()["note"] == shown

        # The owner edits what he sees; the write goes to both listings.
        edited = shown + "\n\nKaina derama."
        _put_mark(client, b.pk, {"note": edited})

        assert _row(client, a)["note"] == edited
        assert ListingMark.objects.get(listing=a).note == edited
        assert "Šlapias rūsys" in ListingMark.objects.get(listing=b).note

    def test_filters_and_card_agree_when_listings_disagree(self, client):
        # Two cards marked apart: one rejected long ago, one with a viewing planned now.
        a = make()
        b = make(source="skelbiu")
        old = timezone.now() - timedelta(days=5)
        viewing = timezone.now() + timedelta(days=2)
        services.apply_mark(a, is_favourite=None, note=None, seen=None, stage="rejected", now=old)
        services.apply_mark(
            b,
            is_favourite=True,
            note=None,
            seen=None,
            stage="viewing_planned",
            viewing_at=viewing,
            remind_at=date(2026, 12, 3),
        )
        # Dedup finds they are one house (vetoes off: baker fills the facts at random).
        match = Match(ListingCluster.Method.FUZZY, 0.9, "test", {})
        assert file_same(a, b, match, check_vetoes=False)[0] == "created"

        [row] = feed(client)["results"]  # one card; either listing may represent it
        card = row["id"]
        assert (row["stage"], row["is_favourite"]) == ("viewing_planned", True)
        assert row["remind_at"] == "2026-12-03"
        # Every view and filter reads the same stage as the card.
        assert ids(feed(client, hide_rejected="true")) == [card]
        assert ids(feed(client, view="favourites", hide_rejected="true")) == [card]
        assert ids(feed(client, view="rejected")) == []
        assert ids(feed(client, stage="rejected")) == []
        assert ids(feed(client, stage="viewing_planned")) == [card]
        points = client.get("/api/listings/map", {"hide_rejected": "true"}).json()["points"]
        assert [p["id"] for p in points] == [card]
        # Both listings now carry the property's mark.
        for listing in (a, b):
            mark = ListingMark.objects.get(listing=listing)
            assert (mark.stage, mark.viewing_at, mark.is_favourite) == (
                "viewing_planned",
                viewing,
                True,
            )

    def test_identical_notes_fold_to_one(self, client):
        a = make()
        b = make(source="skelbiu")
        services.apply_mark(a, is_favourite=None, note="Šlapias rūsys", seen=None)
        services.apply_mark(b, is_favourite=None, note="Šlapias rūsys", seen=None)
        cluster(a, b)

        assert _row(client, a)["note"] == "Šlapias rūsys"


class TestDaysOnMarket:
    def test_active_counts_to_now(self, client):
        listing = make(first_seen_days_ago=10.5)

        assert _row(client, listing)["days_on_market"] == 10

    def test_inactive_counts_to_when_it_went_inactive(self, client):
        listing = make(first_seen_days_ago=20, is_active=False)
        Listing.objects.filter(pk=listing.pk).update(
            inactive_since=timezone.now() - timedelta(days=5)
        )

        row = _row(client, listing, view="inactive")

        assert row["days_on_market"] == 15

    def test_a_property_counts_from_its_first_listing(self, client):
        a = make(first_seen_days_ago=3)
        b = make(first_seen_days_ago=40, source="skelbiu")
        cluster(a, b)

        assert _row(client, a)["days_on_market"] == 40


class TestPriceCuts:
    def test_counts_cuts_and_totals_from_the_first_price(self, client):
        listing = make(price=Decimal("90000"))
        _history(listing, 100000, 95000, 97000, 90000)

        row = _row(client, listing)

        assert row["price_drop_count"] == 2
        assert row["price_drop_total_pct"] == 10.0

    def test_no_total_when_the_price_is_not_below_the_first(self, client):
        listing = make(price=Decimal("101000"))
        _history(listing, 100000, 95000, 101000)

        row = _row(client, listing)

        assert row["price_drop_count"] == 1
        assert row["price_drop_total_pct"] is None

    def test_the_first_known_price_when_the_history_starts_with_a_change(self, client):
        listing = make(price=Decimal("72000"))
        PriceChange.objects.create(listing=listing, old_price=80000, new_price=72000)

        row = _row(client, listing)

        assert row["price_drop_count"] == 1
        assert row["price_drop_total_pct"] == 10.0

    def test_the_total_is_rounded_to_one_decimal(self, client):
        listing = make(price=Decimal("88888"))
        _history(listing, 100000, 88888)

        assert _row(client, listing)["price_drop_total_pct"] == 11.1

    def test_unknown_prices_count_nothing(self, client):
        listing = make(price=None)
        _history(listing, None, 100000)

        row = _row(client, listing)

        assert row["price_drop_count"] == 0
        assert row["price_drop_total_pct"] is None


class TestDetail:
    def test_detail_carries_the_same_facts_and_the_change_log(self, client):
        listing = make(
            price=Decimal("90000"), land_purpose="forest", utilities=["water"], is_reserved=True
        )
        _history(listing, 100000, 90000)
        ListingChange.objects.create(
            listing=listing,
            field="description",
            old_value="a",
            new_value="b",
            changed_at=timezone.now() - timedelta(days=2),
        )
        ListingChange.objects.create(
            listing=listing, field="photo_urls", old_value="3", new_value="5"
        )
        services.apply_mark(listing, is_favourite=None, note=None, seen=None, stage="viewed")

        data = client.get(f"/api/listings/{listing.pk}").json()

        assert data["is_reserved"] is True
        assert data["land_purpose_label"] == "Miškų ūkio"
        assert data["utility_labels"] == ["Vanduo"]
        assert data["stage"] == "viewed"
        assert data["price_drop_count"] == 1
        assert data["price_drop_total_pct"] == 10.0
        assert [c["field"] for c in data["change_history"]] == ["photo_urls", "description"]
        assert data["change_history"][1] == {
            "field": "description",
            "old_value": "a",
            "new_value": "b",
            "changed_at": data["change_history"][1]["changed_at"],
        }


# --- Filters and the sort ---------------------------------------------------------------------


class TestFilters:
    def test_hide_reserved(self, client):
        free = make()
        make(is_reserved=True)

        assert ids(feed(client, hide_reserved="true")) == [free.pk]
        assert len(ids(feed(client))) == 2

    def test_land_purpose_any_of_them(self, client):
        house = make(land_purpose="house_plot")
        forest = make(land_purpose="forest")
        make(land_purpose="agricultural")
        make()

        assert set(ids(feed(client, land_purpose="house_plot,forest"))) == {house.pk, forest.pk}
        assert ids(feed(client, land_purpose="forest")) == [forest.pk]

    def test_utilities_all_of_them(self, client):
        both = make(utilities=["water", "electricity", "gas"])
        make(utilities=["water"])
        make()

        assert ids(feed(client, utilities="water,electricity")) == [both.pk]
        assert len(ids(feed(client, utilities="water"))) == 2

    def test_stage_any_of_them_and_any(self, client):
        called = make()
        viewed = make()
        make()
        services.apply_mark(called, is_favourite=None, note=None, seen=None, stage="call")
        services.apply_mark(viewed, is_favourite=None, note=None, seen=None, stage="viewed")

        assert ids(feed(client, stage="call")) == [called.pk]
        assert set(ids(feed(client, stage="call,viewed"))) == {called.pk, viewed.pk}
        assert set(ids(feed(client, stage="any"))) == {called.pk, viewed.pk}

    def test_hide_rejected_leaves_out_the_rejected_property(self, client):
        kept = make()
        rejected = make()
        on_two_portals = make()
        sibling = make(source="skelbiu")
        cluster(on_two_portals, sibling)
        services.apply_mark(rejected, is_favourite=None, note=None, seen=None, stage="rejected")
        services.apply_mark(sibling, is_favourite=None, note=None, seen=None, stage="rejected")
        services.apply_mark(kept, is_favourite=None, note=None, seen=None, stage="call")

        assert ids(feed(client, hide_rejected="true")) == [kept.pk]
        assert len(ids(feed(client))) == 3  # off by default: a stage hides nothing
        assert feed(client, hide_rejected="true")["counts"]["all"] == 1

    def test_the_rejected_view_lists_only_rejected_properties(self, client):
        # "Atmesta": rejected ads leave every other tab and show only in this one, even
        # while the other tabs hide them.
        kept = make()
        rejected = make()
        on_two_portals = make()
        sibling = make(source="skelbiu")
        cluster(on_two_portals, sibling)
        services.apply_mark(rejected, is_favourite=None, note=None, seen=None, stage="rejected")
        services.apply_mark(sibling, is_favourite=None, note=None, seen=None, stage="rejected")

        body = feed(client, view="rejected", hide_rejected="true")
        assert len(ids(body)) == 2
        assert kept.pk not in ids(body)
        assert body["counts"]["rejected"] == 2
        assert body["counts"]["all"] == 1
        assert ids(feed(client, hide_rejected="true")) == [kept.pk]

    def test_a_rejected_property_in_a_disliked_place_still_shows_in_the_rejected_view(self, client):
        rejected = make()
        services.apply_mark(rejected, is_favourite=None, note=None, seen=None, stage="rejected")
        dislike(KRETINGA)

        assert ids(feed(client, view="rejected", hide_rejected="true")) == [rejected.pk]

    def test_a_cleared_stage_is_no_stage(self, client):
        listing = make()
        services.apply_mark(listing, is_favourite=True, note=None, seen=None, stage="call")
        services.apply_mark(listing, is_favourite=None, note=None, seen=None, stage="")

        assert ids(feed(client, stage="any")) == []

    def test_stage_on_another_listing_of_the_property_counts(self, client):
        a = make()
        b = make(source="skelbiu")
        cluster(a, b)
        services.apply_mark(b, is_favourite=None, note=None, seen=None, stage="call")

        assert ids(feed(client, stage="call")) == [a.pk]

    def test_tab_counts_follow_the_filters(self, client):
        make(is_reserved=True)
        make()
        make(PALANGA)
        dislike(PALANGA)

        counts = feed(client, hide_reserved="true")["counts"]

        assert counts == {
            "all": 1,
            "new": 1,
            "favourites": 0,
            "hidden": 1,
            "inactive": 0,
            "rejected": 0,
        }

    @pytest.mark.parametrize(
        "params",
        [
            {"land_purpose": "swamp"},
            {"land_purpose": "forest,swamp"},
            {"utilities": "wifi"},
            {"stage": "bought"},
            {"stage": "call,ANY"},
            {"hide_reserved": "perhaps"},
            {"sort": "ancient"},
        ],
    )
    def test_unknown_values_are_422(self, client, params):
        resp = client.get("/api/listings/", params)

        assert resp.status_code == 422
        assert resp.json()["detail"]
        assert client.get("/api/listings/map", params).status_code == 422

    def test_the_map_honours_them(self, client):
        wanted = make(land_purpose="forest", utilities=["water", "gas"])
        make(land_purpose="forest", is_reserved=True, utilities=["water", "gas"])
        make(land_purpose="forest")
        services.apply_mark(wanted, is_favourite=None, note=None, seen=None, stage="call")
        params = {
            "hide_reserved": "true",
            "land_purpose": "forest",
            "utilities": "gas,water",
            "stage": "any",
        }

        points = client.get("/api/listings/map", params).json()["points"]

        assert [p["id"] for p in points] == [wanted.pk]
        assert ids(feed(client, **params)) == [wanted.pk]


class TestOldestSort:
    def test_first_seen_ascending_ties_on_id(self, client):
        middle = make(first_seen_days_ago=5)
        old = make(first_seen_days_ago=9)
        new = make(first_seen_days_ago=1)
        same = timezone.now() - timedelta(days=3)
        tie_a, tie_b = make(), make()
        Listing.objects.filter(pk__in=[tie_a.pk, tie_b.pk]).update(first_seen_at=same)

        order = ids(feed(client, sort="oldest"))

        assert order == [old.pk, middle.pk, tie_a.pk, tie_b.pk, new.pk]


class TestFactHelpers:
    def test_price_facts_without_the_annotation_cost_one_query(self, django_assert_num_queries):
        cut = make(price=Decimal("90000"))
        _history(cut, 100000, 90000)
        plain = make()
        page = list(Listing.objects.filter(pk__in=[cut.pk, plain.pk]))

        with django_assert_num_queries(1):
            facts = price_facts_for(page)

        assert facts[cut.pk] == PriceFacts(drop_count=1, first_known_price=Decimal("100000"))
        assert facts[plain.pk] == PriceFacts(drop_count=0, first_known_price=None)

    def test_an_unknown_stage_is_refused_before_any_write(self):
        listing = make()

        with pytest.raises(ValueError):
            services.apply_mark(listing, is_favourite=True, note=None, seen=None, stage="bought")

        assert not ListingMark.objects.exists()

    def test_utility_codes_survive_an_odd_column(self):
        assert utility_codes({"water": True}) == []
        assert utility_codes(None) == []
        assert utility_codes(["water", 3]) == ["water", "3"]


class TestQueryCountStaysFlat:
    def test_a_page_with_every_new_fact_costs_the_same_queries(
        self, client, django_assert_num_queries
    ):
        UserSettings.load()  # the settings row exists, as it does after the first visit
        listings = [
            make(
                KRETINGA,
                price=Decimal("90000"),
                is_reserved=i % 4 == 0,
                land_purpose="forest" if i % 2 else "house_plot",
                utilities=["water", "electricity"],
            )
            for i in range(40)
        ]
        for i in range(0, 30, 2):
            cluster(listings[i], make(source="skelbiu"))
        for listing in listings[:20]:
            _history(listing, 100000, 95000, 90000)
            services.apply_mark(
                listing,
                is_favourite=True,
                note="x",
                seen=None,
                stage="viewing_planned",
                viewing_at=timezone.now(),
                remind_at=date(2026, 12, 1),
            )

        # Same seven as test_feed.TestQueryCount: settings, tab counts, the page (its price
        # facts are subqueries of it), two for sources_for, hiding_locations, the marks.
        with django_assert_num_queries(7):
            data = feed(client, utilities="water", stage="any,viewed", sort="oldest")

        assert len(data["results"]) == 20
        assert all(row["price_drop_count"] == 2 for row in data["results"])
        assert all(row["stage"] == "viewing_planned" for row in data["results"])
