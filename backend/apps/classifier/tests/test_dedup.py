"""Cross-source dedup with the database: candidates, decisions, the DedupPair cache, manual
verdicts, cluster merges and the canonical ad. No test reaches Anthropic or TypeSafe: AI is
off (blank key) unless a test sets a key and patches the client."""

from datetime import date, datetime, timedelta
from decimal import Decimal
from itertools import count
from unittest.mock import MagicMock, patch

import pytest
from django.conf import settings as django_settings
from django.contrib.gis.geos import Point
from django.utils import timezone
from model_bakery import baker

from apps.classifier import judge, llm
from apps.classifier.dedup import (
    ManualConflict,
    Match,
    compare_pair,
    decide,
    file_same,
    find_candidates,
    pair_key,
    remove_from_cluster,
    repick_canonical,
    run_dedup,
)
from apps.classifier.models import DedupPair, JudgmentLog, ListingCluster
from apps.classifier.tests.helpers import COMPARE_PAYLOAD, make_client, make_response
from apps.listings.models import Listing, ListingPhotoHash
from apps.listings.normalize import address_key
from apps.personal.models import ListingMark
from apps.personal.services import apply_mark

LNG, LAT = 21.2420, 55.8835
POINT = Point(LNG, LAT, srid=4326)
EXACT = Listing.LocationPrecision.EXACT
CITY = Listing.LocationPrecision.CITY

# Informative photo hashes (16 hex characters), far apart from each other.
P1, P2, P3, P4 = "8f3a5c7e1b2d4f60", "13579bdf2468ace0", "f0e1d2c3b4a59687", "0ff00ff0a5a55a5a"

NOT_SAME_PAYLOAD = {"is_same": False, "confidence": 0.95, "reasoning": "Different houses."}
_HASH = count(1)


def point(north_m: float = 0.0) -> Point:
    return Point(LNG, LAT + north_m / 111_320, srid=4326)


def _listing(source="domoplius", **kwargs) -> Listing:
    defaults = {
        "source": source,
        "property_type": Listing.PropertyType.HOUSE,
        "listing_type": Listing.ListingType.SALE,
        "location": POINT,
        "location_precision": CITY,
        "address_raw": "",
        "address_key": "",
        "city": "Kretinga",
        "rooms": 4,
        "price": Decimal("200000"),
        "area_sqm": Decimal("100"),
        "plot_area_ares": None,
        "year_built": None,
        "cadastral_number": "",
        "photo_urls": [],
        "is_active": True,
        "content_hash": f"hash-{next(_HASH)}",
    }
    defaults.update(kwargs)
    return baker.make(Listing, **defaults)


def _duplicate(**kwargs) -> tuple[Listing, Listing]:
    """The same house on two portals: same street and number, same price and area."""
    fields = {"address_raw": "Vilniaus g. 12", **kwargs}
    a = _listing("domoplius", **fields)
    b = _listing("skelbiu", **{**fields, "address_raw": "Vilniaus gatvė 12, Kretinga"})
    return a, b


def _grey(**kwargs) -> tuple[Listing, Listing]:
    """Same city, price and area, no street: neither clearly the same nor different."""
    return _listing("domoplius", **kwargs), _listing("skelbiu", **kwargs)


def _photos(listing: Listing, *hashes: str) -> None:
    for i, value in enumerate(hashes):
        ListingPhotoHash.objects.create(
            listing=listing, url=f"https://img.example.test/{listing.pk}/{i}.jpg", dhash=value
        )


def _cluster(*listings, confidence=0.8, method=ListingCluster.Method.FUZZY) -> ListingCluster:
    cluster = baker.make(ListingCluster, confidence=confidence, reasoning="r", method=method)
    cluster.listings.add(*listings)
    return cluster


def _pair_row(a: Listing, b: Listing) -> DedupPair:
    low, high = sorted([a, b], key=lambda x: x.pk)
    return DedupPair.objects.get(listing_a=low, listing_b=high)


@pytest.fixture
def no_ai(settings):
    settings.ANTHROPIC_API_KEY = ""
    with patch("apps.classifier.dedup.get_client", side_effect=AssertionError("no AI")):
        yield


@pytest.fixture
def claude(settings):
    """AI on, with a fake Claude. Call it with a payload; returns the fake client."""
    settings.ANTHROPIC_API_KEY = "test-key"
    patcher = patch("apps.classifier.dedup.get_client")
    get_client = patcher.start()

    def install(*payloads):
        client = make_client(*[make_response(p) for p in payloads])
        get_client.return_value = client
        return client

    yield install
    patcher.stop()


# --- Candidates ---


