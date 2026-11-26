"""sites.yml, the owner's site list, against the source registry."""

from io import StringIO

import pytest
from django.core.management import CommandError, call_command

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


def test_the_root_link_points_at_the_same_file():
    root = SITES_FILE.parents[1] / "sites.yml"
    if root.exists():  # the repo root is not mounted in every test container
        assert root.resolve() == SITES_FILE.resolve()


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
