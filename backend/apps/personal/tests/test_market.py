"""Market context and similar ads (apps/personal/market.py, market_api.py): what counts as a
comparable, the minimum sample, the verdict band, plots against houses, the honest edge cases,
the similar ordering and the fixed query cost."""

from decimal import Decimal

import pytest
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext, override_settings
from django.utils import timezone

from apps.listings.models import ExcludedListing
from apps.personal import market
from apps.personal.models import ListingMark, UserSettings
from apps.personal.tests.test_feed import KRETINGA, PALANGA, cluster, dislike, make

pytestmark = pytest.mark.django_db

# Roughly 3.3 km and 5.5 km north of KRETINGA; PALANGA is about 12 km away (outside 10 km).
NEAR = (KRETINGA[0] + 0.03, KRETINGA[1])
MID = (KRETINGA[0] + 0.05, KRETINGA[1])


@pytest.fixture
def client():
    return Client()


def ad(where=KRETINGA, *, price=200_000, area=100, **kwargs):
    """A house for sale; 200 000 EUR for 100 m² is 2000 EUR/m² unless told otherwise."""
    kwargs.setdefault("area_sqm", Decimal(str(area)) if area is not None else None)
    kwargs.setdefault("price", Decimal(str(price)) if price is not None else None)
    return make(where, **kwargs)


def comparables(n, where=NEAR, price=200_000, **kwargs):
    return [ad(where, price=price, **kwargs) for _ in range(n)]


def context(client, listing) -> dict:
    resp = client.get(f"/api/market/context/{listing.pk}")
    assert resp.status_code == 200, resp.content
    return resp.json()


def similar(client, listing, **params) -> dict:
    resp = client.get(f"/api/market/similar/{listing.pk}", params)
    assert resp.status_code == 200, resp.content
    return resp.json()


def similar_ids(data) -> list[int]:
    return [row["id"] for row in data["results"]]


# --- The sample rule --------------------------------------------------------------------------


class TestSampleRule:
    def test_counts_only_active_ads_of_the_same_type_inside_radius_and_size_window(self, client):
        subject = ad()
        comparables(3)  # in
        ad(NEAR, property_type="plot", plot_area_ares=Decimal("100"))  # other type
        ad(NEAR, property_type="flat")  # other type
        ad(NEAR, listing_type="rent")  # other listing type
        ad(NEAR, is_active=False)  # gone
        ad(PALANGA)  # 12 km away
        ad(NEAR, area=69)  # just under 70 m²
        ad(NEAR, area=131)  # just over 130 m²
        ad(NEAR, price=None)  # no price
        ad(NEAR, price=0)  # not a price
        ad(NEAR, area=None)  # no size

        data = context(client, subject)

        assert data["sample_size"] == 3

    def test_size_window_edges_are_included(self, client):
        subject = ad(area=100)
        ad(NEAR, area=70)
        ad(NEAR, area=130)

        data = context(client, subject)

        assert data["sample_size"] == 2
        assert data["rule"]["size_min"] == 70.0
        assert data["rule"]["size_max"] == 130.0

    def test_the_ad_itself_is_never_a_comparable(self, client):
        subject = ad()
        assert context(client, subject)["sample_size"] == 0

    def test_a_house_on_two_portals_counts_once_and_the_own_property_not_at_all(self, client):
        subject = ad(source="domoplius")
        twin = ad(NEAR, source="skelbiu")  # the same house on another portal
        cluster(subject, twin)
        other_a = ad(NEAR, source="domoplius")
        other_b = ad(NEAR, source="skelbiu")
        cluster(other_a, other_b)  # two ads, one property
        ad(NEAR, source="aruodas")

        data = context(client, subject)

        assert data["sample_size"] == 2  # the other property once, the lone ad once

    def test_a_property_whose_representative_is_inactive_but_has_an_active_twin_counts_once(
        self, client
    ):
        subject = ad()
        gone = ad(NEAR, is_active=False, source="domoplius")
        alive = ad(NEAR, source="skelbiu")
        cluster(gone, alive, canonical=gone)

        assert context(client, subject)["sample_size"] == 1

    def test_hidden_ads_still_count_in_the_statistics(self, client):
        subject = ad()
        hidden_by_area, excluded = ad(NEAR), ad(NEAR)
        dislike(NEAR, radius_m=200)
        ExcludedListing.objects.create(listing=excluded)

        assert context(client, subject)["sample_size"] == 2
        assert hidden_by_area.pk != excluded.pk

    def test_settings_move_the_rule(self, client):
        subject = ad()
        ad(PALANGA)  # 12 km away
        ad(NEAR, area=110)

        with override_settings(MARKET_RADIUS_M=15_000, MARKET_SIZE_TOLERANCE_PCT=5):
            data = context(client, subject)

        assert data["sample_size"] == 1  # Palanga in, the 110 m² ad (+10%) out
        assert data["rule"]["radius_m"] == 15_000
        assert data["rule"]["size_tolerance_pct"] == 5.0
        assert data["rule"]["size_min"] == 95.0

    def test_the_rule_is_given_in_words(self, client):
        data = context(client, ad())

        text = data["rule"]["text"]
        assert "namas" in text and "pardavimas" in text
        assert "10 km" in text
        assert "70–130 m²" in text and "±30 %" in text
        assert "po vieną skelbimą" in text

    def test_listing_not_found(self, client):
        assert client.get("/api/market/context/999999").status_code == 404
        assert client.get("/api/market/similar/999999").status_code == 404


