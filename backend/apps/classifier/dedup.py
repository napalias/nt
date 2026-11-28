"""Duplicate detection: the same property advertised twice, on several portals or on one.

1. Candidates (cheap, mostly in the database): pairs of active listings with the same
   property and listing type, from any sources, where any of these holds: an equal address
   key with a street part; both pins precise (exact or street) and within
   DEDUP_CANDIDATE_RADIUS_M; the same town (the city, or the address key's settlement when a
   source gives no city) with price and area (plots: plot size) within
   DEDUP_CANDIDATE_TOLERANCE; a near-identical photo hash. Pairs already in one cluster are
   left out.
2. Score (fuzzy.py, pure): address, distance, photos, price, area, plot, rooms, year. Hard
   vetoes make a pair "different". At or above DEDUP_AUTO_SAME (with two kinds of evidence,
   one of them a full address or a photo match) it is "same"; at or below
   DEDUP_AUTO_DIFFERENT "different"; in between, the grey band.
3. Two ads of one portal (fuzzy.same_portal_verdict): a portal lists every house of a
   development, identical in address, price, area and year, so the text cannot tell a
   repost from a twin house. "Same" needs a "same" score plus at least
   DEDUP_SAME_SOURCE_MIN_PHOTOS near-identical photos that no third active ad shows, a
   matching size, and neither ad new construction (renders); the pair must not be ambiguous
   (below). A veto or a score under DEDUP_SAME_SOURCE_REVIEW_MIN is "different" (both cards
   stay). Everything between is "unsure" for the owner: such a pair never goes to the judge
   and is cached while its content holds. At most DEDUP_MAX_SAME_SOURCE_UNSURE_PER_RUN new
   ones a run, most alike first; the rest are scored again next run. Cross-portal pairs are
   decided first and alone use the judge's cap.
4. Grey band (cross-portal pairs): the existing judge (Jev and Claude through judge.ask), at
   most DEDUP_MAX_PAIRS_PER_RUN pairs a run. With no ANTHROPIC_API_KEY nothing is asked: the
   pair is recorded "unsure" and not clustered; the owner can decide it by hand. A failed
   question is asked again next run, at most DEDUP_AI_MAX_FAILURES runs in a row for one
   content (signals["ai_failures"]); then the pair stays "unsure" for the owner
   (signals["ai_gave_up"]) until its content changes.
5. Every decision is a DedupPair row: the pair cache and the audit trail. A fuzzy or AI
   verdict is reused while the pair's content key is unchanged. A manual verdict is final
   and no run rescores it: "same" keeps two ads together, "different" keeps them apart for
   good, also transitively (two clusters are never merged when that would put a manually
   separated pair together), "unsure" leaves the pair to the owner. Undo is below.
6. "Same" pairs merge transitively into one ListingCluster (the older cluster survives), and
   every listing of the property then carries its folded owner mark, so the feed's filters
   and its card agree (personal.services.reconcile_property_marks; it never clears one). An
   automatic merge is also refused when it would join two listings the scorer vetoes
   (different house numbers, say: an ad without a number cannot chain number 12 and number
   14 together) or two active ads of one portal, unless that very pair is recorded "same"
   (by the rule in 3 or by the owner): two ads of one portal joined only through an ad
   elsewhere are two houses matched to that ad. A "same" pair whose ad matches two or more
   ads of one portal is ambiguous and goes to the grey band; this counts the ad's own portal
   too, so an ad matching two of its portal's ads by the scorer is never merged with either
   (cross-portal ambiguity is unchanged). At the end of a run every cluster's canonical ad
   is picked again.
7. Owner verdicts (decide): "same", "different" and "unsure", the undo. Nothing is deleted:
   the pair row stays and each verdict appends the state it replaced to
   signals["history"]. "unsure" puts the pair back in the owner's queue as a manual row
   (no run rescores it, it blocks nothing). Undoing a manual "same" takes out what its merge
   brought in, recreates a group it merged away, gives the cluster its earlier match back
   and restores the blocks it lifted; ads added later stay. Undoing a manual "different"
   lifts the block and puts the ad back into the group it was taken from, unless the owner
   marked it different from another member too. An ad taken out of a group (of any size) is
   put back by "same" between that ad and a member: that lifts the blocks its removal
   recorded against the other members, and only those.

The content key is a digest of both listings' content hashes plus the fields the scorer reads
that the content hash does not cover: the address key (backfilled later), the pin and its
precision (geocoded again later) and the photo hashes (fetched later). Any of them changing
makes the pair worth scoring again.
"""

from __future__ import annotations

import hashlib
import logging
import math
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from decimal import Decimal
from functools import partial
from typing import Any

from django.conf import settings
from django.contrib.gis.measure import D
from django.db import transaction
from django.db.models import Q

from apps.classifier import fuzzy, judge, llm
from apps.classifier.llm import get_client
from apps.classifier.models import DedupPair, JudgmentLog, ListingCluster
from apps.listings.models import Listing, ListingPhotoHash
from apps.listings.textnorm import fold
from apps.personal.services import reconcile_property_marks

logger = logging.getLogger(__name__)

JUDGMENT_KIND = "dedup"
QUESTION_NAME = "same_property"
PRECISE = (Listing.LocationPrecision.EXACT, Listing.LocationPrecision.STREET)
Decision = DedupPair.Decision
DecidedBy = DedupPair.DecidedBy

SAME_PROPERTY = judge.Question.yes_no(
    QUESTION_NAME,
    "Do listing `a` and listing `b`, from two different portals, describe the same physical "
    "property: the same house or plot at the same address, even if the wording, photos or "
    "price differ a little?",
    yes="Same property listed twice",
    no="Two different properties",
)

# Covers adaptive thinking as well as the short answer.
COMPARE_MAX_TOKENS = 1024

COMPARE_SCHEMA = {
    "type": "object",
    "properties": {
        "is_same": {
            "type": "boolean",
            "description": "True if both listings describe the same physical property",
        },
        "confidence": {
            "type": "number",
            "description": "How confident you are, from 0.0 to 1.0",
        },
        "reasoning": {
            "type": "string",
            "description": "Brief explanation of why they match or don't",
        },
    },
    "required": ["is_same", "confidence", "reasoning"],
    "additionalProperties": False,
}

COMPARE_PROMPT = """\
You are comparing two real estate listings from different portals to determine \
if they describe the SAME physical property.

Two listings are the same property if they refer to the same house/flat/plot at \
the same address, even if descriptions differ slightly between portals.

Key signals of a match:
- Same or very similar address
- Same area (±5%) and room count
- Same or very close price
- Similar description details (heating, year, building type)
- Photos from the same property (even if different angles)

Key signals they're different:
- Different addresses or locations
- Significantly different area or room count
- Different property type (house vs flat)
- Clearly different properties from description

## Listing A ({source_a})
{listing_a}

## Listing B ({source_b})
{listing_b}
"""


