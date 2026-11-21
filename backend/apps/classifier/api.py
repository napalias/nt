from __future__ import annotations

from typing import Literal

from django.db.models import Count, Q
from django.shortcuts import get_object_or_404
from kombu.exceptions import OperationalError as KombuOperationalError
from ninja import Router, Schema

from apps.classifier.dedup import ManualConflict, decide, pair_history, remove_from_cluster
from apps.classifier.models import (
    DedupPair,
    LearnedPreference,
    ListingCluster,
    ListingEvaluation,
    UserFeedback,
)
from apps.classifier.services import (
    classify_batch,
    classify_listing,
    cleanup_description,
    process_feedback,
)
from apps.classifier.services import cleanup_batch as _cleanup_batch
from apps.classifier.tasks import cluster_listings
from apps.listings.models import Listing

router = Router(tags=["classifier"])

MAX_LIMIT = 200


# --- Schemas ---


class EvaluationOut(Schema):
    listing_id: int
    listing_title: str
    verdict: str
    match_score: float
    summary: str
    hard_filter_results: dict
    quality_notes: list[str]
    red_flags: list[str]
    classified_at: str
    model_used: str


class FeedbackIn(Schema):
    feedback_type: Literal["like", "dislike"]
    reason: str


class FeedbackOut(Schema):
    id: int
    listing_id: int
    feedback_type: str
    reason: str
    extracted_preferences: list[str]


class FeedbackListOut(Schema):
    id: int
    listing_id: int
    listing_title: str
    feedback_type: str
    reason: str
    created_at: str


class PreferenceOut(Schema):
    id: int
    preference_type: str
    pattern: str
    weight: float
    is_active: bool


class ClassifyBatchIn(Schema):
    limit: int = 50


class ClassifyBatchOut(Schema):
    classified_count: int
    failed_count: int = 0
    errors: dict[str, int] = {}
    evaluations: list[EvaluationOut]


# --- Endpoints ---


@router.post("/classify/batch", response=ClassifyBatchOut)
def classify_many(request, body: ClassifyBatchIn):
    """Classify unclassified active listings in batch."""
    limit = min(body.limit, MAX_LIMIT)
    result = classify_batch(limit=limit)
    return {
        "classified_count": len(result.items),
        "failed_count": result.failed,
        "errors": result.error_counts,
        "evaluations": [_evaluation_to_out(e) for e in result.items],
    }


@router.post("/classify/{listing_id}", response=EvaluationOut)
def classify_single(request, listing_id: int):
    """Classify a single listing using AI."""
    listing = get_object_or_404(Listing, pk=listing_id)
    evaluation = classify_listing(listing)
    return _evaluation_to_out(evaluation)


@router.post("/feedback/{listing_id}", response=FeedbackOut)
def submit_feedback(request, listing_id: int, body: FeedbackIn):
    """Submit like/dislike feedback for a listing."""
    listing = get_object_or_404(Listing, pk=listing_id)
    feedback, preferences = process_feedback(listing, body.feedback_type, body.reason)
    return {
        "id": feedback.id,
        "listing_id": listing.id,
        "feedback_type": feedback.feedback_type,
        "reason": feedback.reason,
        "extracted_preferences": [p.pattern for p in preferences],
    }


@router.get("/evaluated", response=list[EvaluationOut])
def list_evaluated(
    request,
    verdict: str | None = None,
    min_score: float | None = None,
    limit: int = 100,
):
    """List evaluated listings, optionally filtered."""
    limit = min(limit, MAX_LIMIT)
    qs = ListingEvaluation.objects.select_related("listing")
    if verdict:
        qs = qs.filter(verdict=verdict)
    if min_score is not None:
        qs = qs.filter(match_score__gte=min_score)
    return [_evaluation_to_out(e) for e in qs[:limit]]


