"""The city an ad gets from its address when the portal gives none (normalize.settlement_name),
and the address keys of the same inputs, pinned: the key is a stored dedup signal and must not
move when the settlement code is shared with the city code."""

import pytest

from apps.listings.normalize import address_key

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