@pytest.mark.django_db
class TestCandidates:
    def test_equal_address_key_with_a_street_is_a_candidate_anywhere(self):
        _listing("domoplius", address_key="kretinga|vilniaus|12", price=Decimal("100000"))
        _listing("skelbiu", address_key="kretinga|vilniaus|12", price=Decimal("300000"), city="")
        assert len(find_candidates()) == 1

    def test_address_key_without_a_street_is_not_enough(self):
        _listing("domoplius", address_key="kretinga||", price=Decimal("100000"))
        _listing("skelbiu", address_key="kretinga||", price=Decimal("300000"))
        assert find_candidates() == []

    def test_precise_pins_within_the_radius(self):
        _listing("domoplius", location_precision=EXACT, price=Decimal("100000"), city="")
        _listing(
            "skelbiu",
            location_precision=Listing.LocationPrecision.STREET,
            location=point(120),
            price=Decimal("300000"),
            city="",
        )
        assert len(find_candidates()) == 1

    def test_precise_pins_beyond_the_radius(self):
        _listing("domoplius", location_precision=EXACT, price=Decimal("100000"), city="")
        _listing("skelbiu", location_precision=EXACT, location=point(200), price=Decimal("300000"))
        assert find_candidates() == []

    def test_radius_comes_from_settings(self, settings):
        settings.DEDUP_CANDIDATE_RADIUS_M = 250
        _listing("domoplius", location_precision=EXACT, price=Decimal("100000"), city="")
        _listing("skelbiu", location_precision=EXACT, location=point(200), price=Decimal("300000"))
        assert len(find_candidates()) == 1

    def test_city_pins_never_pair_by_distance(self):
        _listing("domoplius", price=Decimal("100000"), city="")
        _listing("skelbiu", price=Decimal("300000"), city="")
        assert find_candidates() == []

    def test_same_city_with_price_and_area_within_ten_percent(self):
        _listing("domoplius")
        _listing("skelbiu", price=Decimal("218000"), area_sqm=Decimal("108"))
        assert len(find_candidates()) == 1

    def test_same_city_with_price_twelve_percent_apart(self):
        _listing("domoplius")
        _listing("skelbiu", price=Decimal("228000"))
        assert find_candidates() == []

    def test_city_names_are_folded(self):
        _listing("domoplius", city="Kretinga")
        _listing("skelbiu", city="KRETINGA ")
        assert len(find_candidates()) == 1

    def test_plots_compare_plot_size_not_area(self):
        plot = Listing.PropertyType.PLOT
        _listing("domoplius", property_type=plot, area_sqm=None, plot_area_ares=Decimal("12"))
        _listing("skelbiu", property_type=plot, area_sqm=None, plot_area_ares=Decimal("12.5"))
        _listing("aruodas", property_type=plot, area_sqm=None, plot_area_ares=Decimal("20"))
        assert len(find_candidates()) == 1

    def test_a_near_identical_photo_makes_a_candidate_anywhere(self):
        a = _listing("domoplius", price=Decimal("100000"), city="Kretinga")
        b = _listing("skelbiu", price=Decimal("300000"), city="Palanga")
        _photos(a, P1)
        _photos(b, f"{int(P1, 16) ^ 0b11:016x}")
        assert len(find_candidates()) == 1

    def test_a_photo_in_many_listings_is_a_logo_not_a_candidate(self, settings):
        settings.DEDUP_PHOTO_COMMON_MAX = 4
        for i, source in enumerate(["a", "b", "c", "d", "e"]):
            listing = _listing(source, price=Decimal(100000 + 50000 * i), city=f"Miestas {i}")
            _photos(listing, P1)
        assert find_candidates() == []

    def test_two_ads_of_one_source_are_a_candidate(self):
        _listing("domoplius")
        _listing("domoplius")
        assert len(find_candidates()) == 1

    def test_one_source_close_pins_are_a_candidate(self):
        _listing("domoplius", location_precision=EXACT, price=Decimal("100000"), city="")
        _listing("domoplius", location_precision=EXACT, location=point(50), city="")
        assert len(find_candidates()) == 1

    def test_without_a_city_the_address_keys_settlement_groups(self):
        # Sources that leave `city` empty (realu) still pair by the settlement in the key.
        _listing("realu", city="", address_key="zibininkai|liepu|")
        _listing("skelbiu", city="", address_key="zibininkai||", price=Decimal("190000"))
        _listing("aruodas", city="", address_key="kurmaiciai||", price=Decimal("195000"))
        pairs = find_candidates()
        assert [(a.source, b.source) for a, b in pairs] == [("realu", "skelbiu")]

    def test_never_across_property_or_listing_types(self):
        _listing("domoplius")
        _listing("skelbiu", property_type=Listing.PropertyType.COTTAGE)
        _listing("aruodas", listing_type=Listing.ListingType.RENT)
        assert find_candidates() == []

    def test_inactive_listings_are_left_out(self):
        _listing("domoplius")
        _listing("skelbiu", is_active=False)
        assert find_candidates() == []

    def test_a_pair_already_in_one_cluster_is_left_out(self):
        a, b = _grey()
        _cluster(a, b)
        assert find_candidates() == []


# --- Decisions ---


