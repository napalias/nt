from django.contrib.gis.db import models as gis_models
from django.db import models
from django.db.models import Q
from django.utils import timezone

from apps.listings.blocks import LABELS as BLOCK_KIND_LABELS
from apps.listings.blocks import BlockKind
from apps.listings.textnorm import fold

# The fields Listing.search_text is folded from, in this order.
SEARCH_TEXT_FIELDS = ("title", "description", "address_raw", "city")


def build_search_text(title: str, description: str, address_raw: str, city: str) -> str:
    """What keyword filters search: the four texts joined and folded (lower case, no
    diacritics). Migration 0009's backfill uses it too, so old and new rows agree."""
    return fold(" ".join(part or "" for part in (title, description, address_raw, city)))


class Listing(models.Model):
    class PropertyType(models.TextChoices):
        HOUSE = "house", "Namas"
        FLAT = "flat", "Butas"
        PLOT = "plot", "Sklypas"
        COMMERCIAL = "commercial", "Komercinis"
        COTTAGE = "cottage", "Sodyba"
        PART_OF_HOUSE = "part_of_house", "Namo dalis"

    class ListingType(models.TextChoices):
        SALE = "sale", "Pardavimas"
        RENT = "rent", "Nuoma"

    class LocationPrecision(models.TextChoices):
        EXACT = "exact", "Tikslus"
        STREET = "street", "Gatvės lygio"
        CITY = "city", "Miesto / gyvenvietės centras"

    class BuildingType(models.TextChoices):
        BRICK = "brick", "Mūrinis"
        BLOCK = "block", "Blokinis"
        WOODEN = "wooden", "Medinis"
        MONOLITHIC = "monolithic", "Monolitinis"
        LOG = "log", "Rąstinis"
        FRAME = "frame", "Karkasinis"
        OTHER = "other", "Kita"

    class CheckResult(models.TextChoices):
        OK = "ok", "Dar galioja"
        GONE = "gone", "Pašalintas (404/410)"
        STALE = "stale", "Nebegalioja"
        BLOCKED = "blocked", "Užblokuota"
        ERROR = "error", "Klaida"

    class InactiveReason(models.TextChoices):
        NOT_SEEN = "not_seen", "Neberasta nuskaitant"
        GONE = "gone", "Pašalintas (404/410)"
        STALE = "stale", "Nebegalioja"
        MANUAL = "manual", "Išjungta rankiniu būdu"

    class LandPurpose(models.TextChoices):
        HOUSE_PLOT = "house_plot", "Namų valda"
        AGRICULTURAL = "agricultural", "Žemės ūkio"
        FOREST = "forest", "Miškų ūkio"
        RECREATIONAL = "recreational", "Rekreacinė"
        COMMERCIAL = "commercial", "Komercinė"
        OTHER = "other", "Kita"

    class Utility(models.TextChoices):
        """The codes `utilities` may hold. It is a JSON list, so these are not a field's
        choices: the writer keeps to them, and readers show an unknown code as itself."""

        ELECTRICITY = "electricity", "Elektra"
        WATER = "water", "Vanduo"
        SEWAGE = "sewage", "Kanalizacija"
        GAS = "gas", "Dujos"
        PAVED_ROAD = "paved_road", "Asfaltuotas privažiavimas"

    # --- Source tracking ---
    source = models.CharField(max_length=32, db_index=True, verbose_name="Šaltinis")
    source_url = models.URLField(max_length=500, verbose_name="Šaltinio nuoroda")
    source_id = models.CharField(max_length=64, verbose_name="Šaltinio ID")
    content_hash = models.CharField(max_length=64, db_index=True, verbose_name="Turinio hash")

    # --- Core listing fields ---
    title = models.CharField(max_length=500, verbose_name="Pavadinimas")
    # `description` is the text readers use (frontend, classifier, admin): the cleaned text
    # when one exists, else the scrubbed raw text. description_raw is what the portal said
    # (phones/emails removed); description_clean is the AI-cleaned version. A re-scrape
    # keeps the clean text while the raw text is unchanged.
    description = models.TextField(blank=True, verbose_name="Aprašymas")
    description_raw = models.TextField(blank=True, verbose_name="Aprašymas (originalas)")
    description_clean = models.TextField(blank=True, verbose_name="Aprašymas (išvalytas)")
    property_type = models.CharField(
        max_length=16, choices=PropertyType.choices, db_index=True, verbose_name="Turto tipas"
    )
    listing_type = models.CharField(
        max_length=8, choices=ListingType.choices, db_index=True, verbose_name="Skelbimo tipas"
    )

    # --- Price ---
    price = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True, verbose_name="Kaina"
    )
    price_per_sqm = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True, verbose_name="Kaina už kv.m"
    )
    currency = models.CharField(max_length=3, default="EUR", verbose_name="Valiuta")
    # The price before the latest change and when it changed (the "price dropped" badge).
    # The full history is in PriceChange; these two are copies for cheap filtering.
    previous_price = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True, verbose_name="Ankstesnė kaina"
    )
    price_changed_at = models.DateTimeField(
        null=True, blank=True, db_index=True, verbose_name="Kaina pakeista"
    )

    # --- Size ---
    area_sqm = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True, verbose_name="Plotas kv.m"
    )
    plot_area_ares = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True, verbose_name="Sklypo plotas arais"
    )
    rooms = models.PositiveSmallIntegerField(null=True, blank=True, verbose_name="Kambariai")

    # --- Building details ---
    floor = models.PositiveSmallIntegerField(null=True, blank=True, verbose_name="Aukštas")
    total_floors = models.PositiveSmallIntegerField(
        null=True, blank=True, verbose_name="Aukštų skaičius"
    )
    year_built = models.PositiveSmallIntegerField(
        null=True, blank=True, verbose_name="Statybos metai"
    )
    building_type = models.CharField(
        max_length=16,
        choices=BuildingType.choices,
        blank=True,
        verbose_name="Pastato tipas",
    )
    heating_type = models.CharField(max_length=64, blank=True, verbose_name="Šildymas")
    energy_class = models.CharField(max_length=8, blank=True, verbose_name="Energijos klasė")
    is_new_construction = models.BooleanField(
        default=False, db_index=True, verbose_name="Naujos statybos"
    )

    # --- Location ---
    address_raw = models.CharField(max_length=500, verbose_name="Adresas (originalus)")
    # The address reduced to what two portals would agree on (lower case, no diacritics, no
    # "g." / "r. sav." noise): what cross-source matching compares. Blank = not computed yet.
    address_key = models.CharField(
        max_length=200, blank=True, default="", db_index=True, verbose_name="Adresas (palyginimui)"
    )
    city = models.CharField(max_length=100, blank=True, db_index=True, verbose_name="Miestas")
    municipality = models.CharField(
        max_length=100, blank=True, db_index=True, verbose_name="Savivaldybė"
    )
    district = models.CharField(max_length=100, blank=True, verbose_name="Rajonas / mikrorajonas")
    location = gis_models.PointField(geography=True, srid=4326, verbose_name="Koordinatės")
    # How good `location` is. Blank = unknown (rows scraped before this field existed).
    location_precision = models.CharField(
        max_length=8,
        choices=LocationPrecision.choices,
        blank=True,
        default="",
        verbose_name="Koordinačių tikslumas",
    )
    cadastral_number = models.CharField(
        max_length=64, blank=True, db_index=True, verbose_name="Kadastro numeris"
    )

    # --- Reservation and land (what the portal says; set by the scans, not by the owner) ---
    is_reserved = models.BooleanField(default=False, db_index=True, verbose_name="Rezervuotas")
    land_purpose = models.CharField(
        max_length=16,
        choices=LandPurpose.choices,
        blank=True,
        default="",
        db_index=True,
        verbose_name="Žemės paskirtis",
    )
    # Listing.Utility codes the ad names, in no set order; [] = none named.
    utilities = models.JSONField(default=list, blank=True, verbose_name="Komunikacijos")

    # --- Media ---
    photo_urls = models.JSONField(default=list, verbose_name="Nuotraukų nuorodos")

    # --- Timestamps ---
    first_seen_at = models.DateTimeField(auto_now_add=True, verbose_name="Pirmas pastebėjimas")
    # When a scan last saw the ad on its portal. Only the scrapers' write pipeline moves it:
    # not auto_now, because an admin edit or a description cleanup is not a sighting.
    last_seen_at = models.DateTimeField(
        default=timezone.now, db_index=True, verbose_name="Paskutinis pastebėjimas"
    )
    scraped_at = models.DateTimeField(verbose_name="Nuskaityta")
    is_active = models.BooleanField(default=True, db_index=True, verbose_name="Aktyvus")
    # Complete, healthy scans of this ad's source that did not find it, in a row. At
    # settings.INACTIVE_AFTER_MISSED_SCANS the ad goes inactive (never deleted); a sighting
    # resets the count. See apps/listings/lifecycle.py.
    missed_scans = models.PositiveSmallIntegerField(default=0, verbose_name="Praleisti nuskaitymai")
    inactive_since = models.DateTimeField(null=True, blank=True, verbose_name="Neaktyvus nuo")
    inactive_reason = models.CharField(
        max_length=16,
        choices=InactiveReason.choices,
        blank=True,
        default="",
        verbose_name="Neaktyvumo priežastis",
    )
    # The validity checker (tasks.check_listing_validity) stamps both on every attempt, so
    # it rotates through all active listings: never-checked first, then the longest ago.
    # The result says what the attempt found; "blocked" and "error" are not a verification.
    last_checked_at = models.DateTimeField(
        null=True, blank=True, db_index=True, verbose_name="Paskutinį kartą tikrinta"
    )
    last_check_result = models.CharField(
        max_length=8, choices=CheckResult.choices, blank=True, verbose_name="Patikros rezultatas"
    )

    # --- Personal ranking ---
    # Sum of the weights of the keyword rules this ad matches (apps/personal/scoring.py), and
    # which rules matched. Stored so the list can sort and page by it in the database.
    keyword_score = models.FloatField(default=0, db_index=True, verbose_name="Raktažodžių balas")
    keyword_hits = models.JSONField(default=list, blank=True, verbose_name="Rasti raktažodžiai")
    # build_search_text(title, description, address_raw, city): what keyword filters match with
    # a word-start regex (apps/personal/queries.py). Kept current by save(); never set by hand.
    search_text = models.TextField(blank=True, default="", verbose_name="Paieškos tekstas")

    # --- Raw data ---
    raw_data = models.JSONField(default=dict, blank=True, verbose_name="Neapdoroti duomenys")

    class Meta:
        verbose_name = "Skelbimas"
        verbose_name_plural = "Skelbimai"
        ordering = ["-scraped_at"]
        constraints = [
            models.UniqueConstraint(fields=["source", "source_id"], name="unique_source_listing"),
        ]
        indexes = [
            models.Index(fields=["property_type", "listing_type", "is_active"]),
            models.Index(fields=["price"]),
            models.Index(fields=["area_sqm"]),
            models.Index(fields=["rooms"]),
        ]

    def __str__(self) -> str:
        return f"{self.title} ({self.source})"

    def save(self, *args, **kwargs) -> None:
        # Derived columns follow their sources. With update_fields, a derived column is added
        # whenever one of its sources is written, so `update_or_create(defaults=...)` (which
        # saves with update_fields = the defaults' keys) keeps them current as well.
        if self.area_sqm and self.price and self.area_sqm > 0:
            self.price_per_sqm = self.price / self.area_sqm
        else:
            self.price_per_sqm = None
        self.search_text = build_search_text(
            self.title, self.description, self.address_raw, self.city
        )
        update_fields = kwargs.get("update_fields")
        if update_fields is not None:
            written = set(update_fields)
            if written & {"price", "area_sqm"}:
                written.add("price_per_sqm")
            if written.intersection(SEARCH_TEXT_FIELDS):
                written.add("search_text")
            kwargs["update_fields"] = written
        super().save(*args, **kwargs)


