"""sites.yml, the owner's site list, against the source registry."""

import errno
import io
import stat
import threading
from io import StringIO
from pathlib import Path

import pytest
from django.core.management import CommandError, call_command

from apps.listings import sites_file
from apps.listings.sites_file import SITES_FILE, check, load
from apps.listings.sources import SOURCES


def _file(*items: str) -> str:
    return "sites:\n" + "".join(items)


def _all_registered() -> str:
    return "".join(
        f"  - name: {s.label}\n    url: https://{s.spider}.example.lt\n    spider: {s.spider}\n"
        for s in SOURCES
    )


def test_the_real_file_lists_every_registry_source_and_nothing_wrong():
    report = load()
    assert report.errors == []
    assert {s.spider for s in report.linked} == {s.spider for s in SOURCES}


def test_the_real_file_has_search_phrases_for_discovery():
    report = load()
    assert 4 <= len(report.searches) <= 6
    assert all("Kreting" in phrase for phrase in report.searches)


# --- The `searches:` list (site discovery) -------------------------------------------------------


ONE_SITE = "  - name: A\n    url: https://a.lt\n"


def test_searches_are_optional_and_read_in_order():
    assert parse(_file(ONE_SITE)).searches == []
    text = "searches:\n  - namai   Kretinga \n  - sklypas\n" + _file(ONE_SITE)
    report = parse(text)
    assert report.errors == []
    assert report.searches == ["namai Kretinga", "sklypas"]  # spaces tidied


@pytest.mark.parametrize(
    ("block", "expected"),
    [
        ("searches: namai\n", "must be a list"),
        ("searches:\n  - ''\n", "search 1: a search phrase must be a non-empty text"),
        ("searches:\n  - 12\n", "non-empty text"),
        ("searches:\n  - {a: b}\n", "non-empty text"),
        ("searches:\n  - namai\n  - NAMAI \n", "search 2: 'NAMAI' is listed twice"),
    ],
)
def test_bad_searches_are_named(block, expected):
    report = parse(block + _file(ONE_SITE))
    assert any(expected in e for e in report.errors), report.errors


def test_too_many_searches_are_an_error(settings):
    settings.SITE_DISCOVERY_MAX_SEARCHES_LISTED = 2
    report = parse("searches:\n  - a\n  - b\n  - c\n" + _file(ONE_SITE))
    assert any("most allowed is 2" in e for e in report.errors)


def test_searches_do_not_change_what_check_says_about_sites():
    text = "searches:\n  - namai\n" + _file(_all_registered())
    assert check(text).errors == []


def test_pasted_links_land_in_sites_even_when_searches_is_written_below(tmp_path):
    path = tmp_path / "sites.yml"
    path.write_text(
        "sites:\n  - name: A\n    url: https://a.lt\n\n# phrases\nsearches:\n  - namai\n",
        encoding="utf-8",
    )
    result = add_links("naujas.lt", path=path)
    text = path.read_text(encoding="utf-8")
    report = parse(text)
    assert [s.name for s in result.added] == ["naujas.lt"]
    assert report.errors == [] and [s.name for s in report.sites] == ["A", "naujas.lt"]
    assert report.searches == ["namai"]
    assert text.index("naujas.lt") < text.index("searches:")


def test_pasted_links_still_end_the_file_when_searches_is_above(tmp_path):
    path = tmp_path / "sites.yml"
    path.write_text("searches:\n  - namai\nsites:\n  - name: A\n    url: https://a.lt\n")
    add_links("naujas.lt", path=path)
    text = path.read_text(encoding="utf-8")
    assert text.startswith("searches:\n  - namai\nsites:") and text.rstrip().endswith(
        'url: "https://naujas.lt"'
    )


def test_the_root_link_points_at_the_same_file():
    # The container mounts only ./backend as /app, so the repo root is `/` here. scripts/wt.sh
    # mounts the root `sites.yml` read-only at /sites.yml (never the whole root); Docker hands
    # over the file the link points at, so this compares what the link leads to. That it is a
    # link to backend/sites.yml is checked on the host, by scripts/test_wt.sh.
    root = SITES_FILE.parents[1] / "sites.yml"
    assert root.exists(), f"{root} is not mounted: run the tests through scripts/wt.sh"
    assert root.read_bytes() == SITES_FILE.read_bytes()