# --- The AI judge (grey band only) ---


def _listing_summary(listing: Listing) -> str:
    parts = [
        f"Title: {listing.title}",
        f"Price: {listing.price} {listing.currency}" if listing.price else "Price: N/A",
        f"Area: {listing.area_sqm} kv.m" if listing.area_sqm else "",
        f"Plot: {listing.plot_area_ares} a" if listing.plot_area_ares else "",
        f"Rooms: {listing.rooms}" if listing.rooms else "",
        f"Address: {listing.address_raw}",
        f"City: {listing.city}",
        f"Year: {listing.year_built}" if listing.year_built else "",
        f"Building: {listing.get_building_type_display()}" if listing.building_type else "",
        f"Heating: {listing.heating_type}" if listing.heating_type else "",
        f"New: {'Yes' if listing.is_new_construction else 'No'}",
    ]
    if listing.description:
        parts.append(f"Description: {listing.description[:500]}")
    return "\n".join(p for p in parts if p)


def pair_key(a: Listing, b: Listing) -> str:
    """Order-independent digest of the two content hashes: the judge's subject id (it fits
    JudgmentLog.subject_id) and the key of the old JudgmentLog pair cache."""
    first, second = sorted([a.content_hash, b.content_hash])
    return hashlib.sha256(f"{first}\n{second}".encode()).hexdigest()


def compare_pair(listing_a: Listing, listing_b: Listing) -> dict:
    """Ask Claude whether two listings are the same property."""
    return _compare_pair(get_client(), listing_a, listing_b)


def _compare_pair(client, listing_a: Listing, listing_b: Listing) -> dict:
    prompt = COMPARE_PROMPT.format(
        source_a=listing_a.source,
        listing_a=_listing_summary(listing_a),
        source_b=listing_b.source,
        listing_b=_listing_summary(listing_b),
    )

    data = llm.call_structured(
        client,
        model=settings.CLAUDE_FAST_MODEL,
        max_tokens=COMPARE_MAX_TOKENS,
        messages=[{"role": "user", "content": prompt}],
        schema=COMPARE_SCHEMA,
        purpose="compare_listings",
        effort=llm.EFFORT_FAST,
    )

    llm.require_keys(data, tuple(COMPARE_SCHEMA["required"]), "compare_listings")
    if not isinstance(data["is_same"], bool):
        raise llm.InvalidOutputError("compare_listings: is_same must be true or false")
    if not isinstance(data["reasoning"], str):
        raise llm.InvalidOutputError("compare_listings: reasoning must be text")
    data["confidence"] = llm.require_unit_interval(data["confidence"], "confidence")
    return data


def _judge_pair(client, listing_a: Listing, listing_b: Listing, min_confidence: float) -> dict:
    """Decide a grey-band pair with Jev and Claude (judge.ask applies JEV_MODE).

    Returns ``decision`` ("same", "different" or "unsure": Claude said same, but below
    ``min_confidence``), ``confidence``, ``reasoning`` and ``decided_by`` ("jev" or
    "fallback", i.e. Claude). Claude errors propagate.
    """
    claude: dict = {}

    def claude_decides(pending):
        claude.update(_compare_pair(client, listing_a, listing_b))
        return {QUESTION_NAME: claude["is_same"] and claude["confidence"] >= min_confidence}

    state = {"a": judge.listing_state(listing_a), "b": judge.listing_state(listing_b)}
    result = judge.ask(
        JUDGMENT_KIND,
        pair_key(listing_a, listing_b),
        state,
        [SAME_PROPERTY],
        claude_decides,
        fallback_model=settings.CLAUDE_FAST_MODEL,
    )
    judgment = result[QUESTION_NAME]

    if judgment.decided_by == "jev":
        p_same = judgment.jev.probability
        return {
            "decision": Decision.SAME if judgment.value else Decision.DIFFERENT,
            "confidence": p_same if judgment.value else 1 - p_same,
            "reasoning": f"Jev: P(same property) = {p_same:.2f}",
            "decided_by": "jev",
        }
    if judgment.value is True:
        decision = Decision.SAME
    elif judgment.value is False and not claude.get("is_same"):
        decision = Decision.DIFFERENT
    else:  # Claude leaned "same" without enough confidence, or nobody decided
        decision = Decision.UNSURE
    return {
        "decision": decision,
        "confidence": claude.get("confidence", 0.0),
        "reasoning": claude.get("reasoning", ""),
        "decided_by": "fallback",
    }


def ai_available() -> bool:
    """Whether grey-band pairs can be sent to the AI judge (Claude is its fallback)."""
    return bool(str(settings.ANTHROPIC_API_KEY or "").strip())


def _legacy_verdict(a: Listing, b: Listing) -> bool | None:
    """The answer the old JudgmentLog pair cache holds for this exact content, if any: a pair
    already paid for is not paid for again. Its rows are read, never changed."""
    row = (
        JudgmentLog.objects.filter(
            kind=JUDGMENT_KIND,
            question=QUESTION_NAME,
            subject_id=pair_key(a, b),
            decided_by__in=[JudgmentLog.DecidedBy.JEV, JudgmentLog.DecidedBy.FALLBACK],
        )
        .order_by("-created_at")
        .first()
    )
    if row is None:
        return None
    answer = row.jev_answer if row.decided_by == JudgmentLog.DecidedBy.JEV else row.fallback_answer
    return answer if isinstance(answer, bool) else None


# --- Snapshot: listings, facts and photo hashes for one run ---


def thresholds() -> fuzzy.Thresholds:
    return fuzzy.Thresholds(
        auto_same=settings.DEDUP_AUTO_SAME,
        auto_different=settings.DEDUP_AUTO_DIFFERENT,
        veto_area_diff=settings.DEDUP_VETO_AREA_DIFF,
        veto_distance_m=settings.DEDUP_VETO_DISTANCE_M,
        photo_max_hamming=settings.DEDUP_PHOTO_MAX_HAMMING,
    )


def _bands(photo_hash: int, max_hamming: int) -> list[tuple[int, int]]:
    """Split 64 bits into max_hamming + 1 bands. Two hashes at most max_hamming bits apart
    agree on at least one whole band (pigeonhole), so bucketing by band finds every
    near-identical pair without comparing all pairs."""
    count = max_hamming + 1
    width = math.ceil(64 / count)
    mask = (1 << width) - 1
    return [(i, (photo_hash >> (i * width)) & mask) for i in range(count)]


@dataclass
class PhotoIndex:
    """Photo hashes of the run's listings: raw (for the content key) and usable (for scoring,
    without placeholders and agency logos), plus listing pairs that share a photo."""

    raw: dict[int, list[str]] = field(default_factory=dict)
    usable: dict[int, list[int]] = field(default_factory=dict)
    pairs: set[tuple[int, int]] = field(default_factory=set)
    common: int = 0


