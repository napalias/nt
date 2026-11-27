from django.contrib import admin

from apps.listings.admin import NoDeleteAdminMixin, NoDeleteInlineMixin
from apps.search.models import DigestItem, DigestLog, InstantAlert, SavedSearch


class DigestItemInline(NoDeleteInlineMixin, admin.TabularInline):
    model = DigestItem
    extra = 0
    raw_id_fields = ["listing", "saved_search"]
    readonly_fields = ["created_at"]


@admin.register(DigestLog)
class DigestLogAdmin(NoDeleteAdminMixin, admin.ModelAdmin):
    list_display = ["created_at", "channel", "status", "listing_count"]
    list_filter = ["channel", "status"]
    readonly_fields = ["created_at"]
    inlines = [DigestItemInline]


@admin.register(SavedSearch)
class SavedSearchAdmin(NoDeleteAdminMixin, admin.ModelAdmin):
    list_display = [
        "name",
        "lat",
        "lng",
        "radius_m",
        "listing_type",
        "property_type",
        "instant_alert",
        "is_active",
        "last_notified_at",
        "created_at",
    ]
    list_filter = ["is_active", "instant_alert", "listing_type", "property_type"]
    search_fields = ["name"]
    readonly_fields = ["created_at", "last_notified_at"]


@admin.register(InstantAlert)
class InstantAlertAdmin(NoDeleteAdminMixin, admin.ModelAdmin):
    """Read-only: the record that an ad was sent; editing it could send an ad twice."""

    list_display = ["sent_at", "saved_search", "listing", "channels"]
    list_filter = ["saved_search"]
    raw_id_fields = ["saved_search", "listing"]
    readonly_fields = [f.name for f in InstantAlert._meta.fields]

    def has_add_permission(self, request) -> bool:
        return False

    def has_change_permission(self, request, obj=None) -> bool:
        return False
