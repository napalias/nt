from django.contrib.gis import admin as gis_admin

from apps.listings.admin import NoDeleteAdminMixin
from apps.personal.models import DislikedLocation, KeywordRule, ListingMark, UserSettings


@gis_admin.register(UserSettings)
class UserSettingsAdmin(NoDeleteAdminMixin, gis_admin.GISModelAdmin):
    list_display = ["__str__", "default_dislike_radius_m", "home_label", "max_home_distance_m"]
    readonly_fields = ["last_visit_at", "previous_visit_at", "updated_at"]

    def has_add_permission(self, request) -> bool:
        return not UserSettings.objects.exists()


@gis_admin.register(DislikedLocation)
class DislikedLocationAdmin(NoDeleteAdminMixin, gis_admin.GISModelAdmin):
    list_display = ["label", "radius_m", "is_active", "listing", "created_at"]
    list_filter = ["is_active"]
    search_fields = ["label", "note"]
    raw_id_fields = ["listing"]
    readonly_fields = ["created_at", "updated_at", "deactivated_at"]


@gis_admin.register(ListingMark)
class ListingMarkAdmin(NoDeleteAdminMixin, gis_admin.ModelAdmin):
    list_display = ["listing", "is_favourite", "stage", "seen_at", "note_updated_at"]
    list_filter = ["is_favourite", "stage"]
    search_fields = ["listing__title", "note"]
    raw_id_fields = ["listing"]
    readonly_fields = ["updated_at", "stage_changed_at"]


@gis_admin.register(KeywordRule)
class KeywordRuleAdmin(NoDeleteAdminMixin, gis_admin.ModelAdmin):
    list_display = ["label", "weight", "terms", "is_active"]
    list_filter = ["is_active"]
    search_fields = ["label"]
    readonly_fields = ["created_at", "updated_at"]
