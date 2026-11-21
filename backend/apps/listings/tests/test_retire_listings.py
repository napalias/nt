"""`manage.py retire_listings`: switch off, never delete, the ads no scan sights any more.

The costly mistake is switching off live ads, so every guard has a test: required arguments,
a registry source, no future date, the dry run writes nothing, and only active ads of the
named source (and type) last sighted before the date are touched.
"""

import io
import itertools
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from django.contrib.gis.geos import Point
from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils import timezone
from model_bakery import baker

from apps.classifier.models import ListingCluster
from apps.listings.models import Listing, PriceChange
from apps.personal.models import ListingMark

pytestmark = pytest.mark.django_db

_ids = itertools.count(1)
VILNIUS = ZoneInfo("Europe/Vilnius")
CUTOFF = "2026-06-01"


def _ad(seen: datetime, source: str = "domoplius", **kwargs) -> Listing:
    n = next(_ids)
    fields = {
        "source": source,
        "source_id": f"rt-{n}",
        "source_url": f"https://{source}.lt/skelbimai/rt-{n}.html",
        "title": f"Namas {n}",
        "property_type": "house",
        "is_active": True,
        "last_seen_at": seen,
        "location": Point(21.2420, 55.8835, srid=4326),
        "address_raw": "Kretinga",
    }
    fields.update(kwargs)
    return baker.make(Listing, **fields)


def _at(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=VILNIUS)


def _retire(*args: str) -> str:
    out = io.StringIO()
    call_command("retire_listings", *args, stdout=out)
    return out.getvalue()


def _fresh(listing: Listing) -> Listing:
    return Listing.objects.get(pk=listing.pk)


class TestArguments:
    def test_source_is_required(self):
        with pytest.raises(CommandError, match="--source"):
            _retire("--not-seen-since", CUTOFF)

    def test_the_date_is_required(self):
        with pytest.raises(CommandError, match="--not-seen-since"):
            _retire("--source", "domoplius")

    def test_an_unknown_source_is_refused(self):
        old = _ad(_at("2026-01-01T10:00"), source="nosuchsite")
        with pytest.raises(CommandError, match="Unknown source 'nosuchsite'"):
            _retire("--source", "nosuchsite", "--not-seen-since", CUTOFF)
        assert _fresh(old).is_active is True

    def test_a_gov_source_is_refused(self):
        with pytest.raises(CommandError, match="not a listing source"):
            _retire("--source", "infostatyba", "--not-seen-since", CUTOFF)

    def test_a_date_in_the_future_is_refused(self):
        ad = _ad(_at("2026-01-01T10:00"))
        tomorrow = (timezone.localdate() + timedelta(days=1)).isoformat()
        with pytest.raises(CommandError, match="in the future"):
            _retire("--source", "domoplius", "--not-seen-since", tomorrow)
        later = (timezone.now() + timedelta(hours=1)).isoformat()
        with pytest.raises(CommandError, match="in the future"):
            _retire("--source", "domoplius", "--not-seen-since", later)
        assert _fresh(ad).is_active is True

    @pytest.mark.parametrize("value", ["yesterday", "2026-13-01", "2026-02-30", "01/06/2026", ""])
    def test_a_date_that_is_not_iso_is_refused(self, value):
        with pytest.raises(CommandError, match="not a valid date|not an ISO date"):
            _retire("--source", "domoplius", "--not-seen-since", value)

    def test_an_unknown_property_type_is_refused(self):
        with pytest.raises(CommandError, match="property-type"):
            _retire("--source", "domoplius", "--not-seen-since", CUTOFF, "--property-type", "x")


