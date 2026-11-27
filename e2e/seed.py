"""Deterministic data for the end-to-end suite, fed to `manage.py shell` in the private backend:

    bash scripts/wt.sh e2e seed            (what `bash scripts/wt.sh e2e` runs first)

It refuses to run unless it is inside the private app copy of `scripts/wt.sh up` (the
NT_PRIVATE_APP=1 marker) on a `realestate_<checkout>` database that is not a restored copy,
because the first thing it does is clear every table it fills.
Listings go through the real write path (apps.listings.store.save_scraped), so signals, price
history and keyword scoring run as in a crawl; the duplicate matcher runs afterwards, as it does
after a scan. Running it twice gives the same state: it wipes first, then fills.

What the database holds afterwards (the tests rely on these numbers; see e2e/README.md):

    13 listings = 12 properties on the list: the house at Vilniaus g. 12 is one property from
    two portals (merged by the matcher, price history on both), one house with a price drop,
    two houses 300 m apart (disliking one hides both), three plots, one house inside a disliked
    area (hidden), one inactive ad, one house with a town-level pin, and one pair the matcher
    cannot decide (unsure, waits for the owner).
    A home point in Kretinga, one keyword rule, one disliked area, three healthy scan runs and
    one open needs-attention item for a registry source (capital), no marks, no saved filters.
    The three plots carry a land purpose and utilities, the Jakubavai plot is reserved (seen
    unreserved first, so the change log has that row), and the house at Kurmaičiai 9 grew by
    4 m² and one photo between two sightings (two more change-log rows). No stages, no alerts.
"""

import hashlib
import json
import os
from datetime import timedelta

from django.conf import settings
from django.contrib.gis.geos import Point
from django.db import connection
from django.utils import timezone

from apps.classifier.dedup import run_dedup
from apps.classifier.models import DedupPair, ListingCluster
from apps.listings.models import (
    AttentionItem,
    Listing,
    ListingChange,
    PriceChange,
    ScrapeRun,
    SourceState,
)
from apps.listings.normalize import address_key
from apps.listings.store import save_scraped
from apps.personal.models import DislikedLocation, KeywordRule, ListingMark, UserSettings
from apps.search.models import DigestItem, DigestLog, InstantAlert, SavedSearch

# --- The guard (begin) ---------------------------------------------------------------------
# The first thing the seed does is clear every table it fills, so it runs only in the private
# app copy that `scripts/wt.sh up` starts, which carries NT_PRIVATE_APP=1 (the main stack never
# does). The database name is a second, independent check: never the live `realestate`, and
# never a restored copy (scripts/stack.sh tells the owner to point DATABASE_URL at
# `realestate_restored_<date>` after a restore, which then IS the live database).
# e2e/test_harness.py executes exactly this block, so keep it free of imports and of Django.

PRIVATE_MARKER = "NT_PRIVATE_APP"
LIVE_DB_PREFIXES = ("realestate_restored", "realestate_restorecheck")


def refusal(db_name: str, env) -> str | None:
    """Why the seed must not run on this database in this environment; None when it may."""
    if env.get(PRIVATE_MARKER) != "1":
        return (
            f"{PRIVATE_MARKER}=1 is not set: this is not a private app copy "
            "started by `bash scripts/wt.sh up`."
        )
    if db_name == "realestate" or db_name.startswith(LIVE_DB_PREFIXES):
        return f"database {db_name!r} is, or may be, the live one (the real or a restored copy)."
    if not db_name.startswith("realestate_"):
        return f"database {db_name!r} is not named realestate_<checkout>."
    return None


# --- The guard (end) -----------------------------------------------------------------------

db_name = connection.settings_dict["NAME"]
_reason = refusal(db_name, os.environ)
if _reason:
    raise SystemExit(f"e2e seed refused: {_reason}")

HOME = (55.8895, 21.2428)  # Kretinga, centre
HOME_LABEL = "Kretinga, centras"

