from datetime import timedelta
from unittest.mock import MagicMock, patch

import pytest
import requests
from django.utils import timezone

from apps.geo import geocoder
from apps.geo.geocoder import GeocoderUnavailable, geocode
from apps.geo.models import GeocodeCache

GET = "apps.geo.geocoder.requests.get"


def answer(*results):
    """A requests response carrying Nominatim `results`."""
    response = MagicMock()
    response.json.return_value = list(results)
    return response


def house(lat="55.9", lon="21.2", rank=30, name="Žinių g. 5, Stančiai"):
    return {"lat": lat, "lon": lon, "place_rank": rank, "display_name": name}


def server_error():
    response = MagicMock()
    response.raise_for_status.side_effect = requests.HTTPError("503 Service Unavailable")
    return response


@pytest.mark.django_db
class TestCache:
    @patch(GET)
    def test_second_lookup_is_served_from_the_cache(self, get):
        get.return_value = answer(house())

        first = geocode(["Žinių g., Stančiai"])
        second = geocode(["Žinių g., Stančiai"])

        assert get.call_count == 1
        assert first.from_cache is False
        assert second.from_cache is True
        assert (second.lat, second.lng, second.precision) == (55.9, 21.2, "exact")
        assert second.display_name == "Žinių g. 5, Stančiai"
        row = GeocodeCache.objects.get()
        assert row.hits == 1
        assert row.found is True

    @patch(GET)
    def test_key_is_folded_and_whitespace_collapsed(self, get):
        get.return_value = answer(house())

        geocode(["Žinių g.,  Stančiai"])
        hit = geocode(["zinių g., STANCIAI"])

        assert get.call_count == 1
        assert hit.from_cache is True
        assert GeocodeCache.objects.get().query == "ziniu g., stanciai"

    @patch(GET)
    def test_key_is_cut_to_the_column_length(self, get):
        get.return_value = answer(house())
        long_query = "Labai ilga gatvė " * 40

        geocode([long_query])

        assert len(GeocodeCache.objects.get().query) == 300

    @patch(GET)
    def test_coordinates_survive_the_database_round_trip(self, get):
        get.return_value = answer(house(lat="55.123456", lon="21.654321"))
        geocode(["Kretinga"])

        hit = geocode(["Kretinga"])

        assert hit.lat == pytest.approx(55.123456)
        assert hit.lng == pytest.approx(21.654321)

    @patch(GET)
    def test_a_miss_is_cached_and_trusted_within_the_ttl(self, get, settings):
        settings.GEOCODE_NEGATIVE_TTL_DAYS = 7
        get.return_value = answer()

        assert geocode(["Nežinomas kaimas"]) is None
        GeocodeCache.objects.update(checked_at=timezone.now() - timedelta(days=6))
        assert geocode(["Nežinomas kaimas"]) is None

        assert get.call_count == 1
        row = GeocodeCache.objects.get()
        assert row.found is False
        assert row.hits == 1

    @patch(GET)
    def test_a_miss_is_asked_again_after_the_ttl(self, get, settings):
        settings.GEOCODE_NEGATIVE_TTL_DAYS = 7
        get.return_value = answer()
        geocode(["Naujas kaimas"])
        old = timezone.now() - timedelta(days=8)
        GeocodeCache.objects.update(checked_at=old)

        get.return_value = answer(house(rank=19))
        hit = geocode(["Naujas kaimas"])

        assert get.call_count == 2
        assert hit.precision == "city"
        row = GeocodeCache.objects.get()
        assert row.found is True
        assert row.checked_at > old
        assert GeocodeCache.objects.count() == 1

    @patch(GET)
    def test_a_stale_miss_that_is_still_a_miss_moves_checked_at(self, get, settings):
        settings.GEOCODE_NEGATIVE_TTL_DAYS = 7
        get.return_value = answer()
        geocode(["Dar nėra"])
        old = timezone.now() - timedelta(days=8)
        GeocodeCache.objects.update(checked_at=old)

        assert geocode(["Dar nėra"]) is None

        assert GeocodeCache.objects.get().checked_at > old

    @patch(GET)
    def test_a_hit_does_not_expire(self, get, settings):
        settings.GEOCODE_NEGATIVE_TTL_DAYS = 7
        get.return_value = answer(house())
        geocode(["Kretinga"])
        GeocodeCache.objects.update(checked_at=timezone.now() - timedelta(days=400))

        assert geocode(["Kretinga"]).from_cache is True
        assert get.call_count == 1

    @patch(GET)
    def test_a_writer_that_won_the_race_does_not_break_the_second(self, get):
        def other_worker_writes_first(*args, **kwargs):
            GeocodeCache.objects.create(query="kretinga", found=False)
            return answer(house(rank=19))

        get.side_effect = other_worker_writes_first

        hit = geocode(["Kretinga"])

        assert hit.precision == "city"
        row = GeocodeCache.objects.get()  # one row, no IntegrityError
        assert row.found is True