class ExcludedListing(models.Model):
    listing = models.OneToOneField(Listing, on_delete=models.CASCADE, related_name="exclusion")
    reason = models.TextField(blank=True, verbose_name="Priežastis")
    excluded_at = models.DateTimeField(auto_now_add=True, verbose_name="Pašalinta")

    class Meta:
        verbose_name = "Pašalintas skelbimas"
        verbose_name_plural = "Pašalinti skelbimai"

    def __str__(self) -> str:
        return f"Excluded: {self.listing}"


class ScrapeRun(models.Model):
    """One spider run: what it crawled, found, saved and dropped, and how it ended.

    Scheduled runs: `run_spider` creates the row, hands its id to the crawl, and stores the
    log tail when the crawl exits. Inside the crawl the scrapers' ScrapeRunRecorder fills
    in the counts and status. Hand-started `scrapy crawl` runs get a row from the recorder
    alone. Shown on the /scans page; open problems feed /api/scrapes/attention and the
    notification e-mail (apps/listings/notify.py)."""

    class Status(models.TextChoices):
        RUNNING = "running", "Vykdoma"
        OK = "ok", "Sėkminga"
        # Saved some, but with errors, 401/403/429 answers, a block page or >30% dropped.
        PARTIAL = "partial", "Iš dalies"
        EMPTY = "empty", "Nieko nerasta"
        BLOCKED = "blocked", "Užblokuota"
        FAILED = "failed", "Nepavyko"

    class Trigger(models.TextChoices):
        BEAT = "beat", "Pagal grafiką"
        MANUAL = "manual", "Rankinis"

    BLOCK_KIND_CHOICES = [(kind.value, BLOCK_KIND_LABELS[kind]) for kind in BlockKind]
    # Longer start URLs are cut to this on write (apps/listings/scrape_runs.clip_start_url).
    START_URL_MAX_LENGTH = 500

    spider = models.CharField(max_length=32, db_index=True, verbose_name="Šaltinis")
    status = models.CharField(
        max_length=16, choices=Status.choices, default=Status.RUNNING, verbose_name="Būsena"
    )
    trigger = models.CharField(
        max_length=8, choices=Trigger.choices, default=Trigger.MANUAL, verbose_name="Paleista"
    )
    start_url = models.URLField(
        max_length=START_URL_MAX_LENGTH, blank=True, verbose_name="Pradinis URL"
    )
    # The Listing.PropertyType this crawl scanned ("" for gov sources and old rows).
    property_type = models.CharField(max_length=16, blank=True, verbose_name="Turto tipas")
    # 1 for a first try; run_spider's automatic retries count up and point at the first run.
    attempt = models.PositiveSmallIntegerField(default=1, verbose_name="Bandymas")
    retry_of = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="retries",
        verbose_name="Kartoja nuskaitymą",
    )
    # Did every index walk reach its natural end (not max_pages, not an error)? Only then does
    # "this ad was not in the scan" mean anything. None = unknown (old rows, gov sources).
    walk_complete = models.BooleanField(
        null=True, blank=True, verbose_name="Sąrašas pereitas visas"
    )
    started_at = models.DateTimeField(db_index=True, verbose_name="Pradėta")
    finished_at = models.DateTimeField(null=True, blank=True, verbose_name="Baigta")
    finish_reason = models.CharField(max_length=64, blank=True, verbose_name="Pabaigos priežastis")
    pages_crawled = models.PositiveIntegerField(default=0, verbose_name="Puslapiai")
    # Listing links the spider saw on index pages (stat nt/links_seen), else every request
    # the crawl queued (scheduler/enqueued).
    links_seen = models.PositiveIntegerField(default=0, verbose_name="Matytos nuorodos")
    items_found = models.PositiveIntegerField(default=0, verbose_name="Rasta")
    items_saved = models.PositiveIntegerField(default=0, verbose_name="Išsaugota")
    items_new = models.PositiveIntegerField(default=0, verbose_name="Nauji")
    items_updated = models.PositiveIntegerField(default=0, verbose_name="Atnaujinti")
    items_unchanged = models.PositiveIntegerField(default=0, verbose_name="Nepakitę")
    items_dropped = models.PositiveIntegerField(default=0, verbose_name="Atmesti")
    errors = models.PositiveIntegerField(default=0, verbose_name="Klaidos")
    drop_reasons = models.JSONField(default=dict, blank=True, verbose_name="Atmetimo priežastys")
    # The dropped ads themselves, [{"url", "reason", "title"}] (an ad's address and title only,
    # never contact data), at most settings.SCAN_DROPPED_ITEMS_MAX; `dropped_items_cut` counts
    # the ones left out. Shown in the run detail on /scans.
    dropped_items = models.JSONField(default=list, blank=True, verbose_name="Atmesti skelbimai")
    dropped_items_cut = models.PositiveIntegerField(
        default=0, verbose_name="Atmestų skelbimų neišsaugota"
    )
    # How each index walk ended, {"started", "ended", "cut", "failed", "empty"} (counts per
    # start URL, scrape_runs.walk_stats_from_stats). {} for crawls that are not a ListingSpider
    # walk and for rows from before this field. `walk_complete` is the one-bit summary; this says
    # why it was False, e.g. the page cap ("cut"), which health.capped_scans reads.
    walk_stats = models.JSONField(default=dict, blank=True, verbose_name="Sąrašo pabaigos")
    # Every spider argument (-a) the crawl got.
    args = models.JSONField(default=dict, blank=True, verbose_name="Argumentai")
    block_kind = models.CharField(
        max_length=16, choices=BLOCK_KIND_CHOICES, blank=True, verbose_name="Blokavimo tipas"
    )
    needs_human = models.BooleanField(default=False, verbose_name="Reikia žmogaus")
    # Last lines of the crawl's log, contact data scrubbed. Scheduled runs only.
    log_tail = models.TextField(blank=True, verbose_name="Žurnalo pabaiga")
    # When the principal was e-mailed about this run (at most once per source per 24 h).
    notified_at = models.DateTimeField(null=True, blank=True, verbose_name="Pranešta")

    class Meta:
        verbose_name = "Nuskaitymas"
        verbose_name_plural = "Nuskaitymai"
        ordering = ["-started_at"]

    def __str__(self) -> str:
        return f"{self.spider} {self.started_at:%Y-%m-%d %H:%M} ({self.status})"