def build_photo_index(listing_ids: Iterable[int], max_hamming: int, common_max: int) -> PhotoIndex:
    index = PhotoIndex()
    entries: list[tuple[int, int]] = []  # (listing id, hash)
    rows = (
        ListingPhotoHash.objects.filter(listing_id__in=list(listing_ids), error="")
        .exclude(dhash="")
        .values_list("listing_id", "dhash")
    )
    for listing_id, hex_hash in rows:
        index.raw.setdefault(listing_id, []).append(hex_hash)
        value = fuzzy.hash_from_hex(hex_hash)
        if value is not None and fuzzy.informative(value):
            entries.append((listing_id, value))

    buckets: dict[tuple[int, int], list[int]] = defaultdict(list)
    for i, (_, value) in enumerate(entries):
        for band in _bands(value, max_hamming):
            buckets[band].append(i)
    near: dict[int, set[int]] = defaultdict(set)  # entry -> near-identical entries
    for members in buckets.values():
        for x in range(len(members)):
            for y in range(x + 1, len(members)):
                i, j = members[x], members[y]
                if j in near[i]:
                    continue
                if fuzzy.hamming(entries[i][1], entries[j][1]) <= max_hamming:
                    near[i].add(j)
                    near[j].add(i)

    common = set()
    for i, (listing_id, _) in enumerate(entries):
        listings = {listing_id} | {entries[j][0] for j in near[i]}
        if len(listings) > common_max:
            common.add(i)
    index.common = len(common)

    for i, (listing_id, value) in enumerate(entries):
        if i in common:
            continue
        index.usable.setdefault(listing_id, []).append(value)
        for j in near[i]:
            other = entries[j][0]
            if j not in common and other != listing_id:
                index.pairs.add((min(listing_id, other), max(listing_id, other)))
    return index


def _number(value: Any) -> float | None:
    return float(value) if isinstance(value, Decimal | int | float) and value > 0 else None


def _eligible(a: Listing, b: Listing) -> bool:
    """Two ads of one portal are eligible too: they are decided by the stricter rule."""
    return a.pk != b.pk and a.property_type == b.property_type and a.listing_type == b.listing_type


def _town(listing: Listing) -> str:
    """The folded city, or the settlement of the address key when a source gives no city."""
    city = fold(listing.city)
    if city:
        return city
    parts = (listing.address_key or "").split("|")
    return parts[0].strip() if len(parts) == 3 else ""


def _size(listing: Listing) -> float | None:
    if listing.property_type == Listing.PropertyType.PLOT:
        return _number(listing.plot_area_ares)
    return _number(listing.area_sqm)


def _close(x: float, y: float, tolerance: float) -> bool:
    return abs(x - y) <= tolerance * max(x, y)


def _candidate_pairs(
    listings: list[Listing], photos: PhotoIndex, radius_m: float, tolerance: float
) -> dict[tuple[int, int], set[str]]:
    """Every candidate pair (lower pk first) with the rules that proposed it."""
    by_pk = {listing.pk: listing for listing in listings}
    pairs: dict[tuple[int, int], set[str]] = defaultdict(set)

    def add(x: Listing, y: Listing, reason: str) -> None:
        if _eligible(x, y):
            pairs[(min(x.pk, y.pk), max(x.pk, y.pk))].add(reason)

    def add_group(group: list[Listing], reason: str) -> None:
        for i in range(len(group)):
            for j in range(i + 1, len(group)):
                add(group[i], group[j], reason)

    # Equal address key with a street part.
    by_key: dict[tuple[str, str, str], list[Listing]] = defaultdict(list)
    for listing in listings:
        parts = (listing.address_key or "").split("|")
        if len(parts) == 3 and parts[1].strip():
            by_key[(listing.property_type, listing.listing_type, listing.address_key)].append(
                listing
            )
    for group in by_key.values():
        add_group(group, "address_key")

    # Both precise and close: one spatial query per precise listing.
    for listing in listings:
        if listing.location_precision not in PRECISE:
            continue
        near = Listing.objects.filter(
            is_active=True,
            pk__gt=listing.pk,
            location_precision__in=PRECISE,
            property_type=listing.property_type,
            listing_type=listing.listing_type,
            location__dwithin=(listing.location, D(m=radius_m)),
        ).values_list("pk", flat=True)
        for pk in near:
            if pk in by_pk:
                add(listing, by_pk[pk], "distance")

    # Same town, price and size within the tolerance: a sweep over each town sorted by price.
    by_city: dict[tuple[str, str, str], list[tuple[float, float, Listing]]] = defaultdict(list)
    for listing in listings:
        city, price, size = _town(listing), _number(listing.price), _size(listing)
        if city and price and size:
            by_city[(listing.property_type, listing.listing_type, city)].append(
                (price, size, listing)
            )
    for group in by_city.values():
        group.sort(key=lambda row: row[0])
        for i, (price, size, listing) in enumerate(group):
            for other_price, other_size, other in group[i + 1 :]:
                if not _close(price, other_price, tolerance):
                    break
                if _close(size, other_size, tolerance):
                    add(listing, other, "city_price_area")

    # A shared or near-identical photo.
    for a_pk, b_pk in photos.pairs:
        if a_pk in by_pk and b_pk in by_pk:
            add(by_pk[a_pk], by_pk[b_pk], "photo")
    return pairs


def _cluster_of() -> dict[int, int]:
    """Listing id -> id of the (oldest) cluster it belongs to."""
    membership: dict[int, int] = {}
    rows = ListingCluster.listings.through.objects.order_by(
        "listingcluster__created_at", "listingcluster_id"
    ).values_list("listing_id", "listingcluster_id")
    for listing_id, cluster_id in rows:
        membership.setdefault(listing_id, cluster_id)
    return membership


def content_key(a: Listing, b: Listing, photo_hex: dict[int, list[str]]) -> str:
    """Order-independent digest of what the scorer reads about both listings."""

    def part(listing: Listing) -> str:
        point = listing.location
        pin = f"{point.y:.5f},{point.x:.5f}" if point is not None else ""
        photos = ",".join(sorted(photo_hex.get(listing.pk, [])))
        return "|".join(
            [
                listing.content_hash,
                listing.address_key or "",
                listing.cadastral_number or "",
                listing.location_precision or "",
                pin,
                photos,
            ]
        )

    first, second = sorted([part(a), part(b)])
    return hashlib.sha256(f"{first}\n{second}".encode()).hexdigest()


def facts(listing: Listing, photos: PhotoIndex | None = None) -> fuzzy.ListingFacts:
    hashes = photos.usable.get(listing.pk, []) if photos else []
    return fuzzy.ListingFacts.from_listing(listing, hashes)


