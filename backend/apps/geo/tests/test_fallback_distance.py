"""A hit from a query that leaves out the municipality the address names must lie near that
municipality (owner-layer review F7): village and street names repeat across Lithuania, and a
hit is cached for good."""

from unittest.mock import MagicMock, patch

import pytest
from django.contrib.gis.geos import Point
from django.test import override_settings
from django.utils import timezone

from apps.geo.geocoder import cache_key, geocode
from apps.geo.lt_address import geocode_queries
from apps.geo.models import GeocodeCache

GET = "apps.geo.geocoder.requests.get"
ADDRESS = "Kretingos r. sav., Stančiuose, Žinių g."
MUNICIPALITY = "Kretingos rajono savivaldybė"
FALLBACK = "Žinių g., Stančiai"  # a candidate without the municipality
KRETINGA_DISTRICT = ("55.8835", "21.2420")  # the municipality's own point
NEAR = ("55.9010", "21.2650")  # Stančiai, about 2.5 km from it
FAR = ("54.9000", "23.9000")  # a same-named place near Kaunas, about 200 km away


def result(lat: str, lon: str, rank: int = 26, name: str = "Žinių g., Stančiai") -> dict:
    return {"lat": lat, "lon": lon, "place_rank": rank, "display_name": name}


def nominatim(answers: dict[str, list[dict]]):
    """A requests.get stand-in that answers by query text; unknown queries match nothing."""

    def get(url, params, timeout):
        response = MagicMock()
        response.json.return_value = answers.get(params["q"], [])
        return response

    return get


def asked(get) -> list[str]:
    return [c.kwargs["params"]["q"] for c in get.call_args_list]


class TestCandidatesCarryTheMunicipality:
    def test_the_named_municipality_is_the_anchor(self):
        queries = geocode_queries(ADDRESS)

        assert queries.anchor == MUNICIPALITY
        # The list itself is unchanged: most specific first, original last.
        assert queries[0] == f"Žinių g., Stančiai, {MUNICIPALITY}"
        assert "Žinių g., Stančiai" in queries
        assert queries[-1] == ADDRESS

    def test_an_address_without_a_municipality_has_no_anchor(self):
        assert geocode_queries("Stančiuose, Žinių g.").anchor == ""


@pytest.mark.django_db
class TestFallbackDistance:
    def test_a_far_fallback_hit_is_refused(self):
        answers = {"Žinių g., Stančiai": [result(*FAR)], MUNICIPALITY: [result(*KRETINGA_DISTRICT)]}
        with patch(GET, side_effect=nominatim(answers)):
            hit = geocode(geocode_queries(ADDRESS))

        assert hit is None

    def test_a_far_hit_is_skipped_for_a_later_one_near_the_municipality(self):
        answers = {
            "Žinių g., Stančiai": [result(*FAR)],
            "Stančiai": [result(*NEAR, rank=19, name="Stančiai")],
            MUNICIPALITY: [result(*KRETINGA_DISTRICT)],
        }
        with patch(GET, side_effect=nominatim(answers)):
            hit = geocode(geocode_queries(ADDRESS))

        assert hit is not None
        assert hit.query == "Stančiai"
        assert (hit.lat, hit.lng) == (float(NEAR[0]), float(NEAR[1]))

    def test_a_near_fallback_hit_is_kept(self):
        answers = {FALLBACK: [result(*NEAR)], MUNICIPALITY: [result(*KRETINGA_DISTRICT)]}
        with patch(GET, side_effect=nominatim(answers)):
            hit = geocode(geocode_queries(ADDRESS))

        assert hit is not None
        assert (hit.query, hit.precision) == ("Žinių g., Stančiai", "street")

    def test_a_hit_of_the_query_naming_the_municipality_costs_no_extra_lookup(self):
        first = f"Žinių g., Stančiai, {MUNICIPALITY}"
        with patch(GET, side_effect=nominatim({first: [result(*NEAR)]})) as get:
            hit = geocode(geocode_queries(ADDRESS))

        assert hit is not None and hit.query == first
        assert asked(get) == [first]

    def test_the_anchor_is_looked_up_once_and_then_read_from_the_cache(self):
        answers = {FALLBACK: [result(*NEAR)], MUNICIPALITY: [result(*KRETINGA_DISTRICT)]}
        with patch(GET, side_effect=nominatim(answers)) as get:
            geocode(geocode_queries(ADDRESS))
            geocode(geocode_queries("Kretingos r. sav., Stančiuose, Žinių g. 3"))

        assert asked(get).count(MUNICIPALITY) == 1
        assert GeocodeCache.objects.get(query=cache_key(MUNICIPALITY)).found is True

    def test_an_unknown_municipality_leaves_the_hit_as_it_was(self):
        """Nothing to measure from: the hit is kept, as before this rule."""
        with patch(GET, side_effect=nominatim({"Žinių g., Stančiai": [result(*FAR)]})):
            hit = geocode(geocode_queries(ADDRESS))

        assert hit is not None and hit.query == "Žinių g., Stančiai"

    def test_an_address_without_a_municipality_is_not_checked(self):
        with patch(GET, side_effect=nominatim({"Žinių g., Stančiai": [result(*FAR)]})) as get:
            hit = geocode(geocode_queries("Stančiuose, Žinių g."))

        assert hit is not None
        assert MUNICIPALITY not in asked(get)

    def test_a_far_hit_cached_before_the_rule_is_refused_on_read(self):
        """Old cache rows are not deleted and need no clean-up: the rule runs on every read."""
        now = timezone.now()
        for query, (lat, lon) in (("Žinių g., Stančiai", FAR), (MUNICIPALITY, KRETINGA_DISTRICT)):
            GeocodeCache.objects.create(
                query=cache_key(query),
                found=True,
                location=Point(float(lon), float(lat), srid=4326),
                precision="street",
                checked_at=now,
            )
        with patch(GET, side_effect=nominatim({})):
            hit = geocode(geocode_queries(ADDRESS))

        assert hit is None
        assert GeocodeCache.objects.filter(query=cache_key(FALLBACK), found=True).exists()

    @override_settings(GEOCODE_FALLBACK_MAX_KM=1)
    def test_the_distance_is_a_setting(self):
        answers = {FALLBACK: [result(*NEAR)], MUNICIPALITY: [result(*KRETINGA_DISTRICT)]}
        with patch(GET, side_effect=nominatim(answers)):
            hit = geocode(geocode_queries(ADDRESS))

        assert hit is None
