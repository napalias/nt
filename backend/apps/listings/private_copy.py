"""The guard of every command that writes made-up data: it runs only in the private app copy
that `scripts/wt.sh up` starts, never on the owner's database.

Two independent checks. The private copy carries NT_PRIVATE_APP=1 (the main stack never
does). And the database name: never the live `realestate`, never a restored copy
(scripts/stack.sh tells the owner to point DATABASE_URL at `realestate_restored_<date>` after
a restore, which then IS the live database), and only a `realestate_<checkout>` one.

Used by e2e/seed.py (which clears every table it fills) and `manage.py seed_listings` (which
writes fake ads under real source names that, with nothing ever deleted, would stay for good).
Plain Python with no imports on purpose: e2e/test_harness.py executes this file outside
Django, so the very text the commands run is what it tests.
"""

PRIVATE_MARKER = "NT_PRIVATE_APP"
LIVE_DB_PREFIXES = ("realestate_restored", "realestate_restorecheck")


def refusal(db_name: str, env) -> str | None:
    """Why made-up data must not be written to this database in this environment (`env` is
    os.environ or a dict like it); None when it may."""
    if env.get(PRIVATE_MARKER) != "1":
        return (
            f"{PRIVATE_MARKER}=1 is not set: this is not a private app copy "
            "started by `bash scripts/wt.sh up`."
        )
    if db_name == "realestate" or db_name.startswith(LIVE_DB_PREFIXES):
        return f"database {db_name!r} is, or may be, the live one (the real or a restored copy)."
    if not db_name.startswith("realestate_"):
        return f"database {db_name!r} is not named realestate_<checkout>."
    return None
