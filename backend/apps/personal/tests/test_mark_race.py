"""The first mark on an ad made by two requests at once (owner-layer review F11).

The list posts the "seen" batch as a card scrolls into view while the owner clicks "Patinka"
on it. Both find no ListingMark row and both insert one; the listing is a unique one-to-one,
so the second insert used to fail with an IntegrityError (a 500). The other request runs here
in a thread, on its own database connection, and commits between this request's read and its
write: the exact window of the race."""

import threading
from collections.abc import Callable
from unittest.mock import patch

import pytest
from django.db import connections

from apps.personal import services
from apps.personal.models import ListingMark
from apps.personal.tests.test_feed import cluster, make

pytestmark = pytest.mark.django_db(transaction=True)


def in_another_request(work: Callable[[], object]) -> None:
    """Run `work` on its own connection and wait for it to commit."""
    errors: list[BaseException] = []

    def run() -> None:
        try:
            work()
        except BaseException as exc:  # handed to the test thread below
            errors.append(exc)
        finally:
            connections.close_all()

    thread = threading.Thread(target=run)
    thread.start()
    thread.join(timeout=20)
    assert not thread.is_alive(), "the other request did not finish"
    if errors:
        raise errors[0]


def racing(method_owner: object, name: str, other: Callable[[], object]):
    """Patch `method_owner.name` so the other request commits right before its first call."""
    original = getattr(method_owner, name)
    fired = False

    def wrapper(*args, **kwargs):
        nonlocal fired
        if not fired:
            fired = True
            in_another_request(other)
        return original(*args, **kwargs)

    return patch.object(method_owner, name, wrapper)


def favourite(listing) -> Callable[[], object]:
    return lambda: services.apply_mark(listing, is_favourite=True, note=None, seen=None)


def test_a_favourite_click_survives_the_seen_batch_inserting_first():
    listing = make()

    with racing(ListingMark, "save", lambda: services.mark_seen([listing.pk])):
        mark = services.apply_mark(listing, is_favourite=True, note=None, seen=None)

    row = ListingMark.objects.get(listing=listing)
    assert (row.is_favourite, row.seen_at is not None) == (True, True)
    assert mark.pk == row.pk


def test_the_seen_batch_survives_a_favourite_click_inserting_first():
    listing = make()
    other = make()

    with racing(ListingMark.objects, "bulk_create", favourite(listing)):
        result = services.mark_seen([listing.pk, other.pk])

    assert result == services.SeenResult(marked=2, already_seen=0, unknown=0)
    row = ListingMark.objects.get(listing=listing)
    assert (row.is_favourite, row.seen_at is not None) == (True, True)
    assert ListingMark.objects.get(listing=other).seen_at is not None


def test_two_first_marks_through_the_property_api_keep_both_values():
    listing = make()

    def note() -> None:
        services.apply_mark_to_property(
            listing, is_favourite=None, note="Skambinti po 18 val.", seen=None
        )

    with racing(ListingMark, "save", note):
        services.apply_mark_to_property(listing, is_favourite=True, note=None, seen=None)

    row = ListingMark.objects.get(listing=listing)
    assert (row.is_favourite, row.note) == (True, "Skambinti po 18 val.")


def test_reconcile_survives_a_first_mark_made_meanwhile():
    """Dedup joins two listings and spreads the property's mark while the owner marks the
    unmarked one for the first time."""
    marked = make()
    unmarked = make(source="skelbiu")
    services.apply_mark(marked, is_favourite=True, note=None, seen=None)
    cluster(marked, unmarked)

    with racing(
        ListingMark,
        "save",
        lambda: services.apply_mark(unmarked, is_favourite=None, note="Šalia miško", seen=None),
    ):
        services.reconcile_property_marks([marked])

    row = ListingMark.objects.get(listing=unmarked)
    assert row.is_favourite is True
    assert "Šalia miško" in row.note