# --- Minimum sample and statistics ------------------------------------------------------------


class TestMinimumSample:
    def test_below_the_minimum_only_the_count_is_given(self, client):
        subject = ad()
        comparables(4)

        data = context(client, subject)

        assert data["status"] == "not_enough"
        assert data["sample_size"] == 4
        assert data["min_sample"] == 5
        assert data["verdict"] is None
        assert data["median"] is None and data["q1"] is None and data["q3"] is None
        assert data["value"] is None and data["difference_pct"] is None

    def test_at_the_minimum_the_verdict_is_given(self, client):
        subject = ad()
        comparables(5)

        data = context(client, subject)

        assert data["status"] == "ok"
        assert data["sample_size"] == 5
        assert data["verdict"] == "similar"

    def test_the_minimum_is_a_setting(self, client):
        subject = ad()
        comparables(2)

        with override_settings(MARKET_MIN_SAMPLE=2):
            data = context(client, subject)

        assert data["status"] == "ok"

    def test_median_quartiles_value_and_difference(self, client):
        subject = ad(price=250_000)  # 2500 EUR/m²
        for price in (100_000, 150_000, 200_000, 250_000, 300_000):
            ad(NEAR, price=price)  # 1000 .. 3000 EUR/m²

        data = context(client, subject)

        assert data["unit"] == "€/m²"
        assert data["q1"] == 1500.0
        assert data["median"] == 2000.0
        assert data["q3"] == 2500.0
        assert data["value"] == 2500.0
        assert data["difference_pct"] == 25.0
        assert data["verdict"] == "dearer"

    def test_per_unit_uses_each_ads_own_size(self, client):
        subject = ad(price=200_000, area=100)  # 2000
        for area in (80, 90, 100, 110, 120):
            ad(NEAR, price=area * 2000, area=area)  # all 2000 EUR/m²

        data = context(client, subject)

        assert data["median"] == 2000.0
        assert data["difference_pct"] == 0.0

    def test_the_asking_price_note_is_always_there(self, client):
        data = context(client, ad())
        assert any("ne sandorių" in note for note in data["notes"])


class TestVerdictBand:
    """Median 2000 EUR/m²; the band is plus or minus 10 per cent, edges inside it."""

    @pytest.mark.parametrize(
        ("price", "difference", "verdict"),
        [
            (160_000, -20.0, "cheaper"),
            (179_900, -10.05, "cheaper"),
            (180_000, -10.0, "similar"),
            (200_000, 0.0, "similar"),
            (220_000, 10.0, "similar"),
            (220_100, 10.05, "dearer"),
            (260_000, 30.0, "dearer"),
        ],
    )
    def test_edges(self, client, price, difference, verdict):
        subject = ad(price=price)
        comparables(5)

        data = context(client, subject)

        assert data["median"] == 2000.0
        assert data["difference_pct"] == pytest.approx(difference, abs=0.05)
        assert data["verdict"] == verdict

    def test_the_band_is_a_setting(self, client):
        subject = ad(price=250_000)  # +25 %
        comparables(5)

        with override_settings(MARKET_VERDICT_BAND_PCT=30):
            assert context(client, subject)["verdict"] == "similar"

    def test_verdict_for_is_exact_on_the_edge(self):
        band = Decimal("10")
        assert market.verdict_for(Decimal("-10"), band) == "similar"
        assert market.verdict_for(Decimal("10"), band) == "similar"
        assert market.verdict_for(Decimal("-10.0001"), band) == "cheaper"
        assert market.verdict_for(Decimal("10.0001"), band) == "dearer"


# --- Plots against houses ---------------------------------------------------------------------


