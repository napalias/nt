"""The shared parsers in apps/listings/normalize.py: what Lithuanian portals print in, the one
schema out. Table-driven: every row is a value a portal really writes (or a close copy)."""

from datetime import date
from decimal import Decimal

import pytest

from apps.listings import normalize
from apps.listings.models import Listing
from apps.listings.normalize import (
    address_key,
    canonical_url,
    clean_photos,
    legacy_source_id,
    lt_coordinates,
    normalize_currency,
    normalize_listing_type,
    normalize_property_type,
    parse_area_sqm,
    parse_floor,
    parse_number,
    parse_plot_ares,
    parse_price,
    parse_rooms,
    parse_year,
    photo_url,
    stable_source_id,
)

NBSP, THIN, NARROW = " ", " ", " "


class TestParsePrice:
    @pytest.mark.parametrize(
        ("raw", "price"),
        [
            ("209 000 €", "209000"),
            (f"209{NBSP}000{NBSP}€", "209000"),
            (f"209{THIN}000 €", "209000"),
            (f"1{NARROW}250{NARROW}000 EUR", "1250000"),
            ("1.250.000", "1250000"),
            ("1,250,000", "1250000"),
            ("125,000.50", "125000.50"),
            ("125 000,50", "125000.50"),
            ("1.250.000,50 €", "1250000.50"),
            ("nuo 95 000 €", "95000"),
            ("95000 EUR", "95000"),
            ("95 000,- €", "95000"),
            ("Kaina: 135 000 €", "135000"),
            ("135000.00", "135000"),
            ("209.000", "209000"),
            ("€ 74 000", "74000"),
            ("365 000 € (2 512,62 €/m²)", "365000"),
            ("79 000 Eur", "79000"),
            (209000, "209000"),
            (209000.0, "209000"),
            (Decimal("99000.00"), "99000"),
            (450, "450"),  # a monthly rent
        ],
    )
    def test_parses(self, raw, price):
        assert parse_price(raw) == Decimal(price)

    @pytest.mark.parametrize(
        "raw",
        [
            "sutartinė",
            "Kaina sutartinė",
            "SUTARTINE",
            "",
            "   ",
            None,
            0,
            "0 €",
            -5000,
            "-5000 €",
            "1 €",  # the "price on request" placeholder
            99,
            "999 999 999 €",
            float("nan"),
            float("inf"),
            True,
            "kaina nenurodyta",
            ["209000"],
        ],
    )
    def test_rejects(self, raw):
        assert parse_price(raw) is None

    def test_result_has_two_decimal_places(self):
        assert parse_price("125 000,505").as_tuple().exponent == -2


class TestParseNumber:
    def test_ambiguous_three_digit_group(self):
        assert parse_number("1,250") == Decimal("1250")
        assert parse_number("1,250", ambiguous="decimal") == Decimal("1.25")
        assert parse_number("0,250") == Decimal("0.25")  # a head of 0 is always a decimal

    def test_bad_grouping_is_not_a_number(self):
        assert parse_number("1.25.000") is None
        assert parse_number("12,5,0") is None

    def test_space_groups_that_are_not_thousands_keep_the_first_number(self):
        assert parse_number("95000 2") == Decimal("95000")

    @pytest.mark.parametrize("raw", [10**40, 1e300, "9" * 40, Decimal("NaN"), Decimal("Infinity")])
    def test_numbers_too_long_to_hold_are_none_not_an_error(self, raw):
        assert parse_number(raw) is None
        assert parse_price(raw) is None


class TestParseArea:
    @pytest.mark.parametrize(
        ("raw", "area"),
        [
            ("66,39 m²", "66.39"),
            ("66.39 m2", "66.39"),
            ("134 kv. m", "134"),
            ("1 500 m²", "1500"),
            (134, "134"),
            ("Plotas: 98,5 m²", "98.5"),
        ],
    )
    def test_parses(self, raw, area):
        assert parse_area_sqm(raw) == Decimal(area)

    @pytest.mark.parametrize("raw", ["", None, "0 m²", "2 m²", "900 000 m²", "nenurodyta"])
    def test_rejects(self, raw):
        assert parse_area_sqm(raw) is None


