"""Pure scoring of listing pairs (apps/classifier/fuzzy.py): no database.

The table holds realistic Lithuanian pairs: duplicates across portals, near misses that must
stay apart, and pairs with missing data. TestThresholds pins the defaults of
DEDUP_AUTO_SAME and DEDUP_AUTO_DIFFERENT."""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

import pytest
from django.conf import settings

from apps.classifier.fuzzy import (
    Address,
    ListingFacts,
    Thresholds,
    hamming,
    informative,
    matching_photos,
    normalise_cadastral,
    parse_address,
    score_pair,
    stem,
)

KRETINGA = (55.8835, 21.2420)
# Informative 64-bit photo hashes, far apart from each other.
H1 = 0x8F3A5C7E1B2D4F60
H2 = 0x13579BDF2468ACE0
H3 = 0xF0E1D2C3B4A59687
H4 = 0x0FF00FF0A5A55A5A
H5 = 0x7766554433221100
H6 = 0x5A3C96E1D2B4870F


def near(photo_hash: int, flipped: int = 0b101) -> int:
    """The same photo re-encoded: a couple of bits flipped."""
    return photo_hash ^ flipped


def at(north_m: float = 0.0, east_m: float = 0.0) -> tuple[float, float]:
    """A point this many metres north and east of central Kretinga."""
    lat, lng = KRETINGA
    return lat + north_m / 111_320, lng + east_m / 62_500


_PK = iter(range(1, 10_000))


def ad(
    source: str = "domoplius",
    *,
    address: str = "",
    city: str = "Kretinga",
    key: str = "",
    ptype: str = "house",
    ltype: str = "sale",
    price: float | None = None,
    area: float | None = None,
    plot: float | None = None,
    rooms: int | None = None,
    year: int | None = None,
    pin: tuple[float, float] | None = None,
    precision: str = "",
    photos: tuple[int, ...] = (),
    cadastral: str = "",
) -> ListingFacts:
    """Facts built the way dedup.py builds them: from a Listing-shaped object."""
    listing = SimpleNamespace(
        pk=next(_PK),
        source=source,
        property_type=ptype,
        listing_type=ltype,
        address_key=key,
        address_raw=address,
        city=city,
        price=Decimal(str(price)) if price is not None else None,
        area_sqm=Decimal(str(area)) if area is not None else None,
        plot_area_ares=Decimal(str(plot)) if plot is not None else None,
        rooms=rooms,
        year_built=year,
        location=SimpleNamespace(y=pin[0], x=pin[1]) if pin else None,
        location_precision=precision,
        cadastral_number=cadastral,
    )
    return ListingFacts.from_listing(listing, photos)


def pair(a_kwargs: dict, b_kwargs: dict) -> tuple[ListingFacts, ListingFacts]:
    return ad("domoplius", **a_kwargs), ad("skelbiu", **b_kwargs)


HOUSE = {"price": 185_000, "area": 120, "rooms": 4, "year": 2024}