@router.get("/preferences", response=list[PreferenceOut])
def list_preferences(request, active_only: bool = True):
    """List learned preferences."""
    qs = LearnedPreference.objects.all()
    if active_only:
        qs = qs.filter(is_active=True)
    return list(qs.values("id", "preference_type", "pattern", "weight", "is_active"))


@router.delete("/preferences/{preference_id}")
def delete_preference(request, preference_id: int):
    """Deactivate a learned preference."""
    pref = get_object_or_404(LearnedPreference, pk=preference_id)
    pref.is_active = False
    pref.save(update_fields=["is_active"])
    return {"ok": True}


@router.get("/feedback", response=list[FeedbackListOut])
def list_feedback(request, limit: int = 50):
    """List recent feedback."""
    limit = min(limit, MAX_LIMIT)
    qs = UserFeedback.objects.select_related("listing")[:limit]
    return [
        {
            "id": f.id,
            "listing_id": f.listing_id,
            "listing_title": f.listing.title,
            "feedback_type": f.feedback_type,
            "reason": f.reason,
            "created_at": f.created_at.isoformat(),
        }
        for f in qs
    ]


@router.post("/cleanup/{listing_id}")
def cleanup_single(request, listing_id: int):
    """Clean marketing fluff from a listing's description using AI."""
    listing = get_object_or_404(Listing, pk=listing_id)
    cleaned = cleanup_description(listing)
    return {"listing_id": listing.id, "cleaned_description": cleaned}


@router.post("/cleanup/batch")
def cleanup_many(request):
    """Clean descriptions for listings with marketing fluff."""
    result = _cleanup_batch(limit=50)
    return {
        "cleaned_count": len(result.items),
        "failed_count": result.failed,
        "errors": result.error_counts,
    }


# --- Duplicates: clusters, pair verdicts (apps/classifier/dedup.py) ---


class ListingBriefOut(Schema):
    id: int
    title: str
    source: str
    source_url: str
    price: float | None
    area_sqm: float | None
    plot_area_ares: float | None
    rooms: int | None
    year_built: int | None
    # The first photo the source gave (hot-linked, never re-hosted); None when it gave none.
    photo_url: str | None
    address_raw: str
    city: str
    is_active: bool


class ClusterMemberOut(ListingBriefOut):
    is_canonical: bool


class ClusterOut(Schema):
    id: int
    # "fuzzy" (automatic comparison), "ai" or "manual": how its strongest match was decided.
    method: str
    confidence: float
    reasoning: str
    # fuzzy.PairScore.as_dict(): score, verdict, vetoes, evidence, per-signal breakdown.
    signals: dict
    canonical_id: int | None
    listing_ids: list[int]
    members: list[ClusterMemberOut]
    created_at: str
    updated_at: str


class DedupRunOut(Schema):
    queued: bool
    task_id: str


class PairHistoryOut(Schema):
    """One earlier state of a pair: what it was before a manual verdict replaced it."""

    decision: str
    decided_by: str
    score: float | None
    at: str


class DedupPairOut(Schema):
    id: int
    listing_a: ListingBriefOut
    listing_b: ListingBriefOut
    decision: str
    decided_by: str
    score: float | None
    # fuzzy.PairScore.as_dict() for a scored pair; for a manual one: "history", plus "undo"
    # ({"from", "regrouped"}) after an undo. "same_source" ({"strong", "reason", "label"}) on a
    # pair of one portal.
    signals: dict
    # Earlier states, oldest first (also in signals["history"], with their signals).
    history: list[PairHistoryOut]
    updated_at: str


class VerdictIn(Schema):
    listing_a: int
    # With "different", this listing is the one taken out of a shared cluster.
    listing_b: int
    # "unsure" is the undo: the pair goes back to the owner's queue and the groups are put
    # back as the last manual verdict found them, where still knowable.
    decision: Literal["same", "different", "unsure"]


class VerdictOut(Schema):
    pair: DedupPairOut
    # "same": the merged group. "different": the group listing_b was taken out of. "unsure":
    # the first group the undo changed that still has ads, else listing_a's group. None
    # when there is none.
    cluster: ClusterOut | None
    # Every group this verdict changed that still has ads (an undone merge gives two).
    clusters: list[ClusterOut]


