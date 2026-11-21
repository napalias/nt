"""NormalizePipeline fills a missing city from the address (normalize.listing_city) and keeps
a city the source gave. The rules themselves are tested in the backend
(apps/listings/tests/test_normalize_city.py); this is the pipeline path.

Run: python -m unittest tests.test_city_from_address
"""

import unittest

from realestate_spiders.pipelines import GeocodePipeline, normalize
from tests.test_pipelines import normalized


class CityFromAddressTest(unittest.TestCase):
    def test_a_source_city_is_kept_as_written(self):
        address = "Liepų g., Žibininkų k., Kretingos r. sav."
        item, _ = normalized(address=address, city="Lazdininkų k.")
        self.assertEqual(item["city"], "Lazdininkų k.")

    def test_a_missing_city_is_filled_from_the_address(self):
        for address, city in {
            "Liepų g., Žibininkų k., Kretingos r. sav.": "Žibininkai",
            "Kretingos m., Kretingos r. sav.": "Kretinga",
            "Kretingos r. sav., Stančiuose, Žinių g.": "Stančiai",
        }.items():
            item, _ = normalized(address=address, city="")
            self.assertEqual(item["city"], city, address)

    def test_a_none_city_is_filled_too(self):
        item, _ = normalized(address="Jokūbavo k., Kretingos r. sav.", city=None)
        self.assertEqual(item["city"], "Jokūbavas")

    def test_unsure_stays_empty(self):
        for address in ("Medomiškių k., Kretingos r. sav.", "Kretingos r. sav."):
            item, _ = normalized(address=address, city="")
            self.assertEqual(item["city"], "", address)

    def test_the_key_is_what_the_source_city_gives(self):
        address = "Liepų g., Žibininkų k., Kretingos r. sav."
        item, _ = normalized(address=address, city="")
        self.assertEqual(item["address_key"], normalize.address_key(address, ""))
        self.assertEqual(item["address_key"], "zibininkai|liepu|")

    def test_every_fallback_place_is_in_the_settlement_table(self):
        """The geocoder's fallback centres and the city table name the same places."""
        missing = [
            name
            for name in GeocodePipeline.CITY_FALLBACK
            if normalize.fold(name) not in normalize.SETTLEMENTS
        ]
        self.assertEqual(missing, [])


if __name__ == "__main__":
    unittest.main()
