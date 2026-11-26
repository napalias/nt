"""Site discovery: the Brave Search API finds ad sites sites.yml does not list.

No test reaches Brave: the HTTP session is a fake that records the requests it was given.
"""

from __future__ import annotations

from io import StringIO

import pytest
import requests
from celery.schedules import crontab
from django.core.management import call_command

from apps.listings import discovery, sites_file
from apps.listings.models import DiscoveredSite, DiscoveryRun

SITES = (
    "searches:\n"
    "  - parduodamas namas Kretingos r.\n"
    "  - sodyba Kretingos r.\n"
    "sites:\n"
    "  - name: Domoplius.lt\n    url: https://domoplius.lt\n    spider: domoplius\n"
    "  - name: Mano agentūra\n    url: https://www.mano-agentura.lt/namai\n"
)


class FakeResponse:
    def __init__(self, status: int = 200, body: object | None = None):
        self.status_code = status
        self._body = body

    def json(self):
        if self._body is None:
            raise ValueError("no json")
        return self._body


def answer(*results: tuple[str, str, str]) -> FakeResponse:
    """A Brave answer with (url, title, description) results."""
    return FakeResponse(
        200,
        {"web": {"results": [{"url": u, "title": t, "description": d} for u, t, d in results]}},
    )


class FakeSession:
    """Replies come from `replies`, one per request (an exception in it is raised)."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.calls: list[dict] = []
        self.closed = False

    def get(self, url, params=None, headers=None, timeout=None):
        self.calls.append({"url": url, "params": params, "headers": headers, "timeout": timeout})
        reply = self.replies.pop(0) if self.replies else answer()
        if isinstance(reply, Exception):
            raise reply
        return reply

    def close(self):
        self.closed = True


@pytest.fixture
def sites_yml(tmp_path, monkeypatch):
    path = tmp_path / "sites.yml"
    path.write_text(SITES, encoding="utf-8")
    monkeypatch.setattr(sites_file, "SITES_FILE", path)
    return path


@pytest.fixture
def key(settings):
    settings.BRAVE_SEARCH_API_KEY = "test-key-not-real"
    settings.SITE_DISCOVERY_GAP_S = 1.1
    settings.SITE_DISCOVERY_MAX_SEARCHES = 10
    settings.SITE_DISCOVERY_IGNORE_HOSTS = ["google.com", "wikipedia.org"]


def no_sleep(seconds: float) -> None:  # the tests never wait
    pass


# --- Off without a key ------------------------------------------------------------------------


@pytest.mark.django_db
def test_without_a_key_nothing_is_sent_and_nothing_is_recorded(sites_yml, monkeypatch, caplog):
    session = FakeSession(answer(("https://naujas.lt", "x", "y")))
    sent = []
    monkeypatch.setattr(requests.Session, "get", lambda *a, **k: sent.append(1))
    with caplog.at_level("INFO", logger="apps.listings.discovery"):
        assert discovery.run_discovery(session=session, sleep=no_sleep) is None
    assert session.calls == [] and sent == []
    assert DiscoveryRun.objects.count() == 0 and DiscoveredSite.objects.count() == 0
    assert "BRAVE_SEARCH_API_KEY is not set" in caplog.text


# --- The request ------------------------------------------------------------------------------


@pytest.mark.django_db
def test_the_request_follows_the_brave_api(sites_yml, key, settings):
    settings.SITE_DISCOVERY_RESULTS_PER_SEARCH = 17
    settings.SITE_DISCOVERY_TIMEOUT_S = 7.0
    session = FakeSession()
    discovery.run_discovery(session=session, sleep=no_sleep)
    first = session.calls[0]
    assert first["url"] == "https://api.search.brave.com/res/v1/web/search"
    assert first["params"] == {
        "q": "parduodamas namas Kretingos r.",
        "country": "LT",
        "search_lang": "lt",
        "count": 17,
    }
    assert first["headers"] == {
        "Accept": "application/json",
        "X-Subscription-Token": "test-key-not-real",
    }
    assert first["timeout"] == 7.0
    assert [c["params"]["q"] for c in session.calls] == [
        "parduodamas namas Kretingos r.",
        "sodyba Kretingos r.",
    ]


@pytest.mark.django_db
def test_without_a_session_one_shared_requests_session_is_made_and_closed(
    sites_yml, key, monkeypatch
):
    made = []

    class Spy(FakeSession):
        def __init__(self):
            super().__init__()
            made.append(self)

    monkeypatch.setattr(discovery.requests, "Session", Spy)
    discovery.run_discovery(sleep=no_sleep)
    assert len(made) == 1 and len(made[0].calls) == 2 and made[0].closed


# --- What becomes a suggestion ----------------------------------------------------------------


@pytest.mark.django_db
def test_a_new_host_becomes_a_suggestion(sites_yml, key):
    session = FakeSession(
        answer(
            ("https://www.naujas-nt.lt/namai/1", "Namas 1", "Parduodamas namas"),
            ("https://www.naujas-nt.lt/namai/2", "Namas 2", "Kitas"),
        ),
        answer(),
    )
    run = discovery.run_discovery(session=session, sleep=no_sleep)
    row = DiscoveredSite.objects.get()
    assert row.host == "naujas-nt.lt"  # as site_host gives it: no www.
    assert row.url == "https://www.naujas-nt.lt/namai/1"
    assert (row.title, row.description) == ("Namas 1", "Parduodamas namas")
    assert row.status == DiscoveredSite.Status.SUGGESTED
    assert [e["url"] for e in row.examples] == [
        "https://www.naujas-nt.lt/namai/2",
        "https://www.naujas-nt.lt/namai/1",
    ]
    assert row.examples[0]["query"] == "parduodamas namas Kretingos r."
    assert row.searches == ["parduodamas namas Kretingos r."]
    assert row.times_seen == 1
    assert (run.searches_sent, run.results, run.new_sites, run.error) == (2, 2, 1, "")
    assert run.finished_at is not None and DiscoveryRun.objects.get() == run


@pytest.mark.django_db
def test_listed_ignored_and_decided_hosts_are_skipped(sites_yml, key):
    DiscoveredSite.objects.create(
        host="nedomina.lt", url="https://nedomina.lt/", status=DiscoveredSite.Status.DISMISSED
    )
    DiscoveredSite.objects.create(
        host="pridetas.lt", url="https://pridetas.lt/", status=DiscoveredSite.Status.ADDED
    )
    session = FakeSession(
        answer(
            ("https://domoplius.lt/skelbimai/1", "listed spider site", ""),
            ("https://mano-agentura.lt/kitas", "listed www site, typed without www", ""),
            ("https://www.google.com/search?q=x", "ignored", ""),
            ("https://lt.wikipedia.org/wiki/Kretinga", "ignored subdomain", ""),
            ("https://nedomina.lt/namai", "dismissed", ""),
            ("https://pridetas.lt/namai", "added", ""),
            ("not a url", "junk", ""),
            ("javascript:alert(1)", "junk", ""),
            ("https://geras.lt/namai", "kept", ""),
        )
    )
    discovery.run_discovery(session=session, sleep=no_sleep)
    assert sorted(DiscoveredSite.objects.values_list("host", flat=True)) == [
        "geras.lt",
        "nedomina.lt",
        "pridetas.lt",
    ]
    # The decided rows were left exactly as they were.
    assert DiscoveredSite.objects.get(host="nedomina.lt").times_seen == 1
    assert DiscoveredSite.objects.get(host="nedomina.lt").examples == []
    assert DiscoveredSite.objects.get(host="nedomina.lt").status == "dismissed"
    assert DiscoveredSite.objects.get(host="pridetas.lt").status == "added"


@pytest.mark.django_db
def test_a_second_run_updates_the_row_and_keeps_its_status(sites_yml, key, settings):
    settings.SITE_DISCOVERY_EXAMPLES = 3
    discovery.run_discovery(
        session=FakeSession(
            answer(("https://a.lt/1", "t1", "d1"), ("https://a.lt/2", "t2", "d2")), answer()
        ),
        sleep=no_sleep,
    )
    row = DiscoveredSite.objects.get()
    first_seen = row.first_seen_at
    discovery.run_discovery(
        session=FakeSession(
            answer(("https://a.lt/2", "t2", "d2"), ("https://a.lt/3", "t3", "")),
            answer(("https://a.lt/4", "t4", "")),
        ),
        sleep=no_sleep,
    )
    row.refresh_from_db()
    assert DiscoveredSite.objects.count() == 1
    assert row.first_seen_at == first_seen and row.last_seen_at > first_seen
    assert row.times_seen == 2  # one sighting per run, though the run had three results for it
    assert row.url == "https://a.lt/1" and row.title == "t1"
    # Newest first, no repeats, only the newest three kept.
    assert [e["url"] for e in row.examples] == [
        "https://a.lt/4",
        "https://a.lt/3",
        "https://a.lt/2",
    ]
    assert row.searches == ["parduodamas namas Kretingos r.", "sodyba Kretingos r."]
    assert row.status == DiscoveredSite.Status.SUGGESTED
    assert DiscoveryRun.objects.count() == 2
    assert DiscoveryRun.objects.first().new_sites == 0


# --- Caps and the gap -------------------------------------------------------------------------


@pytest.mark.django_db
def test_at_most_the_capped_number_of_searches_is_sent_spaced_by_the_gap(sites_yml, key, settings):
    sites_yml.write_text(
        "searches:\n"
        + "".join(f"  - fraze {i}\n" for i in range(6))
        + "sites:\n  - name: A\n    url: https://a.lt\n",
        encoding="utf-8",
    )
    settings.SITE_DISCOVERY_MAX_SEARCHES = 4
    settings.SITE_DISCOVERY_GAP_S = 1.5
    pauses: list[float] = []
    session = FakeSession()
    run = discovery.run_discovery(session=session, sleep=pauses.append)
    assert [c["params"]["q"] for c in session.calls] == [f"fraze {i}" for i in range(4)]
    assert pauses == [1.5, 1.5, 1.5]  # between requests, not before the first
    assert run.searches_sent == 4


@pytest.mark.django_db
def test_no_phrases_in_the_file_is_recorded_and_sends_nothing(sites_yml, key):
    sites_yml.write_text("sites:\n  - name: A\n    url: https://a.lt\n", encoding="utf-8")
    session = FakeSession()
    run = discovery.run_discovery(session=session, sleep=no_sleep)
    assert session.calls == []
    assert run.error == discovery.ERROR_NO_SEARCHES and run.finished_at is not None


# --- Errors -----------------------------------------------------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("status", "error"),
    [
        (401, discovery.ERROR_BAD_KEY),
        (403, discovery.ERROR_BAD_KEY),
        (429, discovery.ERROR_RATE_LIMIT),
    ],
)
def test_a_rejected_key_or_a_rate_limit_stops_the_run(sites_yml, key, status, error):
    session = FakeSession(FakeResponse(status), answer(("https://naujas.lt", "x", "")))
    run = discovery.run_discovery(session=session, sleep=no_sleep)
    assert len(session.calls) == 1  # the second phrase was never sent
    assert run.error == error and run.searches_sent == 1 and run.finished_at is not None
    assert DiscoveredSite.objects.count() == 0


@pytest.mark.django_db
@pytest.mark.parametrize(
    "bad",
    [
        requests.Timeout("slow"),
        requests.ConnectionError("down"),
        FakeResponse(500),
        FakeResponse(422),
        FakeResponse(200, None),  # not JSON
    ],
)
def test_any_other_error_skips_that_search_only(sites_yml, key, bad):
    session = FakeSession(bad, answer(("https://naujas.lt", "x", "")))
    run = discovery.run_discovery(session=session, sleep=no_sleep)
    assert len(session.calls) == 2
    assert DiscoveredSite.objects.get().host == "naujas.lt"
    assert run.error == f"{discovery.ERROR_SOME_FAILED} (1 iš 2)"


@pytest.mark.django_db
def test_an_answer_without_web_results_is_an_empty_search(sites_yml, key):
    run = discovery.run_discovery(
        session=FakeSession(FakeResponse(200, {"query": {"original": "x"}}), answer()),
        sleep=no_sleep,
    )
    assert (run.results, run.new_sites, run.error) == (0, 0, "")


@pytest.mark.django_db
def test_the_key_never_reaches_the_log(sites_yml, key, caplog):
    session = FakeSession(requests.Timeout("slow"), FakeResponse(500))
    with caplog.at_level("INFO"):
        discovery.run_discovery(session=session, sleep=no_sleep)
    assert "test-key-not-real" not in caplog.text


# --- The owner's two buttons ------------------------------------------------------------------


@pytest.mark.django_db
def test_adding_a_suggestion_writes_sites_yml_and_marks_it_added(sites_yml):
    row = DiscoveredSite.objects.create(host="naujas.lt", url="https://www.naujas.lt/namai")
    discovery.add_suggestion(row)
    row.refresh_from_db()
    assert row.status == DiscoveredSite.Status.ADDED
    text = sites_yml.read_text(encoding="utf-8")
    assert "https://www.naujas.lt/namai" in text and text.startswith("searches:")
    report = sites_file.parse(text)
    assert report.errors == [] and report.sites[-1].wanted
    assert report.searches == ["parduodamas namas Kretingos r.", "sodyba Kretingos r."]


@pytest.mark.django_db
def test_a_broken_file_leaves_the_suggestion_open(tmp_path, monkeypatch):
    path = tmp_path / "sites.yml"
    path.write_text("sites:\n  - name: [broken\n", encoding="utf-8")
    monkeypatch.setattr(sites_file, "SITES_FILE", path)
    row = DiscoveredSite.objects.create(host="naujas.lt", url="https://naujas.lt")
    with pytest.raises(ValueError):
        discovery.add_suggestion(row)
    row.refresh_from_db()
    assert row.status == DiscoveredSite.Status.SUGGESTED


@pytest.mark.django_db
def test_dismissing_keeps_the_row_and_it_is_not_suggested_again(sites_yml, key):
    row = DiscoveredSite.objects.create(host="naujas.lt", url="https://naujas.lt")
    discovery.dismiss_suggestion(row)
    discovery.run_discovery(
        session=FakeSession(answer(("https://naujas.lt/x", "x", ""))), sleep=no_sleep
    )
    row.refresh_from_db()
    assert row.status == DiscoveredSite.Status.DISMISSED and row.examples == []
    assert DiscoveredSite.objects.count() == 1


# --- The task, the command and the schedule ---------------------------------------------------


@pytest.mark.django_db
def test_the_task_is_a_quiet_no_op_without_a_key(sites_yml):
    from apps.listings.tasks import discover_sites

    assert discover_sites() == {"enabled": False}
    assert DiscoveryRun.objects.count() == 0


@pytest.mark.django_db
def test_the_task_runs_discovery_with_a_key(sites_yml, key, monkeypatch):
    from apps.listings.tasks import discover_sites

    monkeypatch.setattr(
        discovery.requests, "Session", lambda: FakeSession(answer(("https://naujas.lt", "x", "")))
    )
    monkeypatch.setattr(discovery.time, "sleep", no_sleep)
    result = discover_sites()
    assert result["enabled"] is True and result["new_sites"] == 1 and result["searches"] == 2


@pytest.mark.django_db
def test_the_command_says_how_to_turn_it_on_and_sends_nothing(sites_yml):
    out = StringIO()
    call_command("discover_sites", stdout=out)
    assert "BRAVE_SEARCH_API_KEY" in out.getvalue() and "pnpm restart" in out.getvalue()
    assert DiscoveryRun.objects.count() == 0


@pytest.mark.django_db
def test_the_command_reports_a_run(sites_yml, key, monkeypatch):
    monkeypatch.setattr(
        discovery.requests, "Session", lambda: FakeSession(answer(("https://naujas.lt", "x", "")))
    )
    monkeypatch.setattr(discovery.time, "sleep", no_sleep)
    out = StringIO()
    call_command("discover_sites", stdout=out)
    assert "2 searches, 1 results, 1 new sites" in out.getvalue()


def test_discovery_runs_weekly_on_monday_morning_on_the_default_queue():
    from apps.listings.routing import route_task
    from config.celery import app

    entry = app.conf.beat_schedule["discover-sites"]
    assert entry["task"] == "apps.listings.tasks.discover_sites"
    assert entry["schedule"] == crontab(day_of_week=1, hour=6, minute=30)
    # Not `scraping` or `browser`: the routing sends only crawls and the live browser there.
    assert route_task(entry["task"]) is None
