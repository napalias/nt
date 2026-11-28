"""The geocoder refuses a query that names no place (lt_address.is_place_query), whoever sends
it and also when the live cache already holds it as found: "k." → Taxiway K in Šiauliai (440
hits), "m., kretingos, ..." → M. Valančiaus g. in Salantai (370 hits). No row is deleted."""

from unittest.mock import patch

import pytest
from django.contrib.gis.geos import Point
from django.utils import timezone

from apps.geo.geocoder import cache_key, geocode
from apps.geo.models import GeocodeCache

GET = "apps.geo.geocoder.requests.get"
TAXIWAY_K = Point(23.3306, 55.8996, srid=4326)
VALANCIAUS_SALANTAI = Point(21.5690, 56.0570, srid=4326)
KRETINGA = Point(21.2420, 55.8835, srid=4326)


def cached(query: str, point: Point, precision: str = "exact", hits: int = 0) -> GeocodeCache:
    return GeocodeCache.objects.create(
        query=cache_key(query),
        found=True,
        location=point,
        precision=precision,
        checked_at=timezone.now(),
        hits=hits,
    )


@pytest.mark.django_db
class TestQueryGuard:
    def test_a_cached_abbreviation_is_never_used(self):
        row = cached("k.", TAXIWAY_K, hits=440)

        with patch(GET) as get:
            assert geocode(["k."]) is None

        get.assert_not_called()
        row.refresh_from_db()
        assert (row.found, row.hits) == (True, 440)  # kept as it was, not read

    def test_the_next_query_is_tried_instead(self):
        cached("m., kretingos, kretingos rajono savivaldybe", VALANCIAUS_SALANTAI, "street")
        cached("Kretinga, Kretingos rajono savivaldybė", KRETINGA, "city")

        with patch(GET) as get:
            hit = geocode(
                [
                    "m., Kretingos, Kretingos rajono savivaldybė",
                    "Kretinga, Kretingos rajono savivaldybė",
                ]
            )

        get.assert_not_called()
        assert hit is not None and hit.query == "Kretinga, Kretingos rajono savivaldybė"

    @pytest.mark.parametrize(
        "query", ["k.", "mstl.", "vs.", "km.", "5", "12", "g.3b", "m., Salantų"]
    )
    def test_an_uncached_one_is_never_asked(self, query):
        with patch(GET) as get:
            assert geocode([query]) is None

        get.assert_not_called()
        assert not GeocodeCache.objects.exists()