class PriceChange(models.Model):
    """One observed price of a listing: the first sighting (old_price is None) and every change
    after it. Written by the scrapers' write pipeline; never edited, never deleted."""

    listing = models.ForeignKey(
        Listing, on_delete=models.CASCADE, related_name="price_changes", verbose_name="Skelbimas"
    )
    old_price = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True, verbose_name="Sena kaina"
    )
    new_price = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True, verbose_name="Nauja kaina"
    )
    currency = models.CharField(max_length=3, default="EUR", verbose_name="Valiuta")
    changed_at = models.DateTimeField(default=timezone.now, db_index=True, verbose_name="Pastebėta")
    scrape_run = models.ForeignKey(
        ScrapeRun,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="price_changes",
        verbose_name="Nuskaitymas",
    )

    class Meta:
        verbose_name = "Kainos pokytis"
        verbose_name_plural = "Kainų pokyčiai"
        ordering = ["-changed_at", "-pk"]
        indexes = [models.Index(fields=["listing", "-changed_at"])]

    def __str__(self) -> str:
        return f"{self.listing_id}: {self.old_price} → {self.new_price}"


class ListingChange(models.Model):
    """One field of an ad that a scan found changed (the description, the photos, the area),
    besides the price, which PriceChange records. One row per changed field per scan, the
    values as text. Written by the scrapers' write pipeline; never edited, never deleted."""

    listing = models.ForeignKey(
        Listing, on_delete=models.CASCADE, related_name="changes", verbose_name="Skelbimas"
    )
    field = models.CharField(max_length=64, verbose_name="Laukas")
    old_value = models.TextField(blank=True, verbose_name="Sena reikšmė")
    new_value = models.TextField(blank=True, verbose_name="Nauja reikšmė")
    changed_at = models.DateTimeField(default=timezone.now, db_index=True, verbose_name="Pastebėta")
    scrape_run = models.ForeignKey(
        ScrapeRun,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="listing_changes",
        verbose_name="Nuskaitymas",
    )

    class Meta:
        verbose_name = "Skelbimo pakeitimas"
        verbose_name_plural = "Skelbimų pakeitimai"
        ordering = ["-changed_at", "-pk"]
        indexes = [models.Index(fields=["listing", "-changed_at"])]

    def __str__(self) -> str:
        return f"{self.listing_id}: {self.field}"


