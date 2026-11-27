"""The nightly database backup must fail closed.

`pg_dump` is mocked at the process boundary (`subprocess.run` in apps.listings.tasks): the fake
writes what a real run would leave at the `--file` path and returns its exit status. No test
runs a real dump or sends a message (`channels.send` is patched).
"""

from __future__ import annotations

import gzip
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from apps.listings import tasks

# pg_dump 17.6+ ends a plain dump with the completion comment and then an \unrestrict line.
COMPLETE_DUMP = (
    b"--\n-- PostgreSQL database dump\n--\n\n\\restrict abc123\n\n"
    b"CREATE TABLE public.t (id integer);\n"
    b"--\n-- PostgreSQL database dump complete\n--\n\n\\unrestrict abc123\n\n"
)
TRUNCATED_DUMP = b"--\n-- PostgreSQL database dump\n--\n\nCREATE TABLE public.t (id inte"

OLD_NAMES = [f"realestate_202611{day:02d}_030000.sql.gz" for day in range(1, 8)]


@pytest.fixture
def backup_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A backup directory holding the seven nightly files that existed before tonight."""
    monkeypatch.setattr(tasks, "BACKUP_DIR", tmp_path)
    for name in OLD_NAMES:
        (tmp_path / name).write_bytes(gzip.compress(COMPLETE_DUMP))
    return tmp_path


def _file_arg(args: list[str]) -> Path:
    for arg in args:
        if arg.startswith("--file="):
            return Path(arg.removeprefix("--file="))
    raise AssertionError(f"pg_dump was not given --file=: {args}")


def fake_pg_dump(content: bytes | None, returncode: int = 0, stderr: str = ""):
    """A stand-in for `subprocess.run` that behaves like pg_dump: it writes `content` gzipped
    to the --file path (None writes nothing) and exits with `returncode`."""
    calls: list[dict] = []

    def run(args, **kwargs):
        calls.append({"args": args, **kwargs})
        assert isinstance(args, list), "pg_dump must be run from an argument list"
        assert not kwargs.get("shell"), "pg_dump must not run through a shell"
        if content is not None:
            _file_arg(args).write_bytes(gzip.compress(content))
        return subprocess.CompletedProcess(args, returncode, "", stderr)

    run.calls = calls
    return run


def _final_files(directory: Path) -> list[str]:
    return sorted(p.name for p in directory.glob("realestate_*.sql.gz"))


def _all_files(directory: Path) -> list[str]:
    return sorted(p.name for p in directory.iterdir())


def _run(fake) -> tuple[dict, object]:
    with (
        patch("apps.listings.tasks.subprocess.run", side_effect=fake) as run,
        patch("apps.listings.channels.send", return_value={"email": "sent"}) as send,
    ):
        result = tasks.nightly_db_backup()
    assert run.call_count == 1
    return result, send


def test_failed_pg_dump_is_an_error_and_keeps_every_old_backup(backup_dir: Path) -> None:
    """pg_dump exits non-zero (here after writing part of a dump, as a full disk does)."""
    fake = fake_pg_dump(TRUNCATED_DUMP, returncode=1, stderr="pg_dump: error: could not write")

    result, send = _run(fake)

    assert result["status"] == "error"
    assert "could not write" in result["message"]
    assert _all_files(backup_dir) == OLD_NAMES  # no new file, no partial file, nothing removed
    assert send.call_count == 1
    subject, text = send.call_args.args[:2]
    assert "atsargin" in subject.lower()
    assert "could not write" in text


@pytest.mark.parametrize(
    "content",
    [TRUNCATED_DUMP, b"", None],
    ids=["no-completion-marker", "empty-dump", "no-file-written"],
)
def test_incomplete_dump_with_exit_zero_is_an_error(backup_dir: Path, content) -> None:
    result, send = _run(fake_pg_dump(content, returncode=0))

    assert result["status"] == "error"
    assert result["message"]
    assert _all_files(backup_dir) == OLD_NAMES
    assert send.call_count == 1


def test_damaged_gzip_is_an_error(backup_dir: Path) -> None:
    def run(args, **kwargs):
        _file_arg(args).write_bytes(gzip.compress(COMPLETE_DUMP)[:-20])
        return subprocess.CompletedProcess(args, 0, "", "")

    result, send = _run(run)

    assert result["status"] == "error"
    assert _all_files(backup_dir) == OLD_NAMES
    assert send.call_count == 1


def test_timeout_is_an_error_and_removes_the_partial_file(backup_dir: Path) -> None:
    def run(args, **kwargs):
        _file_arg(args).write_bytes(gzip.compress(TRUNCATED_DUMP))
        raise subprocess.TimeoutExpired(args, kwargs["timeout"])

    result, send = _run(run)

    assert result["status"] == "error"
    assert _all_files(backup_dir) == OLD_NAMES
    assert send.call_count == 1


def test_a_failed_notification_does_not_hide_the_error(backup_dir: Path) -> None:
    fake = fake_pg_dump(None, returncode=1, stderr="connection refused")
    with (
        patch("apps.listings.tasks.subprocess.run", side_effect=fake),
        patch("apps.listings.channels.send", side_effect=RuntimeError("boom")) as send,
    ):
        result = tasks.nightly_db_backup()

    assert send.call_count == 1
    assert result["status"] == "error"
    assert "connection refused" in result["message"]
    assert _all_files(backup_dir) == OLD_NAMES


def test_success_keeps_a_verified_file_and_rotates_to_the_newest_seven(
    backup_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from django.conf import settings

    db = settings.DATABASES["default"]
    monkeypatch.setitem(db, "PASSWORD", "s3cret")  # restored after the test
    fake = fake_pg_dump(COMPLETE_DUMP)

    result, send = _run(fake)

    assert result["status"] == "ok"
    new = result["file"]
    assert new.startswith("realestate_") and new.endswith(".sql.gz")
    files = _final_files(backup_dir)
    assert files == sorted(OLD_NAMES[1:] + [new])  # the oldest one rotated out
    assert _all_files(backup_dir) == files  # no temporary file left behind
    assert gzip.decompress((backup_dir / new).read_bytes()) == COMPLETE_DUMP
    send.assert_not_called()

    call = fake.calls[0]
    args = call["args"]
    assert args[0] == "pg_dump"
    assert f"--username={db['USER']}" in args
    assert f"--dbname={db['NAME']}" in args
    assert f"--host={db['HOST']}" in args
    assert "--no-owner" in args and "--no-acl" in args
    assert any(a.startswith("--compress=") for a in args)  # gzip-compressed plain SQL
    assert _file_arg(args).name != new  # written under a temporary name first
    assert not any("s3cret" in a for a in args)
    assert call["env"]["PGPASSWORD"] == "s3cret"
    assert call["timeout"] > 0


def test_success_with_fewer_than_seven_backups_removes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tasks, "BACKUP_DIR", tmp_path)
    (tmp_path / OLD_NAMES[0]).write_bytes(gzip.compress(COMPLETE_DUMP))

    result, _ = _run(fake_pg_dump(COMPLETE_DUMP))

    assert result["status"] == "ok"
    assert _final_files(tmp_path) == sorted([OLD_NAMES[0], result["file"]])
