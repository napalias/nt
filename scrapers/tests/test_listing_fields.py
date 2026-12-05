"""The value parsers every listing spider shares: numbers, plot sizes, years, map points."""

import unittest

from realestate_spiders.spiders.listings.fields import (
    lt_point,
    number,
    plot_ares,
    town_name,
    whole_number,
    year,
)

NBSP, THIN, NARROW = "\u00a0", "\u2009", "\u202f"


class NumberTest(unittest.TestCase):
    def test_reads_lithuanian_decimals_and_thousands(self) -> None:
        self.assertEqual(number("66,39 m²"), 66.39)
        self.assertEqual(number("209 000 €"), 209000.0)
        self.assertEqual(number(f"209{NBSP}000 €"), 209000.0)
        self.assertEqual(number("2 512,62 €/m²"), 2512.62)
        self.assertEqual(number("74000 €"), 74000)
        self.assertEqual(number("1 250 000 EUR"), 1250000)
        self.assertEqual(number("231.23 kv. m."), 231.23)
        self.assertEqual(number(234), 234.0)

    def test_every_kind_of_space_between_thousands(self) -> None:
        for space in (" ", NBSP, THIN, NARROW):
            with self.subTest(space=repr(space)):
                self.assertEqual(number(f"12{space}000 m²"), 12000.0)
                self.assertEqual(number(f"1{space}007.48 €/m²", decimal_mark="."), 1007.48)

    def test_both_marks_the_last_is_the_decimal(self) -> None:
        self.assertEqual(number("(1,061.20 € / m²)"), 1061.2)  # capital.lt, saved page
        self.assertEqual(number("1.250,50 €"), 1250.5)
        self.assertEqual(number("1,399,000 €"), 1399000.0)  # capital.lt plots index
        self.assertIsNone(number("1,2.5"))  # not a grouping

    def test_a_decimal_that_cannot_be_thousands(self) -> None:
        self.assertEqual(number("0.1223 ha"), 0.1223)  # four digits after the mark
        self.assertEqual(number("0,150 ha"), 0.15)  # a leading zero
        self.assertEqual(number("1234,567"), 1234.567)  # more than three digits before it

    def test_three_digits_after_one_mark_needs_the_sites_decimal_mark(self) -> None:
        self.assertIsNone(number("10,000"))
        self.assertIsNone(number("1.500 m²"))
        self.assertEqual(number("10,000", decimal_mark="."), 10000.0)
        self.assertEqual(number("10,000", decimal_mark=","), 10.0)
        self.assertEqual(number("1.500 m²", decimal_mark=","), 1500.0)
        # The site's own decimal mark with two digits stays a decimal either way.
        self.assertEqual(number("12,23", decimal_mark="."), 12.23)

    def test_space_groups_that_are_not_thousands_are_two_numbers(self) -> None:
        self.assertEqual(number("12345 678"), 12345.0)
        self.assertEqual(number("3 2 aukštai"), 3.0)

    def test_no_number_is_none(self) -> None:
        for value in (None, "", "nenurodyta", "Kaina sutartinė", True, float("nan")):
            with self.subTest(value=value):
                self.assertIsNone(number(value))

    def test_zero_is_zero_so_callers_can_treat_it_as_no_price(self) -> None:
        self.assertEqual(number("0 €"), 0)

    def test_whole_number(self) -> None:
        self.assertEqual(whole_number("3 kamb."), 3)
        self.assertIsNone(whole_number("-"))


class TownNameTest(unittest.TestCase):
    def test_a_bare_name_is_the_towns_own(self) -> None:
        self.assertEqual(town_name("Kretinga"), "Kretinga")
        self.assertEqual(town_name("  Nida  "), "Nida")

    def test_a_place_with_its_kind_is_the_genitive_and_is_not_passed(self) -> None:
        for place in ("Laukžemės k.", "Kretingos m.", "Darbėnų mstl.", "Kumponų vs.", "Abakų km."):
            with self.subTest(place=place):
                self.assertEqual(town_name(place), "")

    def test_nothing_is_nothing(self) -> None:
        self.assertEqual(town_name(None), "")
        self.assertEqual(town_name(""), "")