def test_a_new_site_without_a_spider_waits_for_a_crawler():
    report = check(_file(_all_registered(), "  - name: Naujas NT\n    url: https://naujas.lt\n"))
    assert report.errors == []
    assert [s.name for s in report.wanted] == ["Naujas NT"]


def test_a_skipped_site_is_not_waiting():
    report = check(
        _file(
            _all_registered(), "  - name: FB\n    url: https://facebook.com/x\n    status: skip\n"
        )
    )
    assert report.errors == []
    assert report.wanted == []
    assert [s.name for s in report.skipped] == ["FB"]


def test_a_registry_source_missing_from_the_file_is_an_error():
    report = check(_file("  - name: Kitas\n    url: https://kitas.lt\n"))
    assert any("domoplius" in e and "does not list it" in e for e in report.errors)


@pytest.mark.parametrize(
    ("item", "expected"),
    [
        (
            "  - name: X\n    url: https://x.lt\n    spider: nera\n",
            "not in apps/listings/sources.py",
        ),
        ("  - name: X\n", "url is missing"),
        ("  - url: https://x.lt\n", "name is missing"),
        ("  - name: X\n    url: x.lt\n", "must start with http"),
        ("  - name: X\n    url: https://x.lt\n    status: later\n", "status can only be"),
        ("  - name: X\n    url: https://x.lt\n    adress: Kretinga\n", "unknown field(s) adress"),
        ("  - just a line\n", "expected name/url fields"),
    ],
)
def test_mistakes_in_an_item_are_named(item, expected):
    report = check(_file(_all_registered(), item))
    assert any(expected in e for e in report.errors), report.errors


def test_the_same_site_twice_is_an_error_however_it_is_typed():
    report = check(
        _file(
            _all_registered(),
            "  - name: A\n    url: https://www.naujas.lt/namai/\n",
            "  - name: B\n    url: https://naujas.lt/namai\n",
        )
    )
    assert any("B: same url as A" in e for e in report.errors)


def test_a_spider_listed_twice_is_an_error():
    report = check(
        _file(_all_registered(), "  - name: Again\n    url: https://other.lt\n    spider: alio\n")
    )
    assert any("'alio' is listed twice" in e for e in report.errors)


def test_broken_yaml_says_where():
    report = check("sites:\n  - name: [unclosed\n")
    assert report.errors and "not valid YAML" in report.errors[0]


def test_the_command_lists_states_and_fails_on_a_mismatch(tmp_path):
    good = tmp_path / "good.yml"
    good.write_text(_file(_all_registered(), "  - name: Naujas NT\n    url: https://naujas.lt\n"))
    out = StringIO()
    call_command("sites", "--file", str(good), stdout=out)
    text = out.getvalue()
    assert "NEW   Naujas NT" in text
    assert "1 waiting for a crawler" in text
    assert "/project:add-sites" in text

    bad = tmp_path / "bad.yml"
    bad.write_text(_file("  - name: Kitas\n    url: https://kitas.lt\n"))
    with pytest.raises(CommandError):
        call_command("sites", "--file", str(bad), stdout=StringIO(), stderr=StringIO())


# --- Pasted links ------------------------------------------------------------------------------

from datetime import date  # noqa: E402

from apps.listings.sites_file import add_links, extract_links, parse  # noqa: E402

BASE = (
    "# my notes stay\n"
    "sites:\n"
    "  - name: Domoplius.lt\n    url: https://domoplius.lt\n    spider: domoplius\n"
    "  - name: FB grupe\n    url: https://www.facebook.com/groups/1/\n    status: skip\n"
)


@pytest.fixture
def list_file(tmp_path):
    path = tmp_path / "sites.yml"
    path.write_text(BASE, encoding="utf-8")
    return path


def test_links_are_found_in_any_pasted_text():
    text = (
        "Rasta: https://www.naujas.lt/namai, ir auroras.lt.\n"
        "- www.kitas-nt.lt/kretinga)\n"
        "rašykite info@agentura.lt\n"
    )
    assert extract_links(text) == [
        "https://www.naujas.lt/namai",
        "https://auroras.lt",
        "https://www.kitas-nt.lt/kretinga",
    ]


