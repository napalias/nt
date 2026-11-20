"""apps/personal/queries.py against real PostGIS rows."""

from datetime import timedelta

import pytest
from django.contrib.gis.geos import Point
from django.utils import timezone
from model_bakery import baker

from apps.classifier.models import ListingCluster
from apps.listings.models import Listing
from apps.personal.models import DislikedLocation, UserSettings
from apps.personal.queries import (
    annotate_hidden,
    annotate_home_distance,
    hiding_locations,
    home_point,
    matches,
    one_per_property,
    sources_for,
    visible,
    with_keywords,
    within_home_distance,
    word_start_regex,
)

pytestmark = pytest.mark.django_db

LNG, LAT = 21.2420, 55.8835  # Kretinga
METRES_PER_DEGREE_LAT = 111_340  # meridian degree at 55.9° N, close enough for 100 m margins


def north(metres: float) -> Point:
    """A point `metres` due north of Kretinga."""
    return Point(LNG, LAT + metres / METRES_PER_DEGREE_LAT, srid=4326)


def listing(**fields) -> Listing:
    fields.setdefault("location", north(0))
    return baker.make(Listing, **fields)


def ids(qs) -> set[int]:
    return set(qs.values_list("pk", flat=True))


def cluster(members: list[Listing], canonical: Listing | None = None) -> ListingCluster:
    made = baker.make(ListingCluster, confidence=0.9, reasoning="test", canonical=canonical)
    made.listings.set(members)
    return made


# --- Keywords ---------------------------------------------------------------------------------


class TestWordStartRegex:
    def test_stems_are_folded_and_escaped(self):
        assert word_start_regex(["Mišk", "a.b", "c++"]) == r"\m(?:misk|a\.b|c\+\+)"

    def test_blank_and_duplicate_stems_are_dropped(self):
        assert word_start_regex(["  ", "misk", "MIŠK"]) == r"\m(?:misk)"

    def test_no_stem_raises(self):
        with pytest.raises(ValueError):
            word_start_regex(["", "  "])


class TestMatches:
    def test_stem_starts_an_inflected_word(self):
        assert matches("namas prie miske", ["mišk"])

    def test_stem_inside_a_word_does_not_match(self):
        assert not matches("kamiskas namas", ["mišk"])

    def test_any_stem_is_enough(self):
        assert matches("sulinys kieme", ["mišk", "šulin"])

    def test_word_after_punctuation_counts(self):
        assert matches("sodyba,miskas", ["misk"])

    def test_regex_characters_are_literal(self):
        assert not matches("axb", ["a.b"])
        assert matches("a.b", ["a.b"])

    def test_no_stems_never_match(self):
        assert not matches("miskas", [])
        assert not matches("miskas", ["  "])


class TestWithKeywords:
    def test_inflections_and_diacritics(self):
        forest = listing(title="Namas", description="Sodyba prie MIŠKE esančio upelio")
        listing(title="Kamiškas namas", description="")  # "mišk" only mid-word
        listing(title="Butas", description="Centre")

        assert ids(with_keywords(Listing.objects.all(), ["mišk"])) == {forest.pk}
        assert ids(with_keywords(Listing.objects.all(), ["misk"])) == {forest.pk}

    def test_every_word_must_match(self):
        both = listing(title="Namas prie miško", description="Kieme šulinys")
        listing(title="Namas prie miško", description="")
        listing(title="Namas", description="Kieme šulinys")

        assert ids(with_keywords(Listing.objects.all(), ["mišk", "Šulin"])) == {both.pk}

    def test_address_and_city_are_searched(self):
        in_city = listing(
            title="Namas", description="", address_raw="Žalioji g. 5", city="Kretinga"
        )

        assert ids(with_keywords(Listing.objects.all(), ["kreting"])) == {in_city.pk}
        assert ids(with_keywords(Listing.objects.all(), ["zalioj"])) == {in_city.pk}

    def test_no_words_is_no_filter(self):
        made = {listing().pk, listing().pk}

        assert ids(with_keywords(Listing.objects.all(), [])) == made
        assert ids(with_keywords(Listing.objects.all(), ["", " "])) == made


# --- Disliked areas ---------------------------------------------------------------------------


