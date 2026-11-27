from django.contrib.gis import admin as gis_admin

from apps.listings.models import (
    AttentionItem,
    ExcludedListing,
    Listing,
    ListingChange,
    ListingPhotoHash,
    PriceChange,
    ScrapeRun,
    SourceState,
)


class _RefuseDelete:
    def has_delete_permission(self, request, obj=None) -> bool:
        return False


class NoDeleteInlineMixin(_RefuseDelete):
    """CLAUDE.md rule 8: nothing is ever deleted, so an inline offers no "Delete" checkbox."""

    can_delete = False


class NoDeleteAdminMixin(_RefuseDelete):
    """The same guard for a ModelAdmin: no delete page, no bulk "delete selected".

    Deleting a `Listing` would cascade through its price history, change log, photo hashes,
    exclusion, evaluation, feedback and dedup pairs. "Remove" means an `is_active` flag or a
    status change, edited in the admin like any other field. Put this first in the bases of
    every ModelAdmin (and `NoDeleteInlineMixin` in every inline) of the listings, personal,
    search and classifier apps; `test_admin_no_delete` walks the admin registry and fails for
    a class that forgot it.
    """

    def get_actions(self, request):
        # Django already hides the action when delete is refused; dropping it by name keeps
        # that true even if a class later widens has_delete_permission.
        actions = super().get_actions(request)
        actions.pop("delete_selected", None)
        return actions


@gis_admin.register(Listing)
class ListingAdmin(NoDeleteAdminMixin, gis_admin.GISModelAdmin):
    list_display = [
        "title",
        "source",
        "property_type",
        "listing_type",
        "price",
        "area_sqm",
        "rooms",
        "city",
        "is_new_construction",
        "is_active",
        "scraped_at",
    ]
    list_filter = [
        "source",
        "property_type",
        "listing_type",
        "is_new_construction",
        "is_active",
        "city",
    ]
    search_fields = ["title", "address_raw", "city", "cadastral_number", "source_id"]
    readonly_fields = ["first_seen_at", "last_seen_at", "content_hash", "price_per_sqm"]
    list_per_page = 50

    fieldsets = [
        (
            "Šaltinis",
            {"fields": ("source", "source_url", "source_id", "content_hash")},
        ),
        (
            "Pagrindinis",
            {
                "fields": (
                    "title",
                    "description",
                    "property_type",
                    "listing_type",
                    "is_active",
                )
            },
        ),
        (
            "Kaina",
            {"fields": ("price", "price_per_sqm", "currency")},
        ),
        (
            "Dydis",
            {"fields": ("area_sqm", "plot_area_ares", "rooms")},
        ),
        (
            "Pastatas",
            {
                "fields": (
                    "floor",
                    "total_floors",
                    "year_built",
                    "building_type",
                    "heating_type",
                    "energy_class",
                    "is_new_construction",
                ),
                "classes": ("collapse",),
            },
        ),
        (
            "Vieta",
            {
                "fields": (
                    "address_raw",
                    "city",
                    "municipality",
                    "district",
                    "location",
                    "cadastral_number",
                )
            },
        ),
        (
            "Nuotraukos ir duomenys",
            {"fields": ("photo_urls", "raw_data"), "classes": ("collapse",)},
        ),
        (
            "Laikas",
            {"fields": ("scraped_at", "first_seen_at", "last_seen_at")},
        ),
        (
            "Kainos istorija ir būsena",
            {
                "fields": (
                    "previous_price",
                    "price_changed_at",
                    "missed_scans",
                    "inactive_since",
                    "inactive_reason",
                    "address_key",
                    "keyword_score",
                    "keyword_hits",
                ),
                "classes": ("collapse",),
            },
        ),
    ]


@gis_admin.register(ExcludedListing)
class ExcludedListingAdmin(NoDeleteAdminMixin, gis_admin.ModelAdmin):
    list_display = ["listing", "reason", "excluded_at"]
    list_filter = ["excluded_at"]
    search_fields = ["listing__title", "reason"]
    readonly_fields = ["excluded_at"]
    raw_id_fields = ["listing"]


@gis_admin.register(ScrapeRun)
class ScrapeRunAdmin(NoDeleteAdminMixin, gis_admin.ModelAdmin):
    list_display = [
        "spider",
        "status",
        "started_at",
        "finished_at",
        "pages_crawled",
        "items_found",
        "items_new",
        "items_updated",
        "items_dropped",
        "errors",
    ]
    list_filter = ["spider", "status"]
    readonly_fields = [f.name for f in ScrapeRun._meta.fields]


@gis_admin.register(PriceChange)
class PriceChangeAdmin(NoDeleteAdminMixin, gis_admin.ModelAdmin):
    list_display = ["listing", "old_price", "new_price", "currency", "changed_at"]
    raw_id_fields = ["listing", "scrape_run"]
    readonly_fields = [f.name for f in PriceChange._meta.fields]


@gis_admin.register(ListingChange)
class ListingChangeAdmin(NoDeleteAdminMixin, gis_admin.ModelAdmin):
    """Read-only: the scans write this history, nobody edits it."""

    list_display = ["listing", "field", "changed_at", "scrape_run"]
    list_filter = ["field"]
    raw_id_fields = ["listing", "scrape_run"]
    readonly_fields = [f.name for f in ListingChange._meta.fields]

    def has_add_permission(self, request) -> bool:
        return False

    def has_change_permission(self, request, obj=None) -> bool:
        return False


@gis_admin.register(ListingPhotoHash)
class ListingPhotoHashAdmin(NoDeleteAdminMixin, gis_admin.ModelAdmin):
    list_display = ["listing", "dhash", "error", "fetched_at"]
    search_fields = ["dhash", "url"]
    raw_id_fields = ["listing"]


@gis_admin.register(SourceState)
class SourceStateAdmin(NoDeleteAdminMixin, gis_admin.ModelAdmin):
    list_display = [
        "spider",
        "health",
        "consecutive_failures",
        "last_ok_at",
        "backoff_until",
        "session_status",
    ]
    list_filter = ["health", "session_status"]
    readonly_fields = ["updated_at"]


@gis_admin.register(AttentionItem)
class AttentionItemAdmin(NoDeleteAdminMixin, gis_admin.ModelAdmin):
    list_display = ["spider", "kind", "status", "created_at", "notified_at", "resolved_at"]
    list_filter = ["status", "kind", "spider"]
    raw_id_fields = ["scrape_run"]
    readonly_fields = ["created_at"]