def find_candidates(radius_m: float | None = None) -> list[tuple[Listing, Listing]]:
    """Candidate pairs (lower pk first) that are not already in one cluster."""
    listings = list(Listing.objects.filter(is_active=True).order_by("pk"))
    photos = build_photo_index(
        [x.pk for x in listings], settings.DEDUP_PHOTO_MAX_HAMMING, settings.DEDUP_PHOTO_COMMON_MAX
    )
    pairs = _candidate_pairs(
        listings,
        photos,
        radius_m if radius_m is not None else settings.DEDUP_CANDIDATE_RADIUS_M,
        settings.DEDUP_CANDIDATE_TOLERANCE,
    )
    cluster_of = _cluster_of()
    by_pk = {x.pk: x for x in listings}
    return [
        (by_pk[a], by_pk[b])
        for a, b in sorted(pairs)
        if cluster_of.get(a) is None or cluster_of.get(a) != cluster_of.get(b)
    ]


# --- Clusters ---


@dataclass(frozen=True)
class Match:
    """Why two listings were put together, for the cluster's method, confidence and signals."""

    method: str
    confidence: float
    reasoning: str
    signals: dict[str, Any]


@dataclass(frozen=True)
class Conflict:
    """Two listings a merge would put together although they must stay apart."""

    listing_a: int
    listing_b: int
    reason: str  # "manual" (the owner separated them) or a fuzzy veto code

    def message_lt(self) -> str:
        if self.reason == "manual":
            why = "pažymėti kaip skirtingi objektai"
        else:
            why = "aiškiai skirtingi objektai"
        return f"Skelbimai {self.listing_a} ir {self.listing_b} {why}, todėl grupės nejungiamos."


def _clusters_with(*listings: Listing) -> list[ListingCluster]:
    q = Q()
    for listing in listings:
        q |= Q(listings=listing)
    return list(ListingCluster.objects.filter(q).distinct().order_by("created_at", "pk"))


def _members(clusters: Iterable[ListingCluster]) -> set[int]:
    ids = [c.pk for c in clusters]
    if not ids:
        return set()
    return set(
        ListingCluster.listings.through.objects.filter(listingcluster_id__in=ids).values_list(
            "listing_id", flat=True
        )
    )


def _find_conflict(
    side_a: set[int], side_b: set[int], check_vetoes: bool, skip: tuple[int, int]
) -> Conflict | None:
    """A pair across the two sides that must not end up in one cluster: one the owner
    separated, and for automatic merges also one the scorer vetoes, or two active ads of one
    portal that were not themselves judged the same (two of its ads joined only through an ad
    elsewhere are two houses of a project matched to that ad)."""
    everyone = side_a | side_b
    rows = DedupPair.objects.filter(
        Q(decided_by=DecidedBy.MANUAL, decision=Decision.DIFFERENT) | Q(decision=Decision.SAME),
        listing_a_id__in=everyone,
        listing_b_id__in=everyone,
    ).values_list("listing_a_id", "listing_b_id", "decision")
    judged_same: set[tuple[int, int]] = set()
    for x, y, decision in rows:
        if decision == Decision.SAME:
            judged_same.add((x, y))
        elif (x in side_a and y in side_b) or (x in side_b and y in side_a):
            return Conflict(x, y, "manual")
    if not check_vetoes:
        return None
    listings = {x.pk: x for x in Listing.objects.filter(pk__in=everyone)}
    t = thresholds()
    for x in sorted(side_a):
        for y in sorted(side_b):
            if {x, y} == set(skip) or x not in listings or y not in listings:
                continue
            first, second = listings[x], listings[y]
            low, high = min(x, y), max(x, y)
            if (
                first.source == second.source
                and first.is_active
                and second.is_active
                and (low, high) not in judged_same
            ):
                return Conflict(low, high, "same_source")
            score = fuzzy.score_pair(facts(first), facts(second), t)
            if score.vetoes:
                return Conflict(min(x, y), max(x, y), score.vetoes[0].code)
    return None


def file_same(
    a: Listing, b: Listing, match: Match, *, check_vetoes: bool = True
) -> tuple[str, ListingCluster | None, Conflict | None]:
    """Put a "same" pair into one cluster, merging clusters transitively.

    Returns (outcome, cluster, conflict). Outcome: "created", "joined", "merged", "already"
    (both already in one cluster) or "blocked" (the merge would join a pair that must stay
    apart; nothing changes)."""
    clusters = _clusters_with(a, b)
    members = {c.pk: _members([c]) for c in clusters}
    side_a = {a.pk}.union(*(m for m in members.values() if a.pk in m))
    side_b = {b.pk}.union(*(m for m in members.values() if b.pk in m))
    if a.pk in side_b:
        cluster = next(c for c in clusters if {a.pk, b.pk} <= members[c.pk])
        if match.method == ListingCluster.Method.MANUAL or match.confidence > cluster.confidence:
            _take_match(cluster, match)
            cluster.save()
        return "already", cluster, None

    conflict = _find_conflict(side_a - side_b, side_b - side_a, check_vetoes, (a.pk, b.pk))
    if conflict is not None:
        logger.info("Dedup: not merging %s and %s: %s", a.pk, b.pk, conflict)
        return "blocked", None, conflict

    with transaction.atomic():
        if not clusters:
            cluster = ListingCluster.objects.create(
                confidence=match.confidence,
                reasoning=match.reasoning,
                method=match.method,
                signals=match.signals,
            )
            cluster.listings.add(a, b)
            reconcile_property_marks([a, b])
            return "created", cluster, None

        keep, *others = clusters
        for other in others:
            moved = list(other.listings.all())
            keep.listings.add(*moved)
            if other.confidence > keep.confidence:
                _take_match(keep, _match_of(other))
            other.listings.clear()  # empty now: only an empty cluster is ever deleted
            other.delete()
        keep.listings.add(a, b)
        if match.method == ListingCluster.Method.MANUAL or match.confidence > keep.confidence:
            _take_match(keep, match)
        keep.save()
        reconcile_property_marks(keep.listings.all())
    return ("merged" if others else "joined"), keep, None


def _match_of(cluster: ListingCluster) -> Match:
    return Match(cluster.method, cluster.confidence, cluster.reasoning, cluster.signals)


def _take_match(cluster: ListingCluster, match: Match) -> None:
    """The cluster's method, confidence and signals describe its strongest match."""
    cluster.method = match.method
    cluster.confidence = max(cluster.confidence, match.confidence)
    cluster.reasoning = match.reasoning
    cluster.signals = match.signals


def _completeness(listing: Listing) -> int:
    fields = (
        listing.price,
        listing.area_sqm,
        listing.plot_area_ares,
        listing.rooms,
        listing.year_built,
        listing.description,
        listing.address_raw,
        listing.heating_type,
        listing.building_type,
        listing.energy_class,
    )
    filled = sum(1 for value in fields if value)
    return filled + (1 if listing.location_precision == Listing.LocationPrecision.EXACT else 0)