class TestDislikedAreas:
    def test_inside_the_radius_is_hidden_outside_is_not(self):
        DislikedLocation.objects.create(location=north(0), radius_m=3000)
        inside = listing(location=north(2900))
        outside = listing(location=north(3100))

        flags = dict(annotate_hidden(Listing.objects.all()).values_list("pk", "is_hidden"))

        assert flags == {inside.pk: True, outside.pk: False}
        assert ids(visible(Listing.objects.all())) == {outside.pk}

    def test_an_inactive_location_hides_nothing(self):
        DislikedLocation.objects.create(location=north(0), radius_m=3000, is_active=False)
        near = listing(location=north(100))

        assert ids(visible(Listing.objects.all())) == {near.pk}
        assert annotate_hidden(Listing.objects.all()).get().is_hidden is False

    def test_each_location_uses_its_own_radius(self):
        small = DislikedLocation.objects.create(location=north(0), radius_m=1000)
        large = DislikedLocation.objects.create(location=north(10_000), radius_m=3000)
        near_small = listing(location=north(500))  # 0.5 km from small, 9.5 km from large
        between = listing(location=north(2000))  # 2 km from small, 8 km from large
        near_large = listing(location=north(8000))  # 8 km from small, 2 km from large

        assert ids(visible(Listing.objects.all())) == {between.pk}
        assert hiding_locations([near_small, between, near_large]) == {
            near_small.pk: [small.pk],
            between.pk: [],
            near_large.pk: [large.pk],
        }

    def test_hiding_locations_lists_every_active_hider_in_one_query(
        self, django_assert_num_queries
    ):
        first = DislikedLocation.objects.create(location=north(0), radius_m=2000)
        second = DislikedLocation.objects.create(location=north(1000), radius_m=2000)
        DislikedLocation.objects.create(location=north(500), radius_m=2000, is_active=False)
        both = listing(location=north(500))
        only_second = listing(location=north(2500))
        free = listing(location=north(9000))

        with django_assert_num_queries(1):
            result = hiding_locations([both, only_second.pk, free])

        assert result == {
            both.pk: [first.pk, second.pk],
            only_second.pk: [second.pk],
            free.pk: [],
        }

    def test_hiding_locations_of_an_empty_page_costs_nothing(self, django_assert_num_queries):
        with django_assert_num_queries(0):
            assert hiding_locations([]) == {}


# --- Home point -------------------------------------------------------------------------------


def set_home(point: Point | None) -> None:
    row = UserSettings.load()
    row.home_location = point
    row.save()


class TestHomeDistance:
    def test_distance_in_metres_from_the_home_point(self):
        set_home(north(0))
        made = listing(location=north(2000))

        distance = annotate_home_distance(Listing.objects.all()).get(pk=made.pk).home_distance_m

        assert isinstance(distance, float)
        assert distance == pytest.approx(2000, rel=0.01)

    def test_no_home_point_gives_none(self):
        listing()

        assert annotate_home_distance(Listing.objects.all()).get().home_distance_m is None

    def test_within_keeps_only_listings_near_home(self):
        set_home(north(0))
        near = listing(location=north(4000))
        listing(location=north(6000))

        assert ids(within_home_distance(Listing.objects.all(), 5000)) == {near.pk}

    def test_no_home_point_hides_nothing(self):
        made = {listing(location=north(4000)).pk, listing(location=north(60_000)).pk}

        assert ids(within_home_distance(Listing.objects.all(), 5000)) == made

    def test_no_limit_hides_nothing(self):
        set_home(north(0))
        made = {listing(location=north(60_000)).pk}

        assert ids(within_home_distance(Listing.objects.all(), None)) == made

    def test_a_given_home_point_skips_the_settings_query(self, django_assert_num_queries):
        near = listing(location=north(1000))
        listing(location=north(9000))

        with django_assert_num_queries(1):
            assert ids(within_home_distance(Listing.objects.all(), 5000, home=north(0))) == {
                near.pk
            }

    def test_home_point_reads_settings(self):
        assert home_point() is None
        set_home(north(0))
        assert home_point() is not None


# --- One row per property ---------------------------------------------------------------------