@pytest.mark.django_db
class TestDecisions:
    def test_clear_duplicate_is_clustered_without_ai(self, no_ai):
        a, b = _duplicate()

        report = run_dedup()

        cluster = ListingCluster.objects.get()
        assert set(cluster.listings.all()) == {a, b}
        assert cluster.method == ListingCluster.Method.FUZZY
        assert cluster.confidence == pytest.approx(cluster.signals["score"])
        assert "address" in cluster.signals["evidence"]
        assert cluster.reasoning.startswith("Automatinis palyginimas")
        assert cluster.canonical in (a, b)
        row = _pair_row(a, b)
        assert (row.decision, row.decided_by) == ("same", "fuzzy")
        assert row.signals["candidate"] == ["city_price_area"]
        assert (report.same, report.clusters_created, report.ai_judged) == (1, 1, 0)
        assert report.created_cluster_ids == [cluster.pk]

    def test_vetoed_pair_is_recorded_different(self, no_ai):
        a = _listing("domoplius", address_raw="Vilniaus g. 12")
        b = _listing("skelbiu", address_raw="Vilniaus g. 14")

        report = run_dedup()

        assert ListingCluster.objects.count() == 0
        row = _pair_row(a, b)
        assert (row.decision, row.decided_by, row.score) == ("different", "fuzzy", 0.0)
        assert row.signals["vetoes"][0]["code"] == "house_number"
        assert report.different == 1

    def test_grey_pair_without_an_ai_key_is_unsure_and_not_clustered(self, no_ai):
        a, b = _grey()

        report = run_dedup()

        assert ListingCluster.objects.count() == 0
        row = _pair_row(a, b)
        assert (row.decision, row.decided_by) == ("unsure", "fuzzy")
        assert 0.5 < row.score < 1
        assert (report.unsure, report.ai_available) == (1, False)

    def test_grey_pair_goes_to_the_judge(self, claude):
        client = claude(COMPARE_PAYLOAD)
        a, b = _grey()

        report = run_dedup()

        assert client.messages.create.call_count == 1
        cluster = ListingCluster.objects.get()
        assert cluster.method == ListingCluster.Method.AI
        assert cluster.confidence == pytest.approx(0.9)
        row = _pair_row(a, b)
        assert (row.decision, row.decided_by) == ("same", "ai")
        assert row.signals["ai"] == {"decided_by": "fallback", "confidence": 0.9}
        assert 0.5 < row.score < 1  # the column keeps the fuzzy score
        assert report.ai_judged == 1

    def test_clear_cases_never_reach_the_judge(self, claude):
        client = claude(COMPARE_PAYLOAD)
        _duplicate()
        _listing("aruodas", address_raw="Vilniaus g. 14")

        run_dedup()

        assert client.messages.create.call_count == 0

    def test_judge_says_different(self, claude):
        claude(NOT_SAME_PAYLOAD)
        a, b = _grey()

        run_dedup()

        assert ListingCluster.objects.count() == 0
        assert (_pair_row(a, b).decision, _pair_row(a, b).decided_by) == ("different", "ai")

    def test_low_confidence_same_is_unsure_and_not_paid_for_again(self, claude):
        client = claude({**COMPARE_PAYLOAD, "confidence": 0.5})
        a, b = _grey()

        run_dedup()
        run_dedup()

        assert client.messages.create.call_count == 1
        assert ListingCluster.objects.count() == 0
        assert (_pair_row(a, b).decision, _pair_row(a, b).decided_by) == ("unsure", "ai")

    def test_a_failed_judgment_is_logged_and_retried_next_run(self, claude, caplog):
        client = MagicMock()
        client.messages.create.side_effect = RuntimeError("overloaded")
        with patch("apps.classifier.dedup.get_client", return_value=client):
            a, b = _grey()
            with caplog.at_level("ERROR"):
                report = run_dedup()
            run_dedup()

        assert client.messages.create.call_count == 2
        assert report.ai_failed == 1
        assert (_pair_row(a, b).decision, _pair_row(a, b).decided_by) == ("unsure", "fuzzy")
        assert any("RuntimeError" in r.getMessage() for r in caplog.records)

    def test_a_pair_that_keeps_failing_is_left_to_the_owner(self, claude, settings):
        settings.DEDUP_AI_MAX_FAILURES = 2
        client = MagicMock()
        client.messages.create.side_effect = RuntimeError("overloaded")
        with patch("apps.classifier.dedup.get_client", return_value=client):
            a, b = _grey()
            reports = [run_dedup() for _ in range(4)]

        assert client.messages.create.call_count == 2
        assert [r.ai_failed for r in reports] == [1, 1, 0, 0]
        assert [r.cached for r in reports] == [0, 0, 1, 1]
        row = _pair_row(a, b)
        assert (row.decision, row.decided_by) == ("unsure", "fuzzy")
        assert row.signals["ai_failures"] == 2
        assert row.signals["ai_gave_up"] is True
        assert "savinink" in row.signals["reasoning"]
        # Still in the owner's queue of undecided pairs.
        assert DedupPair.objects.filter(decision="unsure", pk=row.pk).exists()

    def test_the_failure_count_survives_a_run_over_the_judge_cap(self, claude, settings):
        settings.DEDUP_AI_MAX_FAILURES = 2
        client = MagicMock()
        client.messages.create.side_effect = RuntimeError("overloaded")
        with patch("apps.classifier.dedup.get_client", return_value=client):
            a, b = _grey()
            run_dedup()
            settings.DEDUP_MAX_PAIRS_PER_RUN = 0
            waiting = run_dedup()
            settings.DEDUP_MAX_PAIRS_PER_RUN = 200
            run_dedup()
            run_dedup()

        assert waiting.waiting_for_ai == 1
        assert client.messages.create.call_count == 2
        assert _pair_row(a, b).signals["ai_gave_up"] is True

    def test_new_content_is_asked_again_after_giving_up(self, claude, settings):
        settings.DEDUP_AI_MAX_FAILURES = 1
        failing = MagicMock()
        failing.messages.create.side_effect = RuntimeError("overloaded")
        with patch("apps.classifier.dedup.get_client", return_value=failing):
            a, b = _grey()
            run_dedup()
            run_dedup()
        assert failing.messages.create.call_count == 1

        client = claude(NOT_SAME_PAYLOAD)
        Listing.objects.filter(pk=a.pk).update(content_hash="the seller edited the ad")
        run_dedup()

        assert client.messages.create.call_count == 1
        assert (_pair_row(a, b).decision, _pair_row(a, b).decided_by) == ("different", "ai")

    def test_judge_cap_leaves_the_rest_for_the_next_run(self, claude, settings):
        settings.DEDUP_MAX_PAIRS_PER_RUN = 1
        client = claude(NOT_SAME_PAYLOAD)
        for city in ("Kretinga", "Palanga"):
            _grey(city=city)

        first = run_dedup()
        second = run_dedup()

        assert (first.ai_judged, first.waiting_for_ai) == (1, 1)
        assert (second.ai_judged, second.cached) == (1, 1)
        assert client.messages.create.call_count == 2

    def test_old_judgment_log_answer_is_reused_without_paying(self, claude):
        client = claude(NOT_SAME_PAYLOAD)
        a, b = _grey()
        JudgmentLog.objects.create(
            request_id="00000000-0000-0000-0000-000000000001",
            kind="dedup",
            subject_id=pair_key(a, b),
            question="same_property",
            question_type="noul",
            mode="off",
            decided_by="fallback",
            fallback_answer=True,
            jev_model="jev-1.14.0",
        )

        run_dedup()

        assert client.messages.create.call_count == 0
        assert ListingCluster.objects.get().method == ListingCluster.Method.AI
        assert JudgmentLog.objects.count() == 1  # read, never changed

    def test_project_of_identical_houses_is_ambiguous(self, no_ai):
        # One portal lists two identical houses of a project, the other one: either could be
        # "the same", so neither pair is clustered automatically.
        photos = (P1, P2, P3)
        a1 = _listing("domoplius")
        a2 = _listing("domoplius")
        b = _listing("skelbiu")
        for listing in (a1, a2, b):
            _photos(listing, *photos)

        report = run_dedup()

        assert ListingCluster.objects.count() == 0
        assert report.ambiguous == 2
        assert _pair_row(a1, b).signals["ambiguous"] is True
        assert _pair_row(a1, b).decision == "unsure"


# --- Two ads of one portal ---


def _realu_pair() -> tuple[Listing, Listing]:
    """The real realu.lt pair from a scan: one ad names the street, the other only the
    village; different source ids, area, rooms and year agree, prices 5 % apart."""
    common = {"city": "", "rooms": 3, "year_built": 1964}
    street = "Liepų g., Žibininkų k., Kretingos r. sav."
    village = "Žibininkų k., Kretingos r. sav."
    a = _listing(
        "realu",
        title="Parduodamas namas Liepų g., Žibininkų k., Kretingos r. sav.",
        address_raw=street,
        address_key=address_key(street),
        price=Decimal("95000"),
        area_sqm=Decimal("64.36"),
        **common,
    )
    b = _listing(
        "realu",
        title="Parduodamas namas Žibininkų k., Kretingos r. sav.",
        address_raw=village,
        address_key=address_key(village),
        price=Decimal("90000"),
        area_sqm=Decimal("64"),
        **common,
    )
    return a, b


def _repost(**kwargs) -> tuple[Listing, Listing]:
    """One house posted twice on one portal by two brokers, with the same photos."""
    fields = {"address_raw": "Liepų g. 5", "year_built": 1990, **kwargs}
    a, b = _listing("realu", **fields), _listing("realu", **fields)
    _photos(a, P1, P2, P3)
    _photos(b, P1, P2, P4)
    return a, b