class TestParsePlotAres:
    @pytest.mark.parametrize(
        ("raw", "unit", "ares"),
        [
            ("12 a", None, "12"),
            ("15 arų", None, "15"),
            ("15,80 a", None, "15.8"),
            ("8 arai", None, "8"),
            ("0,25 ha", None, "25"),
            ("1,5 ha", None, "150"),
            ("1,250 ha", None, "125"),  # a hectare value with 3 decimals, not 1250 ha
            ("2 hektarai", None, "200"),
            ("1500 m²", None, "15"),
            ("1 500 m2", None, "15"),
            ("1500 kv. m", None, "15"),
            ("1500 kv.m.", None, "15"),
            ("12 a (0,12 ha)", None, "12"),  # the unit after the number wins
            ("Sklypo plotas 6 a", None, "6"),
            (12, None, "12"),
            (8.0, None, "8"),
            ("12", None, "12"),
            (0.25, "ha", "25"),
            (1500, "m2", "15"),
            (1500, "m²", "15"),
            (6, "a", "6"),
            ("0,25 ha", "m2", "25"),  # the string's own unit beats the caller's
        ],
    )
    def test_parses(self, raw, unit, ares):
        assert parse_plot_ares(raw, unit) == Decimal(ares)

    @pytest.mark.parametrize("raw", ["", None, "0 a", "5 m²", "500 ha", "be sklypo"])
    def test_rejects(self, raw):
        assert parse_plot_ares(raw) is None

    def test_unknown_unit_is_an_error(self):
        with pytest.raises(ValueError, match="Unknown plot unit"):
            parse_plot_ares(5, "akrai")


class TestWholeNumbers:
    @pytest.mark.parametrize(
        ("raw", "rooms"),
        [("3 kamb.", 3), ("3", 3), (4, 4), (4.0, 4), ("Kambarių sk.: 5", 5), ("2 kambariai", 2)],
    )
    def test_rooms(self, raw, rooms):
        assert parse_rooms(raw) == rooms

    @pytest.mark.parametrize("raw", ["", None, 0, 3.5, 80, "kambarių nėra", True])
    def test_rooms_rejected(self, raw):
        assert parse_rooms(raw) is None

    def test_floor(self):
        assert parse_floor("2 aukštas") == 2
        assert parse_floor(0) == 0
        assert parse_floor(250) is None

    @pytest.mark.parametrize(
        ("raw", "year"),
        [("1982, 2024 renovuotas", 1982), ("2024", 2024), (2019, 2019), ("2024 m.", 2024)],
    )
    def test_year(self, raw, year):
        assert parse_year(raw) == year

    def test_year_bounds(self):
        assert parse_year(1200) is None
        assert parse_year(date.today().year + normalize.YEAR_MAX_AHEAD) is not None
        assert parse_year(date.today().year + normalize.YEAR_MAX_AHEAD + 1) is None
        assert parse_year("statybos metai nežinomi") is None
        assert parse_year("120000") is None


class TestCategories:
    @pytest.mark.parametrize(
        ("raw", "code"),
        [("€", "EUR"), ("eur", "EUR"), ("EUR", "EUR"), ("Eur.", "EUR"), ("", "EUR"),
         (None, "EUR"), ("usd", "USD"), ("$", "USD"), ("PLN", "PLN")],
    )  # fmt: skip
    def test_currency(self, raw, code):
        assert normalize_currency(raw) == code

    def test_currency_garbage_is_none(self):
        assert normalize_currency("kaina sutartinė") is None

    @pytest.mark.parametrize(
        ("raw", "kind"),
        [
            ("house", "house"),
            ("namas", "house"),
            ("Namai", "house"),
            ("Gyvenamasis namas", "house"),
            ("Kotedžas", "house"),
            ("Sublokuotas namas", "house"),
            ("Namas su sklypu", "house"),
            ("butas", "flat"),
            ("Butai", "flat"),
            ("apartment", "flat"),
            ("sklypas", "plot"),
            ("Žemės sklypas", "plot"),
            ("Sklypas su namu", "plot"),
            ("land", "plot"),
            ("sodyba", "cottage"),
            ("Sodybos", "cottage"),
            ("Sodo namas", "cottage"),
            ("namo dalis", "part_of_house"),
            ("Gyvenamojo namo dalis", "part_of_house"),
            ("part_of_house", "part_of_house"),
            ("patalpos", "commercial"),
            ("Komercinės patalpos", "commercial"),
            ("commercial", "commercial"),
        ],
    )
    def test_property_type(self, raw, kind):
        assert normalize_property_type(raw) == kind

    @pytest.mark.parametrize("raw", ["", None, "garažas", "automobilis", "???"])
    def test_property_type_unknown(self, raw):
        assert normalize_property_type(raw) is None

    def test_every_result_is_a_listing_property_type(self):
        labels = ["namas", "butas", "sklypas", "sodyba", "namo dalis", "patalpos"]
        assert {normalize_property_type(x) for x in labels} == set(Listing.PropertyType.values)

    @pytest.mark.parametrize(
        ("raw", "kind"),
        [("sale", "sale"), ("Pardavimas", "sale"), ("parduodamas", "sale"), ("Parduoda", "sale"),
         ("rent", "rent"), ("nuoma", "rent"), ("Nuomojamas", "rent"), ("for rent", "rent")],
    )  # fmt: skip
    def test_listing_type(self, raw, kind):
        assert normalize_listing_type(raw) == kind

    def test_listing_type_unknown(self):
        assert normalize_listing_type("mainai") is None
        assert normalize_listing_type("") is None