class ListingPhotoHash(models.Model):
    """A perceptual hash of one listing photo, for cross-source matching. The image itself is
    fetched once, hashed and thrown away (CLAUDE.md: link photos, never re-host). A row with
    `error` set records a photo that could not be hashed: for good, or, when the text starts
    with "transient", until a later run tries it again (apps/classifier/photo_hash.py)."""

    listing = models.ForeignKey(
        Listing, on_delete=models.CASCADE, related_name="photo_hashes", verbose_name="Skelbimas"
    )
    url = models.URLField(max_length=1000, verbose_name="Nuotraukos nuoroda")
    # 64-bit difference hash as 16 hex characters; blank when `error` is set.
    dhash = models.CharField(max_length=16, blank=True, db_index=True, verbose_name="dHash")
    error = models.CharField(max_length=100, blank=True, verbose_name="Klaida")
    fetched_at = models.DateTimeField(default=timezone.now, verbose_name="Gauta")

    class Meta:
        verbose_name = "Nuotraukos maiša"
        verbose_name_plural = "Nuotraukų maišos"
        constraints = [
            models.UniqueConstraint(fields=["listing", "url"], name="unique_listing_photo_url"),
        ]

    def __str__(self) -> str:
        return f"{self.listing_id}: {self.dhash or self.error}"


