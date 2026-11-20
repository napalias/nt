from django.contrib import admin

from apps.search.models import DigestItem, DigestLog, SavedSearch


class DigestItemInline(admin.TabularInline):
    model = DigestItem
    extra = 0
    raw_id_fields = ["listing", "saved_search"]
    readonly_fields = ["created_at"]


@admin.register(DigestLog)
class DigestLogAdmin(admin.ModelAdmin):
    list_display = ["created_at", "channel", "status", "listing_count"]
    list_filter = ["channel", "status"]
    readonly_fields = ["created_at"]
    inlines = [DigestItemInline]


@admin.register(SavedSearch)
class SavedSearchAdmin(admin.ModelAdmin):
    list_display = [
        "name",
        "lat",
        "lng",
        "radius_m",
        "listing_type",
        "property_type",
        "is_active",
        "last_notified_at",
        "created_at",
    ]
    list_filter = ["is_active", "listing_type", "property_type"]
    search_fields = ["name"]
    readonly_fields = ["created_at", "last_notified_at"]
