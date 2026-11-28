"""`regeocode_listings --wrong-pins`: active listings pinned on a cached geocode hit that the
geocoder would no longer use are found, counted by kind and, without --dry-run, moved.

- junk: the hit of a query that names no place ("k." → Taxiway K, "m., kretingos, ..." →
  M. Valančiaus g. in Salantai, "mstl." → a cemetery), whatever the distance and precision;
- stale: the hit of a place query this address no longer produces;
- far: the hit of a query without the municipality, farther than GEOCODE_FALLBACK_MAX_KM.

Nothing is deleted: not the listing, not the cache row."""

from io import StringIO
from unittest.mock import patch

import pytest
from django.contrib.gis.geos import Point
from django.core.management import CommandError, call_command
from django.utils import timezone
from model_bakery import baker

from apps.geo.geocoder import cache_key
from apps.geo.management.commands.regeocode_listings import recheck_wrong_pins
from apps.geo.models import GeocodeCache
from apps.geo.tests.test_fallback_distance import (
    ADDRESS,
    FALLBACK,
    FAR,
    MUNICIPALITY,
    NEAR,
    nominatim,
    result,
)
from apps.listings.models import Listing

GET = "apps.geo.geocoder.requests.get"
TAXIWAY_K = ("55.8996", "23.3306")  # Šiauliai airfield, 133 km from Kretinga district
VALANCIAUS_SALANTAI = ("56.0570", "21.5690")  # 25 km from Kretinga: inside the 50 km rule
ROZALIMAS_CEMETERY = ("55.8800", "23.3500")
PAKRUOJIS_DISTRICT = ("55.9700", "23.8500")
KLUONALIAI = ("55.8724", "21.2694")
KRETINGA = ("55.8835", "21.2420")
VYDMANTAI = ("55.8600", "21.3200")
ZERO = {"checked": 0, "junk": 0, "stale": 0, "far": 0, "moved": 0, "unchanged": 0}
ZERO |= {"kept": 0, "unresolved": 0, "geocoder_down": 0}


def point(lat_lon: tuple[str, str]) -> Point:
    return Point(float(lat_lon[1]), float(lat_lon[0]), srid=4326)


def cached(query: str, lat_lon: tuple[str, str], precision: str = "street") -> None:
    GeocodeCache.objects.create(
        query=cache_key(query),
        found=True,
        location=point(lat_lon),
        precision=precision,
        checked_at=timezone.now(),
    )


def pinned(lat_lon, address: str, precision: str = "street", city: str = "", **kwargs):
    return baker.make(
        Listing,
        address_raw=address,
        city=city,
        location=point(lat_lon),
        location_precision=precision,
        is_active=kwargs.pop("is_active", True),
        **kwargs,
    )


def where(listing: Listing) -> tuple[float, float, str]:
    listing.refresh_from_db()
    return (
        round(listing.location.y, 4),
        round(listing.location.x, 4),
        listing.location_precision,
    )


def at(lat_lon: tuple[str, str], precision: str) -> tuple[float, float, str]:
    return (round(float(lat_lon[0]), 4), round(float(lat_lon[1]), 4), precision)


def run(answers: dict | None = None, *, dry_run: bool) -> dict[str, int]:
    with patch(GET, side_effect=nominatim(answers or {})):
        return recheck_wrong_pins(dry_run=dry_run)


@pytest.mark.django_db
class TestJunkPins:
    def test_the_taxiway_pin_is_counted_and_moved_to_the_village(self):
        cached("k.", TAXIWAY_K, precision="exact")
        listing = pinned(TAXIWAY_K, "Kluonalių k., Kretingos r. sav.", precision="exact")
        village = {f"Kluonaliai, {MUNICIPALITY}": [result(*KLUONALIAI, rank=19)]}

        assert run(village, dry_run=True) == ZERO | {"checked": 1, "junk": 1}
        assert where(listing) == at(TAXIWAY_K, "exact")

        assert run(village, dry_run=False) == ZERO | {"checked": 1, "junk": 1, "moved": 1}
        assert where(listing) == at(KLUONALIAI, "city")
        # The cache row stays; the geocoder refuses its query on every read.
        assert GeocodeCache.objects.filter(query="k.", found=True).exists()

    def test_the_salantai_street_cluster_is_caught_although_it_is_near(self):
        cached("m., Kretingos, Kretingos rajono savivaldybė", VALANCIAUS_SALANTAI)
        listing = pinned(VALANCIAUS_SALANTAI, "Kretingos m., Kretingos r. sav.", city="Kretinga")
        town = {f"Kretinga, {MUNICIPALITY}": [result(*KRETINGA, rank=16, name="Kretinga")]}

        assert run(town, dry_run=False) == ZERO | {"checked": 1, "junk": 1, "moved": 1}
        assert where(listing) == at(KRETINGA, "city")

    def test_a_city_level_junk_pin_with_no_answer_goes_to_its_municipality(self):
        cached("mstl.", ROZALIMAS_CEMETERY, precision="city")
        listing = pinned(ROZALIMAS_CEMETERY, "Rozalimo mstl., Pakruojo r. sav.", precision="city")
        district = {"Pakruojo rajono savivaldybė": [result(*PAKRUOJIS_DISTRICT, rank=12)]}

        assert run(district, dry_run=False) == ZERO | {"checked": 1, "junk": 1, "moved": 1}
        assert where(listing) == at(PAKRUOJIS_DISTRICT, "city")

    def test_with_no_answer_and_no_municipality_the_pin_is_left_and_counted(self):
        cached("k.", TAXIWAY_K, precision="exact")
        listing = pinned(TAXIWAY_K, "Kluonalių k.", precision="exact")

        assert run(dry_run=False) == ZERO | {"checked": 1, "junk": 1, "unresolved": 1}
        assert where(listing) == at(TAXIWAY_K, "exact")


