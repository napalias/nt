"""The city an ad gets from its address when the portal gives none (normalize.settlement_name),
and the address keys of the same inputs, pinned: the key is a stored dedup signal and must not
move when the settlement code is shared with the city code."""

from io import StringIO

import pytest
from django.core.management import call_command
from model_bakery import baker

from apps.listings.models import Listing
from apps.listings.normalize import SETTLEMENTS, address_key, listing_city, settlement_name
from apps.listings.textnorm import fold

# Real address shapes (realu.lt scan, domoplius titles) and the tricky ones around them, with
# the address key each had before the city code existed. Never edit a key here to make a test
# pass: a changed key re-keys stored rows.
PINNED_KEYS = {
    # realu.lt, 21 Nov scan
    "Saulėgrąžų g., Kretingos m., Kretingos r. sav.": "kretinga|saulegrazu|",
    "Jono Karolio Chodkevičiaus g., Kretingos m., Kretingos r. sav.": (
        "kretinga|jono karolio chodkeviciaus|"
    ),
    "Kretingos m., Kretingos r. sav.": "kretinga||",
    "Medomiškių k., Kretingos r. sav.": "medomiskiai||",
    "Liepų g., Žibininkų k., Kretingos r. sav.": "zibininkai|liepu|",
    "Kluonalių k., Kretingos r. sav.": "kluonaliai||",
    "Jokūbavo k., Kretingos r. sav.": "jokubavas||",
    "Malūno g., Laukžemės k., Kretingos r. sav.": "laukzeme|maluno|",
    "Darbėnų mstl., Kretingos r. sav.": "darbenai||",
    "Kiauleikių k., Kretingos r. sav.": "kiauleikiai||",
    "Kūlupėnų k., Kretingos r. sav.": "kulupenai||",
    # domoplius (locative)
    "Kretingos r. sav., Stančiuose, Žinių g.": "stanciai|ziniu|",
    "Vilniuje Kairėnuose, Ližiškių g.": "vilnius kairenai|liziskiu|",
    # tricky
    "Vilniaus g. 3, Padvarių k., Kretingos r. sav.": "padvariai|vilniaus|3",
    "Kretingos r. sav.": "||",
    "Kretingos r.": "||",
    "Klaipėdos m. sav.": "||",
    "Kretingos m. sav.": "||",
    "Palangos m. sav., Šventoji": "sventoji||",
    "ŽIBININKŲ K., KRETINGOS R. SAV.": "zibininkai||",
    "kretingos m., kretingos r. sav.": "kretinga||",
    "Liepų g. Žibininkų k. Kretingos r. sav.": "||",
    "Žibininkų k. Kretingos r. sav.": "||",
    "Kretingos m. Kretingos r. sav.": "||",
    "Zibininku k., Kretingos r. sav.": "zibininkai||",
    "Laukzemes k., Kretingos r. sav.": "laukzeme||",
    "Darbėnų mstl., Laukžemės k.": "darbenai||",
    "Kretinga, Padvarių k.": "kretinga||",
    "Kretingoje, Kurorto mikrorajone": "kretinga||",
    "Klaipėda, Centras": "klaipeda||",
    "Kretingsodžio k.": "kretingsodzis||",
    "Kretingsodyje": "kretingsodis||",
    "Panevėžyje": "panevezis||",
    "Šventojoje, Jūros g. 3A": "sventoji|juros|3a",
    "Salantų m.": "salantai||",
    "Kretigos m.": "kretiga||",
    "Jokūbavo miestelyje": "jokubavo miestelis||",
    "Užpelkių k., Kretingos r. sav.": "uzpelkiai||",
    "Trakų g. 5 k. 2, Kretinga": "kretinga|traku|5",
    "Vilniaus g. 12": "|vilniaus|12",
    "Kretingos": "kretingos||",
    "Kretingos r. sav., Kretingos sen., Padvarių k.": "padvariai||",
    "Kretingos r. sav., Kretinga, Vilniaus g. 12": "kretinga|vilniaus|12",
    "Lietuva": "||",
}


class TestAddressKeysArePinned:
    @pytest.mark.parametrize(("address", "key"), PINNED_KEYS.items())
    def test_key_without_a_city(self, address, key):
        assert address_key(address, "") == key