def canonical_rank(listing: Listing) -> tuple:
    """Higher is better: active, more photos, more complete, earlier source, older row."""
    priority = list(settings.DEDUP_SOURCE_PRIORITY)
    source_rank = -priority.index(listing.source) if listing.source in priority else -len(priority)
    photos = len(listing.photo_urls) if isinstance(listing.photo_urls, list) else 0
    return (listing.is_active, photos, _completeness(listing), source_rank, -listing.pk)


def repick_canonical(cluster: ListingCluster) -> Listing | None:
    """Set the cluster's canonical ad to its best member (an active one when there is one)."""
    members = list(cluster.listings.all())
    best = max(members, key=canonical_rank) if members else None
    best_id = best.pk if best else None
    if cluster.canonical_id != best_id:
        cluster.canonical = best
        cluster.save(update_fields=["canonical", "updated_at"])
    return best


# --- Manual verdicts ---


class ManualConflict(Exception):
    """A manual "same" would put a manually separated pair into one cluster."""

    def __init__(self, conflict: Conflict) -> None:
        super().__init__(conflict.message_lt())
        self.conflict = conflict


def _ordered(a: Listing, b: Listing) -> tuple[Listing, Listing]:
    return (a, b) if a.pk < b.pk else (b, a)


def _signals(row: DedupPair | None) -> dict[str, Any]:
    return row.signals if row is not None and isinstance(row.signals, dict) else {}


def _ids(value: Any) -> list[int]:
    """Listing or cluster ids from stored JSON; anything that is not an int is left out."""
    if not isinstance(value, list):
        return []
    return [x for x in value if isinstance(x, int) and not isinstance(x, bool)]


def pair_history(row: DedupPair | None) -> list[dict[str, Any]]:
    """The pair's earlier states, oldest first. Each manual verdict appends the state it
    replaced: decision, who decided, score, when, and the signals it carried."""
    history = _signals(row).get("history")
    return (
        [entry for entry in history if isinstance(entry, dict)] if isinstance(history, list) else []
    )


def _record_manual(
    a: Listing, b: Listing, decision: str, extra: dict[str, Any] | None = None
) -> tuple[DedupPair, DedupPair | None]:
    """Write the owner's verdict on a pair. The state it replaces goes to the end of the
    pair's history, so an earlier decision stays readable. Returns (row, the row as it was)."""
    low, high = _ordered(a, b)
    previous = DedupPair.objects.filter(listing_a=low, listing_b=high).first()
    history = pair_history(previous)
    if previous is not None:
        old = {k: v for k, v in _signals(previous).items() if k != "history"}
        history.append(
            {
                "decision": previous.decision,
                "decided_by": previous.decided_by,
                "score": previous.score,
                "at": previous.updated_at.isoformat(),
                "signals": old,
            }
        )
    photos = build_photo_index([low.pk, high.pk], settings.DEDUP_PHOTO_MAX_HAMMING, 10**9)
    row, _ = DedupPair.objects.update_or_create(
        listing_a=low,
        listing_b=high,
        defaults={
            "content_key": content_key(low, high, photos.raw),
            "score": None,
            "signals": {"history": history, **(extra or {})},
            "decision": decision,
            "decided_by": DecidedBy.MANUAL,
        },
    )
    return row, previous


def _add_signals(row: DedupPair, **values: Any) -> None:
    row.signals = {**_signals(row), **values}
    row.save(update_fields=["signals", "updated_at"])


@dataclass
class VerdictResult:
    """What an owner verdict did: the pair row, the cluster the caller shows (see decide)
    and every cluster the verdict changed that still has members."""

    pair: DedupPair
    cluster: ListingCluster | None
    clusters: list[ListingCluster] = field(default_factory=list)


def decide(listing: Listing, other: Listing, decision: str) -> VerdictResult:
    """The owner's verdict on two ads, in one transaction. Nothing is deleted.

    "same" merges their clusters (ManualConflict when that would join a manually separated
    pair; an ad taken out of a group can be put back, see _lift_removals). "different" takes
    `other` out of the cluster they share. "unsure" is the undo: the pair goes back to the
    owner's queue and the clusters are put back as the last manual verdict found them, where
    that is still knowable (see _undo)."""
    if listing.pk == other.pk:
        raise ValueError("A listing cannot be compared with itself")
    with transaction.atomic():
        if decision == Decision.SAME:
            return _decide_same(listing, other)
        if decision == Decision.DIFFERENT:
            return _decide_different(listing, other)
        if decision == Decision.UNSURE:
            return _undo(listing, other)
    raise ValueError(f"Unknown decision {decision!r}")


def _cluster_state(cluster: ListingCluster) -> dict[str, Any]:
    return {
        "listings": sorted(_members([cluster])),
        "match": {
            "method": cluster.method,
            "confidence": cluster.confidence,
            "reasoning": cluster.reasoning,
            "signals": cluster.signals if isinstance(cluster.signals, dict) else {},
        },
    }


def _lift_removals(x: Listing, y: Listing) -> list[list[int]]:
    """Put an ad back into a group it was taken out of. Taking ad R out of group C records
    R as different from every member, so a later "same" between R and a member would be
    refused. When the owner says "same" between R itself and an ad of C, those blocks are
    lifted: they become manual "same" (R is the group's property again) with `lifted_by`.
    A block the owner made by comparing two ads directly, or one from another group, stays,
    and the "same" is refused as before. Returns the lifted pairs."""
    low, high = _ordered(x, y)
    clusters_of = {x.pk: _clusters_with(x), y.pk: _clusters_with(y)}
    side = {pk: {pk} | _members(clusters) for pk, clusters in clusters_of.items()}
    everyone = side[x.pk] | side[y.pk]
    rows = (
        DedupPair.objects.filter(
            decided_by=DecidedBy.MANUAL,
            decision=Decision.DIFFERENT,
            listing_a_id__in=everyone,
            listing_b_id__in=everyone,
        )
        .exclude(listing_a=low, listing_b=high)
        .select_related("listing_a", "listing_b")
    )
    lifted = []
    for row in rows:
        signals = _signals(row)
        removed = signals.get("removed")
        if removed not in (x.pk, y.pk):
            continue
        counterpart = y.pk if removed == x.pk else x.pk
        origin = set(_ids(signals.get("removed_from")))
        partner = row.listing_b_id if row.listing_a_id == removed else row.listing_a_id
        group_ids = {c.pk for c in clusters_of[counterpart]}
        if partner in side[counterpart] and origin & group_ids:
            _record_manual(
                row.listing_a, row.listing_b, Decision.SAME, {"lifted_by": [low.pk, high.pk]}
            )
            lifted.append([row.listing_a_id, row.listing_b_id])
    return lifted