class SourceState(models.Model):
    """The current health of one source, kept up to date after every run
    (apps/listings/health.py).

    ScrapeRun is the history; this is the one-row-per-source answer to "is it working, and
    when may it be tried again?" shown on the /scans dashboard."""

    class Health(models.TextChoices):
        UNKNOWN = "unknown", "Nežinoma"
        HEALTHY = "healthy", "Veikia"
        DEGRADED = "degraded", "Veikia iš dalies"
        FAILING = "failing", "Neveikia"
        BLOCKED = "blocked", "Užblokuota"
        PAUSED = "paused", "Sustabdyta"

    class Session(models.TextChoices):
        NONE = "none", "Nenaudojama"
        OK = "ok", "Galioja"
        EXPIRED = "expired", "Pasibaigusi"
        NEEDS_HUMAN = "needs_human", "Reikia žmogaus"

    spider = models.CharField(max_length=32, unique=True, verbose_name="Šaltinis")
    health = models.CharField(
        max_length=16, choices=Health.choices, default=Health.UNKNOWN, verbose_name="Būklė"
    )
    consecutive_failures = models.PositiveSmallIntegerField(
        default=0, verbose_name="Nesėkmės iš eilės"
    )
    last_run_at = models.DateTimeField(null=True, blank=True, verbose_name="Paskutinis nuskaitymas")
    last_ok_at = models.DateTimeField(
        null=True, blank=True, verbose_name="Paskutinis sėkmingas nuskaitymas"
    )
    # No automatic run or retry before this time (exponential backoff after failures).
    backoff_until = models.DateTimeField(null=True, blank=True, verbose_name="Nebandyti iki")
    last_error = models.CharField(max_length=200, blank=True, verbose_name="Paskutinė klaida")
    # The persistent browser profile of a source that needs one (apps/listings/attention.py).
    session_status = models.CharField(
        max_length=16,
        choices=Session.choices,
        default=Session.NONE,
        verbose_name="Naršyklės sesija",
    )
    session_checked_at = models.DateTimeField(null=True, blank=True, verbose_name="Sesija tikrinta")
    # When the owner last queued a scan by hand on /scans (apps/listings/manual_scan.py). It
    # counts as waiting until a run of the source starts after it.
    manual_queued_at = models.DateTimeField(null=True, blank=True, verbose_name="Paleista ranka")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Atnaujinta")

    class Meta:
        verbose_name = "Šaltinio būklė"
        verbose_name_plural = "Šaltinių būklės"
        ordering = ["spider"]

    def __str__(self) -> str:
        return f"{self.spider}: {self.health}"