class TestPhotos:
    def test_keeps_order_drops_duplicates_and_non_http(self):
        urls = [
            "https://img.example.lt/1.jpg",
            "data:image/png;base64,AAAA",
            "https://img.example.lt/2.jpg",
            "https://img.example.lt/1.jpg",
            "javascript:alert(1)",
            "",
            None,
            "ftp://img.example.lt/3.jpg",
        ]
        assert clean_photos(urls) == [
            "https://img.example.lt/1.jpg",
            "https://img.example.lt/2.jpg",
        ]

    def test_relative_urls_need_a_base(self):
        assert clean_photos(["/foto/1.jpg"]) == []
        assert clean_photos(["/foto/1.jpg"], base_url="https://www.alio.lt/skelbimai/x.html") == [
            "https://www.alio.lt/foto/1.jpg"
        ]
        assert photo_url("//cdn.example.lt/1.jpg") == "https://cdn.example.lt/1.jpg"

    def test_capped(self):
        urls = [f"https://img.example.lt/{i}.jpg" for i in range(normalize.MAX_PHOTOS + 10)]
        assert len(clean_photos(urls)) == normalize.MAX_PHOTOS

    def test_overlong_url_dropped(self):
        assert photo_url("https://img.example.lt/" + "x" * normalize.MAX_PHOTO_URL_LENGTH) is None

    def test_odd_inputs(self):
        assert clean_photos(None) == []
        assert clean_photos("https://img.example.lt/1.jpg") == ["https://img.example.lt/1.jpg"]
        assert clean_photos(42) == []


class TestUrlsAndIds:
    def test_canonical_url_drops_fragment_and_tracking_only(self):
        url = "https://www.Alio.lt/skelbimai/x/ID1.html?utm_source=fb&id=5&fbclid=abc&b=%C5%A1#foto"
        assert canonical_url(url) == "https://www.Alio.lt/skelbimai/x/ID1.html?id=5&b=%C5%A1"

    def test_canonical_url_is_idempotent(self):
        url = "https://domoplius.lt/skelbimai/namas-123.html?gclid=1"
        assert canonical_url(canonical_url(url)) == canonical_url(url)

    def test_spider_id_wins(self):
        assert stable_source_id("domoplius", "https://domoplius.lt/x-123.html", 9876) == "9876"
        assert stable_source_id("x", "https://x.lt/a", "  ID-7  ") == "ID-7"

    def test_numeric_id_from_path(self):
        url = "https://domoplius.lt/skelbimai/namas-kretingoje-7654321.html?utm_source=x"
        assert stable_source_id("domoplius", url, None) == "7654321"
        assert stable_source_id("domoplius", url, "") == "7654321"

    def test_digest_ignores_query_and_fragment(self):
        a = stable_source_id("x", "https://x.lt/skelbimas/namas-kretingoje", None)
        b = stable_source_id("x", "https://x.lt/skelbimas/namas-kretingoje?utm_source=fb#top", None)
        c = stable_source_id("x", "https://x.lt/skelbimas/namas-kretingoje?sid=42", None)
        assert a == b == c
        assert len(a) == 16
        assert a != stable_source_id("x", "https://x.lt/skelbimas/kitas-namas", None)

    def test_id_is_clipped_to_the_column(self):
        assert len(stable_source_id("x", "https://x.lt/a", "9" * 100)) == 64

    def test_legacy_id_is_the_old_whole_url_digest(self):
        url = "https://x.lt/skelbimas/namas"
        assert legacy_source_id(url) != stable_source_id("x", url, None)
        assert len(legacy_source_id(url)) == 16


