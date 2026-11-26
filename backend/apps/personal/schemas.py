"""Request and response schemas of the personal API (/api/me/) and the listing feed
(/api/listings/). The frontend generates its types from these, so names are the contract.

PATCH and PUT bodies are partial: a field left out is not touched. A field typed `X = None`
(not `X | None`) may be left out but not sent as null: null there is a 422, because the value
has no "empty" state. A field typed `X | None = None` may be sent as null to clear it.
`model_fields_set` tells the handlers which fields were sent."""

from __future__ import annotations

from datetime import date, datetime
from enum import Enum
from typing import Annotated, Any

from django.conf import settings
from django.utils import timezone
from ninja import Field, Schema
from pydantic import field_validator, model_validator

from apps.personal.models import ListingMark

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
    stage: str = Field(description="'' (no stage) or a ListingMark.Stage value")
    stage_label: str = Field(description="Lithuanian label of the stage; '' without one")
    viewing_at: datetime | None
    remind_at: date | None
    stage_changed_at: datetime | None = Field(
        description="When the property's stage last took a different value"
    )
    hidden_at: datetime | None = Field(
        description='When the owner hid the property ("Slėpti"); null while shown'
    )


class MarkIn(Schema):
    """Partial. The stage fields go to every listing of the property, like the rest; a
    stage changes nothing else (nothing is hidden or sent)."""

    is_favourite: bool = None
    note: Note = None
    seen: bool = Field(default=None, description="false clears seen_at")
    stage: ListingMark.Stage | None = Field(default=None, description="null or '' clears the stage")
    viewing_at: datetime | None = Field(
        default=None, description="null or '' clears; a time without a zone is Lithuanian time"
    )
    remind_at: date | None = Field(default=None, description="YYYY-MM-DD; null or '' clears")
    hidden: bool = Field(
        default=None,
        description='true hides the property from the main lists ("Slėpti"), false shows it',
    )

    @field_validator("stage", "viewing_at", "remind_at", mode="before")
    @classmethod
    def _empty_clears(cls, value: Any) -> Any:
        return None if value == "" else value

    @field_validator("viewing_at")
    @classmethod
    def _local_when_naive(cls, value: datetime | None) -> datetime | None:
        if value is not None and timezone.is_naive(value):
            return timezone.make_aware(value)  # settings.TIME_ZONE, Europe/Vilnius
        return value


class SeenIn(Schema):
    ids: list[int] = Field(max_length=SEEN_BATCH_MAX)


class SeenOut(Schema):
    marked: int = Field(description="Ads marked seen by this call")
    already_seen: int = Field(description="Known ads that were seen before")
    unknown: int = Field(description="Ids with no listing, ignored")


# --- The listing feed (/api/listings/) ---

NonNegative = Annotated[float, Field(ge=0)]


class FeedView(str, Enum):
    ALL = "all"
    NEW = "new"
    FAVOURITES = "favourites"
    HIDDEN = "hidden"
    INACTIVE = "inactive"
    # "Atmesta": the properties the owner rejected, and only those; the other views leave
    # them out while `hide_rejected` is on.
    REJECTED = "rejected"


class FeedSort(str, Enum):
    NEWEST = "newest"
    OLDEST = "oldest"
    SCORE = "score"
    PRICE_ASC = "price_asc"
    PRICE_DESC = "price_desc"
    PRICE_DROP = "price_drop"
    DISTANCE = "distance"
    PLOT_DESC = "plot_desc"


class FeedFilters(Schema):
    """Query parameters shared by the list and the map. Comma-separated lists are strings;
    an unknown value in one is a 422."""

    view: FeedView = FeedView.ALL
    show_hidden: bool = Field(default=False, description="Hidden ads in all/new/inactive too")
    include_inactive: bool = Field(default=False, description="Inactive in all/new/hidden too")
    min_price: NonNegative | None = None
    max_price: NonNegative | None = None
    property_types: str | None = Field(default=None, description="Comma-separated: house,plot")
    min_area_sqm: NonNegative | None = None
    max_area_sqm: NonNegative | None = None
    min_plot_ares: NonNegative | None = None
    max_plot_ares: NonNegative | None = None
    min_rooms: Annotated[int, Field(ge=0)] | None = None
    q: Annotated[str, Field(max_length=200)] | None = Field(
        default=None, description="Words that must all start a word of the ad, any order"
    )
    sources: str | None = Field(
        default=None, description="Comma-separated portals; a property matches if any carries it"
    )
    price_dropped: bool = Field(default=False, description="Only ads with a recent price cut")
    hide_reserved: bool = Field(default=False, description="Leave out ads marked reserved")
    hide_rejected: bool = Field(
        default=False, description="Leave out properties the owner gave the stage rejected"
    )
    land_purpose: str | None = Field(
        default=None, description="Comma-separated Listing.LandPurpose values; any of them"
    )
    utilities: str | None = Field(
        default=None, description="Comma-separated Listing.Utility codes; all of them"
    )
    stage: str | None = Field(
        default=None,
        description="Comma-separated ListingMark.Stage values, any of them; 'any': has a stage",
    )
    lat: Lat | None = None
    lng: Lng | None = None
    radius_m: AreaRadius = settings.DEFAULT_SEARCH_RADIUS_M
    bbox: str | None = Field(default=None, description="west,south,east,north in degrees")
    saved_search: int | None = Field(
        default=None, description="Apply this saved filter; the other parameters narrow it"
    )
    max_home_distance_m: Annotated[int, Field(ge=0, le=settings.HOME_DISTANCE_MAX_M)] | None = (
        Field(default=None, description="Absent: the settings limit; 0: no limit")
    )
    sort: FeedSort = FeedSort.NEWEST


