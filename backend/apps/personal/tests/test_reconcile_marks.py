"""manage.py reconcile_marks: catching up the properties merged before dedup reconciled marks."""

from datetime import timedelta
from io import StringIO

import pytest
from django.core.management import call_command
from django.test import Client
from django.utils import timezone

from apps.personal import services
from apps.personal.models import ListingMark
from apps.personal.tests.test_feed import cluster, feed, ids, make

pytestmark = pytest.mark.django_db


def _run(*args: str) -> str:
    out = StringIO()
    call_command("reconcile_marks", *args, stdout=out)
    return out.getvalue()


def _merged_apart():
    """A property whose two listings were marked apart before dedup joined them."""
    a = make()
    b = make(source="skelbiu")
    old = timezone.now() - timedelta(days=5)
    services.apply_mark(
        a, is_favourite=None, note="Šlapias rūsys", seen=None, stage="rejected", now=old
    )
    services.apply_mark(b, is_favourite=None, note="Skambinau", seen=None, stage="viewing_planned")
    cluster(a, b)  # straight into the table, as before dedup reconciled
    return a, b


def _marks(*listings) -> list[tuple]:
    rows = {m.listing_id: m for m in ListingMark.objects.filter(listing__in=listings)}
    return [(rows[x.pk].stage, rows[x.pk].note) for x in listings]


def test_dry_run_lists_the_changes_and_writes_nothing():
    a, b = _merged_apart()
    before = _marks(a, b)

    out = _run("--dry-run")

    assert f"listing {a.pk} stage: 'rejected' -> 'viewing_planned'" in out
    assert f"listing {a.pk} note:" in out and f"listing {b.pk} note:" in out
    assert "Would change 4 fields on 2 listings in 1 groups." in out
    assert "Dry run: nothing written." in out
    assert _marks(a, b) == before


def test_a_run_makes_the_filters_agree_with_the_card_and_a_second_run_changes_nothing():
    a, b = _merged_apart()
    client = Client()
    assert ids(feed(client, hide_rejected="true")) == []  # the disagreement it repairs

    out = _run()

    assert "Changed 4 fields on 2 listings in 1 groups." in out
    assert _marks(a, b) == [("viewing_planned", "Skambinau\n\nŠlapias rūsys")] * 2
    [row] = feed(client, hide_rejected="true")["results"]
    assert row["stage"] == "viewing_planned"
    assert _run() == "Every property's listings already carry the same mark.\n"


def test_listings_outside_a_group_are_left_alone():
    alone = make()
    services.apply_mark(alone, is_favourite=True, note="Vienas", seen=None, stage="call")
    marked = ListingMark.objects.get(listing=alone)

    assert _run() == "Every property's listings already carry the same mark.\n"
    assert ListingMark.objects.get(listing=alone).updated_at == marked.updated_at