@pytest.mark.django_db
class TestSamePortal:
    def test_the_realu_case_ends_unsure_for_the_owner(self, no_ai):
        a, b = _realu_pair()

        report = run_dedup()

        assert ListingCluster.objects.count() == 0
        row = _pair_row(a, b)
        assert (row.decision, row.decided_by) == ("unsure", "fuzzy")
        assert row.signals["same_source"] == {
            "strong": False,
            "reason": "no_photos",
            "label": row.signals["same_source"]["label"],
        }
        assert row.signals["candidate"] == ["city_price_area"]
        assert (report.same_source_unsure, report.unsure) == (1, 1)

    def test_one_portal_never_reaches_the_judge(self, claude):
        client = claude(COMPARE_PAYLOAD)
        a, b = _realu_pair()

        report = run_dedup()

        assert client.messages.create.call_count == 0
        assert (report.ai_judged, report.waiting_for_ai) == (0, 0)
        assert _pair_row(a, b).decision == "unsure"
        assert ListingCluster.objects.count() == 0

    def test_a_repost_with_the_same_photos_merges(self, no_ai):
        a, b = _repost()

        report = run_dedup()

        cluster = ListingCluster.objects.get()
        assert set(cluster.listings.all()) == {a, b}
        assert cluster.method == ListingCluster.Method.FUZZY
        row = _pair_row(a, b)
        assert (row.decision, row.decided_by) == ("same", "fuzzy")
        assert row.signals["same_source"]["strong"] is True
        assert (report.same_source_same, report.clusters_created) == (1, 1)

    def test_a_development_with_shared_renders_never_merges(self, no_ai):
        houses = [_listing("realu", address_raw="Liepų g.", year_built=2025) for _ in range(3)]
        for house in houses:
            _photos(house, P1, P2, P3)

        report = run_dedup()

        assert ListingCluster.objects.count() == 0
        rows = DedupPair.objects.all()
        assert len(rows) == 3
        assert {r.decision for r in rows} == {"unsure"}
        assert {r.signals["same_source"]["reason"] for r in rows} == {"photos_elsewhere"}
        assert report.same_source_unsure == 3

    def test_new_construction_with_the_same_photos_is_unsure(self, no_ai):
        a, b = _repost(is_new_construction=True)

        run_dedup()

        assert ListingCluster.objects.count() == 0
        assert _pair_row(a, b).signals["same_source"]["reason"] == "new_construction"

    def test_a_house_number_veto_is_different(self, no_ai):
        a = _listing("realu", address_raw="Liepų g. 5")
        b = _listing("realu", address_raw="Liepų g. 7")

        run_dedup()

        assert _pair_row(a, b).decision == "different"

    def test_an_unsure_pair_waits_without_being_rewritten(self, no_ai):
        a, b = _realu_pair()
        run_dedup()
        before = _pair_row(a, b).updated_at

        report = run_dedup()

        assert report.cached == 1
        assert _pair_row(a, b).updated_at == before

    def test_the_owner_queue_cap_defers_the_rest(self, no_ai, settings):
        settings.DEDUP_MAX_SAME_SOURCE_UNSURE_PER_RUN = 1
        for city in ("Kretinga", "Palanga"):
            _listing("realu", city=city)
            _listing("realu", city=city)

        first = run_dedup()
        second = run_dedup()

        assert (first.same_source_unsure, first.same_source_deferred) == (1, 1)
        assert (second.same_source_unsure, second.cached) == (1, 1)
        assert DedupPair.objects.filter(decision="unsure").count() == 2

    def test_cross_portal_pairs_use_the_judge_cap_first(self, claude, settings):
        settings.DEDUP_MAX_PAIRS_PER_RUN = 1
        client = claude(NOT_SAME_PAYLOAD)
        same_portal = [_listing("aruodas") for _ in range(3)]
        a, b = _listing("domoplius", city="Palanga"), _listing("skelbiu", city="Palanga")

        report = run_dedup()

        assert client.messages.create.call_count == 1
        assert (report.ai_judged, report.waiting_for_ai) == (1, 0)
        assert _pair_row(a, b).decided_by == "ai"
        assert report.same_source_unsure == 3
        assert all(_pair_row(x, y).decided_by == "fuzzy" for x, y in [same_portal[:2]])

    def test_the_owner_can_merge_two_ads_of_one_portal(self, no_ai):
        a, b = _realu_pair()

        cluster = decide(a, b, "same").cluster
        run_dedup()

        assert set(ListingCluster.objects.get(pk=cluster.pk).listings.all()) == {a, b}


@pytest.mark.django_db
class TestSamePortalMergeGuard:
    """An automatic merge may hold two active ads of one portal only when that very pair was
    judged the same; otherwise it is two houses matched to one ad elsewhere."""

    def test_two_ads_of_one_portal_judged_same_may_share_a_cluster(self):
        a = _listing("realu", address_raw="Liepų g. 5")
        b = _listing("realu", address_raw="Liepų g. 5")
        x = _listing("skelbiu", address_raw="Liepų g. 5")
        _cluster(a, x)
        DedupPair.objects.create(
            listing_a=a, listing_b=b, content_key="k", decision="same", decided_by="fuzzy"
        )

        outcome, cluster, conflict = file_same(b, x, _match())

        assert (outcome, conflict) == ("joined", None)
        assert set(cluster.listings.all()) == {a, b, x}

    def test_two_ads_of_one_portal_not_judged_same_are_blocked(self):
        a = _listing("realu", address_raw="Liepų g. 5")
        b = _listing("realu", address_raw="Liepų g. 5")
        x = _listing("skelbiu", address_raw="Liepų g. 5")
        _cluster(a, x)

        outcome, _, conflict = file_same(b, x, _match())

        assert outcome == "blocked"
        assert conflict.reason == "same_source"

    def test_an_unsure_pair_of_one_portal_still_blocks(self):
        a = _listing("realu", address_raw="Liepų g. 5")
        b = _listing("realu", address_raw="Liepų g. 5")
        x = _listing("skelbiu", address_raw="Liepų g. 5")
        _cluster(a, x)
        DedupPair.objects.create(
            listing_a=a, listing_b=b, content_key="k", decision="unsure", decided_by="manual"
        )

        assert file_same(b, x, _match())[0] == "blocked"


def _match() -> Match:
    return Match(ListingCluster.Method.FUZZY, 0.9, "r", {})


# --- The pair cache ---


@pytest.mark.django_db
class TestPairCache:
    def test_fuzzy_verdict_is_reused(self, no_ai):
        a = _listing("domoplius", address_raw="Vilniaus g. 12")
        b = _listing("skelbiu", address_raw="Vilniaus g. 14")
        run_dedup()
        before = _pair_row(a, b).updated_at

        report = run_dedup()

        assert report.cached == 1
        assert _pair_row(a, b).updated_at == before

    def test_changed_content_is_scored_again(self, no_ai):
        a = _listing("domoplius", address_raw="Vilniaus g. 12")
        b = _listing("skelbiu", address_raw="Vilniaus g. 14")
        run_dedup()

        Listing.objects.filter(pk=b.pk).update(content_hash="edited", address_raw="Vilniaus g. 12")
        report = run_dedup()

        assert report.cached == 0
        assert _pair_row(a, b).decision == "same"

    def test_backfilled_address_key_is_scored_again(self, no_ai):
        a, b = _grey()
        run_dedup()
        assert _pair_row(a, b).decision == "unsure"

        Listing.objects.filter(pk__in=[a.pk, b.pk]).update(address_key="kretinga|vilniaus|12")
        run_dedup()

        assert _pair_row(a, b).decision == "same"

    def test_photos_hashed_later_are_scored_again(self, no_ai):
        a, b = _grey()
        run_dedup()
        assert _pair_row(a, b).decision == "unsure"

        _photos(a, P1, P2, P3)
        _photos(b, P1, P2, P4)
        run_dedup()

        assert _pair_row(a, b).decision == "same"
        assert ListingCluster.objects.get().signals["signals"]["photo"]["matches"] == 2

    def test_unsure_without_ai_is_sent_to_the_judge_once_a_key_is_set(self, no_ai, settings):
        a, b = _grey()
        run_dedup()

        settings.ANTHROPIC_API_KEY = "test-key"
        client = make_client(make_response(COMPARE_PAYLOAD))
        with patch("apps.classifier.dedup.get_client", return_value=client):
            run_dedup()

        assert client.messages.create.call_count == 1
        assert _pair_row(a, b).decided_by == "ai"

    def test_rescore_ignores_cached_fuzzy_verdicts(self, no_ai, settings):
        a, b = _grey()
        run_dedup()
        assert _pair_row(a, b).decision == "unsure"

        # A permissive threshold makes the same pair "different" once rescored.
        settings.DEDUP_AUTO_DIFFERENT = 0.99
        assert run_dedup().cached == 0  # unsure is never cached
        assert _pair_row(a, b).decision == "different"
        settings.DEDUP_AUTO_DIFFERENT = 0.5
        assert run_dedup().cached == 1
        assert run_dedup(rescore=True).cached == 0
        assert _pair_row(a, b).decision == "unsure"