# (id, listing a, listing b, expected verdict)
CASES = [
    # --- The same house on two portals ---
    (
        "street_number_different_wording",
        {"address": "Vilniaus g. 12, Kretinga", **HOUSE},
        {"address": "Vilniaus gatvė 12", **HOUSE, "price": 184_500},
        "same",
    ),
    (
        "address_key_against_raw_text",
        {"key": "kretinga|vilniaus|12", "address": "", **HOUSE},
        {"address": "Vilniaus gatvė 12, Kretinga", "city": "", **HOUSE, "price": 185_300},
        "same",
    ),
    (
        "town_in_genitive_and_municipality_noise",
        {"address": "Kretingos m., Vilniaus g. 12", "city": "", **HOUSE},
        {"address": "Vilniaus g. 12", "city": "Kretingos r. sav., Kretinga", **HOUSE},
        "same",
    ),
    (
        "initial_of_the_street_name_dropped",
        {"address": "S. Daukanto g. 5, Kretinga", **HOUSE},
        {"address": "Daukanto g. 5", **HOUSE, "price": 184_000},
        "same",
    ),
    (
        "village_and_house_number_without_street",
        {"address": "Kalnalio k. 7, Kretingos r. sav.", "city": "", **HOUSE},
        {"address": "Kalnalio kaimas 7", "city": "Kretingos r. sav.", **HOUSE},
        "same",
    ),
    (
        "three_matching_photos_no_street",
        {"address": "", "price": 150_000, "area": 110, "photos": (H1, H2, H3, H4)},
        {"address": "", "price": 149_000, "area": 110, "photos": (near(H1), near(H2), near(H3))},
        "same",
    ),
    (
        "photos_reordered_and_one_missing",
        {"address": "Kretinga", "area": 98, "photos": (H1, H2, H3)},
        {"address": "", "area": 98, "photos": (near(H3, 0b1), near(H1, 0b11), H5)},
        "same",
    ),
    (
        "rooms_and_year_disagree_but_address_and_area_match",
        {"address": "Vilniaus g. 12", **HOUSE},
        {"address": "Vilniaus g. 12", **HOUSE, "price": 177_600, "rooms": 5, "year": 2022},
        "same",
    ),
    (
        "exact_pins_twenty_metres_apart_and_address",
        {"address": "Taikos g. 3", **HOUSE, "pin": at(), "precision": "exact"},
        {"address": "Taikos g. 3", **HOUSE, "pin": at(20), "precision": "exact"},
        "same",
    ),
    (
        "plot_village_and_number",
        {"address": "Jokūbavo k. 12", "ptype": "plot", "plot": 15, "price": 25_000},
        {"address": "Jokūbavo kaimas, 12", "ptype": "plot", "plot": 15, "price": 25_000},
        "same",
    ),
    (
        "plot_same_cadastral_number",
        {"ptype": "plot", "plot": 12, "price": 30_000, "cadastral": "5531/0004:123"},
        {"ptype": "plot", "plot": 12, "price": 29_500, "cadastral": " 5531/0004 :123"},
        "same",
    ),
    (
        "flat_with_unit_number",
        {"address": "Vilniaus g. 12-3", "ptype": "flat", "area": 54, "price": 90_000},
        {"address": "Vilniaus g. 12-3, Kretinga", "ptype": "flat", "area": 54, "price": 90_000},
        "same",
    ),
    # --- Near misses that must stay apart ---
    (
        "neighbouring_houses",
        {"address": "Vilniaus g. 12", **HOUSE, "pin": at(), "precision": "exact"},
        {"address": "Vilniaus g. 14", **HOUSE, "pin": at(25), "precision": "exact"},
        "different",
    ),
    (
        "same_street_different_numbers_far_apart",
        {"address": "Vilniaus g. 12", **HOUSE},
        {"address": "Vilniaus g. 112", **HOUSE},
        "different",
    ),
    (
        "project_house_without_number_on_one_portal",
        {"address": "Vilniaus g.", **HOUSE},
        {"address": "Vilniaus g. 14", **HOUSE},
        "grey",
    ),
    (
        "project_houses_on_one_map_pin",
        {"address": "Kretinga", **HOUSE, "pin": at(), "precision": "exact"},
        {"address": "Kretinga", **HOUSE, "pin": at(), "precision": "exact"},
        "grey",
    ),
    (
        "two_plots_one_development_shared_photos",
        {
            "address": "Kalnalio k.",
            "ptype": "plot",
            "plot": 10,
            "price": 20_000,
            "photos": (H1, H2, H3),
        },
        {
            "address": "Kalnalio k.",
            "ptype": "plot",
            "plot": 12,
            "price": 20_000,
            "photos": (H1, H2, H6),
        },
        "grey",
    ),
    (
        "two_plots_one_development_close_sizes_same_photos",
        {
            "address": "Kalnalio k.",
            "ptype": "plot",
            "plot": 11.5,
            "price": 23_000,
            "photos": (H1, H2, H3),
        },
        {
            "address": "Kalnalio k.",
            "ptype": "plot",
            "plot": 12,
            "price": 24_000,
            "photos": (H1, H2, H3),
        },
        "grey",
    ),
    (
        "two_plots_one_development_numbered",
        {"address": "Kalnalio k. 3", "ptype": "plot", "plot": 12, "price": 24_000},
        {"address": "Kalnalio k. 5", "ptype": "plot", "plot": 12, "price": 24_000},
        "different",
    ),
    (
        "two_plots_different_cadastral_numbers",
        {
            "ptype": "plot",
            "plot": 12,
            "price": 24_000,
            "cadastral": "5531/0004:123",
            "photos": (H1, H2),
        },
        {
            "ptype": "plot",
            "plot": 12,
            "price": 24_000,
            "cadastral": "5531/0004:124",
            "photos": (H1, H2),
        },
        "different",
    ),
    (
        "same_price_and_area_in_another_village",
        {"address": "Kurmaičių k.", "city": "", "price": 160_000, "area": 105},
        {"address": "Padvarių k.", "city": "", "price": 160_000, "area": 105},
        "different",
    ),
    (
        "same_street_name_in_another_town",
        {"address": "Vilniaus g. 12", "city": "Kretinga", **HOUSE},
        {"address": "Vilniaus g. 12", "city": "Palanga", **HOUSE},
        "grey",
    ),
    (
        "different_streets_same_town",
        {"address": "Vilniaus g. 5", "price": 140_000, "area": 100},
        {"address": "Taikos g. 5", "price": 140_000, "area": 100},
        "different",
    ),
    (
        "precise_pins_three_km_apart",
        {**HOUSE, "pin": at(), "precision": "exact"},
        {**HOUSE, "pin": at(3000), "precision": "street"},
        "different",
    ),
    (
        "area_differs_by_a_third",
        {"address": "Vilniaus g. 12", "price": 185_000, "area": 120},
        {"address": "Vilniaus g. 12", "price": 185_000, "area": 165},
        "different",
    ),
    (
        "house_against_plot",
        {"address": "Vilniaus g. 12", "price": 185_000},
        {"address": "Vilniaus g. 12", "price": 185_000, "ptype": "plot"},
        "different",
    ),
    (
        "sale_against_rent",
        {"address": "Vilniaus g. 12", "area": 120},
        {"address": "Vilniaus g. 12", "area": 120, "ltype": "rent"},
        "different",
    ),
    (
        "flats_with_different_units",
        {"address": "Vilniaus g. 12-3", "ptype": "flat", "area": 54},
        {"address": "Vilniaus g. 12-7", "ptype": "flat", "area": 54},
        "different",
    ),
    (
        "two_halves_of_a_duplex",
        {"address": "Vilniaus g. 12", "ptype": "part_of_house", "area": 80, "price": 99_000},
        {"address": "Vilniaus g. 12", "ptype": "part_of_house", "area": 80, "price": 99_000},
        "grey",
    ),
    (
        "one_shared_render_only",
        {"address": "Kretinga", **HOUSE, "photos": (H1, H2, H3)},
        {"address": "Kretinga", **HOUSE, "photos": (near(H1), H5, H6)},
        "grey",
    ),
    # --- Missing data ---
    (
        "only_the_city_price_and_area",
        {"address": "", "price": 150_000, "area": 110},
        {"address": "", "price": 150_000, "area": 110},
        "grey",
    ),
    (
        "nothing_comparable",
        {"address": "", "city": ""},
        {"address": "", "city": ""},
        "grey",
    ),
    (
        "address_alone",
        {"address": "Vilniaus g. 12"},
        {"address": "Vilniaus gatvė 12"},
        "grey",
    ),
    (
        "stale_price_and_area_on_one_portal",
        {"address": "Vilniaus g. 12", "price": 185_000, "area": 120},
        {"address": "Vilniaus g. 12", "price": 130_000, "area": 102},
        "grey",
    ),
    (
        "placeholder_photos_are_no_evidence",
        {"address": "", "price": 150_000, "area": 110, "photos": (0, 0xFFFFFFFFFFFFFFFF)},
        {"address": "", "price": 150_000, "area": 110, "photos": (0, 0xFFFFFFFFFFFFFFFF)},
        "grey",
    ),
]