class TestPlotsAndHouses:
    def test_a_plot_is_compared_by_plot_size_in_euro_per_are(self, client):
        subject = make(
            KRETINGA, property_type="plot", price=Decimal("20000"), plot_area_ares=Decimal("10")
        )  # 2000 EUR/a
        for price in (10_000, 15_000, 20_000, 25_000, 30_000):
            make(NEAR, property_type="plot", price=Decimal(price), plot_area_ares=Decimal("10"))
        comparables(6)  # houses nearby must not count for a plot

        data = context(client, subject)

        assert data["unit"] == "€/a"
        assert data["rule"]["basis"] == "plot_area"
        assert data["rule"]["size_unit"] == "a"
        assert data["sample_size"] == 5
        assert data["median"] == 2000.0
        assert data["verdict"] == "similar"

    def test_a_plot_ignores_living_area_and_a_house_ignores_plot_size(self, client):
        plot = make(
            KRETINGA,
            property_type="plot",
            price=Decimal("20000"),
            plot_area_ares=Decimal("10"),
            area_sqm=Decimal("5000"),
        )
        make(
            NEAR,
            property_type="plot",
            price=Decimal("20000"),
            plot_area_ares=Decimal("10"),
            area_sqm=None,
        )
        house = ad(plot_area_ares=Decimal("5"))
        ad(NEAR, plot_area_ares=Decimal("500"))

        assert context(client, plot)["sample_size"] == 1
        assert context(client, house)["sample_size"] == 1

    def test_a_rent_is_priced_per_month(self, client):
        subject = ad(listing_type="rent", price=500, area=50)
        data = context(client, subject)
        assert data["unit"] == "€/m² per mėn."
        assert "nuoma" in data["rule"]["text"]


# --- Cannot compare ---------------------------------------------------------------------------


class TestCannotCompare:
    def test_no_price(self, client):
        comparables(6)
        data = context(client, ad(price=None))

        assert data["status"] == "cannot_compare"
        assert data["reason"] == "no_price"
        assert "kaina" in data["reason_text"]
        assert data["verdict"] is None and data["median"] is None
        assert data["sample_size"] == 0

    def test_a_price_of_zero_is_no_price(self, client):
        assert context(client, ad(price=0))["reason"] == "no_price"

    def test_no_size(self, client):
        comparables(6)
        data = context(client, ad(area=None))

        assert data["status"] == "cannot_compare"
        assert data["reason"] == "no_size"
        assert "gyvenamasis plotas" in data["reason_text"]
        assert data["rule"]["size_min"] is None

    def test_a_plot_without_plot_size_names_the_plot_size(self, client):
        plot = make(KRETINGA, property_type="plot", price=Decimal("1000"), area_sqm=Decimal("50"))
        data = context(client, plot)

        assert data["reason"] == "no_size"
        assert "sklypo plotas" in data["reason_text"]

    def test_no_price_wins_over_no_size(self, client):
        assert context(client, ad(price=None, area=None))["reason"] == "no_price"


# --- Approximate pins -------------------------------------------------------------------------


class TestApproximatePins:
    def test_a_town_level_subject_is_flagged(self, client):
        subject = ad(location_precision="city")
        comparables(5)

        data = context(client, subject)

        assert data["subject_location_approximate"] is True
        assert data["status"] == "ok"  # still compared
        assert any("apytiksliai" in note for note in data["notes"])

    def test_an_unrecorded_precision_is_flagged_like_a_town_level_pin(self, client):
        # Older rows carry no precision; the card, the ad page and the map call them approximate.
        data = context(client, ad(location_precision=""))

        assert data["subject_location_approximate"] is True

    @pytest.mark.parametrize("precision", ["exact", "street"])
    def test_other_precisions_are_not_flagged(self, client, precision):
        data = context(client, ad(location_precision=precision))
        assert data["subject_location_approximate"] is False

    def test_town_level_comparables_count_and_are_counted(self, client):
        subject = ad()
        comparables(3, location_precision="exact")
        comparables(2, location_precision="city")

        data = context(client, subject)

        assert data["sample_size"] == 5
        assert data["approximate_comparables"] == 2
        assert any("2 iš 5" in note for note in data["notes"])

    def test_no_approximate_note_when_none(self, client):
        subject = ad(location_precision="exact")
        comparables(5, location_precision="exact")
        data = context(client, subject)
        assert data["approximate_comparables"] == 0
        assert len(data["notes"]) == 1


# --- Similar ads ------------------------------------------------------------------------------