# (key, source, type, title, description, prices, area, plot, rooms, year, address, city,
#  (lat, lng), precision). `prices` is the sequence the ad went through: the last is current.
SPECS = [
    (
        "vilniaus12-a",
        "aruodas",
        "house",
        "Mūrinis namas Vilniaus g. 12, Kretinga",
        "Tvarkingas namas su šuliniu sode, šalia parkas.",
        [135000, 125000],
        120,
        12,
        5,
        1998,
        "Vilniaus g. 12, Kretinga",
        "Kretinga",
        (55.88970, 21.24000),
        "exact",
    ),
    (
        "vilniaus12-d",
        "domoplius",
        "house",
        "Namas Kretingoje, Vilniaus g. 12",
        "Parduodamas namas Vilniaus gatvėje, sode yra šulinys.",
        [130000, 124500],
        121,
        12,
        5,
        1998,
        "Vilniaus g. 12, Kretinga",
        "Kretinga",
        (55.88972, 21.24003),
        "exact",
    ),
    (
        "kartena7",
        "aruodas",
        "house",
        "Sodyba prie miško Kartenoje",
        "Sodyba šalia miško, ramu, daug žalumos.",
        [105000, 98000],
        95,
        25,
        4,
        1985,
        "Žaliosios g. 7, Kartena",
        "Kartena",
        (55.9395, 21.4592),
        "street",
    ),
    (
        "kurmaiciai5",
        "skelbiu",
        "house",
        "Namas Kurmaičiuose, Sodų g. 5",
        "Nedidelis namas ramioje vietoje.",
        [64000],
        70,
        15,
        3,
        1972,
        "Sodų g. 5, Kurmaičiai",
        "Kurmaičiai",
        (55.9611, 21.2036),
        "street",
    ),
    (
        "kurmaiciai9",
        "domoplius",
        "house",
        "Namas Kurmaičiuose, Sodų g. 9",
        "Šviesus namas su pavėsine.",
        [72000],
        80,
        18,
        4,
        1978,
        "Sodų g. 9, Kurmaičiai",
        "Kurmaičiai",
        (55.9632, 21.2058),
        "street",
    ),
    (
        "salantai3",
        "skelbiu",
        "house",
        "Namas Salantuose, Pramonės g. 3",
        "Namas šalia gamyklos.",
        [41000],
        60,
        6,
        3,
        1965,
        "Pramonės g. 3, Salantai",
        "Salantai",
        (56.0545, 21.5775),
        "street",
    ),
    (
        "plot-darbenai",
        "domoplius",
        "plot",
        "Namų valdos sklypas Darbėnuose",
        "Lygus sklypas prie miško, yra elektra.",
        [32000],
        None,
        15,
        None,
        None,
        "Liepų g., Darbėnai",
        "Darbėnai",
        (56.1310, 21.2800),
        "street",
    ),
    (
        "plot-dupulciai",
        "aruodas",
        "plot",
        "Sklypas Dupulčių kaime",
        "Sklypas su šuliniu, privažiavimas asfaltuotas.",
        [21500],
        None,
        10,
        None,
        None,
        "Dupulčių k., Kretingos r. sav.",
        "Kretinga",
        (55.8500, 21.2200),
        "street",
    ),
    (
        "plot-jakubavai",
        "skelbiu",
        "plot",
        "Sklypas Jakubavų kaime",
        "Didelis sklypas, tinka sodybai.",
        [18000],
        None,
        25,
        None,
        None,
        "Jakubavų k., Kretingos r. sav.",
        "Kretinga",
        (55.9100, 21.3300),
        "street",
    ),
    (
        "palanga2",
        "aruodas",
        "house",
        "Namas Palangoje, Gėlių g. 2",
        "Namas arti jūros.",
        [210000],
        140,
        10,
        6,
        2005,
        "Gėlių g. 2, Palanga",
        "Palanga",
        (55.9175, 21.0686),
        "exact",
    ),
    (
        "raguviskiai",
        "skelbiu",
        "house",
        "Sodyba Raguviškių kaime",
        "Sodyba, tikslaus adreso skelbime nėra.",
        [55000],
        85,
        30,
        4,
        1960,
        "Raguviškių k., Kretingos r. sav.",
        "Kretinga",
        (55.8200, 21.3800),
        "city",
    ),
    (
        "kalnalis-a",
        "aruodas",
        "house",
        "Namas Kalnalio kaime",
        "Tvarkingas gyvenamasis namas.",
        [80000],
        100,
        20,
        4,
        1975,
        "Kalnalio k., Kretingos r. sav.",
        "Kretinga",
        (55.7800, 21.4400),
        "street",
    ),
    (
        "kalnalis-s",
        "skelbiu",
        "house",
        "Sodyba Kalnalyje",
        "Sodyba su ūkiniu pastatu.",
        [86000],
        108,
        20,
        4,
        1976,
        "Kalnalio k.",
        "Kretinga",
        (55.78040, 21.44020),
        "street",
    ),
]
INACTIVE = {"palanga2"}