@pytest.mark.parametrize(("case", "a", "b", "expected"), CASES, ids=[c[0] for c in CASES])
def test_pair_verdicts(case, a, b, expected):
    first, second = pair(a, b)
    result = score_pair(first, second)
    assert result.verdict == expected, (case, result.as_dict())
    # The order of the two listings never matters.
    assert score_pair(second, first).verdict == expected


def test_the_table_is_big_enough():
    assert len(CASES) >= 25


class TestVetoes:
    def test_house_number_veto_is_named(self):
        a, b = pair({"address": "Vilniaus g. 12"}, {"address": "Vilniaus g. 14"})
        result = score_pair(a, b)
        assert [v.code for v in result.vetoes] == ["house_number"]
        assert result.score == 0.0

    def test_veto_beats_every_positive_signal(self):
        photos = (H1, H2, H3)
        a, b = pair(
            {"address": "Vilniaus g. 12", **HOUSE, "photos": photos},
            {"address": "Vilniaus g. 14", **HOUSE, "photos": photos},
        )
        assert score_pair(a, b).verdict == "different"

    def test_plot_size_veto_for_plots(self):
        a, b = pair({"ptype": "plot", "plot": 10}, {"ptype": "plot", "plot": 15})
        assert [v.code for v in score_pair(a, b).vetoes] == ["area"]

    def test_plot_size_is_no_veto_for_houses(self):
        a, b = pair({"plot": 10, "area": 120}, {"plot": 15, "area": 120})
        assert score_pair(a, b).vetoes == ()

    def test_distance_veto_needs_both_pins_precise(self):
        a, b = pair(
            {**HOUSE, "pin": at(), "precision": "exact"},
            {**HOUSE, "pin": at(3000), "precision": "city"},
        )
        assert score_pair(a, b).vetoes == ()

    def test_cadastral_and_unique_numbers_are_not_compared(self):
        a, b = pair(
            {"cadastral": "5531/0004:123", **HOUSE},
            {"cadastral": "4400-1234-5678", **HOUSE},
        )
        assert score_pair(a, b).vetoes == ()


