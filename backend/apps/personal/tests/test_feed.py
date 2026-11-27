"""The listing feed at /api/listings/: views, filters, sorts, paging, one row per property,
marks, hidden flags, home distance, the map and the detail."""

from datetime import timedelta
from decimal import Decimal

import pytest
from django.contrib.gis.geos import Point
from django.test import Client
from django.utils import timezone
from model_bakery import baker

from apps.classifier.models import ListingCluster
from apps.listings.models import ExcludedListing, Listing, PriceChange
from apps.personal.models import DislikedLocation, ListingMark, UserSettings
from apps.search.models import SavedSearch

pytestmark = pytest.mark.django_db

KRETINGA = (55.8835, 21.2420)  # lat, lng
PALANGA = (55.9175, 21.0686)  # ~12 km west of Kretinga
KLAIPEDA = (55.7033, 21.1443)  # ~21 km south-west


@pytest.fixture
def client():
    return Client()


def make(lat_lng=KRETINGA, *, first_seen_days_ago: float | None = None, **kwargs) -> Listing:
    lat, lng = lat_lng
    kwargs.setdefault("is_active", True)
    kwargs.setdefault("property_type", "house")
    kwargs.setdefault("listing_type", "sale")
    kwargs.setdefault("source", "domoplius")
    kwargs.setdefault("photo_urls", [])
    kwargs.setdefault("keyword_hits", [])
    listing = baker.make(Listing, location=Point(lng, lat, srid=4326), **kwargs)
    if first_seen_days_ago is not None:
        seen = timezone.now() - timedelta(days=first_seen_days_ago)
        Listing.objects.filter(pk=listing.pk).update(first_seen_at=seen)
        listing.refresh_from_db()
    return listing


def cluster(*listings: Listing, canonical: Listing | None = None) -> ListingCluster:
    group = ListingCluster.objects.create(
        confidence=0.95, reasoning="test", canonical=canonical or listings[0]
    )
    group.listings.set(listings)
    return group


def feed(client, **params) -> dict:
    resp = client.get("/api/listings/", params)
    assert resp.status_code == 200, resp.content
    return resp.json()


def ids(data: dict) -> list[int]:
    return [row["id"] for row in data["results"]]


def dislike(lat_lng=KRETINGA, radius_m=1000, **kwargs) -> DislikedLocation:
    lat, lng = lat_lng
    return baker.make(
        DislikedLocation, location=Point(lng, lat, srid=4326), radius_m=radius_m, **kwargs
    )


def set_home(lat_lng=KRETINGA, max_distance=None) -> None:
    row = UserSettings.load()
    lat, lng = lat_lng
    row.home_location = Point(lng, lat, srid=4326)
    row.max_home_distance_m = max_distance
    row.save()


# --- Rows -------------------------------------------------------------------------------------


class TestRow:
    def test_row_carries_the_contract_fields(self, client):
        listing = make(
            title="Namas",
            price=Decimal("150000"),
            area_sqm=Decimal("100"),
            photo_urls=[f"https://example.com/{i}.jpg" for i in range(7)],
            source_url="https://domoplius.lt/skelbimai/1.html",
            city="Kretinga",
        )

        row = feed(client)["results"][0]

        assert row["id"] == listing.pk
        assert row["price"] == 150000.0
        assert row["price_per_sqm"] == 1500.0
        assert len(row["photo_urls"]) == 5
        assert row["photo_count"] == 7
        assert row["lat"] == pytest.approx(KRETINGA[0])
        assert row["lng"] == pytest.approx(KRETINGA[1])
        assert row["sources"] == [
            {
                "listing_id": listing.pk,
                "source": "domoplius",
                "source_label": row["sources"][0]["source_label"],
                "source_url": "https://domoplius.lt/skelbimai/1.html",
                "price": 150000.0,
                "first_seen_at": row["first_seen_at"],
                "last_seen_at": row["last_seen_at"],
                "is_active": True,
            }
        ]
        assert row["sources"][0]["source_label"]  # from the registry
        assert row["price_drop"] is None
        assert row["is_hidden"] is False
        assert row["hidden_by"] == []
        assert row["home_distance_m"] is None
        assert row["is_favourite"] is False
        assert row["note"] == ""

    def test_unknown_source_label_falls_back_to_the_name(self, client):
        make(source="nosuchportal")

        row = feed(client)["results"][0]

        assert row["sources"][0]["source_label"] == "nosuchportal"


# --- One row per property ---------------------------------------------------------------------


