"""Guard rails around the owner's data (CLAUDE.md rules 4, 7 and 8).

Nothing here tests a feature. Each test fails when someone changes something that must not
change quietly: a new delete path, a new HTTP DELETE route, model/migration drift, or the
geography field that holds every ad's position. A failure is not always a bug: when the change
is intended, add it to the list in this file with a one-line reason, which is the review.
"""

import ast
import io
import re
from pathlib import Path

import pytest
from django.core.management import call_command
from django.db import connection

from apps.listings.models import Listing

BACKEND = Path(__file__).resolve().parents[3]
SCANNED_ROOTS = ("apps", "config")

# Every ORM `.delete(` call outside tests and migrations: (file, function) -> (calls, reason).
# Rule 8 says no code path deletes listings, marks, notes, price history, disliked places or
# saved filters; each entry here deletes something else.
KNOWN_ORM_DELETES: dict[tuple[str, str], tuple[int, str]] = {
    ("apps/classifier/dedup.py", "file_same"): (
        1,
        "an emptied duplicate cluster row, deleted after its ads moved to the kept cluster",
    ),
    ("apps/classifier/services.py", "process_feedback"): (
        1,
        "stored AI evaluations of the ad, so the next run re-evaluates it with the feedback",
    ),
    ("apps/search/api.py", "unexclude_listing"): (
        1,
        "the old un-exclude: DELETE /exclude/{id} removes the ExcludedListing row "
        "(the owner decides whether it becomes a flag)",
    ),
    ("config/celery.py", "prune_stale_scan_tasks"): (
        1,
        "django-celery-beat schedule rows of disabled sources, not the owner's data",
    ),
}

# Every HTTP DELETE route of the API, from the OpenAPI schema: path -> reason.
KNOWN_DELETE_ROUTES: dict[str, str] = {
    "/api/classifier/preferences/{preference_id}": "switches is_active off, keeps the row",
    "/api/exclude/{listing_id}": "deletes the ExcludedListing row (see KNOWN_ORM_DELETES)",
    "/api/searches/{search_id}": "switches the saved filter off, keeps the row and its history",
}


def _python_files():
    for root in SCANNED_ROOTS:
        for path in sorted((BACKEND / root).rglob("*.py")):
            parts = path.relative_to(BACKEND).parts
            if "tests" in parts or "migrations" in parts or path.name == "conftest.py":
                continue
            yield path


def _enclosing_function_names(tree: ast.AST) -> dict[ast.AST, str]:
    """Map every node to the name of the innermost function that holds it ('<module>' if none)."""
    owner: dict[ast.AST, str] = {}

    def visit(node: ast.AST, name: str) -> None:
        for child in ast.iter_child_nodes(node):
            child_name = (
                child.name if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef) else name
            )
            owner[child] = child_name
            visit(child, child_name)

    visit(tree, "<module>")
    return owner


def _found_deletes() -> tuple[dict[tuple[str, str], int], list[str]]:
    calls: dict[tuple[str, str], int] = {}
    raw_sql: list[str] = []
    for path in _python_files():
        relative = path.relative_to(BACKEND).as_posix()
        tree = ast.parse(path.read_text(), filename=relative)
        owner = _enclosing_function_names(tree)
        # `@router.delete("/x")` registers an HTTP route (test_http_delete_routes_are_all_known),
        # it does not delete a row.
        decorators = {
            id(decorator)
            for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef)
            for decorator in node.decorator_list
        }
        for node in ast.walk(tree):
            if id(node) in decorators:
                continue
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in {"delete", "bulk_delete", "_raw_delete"}
            ):
                key = (relative, owner.get(node, "<module>"))
                calls[key] = calls.get(key, 0) + 1
            elif (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and re.search(r"\b(delete\s+from|truncate\s+table)\b", node.value, re.I)
            ):
                raw_sql.append(f"{relative}:{node.lineno}")
    return calls, raw_sql


def test_orm_delete_calls_are_all_known():
    found, raw_sql = _found_deletes()

    new = {key: count for key, count in found.items() if key not in KNOWN_ORM_DELETES}
    changed = {
        key: (count, KNOWN_ORM_DELETES[key][0])
        for key, count in found.items()
        if key in KNOWN_ORM_DELETES and count != KNOWN_ORM_DELETES[key][0]
    }
    assert not new, (
        f"New ORM delete call(s) {new}. Rule 8: nothing is ever deleted. Use is_active or a "
        "status instead, or add the call to KNOWN_ORM_DELETES with the reason."
    )
    assert not changed, f"Number of delete calls changed (found, known): {changed}"
    assert not raw_sql, f"Raw SQL DELETE/TRUNCATE in {raw_sql}. Rule 8: nothing is ever deleted."


def test_known_orm_deletes_still_exist():
    """A stale entry would let the same call come back unnoticed."""
    found, _ = _found_deletes()

    assert sorted(set(KNOWN_ORM_DELETES) - set(found)) == []


def test_http_delete_routes_are_all_known():
    from config.urls import api

    schema = api.get_openapi_schema()
    found = {path for path, methods in schema["paths"].items() if "delete" in methods}

    assert found - set(KNOWN_DELETE_ROUTES) == set(), (
        "New HTTP DELETE route(s). Rule 8: nothing is ever deleted. Make it switch a flag off, "
        "or add it to KNOWN_DELETE_ROUTES with the reason."
    )
    assert set(KNOWN_DELETE_ROUTES) - found == set(), "A known DELETE route is gone: update it."


@pytest.mark.django_db
def test_models_and_migrations_agree():
    """Rule 7: migrations are sacred. A model change without its new migration fails here."""
    out = io.StringIO()
    try:
        call_command("makemigrations", check=True, dry_run=True, stdout=out, stderr=out)
    except SystemExit:
        pytest.fail(f"makemigrations would create migrations:\n{out.getvalue()}")


def test_listing_location_is_geography_in_wgs84():
    """Rule 4: positions are stored as geography in EPSG:4326, never as a projected geometry."""
    field = Listing._meta.get_field("location")

    assert field.geography is True
    assert field.srid == 4326


@pytest.mark.django_db
def test_listing_location_column_is_geography_in_wgs84():
    """The model says so; the database table has to agree."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT srid, type FROM geography_columns "
            "WHERE f_table_name = %s AND f_geography_column = %s",
            [Listing._meta.db_table, "location"],
        )
        row = cursor.fetchone()

    assert row == (4326, "Point")


def test_image_builds_leave_the_backups_out():
    """The dumps in backups/ hold the owner's notes and home point. The Dockerfile copies the
    whole folder into the image, so the ignore file is what keeps them out of a layer."""
    ignored = (BACKEND / ".dockerignore").read_text().splitlines()

    assert "backups/" in ignored
