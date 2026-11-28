"""Queryset building blocks over Listing, shared by the listing feed, the daily digest and
keyword scoring: keyword stems, disliked areas, distance from home, one row per property.

Every helper takes a Listing queryset and returns one, so they compose in any order and stay
lazy (paginate after). The page helpers (`hiding_locations`, `sources_for`) take an already
fetched page and cost a fixed number of queries however long the page is.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence

from django.contrib.gis.db.models.functions import Distance
from django.contrib.gis.geos import Point
from django.contrib.gis.measure import D
from django.contrib.postgres.expressions import ArraySubquery
from django.db.models import (
    BooleanField,
    Case,
    Exists,
    ExpressionWrapper,
    F,
    FloatField,
    Func,
    IntegerField,
    OuterRef,
    Q,
    QuerySet,
    Subquery,
    Value,
    When,
)
from django.db.models.functions import Cast, Coalesce

from apps.classifier.models import ListingCluster
from apps.listings.models import Listing
from apps.listings.textnorm import fold
from apps.personal.models import DislikedLocation, ListingMark, UserSettings

# --- Keywords -------------------------------------------------------------------------------

# Characters that are special in both PostgreSQL ARE and Python `re` outside brackets. Only
# these are escaped: a backslash before a letter is an escape sequence in PostgreSQL (\m, \y),
# so a blanket escape would break non-ASCII letters that fold() leaves (ø, ß).
_REGEX_SPECIAL = frozenset("\\^$.|?*+()[]{}")


def _escape(stem: str) -> str:
    return "".join("\\" + ch if ch in _REGEX_SPECIAL else ch for ch in stem)


def _folded_stems(stems: Iterable[str]) -> list[str]:
    """The stems folded like search_text, blanks dropped, duplicates removed, order kept."""
    seen: dict[str, None] = {}
    for stem in stems:
        folded = fold(stem)
        if folded:
            seen.setdefault(folded, None)
    return list(seen)


def word_start_regex(stems: Iterable[str]) -> str:
    """A PostgreSQL regex that matches when any stem starts a word: `\\m(?:mi[sš]k...)`.

    Stems are folded first, so "Mišk" and "misk" are the same stem and match the folded
    `Listing.search_text`. `\\m` is PostgreSQL's start-of-word: "mišk" finds "miške" but not
    "kamiškas". Raises ValueError when no stem is left after folding: an empty alternation
    would match every row, and the caller must decide what "no stems" means."""
    folded = _folded_stems(stems)
    if not folded:
        raise ValueError("word_start_regex needs at least one non-blank stem")
    return r"\m(?:" + "|".join(_escape(stem) for stem in folded) + ")"


def _python_word_start_regex(folded: Sequence[str]) -> re.Pattern[str]:
    # (?<!\w)(?=\w) is \m: a word character that follows a non-word character or the start.
    return re.compile(r"(?<!\w)(?=\w)(?:" + "|".join(_escape(stem) for stem in folded) + ")")


def matches(text_folded: str, stems: Iterable[str]) -> bool:
    """Python twin of `word_start_regex` for scoring code: does any stem start a word of
    `text_folded` (already folded, e.g. a listing's search_text)? No stems: False."""
    folded = _folded_stems(stems)
    if not folded:
        return False
    return _python_word_start_regex(folded).search(text_folded or "") is not None


def with_keywords(qs: QuerySet[Listing], words: Iterable[str]) -> QuerySet[Listing]:
    """Listings whose search_text contains every word (AND), each as a word-start stem.

    An entry with a space ("prie ežero") is one phrase stem, not two words. No words (or
    only blank ones): the queryset is returned unchanged."""
    for word in _folded_stems(words):
        qs = qs.filter(search_text__regex=word_start_regex([word]))
    return qs


# --- Disliked areas ---------------------------------------------------------------------------


class _DWithin(Func):
    """ST_DWithin(a, b, distance): true when a and b are within `distance`. On two geography
    columns the distance is metres on the spheroid, and the GiST index on `a` is used."""

    function = "ST_DWithin"
    output_field = BooleanField()


def _active_locations_covering(point_ref: OuterRef) -> QuerySet[DislikedLocation]:
    """Active disliked locations whose own radius reaches `point_ref`.

    Not `location__dwithin=(point_ref, F("radius_m"))`: on Django 5.2 that lookup resolves
    the F() distance at compile time, so inside Exists() it names the table instead of the
    subquery alias ("invalid reference to FROM-clause entry for table
    personal_dislikedlocation"). A plain Func resolves F("radius_m") like any expression."""
    return DislikedLocation.objects.filter(
        _DWithin(F("location"), point_ref, F("radius_m")), is_active=True
    )


def annotate_hidden(qs: QuerySet[Listing], also: Q | None = None) -> QuerySet[Listing]:
    """Adds `is_hidden`: True when the listing lies within the radius of any active disliked
    location, or when `also` holds (the feed passes the owner's own "Slėpti")."""
    covered = Exists(_active_locations_covering(OuterRef("location")))
    if also is None:
        return qs.annotate(is_hidden=covered)
    return qs.annotate(is_hidden=ExpressionWrapper(Q(covered) | also, output_field=BooleanField()))


def visible(qs: QuerySet[Listing]) -> QuerySet[Listing]:
    """Only listings that no active disliked location hides."""
    return qs.filter(~Exists(_active_locations_covering(OuterRef("location"))))


def _listing_ids(listings: Iterable[Listing | int]) -> list[int]:
    return [item if isinstance(item, int) else item.pk for item in listings]


def hiding_locations(listings: Iterable[Listing | int]) -> dict[int, list[int]]:
    """For a page of listings (instances or ids): listing id -> ids of the active disliked
    locations that hide it, ascending. Every given id is a key; [] means not hidden.
    One query."""
    ids = _listing_ids(listings)
    if not ids:
        return {}
    covering = _active_locations_covering(OuterRef("location")).order_by("pk").values("pk")
    rows = Listing.objects.filter(pk__in=ids).annotate(hider_ids=ArraySubquery(covering))
    found = dict(rows.values_list("pk", "hider_ids"))
    return {listing_id: list(found.get(listing_id) or []) for listing_id in ids}


# --- Home point -------------------------------------------------------------------------------

# Sentinel: "read the home point from UserSettings". A caller that already has it (or wants
# to try another point) passes `home=` and saves the query.
_LOAD = object()


def home_point() -> Point | None:
    """The owner's home point (UserSettings.home_location), or None when unset."""
    return UserSettings.load().home_location


def _resolve_home(home: object) -> Point | None:
    return home_point() if home is _LOAD else home  # type: ignore[return-value]


def annotate_home_distance(qs: QuerySet[Listing], *, home: object = _LOAD) -> QuerySet[Listing]:
    """Adds `home_distance_m`: metres (float, on the spheroid) from the home point, or None
    for every row when no home point is set."""
    point = _resolve_home(home)
    if point is None:
        return qs.annotate(home_distance_m=Value(None, output_field=FloatField()))
    return qs.annotate(home_distance_m=Cast(Distance("location", point), FloatField()))


def within_home_distance(
    qs: QuerySet[Listing], metres: float | None, *, home: object = _LOAD
) -> QuerySet[Listing]:
    """Listings within `metres` of the home point. No home point set, or no limit (None):
    the queryset unchanged, so an unset home never hides everything."""
    if metres is None:
        return qs
    point = _resolve_home(home)
    if point is None:
        return qs
    return qs.filter(location__dwithin=(point, D(m=metres)))


# --- One row per property ---------------------------------------------------------------------

_Membership = ListingCluster.listings.through


def _cluster_representative(cluster_ref: OuterRef) -> QuerySet:
    """The listing id that stands for one cluster, chosen among its members:

    1. the canonical listing, if it is active;
    2. else the active member seen most recently (last_seen_at), ties to the lowest pk;
    3. no active member: the canonical, or the lowest pk when there is no canonical.

    One ordering does all three: active first, then canonical first, then (active rows only)
    newest sighting, then lowest pk. A canonical that is not a member of its cluster's M2M
    plays no part (the dedup code always makes it a member)."""
    is_canonical = Case(
        When(listing_id=F("listingcluster__canonical_id"), then=Value(1)),
        default=Value(0),
        output_field=IntegerField(),
    )
    seen_if_active = Case(When(listing__is_active=True, then=F("listing__last_seen_at")))
    return (
        _Membership.objects.filter(listingcluster_id=cluster_ref)
        .order_by(
            F("listing__is_active").desc(),
            is_canonical.desc(),
            seen_if_active.desc(nulls_last=True),
            F("listing_id").asc(),
        )
        .values("listing_id")[:1]
    )


def one_per_property(qs: QuerySet[Listing]) -> QuerySet[Listing]:
    """One row per property: keeps a listing when it is in no ListingCluster, or when it is
    the representative of a cluster it belongs to (see `_cluster_representative`).

    Decided in the database on every query, so it pages correctly and does not wait for any
    job to fix `canonical`. The representative is chosen over all of a cluster's members,
    whatever else `qs` filters: a property whose representative fails a filter is dropped
    even if another member would pass. Filters only (no joins), so a listing in two clusters
    still appears at most once."""
    memberships = _Membership.objects.filter(listing_id=OuterRef("pk"))
    represents = memberships.annotate(
        representative_id=Subquery(_cluster_representative(OuterRef("listingcluster_id")))
    ).filter(representative_id=F("listing_id"))
    return qs.filter(~Exists(memberships) | Exists(represents))


def property_first_seen() -> Coalesce:
    """The property's first sighting, as an expression for `annotate()`: the earliest
    `first_seen_at` of the listing and every listing clustered with it, in the row's own
    query. A re-post on another portal can represent the property (more photos), but it does
    not make an old property new. The one rule for "new" in the list, the digest and the
    instant alerts."""
    earliest = (
        Listing.objects.filter(clusters__listings=OuterRef("pk"))
        .order_by("first_seen_at")
        .values("first_seen_at")[:1]
    )
    # In no cluster: the subquery finds nothing and the listing's own sighting counts.
    return Coalesce(Subquery(earliest), F("first_seen_at"))


def _source_order(representative_id: int):
    def key(listing: Listing) -> tuple:
        return (listing.pk != representative_id, not listing.is_active, listing.source, listing.pk)

    return key


def sources_for(listings: Iterable[Listing]) -> dict[int, list[Listing]]:
    """For a page of representative listings: listing id -> every member of its cluster(s),
    itself included, representative first, then active before inactive, then by source name
    (then pk). A listing in no cluster maps to [itself]. The given instances are reused (with
    their annotations); the other members are fetched. Two queries at most."""
    page = list(listings)
    if not page:
        return {}
    page_ids = [listing.pk for listing in page]
    clusters_of: dict[int, set[int]] = {}
    for listing_id, cluster_id in _Membership.objects.filter(listing_id__in=page_ids).values_list(
        "listing_id", "listingcluster_id"
    ):
        clusters_of.setdefault(listing_id, set()).add(cluster_id)

    members_of_cluster: dict[int, list[Listing]] = {}
    cluster_ids = set().union(*clusters_of.values()) if clusters_of else set()
    if cluster_ids:
        rows = _Membership.objects.filter(listingcluster_id__in=cluster_ids).select_related(
            "listing"
        )
        for row in rows:
            members_of_cluster.setdefault(row.listingcluster_id, []).append(row.listing)

    result: dict[int, list[Listing]] = {}
    for listing in page:
        members: dict[int, Listing] = {listing.pk: listing}
        for cluster_id in sorted(clusters_of.get(listing.pk, ())):
            for member in members_of_cluster.get(cluster_id, []):
                members.setdefault(member.pk, member)
        result[listing.pk] = sorted(members.values(), key=_source_order(listing.pk))
    return result


# --- What the owner has dismissed ---------------------------------------------------------------


def property_mark_q(*conditions: Q, **mark_filter) -> Q:
    """A mark matching the conditions on the listing or on any listing clustered with it:
    the feed's meaning of "the property's mark" (a mark is the property's, whichever portal's
    copy the owner clicked on).

    Same shape as `_property_mark_q` in apps/personal/feed.py, kept here so the digest, the
    alerts and similar ads need not import the feed; the two can be folded into one later."""
    own = ListingMark.objects.filter(*conditions, listing_id=OuterRef("pk"), **mark_filter)
    siblings = ListingMark.objects.filter(
        *conditions, listing__clusters__listings=OuterRef("pk"), **mark_filter
    )
    return Q(Exists(own)) | Q(Exists(siblings))


def not_dismissed(qs: QuerySet[Listing], *, home_limit: bool = True) -> QuerySet[Listing]:
    """Listings of properties the owner has not dismissed: the one rule that decides what the
    messages (daily digest, instant alerts) and "similar ads" leave out, the way the list does
    by default. Dismissed means:

    - set aside with "Slėpti" (`hidden_at` on any listing of the property), or
    - rejected (stage "Atmesta" on any listing of the property), or
    - with `home_limit`, farther from the home point than `UserSettings.max_home_distance_m`
      (no home point or no limit set: ignored, as in the feed).

    Disliked areas are not part of this: `visible()` and a saved filter's `hide_disliked`
    decide those. To let dismissed properties through again, change only this function."""
    qs = qs.filter(
        ~property_mark_q(hidden_at__isnull=False),
        ~property_mark_q(stage=ListingMark.Stage.REJECTED),
    )
    if home_limit:
        row = UserSettings.load()
        qs = within_home_distance(qs, row.max_home_distance_m, home=row.home_location)
    return qs