class AttentionItem(models.Model):
    """Something only the owner can fix: a CAPTCHA, a login wall, a source that keeps failing.

    Opened when a run needs a person, shown as a queue on /scans, and closed by the owner
    ("resolved" asks for the scan to resume, "dismissed" does not). At most one open item per
    source and kind, so a daily blocked scan does not pile up rows. Never deleted."""

    class Kind(models.TextChoices):
        CAPTCHA = "captcha", "Captcha"
        CHALLENGE = "challenge", "Roboto patikra"
        LOGIN = "login", "Reikia prisijungti"
        ROBOTS = "robots", "Draudžia robots.txt"
        FORBIDDEN = "forbidden", "Draudžiama (403)"
        RATE_LIMITED = "rate_limited", "Per dažnai (429)"
        FAILING = "failing", "Nuolat nepavyksta"
        # The removed-ad guard took a complete scan for a broken one (apps/listings/lifecycle.py).
        MASS_MISS = "mass_miss", "Nuskaitymas nerado daugumos skelbimų"
        OTHER = "other", "Kita"

    class Status(models.TextChoices):
        OPEN = "open", "Laukia"
        RESOLVED = "resolved", "Išspręsta"
        DISMISSED = "dismissed", "Atmesta"

    spider = models.CharField(max_length=32, db_index=True, verbose_name="Šaltinis")
    kind = models.CharField(max_length=16, choices=Kind.choices, verbose_name="Rūšis")
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.OPEN,
        db_index=True,
        verbose_name="Būsena",
    )
    # The page the owner should open to solve it (the blocked URL), and what to do there.
    url = models.URLField(max_length=1000, blank=True, verbose_name="Nuoroda")
    message = models.TextField(blank=True, verbose_name="Ką daryti")
    scrape_run = models.ForeignKey(
        ScrapeRun,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="attention_items",
        verbose_name="Nuskaitymas",
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Sukurta")
    last_seen_at = models.DateTimeField(default=timezone.now, verbose_name="Paskutinį kartą matyta")
    notified_at = models.DateTimeField(null=True, blank=True, verbose_name="Pranešta")
    resolved_at = models.DateTimeField(null=True, blank=True, verbose_name="Uždaryta")
    resolution_note = models.CharField(max_length=200, blank=True, verbose_name="Pastaba")
    # Set when the owner says "solved, carry on": the resume task then queues a new scan.
    resume_requested_at = models.DateTimeField(
        null=True, blank=True, verbose_name="Paprašyta tęsti"
    )

    class Meta:
        verbose_name = "Reikia dėmesio"
        verbose_name_plural = "Reikia dėmesio"
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["spider", "kind"],
                condition=Q(status="open"),
                name="one_open_attention_item_per_source_kind",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.spider}: {self.kind} ({self.status})"