class TestClusters:
    def test_a_cluster_is_one_row_with_both_source_links(self, client):
        dom = make(source="domoplius", source_url="https://domoplius.lt/a.html")
        skel = make(source="skelbiu", source_url="https://www.skelbiu.lt/b.html")
        cluster(dom, skel, canonical=skel)

        data = feed(client)

        assert data["count"] == 1
        row = data["results"][0]
        assert row["id"] == skel.pk
        assert [s["listing_id"] for s in row["sources"]] == [skel.pk, dom.pk]
        assert {s["source_url"] for s in row["sources"]} == {
            "https://domoplius.lt/a.html",
            "https://www.skelbiu.lt/b.html",
        }
        assert data["counts"]["all"] == 1

    def test_sources_filter_matches_any_listing_of_the_property(self, client):
        dom = make(source="domoplius")
        skel = make(source="skelbiu")
        cluster(dom, skel, canonical=dom)
        make(source="alio")

        assert ids(feed(client, sources="skelbiu")) == [dom.pk]
        assert len(ids(feed(client, sources="skelbiu,alio"))) == 2

    def test_a_favourite_on_a_non_representative_listing_still_counts(self, client):
        dom = make(source="domoplius")
        skel = make(source="skelbiu")
        ListingMark.objects.create(listing=dom, is_favourite=True, note="Geras")
        cluster(dom, skel, canonical=skel)

        data = feed(client, view="favourites")

        assert ids(data) == [skel.pk]
        assert data["results"][0]["is_favourite"] is True
        assert data["results"][0]["note"] == "Geras"

    def test_unfavourite_reaches_every_listing_of_the_property(self, client):
        dom = make(source="domoplius")
        skel = make(source="skelbiu")
        ListingMark.objects.create(listing=dom, is_favourite=True)
        cluster(dom, skel, canonical=skel)

        client.put(
            f"/api/me/listings/{skel.pk}/mark",
            data={"is_favourite": False},
            content_type="application/json",
        )

        assert feed(client, view="favourites")["count"] == 0
        assert ListingMark.objects.get(listing=dom).is_favourite is False


# --- Views ------------------------------------------------------------------------------------


class TestViews:
    def test_all_shows_active_visible_ads(self, client):
        shown = make()
        make(is_active=False)
        make(PALANGA)
        dislike(PALANGA)

        data = feed(client)

        assert ids(data)[-1] == shown.pk
        assert data["count"] == 2 - 1  # Palanga is hidden
        assert ids(data) == [shown.pk]

    def test_show_hidden_includes_and_flags_hidden_ads(self, client):
        make()
        hidden = make(PALANGA)
        place = dislike(PALANGA)

        data = feed(client, show_hidden="true")

        rows = {row["id"]: row for row in data["results"]}
        assert rows[hidden.pk]["is_hidden"] is True
        assert rows[hidden.pk]["hidden_by"] == [place.pk]
        assert data["count"] == 2

    def test_hidden_view_shows_only_hidden_ads(self, client):
        make()
        hidden = make(PALANGA)
        dislike(PALANGA)

        assert ids(feed(client, view="hidden")) == [hidden.pk]

    def test_an_undone_disliked_location_hides_nothing(self, client):
        listing = make(PALANGA)
        dislike(PALANGA, is_active=False)

        assert ids(feed(client)) == [listing.pk]
        assert feed(client, view="hidden")["count"] == 0

    def test_inactive_view_and_include_inactive(self, client):
        active = make()
        gone = make(is_active=False, inactive_reason="not_seen")

        assert ids(feed(client, view="inactive")) == [gone.pk]
        assert set(ids(feed(client, include_inactive="true"))) == {active.pk, gone.pk}
        row = feed(client, view="inactive")["results"][0]
        assert row["is_active"] is False
        assert row["inactive_reason"] == "not_seen"

    def test_favourites_include_hidden_and_inactive_ones_flagged(self, client):
        hidden_fav = make(PALANGA)
        gone_fav = make(is_active=False)
        make()
        dislike(PALANGA)
        for listing in (hidden_fav, gone_fav):
            ListingMark.objects.create(listing=listing, is_favourite=True)

        data = feed(client, view="favourites")

        rows = {row["id"]: row for row in data["results"]}
        assert set(rows) == {hidden_fav.pk, gone_fav.pk}
        assert rows[hidden_fav.pk]["is_hidden"] is True
        assert rows[gone_fav.pk]["is_active"] is False

    def test_excluded_ads_are_in_no_view(self, client):
        listing = make()
        ExcludedListing.objects.create(listing=listing)
        ListingMark.objects.create(listing=listing, is_favourite=True)

        data = feed(client)

        assert data["count"] == 0
        assert data["counts"] == {
            "all": 0,
            "new": 0,
            "favourites": 0,
            "hidden": 0,
            "inactive": 0,
            "rejected": 0,
        }

    def test_counts_match_what_each_view_returns(self, client):
        make(first_seen_days_ago=5)
        make(first_seen_days_ago=0.1)
        make(PALANGA, first_seen_days_ago=0.1)
        gone = make(is_active=False)
        fav = make(KLAIPEDA)
        ListingMark.objects.create(listing=fav, is_favourite=True)
        ListingMark.objects.create(listing=gone, is_favourite=True)
        dislike(PALANGA)
        row = UserSettings.load()
        row.previous_visit_at = timezone.now() - timedelta(days=1)
        row.save()

        for flags in ({}, {"show_hidden": "true"}, {"include_inactive": "true"}):
            counts = feed(client, **flags)["counts"]
            for view, expected in counts.items():
                assert feed(client, view=view, **flags)["count"] == expected, (view, flags)