@pytest.mark.django_db
class TestQueries:
    @patch(GET)
    def test_queries_are_tried_in_order_and_the_first_hit_wins(self, get):
        get.side_effect = [answer(), answer(house(rank=26)), answer(house(rank=19))]

        # Place names, not one-letter stand-ins: a one-letter part names no place and is
        # refused unasked (lt_address.is_place_query).
        hit = geocode(["Žinių g., Stančiai", "Stančiai", "Kretinga"])

        assert [call.kwargs["params"]["q"] for call in get.call_args_list] == [
            "Žinių g., Stančiai",
            "Stančiai",
        ]
        assert hit.query == "Stančiai"
        assert hit.precision == "street"

    @patch(GET)
    def test_all_queries_missing_gives_none(self, get):
        get.return_value = answer()

        assert geocode(["Stančiai", "Kretinga"]) is None
        assert GeocodeCache.objects.filter(found=False).count() == 2

    @patch(GET)
    def test_a_cached_miss_is_skipped_for_the_next_query_without_a_call(self, get):
        get.return_value = answer()
        geocode(["specific"])
        get.reset_mock()
        get.return_value = answer(house(rank=19))

        hit = geocode(["specific", "broad"])

        assert [call.kwargs["params"]["q"] for call in get.call_args_list] == ["broad"]
        assert hit.query == "broad"

    @patch(GET)
    def test_duplicate_and_blank_queries_are_asked_once_or_not_at_all(self, get):
        get.return_value = answer()

        assert geocode(["Kretinga", " kretinga ", "", "   "]) is None

        assert get.call_count == 1

    def test_no_queries_gives_none(self):
        assert geocode([]) is None

    @patch(GET)
    def test_the_request_is_limited_to_lithuania_and_one_result(self, get):
        get.return_value = answer(house())

        geocode(["Kretinga"])

        params = get.call_args.kwargs["params"]
        assert params["countrycodes"] == "lt"
        assert params["limit"] == 1
        assert get.call_args.kwargs["timeout"] == 5


class TestPrecision:
    @pytest.mark.parametrize(
        ("result", "expected"),
        [
            ({"place_rank": 30}, "exact"),
            ({"place_rank": 26}, "street"),
            ({"place_rank": 29}, "street"),
            ({"place_rank": 25}, "city"),
            ({"place_rank": 19}, "city"),
            ({"class": "building", "type": "house"}, "exact"),
            ({"class": "highway", "type": "residential"}, "street"),
            ({"class": "place", "type": "village"}, "city"),
            ({}, "city"),
        ],
    )
    def test_mapping(self, result, expected):
        assert geocoder.precision_from_nominatim(result) == expected

    def test_is_better_orders_exact_over_street_over_city_over_blank(self):
        assert geocoder.is_better("street", "city")
        assert geocoder.is_better("exact", "street")
        assert geocoder.is_better("city", "")
        assert not geocoder.is_better("city", "city")
        assert not geocoder.is_better("city", "street")
        assert not geocoder.is_better("", "city")