# --- Manual verdicts ---


@pytest.mark.django_db
class TestManualVerdicts:
    def test_manual_different_keeps_a_clear_duplicate_apart(self, no_ai):
        a, b = _duplicate()
        decide(a, b, "different")

        report = run_dedup()

        assert ListingCluster.objects.count() == 0
        assert report.manual == 1
        row = _pair_row(a, b)
        assert (row.decision, row.decided_by) == ("different", "manual")

    def test_manual_different_unlinks_from_the_shared_cluster(self, no_ai):
        a, b = _duplicate()
        run_dedup()
        cluster = ListingCluster.objects.get()

        returned = decide(a, b, "different").cluster

        assert returned == cluster
        assert list(cluster.listings.all()) == [a]
        assert ListingCluster.objects.filter(pk=cluster.pk).exists()  # never deleted
        run_dedup()
        assert list(ListingCluster.objects.get(pk=cluster.pk).listings.all()) == [a]

    def test_manual_same_clusters_even_a_vetoed_pair(self, no_ai):
        a = _listing("domoplius", address_raw="Vilniaus g. 12")
        b = _listing("skelbiu", address_raw="Vilniaus g. 12A")

        cluster = decide(a, b, "same").cluster
        run_dedup()

        assert cluster.method == ListingCluster.Method.MANUAL
        assert cluster.confidence == 1.0
        assert set(ListingCluster.objects.get().listings.all()) == {a, b}
        assert _pair_row(a, b).decided_by == "manual"

    def test_manual_same_overrides_an_earlier_manual_different(self, no_ai):
        a, b = _grey()
        decide(a, b, "different")

        result = decide(b, a, "same")

        assert result.pair.decision == "same"
        assert DedupPair.objects.count() == 1
        assert set(result.cluster.listings.all()) == {a, b}

    def test_manual_separation_is_transitive(self, no_ai):
        # The owner says a and b differ. c is the same as a, and the scorer finds b the same
        # as c: b must still not join the cluster of a and c.
        a = _listing("domoplius", address_raw="Vilniaus g. 12")
        c = _listing("aruodas", address_raw="Vilniaus g. 12")
        b = _listing("skelbiu", address_raw="Vilniaus g. 12")
        decide(a, b, "different")

        report = run_dedup()

        cluster = ListingCluster.objects.get()
        assert set(cluster.listings.all()) == {a, c}
        assert report.blocked == 1
        assert _pair_row(b, c).decision == "same"  # the verdict stands, the merge does not

    def test_manual_same_that_would_join_a_separated_pair_is_refused(self, no_ai):
        a, b, c = _listing("domoplius"), _listing("skelbiu"), _listing("aruodas")
        decide(a, b, "different")
        decide(a, c, "same")

        with pytest.raises(ManualConflict) as caught:
            decide(c, b, "same")

        assert caught.value.conflict.reason == "manual"
        assert not DedupPair.objects.filter(
            listing_a=min(b, c, key=lambda x: x.pk), listing_b=max(b, c, key=lambda x: x.pk)
        ).exists()  # rolled back
        assert set(ListingCluster.objects.get().listings.all()) == {a, c}

    def test_a_listing_cannot_be_compared_with_itself(self):
        a = _listing()
        with pytest.raises(ValueError):
            decide(a, a, "same")

    def test_removing_a_member_keeps_it_out(self, no_ai):
        a = _listing("domoplius", address_raw="Vilniaus g. 12")
        b = _listing("skelbiu", address_raw="Vilniaus g. 12")
        c = _listing("aruodas", address_raw="Vilniaus g. 12")
        run_dedup()
        cluster = ListingCluster.objects.get()
        assert cluster.listings.count() == 3

        remove_from_cluster(cluster, c)
        run_dedup()

        assert set(ListingCluster.objects.get().listings.all()) == {a, b}
        assert _pair_row(a, c).decided_by == "manual"
        assert _pair_row(b, c).decision == "different"

    def test_removing_a_listing_that_is_not_a_member(self):
        a, b = _grey()
        cluster = _cluster(a)
        with pytest.raises(ValueError):
            remove_from_cluster(cluster, b)

    def test_a_run_never_overwrites_a_manual_row(self, no_ai):
        a, b = _duplicate()
        row = decide(a, b, "different").pair
        Listing.objects.filter(pk=a.pk).update(content_hash="changed")

        run_dedup(rescore=True)

        assert DedupPair.objects.get(pk=row.pk).decided_by == "manual"


# --- Undo: a pair back to "unsure" ---


def _members_of(cluster: ListingCluster) -> set[Listing]:
    return set(ListingCluster.objects.get(pk=cluster.pk).listings.all())