# Fields added after SPECS was laid out, by ad key (land purpose, utilities).
EXTRA = {
    "plot-darbenai": {
        "land_purpose": "house_plot",
        "utilities": ["electricity", "water", "paved_road"],
    },
    "plot-dupulciai": {"land_purpose": "agricultural", "utilities": []},
    "plot-jakubavai": {"land_purpose": "house_plot", "utilities": ["electricity"]},
    "kartena7": {"utilities": ["electricity", "water"]},
}
# A later sighting of the same ad at the same price with something changed, so the change log
# (ListingChange) has rows: {ad key: the fields that differ}.
LATER = {
    "plot-jakubavai": {"is_reserved": True},
    "kurmaiciai9": {"area_sqm_delta": 4, "extra_photo": True},
}


def wipe() -> None:
    """Clear everything the suite looks at. Marks first: they PROTECT their listing."""
    for model in (
        InstantAlert,  # PROTECTs its filter and its listing
        ListingMark,
        DedupPair,
        ListingCluster,
        DigestItem,
        DigestLog,
        DislikedLocation,
        KeywordRule,
        SavedSearch,
        AttentionItem,
        PriceChange,
        Listing,
        ScrapeRun,
        SourceState,
    ):
        model.objects.all().delete()
    UserSettings.objects.all().delete()


def fields_of(spec, price, now, run_source_id):
    (
        key,
        source,
        ptype,
        title,
        desc,
        _prices,
        area,
        plot,
        rooms,
        year,
        address,
        city,
        pos,
        precision,
    ) = spec
    content = {
        "title": title,
        "desc": desc,
        "area": area,
        "plot": plot,
        "rooms": rooms,
        "year": year,
        "address": address,
    }
    fields = {
        "source": source,
        "source_id": run_source_id,
        "source_url": f"https://{source}.e2e.invalid/skelbimas/{key}",
        "content_hash": hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest(),
        "title": title,
        "description_raw": desc,
        "property_type": ptype,
        "listing_type": "sale",
        "price": price,
        "currency": "EUR",
        "area_sqm": area,
        "plot_area_ares": plot,
        "rooms": rooms,
        "year_built": year,
        "address_raw": address,
        "address_key": address_key(address, city),
        "city": city,
        "location": Point(pos[1], pos[0], srid=4326),
        "location_precision": precision,
        "photo_urls": [
            f"https://photos.e2e.invalid/{key}/1.jpg",
            f"https://photos.e2e.invalid/{key}/2.jpg",
        ],
        "scraped_at": now,
        "raw_data": {"seed": "e2e"},
        "is_reserved": False,
        "land_purpose": "",
        "utilities": [],
    }
    fields.update(EXTRA.get(key, {}))
    return fields


def later_fields(spec, now):
    """The ad as a later scan found it: the current price, with LATER's differences."""
    key, change = spec[0], LATER[spec[0]]
    fields = fields_of(spec, spec[5][-1], now, key)
    if "area_sqm_delta" in change:
        fields["area_sqm"] += change["area_sqm_delta"]
    if change.get("extra_photo"):
        fields["photo_urls"] = [*fields["photo_urls"], f"https://photos.e2e.invalid/{key}/3.jpg"]
    if "is_reserved" in change:
        fields["is_reserved"] = change["is_reserved"]
    marker = json.dumps([fields["content_hash"], sorted(change.items())])
    fields["content_hash"] = hashlib.sha256(marker.encode()).hexdigest()
    return fields


def make_run(source: str, ago: timedelta, **extra) -> ScrapeRun:
    started = timezone.now() - ago
    return ScrapeRun.objects.create(
        spider=source,
        status=ScrapeRun.Status.OK,
        trigger=ScrapeRun.Trigger.BEAT,
        property_type="house",
        walk_complete=True,
        started_at=started,
        finished_at=started + timedelta(minutes=6),
        finish_reason="finished",
        **extra,
    )