@pytest.mark.django_db
class TestOutage:
    @patch(GET)
    def test_a_network_failure_is_not_an_answer(self, get):
        get.side_effect = requests.ConnectionError("refused")

        with pytest.raises(GeocoderUnavailable):
            geocode(["Žinių g., Stančiai"])

        assert GeocodeCache.objects.count() == 0
        assert get.call_count == 2  # one retry
        geocoder._sleep.assert_called_once_with(0.5)

    @patch(GET)
    def test_a_5xx_is_not_an_answer(self, get):
        get.return_value = server_error()

        with pytest.raises(GeocoderUnavailable):
            geocode(["Kretinga"])

        assert GeocodeCache.objects.count() == 0

    @patch(GET)
    def test_junk_json_is_not_an_answer(self, get):
        bad = MagicMock()
        bad.json.side_effect = ValueError("not json")
        get.return_value = bad

        with pytest.raises(GeocoderUnavailable):
            geocode(["Kretinga"])

        assert GeocodeCache.objects.count() == 0

    @patch(GET)
    def test_a_hit_without_coordinates_is_not_an_answer(self, get):
        get.return_value = answer({"display_name": "Kretinga"})

        with pytest.raises(GeocoderUnavailable):
            geocode(["Kretinga"])

        assert GeocodeCache.objects.count() == 0

    @patch(GET)
    def test_the_retry_can_succeed(self, get):
        get.side_effect = [requests.Timeout("slow"), answer(house())]

        hit = geocode(["Kretinga"])

        assert hit.precision == "exact"
        assert get.call_count == 2
        assert not geocoder._breaker.is_open()

    @patch(GET)
    def test_an_outage_after_a_miss_keeps_the_miss(self, get):
        get.side_effect = [answer(), requests.ConnectionError("x"), requests.ConnectionError("x")]

        with pytest.raises(GeocoderUnavailable):
            geocode(["specific", "broad"])

        assert list(GeocodeCache.objects.values_list("query", "found")) == [("specific", False)]


@pytest.mark.django_db
class TestCircuitBreaker:
    @pytest.fixture
    def clock(self):
        now = [1000.0]
        with patch.object(geocoder, "_clock", lambda: now[0]):
            yield now

    @patch(GET)
    def test_after_a_failure_the_next_lookups_fail_fast(self, get, clock):
        get.side_effect = requests.ConnectionError("refused")
        with pytest.raises(GeocoderUnavailable):
            geocode(["one"])
        assert get.call_count == 2

        with pytest.raises(GeocoderUnavailable):
            geocode(["two"])
        with pytest.raises(GeocoderUnavailable):
            geocode(["three"])

        assert get.call_count == 2  # no more calls, no more waiting
        assert geocoder._sleep.call_count == 1

    @patch(GET)
    def test_the_breaker_closes_after_its_time(self, get, clock, settings):
        settings.GEOCODE_BREAKER_S = 30
        get.side_effect = requests.ConnectionError("refused")
        with pytest.raises(GeocoderUnavailable):
            geocode(["one"])

        clock[0] += 29
        with pytest.raises(GeocoderUnavailable):
            geocode(["two"])
        assert get.call_count == 2

        clock[0] += 2
        get.side_effect = None
        get.return_value = answer(house())
        assert geocode(["two"]).precision == "exact"
        assert get.call_count == 3

    @patch(GET)
    def test_cached_answers_are_still_served_while_it_is_open(self, get, clock):
        get.return_value = answer(house())
        geocode(["Kretinga"])
        get.side_effect = requests.ConnectionError("refused")
        with pytest.raises(GeocoderUnavailable):
            geocode(["Palanga"])

        hit = geocode(["Kretinga"])

        assert hit.from_cache is True
        assert get.call_count == 3  # 1 hit + the failed pair, nothing since

    @patch(GET)
    def test_a_success_closes_it(self, get, clock):
        get.side_effect = [requests.ConnectionError("x"), requests.ConnectionError("x")]
        with pytest.raises(GeocoderUnavailable):
            geocode(["one"])
        assert geocoder._breaker.is_open()

        clock[0] += 31
        get.side_effect = None
        get.return_value = answer(house())
        geocode(["two"])

        assert not geocoder._breaker.is_open()