@pytest.mark.django_db
class TestUndo:
    def test_undoing_a_same_that_created_a_group_leaves_no_group(self, no_ai):
        a, b = _grey()
        run_dedup()
        cluster = decide(a, b, "same").cluster

        result = decide(a, b, "unsure")

        assert _members_of(cluster) == set()
        assert ListingCluster.objects.filter(pk=cluster.pk).exists()  # nothing is deleted
        assert result.cluster is None
        row = _pair_row(a, b)
        assert (row.decision, row.decided_by) == ("unsure", "manual")
        assert row.signals["undo"] == {"from": "same", "regrouped": "restored"}
        assert [(h["decision"], h["decided_by"]) for h in row.signals["history"]] == [
            ("unsure", "fuzzy"),
            ("same", "manual"),
        ]
        assert 0.5 < row.signals["history"][0]["score"] < 1  # the fuzzy score is kept
        assert row.signals["history"][0]["signals"]["verdict"] == "grey"

    def test_a_run_leaves_an_undone_pair_to_the_owner(self, claude):
        client = claude(COMPARE_PAYLOAD)
        a, b = _grey()
        decide(a, b, "same")
        decide(a, b, "unsure")

        report = run_dedup()

        assert client.messages.create.call_count == 0
        assert report.manual == 1
        assert not ListingCluster.objects.filter(listings=a).filter(listings=b).exists()
        assert _pair_row(a, b).decision == "unsure"

    def test_undoing_a_same_that_joined_a_group_takes_the_newcomer_out(self, no_ai):
        a, b = _duplicate()
        run_dedup()
        cluster = ListingCluster.objects.get()
        newcomer = _listing("aruodas", city="Palanga", price=Decimal("90000"))
        decide(a, newcomer, "same")
        assert _members_of(cluster) == {a, b, newcomer}

        result = decide(newcomer, a, "unsure")

        assert _members_of(cluster) == {a, b}
        assert result.cluster == cluster
        cluster.refresh_from_db()
        assert cluster.method == ListingCluster.Method.FUZZY  # the match before the verdict
        assert cluster.canonical in (a, b)

    def test_undoing_a_same_that_merged_two_groups_splits_them_again(self):
        a = _listing("domoplius", city="Kretinga")
        x = _listing("aruodas", city="Palanga")
        b = _listing("skelbiu", city="Klaipėda")
        y = _listing("alio", city="Šiauliai")
        older = _cluster(a, x, method=ListingCluster.Method.FUZZY, confidence=0.9)
        newer = _cluster(b, y, method=ListingCluster.Method.AI, confidence=0.8)
        decide(a, b, "same")
        assert not ListingCluster.objects.filter(pk=newer.pk).exists()

        result = decide(a, b, "unsure")

        assert _members_of(older) == {a, x}
        recreated = ListingCluster.objects.exclude(pk=older.pk).get(listings=b)
        assert set(recreated.listings.all()) == {b, y}
        assert (recreated.method, recreated.confidence) == (ListingCluster.Method.AI, 0.8)
        assert recreated.canonical in (b, y)
        assert {c.pk for c in result.clusters} == {older.pk, recreated.pk}

    def test_an_ad_that_joined_later_stays_where_it_is(self):
        a, b = _listing("domoplius"), _listing("skelbiu")
        cluster = decide(a, b, "same").cluster
        later = _listing("aruodas", city="Palanga")
        cluster.listings.add(later)  # a later run added it through another pair

        decide(a, b, "unsure")

        assert _members_of(cluster) == {later}

    def test_undo_when_the_group_was_split_since(self):
        a, b = _listing("domoplius"), _listing("skelbiu")
        cluster = decide(a, b, "same").cluster
        cluster.listings.remove(b)

        result = decide(a, b, "unsure")

        assert _members_of(cluster) == {a}
        assert _pair_row(a, b).signals["undo"]["regrouped"] == "already_split"
        assert result.cluster == cluster

    def test_undoing_a_different_puts_the_ad_back_and_lifts_the_block(self, no_ai):
        a, b = _duplicate()
        run_dedup()
        cluster = ListingCluster.objects.get()
        decide(a, b, "different")
        assert _members_of(cluster) == {a}

        result = decide(a, b, "unsure")
        run_dedup()

        assert _members_of(cluster) == {a, b}
        assert result.cluster == cluster
        assert not DedupPair.objects.filter(decided_by="manual", decision="different").exists()
        assert _pair_row(a, b).signals["undo"] == {"from": "different", "regrouped": "restored"}

    def test_undoing_a_different_without_a_group_only_lifts_the_block(self, no_ai):
        a, b = _duplicate()
        decide(a, b, "different")

        result = decide(a, b, "unsure")
        decide(a, b, "same")  # the pair can be decided again

        assert result.cluster is None
        assert _pair_row(a, b).decision == "same"
        assert ListingCluster.objects.get().listings.count() == 2

    def test_undoing_one_of_several_removals_keeps_the_ad_out(self, no_ai):
        a = _listing("domoplius", address_raw="Vilniaus g. 12")
        b = _listing("skelbiu", address_raw="Vilniaus g. 12")
        c = _listing("aruodas", address_raw="Vilniaus g. 12")
        run_dedup()
        cluster = ListingCluster.objects.get()
        remove_from_cluster(cluster, c)

        decide(a, c, "unsure")

        assert _members_of(cluster) == {a, b}  # b and c are still marked different
        assert _pair_row(a, c).signals["undo"]["regrouped"] == "blocked"
        assert _pair_row(b, c).decision == "different"

    def test_undoing_an_automatic_verdict_only_moves_it_to_the_owner(self, no_ai):
        a, b = _duplicate()
        run_dedup()
        cluster = ListingCluster.objects.get()

        result = decide(a, b, "unsure")

        assert _members_of(cluster) == {a, b}
        assert result.cluster == cluster
        row = _pair_row(a, b)
        assert (row.decision, row.decided_by) == ("unsure", "manual")
        assert row.signals["undo"] == {"from": "same", "regrouped": "nothing"}
        assert row.signals["history"][-1]["signals"]["verdict"] == "same"

    def test_undo_of_a_pair_never_seen_records_it_for_the_owner(self):
        a, b = _listing("domoplius"), _listing("skelbiu", city="Palanga")

        decide(a, b, "unsure")

        row = _pair_row(a, b)
        assert (row.decision, row.decided_by, row.signals["history"]) == ("unsure", "manual", [])
        assert row.signals["undo"] == {"from": None, "regrouped": "nothing"}

    def test_same_then_undo_twice_keeps_every_step(self):
        a, b = _listing("domoplius"), _listing("skelbiu")
        decide(a, b, "same")
        decide(a, b, "unsure")
        decide(a, b, "different")
        decide(a, b, "unsure")

        history = _pair_row(a, b).signals["history"]
        assert [h["decision"] for h in history] == ["same", "unsure", "different"]
        assert all(h["decided_by"] == "manual" and h["at"] for h in history)
        assert DedupPair.objects.count() == 1


@pytest.mark.django_db
class TestReattach:
    """An ad taken out of a group of three or more can be put back with one "same"."""

    def _group_of_three(self):
        a = _listing("domoplius", address_raw="Vilniaus g. 12")
        b = _listing("skelbiu", address_raw="Vilniaus g. 12")
        c = _listing("aruodas", address_raw="Vilniaus g. 12")
        run_dedup()
        cluster = ListingCluster.objects.get()
        remove_from_cluster(cluster, c)
        return a, b, c, cluster

    def test_same_with_a_member_puts_it_back(self, no_ai):
        a, b, c, cluster = self._group_of_three()

        result = decide(a, c, "same")
        run_dedup()

        assert _members_of(cluster) == {a, b, c}
        assert result.cluster == cluster
        row = _pair_row(b, c)
        assert (row.decision, row.decided_by) == ("same", "manual")
        assert row.signals["lifted_by"] == [a.pk, c.pk]
        assert [h["decision"] for h in row.signals["history"]] == ["same", "different"]

    def test_the_old_ui_loop_still_works(self, no_ai):
        a, b, c, cluster = self._group_of_three()

        for member in (a, b):
            decide(member, c, "same")

        assert _members_of(cluster) == {a, b, c}

    def test_undoing_the_reattach_takes_it_out_again(self, no_ai):
        a, b, c, cluster = self._group_of_three()
        decide(a, c, "same")

        decide(a, c, "unsure")
        run_dedup()

        assert _members_of(cluster) == {a, b}
        row = _pair_row(b, c)
        assert (row.decision, row.decided_by) == ("different", "manual")
        assert row.signals["removed"] == c.pk

    def test_an_explicit_different_still_refuses(self, no_ai):
        a, b, c, cluster = self._group_of_three()
        decide(b, c, "different")  # the owner compared b and c themselves

        with pytest.raises(ManualConflict):
            decide(a, c, "same")

        assert _members_of(cluster) == {a, b}
        assert _pair_row(a, c).decision == "different"  # rolled back

    def test_a_removal_from_another_group_is_not_lifted(self, no_ai):
        a, b, c, cluster = self._group_of_three()
        d = _listing("alio", city="Palanga")
        other = _cluster(c, d)

        with pytest.raises(ManualConflict):
            decide(d, a, "same")  # would bring c next to b, which it was removed from

        assert _members_of(other) == {c, d}