class RemoveMemberIn(Schema):
    listing_id: int


class ErrorOut(Schema):
    detail: str


@router.post("/dedup", response={202: DedupRunOut, 503: ErrorOut})
def run_dedup_endpoint(request):
    """Queue a dedup run now (the nightly task). Results appear in /clusters and
    /dedup/pairs when the worker is done."""
    try:
        result = cluster_listings.delay()
    except KombuOperationalError:
        return 503, {"detail": "Užduočių eilė nepasiekiama, bandykite vėliau."}
    return 202, {"queued": True, "task_id": str(result.id)}


@router.get("/clusters", response=list[ClusterOut])
def list_clusters(request, limit: int = 100, offset: int = 0, min_members: int = 2):
    """Clusters with their members, newest change first. A cluster left with fewer than
    `min_members` after a manual split is hidden by default."""
    limit = min(max(limit, 1), MAX_LIMIT)
    qs = (
        ListingCluster.objects.annotate(member_count=Count("listings"))
        .filter(member_count__gte=max(min_members, 0))
        .prefetch_related("listings")
        .order_by("-updated_at", "-pk")
    )
    return [_cluster_to_out(c) for c in qs[max(offset, 0) : max(offset, 0) + limit]]


@router.get("/clusters/{cluster_id}", response=ClusterOut)
def get_cluster(request, cluster_id: int):
    return _cluster_to_out(get_object_or_404(ListingCluster, pk=cluster_id))


@router.post("/clusters/{cluster_id}/remove", response={200: ClusterOut, 422: ErrorOut})
def remove_cluster_member(request, cluster_id: int, body: RemoveMemberIn):
    """Take one ad out of a cluster: it is recorded as a different property from every other
    member (a manual verdict), so no later run puts it back. Nothing is deleted."""
    cluster = get_object_or_404(ListingCluster, pk=cluster_id)
    listing = get_object_or_404(Listing, pk=body.listing_id)
    try:
        cluster = remove_from_cluster(cluster, listing)
    except ValueError:
        return 422, {"detail": "Šio skelbimo šioje grupėje nėra."}
    return 200, _cluster_to_out(cluster)


@router.get("/dedup/pairs", response=list[DedupPairOut])
def list_dedup_pairs(
    request,
    decision: Literal["same", "different", "unsure"] | None = None,
    decided_by: Literal["fuzzy", "ai", "manual"] | None = None,
    listing_id: int | None = None,
    limit: int = 100,
    offset: int = 0,
):
    """Pair verdicts, newest first: the audit trail. `decision=unsure` lists the pairs waiting
    for the AI judge or for the owner."""
    limit = min(max(limit, 1), MAX_LIMIT)
    qs = DedupPair.objects.select_related("listing_a", "listing_b").order_by("-updated_at", "-pk")
    if decision:
        qs = qs.filter(decision=decision)
    if decided_by:
        qs = qs.filter(decided_by=decided_by)
    if listing_id is not None:
        qs = qs.filter(Q(listing_a_id=listing_id) | Q(listing_b_id=listing_id))
    return [_pair_to_out(p) for p in qs[max(offset, 0) : max(offset, 0) + limit]]