class LiveBrowserSession(models.Model):
    """One time a source's browser profile was opened for the owner in the live browser.

    The live browser (compose service `live_browser`, docs/BROWSER_SESSIONS.md) is a headed
    Chromium on a virtual screen that the owner watches and drives from /activity. It also
    runs the scans of browser sources, one thing at a time, so a session waits in the
    `browser` queue until the screen is free. `manual` sessions are opened from the page;
    `block` ones are opened by a crawl that met a CAPTCHA, check or login wall
    (apps/listings/live_browser.take_over_block), and closing one resolves its attention item,
    which re-runs the scan in the same browser. Never deleted."""

    class Purpose(models.TextChoices):
        MANUAL = "manual", "Atidaryta jums"
        BLOCK = "block", "Patikrai išspręsti"

    class Status(models.TextChoices):
        QUEUED = "queued", "Eilėje"
        OPEN = "open", "Atidaryta"
        CLOSED = "closed", "Uždaryta"
        FAILED = "failed", "Nepavyko"

    ACTIVE_STATUSES = (Status.QUEUED, Status.OPEN)

    source = models.CharField(max_length=32, db_index=True, verbose_name="Šaltinis")
    url = models.URLField(max_length=1000, verbose_name="Adresas")
    purpose = models.CharField(
        max_length=8, choices=Purpose.choices, default=Purpose.MANUAL, verbose_name="Paskirtis"
    )
    attention_item = models.ForeignKey(
        AttentionItem,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="live_browser_sessions",
        verbose_name="Įspėjimas",
    )
    status = models.CharField(
        max_length=8,
        choices=Status.choices,
        default=Status.QUEUED,
        db_index=True,
        verbose_name="Būsena",
    )
    # True while the session is queued or open, NULL after. Unique, and Postgres lets any
    # number of rows hold NULL, so at most one session holds the one screen at a time, even
    # when two requests race.
    holds_screen = models.BooleanField(
        null=True, blank=True, unique=True, default=True, verbose_name="Užima ekraną"
    )
    minutes = models.PositiveSmallIntegerField(verbose_name="Trukmė, min.")
    close_requested = models.BooleanField(default=False, verbose_name="Paprašyta uždaryti")
    requested_at = models.DateTimeField(
        default=timezone.now, db_index=True, verbose_name="Paprašyta"
    )
    started_at = models.DateTimeField(null=True, blank=True, verbose_name="Atidaryta")
    ends_at = models.DateTimeField(null=True, blank=True, verbose_name="Užsidarys")
    ended_at = models.DateTimeField(null=True, blank=True, verbose_name="Uždaryta")
    note = models.CharField(max_length=200, blank=True, verbose_name="Pastaba")

    class Meta:
        verbose_name = "Gyvos naršyklės sesija"
        verbose_name_plural = "Gyvos naršyklės sesijos"
        ordering = ["-requested_at", "-pk"]

    def __str__(self) -> str:
        return f"{self.source} {self.purpose} ({self.status})"


