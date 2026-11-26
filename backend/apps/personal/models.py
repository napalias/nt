"""The owner's own layer on top of the scraped listings: settings, disliked areas, marks on
ads (seen, favourite, note) and keyword rules.

One user, no accounts: nothing here has a user foreign key. Nothing here is ever deleted by
the app. "Undo" and "remove" are `is_active=False`, so a mistake is always reversible.
"""

from django.conf import settings
from django.contrib.gis.db import models as gis_models
from django.db import models

from apps.listings.models import Listing


def default_dislike_radius_m() -> int:
    return settings.DEFAULT_DISLIKE_RADIUS_M


class UserSettings(models.Model):
    """The single settings row (pk=1). Use `UserSettings.load()`, never `objects.create()`."""

    SINGLETON_PK = 1

    default_dislike_radius_m = models.PositiveIntegerField(
        default=default_dislike_radius_m, verbose_name="Nemėgstamos vietos spindulys (m)"
    )
    # The point distances are measured from ("home", a workplace, the sea: whatever matters).
    home_location = gis_models.PointField(
        geography=True, srid=4326, null=True, blank=True, verbose_name="Namų taškas"
    )
    home_label = models.CharField(max_length=200, blank=True, verbose_name="Namų taško pavadinimas")
    # Optional: hide ads farther than this from the home point. None = no limit.
    max_home_distance_m = models.PositiveIntegerField(
        null=True, blank=True, verbose_name="Didžiausias atstumas nuo namų (m)"
    )
    # "New since last visit": ads first seen after `previous_visit_at` are new. A visit moves
    # last_visit_at into previous_visit_at only after settings.VISIT_GAP_MINUTES away, so
    # reloading the page does not wipe out what is new.
    last_visit_at = models.DateTimeField(
        null=True, blank=True, verbose_name="Paskutinis apsilankymas"
    )
    previous_visit_at = models.DateTimeField(
        null=True, blank=True, verbose_name="Ankstesnis apsilankymas"
    )
    # Sharing with phones and other devices on the home Wi-Fi (apps/personal/lan.py). The key
    # is made the first time sharing is turned on and kept while it is off; a new key signs
    # every device out. Empty: sharing was never turned on.
    lan_share_enabled = models.BooleanField(
        default=False, verbose_name="Bendrinti namų Wi-Fi įrenginiams"
    )
    lan_share_token = models.CharField(
        max_length=64, blank=True, default="", verbose_name="Namų tinklo prisijungimo raktas"
    )
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Atnaujinta")

    class Meta:
        verbose_name = "Nustatymai"
        verbose_name_plural = "Nustatymai"

    def __str__(self) -> str:
        return "Nustatymai"

    def save(self, *args, **kwargs) -> None:
        self.pk = self.SINGLETON_PK
        super().save(*args, **kwargs)

    @classmethod
    def load(cls) -> "UserSettings":
        obj, _created = cls.objects.get_or_create(pk=cls.SINGLETON_PK)
        return obj


class DislikedLocation(models.Model):
    """An area the owner does not want: a point and a radius. Ads inside any active one are
    hidden from the list (shown again with "show hidden"). Undo = `is_active=False`."""

    location = gis_models.PointField(geography=True, srid=4326, verbose_name="Taškas")
    radius_m = models.PositiveIntegerField(
        default=default_dislike_radius_m, verbose_name="Spindulys (m)"
    )
    # The ad whose "don't like this location" button made this entry, if any.
    listing = models.ForeignKey(
        Listing,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="disliked_locations",
        verbose_name="Skelbimas",
    )
    label = models.CharField(max_length=200, blank=True, verbose_name="Pavadinimas")
    note = models.TextField(blank=True, verbose_name="Pastaba")
    is_active = models.BooleanField(default=True, db_index=True, verbose_name="Galioja")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Sukurta")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Atnaujinta")
    deactivated_at = models.DateTimeField(null=True, blank=True, verbose_name="Atšaukta")

    class Meta:
        verbose_name = "Nemėgstama vieta"
        verbose_name_plural = "Nemėgstamos vietos"
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.label or 'Vieta'} ({self.radius_m} m)"


class ListingMark(models.Model):
    """The owner's marks on one ad: seen, favourite, note, and where the property stands in
    the search (stage, viewing time, reminder). One row per listing, made on the first mark.
    PROTECT: a listing that carries the owner's notes cannot be deleted."""

    class Stage(models.TextChoices):
        CALL = "call", "Skambinti"
        VIEWING_PLANNED = "viewing_planned", "Suplanuota apžiūra"
        VIEWED = "viewed", "Apžiūrėta"
        NEGOTIATING = "negotiating", "Derybos"
        REJECTED = "rejected", "Atmesta"

    listing = models.OneToOneField(
        Listing, on_delete=models.PROTECT, related_name="mark", verbose_name="Skelbimas"
    )
    seen_at = models.DateTimeField(null=True, blank=True, db_index=True, verbose_name="Peržiūrėta")
    is_favourite = models.BooleanField(default=False, db_index=True, verbose_name="Mėgstamas")
    favourited_at = models.DateTimeField(null=True, blank=True, verbose_name="Pažymėta mėgstamu")
    note = models.TextField(blank=True, verbose_name="Pastaba")
    note_updated_at = models.DateTimeField(null=True, blank=True, verbose_name="Pastaba atnaujinta")
    # "" = no stage. A stage only labels the property: it hides nothing and sends nothing.
    stage = models.CharField(
        max_length=16, choices=Stage.choices, blank=True, default="", verbose_name="Etapas"
    )
    viewing_at = models.DateTimeField(null=True, blank=True, verbose_name="Apžiūros laikas")
    remind_at = models.DateField(null=True, blank=True, db_index=True, verbose_name="Priminti")
    # When `stage` last took a different value (a clear counts); a repeat does not move it.
    stage_changed_at = models.DateTimeField(null=True, blank=True, verbose_name="Etapas pakeistas")
    # Set aside by the owner ("Slėpti"): off the main lists, kept in the "Paslėpti" tab, for
    # "maybe later". Unlike the stage "rejected" (a no). None = not hidden.
    hidden_at = models.DateTimeField(
        null=True, blank=True, db_index=True, verbose_name="Paslėpta savininko"
    )
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Atnaujinta")

    class Meta:
        verbose_name = "Skelbimo žyma"
        verbose_name_plural = "Skelbimų žymos"

    def __str__(self) -> str:
        return f"Žyma: {self.listing_id}"


class KeywordRule(models.Model):
    """A word the owner cares about and how much: "šulinys" +2, "geležinkelis" -3.

    `terms` are lower-case word stems; an ad matches the rule when any stem starts a word of
    its title or description, diacritics ignored, so "mišk" finds miškas, miško, miške. An
    ad's keyword_score is the sum of the weights of the active rules it matches."""

    label = models.CharField(max_length=100, unique=True, verbose_name="Pavadinimas")
    terms = models.JSONField(default=list, verbose_name="Žodžių kamienai")
    weight = models.FloatField(default=1.0, verbose_name="Svoris")
    is_active = models.BooleanField(default=True, db_index=True, verbose_name="Galioja")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Sukurta")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Atnaujinta")

    class Meta:
        verbose_name = "Raktažodžio taisyklė"
        verbose_name_plural = "Raktažodžių taisyklės"
        ordering = ["-weight", "label"]

    def __str__(self) -> str:
        return f"{self.label} ({self.weight:+g})"
