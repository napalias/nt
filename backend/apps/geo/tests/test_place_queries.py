"""The address parser sends the geocoder place names only (coordinator follow-up on the live
cache): "k.", "m.", "mstl.", "vs.", "km.", a bare house number, or a query whose most specific
part is such an abbreviation matched a taxiway, a shop, a cemetery or a street whose name
starts with that letter, and about 120 active ads sat on those pins.

The addresses below are the portals' own (alginosnt, capital, realu)."""

import pytest

from apps.geo.lt_address import genitive_variants, geocode_queries, is_place_query

KRETINGA_DISTRICT = "Kretingos rajono savivaldybė"


class TestSettlementAbbreviations:
    """ "Kluonalių k." is "the village of Kluonaliai": like "Kretingos r. sav." becomes the name
    Nominatim stores ("Kretingos rajono savivaldybė"), the village becomes the name OSM stores,
    the nominative "Kluonaliai". The abbreviation names the kind of place; it is not a query."""

    @pytest.mark.parametrize(
        ("address", "city", "first"),
        [
            ("Kluonalių k., Kretingos r. sav.", "", "Kluonaliai"),
            ("Padvarių k., Kretingos r. sav.", "", "Padvariai"),
            ("Rubulių k., Kretingos r. sav.", "", "Rubuliai"),
            (", Kretingos r. sav., Vydmantų k.", "Vydmantai", "Vydmantai"),
            ("Jokūbavo k., Kretingos r. sav.", "Jokūbavas", "Jokūbavas"),
            ("Žvainių k., Kretingos r. sav.", "", "Žvainiai"),
            ("Kūlupėnų k., Kretingos r. sav.", "", "Kūlupėnai"),
            ("Kretingos m., Kretingos r. sav.", "Kretinga", "Kretinga"),
            ("Salantų m., Kretingos r. sav.", "Salantai", "Salantai"),
        ],
    )
    def test_the_village_or_town_comes_first_with_its_municipality(self, address, city, first):
        queries = geocode_queries(address, city)

        assert queries[0] == f"{first}, {KRETINGA_DISTRICT}"
        assert queries.anchor == KRETINGA_DISTRICT
        assert all(is_place_query(q) for q in queries), list(queries)

    @pytest.mark.parametrize(
        ("address", "first"),
        [
            ("Rozalimo mstl., Pakruojo r. sav.", "Rozalimas, Pakruojo rajono savivaldybė"),
            ("Gintarų vs., Kretingos r. sav.", "Gintarai, Kretingos rajono savivaldybė"),
            ("Kluonalių km., Kretingos r. sav.", "Kluonaliai, Kretingos rajono savivaldybė"),
            ("Gaižiūnų glž. st., Jonavos r. sav.", "Gaižiūnai, Jonavos rajono savivaldybė"),
            ("Kūlupėnų k., Kretingos r.", "Kūlupėnai, Kretingos rajono savivaldybė"),
        ],
    )
    def test_the_other_settlement_kinds(self, address, first):
        queries = geocode_queries(address)

        assert queries[0] == first
        assert all(is_place_query(q) for q in queries), list(queries)

    def test_an_elderate_is_named_in_full_as_a_wider_area(self):
        queries = geocode_queries("Kretingos sen., Kretingos r. sav., Padvarių k.")

        assert queries[0] == f"Padvariai, Kretingos seniūnija, {KRETINGA_DISTRICT}"
        assert all("sen." not in q for q in queries[:-1])

    def test_no_candidate_is_an_abbreviation_or_starts_with_one(self):
        for address in ("Kluonalių k., Kretingos r. sav.", "Kretingos m., Kretingos r. sav."):
            for query in geocode_queries(address):
                first = query.split(",")[0].strip()
                assert first not in {"k.", "m.", "mstl.", "vs.", "km."}, (address, query)

    def test_the_genitive_endings(self):
        assert genitive_variants("Kluonalių")[0] == "Kluonaliai"
        assert genitive_variants("Kūlupėnų")[0] == "Kūlupėnai"
        assert genitive_variants("Jokūbavo") == ["Jokūbavas"]
        assert genitive_variants("Kretingos") == ["Kretinga"]
        assert genitive_variants("Plungės") == ["Plungė"]
        assert genitive_variants("Vilniaus") == ["Vilnius"]
        assert genitive_variants("Ąž") == ["Ąž"]  # too short to have an ending taken off


class TestHouseNumbersAndStreetKinds:
    def test_a_house_number_stays_with_its_street(self):
        queries = geocode_queries("Kretingos r. sav., Stančiuose, Žinių g. 5")

        assert queries[0] == f"Žinių g. 5, Stančiai, {KRETINGA_DISTRICT}"
        assert "5" not in queries

    def test_a_number_written_onto_the_street_kind_is_read_too(self):
        queries = geocode_queries("Kalno g.3b, Kretingoje")

        assert queries[0] == "Kalno g. 3b, Kretinga"
        assert all(is_place_query(q) for q in queries), list(queries)

    @pytest.mark.parametrize("junk", ["g.", "pr.", "al.", "pl.", "skg.", "k.", "sav.", "5", "12"])
    def test_a_part_that_is_only_a_kind_or_a_number_is_left_out(self, junk):
        queries = geocode_queries(f"{junk}, Kretingoje")

        assert list(queries) == ["Kretinga"]

    def test_an_address_that_names_nothing_but_numbers_sends_nothing(self):
        assert list(geocode_queries("12, 5")) == []


class TestIsPlaceQuery:
    @pytest.mark.parametrize(
        "query",
        [
            "k.",
            "m.",
            "mstl.",
            "vs.",
            "km.",
            "glž. st.",
            "sen.",
            "r.",
            "sav.",
            "g.",
            "pr.",
            "al.",
            "pl.",
            "skg.",
            "5",
            "12",
            "g.3b",
            "m., Kretingos, Kretingos rajono savivaldybė",
            "m., Salantų, Kretingos rajono savivaldybė",
            "k., Kluonalių",
            "Stančiai, 5",
            "",
        ],
    )
    def test_refused(self, query):
        assert is_place_query(query) is False

    @pytest.mark.parametrize(
        "query",
        [
            "Kretinga",
            "Kluonaliai, Kretingos rajono savivaldybė",
            "Žinių g. 5, Stančiai",
            "M. Valančiaus g., Salantai",
            "Kluonalių k., Kretingos r. sav.",
            "Kretingos r. sav., Vydmantų k.",
        ],
    )
    def test_kept(self, query):
        assert is_place_query(query) is True
