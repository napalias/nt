"""Request and response schemas of the personal API (/api/me/) and the listing feed
(/api/listings/). The frontend generates its types from these, so names are the contract.

PATCH and PUT bodies are partial: a field left out is not touched. A field typed `X = None`
(not `X | None`) may be left out but not sent as null: null there is a 422, because the value
has no "empty" state. A field typed `X | None = None` may be sent as null to clear it.
`model_fields_set` tells the handlers which fields were sent."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from django.conf import settings
from ninja import Field, Schema
from pydantic import model_validator

_WEST, _SOUTH, _EAST, _NORTH = settings.LITHUANIA_BBOX

Lat = Annotated[float, Field(ge=_SOUTH, le=_NORTH, description="Latitude, inside Lithuania")]
Lng = Annotated[float, Field(ge=_WEST, le=_EAST, description="Longitude, inside Lithuania")]
AreaRadius = Annotated[
    int,
    Field(
        ge=settings.AREA_RADIUS_MIN_M,
        le=settings.AREA_RADIUS_MAX_M,
        description="Radius in metres",
    ),
]
HomeDistance = Annotated[
    int,
    Field(
        ge=settings.AREA_RADIUS_MIN_M,
        le=settings.HOME_DISTANCE_MAX_M,
        description="Distance from the home point in metres",
    ),
]
Label = Annotated[str, Field(max_length=200)]
# Notes are free text; the cap only keeps a pasted novel out of the database.
NOTE_MAX_LENGTH = 5000
Note = Annotated[str, Field(max_length=NOTE_MAX_LENGTH)]
# The list marks ads seen as they scroll into view, a page or two at a time.
SEEN_BATCH_MAX = 500


class ValidationIssueOut(Schema):
    loc: list[str | int]
    msg: str
    type: str


class ErrorOut(Schema):
    """404 and our own 422s carry a sentence; a body that fails schema validation carries
    Ninja's list of issues (where, what)."""

    detail: str | list[ValidationIssueOut]


# --- Settings and the visit clock ---


class HomePoint(Schema):
    lat: Lat
    lng: Lng
    label: Label = ""


class HomePointOut(Schema):
    lat: float
    lng: float
    label: str


class SettingsOut(Schema):
    default_dislike_radius_m: int
    home: HomePointOut | None
    max_home_distance_m: int | None = Field(description="None: no distance limit")
    last_visit_at: datetime | None
    previous_visit_at: datetime | None


class SettingsPatch(Schema):
    default_dislike_radius_m: AreaRadius = None
    home: HomePoint | None = Field(default=None, description="null clears the home point")
    max_home_distance_m: HomeDistance | None = Field(
        default=None, description="null removes the limit"
    )


class VisitOut(Schema):
    last_visit_at: datetime
    previous_visit_at: datetime | None = Field(
        description="Ads first seen after this are new. None: first visit ever"
    )
    started_new_visit: bool = Field(
        description="False when this call fell inside the gap of the visit before (a reload)"
    )


# --- Disliked locations ---


class DislikedLocationOut(Schema):
    id: int
    lat: float
    lng: float
    radius_m: int
    label: str
    note: str
    is_active: bool
    created_at: datetime
    deactivated_at: datetime | None
    listing_id: int | None
    hidden_count: int = Field(
        description="Active listings inside the area now; 0 while the entry is switched off"
    )


class DislikedLocationIn(Schema):
    """Either `listing_id` (the point is that ad's location) or `lat` + `lng`."""

    listing_id: int | None = None
    lat: Lat | None = None
    lng: Lng | None = None
    radius_m: AreaRadius | None = Field(default=None, description="None: the settings default")
    label: Label | None = Field(
        default=None, description="None: the ad's city or address, when made from an ad"
    )
    note: Note = ""

    @model_validator(mode="after")
    def _one_point(self) -> DislikedLocationIn:
        has_point = self.lat is not None or self.lng is not None
        if self.listing_id is not None and has_point:
            raise ValueError("Give either listing_id or lat and lng, not both")
        if self.listing_id is None and (self.lat is None or self.lng is None):
            raise ValueError("Give listing_id, or both lat and lng")
        return self


class DislikedLocationPatch(Schema):
    radius_m: AreaRadius = None
    label: Label = None
    note: Note = None
    is_active: bool = Field(default=None, description="false is the undo; true restores")


# --- Marks on an ad ---


class MarkOut(Schema):
    listing_id: int
    is_favourite: bool
    favourited_at: datetime | None
    note: str
    note_updated_at: datetime | None
    seen_at: datetime | None


class MarkIn(Schema):
    is_favourite: bool = None
    note: Note = None
    seen: bool = Field(default=None, description="false clears seen_at")


class SeenIn(Schema):
    ids: list[int] = Field(max_length=SEEN_BATCH_MAX)


class SeenOut(Schema):
    marked: int = Field(description="Ads marked seen by this call")
    already_seen: int = Field(description="Known ads that were seen before")
    unknown: int = Field(description="Ids with no listing, ignored")