class TestSimilarAds:
    def test_closest_first_by_price_size_and_distance(self, client):
        subject = ad(price=200_000, area=100)
        far_price = ad(NEAR, price=300_000, area=100)  # price off by 50 %
        far_size = ad(NEAR, price=200_000, area=125)  # size near the window edge
        far_away = ad(MID, price=200_000, area=100)  # ~5.5 km
        best = ad(NEAR, price=200_000, area=100)  # ~3.3 km, same price and size
        better = ad(KRETINGA, price=200_000, area=100)  # same place, price and size

        data = similar(client, subject)

        assert similar_ids(data) == [better.pk, best.pk, far_away.pk, far_price.pk, far_size.pk]
        scores = [row["similarity_score"] for row in data["results"]]
        assert scores == sorted(scores)
        assert scores[0] < 0.01

    def test_ties_go_to_the_lower_id(self, client):
        subject = ad()
        first, second = ad(NEAR), ad(NEAR)
        assert similar_ids(similar(client, subject)) == [first.pk, second.pk]

    def test_limit_and_candidate_count(self, client):
        subject = ad()
        comparables(8)

        data = similar(client, subject, limit=3)

        assert len(data["results"]) == 3
        assert data["limit"] == 3
        assert data["candidates"] == 8

    def test_default_limit_is_six(self, client):
        subject = ad()
        comparables(9)
        assert len(similar(client, subject)["results"]) == 6

    @pytest.mark.parametrize("limit", [0, 21, -1])
    def test_limit_out_of_range_is_422(self, client, limit):
        resp = client.get(f"/api/market/similar/{ad().pk}", {"limit": limit})
        assert resp.status_code == 422

    def test_leaves_out_inactive_hidden_excluded_and_own_property(self, client):
        subject = ad()
        keep = ad(NEAR)
        ad(NEAR, is_active=False)
        excluded = ad(NEAR)
        ExcludedListing.objects.create(listing=excluded)
        twin = ad(NEAR, source="skelbiu")
        cluster(subject, twin)
        hidden = ad(MID)
        dislike(MID, radius_m=300)

        data = similar(client, subject)

        assert similar_ids(data) == [keep.pk]
        assert hidden.pk not in similar_ids(data)

    @pytest.mark.parametrize("how", ["hidden", "rejected"])
    def test_leaves_out_properties_the_owner_set_aside(self, client, how):
        subject = ad()
        keep = ad(NEAR)
        gone = ad(NEAR)
        alone = ad(NEAR, source="domoplius")
        twin = ad(NEAR, source="skelbiu")
        cluster(alone, twin, canonical=alone)
        mark = {"hidden_at": timezone.now()} if how == "hidden" else {"stage": "rejected"}
        ListingMark.objects.create(listing=gone, **mark)
        ListingMark.objects.create(listing=twin, **mark)  # the mark is on the other portal's copy

        data = similar(client, subject)

        assert similar_ids(data) == [keep.pk]
        assert data["candidates"] == 1

    def test_a_set_aside_property_still_counts_in_the_market_statistics(self, client):
        subject = ad()
        comparables(4)
        ListingMark.objects.create(listing=ad(NEAR), stage="rejected")

        assert context(client, subject)["sample_size"] == 5
        assert similar(client, subject)["candidates"] == 4

    def test_is_the_same_sample_as_the_context_minus_what_the_owner_hid(self, client):
        subject = ad()
        comparables(5)
        ad(MID)
        dislike(MID, radius_m=300)

        assert context(client, subject)["sample_size"] == 6
        assert similar(client, subject)["candidates"] == 5

    def test_a_clustered_property_is_listed_once(self, client):
        subject = ad()
        a, b = ad(NEAR, source="domoplius"), ad(NEAR, source="skelbiu")
        cluster(a, b, canonical=a)

        data = similar(client, subject)

        assert similar_ids(data) == [a.pk]
        assert [s["source"] for s in data["results"][0]["sources"]] == ["domoplius", "skelbiu"]

    def test_rows_are_list_items_plus_distance_and_score(self, client):
        subject = ad()
        ad(NEAR, photo_urls=["https://x/1.jpg"], title="Namas Kretingoje")
        ListingMark.objects.create(listing=ad(NEAR), is_favourite=True, note="gražus")

        data = similar(client, subject)
        listed = client.get("/api/listings/").json()["results"][0]

        row = data["results"][0]
        assert set(listed) <= set(row)
        assert set(row) - set(listed) == {"distance_m", "similarity_score"}
        assert row["title"] == "Namas Kretingoje"
        assert row["photo_urls"] == ["https://x/1.jpg"]
        assert 3000 < row["distance_m"] < 3700
        assert data["results"][1]["is_favourite"] is True
        assert data["results"][1]["note"] == "gražus"

    def test_a_home_distance_limit_does_not_hide_similar_ads(self, client):
        from apps.personal.tests.test_feed import set_home

        subject = ad()
        similar_ad = ad(NEAR)
        set_home(PALANGA, max_distance=1000)

        data = similar(client, subject)

        assert similar_ids(data) == [similar_ad.pk]
        assert data["results"][0]["home_distance_m"] is not None

    def test_the_subject_without_a_price_still_has_similar_ads(self, client):
        subject = ad(price=None)
        near, far = ad(NEAR), ad(MID)

        data = similar(client, subject)

        assert data["reason"] is None
        assert similar_ids(data) == [near.pk, far.pk]

    def test_the_subject_without_a_size_has_none_and_says_why(self, client):
        subject = ad(area=None)
        comparables(3)

        data = similar(client, subject)

        assert data["results"] == []
        assert data["reason"] == "no_size"
        assert "gyvenamasis plotas" in data["reason_text"]

    def test_nothing_similar_is_an_empty_list(self, client):
        data = similar(client, ad())
        assert data["results"] == [] and data["reason"] is None and data["candidates"] == 0

    def test_plots_are_matched_to_plots(self, client):
        plot = make(
            KRETINGA, property_type="plot", price=Decimal("20000"), plot_area_ares=Decimal("10")
        )
        match = make(
            NEAR, property_type="plot", price=Decimal("21000"), plot_area_ares=Decimal("11")
        )
        comparables(3)

        assert similar_ids(similar(client, plot)) == [match.pk]