class DiscoveredSite(models.Model):
    """A site the weekly search (apps/listings/discovery.py, Brave Search API) found that
    sites.yml does not list. It is only a suggestion: `added` and `dismissed` are set by the
    owner on /sites, and a row is never deleted, so a dismissed site is not suggested again."""

    class Status(models.TextChoices):
        SUGGESTED = "suggested", "Pasiūlyta"
        ADDED = "added", "Pridėta"
        DISMISSED = "dismissed", "Nedomina"

    host = models.CharField(max_length=255, unique=True, verbose_name="Svetainė")
    url = models.URLField(max_length=1000, verbose_name="Pirmoji rasta nuoroda")
    title = models.CharField(max_length=300, blank=True, verbose_name="Pavadinimas")
    description = models.TextField(blank=True, verbose_name="Aprašymas")
    status = models.CharField(
        max_length=10,
        choices=Status.choices,
        default=Status.SUGGESTED,
        db_index=True,
        verbose_name="Būsena",
    )
    # Up to SITE_DISCOVERY_EXAMPLES result pages of this host, newest kept:
    # [{"url": ..., "title": ..., "query": ...}].
    examples = models.JSONField(default=list, blank=True, verbose_name="Pavyzdžiai")
    # The search phrases that found the site.
    searches = models.JSONField(default=list, blank=True, verbose_name="Paieškos frazės")
    first_seen_at = models.DateTimeField(default=timezone.now, verbose_name="Pirmą kartą rasta")
    last_seen_at = models.DateTimeField(default=timezone.now, verbose_name="Paskutinį kartą rasta")
    times_seen = models.PositiveIntegerField(default=1, verbose_name="Kiek kartų rasta")

    class Meta:
        verbose_name = "Rasta svetainė"
        verbose_name_plural = "Rastos svetainės"
        ordering = ["-first_seen_at", "-pk"]

    def __str__(self) -> str:
        return f"{self.host} ({self.status})"


class DiscoveryRun(models.Model):
    """One run of site discovery, so /sites can say when it last ran and how it went. `error`
    is a short Lithuanian text for the page when the run stopped early (bad key, rate limit)."""

    started_at = models.DateTimeField(default=timezone.now, verbose_name="Pradėta")
    finished_at = models.DateTimeField(null=True, blank=True, verbose_name="Baigta")
    searches_sent = models.PositiveSmallIntegerField(default=0, verbose_name="Išsiųsta paieškų")
    results = models.PositiveIntegerField(default=0, verbose_name="Rasta rezultatų")
    new_sites = models.PositiveIntegerField(default=0, verbose_name="Naujų svetainių")
    error = models.CharField(max_length=200, blank=True, verbose_name="Klaida")

    class Meta:
        verbose_name = "Svetainių paieška"
        verbose_name_plural = "Svetainių paieškos"
        ordering = ["-started_at", "-pk"]

    def __str__(self) -> str:
        return f"{self.started_at:%Y-%m-%d %H:%M}: {self.new_sites} new"