def _decide_same(x: Listing, y: Listing) -> VerdictResult:
    lifted = _lift_removals(x, y)
    before = {c.pk: _cluster_state(c) for c in _clusters_with(x, y)}
    row, _ = _record_manual(x, y, Decision.SAME)
    outcome, cluster, conflict = file_same(x, y, _manual_match(), check_vetoes=False)
    if conflict is not None:
        raise ManualConflict(conflict)  # the transaction rolls back, lifted blocks too
    merge: dict[str, Any] = {"outcome": outcome}
    if cluster is not None:
        repick_canonical(cluster)
        kept = before.get(cluster.pk)
        gone = set(before) - set(
            ListingCluster.objects.filter(pk__in=before).values_list("pk", flat=True)
        )
        groups = [before[pk] for pk in sorted(gone)]
        in_groups = {pk for group in groups for pk in group["listings"]}
        kept_ids = set(kept["listings"]) if kept else set()
        merge.update(
            cluster_id=cluster.pk,
            before=sorted(kept_ids),
            match=kept["match"] if kept else None,
            groups=groups,
            added=sorted(_members([cluster]) - kept_ids - in_groups),
            lifted=lifted,
        )
    _add_signals(row, merge=merge)
    return VerdictResult(row, cluster, [cluster] if cluster is not None else [])


def _decide_different(listing: Listing, other: Listing) -> VerdictResult:
    row, _ = _record_manual(listing, other, Decision.DIFFERENT)
    shared = [c for c in _clusters_with(listing) if c.listings.filter(pk=other.pk).exists()]
    for cluster in shared:
        cluster.listings.remove(other)
        repick_canonical(cluster)
    if shared:
        _add_signals(row, removed_from=[c.pk for c in shared], removed=other.pk)
    return VerdictResult(row, shared[0] if shared else None, shared)


def _undo(x: Listing, y: Listing) -> VerdictResult:
    """The pair back to "unsure", decided by the owner: no run rescores it or sends it to the
    judge, and it blocks nothing. If it held a manual verdict, the clusters are put back:
    undoing "same" takes out what that merge brought in (a merged-away group becomes a group
    again, the cluster gets its earlier match back, blocks it lifted are restored); undoing
    "different" puts the ad back into the group it was taken from, unless the owner marked
    it different from another member too. signals["undo"]["regrouped"] says what happened:
    "restored", "nothing" (no manual verdict to undo), "already_split", "cluster_gone",
    "blocked" or "elsewhere" (the ad is in another group now)."""
    row, previous = _record_manual(x, y, Decision.UNSURE)
    low, high = _ordered(x, y)
    regrouped, touched = "nothing", []
    old = _signals(previous)
    if previous is not None and previous.decided_by == DecidedBy.MANUAL:
        if previous.decision == Decision.SAME and isinstance(old.get("merge"), dict):
            regrouped, touched = _unmerge(old["merge"], low.pk, high.pk)
        elif previous.decision == Decision.DIFFERENT and old.get("removed_from"):
            regrouped, touched = _rejoin(old, low, high)
    _add_signals(
        row, undo={"from": previous.decision if previous else None, "regrouped": regrouped}
    )
    live = [c for c in touched if c.listings.exists()]
    cluster = live[0] if live else next(iter(_clusters_with(x)), None)
    return VerdictResult(row, cluster, live)


def _restore_match(cluster: ListingCluster, match: Any) -> None:
    if not isinstance(match, dict):
        return
    method = match.get("method")
    cluster.method = method if method in ListingCluster.Method.values else cluster.method
    confidence = match.get("confidence")
    if isinstance(confidence, int | float):
        cluster.confidence = float(confidence)
    cluster.reasoning = str(match.get("reasoning", cluster.reasoning))
    signals = match.get("signals")
    cluster.signals = signals if isinstance(signals, dict) else {}


def _unmerge(merge: dict[str, Any], a_pk: int, b_pk: int) -> tuple[str, list[ListingCluster]]:
    keep = ListingCluster.objects.filter(pk=merge.get("cluster_id")).first()
    if keep is None:
        return "cluster_gone", []
    current = _members([keep])
    if not {a_pk, b_pk} <= current:
        return "already_split", [keep]
    before = set(_ids(merge.get("before")))
    touched = [keep]
    for group in merge.get("groups") or []:
        if not isinstance(group, dict):
            continue
        ids = [pk for pk in _ids(group.get("listings")) if pk in current and pk not in before]
        if len(ids) >= 2:
            again = ListingCluster(
                confidence=0.0, reasoning="", method=ListingCluster.Method.MANUAL
            )
            _restore_match(again, group.get("match"))
            again.save()
            again.listings.add(*ids)
            touched.append(again)
        if ids:
            keep.listings.remove(*ids)
            current -= set(ids)
    loose = [pk for pk in _ids(merge.get("added")) if pk in current and pk not in before]
    if loose:
        keep.listings.remove(*loose)
    if before and keep.method == ListingCluster.Method.MANUAL:
        _restore_match(keep, merge.get("match"))
        keep.save()
    for pair in merge.get("lifted") or []:
        _block_again(pair)
    for cluster in touched:
        repick_canonical(cluster)
    return "restored", touched


def _block_again(pair: Any) -> None:
    """Undo of a lifted removal block: the pair is "different" again, as the removal left it."""
    ids = _ids(pair)
    if len(ids) != 2:
        return
    row = DedupPair.objects.filter(listing_a_id=min(ids), listing_b_id=max(ids)).first()
    if row is None or row.decided_by != DecidedBy.MANUAL or row.decision != Decision.SAME:
        return  # the owner decided it again since
    history = pair_history(row)
    removal = history[-1].get("signals", {}) if history else {}
    extra = {k: removal[k] for k in ("removed_from", "removed") if k in removal}
    _record_manual(row.listing_a, row.listing_b, Decision.DIFFERENT, extra)


def _rejoin(old: dict[str, Any], low: Listing, high: Listing) -> tuple[str, list[ListingCluster]]:
    removed = old.get("removed")
    if removed not in (low.pk, high.pk):
        return "nothing", []
    ad, counterpart = (low, high) if removed == low.pk else (high, low)
    if _clusters_with(ad):
        return "elsewhere", []
    for cluster in ListingCluster.objects.filter(pk__in=_ids(old.get("removed_from"))):
        members = _members([cluster])
        if counterpart.pk not in members:
            continue
        if _find_conflict({ad.pk}, members, False, (low.pk, high.pk)) is not None:
            return "blocked", [cluster]
        cluster.listings.add(ad)
        reconcile_property_marks(cluster.listings.all())
        repick_canonical(cluster)
        return "restored", [cluster]
    return "cluster_gone", []


def remove_from_cluster(cluster: ListingCluster, listing: Listing) -> ListingCluster:
    """Take `listing` out of `cluster`: it is recorded as a different property from every
    other member, so no later run puts it back. The cluster itself stays. Each of those rows
    remembers the removal, so a "same" between `listing` and a member puts it back."""
    members = list(cluster.listings.all())
    if listing not in members:
        raise ValueError(f"Listing {listing.pk} is not in cluster {cluster.pk}")
    removal = {"removed_from": [cluster.pk], "removed": listing.pk}
    with transaction.atomic():
        for member in members:
            if member.pk != listing.pk:
                _record_manual(listing, member, Decision.DIFFERENT, removal)
        cluster.listings.remove(listing)
        repick_canonical(cluster)
    return cluster