class TestCoordinates:
    def test_inside_lithuania(self):
        assert lt_coordinates("55.88", 21.24) == (55.88, 21.24)
        assert lt_coordinates(55.31, 20.97) == (55.31, 20.97)  # Nida

    @pytest.mark.parametrize(
        ("lat", "lon"),
        [(0, 0), (21.24, 55.88), (52.2, 21.0), (None, 21.2), ("x", "y"), (55.9, None)],
    )
    def test_outside_or_broken(self, lat, lon):
        assert lt_coordinates(lat, lon) is None


class TestAddressKey:
    @pytest.mark.parametrize(
        ("address", "city", "key"),
        [
            ("Vilniaus g. 12, Kretinga", "Kretinga", "kretinga|vilniaus|12"),
            ("Kretingos r. sav., Kretinga, Vilniaus g. 12", "", "kretinga|vilniaus|12"),
            ("Kretingos r. sav., Kretingoje, Vilniaus gatvė 12-3", "", "kretinga|vilniaus|12"),
            ("Kretinga, Kretingos r. sav.", "Kretinga", "kretinga||"),
            ("Kretingos r. sav.", "Kretinga", "kretinga||"),
            ("", "", "||"),
            (None, None, "||"),
            ("Kretingos r. sav., Padvarių k.", "", "padvariai||"),
            ("Kretingos r. sav., Padvariuose", "", "padvariai||"),
            ("Padvariai, Kretingos sen., Kretingos r. sav., Lietuva", "", "padvariai||"),
            ("Kretingos m., S. Daukanto g. 5", "", "kretinga|daukanto|5"),
            ("Šventojoje, Jūros g. 3A", "", "sventoji|juros|3a"),
            ("Palangoje, Vytauto g. 100", "Palanga", "palanga|vytauto|100"),
            ("Klaipėda, Centras", "Klaipėda", "klaipeda||"),
            ("Kretingsodyje", "", "kretingsodis||"),
            ("Darbėnų mstl., Kretingos r. sav.", "", "darbenai||"),
            ("Jokūbavo k., Kretingos r. sav.", "", "jokubavas||"),
            ("Kretingos r. sav., Padvarių k. 5", "", "padvariai||5"),
            ("Kretinga, Kurorto mikrorajonas", "Kretinga", "kretinga||"),
            ("Gargžduose, Klaipėdos pl. 7", "", "gargzdai|klaipedos|7"),
            ("Vilniaus 12", "Kretinga", "kretinga|vilniaus|12"),
            ("Kretingos r. sav., Padvariai", "Kretinga", "padvariai||"),
        ],
    )
    def test_keys(self, address, city, key):
        assert address_key(address, city) == key

    def test_portals_agree_on_one_house(self):
        """The same house as domoplius, alio, skelbiu and aruodas write it."""
        forms = [
            ("Kretingos r. sav., Kretingoje, Trakų g. 5", "Kretinga"),  # domoplius title
            ("Kretingos r. sav., Kretinga, Trakų g. 5", "Kretinga"),  # alio place line
            ("Kretinga, Trakų gatvė 5", ""),  # skelbiu
            ("Kretingos m., Trakų g. 5-2", "Kretingos r. sav."),  # a flat number, a muni city
            ("KRETINGA, TRAKŲ G. 5", "kretinga"),
        ]
        assert {address_key(a, c) for a, c in forms} == {"kretinga|traku|5"}

    def test_village_forms_agree(self):
        forms = [
            ("Kretingos r. sav., Rūdaičių k.", ""),
            ("Kretingos r. sav., Rūdaičiuose", ""),
            ("Rūdaičiai, Kretingos r.", ""),
            ("Kretingos r. sav.", "Rūdaičiai"),
        ]
        assert {address_key(a, c) for a, c in forms} == {"rudaiciai||"}

    def test_deterministic_and_idempotent(self):
        address, city = "Kretingos r. sav., Kretingoje, Vilniaus g. 12", "Kretinga"
        key = address_key(address, city)
        assert key == address_key(address, city)
        assert address_key(key) == key
        assert address_key(address_key(key)) == key

    def test_fits_the_column(self):
        assert len(address_key("Labai " * 100 + "ilgas, Vilniaus g. 1", "")) <= 200
