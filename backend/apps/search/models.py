from django.conf import settings
from django.db import models
from django.utils import timezone


class SavedSearch(models.Model):
    """A saved filter: a named set of conditions the owner applies to the list with one click
    and that the daily digest uses to pick new ads.

    Every condition is optional. No `lat`/`lng` means "anywhere"; `property_types` empty means
    any type (the older single `property_type` is still honoured when the list is empty)."""

    name = models.CharField(max_length=200, verbose_name="Pavadinimas")
    lat = models.FloatField(null=True, blank=True, verbose_name="Platuma")
    lng = models.FloatField(null=True, blank=True, verbose_name="Ilguma")
    radius_m = models.IntegerField(
        default=settings.DEFAULT_SEARCH_RADIUS_M, verbose_name="Spindulys (m)"
    )
    min_price = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True, verbose_name="Min kaina"
    )
    max_price = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True, verbose_name="Max kaina"
    )
    rooms = models.PositiveSmallIntegerField(null=True, blank=True, verbose_name="Kambariai")
    property_type = models.CharField(max_length=16, blank=True, verbose_name="Turto tipas")
    # Listing.PropertyType values; several may be picked ("house" and "plot").
    property_types = models.JSONField(default=list, blank=True, verbose_name="Turto tipai")
    listing_type = models.CharField(max_length=8, default="sale", verbose_name="Skelbimo tipas")
    is_new_construction = models.BooleanField(null=True, verbose_name="Naujos statybos")
    min_area_sqm = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True, verbose_name="Min plotas kv.m"
    )
    max_area_sqm = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True, verbose_name="Max plotas kv.m"
    )
    min_plot_ares = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True, verbose_name="Min sklypas arais"
    )
    max_plot_ares = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True, verbose_name="Max sklypas arais"
    )
    # Words that must all appear in the title or description (matched like keyword rules:
    # word stems, diacritics ignored).
    keywords = models.JSONField(default=list, blank=True, verbose_name="Raktažodžiai")
    # Optional: only ads within this distance of the home point (UserSettings.home_location).
    max_home_distance_m = models.PositiveIntegerField(
        null=True, blank=True, verbose_name="Didžiausias atstumas nuo namų (m)"
    )
    hide_disliked = models.BooleanField(default=True, verbose_name="Slėpti nemėgstamas vietas")
    include_in_digest = models.BooleanField(
        default=True, verbose_name="Įtraukti į dienos suvestinę"
    )
    # Send a new matching ad at once instead of in the daily digest; with alert_min_score set,
    # only ads whose keyword_score reaches it. The sending itself lives elsewhere.
    instant_alert = models.BooleanField(default=False, verbose_name="Pranešti iš karto")
    alert_min_score = models.FloatField(
        null=True, blank=True, verbose_name="Mažiausias balas pranešimui"
    )
    last_notified_at = models.DateTimeField(auto_now_add=True, verbose_name="Pask. pranešimas")
    is_active = models.BooleanField(default=True, verbose_name="Aktyvus")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Sukurta")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Atnaujinta")

    class Meta:
        verbose_name = "Išsaugota paieška"
        verbose_name_plural = "Išsaugotos paieškos"
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return self.name


class DigestLog(models.Model):
    """One daily digest that was sent, or tried: when, by which channel, how it went."""

    class Channel(models.TextChoices):
        EMAIL = "email", "El. paštas"
        TELEGRAM = "telegram", "Telegram"

    class Status(models.TextChoices):
        SENT = "sent", "Išsiųsta"
        FAILED = "failed", "Nepavyko"
        EMPTY = "empty", "Nebuvo ką siųsti"

    channel = models.CharField(max_length=16, choices=Channel.choices, verbose_name="Kanalas")
    status = models.CharField(max_length=16, choices=Status.choices, verbose_name="Būsena")
    created_at = models.DateTimeField(default=timezone.now, db_index=True, verbose_name="Laikas")
    listing_count = models.PositiveIntegerField(default=0, verbose_name="Skelbimų")
    error = models.TextField(blank=True, verbose_name="Klaida")

    class Meta:
        verbose_name = "Suvestinės siuntimas"
        verbose_name_plural = "Suvestinių siuntimai"
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.channel} {self.created_at:%Y-%m-%d %H:%M} ({self.status})"


class DigestItem(models.Model):
    """One ad in one sent digest: the record that keeps an ad from being sent twice.

    `reason` is why it was included ("new" or "price_drop"); `price` is the price that was
    sent, so a later, further drop can be told apart from the one already reported."""

    class Reason(models.TextChoices):
        NEW = "new", "Naujas"
        PRICE_DROP = "price_drop", "Atpigo"

    digest = models.ForeignKey(
        DigestLog, on_delete=models.CASCADE, related_name="items", verbose_name="Suvestinė"
    )
    listing = models.ForeignKey(
        "listings.Listing",
        on_delete=models.CASCADE,
        related_name="digest_items",
        verbose_name="Skelbimas",
    )
    channel = models.CharField(
        max_length=16, choices=DigestLog.Channel.choices, verbose_name="Kanalas"
    )
    reason = models.CharField(max_length=16, choices=Reason.choices, verbose_name="Priežastis")
    price = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True, verbose_name="Kaina"
    )
    saved_search = models.ForeignKey(
        SavedSearch,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="digest_items",
        verbose_name="Paieška",
    )
    created_at = models.DateTimeField(default=timezone.now, verbose_name="Laikas")

    class Meta:
        verbose_name = "Suvestinės skelbimas"
        verbose_name_plural = "Suvestinės skelbimai"
        indexes = [models.Index(fields=["listing", "channel", "reason"])]

    def __str__(self) -> str:
        return f"{self.listing_id} ({self.reason}, {self.channel})"


class InstantAlert(models.Model):
    """One ad sent at once because it matched a saved filter with `instant_alert` on.

    The unique (saved filter, ad) pair is what keeps an ad from being sent twice for one
    filter. PROTECT on both sides: filters and ads are never deleted (DELETE switches a
    filter off), and no delete may take this record with it. Written by the alert sender;
    never edited, never deleted."""

    saved_search = models.ForeignKey(
        SavedSearch,
        on_delete=models.PROTECT,
        related_name="instant_alerts",
        verbose_name="Paieška",
    )
    listing = models.ForeignKey(
        "listings.Listing",
        on_delete=models.PROTECT,
        related_name="instant_alerts",
        verbose_name="Skelbimas",
    )
    sent_at = models.DateTimeField(default=timezone.now, db_index=True, verbose_name="Išsiųsta")
    # The DigestLog.Channel values it went out on, e.g. ["telegram"].
    channels = models.JSONField(default=list, blank=True, verbose_name="Kanalai")

    class Meta:
        verbose_name = "Skubus pranešimas"
        verbose_name_plural = "Skubūs pranešimai"
        ordering = ["-sent_at", "-pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["saved_search", "listing"], name="unique_instant_alert_per_search"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.saved_search_id} → {self.listing_id}"