# --- The run ---


@dataclass
class DedupReport:
    candidates: int = 0
    already_clustered: int = 0
    manual: int = 0
    cached: int = 0
    same: int = 0
    different: int = 0
    unsure: int = 0
    ai_judged: int = 0
    ai_failed: int = 0
    # Grey-band pairs not asked because their question failed DEDUP_AI_MAX_FAILURES times.
    ai_gave_up: int = 0
    waiting_for_ai: int = 0
    clusters_created: int = 0
    clusters_joined: int = 0
    clusters_merged: int = 0
    blocked: int = 0
    ambiguous: int = 0
    common_photos: int = 0
    # Two ads of one portal: candidates scored this run, merged, sent to the owner, and new
    # owner-queue pairs left for the next run by DEDUP_MAX_SAME_SOURCE_UNSURE_PER_RUN.
    same_source_scored: int = 0
    same_source_same: int = 0
    same_source_unsure: int = 0
    same_source_deferred: int = 0
    ai_available: bool = False
    created_cluster_ids: list[int] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {name: getattr(self, name) for name in self.__dataclass_fields__}

    def filed(self, outcome: str, cluster: ListingCluster | None) -> None:
        if outcome == "created" and cluster is not None:
            self.clusters_created += 1
            self.created_cluster_ids.append(cluster.pk)
        elif outcome == "joined":
            self.clusters_joined += 1
        elif outcome == "merged":
            self.clusters_merged += 1
        elif outcome == "blocked":
            self.blocked += 1


def _save_pair(
    a: Listing,
    b: Listing,
    key: str,
    decision: str,
    decided_by: str = DecidedBy.FUZZY,
    *,
    score: float | None,
    signals: dict[str, Any],
) -> DedupPair:
    row, _ = DedupPair.objects.update_or_create(
        listing_a=a,
        listing_b=b,
        defaults={
            "content_key": key,
            "decision": decision,
            "decided_by": decided_by,
            "score": score,
            "signals": signals,
        },
    )
    return row


def _ambiguous(same_pairs: list[tuple[Listing, Listing]]) -> set[tuple[int, int]]:
    """The "same" pairs where one ad matches two or more ads of one other portal. A portal lists
    a property once, so this is a project of identical houses (same design, price and
    renders), not a duplicate: those pairs go to the grey band instead."""
    partners: dict[tuple[int, str], list[tuple[int, int]]] = defaultdict(list)
    for a, b in same_pairs:
        partners[(a.pk, b.source)].append((a.pk, b.pk))
        partners[(b.pk, a.source)].append((a.pk, b.pk))
    return {pair for group in partners.values() if len(group) > 1 for pair in group}


def _manual_match() -> Match:
    return Match(
        ListingCluster.Method.MANUAL,
        1.0,
        "Savininkas pažymėjo kaip tą patį objektą",
        {"manual": True},
    )


def _cached_match(row: DedupPair) -> Match:
    """The match behind a cached "same" verdict, to file it again."""
    signals = row.signals if isinstance(row.signals, dict) else {}
    if row.decided_by == DecidedBy.AI:
        ai = signals.get("ai") if isinstance(signals.get("ai"), dict) else {}
        method, confidence = ListingCluster.Method.AI, float(ai.get("confidence", 0.0))
    else:
        method, confidence = ListingCluster.Method.FUZZY, float(row.score or 0.0)
    return Match(method, confidence, str(signals.get("reasoning", "")), signals)


def _same_source_signal(row: DedupPair) -> bool:
    return isinstance(row.signals, dict) and isinstance(row.signals.get("same_source"), dict)


def _is_final(row: DedupPair) -> bool:
    """A cached verdict to reuse. A cross-portal fuzzy "unsure" is a pair waiting for the
    judge; a one-portal one waits for the owner and is final while its content holds, and so
    is a cross-portal one the judge gave up on (DEDUP_AI_MAX_FAILURES)."""
    if row.decided_by == DecidedBy.AI:
        return True
    if row.decided_by != DecidedBy.FUZZY:
        return False
    if row.decision != Decision.UNSURE or _same_source_signal(row):
        return True
    return _signals(row).get("ai_gave_up") is True


def _ai_failures(row: DedupPair | None, key: str) -> int:
    """How many runs in a row the judge failed on this pair's current content. New content is
    a new question, so the count starts again from 0."""
    if row is None or row.content_key != key or row.decided_by != DecidedBy.FUZZY:
        return 0
    value = _signals(row).get("ai_failures", 0)
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


def _give_up_on_ai(signals: dict[str, Any], failures: int) -> None:
    """Stop asking the judge about this content: the pair stays "unsure" for the owner."""
    signals["ai_gave_up"] = True
    signals["reasoning"] = (
        f"AI nepavyko įvertinti šios poros {failures} kartus iš eilės, todėl ji palikta "
        "spręsti savininkui."
    )


def _photo_partners(photos: PhotoIndex) -> dict[int, set[int]]:
    """Listing id -> the other listings showing one of its (usable) photos."""
    partners: dict[int, set[int]] = defaultdict(set)
    for x, y in photos.pairs:
        partners[x].add(y)
        partners[y].add(x)
    return partners


def _scoring_order(item: tuple[Listing, Listing, str, list[str], fuzzy.PairScore]) -> tuple:
    """Cross-portal pairs first, in pk order (they use the judge's cap); then one-portal
    pairs, most alike first (they fill the owner's queue up to its cap)."""
    a, b, _, _, score = item
    if a.source != b.source:
        return (0, 0.0, a.pk, b.pk)
    return (1, -score.score, a.pk, b.pk)


