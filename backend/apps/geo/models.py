from django.contrib.gis.db import models as gis_models
from django.db import models
from django.utils import timezone


class GeocodeCache(models.Model):
    """One geocoder answer per query string, so an address is looked up once.

    `query` is the normalised text sent to the geocoder (apps/geo/geocoder.py). A miss is
    cached too (`found=False`) and asked again only after
    settings.GEOCODE_NEGATIVE_TTL_DAYS, so a typo does not hammer Nominatim on every scan and
    a street added to OSM later is still picked up."""

    query = models.CharField(max_length=300, unique=True, verbose_name="Užklausa")
    found = models.BooleanField(default=False, verbose_name="Rasta")
    location = gis_models.PointField(
        geography=True, srid=4326, null=True, blank=True, verbose_name="Koordinatės"
    )
    # exact / street / city, the Listing.LocationPrecision of the hit ("" for a miss).
    precision = models.CharField(max_length=8, blank=True, verbose_name="Tikslumas")
    display_name = models.CharField(max_length=300, blank=True, verbose_name="Rastas adresas")
    provider = models.CharField(max_length=16, default="nominatim", verbose_name="Geokoderis")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Sukurta")
    # When the geocoder was last actually asked (not when the cache was read).
    checked_at = models.DateTimeField(default=timezone.now, verbose_name="Tikrinta")
    hits = models.PositiveIntegerField(default=0, verbose_name="Panaudota kartų")

    class Meta:
        verbose_name = "Geokodavimo įrašas"
        verbose_name_plural = "Geokodavimo įrašai"
        ordering = ["-checked_at"]

    def __str__(self) -> str:
        return f"{self.query} → {'rasta' if self.found else 'nerasta'}"
