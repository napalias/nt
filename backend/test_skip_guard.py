"""The skip guard in backend/conftest.py: a skip that is not on ALLOWED_SKIPS fails the run.

It runs a small pytest session of its own (a subprocess in a temporary folder, with the real
conftest's hooks loaded by path), so the guard itself is a check that can fail.
"""

import subprocess
import sys
import textwrap
from pathlib import Path

CONFTEST = Path(__file__).with_name("conftest.py")

# A conftest for the temporary session: the guard's hooks and nothing else of ours.
LOAD_GUARD = f"""
import importlib.util

spec = importlib.util.spec_from_file_location("nt_backend_conftest", {str(CONFTEST)!r})
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)
pytest_runtest_logreport = guard.pytest_runtest_logreport
pytest_collectreport = guard.pytest_collectreport
pytest_sessionfinish = guard.pytest_sessionfinish
pytest_terminal_summary = guard.pytest_terminal_summary
"""


def run_session(tmp_path: Path, test_source: str, allowed: str = "") -> subprocess.CompletedProcess:
    (tmp_path / "conftest.py").write_text(
        LOAD_GUARD + (f"guard.ALLOWED_SKIPS.update({allowed})\n" if allowed else "")
    )
    (tmp_path / "test_sample.py").write_text(textwrap.dedent(test_source))
    # A second module that passes: a session where every module skipped already exits 5.
    (tmp_path / "test_other.py").write_text("def test_other():\n    pass\n")
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:django", "-p", "no:cacheprovider"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=120,
    )


def test_an_unlisted_skip_fails_the_run_and_says_why(tmp_path):
    result = run_session(
        tmp_path,
        """
        import pytest

        def test_ok():
            pass

        def test_skips():
            pytest.skip("repo root is not mounted")
        """,
    )
    assert result.returncode == 1, result.stdout
    assert "2 passed, 1 skipped" in result.stdout
    assert "test_sample.py::test_skips: repo root is not mounted" in result.stdout


def test_a_module_that_skips_itself_at_import_fails_the_run(tmp_path):
    result = run_session(
        tmp_path,
        """
        import pytest

        missing = pytest.importorskip("a_package_that_is_not_installed")

        def test_never_runs():
            pass
        """,
    )
    assert result.returncode == 1, result.stdout
    assert "test_sample.py: could not import 'a_package_that_is_not_installed'" in result.stdout


def test_a_listed_skip_passes(tmp_path):
    result = run_session(
        tmp_path,
        """
        import pytest

        def test_skips_by_design():
            pytest.skip("by design")
        """,
        allowed='{"test_sample.py::test_skips_by_design": "by design"}',
    )
    assert result.returncode == 0, result.stdout
    assert "unlisted skips" not in result.stdout


def test_an_expected_failure_is_not_a_skip(tmp_path):
    result = run_session(
        tmp_path,
        """
        import pytest

        @pytest.mark.xfail(reason="known bug")
        def test_known_bug():
            assert False
        """,
    )
    assert result.returncode == 0, result.stdout


def test_a_run_without_skips_is_untouched(tmp_path):
    result = run_session(tmp_path, "def test_ok():\n    pass\n")
    assert result.returncode == 0, result.stdout


def test_the_real_allowed_skips_each_have_a_reason():
    spec_globals: dict = {}
    exec(compile(CONFTEST.read_text(), str(CONFTEST), "exec"), spec_globals)
    allowed = spec_globals["ALLOWED_SKIPS"]
    assert all(isinstance(reason, str) and len(reason) > 20 for reason in allowed.values())