def test_new_sites_are_appended_and_the_rest_of_the_file_is_kept(list_file):
    result = add_links(
        "https://naujas.lt/namai\nkitas.lt", path=list_file, today=date(2026, 11, 26)
    )

    assert [(s.name, s.url) for s in result.added] == [
        ("naujas.lt", "https://naujas.lt/namai"),
        ("kitas.lt", "https://kitas.lt"),
    ]
    text = list_file.read_text(encoding="utf-8")
    assert text.startswith(BASE)  # comments and items untouched
    assert "# --- Pasted 2026-11-26" in text
    report = parse(text)
    assert report.errors == []
    assert [s.name for s in report.sites if s.wanted] == ["naujas.lt", "kitas.lt"]


def test_a_site_already_listed_or_pasted_twice_is_not_added(list_file):
    result = add_links(
        "https://www.domoplius.lt/skelbimai\nnaujas.lt\nhttps://naujas.lt/kita",
        path=list_file,
    )

    assert [s.name for s in result.added] == ["naujas.lt"]
    assert result.duplicates == [
        ("https://www.domoplius.lt/skelbimai", "Domoplius.lt"),
        ("https://naujas.lt/kita", "naujas.lt"),
    ]
    assert result.found == 3


def test_another_facebook_group_is_another_site_but_the_same_one_is_not(list_file):
    result = add_links(
        "https://facebook.com/groups/1\nhttps://www.facebook.com/groups/2/", path=list_file
    )
    assert [s.url for s in result.added] == ["https://www.facebook.com/groups/2/"]
    assert [d[1] for d in result.duplicates] == ["FB grupe"]


def test_nothing_new_leaves_the_file_byte_for_byte(list_file):
    add_links("domoplius.lt", path=list_file)
    assert list_file.read_text(encoding="utf-8") == BASE


def test_a_broken_file_is_never_written(tmp_path):
    path = tmp_path / "sites.yml"
    path.write_text("sites:\n  - name: [broken\n", encoding="utf-8")
    with pytest.raises(ValueError):
        add_links("naujas.lt", path=path)
    assert path.read_text(encoding="utf-8") == "sites:\n  - name: [broken\n"


@pytest.mark.django_db
def test_the_api_lists_sites_and_adds_links(client, tmp_path, monkeypatch):
    from apps.listings import sites_file

    path = tmp_path / "sites.yml"
    path.write_text(BASE, encoding="utf-8")
    monkeypatch.setattr(sites_file, "SITES_FILE", path)

    body = client.get("/api/sites/").json()
    assert [(s["name"], s["state"]) for s in body["sites"]] == [
        ("Domoplius.lt", "on"),
        ("FB grupe", "skip"),
    ]

    resp = client.post(
        "/api/sites/links",
        data='{"text": "naujas.lt domoplius.lt"}',
        content_type="application/json",
    )
    assert resp.status_code == 200
    assert resp.json()["added"] == [{"name": "naujas.lt", "url": "https://naujas.lt"}]
    assert resp.json()["duplicates"] == [
        {"url": "https://domoplius.lt", "existing": "Domoplius.lt"}
    ]
    states = [s["state"] for s in client.get("/api/sites/").json()["sites"]]
    assert states == ["on", "skip", "new"]


@pytest.mark.django_db
def test_another_website_cannot_write_the_list(client, tmp_path, monkeypatch):
    from apps.listings import sites_file

    path = tmp_path / "sites.yml"
    path.write_text(BASE, encoding="utf-8")
    monkeypatch.setattr(sites_file, "SITES_FILE", path)
    resp = client.post(
        "/api/sites/links",
        data='{"text": "evil.lt"}',
        content_type="application/json",
        HTTP_ORIGIN="https://evil.example",
    )
    assert resp.status_code == 403
    assert path.read_text(encoding="utf-8") == BASE


# --- Writing the owner's file safely (ingest review F9) --------------------------------------