class TestNewSinceLastVisit:
    def test_new_means_first_seen_after_the_previous_visit(self, client):
        make(first_seen_days_ago=3)
        fresh = make(first_seen_days_ago=0.5)
        row = UserSettings.load()
        row.previous_visit_at = timezone.now() - timedelta(days=1)
        row.save()

        data = feed(client, view="new")

        assert ids(data) == [fresh.pk]
        assert data["results"][0]["is_new"] is True
        assert data["previous_visit_at"] is not None

    def test_without_a_previous_visit_new_means_not_seen(self, client):
        unseen = make()
        seen = make()
        ListingMark.objects.create(listing=seen, seen_at=timezone.now())

        data = feed(client, view="new")

        assert ids(data) == [unseen.pk]
        rows = {row["id"]: row for row in feed(client)["results"]}
        assert rows[seen.pk]["is_new"] is False
        assert rows[seen.pk]["seen_at"] is not None

    def test_visit_then_feed(self, client):
        """The real flow: the first visit has no previous one, so unseen ads are new."""
        make()
        client.post("/api/me/visit")

        assert feed(client, view="new")["count"] == 1

    def test_a_repost_of_an_old_property_is_not_new(self, client):
        """A 60-day-old house re-posted on another portal with more photos: the re-post
        represents the property (canonical_rank prefers photos), but the property is old."""
        old = make(first_seen_days_ago=60)
        repost = make(first_seen_days_ago=0.5, source="skelbiu", photo_urls=["u"] * 9)
        cluster(old, repost, canonical=repost)
        fresh = make(first_seen_days_ago=0.2)
        middle = make(first_seen_days_ago=30)
        row = UserSettings.load()
        row.previous_visit_at = timezone.now() - timedelta(days=1)
        row.save()

        data = feed(client)

        assert ids(data) == [fresh.pk, middle.pk, repost.pk]  # newest by the first sighting
        card = data["results"][-1]
        assert card["is_new"] is False
        sighted = {s["listing_id"]: s["first_seen_at"] for s in card["sources"]}
        assert card["first_seen_at"] == sighted[old.pk] != sighted[repost.pk]
        assert data["counts"]["new"] == 1
        assert ids(feed(client, view="new")) == [fresh.pk]
        assert ids(feed(client, sort="oldest")) == [repost.pk, middle.pk, fresh.pk]


# --- Filters ----------------------------------------------------------------------------------