def main() -> None:
    wipe()
    now = timezone.now()

    # The owner's side: home point, default radius, no visit history, one keyword rule, one
    # disliked area. The rule goes in first so every ad is scored on save, as in a crawl.
    row = UserSettings.load()
    row.home_location = Point(HOME[1], HOME[0], srid=4326)
    row.home_label = HOME_LABEL
    row.default_dislike_radius_m = settings.DEFAULT_DISLIKE_RADIUS_M
    row.max_home_distance_m = None
    row.last_visit_at = None
    row.previous_visit_at = None
    row.save()
    KeywordRule.objects.create(label="Miškas šalia", terms=["mišk"], weight=2.0)
    DislikedLocation.objects.create(
        location=Point(21.5760, 56.0560, srid=4326),
        radius_m=1500,
        label="Salantų pramonės zona",
        note="Triukšminga",
    )

    # One run per source that has ads, then the ads, crediting that run for price history.
    runs = {
        s: make_run(s, timedelta(hours=3 + i))
        for i, s in enumerate(("aruodas", "domoplius", "skelbiu"))
    }
    counts = {s: {"found": 0, "new": 0, "updated": 0} for s in runs}
    for spec in SPECS:
        source, prices = spec[1], spec[5]
        for price in prices:
            listing_fields = fields_of(spec, price, now, spec[0])
            _listing, outcome = save_scraped(listing_fields, run_id=runs[source].pk)
        counts[source]["found"] += 1
        counts[source]["new"] += 1
    for spec in SPECS:
        if spec[0] in LATER:
            save_scraped(later_fields(spec, now), run_id=runs[spec[1]].pk)
    changed = set(ListingChange.objects.values_list("field", flat=True))
    if not {"is_reserved", "area_sqm"} <= changed:
        raise SystemExit(f"e2e seed: the change log lacks the seeded rows (it has {changed!r})")
    for source, run in runs.items():
        c = counts[source]
        ScrapeRun.objects.filter(pk=run.pk).update(
            pages_crawled=4,
            links_seen=c["found"] + 20,
            items_found=c["found"],
            items_saved=c["found"],
            items_new=c["new"],
            items_updated=0,
            items_unchanged=0,
        )
    # An older, quieter run each, so the history table has more than one row per source.
    for i, source in enumerate(("aruodas", "domoplius")):
        make_run(
            source,
            timedelta(days=1, hours=i),
            pages_crawled=4,
            links_seen=30,
            items_found=9,
            items_saved=9,
            items_new=0,
            items_unchanged=9,
        )

    # The ad that left its portal: switched off the way the lifecycle step does it, never deleted.
    Listing.objects.filter(source_id__in=INACTIVE).update(
        is_active=False,
        inactive_since=now - timedelta(days=2),
        inactive_reason="not_seen",
        missed_scans=3,
    )

    # What the owner would see after a scan: the matcher ran. Merges the two Vilniaus g. 12 ads
    # and records the Kalnalio pair as unsure (no AI key in the private backend).
    report = run_dedup()
    merged = ListingCluster.objects.count()
    unsure = DedupPair.objects.filter(decision="unsure").count()
    if merged != 1 or unsure != 1:
        raise SystemExit(
            f"e2e seed: the matcher did not give 1 merged group and 1 unsure pair "
            f"(groups={merged}, unsure={unsure}); its report: {report!r}"
        )

    # One open needs-attention item for a registry source, made directly (no notification).
    run = make_run(
        "capital",
        timedelta(hours=2),
        pages_crawled=5,
        links_seen=40,
        items_found=12,
        items_saved=12,
        items_new=0,
        items_unchanged=12,
    )
    AttentionItem.objects.create(
        spider="capital",
        kind=AttentionItem.Kind.MASS_MISS,
        url="https://capital.e2e.invalid/paieska",
        message=(
            f"Pilnas nuskaitymas #{run.pk} (tipas „Namas“) nerado 9 iš 12 aktyvių skelbimų, "
            "daugiau nei 50 %. Toks nuskaitymas laikomas sugedusiu."
        ),
        scrape_run=run,
    )

    print(
        f"e2e seed ok in {db_name}: {Listing.objects.count()} listings, "
        f"{ListingCluster.objects.count()} merged group, "
        f"{DedupPair.objects.filter(decision='unsure').count()} unsure pair, "
        f"{ScrapeRun.objects.count()} scan runs, "
        f"{ListingChange.objects.count()} change-log rows, "
        f"{AttentionItem.objects.filter(status='open').count()} open attention item"
    )


main()
