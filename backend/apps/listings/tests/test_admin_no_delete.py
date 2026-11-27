"""CLAUDE.md rule 8: nothing the owner's data lives in can be deleted, the Django admin included.

One walk over every registered admin class of the apps that hold the owner's ads, marks, filters
and evaluations, so a class added later cannot forget the guard. Deleting a `Listing` would
cascade through its price history, change log, photo hashes, exclusion, evaluation, feedback and
dedup pairs.
"""

import pytest
from django.contrib.admin.sites import site
from django.contrib.auth import get_user_model
from django.test import RequestFactory
from model_bakery import baker

from apps.listings.models import Listing

pytestmark = pytest.mark.django_db

GUARDED_APPS = {"listings", "personal", "search", "classifier"}


def _superuser_request():
    request = RequestFactory().get("/admin/")
    # A superuser holds every permission, so only the admin class itself can say no.
    request.user = get_user_model()(username="owner", is_active=True, is_superuser=True)
    return request


def _guarded_admins():
    return [
        (model, model_admin)
        for model, model_admin in site._registry.items()
        if model._meta.app_label in GUARDED_APPS
    ]


def _guarded_inlines():
    return [
        (model_admin.model, inline_class(model_admin.model, site))
        for _, model_admin in _guarded_admins()
        for inline_class in model_admin.inlines
    ]


def test_the_walk_finds_the_admin_classes():
    """A walk over nothing would pass for ever."""
    models = {model for model, _ in _guarded_admins()}
    assert Listing in models
    assert {m._meta.app_label for m in models} == GUARDED_APPS
    assert _guarded_inlines()


@pytest.mark.parametrize(
    "model_admin",
    [pytest.param(a, id=m.__name__) for m, a in _guarded_admins()],
)
def test_no_admin_class_allows_deleting(model_admin):
    request = _superuser_request()

    assert model_admin.has_delete_permission(request) is False
    assert model_admin.has_delete_permission(request, model_admin.model()) is False
    assert "delete_selected" not in model_admin.get_actions(request)


@pytest.mark.parametrize(
    "inline",
    [pytest.param(i, id=i.model.__name__) for _, i in _guarded_inlines()],
)
def test_no_inline_allows_deleting(inline):
    request = _superuser_request()

    assert inline.has_delete_permission(request) is False
    assert inline.can_delete is False


def test_admin_still_views_and_edits_but_refuses_to_delete(client):
    owner = get_user_model().objects.create_superuser("owner", "owner@example.test", "pw")
    client.force_login(owner)
    listing = baker.make(Listing, title="Namas", is_active=True)

    assert client.get("/admin/listings/listing/").status_code == 200
    assert client.get(f"/admin/listings/listing/{listing.pk}/change/").status_code == 200
    assert client.get(f"/admin/listings/listing/{listing.pk}/delete/").status_code == 403
    response = client.post(f"/admin/listings/listing/{listing.pk}/delete/", {"post": "yes"})
    assert response.status_code == 403
    assert Listing.objects.filter(pk=listing.pk).exists()

    bulk = client.post(
        "/admin/listings/listing/",
        {"action": "delete_selected", "_selected_action": [listing.pk], "post": "yes"},
    )
    assert bulk.status_code in (200, 302)
    assert Listing.objects.filter(pk=listing.pk).exists()