class TestWhatIsSwitchedOff:
    def test_only_active_ads_of_the_source_last_seen_before_the_date(self):
        old = _ad(_at("2026-03-01T10:00"))
        just_before = _ad(_at("2026-05-31T23:59"))
        on_the_day = _ad(_at("2026-06-01T00:00"))
        recent = _ad(_at("2026-06-20T08:00"))
        other_source = _ad(_at("2026-03-01T10:00"), source="skelbiu")
        already_off = _ad(
            _at("2026-03-01T10:00"),
            is_active=False,
            inactive_reason=Listing.InactiveReason.GONE,
            inactive_since=_at("2026-04-01T10:00"),
        )

        out = _retire("--source", "domoplius", "--not-seen-since", CUTOFF)

        assert "Switched off 2 listings" in out
        for ad in (old, just_before):
            fresh = _fresh(ad)
            assert (fresh.is_active, fresh.inactive_reason) == (False, "manual")
            assert fresh.inactive_since is not None
            assert fresh.last_seen_at == ad.last_seen_at  # a retirement is not a sighting
        for ad in (on_the_day, recent, other_source):
            assert (_fresh(ad).is_active, _fresh(ad).inactive_reason) == (True, "")
        gone = _fresh(already_off)
        assert (gone.inactive_reason, gone.inactive_since) == ("gone", _at("2026-04-01T10:00"))

    def test_a_date_is_the_start_of_that_day_in_the_project_timezone(self):
        # 23:30 UTC on 31 May is 02:30 on 1 June in Vilnius: on or after the cutoff.
        late_utc = _ad(datetime(2026, 5, 31, 23, 30, tzinfo=ZoneInfo("UTC")))
        before = _ad(datetime(2026, 5, 31, 20, 59, tzinfo=ZoneInfo("UTC")))  # 23:59 Vilnius
        _retire("--source", "domoplius", "--not-seen-since", CUTOFF)
        assert _fresh(late_utc).is_active is True
        assert _fresh(before).is_active is False

    def test_a_datetime_is_taken_as_given(self):
        morning = _ad(_at("2026-06-01T07:00"))
        noon = _ad(_at("2026-06-01T12:00"))
        _retire("--source", "domoplius", "--not-seen-since", "2026-06-01T08:00")
        assert (_fresh(morning).is_active, _fresh(noon).is_active) == (False, True)

    def test_the_property_type_filter(self):
        house = _ad(_at("2026-03-01T10:00"))
        plot = _ad(_at("2026-03-01T10:00"), property_type="plot")
        out = _retire(
            "--source", "domoplius", "--not-seen-since", CUTOFF, "--property-type", "plot"
        )
        assert "domoplius, plot: 1 active listings" in out
        assert (_fresh(house).is_active, _fresh(plot).is_active) == (True, False)

    def test_the_owners_marks_history_and_groups_stay(self):
        ad = _ad(_at("2026-03-01T10:00"))
        twin = _ad(_at("2026-03-01T10:00"), source="skelbiu")
        mark = ListingMark.objects.create(listing=ad, is_favourite=True, note="Skambinti")
        baker.make(PriceChange, listing=ad)
        cluster = baker.make(ListingCluster)
        cluster.listings.add(ad, twin)

        _retire("--source", "domoplius", "--not-seen-since", CUTOFF)

        assert _fresh(ad).is_active is False
        mark.refresh_from_db()
        assert (mark.is_favourite, mark.note) == (True, "Skambinti")
        assert PriceChange.objects.filter(listing=ad).count() == 1
        assert set(cluster.listings.values_list("pk", flat=True)) == {ad.pk, twin.pk}


class TestDryRunAndOutput:
    def test_a_dry_run_shows_the_same_and_writes_nothing(self):
        ads = [_ad(_at(f"2026-0{month}-01T10:00")) for month in (2, 3, 4)]
        before = list(Listing.objects.order_by("pk").values())

        out = _retire("--source", "domoplius", "--not-seen-since", CUTOFF, "--dry-run")

        assert "domoplius, every property type: 3 active listings" in out
        assert "oldest 2026-02-01 10:00, newest 2026-04-01 10:00" in out
        assert "Dry run: nothing written." in out
        for ad in ads:
            assert f"[domoplius] {ad.title}" in out and ad.source_url in out
        assert list(Listing.objects.order_by("pk").values()) == before

    def test_at_most_ten_titles_are_named_the_most_recent_first(self):
        ads = [_ad(_at("2026-01-01T10:00") + timedelta(days=n)) for n in range(12)]
        out = _retire("--source", "domoplius", "--not-seen-since", CUTOFF, "--dry-run")
        named = [ad for ad in ads if f"] {ad.title} (" in out]
        assert named == ads[2:]
        assert "... and 2 more." in out
        assert out.index(ads[11].title) < out.index(ads[2].title)

    def test_nothing_to_do(self):
        _ad(_at("2026-06-20T08:00"))
        out = _retire("--source", "domoplius", "--not-seen-since", CUTOFF)
        assert "0 active listings" in out and "Nothing to switch off." in out
        assert Listing.objects.filter(is_active=True).count() == 1


class TestSafety:
    def test_it_never_deletes(self):
        for month in (1, 2, 3):
            _ad(_at(f"2026-0{month}-01T10:00"))
        _ad(_at("2026-06-20T08:00"))
        assert Listing.objects.count() == 4
        _retire("--source", "domoplius", "--not-seen-since", CUTOFF)
        assert Listing.objects.count() == 4
        assert Listing.objects.filter(is_active=False).count() == 3

    def test_running_it_twice_changes_nothing_more(self):
        ad = _ad(_at("2026-03-01T10:00"))
        _retire("--source", "domoplius", "--not-seen-since", CUTOFF)
        first = _fresh(ad)

        out = _retire("--source", "domoplius", "--not-seen-since", CUTOFF)

        assert "Nothing to switch off." in out
        again = _fresh(ad)
        assert (again.is_active, again.inactive_since) == (False, first.inactive_since)

    def test_no_post_save_fires(self):
        _ad(_at("2026-03-01T10:00"))
        from django.db.models.signals import post_save

        calls = []

        def receiver(sender, **kwargs):
            calls.append(kwargs["instance"].pk)

        post_save.connect(receiver, sender=Listing, dispatch_uid="retire_test")
        try:
            _retire("--source", "domoplius", "--not-seen-since", CUTOFF)
        finally:
            post_save.disconnect(dispatch_uid="retire_test", sender=Listing)
        assert calls == []