@router.post("/dedup/verdict", response={200: VerdictOut, 409: ErrorOut, 422: ErrorOut})
def submit_dedup_verdict(request, body: VerdictIn):
    """The owner's verdict on two ads. "same" merges their clusters (an ad taken out of a
    group is put back by "same" with one of its members); "different" takes `listing_b` out
    of the cluster they share and keeps them apart for good; "unsure" undoes the last
    verdict (dedup.decide). 409 when "same" would join two ads the owner marked different.
    One endpoint for every owner verdict: the page sends at once and undoes with "unsure"."""
    if body.listing_a == body.listing_b:
        return 422, {"detail": "Pasirinkite du skirtingus skelbimus."}
    listing_a = get_object_or_404(Listing, pk=body.listing_a)
    listing_b = get_object_or_404(Listing, pk=body.listing_b)
    try:
        result = decide(listing_a, listing_b, body.decision)
    except ManualConflict as exc:
        return 409, {"detail": str(exc)}
    pair = DedupPair.objects.select_related("listing_a", "listing_b").get(pk=result.pair.pk)
    clusters = sorted(result.clusters, key=lambda c: c.pk)
    return 200, {
        "pair": _pair_to_out(pair),
        "cluster": _cluster_to_out(result.cluster) if result.cluster is not None else None,
        "clusters": [_cluster_to_out(c) for c in clusters],
    }


def _number(value) -> float | None:
    return float(value) if value is not None else None


def _first_photo(photo_urls) -> str | None:
    """The first non-blank URL of a listing's photo list (JSON: anything may be stored)."""
    if not isinstance(photo_urls, list):
        return None
    return next((url for url in photo_urls if isinstance(url, str) and url.strip()), None)


def _history_out(entry: dict) -> dict:
    score = entry.get("score")
    return {
        "decision": str(entry.get("decision", "")),
        "decided_by": str(entry.get("decided_by", "")),
        "score": float(score) if isinstance(score, int | float) else None,
        "at": str(entry.get("at", "")),
    }


def _brief(listing: Listing) -> dict:
    return {
        "id": listing.id,
        "title": listing.title,
        "source": listing.source,
        "source_url": listing.source_url,
        "price": _number(listing.price),
        "area_sqm": _number(listing.area_sqm),
        "plot_area_ares": _number(listing.plot_area_ares),
        "rooms": listing.rooms,
        "year_built": listing.year_built,
        "photo_url": _first_photo(listing.photo_urls),
        "address_raw": listing.address_raw,
        "city": listing.city,
        "is_active": listing.is_active,
    }


def _cluster_to_out(c: ListingCluster) -> dict:
    listings = sorted(c.listings.all(), key=lambda lst: lst.pk)
    return {
        "id": c.id,
        "method": c.method,
        "confidence": c.confidence,
        "reasoning": c.reasoning,
        "signals": c.signals if isinstance(c.signals, dict) else {},
        "canonical_id": c.canonical_id,
        "listing_ids": [lst.id for lst in listings],
        "members": [{**_brief(lst), "is_canonical": lst.id == c.canonical_id} for lst in listings],
        "created_at": c.created_at.isoformat(),
        "updated_at": c.updated_at.isoformat(),
    }


def _pair_to_out(p: DedupPair) -> dict:
    return {
        "id": p.id,
        "listing_a": _brief(p.listing_a),
        "listing_b": _brief(p.listing_b),
        "decision": p.decision,
        "decided_by": p.decided_by,
        "score": p.score,
        "signals": p.signals if isinstance(p.signals, dict) else {},
        "history": [_history_out(entry) for entry in pair_history(p)],
        "updated_at": p.updated_at.isoformat(),
    }


def _ensure_list(val) -> list:
    if isinstance(val, list):
        return val
    if isinstance(val, str):
        import json

        try:
            parsed = json.loads(val)
            return parsed if isinstance(parsed, list) else [val]
        except (json.JSONDecodeError, TypeError):
            return [val] if val else []
    return []


def _evaluation_to_out(e: ListingEvaluation) -> dict:
    return {
        "listing_id": e.listing_id,
        "listing_title": e.listing.title,
        "verdict": e.verdict,
        "match_score": e.match_score,
        "summary": e.summary,
        "hard_filter_results": (
            e.hard_filter_results if isinstance(e.hard_filter_results, dict) else {}
        ),
        "quality_notes": _ensure_list(e.quality_notes),
        "red_flags": _ensure_list(e.red_flags),
        "classified_at": e.classified_at.isoformat(),
        "model_used": e.model_used,
    }