class TestFilters:
    def test_price_bounds(self, client):
        cheap = make(price=Decimal("50000"))
        mid = make(price=Decimal("120000"))
        make(price=Decimal("300000"))
        make(price=None)

        assert set(ids(feed(client, min_price=60000, max_price=200000))) == {mid.pk}
        assert set(ids(feed(client, max_price=60000))) == {cheap.pk}

    def test_types_area_plot_and_rooms(self, client):
        plot = make(property_type="plot", plot_area_ares=Decimal("25"), area_sqm=None, rooms=None)
        house = make(area_sqm=Decimal("110"), plot_area_ares=Decimal("8"), rooms=4)
        make(property_type="flat", area_sqm=Decimal("60"), rooms=2)

        assert set(ids(feed(client, property_types="plot,house"))) == {plot.pk, house.pk}
        # A living-area bound judges buildings; a plot has no living area and stays.
        assert set(ids(feed(client, min_area_sqm=100, max_area_sqm=120))) == {house.pk, plot.pk}
        assert ids(feed(client, min_area_sqm=100, property_types="house")) == [house.pk]
        assert ids(feed(client, min_plot_ares=20)) == [plot.pk]
        assert ids(feed(client, max_plot_ares=10)) == [house.pk]
        assert ids(feed(client, min_rooms=3)) == [house.pk]

    def test_a_living_area_bound_keeps_land_and_drops_small_or_unmeasured_houses(self, client):
        big = make(area_sqm=Decimal("140"))
        make(area_sqm=Decimal("80"))
        make(area_sqm=None)  # a house whose area the ad does not give
        plot = make(property_type="plot", plot_area_ares=Decimal("12"), area_sqm=None)
        # Some portals put a plot's own size in the area field: still not a living area.
        measured_plot = make(property_type="plot", area_sqm=Decimal("60"))

        assert set(ids(feed(client, min_area_sqm=100))) == {big.pk, plot.pk, measured_plot.pk}
        assert set(ids(feed(client, max_area_sqm=100))) >= {plot.pk, measured_plot.pk}
        assert big.pk not in ids(feed(client, max_area_sqm=100))

    def test_q_needs_every_word(self, client):
        both = make(title="Namas prie miško", description="Yra šulinys")
        make(title="Namas prie miško", description="Centrinis vandentiekis")

        assert ids(feed(client, q="mišk šulin")) == [both.pk]
        assert ids(feed(client, q="MISK sulinys")) == [both.pk]

    def test_price_dropped_inside_the_window_only(self, client, settings):
        settings.PRICE_DROP_BADGE_DAYS = 30
        now = timezone.now()
        recent = make(
            price=Decimal("90000"),
            previous_price=Decimal("100000"),
            price_changed_at=now - timedelta(days=3),
        )
        make(
            price=Decimal("90000"),
            previous_price=Decimal("100000"),
            price_changed_at=now - timedelta(days=40),
        )
        make(
            price=Decimal("110000"),
            previous_price=Decimal("100000"),
            price_changed_at=now - timedelta(days=3),
        )

        data = feed(client, price_dropped="true")

        assert ids(data) == [recent.pk]
        drop = data["results"][0]["price_drop"]
        assert drop["previous_price"] == 100000.0
        assert drop["price"] == 90000.0
        assert drop["amount"] == 10000.0
        assert drop["percent"] == 10.0
        rows = feed(client)["results"]
        assert sum(1 for row in rows if row["price_drop"]) == 1

    def test_radius_around_a_point(self, client):
        near = make(KRETINGA)
        make(KLAIPEDA)

        data = feed(client, lat=KRETINGA[0], lng=KRETINGA[1], radius_m=5000)

        assert ids(data) == [near.pk]

    def test_bbox(self, client):
        make(KRETINGA)
        palanga = make(PALANGA)

        assert ids(feed(client, bbox="21.0,55.9,21.1,55.95")) == [palanga.pk]

    def test_saved_search_narrowed_by_other_parameters(self, client):
        search = SavedSearch.objects.create(name="Namai", property_types=["house"])
        small = make(area_sqm=Decimal("80"))
        big = make(area_sqm=Decimal("150"))
        make(property_type="plot")

        assert set(ids(feed(client, saved_search=search.pk))) == {small.pk, big.pk}
        assert ids(feed(client, saved_search=search.pk, min_area_sqm=100)) == [big.pk]

    def test_saved_search_that_shows_disliked_areas(self, client):
        search = SavedSearch.objects.create(name="Visi", hide_disliked=False)
        make()
        make(PALANGA)
        dislike(PALANGA)

        assert feed(client, saved_search=search.pk)["count"] == 2
        assert feed(client)["count"] == 1

    def test_match_count_equals_the_feed_count(self, client):
        search = SavedSearch.objects.create(name="Namai", property_types=["house"])
        make()
        make()
        make(property_type="plot")

        listed = client.get("/api/searches").json()[0]

        assert listed["match_count"] == 2 == feed(client, saved_search=search.pk)["count"]

    @pytest.mark.parametrize(
        "params",
        [
            {"property_types": "castle"},
            {"bbox": "1,2,3"},
            {"bbox": "22,55,21,56"},
            {"lat": 55.88},
            {"lat": 21.24, "lng": 55.88},
            {"saved_search": 999999},
            {"view": "everything"},
            {"sort": "random"},
            {"page": 0},
            {"page_size": 201},
            {"min_price": -5},
            {"max_home_distance_m": -1},
        ],
    )
    def test_bad_parameters_are_422(self, client, params):
        resp = client.get("/api/listings/", params)

        assert resp.status_code == 422
        assert resp.json()["detail"]


