from django.contrib.gis import admin as gis_admin

from apps.geo.models import GeocodeCache


@gis_admin.register(GeocodeCache)
class GeocodeCacheAdmin(gis_admin.GISModelAdmin):
    list_display = ["query", "found", "precision", "provider", "hits", "checked_at"]
    list_filter = ["found", "precision", "provider"]
    search_fields = ["query", "display_name"]
    readonly_fields = ["created_at"]
