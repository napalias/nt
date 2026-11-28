"""manage.py seed_listings writes made-up ads under real source names, and nothing is ever
deleted (CLAUDE.md rule 8), so it must refuse every database but a private app copy, by the
same guard as the e2e seed (ingest review F6)."""

import ast
from io import StringIO
from pathlib import Path

import pytest
from django.core.management import CommandError, call_command
from django.db import connection

from apps.listings import private_copy
from apps.listings.models import Listing
from apps.listings.private_copy import refusal

pytestmark = pytest.mark.django_db


@pytest.fixture
def database(monkeypatch):
    """Pretend the connection's database has another name (only the guard reads it)."""

    def name(value: str) -> None:
        monkeypatch.setitem(connection.settings_dict, "NAME", value)

    return name


def seed(count: int = 3) -> str:
    out = StringIO()
    call_command("seed_listings", str(count), stdout=out)
    return out.getvalue()


def test_refuses_the_live_database(monkeypatch, database):
    monkeypatch.setenv("NT_PRIVATE_APP", "1")
    database("realestate")

    with pytest.raises(CommandError, match="live"):
        seed()

    assert not Listing.objects.exists()


def test_refuses_a_restored_copy(monkeypatch, database):
    """After a restore the owner points DATABASE_URL at this name: it IS the live data."""
    monkeypatch.setenv("NT_PRIVATE_APP", "1")
    database("realestate_restored_20261127")

    with pytest.raises(CommandError):
        seed()

    assert not Listing.objects.exists()


def test_refuses_without_the_private_app_marker(monkeypatch, database):
    monkeypatch.delenv("NT_PRIVATE_APP", raising=False)
    database("realestate_agent_x")

    with pytest.raises(CommandError, match="NT_PRIVATE_APP"):
        seed()

    assert not Listing.objects.exists()


@pytest.mark.parametrize(
    ("db_name", "env", "allowed"),
    [
        ("realestate_agent_x", {"NT_PRIVATE_APP": "1"}, True),
        ("realestate", {"NT_PRIVATE_APP": "1"}, False),
        ("realestate_restorecheck_20261127_101500", {"NT_PRIVATE_APP": "1"}, False),
        ("test_realestate_x", {"NT_PRIVATE_APP": "1"}, False),
        ("realestate_agent_x", {"NT_PRIVATE_APP": "0"}, False),
        ("realestate_agent_x", {}, False),
    ],
)
def test_the_shared_guard(db_name, env, allowed):
    assert (refusal(db_name, env) is None) is allowed


def test_the_shared_guard_runs_without_django_or_imports():
    """e2e/test_harness.py executes the file outside Django, as plain text."""
    source = Path(private_copy.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)
    assert not [n for n in ast.walk(tree) if isinstance(n, ast.Import | ast.ImportFrom)]
    namespace: dict = {}
    exec(compile(source, private_copy.__file__, "exec"), namespace)  # noqa: S102
    assert namespace["refusal"]("realestate", {"NT_PRIVATE_APP": "1"})


def test_seeds_a_private_app_copy(monkeypatch, database):
    monkeypatch.setenv("NT_PRIVATE_APP", "1")
    database("realestate_agent_x")

    out = seed(3)

    assert Listing.objects.filter(source_id__startswith="SEED-").count() == 3
    assert "Seeded 3 new listings" in out