@pytest.mark.django_db
class TestStaleAndFarPins:
    def test_a_hit_of_a_place_query_the_address_no_longer_produces_is_stale(self):
        cached("Žinių, Stančiai", FAR)  # what an older parser asked for this address
        listing = pinned(FAR, ADDRESS)
        street = {f"Žinių g., Stančiai, {MUNICIPALITY}": [result(*NEAR)]}

        assert run(street, dry_run=False) == ZERO | {"checked": 1, "stale": 1, "moved": 1}
        assert where(listing) == at(NEAR, "street")

    def test_a_stale_pin_with_no_answer_today_keeps_its_point_and_precision(self):
        """Pinned right by an old spelling of its query (the genitive the parser sent before
        it learned "k."): not known to be wrong, so it never falls to the district centre."""
        cached("Vydmantų, Kretingos rajono savivaldybė", VYDMANTAI, precision="city")
        cached(MUNICIPALITY, KRETINGA, precision="city")
        listing = pinned(VYDMANTAI, ", Kretingos r. sav., Vydmantų k.", "city", city="Vydmantai")

        assert run(dry_run=False) == ZERO | {"checked": 1, "stale": 1, "kept": 1}
        assert where(listing) == at(VYDMANTAI, "city")

    def test_a_stale_pin_is_not_traded_for_a_less_precise_answer(self):
        cached("Žinių, Stančiai", NEAR)
        listing = pinned(NEAR, ADDRESS, precision="street")
        village = {f"Stančiai, {MUNICIPALITY}": [result(*KRETINGA, rank=19, name="Stančiai")]}

        assert run(village, dry_run=False) == ZERO | {"checked": 1, "stale": 1, "kept": 1}
        assert where(listing) == at(NEAR, "street")

    def test_a_far_fallback_pin_is_still_found(self):
        cached(FALLBACK, FAR)
        cached(MUNICIPALITY, ("55.8835", "21.2420"), precision="city")
        listing = pinned(FAR, ADDRESS)

        assert run(dry_run=True) == ZERO | {"checked": 1, "far": 1}
        assert run(dry_run=False)["far"] == 1
        assert where(listing) == at(("55.8835", "21.2420"), "city")


@pytest.mark.django_db
class TestLeftAlone:
    def test_a_pin_on_a_hit_the_parser_still_sends_near_its_municipality(self):
        cached(FALLBACK, NEAR)
        cached(MUNICIPALITY, ("55.8835", "21.2420"), precision="city")
        listing = pinned(NEAR, ADDRESS)

        assert run(dry_run=False) == ZERO | {"checked": 1}
        assert where(listing) == at(NEAR, "street")

    def test_a_pin_on_its_municipality_point_is_not_stale(self):
        """Where a real run with no answer puts an ad: it must not be flagged again."""
        cached(MUNICIPALITY, ("55.8835", "21.2420"), precision="city")
        listing = pinned(("55.8835", "21.2420"), ADDRESS, precision="city")

        assert run(dry_run=False) == ZERO | {"checked": 1}
        assert where(listing) == at(("55.8835", "21.2420"), "city")

    def test_coordinates_the_portal_gave_are_not_ours(self):
        listing = pinned(("54.5000", "25.0000"), ADDRESS, precision="exact")

        assert run(dry_run=False) == ZERO | {"checked": 1}
        assert where(listing) == at(("54.5000", "25.0000"), "exact")

    def test_an_inactive_listing_is_not_looked_at(self):
        cached("k.", TAXIWAY_K, precision="exact")
        listing = pinned(TAXIWAY_K, "Kluonalių k., Kretingos r. sav.", is_active=False)

        assert run(dry_run=False) == ZERO
        assert where(listing)[:2] == at(TAXIWAY_K, "")[:2]


@pytest.mark.django_db
class TestCommand:
    def test_dry_run_prints_the_counts_by_kind(self):
        cached("k.", TAXIWAY_K, precision="exact")
        pinned(TAXIWAY_K, "Kluonalių k., Kretingos r. sav.", precision="exact")
        out = StringIO()

        with patch(GET, side_effect=nominatim({})):
            call_command("regeocode_listings", "--wrong-pins", "--dry-run", stdout=out)

        assert out.getvalue().strip() == (
            "wrong pins: checked 1, junk 1, stale 0, far 0; moved 0, unchanged 0, kept 0, "
            "unresolved 0, geocoder down 0 (dry run, nothing written)"
        )

    def test_dry_run_alone_is_refused(self):
        with pytest.raises(CommandError, match="--wrong-pins"):
            call_command("regeocode_listings", "--dry-run", stdout=StringIO())