class TestSimilarityScore:
    def test_score_is_the_mean_of_price_size_and_distance_terms(self):
        subject = market.subject_of(ad(price=200_000, area=100))
        rule = market.current_rule()

        score = market.similarity_score(
            price=Decimal("220000"),  # 10 % off -> 0.1
            size=Decimal("115"),  # 15 of a 30 half-width -> 0.5
            distance_m=2500.0,  # 2500 of 10 000 -> 0.25
            subject=subject,
            rule=rule,
        )

        assert score == pytest.approx((0.1 + 0.5 + 0.25) / 3, abs=1e-4)

    def test_terms_are_capped_at_one(self):
        subject = market.subject_of(ad(price=200_000, area=100))
        score = market.similarity_score(
            price=Decimal("2000000"),
            size=Decimal("100"),
            distance_m=99_999.0,
            subject=subject,
            rule=market.current_rule(),
        )
        assert score == pytest.approx((1 + 0 + 1) / 3, abs=1e-4)

    def test_without_a_subject_price_the_price_term_is_left_out(self):
        subject = market.subject_of(ad(price=None, area=100))
        score = market.similarity_score(
            price=Decimal("999"),
            size=Decimal("100"),
            distance_m=5000.0,
            subject=subject,
            rule=market.current_rule(),
        )
        assert score == pytest.approx((0 + 0.5) / 2, abs=1e-4)


# --- Query cost -------------------------------------------------------------------------------


def _queries(client, url) -> int:
    with CaptureQueriesContext(connection) as captured:
        assert client.get(url).status_code == 200
    return len(captured)


class TestQueryCount:
    def test_context_costs_the_same_for_a_small_and_a_big_sample(self, client):
        subject = ad()
        comparables(2)
        small = _queries(client, f"/api/market/context/{subject.pk}")
        comparables(20, location_precision="city")
        big = _queries(client, f"/api/market/context/{subject.pk}")

        assert small == big
        assert big == 2  # the ad, the comparables

    def test_a_context_that_cannot_compare_asks_only_for_the_ad(self, client):
        assert _queries(client, f"/api/market/context/{ad(price=None).pk}") == 1

    def test_similar_costs_the_same_for_a_small_and_a_big_sample(self, client):
        subject = ad()
        dislike(MID, radius_m=300)
        UserSettings.load()  # the first read creates the row; not part of the cost
        others = comparables(3)
        ListingMark.objects.create(listing=others[0], is_favourite=True, note="x")
        cluster(others[2], ad(NEAR, source="skelbiu", is_active=False))
        small = _queries(client, f"/api/market/similar/{subject.pk}?limit=6")
        others += comparables(17)
        for listing in others[1:10]:
            ListingMark.objects.create(listing=listing, is_favourite=True, note="x")
        for listing in others[10:16]:
            cluster(listing, ad(NEAR, source="skelbiu", is_active=False))
        big = _queries(client, f"/api/market/similar/{subject.pk}?limit=6")

        assert small == big
        # the ad, its candidates, settings, the page, sources (2), hiders, marks
        assert big == 8
