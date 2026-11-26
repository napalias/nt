"""The discovery part of /api/sites: what the page reads and its three buttons."""

from __future__ import annotations

import pytest
import requests

from apps.listings import discovery, sites_file
from apps.listings.models import DiscoveredSite, DiscoveryRun
from apps.listings.tests.test_discovery import SITES, FakeSession, answer
from apps.personal import lan

JSON = "application/json"
EVIL = {"HTTP_ORIGIN": "https://evil.example"}


@pytest.fixture
def sites_yml(tmp_path, monkeypatch):
    path = tmp_path / "sites.yml"
    path.write_text(SITES, encoding="utf-8")
    monkeypatch.setattr(sites_file, "SITES_FILE", path)
    return path


@pytest.fixture
def key(settings):
    settings.BRAVE_SEARCH_API_KEY = "test-key-not-real"


def _suggest(host="naujas.lt", **kw):
    return DiscoveredSite.objects.create(
        host=host,
        url=f"https://{host}/namai",
        title="Naujas",
        examples=[{"url": f"https://{host}/namai/1", "title": "Namas", "query": "sodyba"}],
        searches=["sodyba"],
        **kw,
    )


@pytest.mark.django_db
def test_disabled_page_data(client, sites_yml):
    body = client.get("/api/sites/").json()["discovery"]
    assert body == {
        "enabled": False,
        "last_run": None,
        "searches": ["parduodamas namas Kretingos r.", "sodyba Kretingos r."],
        "suggestions": [],
    }


@pytest.mark.django_db
def test_enabled_page_data_lists_open_suggestions_newest_first(client, sites_yml, key):
    old = _suggest("seniai.lt")
    old.first_seen_at = old.first_seen_at.replace(year=2026, month=1)
    old.save()
    _suggest("naujas.lt")
    _suggest("nedomina.lt", status=DiscoveredSite.Status.DISMISSED)
    _suggest("pridetas.lt", status=DiscoveredSite.Status.ADDED)
    DiscoveryRun.objects.create(searches_sent=2, results=9, new_sites=2, error="")
    body = client.get("/api/sites/").json()["discovery"]
    assert body["enabled"] is True
    assert [s["host"] for s in body["suggestions"]] == ["naujas.lt", "seniai.lt"]
    first = body["suggestions"][0]
    assert first["examples"] == [
        {"url": "https://naujas.lt/namai/1", "title": "Namas", "query": "sodyba"}
    ]
    assert first["searches"] == ["sodyba"] and first["times_seen"] == 1
    last = body["last_run"]
    assert (last["searches_sent"], last["results"], last["new_sites"]) == (2, 9, 2)


@pytest.mark.django_db
def test_the_list_is_capped(client, sites_yml, settings):
    settings.SITE_DISCOVERY_LIST_MAX = 2
    for i in range(4):
        _suggest(f"s{i}.lt")
    assert len(client.get("/api/sites/").json()["discovery"]["suggestions"]) == 2


@pytest.mark.django_db
def test_add_writes_sites_yml_and_marks_the_suggestion_added(client, sites_yml):
    row = _suggest()
    resp = client.post(f"/api/sites/suggestions/{row.pk}/add")
    assert resp.status_code == 200
    assert resp.json() == {"id": row.pk, "status": "added"}
    row.refresh_from_db()
    assert row.status == DiscoveredSite.Status.ADDED
    assert "https://naujas.lt/namai" in sites_yml.read_text(encoding="utf-8")
    body = client.get("/api/sites/").json()
    assert body["sites"][-1]["state"] == "new"
    assert body["discovery"]["suggestions"] == []
    # Pressed twice (a second tab): refused, and the file gets nothing more.
    again = client.post(f"/api/sites/suggestions/{row.pk}/add")
    assert again.status_code == 409
    assert sites_yml.read_text(encoding="utf-8").count("naujas.lt") == 2  # name and url


@pytest.mark.django_db
def test_add_with_a_broken_file_changes_nothing(client, tmp_path, monkeypatch):
    path = tmp_path / "sites.yml"
    path.write_text("sites:\n  - name: [broken\n", encoding="utf-8")
    monkeypatch.setattr(sites_file, "SITES_FILE", path)
    row = _suggest()
    resp = client.post(f"/api/sites/suggestions/{row.pk}/add")
    assert resp.status_code == 409
    row.refresh_from_db()
    assert row.status == DiscoveredSite.Status.SUGGESTED
    assert path.read_text(encoding="utf-8") == "sites:\n  - name: [broken\n"