# --- Clusters ---


@pytest.mark.django_db
class TestClusters:
    def test_two_clusters_merge_into_the_older_one(self, no_ai):
        a, b = _duplicate()
        x = _listing("aruodas", city="Palanga")
        y = _listing("alio", city="Klaipeda")
        older = _cluster(a, x)
        newer = _cluster(b, y)

        report = run_dedup()

        assert list(ListingCluster.objects.values_list("pk", flat=True)) == [older.pk]
        assert set(ListingCluster.objects.get().listings.all()) == {a, b, x, y}
        assert report.clusters_merged == 1
        assert not ListingCluster.objects.filter(pk=newer.pk).exists()  # emptied first

    def test_a_listing_joins_its_partners_cluster(self, no_ai):
        a, b = _duplicate()
        cluster = _cluster(a, confidence=0.5, method=ListingCluster.Method.AI)

        report = run_dedup()

        assert set(ListingCluster.objects.get(pk=cluster.pk).listings.all()) == {a, b}
        assert report.clusters_joined == 1
        cluster.refresh_from_db()
        assert cluster.method == ListingCluster.Method.FUZZY  # the stronger match describes it

    def test_an_ad_without_a_number_cannot_chain_12_and_14(self, no_ai):
        twelve = _listing("domoplius", address_raw="Vilniaus g. 12")
        bare = _listing("skelbiu", address_raw="Vilniaus g.")
        fourteen = _listing("aruodas", address_raw="Vilniaus g. 14")
        _photos(twelve, P1, P2)
        _photos(bare, P1, P2, P3, P4)
        _photos(fourteen, P3, P4)

        report = run_dedup()

        cluster = ListingCluster.objects.get()
        assert set(cluster.listings.all()) == {twelve, bare}
        assert report.blocked == 1
        assert _pair_row(twelve, fourteen).decision == "different"

    def test_canonical_prefers_active_then_photos_then_completeness_then_source(self, settings):
        settings.DEDUP_SOURCE_PRIORITY = ["aruodas", "domoplius", "skelbiu"]
        inactive = _listing("aruodas", is_active=False, photo_urls=["u"] * 9)
        few = _listing("skelbiu", photo_urls=["u"])
        many = _listing("skelbiu", photo_urls=["u", "u"], description="")
        cluster = _cluster(inactive, few, many)
        assert repick_canonical(cluster) == many

        complete = _listing("skelbiu", photo_urls=["u", "u"], description="Namas", year_built=2024)
        cluster.listings.add(complete)
        assert repick_canonical(cluster) == complete

        preferred = _listing("aruodas", photo_urls=["u", "u"], description="Namas", year_built=2024)
        cluster.listings.add(preferred)
        assert repick_canonical(cluster) == preferred
        cluster.refresh_from_db()
        assert cluster.canonical == preferred

    def test_an_empty_cluster_has_no_canonical(self):
        cluster = _cluster()
        assert repick_canonical(cluster) is None

    def test_each_run_repicks_when_the_canonical_goes_inactive(self, no_ai):
        a, b = _duplicate()
        cluster = _cluster(a, b)
        cluster.canonical = a
        cluster.save()
        Listing.objects.filter(pk=a.pk).update(is_active=False)

        run_dedup()

        cluster.refresh_from_db()
        assert cluster.canonical == b


# --- The owner's marks when listings become one property ---

_SPREAD = ("is_favourite", "note", "stage", "stage_changed_at", "viewing_at", "remind_at")


def _mark(listing: Listing, at: datetime | None = None, **change) -> None:
    change = {"is_favourite": None, "note": None, "seen": None, **change}
    apply_mark(listing, now=at or timezone.now(), **change)


def _mark_of(listing: Listing) -> ListingMark:
    """The listing's mark row, or an empty unsaved one: a missing row reads as no mark."""
    return ListingMark.objects.filter(listing=listing).first() or ListingMark()


def _carried(listing: Listing) -> tuple:
    mark = _mark_of(listing)
    return tuple(getattr(mark, f) for f in (*_SPREAD, "hidden_at", "seen_at"))


@pytest.mark.django_db
class TestMergeReconcilesMarks:
    """When dedup joins listings into one property, every listing gets the property's folded
    mark (personal.marks.fold_marks), so the feed's SQL filters ("any listing") and the card
    (the fold) cannot disagree. A merge only spreads values: it never clears one."""

    def test_a_new_cluster_gives_both_listings_the_property_mark(self):
        a, b = _duplicate()
        old = timezone.now() - timedelta(days=5)
        viewing = timezone.now() + timedelta(days=1)
        _mark(a, old, note="Šlapias rūsys", stage="rejected", seen=True)
        _mark(b, note="Skambinau", stage="viewing_planned", is_favourite=True, viewing_at=viewing)
        _mark(b, remind_at=date(2026, 12, 3), hidden=True)

        assert file_same(a, b, _match())[0] == "created"

        assert _carried(a) == _carried(b)
        mark = _mark_of(a)
        assert mark.note == "Skambinau\n\nŠlapias rūsys"
        assert (mark.stage, mark.viewing_at, mark.is_favourite) == (
            "viewing_planned",
            viewing,
            True,
        )
        assert mark.remind_at == date(2026, 12, 3)
        assert mark.hidden_at is not None
        assert mark.seen_at == old == _mark_of(b).seen_at  # a's, the only one
        assert mark.favourited_at is not None

    def test_a_merge_never_clears_a_stage_some_listing_has(self):
        a, b = _duplicate()
        old = timezone.now() - timedelta(days=5)
        _mark(a, old, stage="rejected")
        _mark(b, old, stage="call")
        _mark(b, stage="")  # cleared later: the latest stage change is a clear

        file_same(a, b, _match())

        assert _mark_of(a).stage == "rejected"
        assert _mark_of(b).stage == "rejected"

    def test_an_ad_joining_a_marked_property_takes_its_mark(self):
        a, b = _duplicate()
        x = _listing("aruodas", address_raw="Vilniaus g. 12")
        _cluster(a, x)
        _mark(a, stage="negotiating", note="Derybos dėl kainos")
        _mark(x, stage="negotiating", note="Derybos dėl kainos")

        assert file_same(b, a, _match())[0] == "joined"

        assert _mark_of(b).stage == "negotiating"
        assert _mark_of(b).note == "Derybos dėl kainos"
        assert _carried(a) == _carried(b) == _carried(x)

    def test_unmarked_listings_get_no_mark_rows(self):
        a, b = _duplicate()

        file_same(a, b, _match())

        assert not ListingMark.objects.exists()

    def test_the_run_and_an_owner_same_reconcile_too(self, no_ai):
        a, b = _duplicate()
        _mark(a, stage="call")
        run_dedup()
        assert _mark_of(b).stage == "call"

        x = _listing("aruodas", city="Palanga")
        _mark(x, is_favourite=True)
        decide(x, a, "same")
        assert {_mark_of(m).is_favourite for m in (a, b, x)} == {True}
        assert {_mark_of(m).stage for m in (a, b, x)} == {"call"}

    def test_an_ad_put_back_by_undo_takes_the_property_mark(self):
        a, b = _duplicate()
        decide(a, b, "same")
        decide(a, b, "different")
        _mark(a, stage="viewed")

        decide(a, b, "unsure")  # undo: b goes back into the group

        assert _mark_of(b).stage == "viewed"