class TestThresholds:
    """The cases that pin DEDUP_AUTO_SAME (0.80) and DEDUP_AUTO_DIFFERENT (0.50)."""

    def test_defaults_match_the_settings(self):
        t = Thresholds()
        assert (t.auto_same, t.auto_different) == (
            settings.DEDUP_AUTO_SAME,
            settings.DEDUP_AUTO_DIFFERENT,
        )
        assert t.photo_max_hamming == settings.DEDUP_PHOTO_MAX_HAMMING

    def test_weakest_true_duplicate_clears_auto_same(self):
        # Address and area match; price 4% apart, rooms one apart, year two apart.
        a, b = pair(
            {"address": "Vilniaus g. 12", **HOUSE},
            {"address": "Vilniaus g. 12", **HOUSE, "price": 177_600, "rooms": 5, "year": 2022},
        )
        result = score_pair(a, b)
        assert result.score == pytest.approx(0.846, abs=0.001)
        assert result.score >= settings.DEDUP_AUTO_SAME
        assert result.verdict == "same"

    def test_strongest_anchored_near_miss_stays_under_auto_same(self):
        # Address and price match, area 20% apart (a garage counted on one portal, or the
        # neighbour's bigger house): not decided without the judge.
        a, b = pair(
            {"address": "Vilniaus g. 12", "price": 185_000, "area": 120, "rooms": 4},
            {"address": "Vilniaus g. 12", "price": 185_000, "area": 150, "rooms": 4},
        )
        result = score_pair(a, b)
        assert result.anchored
        assert result.score == pytest.approx(0.75, abs=0.001)
        assert result.score < settings.DEDUP_AUTO_SAME
        assert result.verdict == "grey"

    def test_matching_photos_on_a_different_street_stay_under_auto_same(self):
        photos = (H1, H2, H3)
        a, b = pair(
            {"address": "Vilniaus g.", "price": 185_000, "area": 120, "photos": photos},
            {"address": "Taikos g.", "price": 185_000, "area": 120, "photos": photos},
        )
        result = score_pair(a, b)
        assert result.score == pytest.approx(0.684, abs=0.001)
        assert result.verdict == "grey"

    def test_other_village_falls_under_auto_different(self):
        a, b = pair(
            {"address": "Kurmaičių k.", "city": "", "price": 160_000, "area": 105},
            {"address": "Padvarių k.", "city": "", "price": 160_000, "area": 105},
        )
        assert score_pair(a, b).score == pytest.approx(0.385, abs=0.001)

    def test_other_village_with_rooms_and_year_still_under_auto_different(self):
        a, b = pair(
            {
                "address": "Kurmaičių k.",
                "city": "",
                "price": 160_000,
                "area": 105,
                "rooms": 4,
                "year": 2024,
            },
            {
                "address": "Padvarių k.",
                "city": "",
                "price": 160_000,
                "area": 105,
                "rooms": 4,
                "year": 2024,
            },
        )
        result = score_pair(a, b)
        assert result.score == pytest.approx(0.467, abs=0.001)
        assert result.score <= settings.DEDUP_AUTO_DIFFERENT
        assert result.verdict == "different"

    def test_stale_duplicate_stays_above_auto_different(self):
        a, b = pair(
            {"address": "Vilniaus g. 12", "price": 185_000, "area": 120},
            {"address": "Vilniaus g. 12", "price": 130_000, "area": 102},
        )
        result = score_pair(a, b)
        assert result.score == pytest.approx(0.545, abs=0.001)
        assert result.score > settings.DEDUP_AUTO_DIFFERENT
        assert result.verdict == "grey"

    def test_thresholds_are_parameters(self):
        a, b = pair(
            {"address": "Vilniaus g. 12", "price": 185_000, "area": 120, "rooms": 4},
            {"address": "Vilniaus g. 12", "price": 185_000, "area": 150, "rooms": 4},
        )
        assert score_pair(a, b, Thresholds(auto_same=0.7)).verdict == "same"


