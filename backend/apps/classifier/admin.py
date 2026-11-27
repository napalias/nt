from django.contrib import admin

from apps.classifier.models import (
    DedupPair,
    LearnedPreference,
    ListingCluster,
    ListingEvaluation,
    UserFeedback,
)
from apps.listings.admin import NoDeleteAdminMixin


@admin.register(ListingEvaluation)
class ListingEvaluationAdmin(NoDeleteAdminMixin, admin.ModelAdmin):
    list_display = [
        "listing",
        "verdict",
        "match_score",
        "classified_at",
        "model_used",
    ]
    list_filter = ["verdict", "model_used"]
    search_fields = ["listing__title", "summary"]
    readonly_fields = ["classified_at"]


@admin.register(UserFeedback)
class UserFeedbackAdmin(NoDeleteAdminMixin, admin.ModelAdmin):
    list_display = ["listing", "feedback_type", "reason", "created_at"]
    list_filter = ["feedback_type"]
    search_fields = ["listing__title", "reason"]
    readonly_fields = ["created_at"]


@admin.register(LearnedPreference)
class LearnedPreferenceAdmin(NoDeleteAdminMixin, admin.ModelAdmin):
    list_display = [
        "preference_type",
        "pattern",
        "weight",
        "is_active",
        "created_at",
    ]
    list_filter = ["preference_type", "is_active"]
    search_fields = ["pattern"]
    list_editable = ["is_active", "weight"]


@admin.register(DedupPair)
class DedupPairAdmin(NoDeleteAdminMixin, admin.ModelAdmin):
    list_display = ["listing_a", "listing_b", "decision", "decided_by", "score", "updated_at"]
    list_filter = ["decision", "decided_by"]
    raw_id_fields = ["listing_a", "listing_b"]
    readonly_fields = ["created_at", "updated_at"]


@admin.register(ListingCluster)
class ListingClusterAdmin(NoDeleteAdminMixin, admin.ModelAdmin):
    list_display = ["id", "method", "confidence", "canonical", "created_at", "listing_count"]
    readonly_fields = ["created_at", "updated_at"]
    filter_horizontal = ["listings"]

    def listing_count(self, obj):
        return obj.listings.count()

    listing_count.short_description = "Skelbimų sk."