class TestHomeDistance:
    def test_distance_is_null_without_a_home_point(self, client):
        make()

        assert feed(client)["results"][0]["home_distance_m"] is None

    def test_distance_from_home(self, client):
        set_home(KRETINGA)
        make(PALANGA)

        distance = feed(client)["results"][0]["home_distance_m"]

        assert 10_000 < distance < 13_000

    def test_settings_limit_applies_unless_overridden(self, client):
        set_home(KRETINGA, max_distance=5000)
        near = make(KRETINGA)
        far = make(KLAIPEDA)

        assert ids(feed(client)) == [near.pk]
        assert set(ids(feed(client, max_home_distance_m=0))) == {near.pk, far.pk}
        assert set(ids(feed(client, max_home_distance_m=30000))) == {near.pk, far.pk}

    def test_a_limit_without_a_home_point_hides_nothing(self, client):
        make(KRETINGA)
        make(KLAIPEDA)

        assert feed(client, max_home_distance_m=1000)["count"] == 2


# --- Sorting and paging -----------------------------------------------------------------------


class TestSort:
    def test_newest_is_the_default(self, client):
        old = make(first_seen_days_ago=5)
        new = make(first_seen_days_ago=1)

        assert ids(feed(client)) == [new.pk, old.pk]

    def test_score_then_newest(self, client):
        low = make(keyword_score=1, first_seen_days_ago=1)
        high_old = make(keyword_score=5, first_seen_days_ago=5)
        high_new = make(keyword_score=5, first_seen_days_ago=2)

        assert ids(feed(client, sort="score")) == [high_new.pk, high_old.pk, low.pk]

    def test_price_sorts_put_unknown_prices_last(self, client):
        a = make(price=Decimal("100"))
        b = make(price=Decimal("300"))
        none = make(price=None)

        assert ids(feed(client, sort="price_asc")) == [a.pk, b.pk, none.pk]
        assert ids(feed(client, sort="price_desc")) == [b.pk, a.pk, none.pk]

    def test_price_drop_largest_relative_drop_first(self, client):
        now = timezone.now() - timedelta(days=1)
        small = make(price=Decimal("95"), previous_price=Decimal("100"), price_changed_at=now)
        big = make(price=Decimal("50"), previous_price=Decimal("100"), price_changed_at=now)
        plain = make()

        assert ids(feed(client, sort="price_drop")) == [big.pk, small.pk, plain.pk]

    def test_distance_with_and_without_home(self, client):
        far = make(KLAIPEDA, first_seen_days_ago=1)
        near = make(PALANGA, first_seen_days_ago=2)

        assert ids(feed(client, sort="distance")) == [far.pk, near.pk]  # newest
        set_home(PALANGA)
        assert ids(feed(client, sort="distance")) == [near.pk, far.pk]

    def test_plot_desc(self, client):
        small = make(plot_area_ares=Decimal("5"))
        big = make(plot_area_ares=Decimal("50"))
        none = make(plot_area_ares=None)

        assert ids(feed(client, sort="plot_desc")) == [big.pk, small.pk, none.pk]

    def test_ties_break_on_id(self, client):
        rows = [make(price=Decimal("100")) for _ in range(3)]
        Listing.objects.update(first_seen_at=timezone.now())

        expected = sorted((r.pk for r in rows), reverse=True)
        assert ids(feed(client, sort="price_asc")) == expected
        assert ids(feed(client)) == expected


class TestPaging:
    def test_pages(self, client):
        made = [make(first_seen_days_ago=i) for i in range(5)]

        first = feed(client, page_size=2)
        third = feed(client, page_size=2, page=3)
        beyond = feed(client, page_size=2, page=4)

        assert (first["count"], first["pages"], first["page"]) == (5, 3, 1)
        assert ids(first) == [made[0].pk, made[1].pk]
        assert ids(third) == [made[4].pk]
        assert beyond["results"] == []

    def test_default_page_size_comes_from_settings(self, client, settings):
        make()

        assert feed(client)["page_size"] == settings.FEED_PAGE_SIZE