class TestEvidenceRules:
    def test_price_and_area_alone_never_auto_merge(self):
        a, b = pair({"address": "", **HOUSE}, {"address": "", **HOUSE})
        result = score_pair(a, b)
        assert result.score >= settings.DEDUP_AUTO_SAME
        assert not result.anchored
        assert result.verdict == "grey"

    def test_a_full_address_with_nothing_else_is_one_kind_only(self):
        a, b = pair({"address": "Vilniaus g. 12"}, {"address": "Vilniaus g. 12"})
        result = score_pair(a, b)
        assert result.evidence == ("address",)
        assert result.verdict == "grey"

    def test_breakdown_is_json_ready(self):
        a, b = pair(
            {"address": "Vilniaus g. 12", **HOUSE},
            {"address": "Vilniaus gatvė 12", **HOUSE},
        )
        data = score_pair(a, b).as_dict()
        assert data["verdict"] == "same"
        assert set(data["evidence"]) == {"address", "price", "area"}
        assert data["signals"]["address"]["match"] == "full"
        assert data["signals"]["price"]["diff"] == 0.0
        assert data["vetoes"] == []

    def test_summary_is_lithuanian(self):
        a, b = pair({"address": "Vilniaus g. 12"}, {"address": "Vilniaus g. 14"})
        assert score_pair(a, b).summary_lt() == "Skirtingi objektai: Skirtingi namo numeriai"


