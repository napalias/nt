"""Land purpose, utilities and the reserved flag as normalize.py reads them from the shared
raw_data keys. Every purpose and feature string below is one a spider really extracts from a
saved page (scrapers/tests/fixtures, asserted in scrapers/tests/test_spider_plots.py), or one
that portals print in the same fields."""

import pytest

from apps.listings import normalize
from apps.listings.models import Listing
from apps.listings.normalize import (
    has_structured_features,
    land_purpose_from_raw,
    normalize_land_purpose,
    normalize_utilities,
    reserved_from_raw,
    utilities_from_raw,
)


def test_the_codes_match_the_model_choices():
    assert normalize.LAND_PURPOSES == tuple(Listing.LandPurpose.values)
    assert normalize.UTILITIES == tuple(Listing.Utility.values)


class TestLandPurpose:
    @pytest.mark.parametrize(
        ("text", "purpose"),
        [
            # domoplius, realu (Sklypo paskirtis row), alginosnt fixtures
            ("Namų valda", "house_plot"),
            # capital fixture
            ("Namų valdos", "house_plot"),
            # pamario-nt fixture
            ("Namo statybai", "house_plot"),
            # meguvosbustas fixture
            ("Mažaaukščių gyvenamųjų namų statybos", "house_plot"),
            # skelbiu ad titles ("9,6 aro gyvenamosios paskirties sklypas")
            ("gyvenamosios paskirties", "house_plot"),
            ("Kita – vienbučių ir dvibučių gyvenamųjų pastatų", "house_plot"),
            # realu: the purpose from a title "Parduodamas žemės ūkio paskirties sklypas ..."
            ("žemės ūkio paskirties", "agricultural"),
            ("Žemės ūkio", "agricultural"),
            ("sodų bendrijų", "agricultural"),
            ("Miškų ūkio", "forest"),
            ("Rekreacinė", "recreational"),
            ("Komercinės paskirties objektų", "commercial"),
            # realu titles "Parduodamas daugiaaukštės gyvenamosios paskirties sklypas ..."
            ("daugiaaukštės gyvenamosios paskirties", "other"),
            ("Kita", "other"),
            ("Vandens ūkio", "other"),
            ("Pagalbinio ūkio", "other"),
        ],
    )
    def test_portal_texts(self, text, purpose):
        assert normalize_land_purpose(text) == purpose

    @pytest.mark.parametrize(
        "text", ["NAMŲ VALDA", "namu valda", "  Namų   valda ", "Namų valda.", "namų valdos"]
    )
    def test_case_diacritics_and_spacing_do_not_matter(self, text):
        assert normalize_land_purpose(text) == "house_plot"

    def test_the_first_purpose_named_wins(self):
        assert normalize_land_purpose("Namų valda + žemės ūkio") == "house_plot"
        assert normalize_land_purpose("Žemės ūkio (namų valda)") == "agricultural"

    def test_codes_pass_through(self):
        for code in normalize.LAND_PURPOSES:
            assert normalize_land_purpose(code) == code
            assert normalize_land_purpose(code.upper()) == code

    @pytest.mark.parametrize("value", [None, "", "   ", "-", 12, ["Namų valda"], {"a": 1}])
    def test_blank_or_not_a_text_is_unknown(self, value):
        assert normalize_land_purpose(value) == ""


class TestUtilities:
    def test_alginosnt_feature_list(self):
        # alginosnt_detail_plot.html "Ypatybės"
        features = ["Elektra", "Vanduo", "Geodeziniai matavimai", "Asfaltuotas privažiavimas"]
        assert normalize_utilities(features) == ["electricity", "water", "paved_road"]

    def test_domoplius_labels(self):
        # domoplius `details` water/gas/sewer fields as the spider labels them
        features = ["Vanduo: Miesto", "Dujos", "Elektra", "Tvora", "Nuotekos: Vietinės"]
        assert normalize_utilities(features) == ["electricity", "water", "sewage", "gas"]

    @pytest.mark.parametrize(
        "entry",
        [
            "kadastriniai matavimai",  # meguvosbustas fixture
            "Geodeziniai matavimai",
            "Tvora",
            "Greta miško",  # alio fixture
            "Prie vandens telkinio",
            "Lietaus nuotekos",
            "Vanduo: nėra",
            "Be elektros",
            "Elektra: galima prisijungti",
            "",
        ],
    )
    def test_entries_that_name_no_utility_are_left_out(self, entry):
        assert normalize_utilities([entry]) == []

    @pytest.mark.parametrize(
        ("entry", "code"),
        [
            ("ELEKTRA", "electricity"),
            ("Elektros įvadas", "electricity"),
            ("Miesto vandentiekis", "water"),
            ("Vandens tiekimas", "water"),
            ("Miesto kanalizacija", "sewage"),
            ("Vietinė kanalizacija", "sewage"),
            ("Dujų įvadas", "gas"),
            ("Dujotiekis", "gas"),
            ("Asfaltuotas kelias", "paved_road"),
        ],
    )
    def test_spellings(self, entry, code):
        assert normalize_utilities([entry]) == [code]

    def test_each_code_once_in_a_fixed_order(self):
        assert normalize_utilities(["Asfaltas", "Dujos", "Elektra", "Elektros skydas"]) == [
            "electricity",
            "gas",
            "paved_road",
        ]

    def test_a_text_is_split_into_entries(self):
        assert normalize_utilities("Elektra, Vanduo; Tvora") == ["electricity", "water"]

    @pytest.mark.parametrize("value", [None, 5, {"Elektra": True}, [None, 3]])
    def test_not_a_list_or_a_text_names_nothing(self, value):
        assert normalize_utilities(value) == []


class TestFromRawData:
    def test_purpose_from_the_shared_key(self):
        assert land_purpose_from_raw({"land_purpose": "Namų valda"}) == "house_plot"
        assert land_purpose_from_raw({"facts": {"Paskirtis": "Namų valda"}}) == ""
        assert land_purpose_from_raw(None) == ""
        assert land_purpose_from_raw("Namų valda") == ""

    def test_utilities_from_the_whole_feature_list(self):
        raw = {
            "features": ["Elektra", "Asfaltuotas privažiavimas"],
            "utilities": ["Elektra"],  # the spiders' subset leaves the road out
        }
        assert utilities_from_raw(raw) == ["electricity", "paved_road"]

    def test_utilities_from_the_subset_when_there_is_no_feature_list(self):
        assert utilities_from_raw({"utilities": ["Vanduo"]}) == ["water"]

    def test_no_structured_field_names_nothing(self):
        # realu, capital, pamario-nt plots: no structured field; the description is not read
        raw = {"land_purpose": "Namų valda", "description": "Elektra, vanduo, kanalizacija"}
        assert utilities_from_raw(raw) == []
        assert not has_structured_features(raw)
        assert has_structured_features({"features": []})
        assert has_structured_features({"utilities": []})
        assert not has_structured_features(None)

    def test_reserved(self):
        assert reserved_from_raw({"availability": "reserved"}) is True
        assert reserved_from_raw({"availability": "sold"}) is False
        assert reserved_from_raw({}) is False
        assert reserved_from_raw(None) is False