class FeedPageParams(FeedFilters):
    page: Annotated[int, Field(ge=1)] = 1
    page_size: Annotated[int, Field(ge=1, le=settings.FEED_MAX_PAGE_SIZE)] = settings.FEED_PAGE_SIZE


class FeedSourceOut(Schema):
    listing_id: int
    source: str
    source_label: str = Field(description="From the source registry; the raw name if unknown")
    source_url: str
    price: float | None
    first_seen_at: datetime
    last_seen_at: datetime
    is_active: bool


class PriceDropOut(Schema):
    previous_price: float
    price: float
    amount: float
    percent: float = Field(description="Drop as a percentage of the previous price, 1 decimal")
    changed_at: datetime


class FeedListingOut(Schema):
    id: int = Field(description="The listing that stands for the property")
    title: str
    property_type: str
    listing_type: str
    price: float | None
    currency: str
    price_per_sqm: float | None
    area_sqm: float | None
    plot_area_ares: float | None
    rooms: int | None
    year_built: int | None
    is_new_construction: bool
    address_raw: str
    city: str
    municipality: str
    lat: float
    lng: float
    location_precision: str
    photo_urls: list[str] = Field(description="The first 5 here; all of them in the detail")
    photo_count: int
    first_seen_at: datetime
    last_seen_at: datetime
    is_active: bool
    inactive_since: datetime | None
    inactive_reason: str
    sources: list[FeedSourceOut] = Field(description="Every portal carrying it, this one first")
    price_drop: PriceDropOut | None
    is_new: bool
    seen_at: datetime | None = Field(description="Earliest seen mark on any of its listings")
    is_favourite: bool = Field(description="A favourite on any of its listings")
    note: str = Field(description="The most recently edited note on any of its listings")
    keyword_score: float
    keyword_hits: list[Any] = Field(description="As stored by keyword scoring")
    is_hidden: bool = Field(description='Hidden by a disliked place or by the owner ("Slėpti")')
    hidden_by: list[int] = Field(description="Ids of the active disliked locations hiding it")
    hidden_at: datetime | None = Field(
        description='When the owner hid it ("Slėpti"); null when not hidden by the owner'
    )
    home_distance_m: float | None = Field(description="None while no home point is set")
    is_reserved: bool = Field(description="The portal says the ad is reserved")
    land_purpose: str = Field(description="'' or a Listing.LandPurpose value")
    land_purpose_label: str
    utilities: list[str] = Field(description="Listing.Utility codes the ad names")
    utility_labels: list[str] = Field(description="Their labels, same order; unknown: the code")
    stage: str = Field(description="The property's stage: '' or a ListingMark.Stage value")
    stage_label: str
    viewing_at: datetime | None
    remind_at: date | None
    stage_changed_at: datetime | None
    days_on_market: int = Field(
        description="Whole days from the first sighting on any portal to now, or to when the "
        "property went inactive"
    )
    price_drop_count: int = Field(description="Recorded price changes to a lower price")
    price_drop_total_pct: float | None = Field(
        description="Per cent below the first recorded price, 1 decimal; None when not lower"
    )


class FeedCountsOut(Schema):
    all: int
    new: int
    favourites: int
    hidden: int
    inactive: int
    rejected: int


class FeedPageOut(Schema):
    count: int
    page: int
    page_size: int
    pages: int
    results: list[FeedListingOut]
    counts: FeedCountsOut = Field(description="What each view tab returns under these filters")
    previous_visit_at: datetime | None


class MapPointOut(Schema):
    id: int
    lat: float
    lng: float
    price: float | None
    property_type: str
    title: str
    is_new: bool
    is_favourite: bool
    is_hidden: bool
    is_active: bool
    price_dropped: bool
    location_precision: str


class MapOut(Schema):
    points: list[MapPointOut]
    truncated: bool = Field(description="True when more ads matched than `limit`")
    limit: int


class PriceHistoryOut(Schema):
    old_price: float | None
    new_price: float | None
    changed_at: datetime


class ListingChangeOut(Schema):
    field: str
    old_value: str
    new_value: str
    changed_at: datetime


class FeedListingDetailOut(FeedListingOut):
    description: str
    price_history: list[PriceHistoryOut] = Field(description="Newest first")
    change_history: list[ListingChangeOut] = Field(
        description="What scans found changed besides the price, newest first"
    )