class _DiskFillsUp:
    """A file opened for writing that takes half of what it is given, then reports a full
    disk: what a crash or a full Docker disk does to a write in progress."""

    def __init__(self, handle):
        self._handle = handle

    def write(self, text: str) -> int:
        self._handle.write(text[: len(text) // 2])
        self._handle.flush()
        raise OSError(errno.ENOSPC, "No space left on device")

    def __getattr__(self, name):
        return getattr(self._handle, name)

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        self._handle.close()


def test_a_write_cut_short_leaves_the_file_byte_for_byte(list_file, monkeypatch):
    real_open = io.open

    def failing_open(file, mode="r", *args, **kwargs):
        handle = real_open(file, mode, *args, **kwargs)
        return _DiskFillsUp(handle) if "w" in mode else handle

    monkeypatch.setattr(io, "open", failing_open)
    with pytest.raises(OSError, match="No space left"):
        add_links("naujas.lt", path=list_file)
    monkeypatch.undo()

    assert list_file.read_bytes() == BASE.encode("utf-8")
    assert sorted(p.name for p in list_file.parent.glob("*.tmp")) == []  # no temp file left


def test_two_pastes_at_once_are_both_kept(list_file, monkeypatch):
    """The second paste reads the file only after the first one wrote it. Without the lock
    both read the same original and the later write drops the earlier site."""
    first_read = threading.Event()
    second_read = threading.Event()
    real_parse = sites_file.parse

    def parse(text):
        if threading.current_thread().name == "first" and not first_read.is_set():
            first_read.set()
            # Give the second paste the chance to read the same original, if it can.
            second_read.wait(timeout=1.5)
        elif threading.current_thread().name == "second" and not second_read.is_set():
            second_read.set()
        return real_parse(text)

    monkeypatch.setattr(sites_file, "parse", parse)
    errors: list[BaseException] = []

    def paste(link: str) -> None:
        try:
            add_links(link, path=list_file)
        except BaseException as exc:  # handed to the test thread below
            errors.append(exc)

    first = threading.Thread(target=paste, args=("pirmas.lt",), name="first")
    second = threading.Thread(target=paste, args=("antras.lt",), name="second")
    first.start()
    assert first_read.wait(timeout=5)
    second.start()
    first.join(timeout=10)
    second.join(timeout=10)

    assert errors == []
    names = [s.name for s in parse(list_file.read_text(encoding="utf-8")).sites]
    assert "pirmas.lt" in names and "antras.lt" in names
    assert list_file.read_text(encoding="utf-8").startswith(BASE)


def test_a_write_through_a_link_keeps_the_link(tmp_path):
    real = tmp_path / "backend" / "sites.yml"
    real.parent.mkdir()
    real.write_text(BASE, encoding="utf-8")
    link = tmp_path / "sites.yml"
    link.symlink_to(Path("backend") / "sites.yml")

    add_links("naujas.lt", path=link)

    assert link.is_symlink()
    assert link.resolve() == real.resolve()
    text = real.read_text(encoding="utf-8")
    assert text.startswith(BASE) and "naujas.lt" in text
    assert sorted(p.name for p in tmp_path.iterdir()) == ["backend", "sites.yml"]


def test_the_file_keeps_its_permissions(list_file):
    list_file.chmod(0o664)

    add_links("naujas.lt", path=list_file)

    assert stat.S_IMODE(list_file.stat().st_mode) == 0o664


def test_windows_line_endings_stay_byte_for_byte(tmp_path):
    path = tmp_path / "sites.yml"
    original = BASE.replace("\n", "\r\n").encode("utf-8")
    path.write_bytes(original)

    add_links("naujas.lt", path=path)

    written = path.read_bytes()
    assert written.startswith(original)
    assert [s.name for s in parse(written.decode("utf-8")).sites][-1] == "naujas.lt"


def test_the_add_command_reads_pasted_text_from_stdin(list_file, monkeypatch):
    monkeypatch.setattr("sys.stdin", StringIO("naujas.lt\nhttps://domoplius.lt/x"))
    out = StringIO()
    call_command("sites", "add", "--file", str(list_file), stdout=out)
    assert "added  https://naujas.lt" in out.getvalue()
    assert "already listed as Domoplius.lt" in out.getvalue()
    assert "naujas.lt" in list_file.read_text(encoding="utf-8")