# Address -> the city settlement_name gives. "" means "not sure": the field stays empty.
CITIES = {
    # realu.lt, 21 Nov scan
    "Saulėgrąžų g., Kretingos m., Kretingos r. sav.": "Kretinga",
    "Jono Karolio Chodkevičiaus g., Kretingos m., Kretingos r. sav.": "Kretinga",
    "Kretingos m., Kretingos r. sav.": "Kretinga",
    "Medomiškių k., Kretingos r. sav.": "",  # "-ių" outside the table: -iai, -ės or -ys
    "Klibių k., Kretingos r. sav.": "Klibiai",  # in the table (name as the map labels it)
    "Pryšmančių k., Kretingos r. sav.": "Pryšmančiai",
    "Užpelkių k., Kretingos r. sav.": "Užpelkiai",
    "Liepų g., Žibininkų k., Kretingos r. sav.": "Žibininkai",
    "Kluonalių k., Kretingos r. sav.": "Kluonaliai",
    "Jokūbavo k., Kretingos r. sav.": "Jokūbavas",
    "Malūno g., Laukžemės k., Kretingos r. sav.": "Laukžemė",
    "Darbėnų mstl., Kretingos r. sav.": "Darbėnai",
    "Kiauleikių k., Kretingos r. sav.": "Kiauleikiai",
    "Kūlupėnų k., Kretingos r. sav.": "Kūlupėnai",
    # domoplius (locative)
    "Kretingos r. sav., Stančiuose, Žinių g.": "Stančiai",
    "Vilniuje Kairėnuose, Ližiškių g.": "Vilnius",  # a district of a town: the town
    # a street named after a town
    "Vilniaus g. 3, Padvarių k., Kretingos r. sav.": "Padvariai",
    "Vilniaus g. 12": "",
    "Kretingos r. sav., Kretinga, Vilniaus g. 12": "Kretinga",
    # only a municipality, district or country: not a city
    "Kretingos r. sav.": "",
    "Kretingos r.": "",
    "Kretingos": "",
    "Klaipėdos m. sav.": "",
    "Kretingos m. sav.": "",
    "Lietuva": "",
    "": "",
    "Palangos m. sav., Šventoji": "Šventoji",
    "Kretingos r. sav., Kretingos sen., Padvarių k.": "Padvariai",
    "Darbėnų sen., Laukžemės k.": "Laukžemė",
    # case and diacritics
    "ŽIBININKŲ K., KRETINGOS R. SAV.": "Žibininkai",
    "kretingos m., kretingos r. sav.": "Kretinga",
    "Zibininku k., Kretingos r. sav.": "Žibininkai",
    "Laukzemes k., Kretingos r. sav.": "Laukžemė",
    "Kretingsodzio k.": "Kretingsodis",
    "Pakalnes k., Kretingos r. sav.": "",  # "-es" without the dot: no rule, not in the table
    # missing commas
    "Liepų g. Žibininkų k. Kretingos r. sav.": "Žibininkai",
    "Žibininkų k. Kretingos r. sav.": "Žibininkai",
    "Kretingos m. Kretingos r. sav.": "Kretinga",
    "Kretingos r. sav. Stančiuose": "Stančiai",
    # two settlements
    "Darbėnų mstl., Laukžemės k.": "",
    "Kretinga, Padvarių k.": "",
    "Kretinga, Kretingos m.": "Kretinga",
    "Kretingoje, Kurorto mikrorajone": "Kretinga",
    "Klaipėda, Centras": "Klaipėda",
    "Namai, Kretinga": "",  # a category word first: not a place the table knows
    # endings
    "Kretingsodžio k.": "Kretingsodis",
    "Kretingsodyje": "Kretingsodis",
    "Panevėžyje": "Panevėžys",
    "Kalnalyje": "",  # "-yje": -is or -ys
    "Kretingos r. sav., Kalnalio k.": "",  # "-io": -is, -ys or -ias
    "Šventojoje, Jūros g. 3A": "Šventoji",
    "Salantų m.": "Salantai",
    "Gargždų m.": "Gargždai",
    "Plungės m.": "Plungė",
    "Šilalės m.": "Šilalė",  # outside the table, "-ės" has one nominative
    "Bruzdeilyno k.": "Bruzdeilynas",
    "Kretingos r. sav., Sakiškėse": "Sakiškės",
    "Jokūbavo miestelyje": "Jokūbavas",
    "Kretigos m.": "Kretiga",  # the portal's typo, kept: the rule cannot know
    # initials and building numbers are not settlement markers
    "Jono K. Chodkevičiaus g., Kretingos m.": "Kretinga",
    "M. Valančiaus, Kretinga": "",
    "Trakų g. 5 k. 2, Kretinga": "Kretinga",
}