@pytest.mark.django_db
def test_dismiss_marks_it_and_keeps_the_row(client, sites_yml):
    row = _suggest()
    resp = client.post(f"/api/sites/suggestions/{row.pk}/dismiss")
    assert resp.json() == {"id": row.pk, "status": "dismissed"}
    assert DiscoveredSite.objects.get(pk=row.pk).status == DiscoveredSite.Status.DISMISSED
    assert sites_yml.read_text(encoding="utf-8") == SITES
    assert client.post(f"/api/sites/suggestions/{row.pk}/dismiss").status_code == 409


@pytest.mark.django_db
def test_an_unknown_suggestion_is_404(client, sites_yml):
    assert client.post("/api/sites/suggestions/999/add").status_code == 404
    assert client.post("/api/sites/suggestions/999/dismiss").status_code == 404


@pytest.mark.django_db
def test_discover_is_refused_while_no_key_is_set(client, sites_yml):
    resp = client.post("/api/sites/discover")
    assert resp.status_code == 409
    assert DiscoveryRun.objects.count() == 0


@pytest.mark.django_db
def test_discover_runs_now_and_answers_with_the_run(client, sites_yml, key, monkeypatch):
    monkeypatch.setattr(
        discovery.requests, "Session", lambda: FakeSession(answer(("https://naujas.lt", "x", "")))
    )
    monkeypatch.setattr(discovery.time, "sleep", lambda s: None)
    resp = client.post("/api/sites/discover")
    assert resp.status_code == 200
    body = resp.json()
    assert (body["searches_sent"], body["new_sites"], body["error"]) == (2, 1, "")
    assert DiscoveredSite.objects.get().host == "naujas.lt"


@pytest.mark.django_db
def test_discover_reports_a_rejected_key_in_the_answer(client, sites_yml, key, monkeypatch):
    from apps.listings.tests.test_discovery import FakeResponse

    monkeypatch.setattr(discovery.requests, "Session", lambda: FakeSession(FakeResponse(401)))
    resp = client.post("/api/sites/discover")
    assert resp.status_code == 200 and resp.json()["error"] == discovery.ERROR_BAD_KEY


@pytest.mark.django_db
@pytest.mark.parametrize(
    "path",
    ["/api/sites/discover", "/api/sites/suggestions/1/add", "/api/sites/suggestions/1/dismiss"],
)
def test_another_website_cannot_press_the_buttons(client, sites_yml, key, monkeypatch, path):
    row = _suggest()
    path = path.replace("/1/", f"/{row.pk}/")
    called = []
    monkeypatch.setattr(discovery.requests, "Session", lambda: called.append(1))
    resp = client.post(path, **EVIL)
    assert resp.status_code == 403
    assert called == [] and sites_yml.read_text(encoding="utf-8") == SITES
    assert DiscoveredSite.objects.get(pk=row.pk).status == DiscoveredSite.Status.SUGGESTED
    assert DiscoveryRun.objects.count() == 0


@pytest.mark.django_db
def test_the_app_own_origin_may_press_them(client, sites_yml):
    row = _suggest()
    resp = client.post(
        f"/api/sites/suggestions/{row.pk}/dismiss", HTTP_ORIGIN="http://localhost:5173"
    )
    assert resp.status_code == 200


# --- Mac only --------------------------------------------------------------------------------

STATE = lan.ShareState(enabled=True, token="k" * 43)


@pytest.mark.parametrize(
    ("method", "uri"),
    [
        ("GET", "/api/sites/"),
        ("POST", "/api/sites/links"),
        ("POST", "/api/sites/discover"),
        ("POST", "/api/sites/suggestions/1/add"),
        ("POST", "/api/sites/suggestions/1/dismiss"),
        ("GET", "/sites"),
    ],
)
def test_a_phone_on_the_lan_cannot_reach_the_sites_routes(method, uri):
    assert lan.decide(method, uri, "k" * 43, STATE) is lan.Verdict.MAC_ONLY


def test_requests_is_the_only_http_layer_discovery_uses():
    # A guard for the mocking above: the fake session replaces `requests.Session`.
    assert discovery.requests is requests
