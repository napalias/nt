"""Applying a SavedSearch to a Listing queryset: one function the listing feed and the daily
digest share, so a saved filter means the same thing in both."""

from __future__ import annotations

from django.contrib.gis.geos import Point
from django.contrib.gis.measure import D
from django.db.models import Q, QuerySet

from apps.listings.models import Listing
from apps.personal.queries import visible, with_keywords, within_home_distance
from apps.search.models import SavedSearch


def living_area_q(low, high) -> Q:
    """A living-area bound (m²). A building must have a known area inside it. A plot has no
    living area, so the bound does not judge it: "houses over 100 m², and land" keeps the land.
    With neither bound set, nothing is narrowed. The list and saved filters both use this."""
    if low is None and high is None:
        return Q()
    inside = Q()
    if low is not None:
        inside &= Q(area_sqm__gte=low)
    if high is not None:
        inside &= Q(area_sqm__lte=high)
    return Q(property_type=Listing.PropertyType.PLOT) | inside


def apply_saved_search(qs: QuerySet[Listing], search: SavedSearch) -> QuerySet[Listing]:
    """Narrow `qs` to the listings that meet every condition `search` carries.

    - Point and radius: only when both `lat` and `lng` are set (no point = anywhere).
    - Bounds (price, area, plot in ares): a min or max keeps only listings whose value is
      known and inside the bound. A listing with no price is dropped by a price bound, not
      waved through; with no bound set, unknown values are kept. The living-area bound is
      for buildings only: plots pass it (`living_area_q`).
    - `rooms`: exact number of rooms (as the older radius search does).
    - Type: `property_types` when the list is non-empty, else the legacy `property_type`,
      else any. `listing_type` blank means any. `is_new_construction` None means any.
    - `keywords`: every entry must start a word of the title, description, address or city
      (diacritics ignored), via `with_keywords`.
    - `max_home_distance_m`: within that distance of the home point; ignored while no home
      point is set (`within_home_distance`).
    - `hide_disliked`: drop listings inside an active disliked area (`visible`).

    `is_active` and exclusions are not touched: callers decide what "current" means."""
    if search.lat is not None and search.lng is not None:
        center = Point(search.lng, search.lat, srid=4326)
        qs = qs.filter(location__dwithin=(center, D(m=search.radius_m)))

    bounds = (
        ("price", search.min_price, search.max_price),
        ("plot_area_ares", search.min_plot_ares, search.max_plot_ares),
    )
    for field, low, high in bounds:
        # NULL >= x is not true in SQL, so these lookups already drop unknown values.
        if low is not None:
            qs = qs.filter(**{f"{field}__gte": low})
        if high is not None:
            qs = qs.filter(**{f"{field}__lte": high})
    qs = qs.filter(living_area_q(search.min_area_sqm, search.max_area_sqm))

    if search.rooms is not None:
        qs = qs.filter(rooms=search.rooms)

    types = [value for value in (search.property_types or []) if value]
    if types:
        qs = qs.filter(property_type__in=types)
    elif search.property_type:
        qs = qs.filter(property_type=search.property_type)

    if search.listing_type:
        qs = qs.filter(listing_type=search.listing_type)
    if search.is_new_construction is not None:
        qs = qs.filter(is_new_construction=search.is_new_construction)

    qs = with_keywords(qs, search.keywords or [])
    qs = within_home_distance(qs, search.max_home_distance_m)
    if search.hide_disliked:
        qs = visible(qs)
    return qs