class TestParseAddress:
    @pytest.mark.parametrize(
        ("key", "raw", "city", "expected"),
        [
            (
                "",
                "Vilniaus g. 12, Kretinga",
                "",
                Address("kreting", "viln", "12", "", ("kreting",)),
            ),
            ("", "Vilniaus gatvė 12A", "Kretinga", Address("kreting", "viln", "12a")),
            ("", "Vilniaus g. 12 a", "Kretinga", Address("kreting", "viln", "12a")),
            ("", "Vilniaus g. 12-3", "Kretinga", Address("kreting", "viln", "12", "3")),
            ("", "S. Daukanto g. 5", "", Address("", "daukant", "5")),
            ("", "Kurmaičių k., Kretingos r. sav.", "", Address("kurmaic")),
            ("", "Kalnalio k. 7", "Kretingos r. sav.", Address("kalnali", "", "7")),
            ("", "", "Kretingos r. sav.", Address()),
            ("", "Kretingos m., Taikos pr. 3", "", Address("kreting", "taik", "3")),
            ("kretinga|vilniaus|12", "", "", Address("kreting", "viln", "12")),
            ("kretinga||", "Vilniaus g. 12", "", Address("kreting", "viln", "12")),
            ("kurmaiciai|kalno|5-2", "", "", Address("kurmaic", "kaln", "5", "2")),
            ("not a key", "", "Kretinga", Address("kreting")),
        ],
    )
    def test_parts(self, key, raw, city, expected):
        parsed = parse_address(key, raw, city)
        got = (parsed.settlement, parsed.street, parsed.house, parsed.unit)
        assert got == (expected.settlement, expected.street, expected.house, expected.unit)

    def test_a_postal_code_is_not_a_house_number(self):
        assert parse_address("", "Vilniaus g., LT-97123 Kretinga", "").house == ""

    def test_case_endings_reduce_to_one_stem(self):
        assert stem("Kretingos") == stem("Kretinga")
        assert stem("Vilniaus") == stem("Vilnius")
        assert stem("Kurmaičių") == stem("Kurmaičiai")
        assert stem("Darbėnų") == stem("Darbėnai")

    def test_locative_town_names_match_the_normaliser_key(self):
        # normalize.address_key maps "Kretingoje" to "kretinga" and "Padvariuose" to
        # "padvariai"; raw text of a row without a key must meet it on the same stem.
        assert stem("Kretingoje") == stem("kretinga")
        assert stem("Padvariuose") == stem("padvariai")
        assert stem("Panevėžyje") == stem("Panevėžys")


class TestPhotos:
    def test_hamming(self):
        assert hamming(H1, near(H1)) == 2
        assert hamming(H1, H1) == 0

    def test_each_photo_matches_once(self):
        assert matching_photos([H1, H1], [near(H1)], 4) == 1

    def test_bits_beyond_the_limit_are_another_photo(self):
        assert matching_photos([H1], [H1 ^ 0b11111], 4) == 0

    def test_flat_images_are_not_informative(self):
        assert not informative(0)
        assert not informative(0xFFFFFFFFFFFFFFFF)
        assert informative(H1)


class TestCadastral:
    def test_plot_numbers_ignore_spaces(self):
        assert normalise_cadastral("5531/0004:123") == "plot:55310004123"
        assert normalise_cadastral(" 5531/0004 : 123 ") == "plot:55310004123"

    def test_unique_numbers(self):
        assert normalise_cadastral("4400-1234-5678") == "unique:440012345678"

    def test_unknown_formats_are_ignored(self):
        assert normalise_cadastral("") == ""
        assert normalise_cadastral("žr. aprašymą") == ""
        assert normalise_cadastral("12345") == ""