# --- The judge: Jev and Claude in the grey band ---


class FakeJev:
    """Stands in for the TypeSafe client: answers every same_property question with P(same)."""

    def __init__(self, probability):
        self.probability = probability
        self.calls = []

    def system_one(self, *, state, questions, model, timeout):
        self.calls.append({"state": state, "questions": questions})
        return {
            "model": model,
            "answers": {"same_property": {"type": "noul", "noul": self.probability}},
            "usage": {"input_tokens": 10, "output_tokens": 1},
        }


@pytest.fixture
def jev_on(settings, monkeypatch):
    settings.JEV_MODE = "on"
    settings.JEV_MODEL = "jev-1.14.0"
    settings.JEV_DEFAULT_THRESHOLD = {"yes": 0.90, "no": 0.10, "min_probability": 0.90}
    settings.JEV_THRESHOLDS = {"same_property": {"yes": 0.8, "no": 0.2}}

    def install(probability):
        fake = FakeJev(probability)
        monkeypatch.setattr(judge, "get_default_client", lambda: fake)
        return fake

    return install


@pytest.mark.django_db
class TestJevInTheGreyBand:
    def test_confident_jev_yes_decides_without_claude(self, claude, jev_on):
        fake = jev_on(0.95)
        client = claude(NOT_SAME_PAYLOAD)
        a, b = _grey()

        run_dedup()

        assert client.messages.create.call_count == 0
        assert len(fake.calls) == 1
        assert ListingCluster.objects.get().confidence == pytest.approx(0.95)
        assert _pair_row(a, b).signals["ai"]["decided_by"] == "jev"

    def test_confident_jev_no_decides_without_claude(self, claude, jev_on):
        jev_on(0.05)
        client = claude(COMPARE_PAYLOAD)
        _grey()

        run_dedup()

        assert client.messages.create.call_count == 0
        assert ListingCluster.objects.count() == 0

    @pytest.mark.parametrize("probability", [0.21, 0.5, 0.79])
    def test_inside_the_jev_band_claude_decides(self, claude, jev_on, probability):
        jev_on(probability)
        client = claude(NOT_SAME_PAYLOAD)
        _grey()

        run_dedup()

        assert client.messages.create.call_count == 1
        assert client.messages.create.call_args.kwargs["model"] == django_settings.CLAUDE_FAST_MODEL

    def test_jev_sees_both_listings_and_no_contact_data(self, claude, jev_on):
        fake = jev_on(0.95)
        claude(COMPARE_PAYLOAD)
        _listing("domoplius", title="Namas A", description="Skambinti +37061234567")
        _listing("skelbiu", title="Namas B")

        run_dedup()

        state = fake.calls[0]["state"]
        assert {state["a"]["title"], state["b"]["title"]} == {"Namas A", "Namas B"}
        assert "61234567" not in str(state)

    def test_jev_failure_falls_back_to_claude(self, claude, settings, monkeypatch):
        settings.JEV_MODE = "on"

        class Broken:
            def system_one(self, **_):
                raise ConnectionError("down")

        monkeypatch.setattr(judge, "get_default_client", lambda: Broken())
        claude(COMPARE_PAYLOAD)
        _grey()

        run_dedup()

        assert ListingCluster.objects.count() == 1


@pytest.mark.django_db
class TestComparePair:
    @patch("apps.classifier.dedup.get_client")
    def test_uses_fast_model_structured_output(self, mock_get_client, settings):
        settings.CLAUDE_FAST_MODEL = "claude-test-fast"
        client = make_client(make_response(COMPARE_PAYLOAD))
        mock_get_client.return_value = client
        a, b = _grey()

        assert compare_pair(a, b)["is_same"] is True
        kwargs = client.messages.create.call_args.kwargs
        assert kwargs["model"] == "claude-test-fast"
        assert kwargs["output_config"]["format"]["schema"]["additionalProperties"] is False

    @patch("apps.classifier.dedup.get_client")
    def test_truncated_response_raises(self, mock_get_client):
        mock_get_client.return_value = make_client(
            make_response(COMPARE_PAYLOAD, stop_reason="max_tokens")
        )
        a, b = _grey()
        with pytest.raises(llm.TruncatedOutputError):
            compare_pair(a, b)

    @patch("apps.classifier.dedup.get_client")
    def test_out_of_range_confidence_raises(self, mock_get_client):
        mock_get_client.return_value = make_client(
            make_response({**COMPARE_PAYLOAD, "confidence": 4})
        )
        a, b = _grey()
        with pytest.raises(llm.InvalidOutputError):
            compare_pair(a, b)

    def test_missing_api_key_fails_loudly(self, settings):
        settings.ANTHROPIC_API_KEY = ""
        a, b = _grey()
        with pytest.raises(ValueError, match="ANTHROPIC_API_KEY"):
            compare_pair(a, b)


class TestSettingsDefaults:
    def test_pair_cap_defaults_to_200(self):
        assert django_settings.DEDUP_MAX_PAIRS_PER_RUN == 200

    def test_grey_band_defaults_to_0_2_through_0_8(self):
        threshold = judge.threshold_for("same_property")
        assert (threshold.no, threshold.yes) == (0.2, 0.8)

    def test_fuzzy_thresholds(self):
        assert (django_settings.DEDUP_AUTO_SAME, django_settings.DEDUP_AUTO_DIFFERENT) == (
            0.8,
            0.5,
        )