class PlotAresTest(unittest.TestCase):
    def test_the_strings_on_the_saved_pages(self) -> None:
        cases = {
            "17.00 a": 17.0,  # realu plot
            "12.00 a": 12.0,  # realu house
            "12.23 a": 12.23,  # capital plot
            "7a": 7.0,  # capital plots index
            "13 a.": 13.0,  # pamario plot
            "38 a.": 38.0,  # alginosnt plot
            "21,68 a": 21.68,  # meguvosbustas plot
            "15,80 a": 15.8,  # skelbiu house
            "9 a": 9.0,  # alio house
            "0.1201 ha": 12.01,  # realu description
            "0.0634 ha": 6.34,  # skelbiu description
            "489.42 a (4.89 ha)": 489.42,  # domoplius card: the unit after the number wins
            "9 arai": 9.0,  # alio description
            "15 arų": 15.0,
            4.31: 4.31,  # domoplius JSON
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(plot_ares(text), expected)

    def test_the_failing_cases_of_the_review(self) -> None:
        self.assertEqual(plot_ares("12 000 m²"), 120.0)
        self.assertEqual(plot_ares(f"12{NBSP}000 m²"), 120.0)
        self.assertEqual(plot_ares(f"12{NARROW}000 m2"), 120.0)
        self.assertEqual(plot_ares("1 500 kv. m"), 15.0)
        self.assertEqual(plot_ares("21,68 a"), 21.68)
        self.assertEqual(plot_ares("0.15 ha"), 15.0)
        self.assertEqual(plot_ares("1,2 ha"), 120.0)  # "x ha" on a house ad
        self.assertEqual(plot_ares("1 000.00 a", decimal_mark="."), 1000.0)  # realu, 10 ha
        self.assertEqual(plot_ares("1,000 a", decimal_mark="."), 1000.0)  # capital, 10 ha
        self.assertEqual(plot_ares("12,5 ha", decimal_mark=","), 1250.0)

    def test_square_metres_and_hectares(self) -> None:
        self.assertEqual(plot_ares("1 200 m²"), 12.0)
        self.assertEqual(plot_ares("1500 m2"), 15.0)
        self.assertEqual(plot_ares("850 kv. m"), 8.5)
        self.assertEqual(plot_ares("850 Kv.m."), 8.5)
        self.assertEqual(plot_ares("0,25 ha"), 25.0)
        self.assertEqual(plot_ares("1 ha"), 100.0)
        self.assertEqual(plot_ares("2 hektarai"), 200.0)

    def test_an_ambiguous_size_is_none_not_a_guess(self) -> None:
        self.assertIsNone(plot_ares("10,000 a"))
        self.assertIsNone(plot_ares("1.500 m²"))

    def test_the_unit_and_its_default(self) -> None:
        self.assertEqual(plot_ares("15"), 15.0)
        self.assertEqual(plot_ares(0.04, default_unit="ha"), 4.0)
        self.assertEqual(plot_ares("0,25 (ha)"), 25.0)  # a unit further on, no other number
        self.assertEqual(plot_ares("15 (0,15 ha)"), 15.0)  # not 15 ha
        self.assertEqual(plot_ares("12 arba 0,12 ha"), 12.0)  # "arba" is not ares written out

    def test_nothing_readable_is_none(self) -> None:
        for value in ("", None, True, "nenurodyta"):
            with self.subTest(value=value):
                self.assertIsNone(plot_ares(value))


class YearAndPointTest(unittest.TestCase):
    def test_year_is_the_first_plausible_year(self) -> None:
        self.assertEqual(year("1982, 2024 renovuotas"), 1982)
        self.assertEqual(year("2018"), 2018)
        self.assertIsNone(year("12345"))
        self.assertIsNone(year(""))

    def test_lt_point_rejects_values_outside_lithuania(self) -> None:
        self.assertEqual(lt_point("55.88", "21.23"), (55.88, 21.23))
        self.assertIsNone(lt_point("0", "0"))
        self.assertIsNone(lt_point("", ""))
        self.assertIsNone(lt_point(None, "21"))
        self.assertIsNone(lt_point("48.8", "2.3"))


if __name__ == "__main__":
    unittest.main()