def run_dedup(radius_m: float | None = None, *, rescore: bool = False) -> DedupReport:
    """Find candidates, decide each pair (cache, fuzzy, then the judge for the grey band),
    cluster the "same" ones and repick every cluster's canonical ad.

    `rescore=True` ignores cached fuzzy verdicts (after changing thresholds); cached AI and
    manual verdicts are always kept."""
    report = DedupReport(ai_available=ai_available())
    t = thresholds()
    listings = list(Listing.objects.filter(is_active=True).order_by("pk"))
    by_pk = {x.pk: x for x in listings}
    photos = build_photo_index(
        by_pk, settings.DEDUP_PHOTO_MAX_HAMMING, settings.DEDUP_PHOTO_COMMON_MAX
    )
    report.common_photos = photos.common
    pairs = _candidate_pairs(
        listings,
        photos,
        radius_m if radius_m is not None else settings.DEDUP_CANDIDATE_RADIUS_M,
        settings.DEDUP_CANDIDATE_TOLERANCE,
    )
    report.candidates = len(pairs)
    existing = {
        (row.listing_a_id, row.listing_b_id): row
        for row in DedupPair.objects.filter(listing_a_id__in=by_pk, listing_b_id__in=by_pk)
    }
    cap = settings.DEDUP_MAX_PAIRS_PER_RUN
    max_failures = max(settings.DEDUP_AI_MAX_FAILURES, 1)
    min_confidence = settings.DEDUP_AI_MIN_CONFIDENCE
    client = None
    failures = llm.BatchResult()

    cluster_of = _cluster_of()

    def file(a: Listing, b: Listing, match: Match, check_vetoes: bool = True) -> None:
        nonlocal cluster_of
        outcome, cluster, _ = file_same(a, b, match, check_vetoes=check_vetoes)
        report.filed(outcome, cluster)
        if outcome in ("created", "joined", "merged"):
            cluster_of = _cluster_of()

    # Pass 1: settle what needs no scoring, score the rest.
    scored: list[tuple[Listing, Listing, str, list[str], fuzzy.PairScore]] = []
    for (a_pk, b_pk), reasons in sorted(pairs.items()):
        a, b = by_pk[a_pk], by_pk[b_pk]
        if cluster_of.get(a_pk) is not None and cluster_of.get(a_pk) == cluster_of.get(b_pk):
            report.already_clustered += 1
            continue
        row = existing.get((a_pk, b_pk))
        if row is not None and row.decided_by == DecidedBy.MANUAL:
            report.manual += 1
            if row.decision == Decision.SAME:
                file(a, b, _manual_match(), check_vetoes=False)
            continue

        key = content_key(a, b, photos.raw)
        if row is not None and row.content_key == key and _is_final(row) and not rescore:
            report.cached += 1
            if row.decision == Decision.SAME:
                file(a, b, _cached_match(row))
            continue
        score = fuzzy.score_pair(facts(a, photos), facts(b, photos), t)
        scored.append((a, b, key, sorted(reasons), score))

    ambiguous = _ambiguous([(a, b) for a, b, _, _, score in scored if score.verdict == "same"])
    report.ambiguous = len(ambiguous)
    partners = _photo_partners(photos)
    owner_cap = settings.DEDUP_MAX_SAME_SOURCE_UNSURE_PER_RUN

    # Pass 2: decide, ask the judge for the grey band, cluster.
    for a, b, key, reasons, score in sorted(scored, key=_scoring_order):
        signals = {**score.as_dict(), "candidate": reasons}
        verdict_kind = score.verdict
        if verdict_kind == "same" and (a.pk, b.pk) in ambiguous:
            verdict_kind = "grey"
            signals["ambiguous"] = True  # several ads of one portal match the same ad
        # The row always carries the fuzzy score; an AI confidence goes into signals["ai"].
        save = partial(_save_pair, a, b, key, score=score.score, signals=signals)

        if a.source == b.source:
            # One portal: never the judge. Photos merge; what looks alike waits for the owner.
            report.same_source_scored += 1
            shared = bool((partners[a.pk] | partners[b.pk]) - {a.pk, b.pk})
            portal = fuzzy.same_portal_verdict(
                score,
                facts(a, photos),
                facts(b, photos),
                min_photos=settings.DEDUP_SAME_SOURCE_MIN_PHOTOS,
                review_min=settings.DEDUP_SAME_SOURCE_REVIEW_MIN,
                shared_elsewhere=shared,
            )
            if portal.verdict == "same" and (a.pk, b.pk) in ambiguous:
                portal = fuzzy.PortalVerdict("grey", "ambiguous", portal.score)
            signals["same_source"] = {
                "strong": portal.verdict == "same",
                "reason": portal.reason,
                "label": portal.label,
            }
            if portal.verdict == "same":
                reasoning = signals["reasoning"] = f"{portal.label}. {score.summary_lt()}"
                save(Decision.SAME)
                report.same += 1
                report.same_source_same += 1
                file(a, b, Match(ListingCluster.Method.FUZZY, score.score, reasoning, signals))
            elif portal.verdict == "different":
                save(Decision.DIFFERENT)
                report.different += 1
            elif report.same_source_unsure >= owner_cap:
                report.same_source_deferred += 1  # scored again next run
            else:
                save(Decision.UNSURE)
                report.unsure += 1
                report.same_source_unsure += 1
            continue

        if verdict_kind == "same":
            signals["reasoning"] = score.summary_lt()
            save(Decision.SAME)
            report.same += 1
            reasoning = signals["reasoning"]
            file(a, b, Match(ListingCluster.Method.FUZZY, score.score, reasoning, signals))
            continue
        if verdict_kind == "different":
            save(Decision.DIFFERENT)
            report.different += 1
            continue

        # The grey band: the judge, unless there is no AI, the cap is reached, it failed on
        # this content too often already, or it fails now.
        failed_before = _ai_failures(existing.get((a.pk, b.pk)), key)
        if failed_before:
            signals["ai_failures"] = failed_before  # carried by every save below
        if not report.ai_available:
            save(Decision.UNSURE)
            report.unsure += 1
            continue
        legacy = _legacy_verdict(a, b)
        if legacy is not None:
            verdict = {
                "decision": Decision.SAME if legacy else Decision.DIFFERENT,
                "confidence": score.score,
                "reasoning": "Ankstesnis AI sprendimas",
                "decided_by": "legacy",
            }
        elif failed_before >= max_failures:
            _give_up_on_ai(signals, failed_before)  # only rescore=True gets here
            save(Decision.UNSURE)
            report.ai_gave_up += 1
            continue
        elif report.ai_judged >= cap:
            save(Decision.UNSURE)
            report.waiting_for_ai += 1
            continue
        else:
            report.ai_judged += 1
            try:
                client = client or get_client()
                verdict = _judge_pair(client, a, b, min_confidence)
            except Exception as exc:
                failures.add_failure(exc, context=f"dedup: compare listings {a.pk}/{b.pk}")
                report.ai_failed += 1
                signals["ai_failures"] = failed_before + 1
                if failed_before + 1 >= max_failures:
                    _give_up_on_ai(signals, failed_before + 1)
                    report.ai_gave_up += 1
                save(Decision.UNSURE)  # judged again next run, until it gives up
                continue

        confidence = float(verdict["confidence"])
        signals["ai"] = {"decided_by": verdict["decided_by"], "confidence": round(confidence, 4)}
        signals["reasoning"] = verdict["reasoning"]
        decision = verdict["decision"]
        save(decision, DecidedBy.AI)
        if decision == Decision.SAME:
            report.same += 1
            file(a, b, Match(ListingCluster.Method.AI, confidence, verdict["reasoning"], signals))
        elif decision == Decision.DIFFERENT:
            report.different += 1
        else:
            report.unsure += 1

    for cluster in ListingCluster.objects.all():
        repick_canonical(cluster)

    if failures.failed:
        failures.log_summary("dedup comparisons")
    logger.info("Dedup complete: %s", report.as_dict())
    return report