class TestOnePerProperty:
    def test_a_listing_in_no_cluster_is_kept(self):
        alone = listing()

        assert ids(one_per_property(Listing.objects.all())) == {alone.pk}

    def test_an_active_canonical_represents_its_cluster(self):
        now = timezone.now()
        canonical = listing(is_active=True, last_seen_at=now - timedelta(days=5))
        newer = listing(is_active=True, last_seen_at=now)
        cluster([canonical, newer], canonical=canonical)

        assert ids(one_per_property(Listing.objects.all())) == {canonical.pk}

    def test_an_inactive_canonical_gives_way_to_the_newest_active_member(self):
        now = timezone.now()
        canonical = listing(is_active=False, last_seen_at=now)
        older = listing(is_active=True, last_seen_at=now - timedelta(days=3))
        newest = listing(is_active=True, last_seen_at=now - timedelta(days=1))
        cluster([canonical, older, newest], canonical=canonical)

        assert ids(one_per_property(Listing.objects.all())) == {newest.pk}

    def test_equally_recent_active_members_tie_to_the_lowest_pk(self):
        seen = timezone.now()
        first = listing(is_active=True, last_seen_at=seen)
        second = listing(is_active=True, last_seen_at=seen)
        cluster([second, first])

        assert ids(one_per_property(Listing.objects.all())) == {min(first.pk, second.pk)}

    def test_no_active_member_falls_back_to_the_canonical(self):
        now = timezone.now()
        newest = listing(is_active=False, last_seen_at=now)
        canonical = listing(is_active=False, last_seen_at=now - timedelta(days=9))
        cluster([newest, canonical], canonical=canonical)

        assert ids(one_per_property(Listing.objects.all())) == {canonical.pk}

    def test_no_active_member_and_no_canonical_falls_back_to_the_lowest_pk(self):
        now = timezone.now()
        low = listing(is_active=False, last_seen_at=now - timedelta(days=9))
        high = listing(is_active=False, last_seen_at=now)
        cluster([high, low])

        assert ids(one_per_property(Listing.objects.all())) == {low.pk}

    def test_cluster_without_canonical_picks_the_newest_active_member(self):
        now = timezone.now()
        older = listing(is_active=True, last_seen_at=now - timedelta(days=2))
        newest = listing(is_active=True, last_seen_at=now)
        inactive = listing(is_active=False, last_seen_at=now + timedelta(days=1))
        cluster([older, newest, inactive])

        assert ids(one_per_property(Listing.objects.all())) == {newest.pk}

    def test_clusters_and_loners_mix(self):
        alone = listing()
        rep = listing(is_active=True)
        cluster([rep, listing(is_active=False)], canonical=rep)

        assert ids(one_per_property(Listing.objects.all())) == {alone.pk, rep.pk}

    def test_a_listing_in_two_clusters_appears_once(self):
        shared = listing(is_active=True)
        cluster([shared, listing(is_active=False)], canonical=shared)
        cluster([shared, listing(is_active=False)], canonical=shared)

        rows = list(one_per_property(Listing.objects.all()).values_list("pk", flat=True))

        assert rows == [shared.pk]

    def test_composes_with_other_filters_and_counts(self):
        rep = listing(is_active=True, price=100_000)
        cluster([rep, listing(is_active=True, price=90_000)], canonical=rep)
        listing(is_active=False, price=50_000)

        qs = one_per_property(Listing.objects.filter(is_active=True)).order_by("pk")

        assert qs.count() == 1
        assert list(qs[:10].values_list("pk", flat=True)) == [rep.pk]


class TestSourcesFor:
    def test_representative_first_then_active_then_source_name(self, django_assert_num_queries):
        rep = listing(source="realu", is_active=True)
        inactive = listing(source="alio", is_active=False)
        active_z = listing(source="skelbiu", is_active=True)
        active_b = listing(source="domoplius", is_active=True)
        cluster([inactive, active_z, rep, active_b], canonical=rep)
        alone = listing(source="alio")

        with django_assert_num_queries(2):
            result = sources_for([rep, alone])

        assert [member.pk for member in result[rep.pk]] == [
            rep.pk,
            active_b.pk,
            active_z.pk,
            inactive.pk,
        ]
        assert result[alone.pk] == [alone]
        assert result[rep.pk][0] is rep  # the caller's instance, annotations kept

    def test_a_page_without_clusters_costs_one_query(self, django_assert_num_queries):
        alone = listing()

        with django_assert_num_queries(1):
            assert sources_for([alone]) == {alone.pk: [alone]}

    def test_members_of_both_clusters_are_listed_once(self):
        shared = listing(source="realu", is_active=True)
        other_a = listing(source="alio", is_active=True)
        other_b = listing(source="skelbiu", is_active=True)
        cluster([shared, other_a], canonical=shared)
        cluster([shared, other_b], canonical=shared)

        assert [m.pk for m in sources_for([shared])[shared.pk]] == [
            shared.pk,
            other_a.pk,
            other_b.pk,
        ]

    def test_empty_page(self, django_assert_num_queries):
        with django_assert_num_queries(0):
            assert sources_for([]) == {}