class TestSettlementName:
    @pytest.mark.parametrize(("address", "city"), CITIES.items())
    def test_city(self, address, city):
        assert settlement_name(address) == city

    def test_odd_inputs(self):
        assert settlement_name(None) == ""
        assert settlement_name(" , ,") == ""

    def test_table_names_fold_apart(self):
        """Each table entry folds to its own key: no two names collide."""
        assert len(SETTLEMENTS) == len(set(SETTLEMENTS.values()))
        assert all(fold(name) == key for key, name in SETTLEMENTS.items())

    def test_a_filled_city_leaves_the_key_alone(self):
        """The pipeline keys first, then fills; and for every comma-separated input, keying
        with the filled city gives the same key anyway. The missing-comma inputs are the
        exception (the key finds no settlement there), which is why the key comes first."""
        no_commas = {
            "Liepų g. Žibininkų k. Kretingos r. sav.",
            "Žibininkų k. Kretingos r. sav.",
            "Kretingos m. Kretingos r. sav.",
            "Kretingos r. sav. Stančiuose",
        }
        for address in set(PINNED_KEYS) | set(CITIES):
            if address in no_commas:
                continue
            assert address_key(address, settlement_name(address)) == address_key(address, "")


class TestListingCity:
    def test_the_source_city_is_kept_as_written(self):
        given = "Lazdininkų k."
        assert listing_city("Liepų g., Žibininkų k., Kretingos r. sav.", given) is given

    @pytest.mark.parametrize("missing", ["", "   ", None])
    def test_a_missing_city_comes_from_the_address(self, missing):
        assert listing_city("Liepų g., Žibininkų k., Kretingos r. sav.", missing) == "Žibininkai"

    def test_unsure_stays_empty(self):
        assert listing_city("Medomiškių k., Kretingos r. sav.", "") == ""
        assert listing_city("Kretingos r. sav.", None) == ""


@pytest.mark.django_db
class TestBackfillCities:
    def run(self, *args):
        out = StringIO()
        call_command("backfill_listing_fields", *args, stdout=out)
        return out.getvalue()

    def make(self, address, city, **extra):
        return baker.make_recipe(
            "listings.listing_recipe", address_raw=address, city=city, price=None, **extra
        )

    def test_dry_run_counts_and_writes_nothing(self):
        row = self.make("Liepų g., Žibininkų k., Kretingos r. sav.", "")
        output = self.run("--dry-run")
        assert "Would fill city on 1 listings." in output
        row.refresh_from_db()
        assert row.city == ""

    def test_fills_blank_cities_once_and_never_overwrites(self):
        address = "Liepų g., Žibininkų k., Kretingos r. sav."
        key_before = address_key(address, "")
        blank = self.make(address, "", address_key=key_before)
        unsure = self.make("Medomiškių k., Kretingos r. sav.", "")
        given = self.make(address, "Kretinga")

        output = self.run()

        assert "Filled city on 1 listings." in output
        blank.refresh_from_db()
        unsure.refresh_from_db()
        given.refresh_from_db()
        assert blank.city == "Žibininkai"
        assert "zibininkai" in blank.search_text  # the search text follows the city
        assert blank.address_key == key_before
        assert unsure.city == ""
        assert given.city == "Kretinga"  # never rewritten

        again = self.run()
        assert "Filled city on 0 listings." in again
        assert Listing.objects.count() == 3

    def test_key_is_computed_before_the_city(self):
        """A row with neither key nor city gets the key the scrape pipeline would give it."""
        address = "Liepų g. Žibininkų k. Kretingos r. sav."
        row = self.make(address, "", address_key="")
        self.run()
        row.refresh_from_db()
        assert row.city == "Žibininkai"
        assert row.address_key == address_key(address, "") == "||"