class TestQueryCount:
    def test_a_page_of_30_costs_a_fixed_number_of_queries(self, client, django_assert_num_queries):
        set_home(KRETINGA)
        dislike(PALANGA)
        listings = [make(PALANGA if i % 3 == 0 else KRETINGA) for i in range(40)]
        for i in range(0, 30, 2):
            cluster(listings[i], make(source="skelbiu"))
        for listing in listings[:10]:
            ListingMark.objects.create(listing=listing, is_favourite=True, note="x")

        # 1 settings row, 2 tab counts (one aggregate), 3 the page, 4-5 sources_for
        # (memberships, then the other members), 6 hiding_locations, 7 the marks.
        with django_assert_num_queries(7):
            data = feed(client, show_hidden="true")

        assert len(data["results"]) == 30
        assert data["count"] == 40


# --- Map --------------------------------------------------------------------------------------


class TestMap:
    def test_points_carry_the_flags(self, client):
        fav = make(PALANGA, price=Decimal("1000"))
        ListingMark.objects.create(listing=fav, is_favourite=True)
        dislike(PALANGA)

        data = client.get("/api/listings/map", {"view": "favourites"}).json()

        assert data["truncated"] is False
        point = data["points"][0]
        assert point["id"] == fav.pk
        assert point["is_favourite"] is True
        assert point["is_hidden"] is True
        assert point["lat"] == pytest.approx(PALANGA[0])
        assert point["price"] == 1000.0
        assert set(point) == {
            "id",
            "lat",
            "lng",
            "price",
            "property_type",
            "title",
            "is_new",
            "is_favourite",
            "is_hidden",
            "is_active",
            "price_dropped",
            "location_precision",
        }

    def test_cap(self, client, settings):
        settings.FEED_MAP_MAX_POINTS = 3
        for _ in range(4):
            make()

        data = client.get("/api/listings/map").json()

        assert len(data["points"]) == 3
        assert data["truncated"] is True
        assert data["limit"] == 3

    def test_same_views_as_the_list(self, client):
        make()
        make(PALANGA)
        dislike(PALANGA)

        assert len(client.get("/api/listings/map").json()["points"]) == 1
        assert len(client.get("/api/listings/map", {"view": "hidden"}).json()["points"]) == 1


# --- Detail -----------------------------------------------------------------------------------


class TestDetail:
    def test_detail_has_everything(self, client):
        listing = make(
            description="Ilgas aprašymas",
            photo_urls=[f"https://example.com/{i}.jpg" for i in range(8)],
            price=Decimal("90000"),
        )
        other = make(source="skelbiu")
        cluster(listing, other)
        t0 = timezone.now() - timedelta(days=10)
        PriceChange.objects.create(listing=listing, old_price=None, new_price=100000, changed_at=t0)
        PriceChange.objects.create(
            listing=listing, old_price=100000, new_price=90000, changed_at=t0 + timedelta(days=5)
        )

        resp = client.get(f"/api/listings/{listing.pk}")

        assert resp.status_code == 200
        data = resp.json()
        assert data["description"] == "Ilgas aprašymas"
        assert len(data["photo_urls"]) == 8
        assert [(p["old_price"], p["new_price"]) for p in data["price_history"]] == [
            (100000.0, 90000.0),
            (None, 100000.0),
        ]
        assert [s["listing_id"] for s in data["sources"]] == [listing.pk, other.pk]

    def test_unknown_id_is_404(self, client):
        resp = client.get("/api/listings/999999")

        assert resp.status_code == 404
        assert resp.json()["detail"]


class TestOpenApi:
    def test_the_schema_the_frontend_generates_from_builds(self, client):
        """The UI agents generate their types from this; a broken schema blocks them all."""
        spec = client.get("/api/openapi.json").json()

        paths = spec["paths"]
        for path in (
            "/api/listings/",
            "/api/listings/map",
            "/api/listings/{listing_id}",
            "/api/me/settings",
            "/api/me/visit",
            "/api/me/disliked-locations",
            "/api/me/disliked-locations/{location_id}",
            "/api/me/listings/{listing_id}/mark",
            "/api/me/listings/seen",
            "/api/searches",
            "/api/searches/{search_id}",
        ):
            assert path in paths, path
        schemas = spec["components"]["schemas"]
        assert {"FeedPageOut", "FeedListingOut", "MapOut", "SavedSearchOut"} <= set(schemas)
        assert "match_count" in schemas["SavedSearchOut"]["properties"]
