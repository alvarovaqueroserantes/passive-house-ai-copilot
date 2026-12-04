"""Conservative pytest test-impact selection for local runs and GitHub Actions.

Only changes confined to application Python modules use testmon selection.
Changes to tests, fixtures, configuration, data, dependencies, CI, or an
uncertain Git diff run the entire fast backend suite instead.
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import subprocess
import sys
import unittest
from datetime import datetime, timedelta, timezone
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = REPO_ROOT / "ai-svc"
TESTMON_DB = BACKEND_ROOT / ".testmondata"
BASELINE_FILE = BACKEND_ROOT / ".testmon-baseline.json"
FAST_REPORT_DIR = BACKEND_ROOT / "phpp-graph" / "build" / "gate-reports"
FAST_REPORT = FAST_REPORT_DIR / "fast-suite.xml"
BASELINE_MAX_AGE = timedelta(days=8)
SAFE_SOURCE_ROOTS = ("ai-svc/app/", "ai-svc/phpp-graph/phpp/")
NON_BACKEND_PREFIXES = ("web/", "docs/", ".codebase-memory/")
RISKY_SOURCE_NAMES = {"__init__.py", "config.py", "settings.py", "conftest.py"}


def git(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=REPO_ROOT,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=check,
    )


def resolve_base(base: str | None) -> str | None:
    """Resolve a commit or fetch the requested base; None means fail closed."""
    if not base or set(base) == {"0"}:
        return None

    result = git("rev-parse", "--verify", f"{base}^{{commit}}", check=False)
    if result.returncode == 0:
        return result.stdout.strip()

    if base.startswith("origin/"):
        remote_ref = base.removeprefix("origin/")
    elif base.startswith("refs/remotes/origin/"):
        remote_ref = base.removeprefix("refs/remotes/origin/")
    else:
        remote_ref = base

    fetched = git("fetch", "--no-tags", "--depth=1", "origin", remote_ref, check=False)
    if fetched.returncode != 0:
        return None

    resolved = git("rev-parse", "--verify", "FETCH_HEAD^{commit}", check=False)
    return resolved.stdout.strip() if resolved.returncode == 0 else None


def changed_paths_from_base(resolved: str | None) -> list[str] | None:
    """Get committed and local untracked changes relative to a resolved base."""
    if resolved is None:
        return None

    # Comparing the base to the worktree includes committed, staged, and
    # unstaged tracked changes. CI's worktree is clean, so the same command
    # reduces to base..HEAD there.
    diff = git("diff", "--name-only", "--no-renames", "--diff-filter=ACDMRT", resolved, check=False)
    if diff.returncode != 0:
        return None

    paths = set(filter(None, diff.stdout.splitlines()))
    untracked = git("ls-files", "--others", "--exclude-standard", check=False)
    if untracked.returncode != 0:
        return None
    paths.update(filter(None, untracked.stdout.splitlines()))
    return sorted(paths)


def changed_paths(base: str | None) -> list[str] | None:
    """Get changes relative to a commit/ref; None means fail closed to full."""
    return changed_paths_from_base(resolve_base(base))


def classify(paths: list[str] | None, has_baseline: bool) -> tuple[str, str]:
    """Return (mode, reason): selected, full, or skip-backend."""
    if paths is None:
        return "full", "Base revision or diff unavailable; using the full fast suite."
    if not paths:
        return "full", "No changed paths were found; using the full fast suite."
    if all(
        path.startswith(NON_BACKEND_PREFIXES)
        or path in {"README.md", "CLAUDE.md", "AGENTS.md", "CONTRIBUTING.md"}
        for path in paths
    ):
        return "skip-backend", "Only frontend/documentation paths changed; their checks cover this diff."
    if not all(is_safe_source_path(path) for path in paths):
        return "full", "Change includes tests, config, data, dependencies, or other high-risk files."
    if not has_baseline:
        return "full", "No valid test-impact baseline; running and recording the full fast suite."
    return "selected", "Only application Python modules changed; selecting tests from recorded coverage."


def is_safe_source_path(path: str) -> bool:
    """Exclude test, fixture, and configuration modules from impact selection."""
    source = Path(path)
    parts = {part.lower() for part in source.parts}
    stem = source.stem.lower()
    unsafe_parts = {
        "test", "tests", "testing", "fixtures", "config", "configs",
        "configuration", "settings",
    }
    return (
        path.endswith(".py")
        and path.startswith(SAFE_SOURCE_ROOTS)
        and source.name.lower() not in RISKY_SOURCE_NAMES
        and not parts.intersection(unsafe_parts)
        and not stem.startswith("test_")
        and not stem.endswith("_test")
    )


def database_is_healthy(path: Path = TESTMON_DB) -> bool:
    if not path.is_file():
        return False
    try:
        uri = path.resolve().as_uri() + "?mode=ro"
        with sqlite3.connect(uri, uri=True, timeout=2) as connection:
            return connection.execute("PRAGMA quick_check").fetchone() == ("ok",)
    except (OSError, sqlite3.Error):
        return False


def current_toolchain() -> dict[str, str] | None:
    try:
        return {
            "python": f"{sys.version_info.major}.{sys.version_info.minor}",
            "pytest-testmon": version("pytest-testmon"),
            "coverage": version("coverage"),
        }
    except PackageNotFoundError:
        return None


def baseline_metadata_is_fresh(
    metadata: object,
    toolchain: dict[str, str],
    now: datetime | None = None,
    expected_revision: str | None = None,
) -> bool:
    if not isinstance(metadata, dict) or metadata.get("schema_version") != 1:
        return False
    if metadata.get("scope") != "pytest-default-fast" or metadata.get("toolchain") != toolchain:
        return False
    if expected_revision and metadata.get("source_revision") != expected_revision:
        return False
    try:
        recorded_at = datetime.fromisoformat(str(metadata["recorded_at"]).replace("Z", "+00:00"))
    except (KeyError, TypeError, ValueError):
        return False
    if recorded_at.tzinfo is None:
        return False
    age = (now or datetime.now(timezone.utc)) - recorded_at
    return timedelta(0) <= age <= BASELINE_MAX_AGE


def baseline_is_fresh(
    path: Path = BASELINE_FILE,
    toolchain: dict[str, str] | None = None,
    now: datetime | None = None,
    expected_revision: str | None = None,
) -> bool:
    active_toolchain = toolchain or current_toolchain()
    if not active_toolchain or not database_is_healthy():
        return False
    try:
        metadata = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    return baseline_metadata_is_fresh(metadata, active_toolchain, now, expected_revision)


def write_baseline_metadata(path: Path = BASELINE_FILE) -> bool:
    toolchain = current_toolchain()
    if not toolchain:
        return False
    try:
        source_revision = git("rev-parse", "HEAD").stdout.strip()
    except subprocess.CalledProcessError:
        return False
    metadata = {
        "schema_version": 1,
        "scope": "pytest-default-fast",
        "recorded_at": datetime.now(timezone.utc).isoformat(),
        "source_revision": source_revision,
        "toolchain": toolchain,
    }
    return write_metadata(path, metadata)


def advance_baseline_revision(path: Path = BASELINE_FILE) -> bool:
    """Record a verified web-only commit without claiming a new full test run."""
    try:
        metadata = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(metadata, dict):
            return False
        metadata["source_revision"] = git("rev-parse", "HEAD").stdout.strip()
    except (OSError, json.JSONDecodeError, subprocess.CalledProcessError):
        return False
    return write_metadata(path, metadata)


def write_metadata(path: Path, metadata: dict[str, object]) -> bool:
    temporary = path.with_suffix(path.suffix + ".tmp")
    try:
        temporary.write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
        temporary.replace(path)
        return True
    except OSError:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
        return False


def remove_broken_database(path: Path = TESTMON_DB) -> None:
    for candidate in (path, Path(f"{path}-shm"), Path(f"{path}-wal")):
        try:
            candidate.unlink(missing_ok=True)
        except OSError:
            pass


def report(message: str) -> None:
    print(message, flush=True)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with Path(summary).open("a", encoding="utf-8") as stream:
            stream.write(f"\n{message}\n")


def pytest_command(*options: str) -> list[str]:
    """Build fail-fast pytest runs that retain a machine-readable report."""
    report_arg = "--junitxml=phpp-graph/build/gate-reports/fast-suite.xml"
    return [sys.executable, "-m", "pytest", "-x", *options, report_arg]


def run_pytest(*options: str) -> int:
    env = os.environ.copy()
    env.setdefault("PLATFORM_EVAL_LIVE", "0")
    env.setdefault("PLATFORM_JEV_LIVE", "0")
    FAST_REPORT_DIR.mkdir(parents=True, exist_ok=True)
    FAST_REPORT.unlink(missing_ok=True)
    command = pytest_command(*options)
    print("$ " + " ".join(command), flush=True)
    return subprocess.run(command, cwd=BACKEND_ROOT, env=env).returncode


def run(mode: str, base: str | None) -> int:
    toolchain = current_toolchain()
    if not toolchain:
        report("pytest-testmon/coverage are not installed. Install requirements-test-impact.txt first.")
        return 2

    healthy = database_is_healthy()
    sidecars = (Path(f"{TESTMON_DB}-shm"), Path(f"{TESTMON_DB}-wal"))
    if (TESTMON_DB.exists() or any(path.exists() for path in sidecars)) and not healthy:
        report("Discarding an unreadable test-impact cache and rebuilding it from a full run.")
        remove_broken_database()

    resolved_base = resolve_base(base) if mode != "full" else None
    paths = changed_paths_from_base(resolved_base) if mode != "full" else None
    fresh_baseline = baseline_is_fresh(
        toolchain=toolchain,
        expected_revision=resolved_base if mode == "ci" else None,
    )
    if mode == "full":
        decision, reason = "full", "Explicit full fast-suite run requested."
    else:
        decision, reason = classify(paths, fresh_baseline)

    report(f"Test selection: {decision}. {reason}")

    if decision == "skip-backend":
        if mode == "ci" and fresh_baseline and not advance_baseline_revision():
            report("Backend was skipped, but its test-impact revision marker could not be advanced.")
            return 1
        return 0
    if decision == "full":
        durations = "30" if mode == "full" else "20"
        status = run_pytest(
            "-q", "--tb=short", f"--durations={durations}", "-n", "4", "--testmon", "--testmon-noselect"
        )
        if status == 0 and not write_baseline_metadata():
            report("Tests passed, but the test-impact baseline metadata could not be saved.")
            return 1
        return status

    status = run_pytest(
        "-q", "--tb=short", "--durations=20", "-n", "4", "--testmon-forceselect"
    )
    if status == 5:
        report("Impact selection found no tests; rerunning the full fast suite as a safety fallback.")
        status = run_pytest(
            "-q", "--tb=short", "--durations=20", "-n", "4", "--testmon", "--testmon-noselect"
        )
        if status == 0 and not write_baseline_metadata():
            report("Tests passed, but the test-impact baseline metadata could not be saved.")
            return 1
    elif status == 0 and not advance_baseline_revision():
        report("Selected tests passed, but the test-impact revision marker could not be advanced.")
        return 1
    return status


class ChangeClassificationTests(unittest.TestCase):
    def test_every_pytest_run_stops_after_its_first_failure(self) -> None:
        command = pytest_command("-n", "4", "--testmon")
        self.assertEqual(command[3], "-x")
        self.assertEqual(command[4:], [
            "-n", "4", "--testmon",
            "--junitxml=phpp-graph/build/gate-reports/fast-suite.xml",
        ])

    def test_only_application_modules_can_use_selection(self) -> None:
        self.assertEqual(classify(["ai-svc/app/brain.py"], True)[0], "selected")
        self.assertEqual(classify(["ai-svc/phpp-graph/phpp/graph.py"], True)[0], "selected")

    def test_missing_baseline_forces_full_suite(self) -> None:
        self.assertEqual(classify(["ai-svc/app/brain.py"], False)[0], "full")

    def test_tests_and_non_python_changes_force_full_suite(self) -> None:
        self.assertEqual(classify(["ai-svc/tests/test_api.py"], True)[0], "full")
        self.assertEqual(classify(["ai-svc/app/brain.py", "ai-svc/.env.example"], True)[0], "full")
        self.assertEqual(classify(["ai-svc/app/config.py"], True)[0], "full")
        self.assertEqual(classify(["ai-svc/app/config/feature_flags.py"], True)[0], "full")
        self.assertEqual(classify(["ai-svc/app/tests/test_brain.py"], True)[0], "full")
        self.assertEqual(classify(["ai-svc/app/conftest.py"], True)[0], "full")

    def test_uncertain_or_empty_diff_forces_full_suite(self) -> None:
        self.assertEqual(classify(None, True)[0], "full")
        self.assertEqual(classify([], True)[0], "full")

    def test_frontend_only_changes_skip_backend_suite(self) -> None:
        self.assertEqual(classify(["web/src/app/page.tsx"], True)[0], "skip-backend")
        self.assertEqual(classify(["docs/development.md"], True)[0], "skip-backend")

    def test_baseline_must_be_recent_and_match_toolchain(self) -> None:
        now = datetime(2026, 9, 25, tzinfo=timezone.utc)
        record = {
            "schema_version": 1,
            "scope": "pytest-default-fast",
            "recorded_at": "2026-09-18T00:00:00+00:00",
            "source_revision": "base-commit",
            "toolchain": {"python": "3.11", "pytest-testmon": "2.2.0", "coverage": "7.16.1"},
        }
        toolchain = record["toolchain"]
        self.assertTrue(baseline_metadata_is_fresh(record, toolchain, now))
        record["recorded_at"] = "2026-09-16T00:00:00+00:00"
        self.assertFalse(baseline_metadata_is_fresh(record, toolchain, now))
        record["recorded_at"] = "2026-09-24T00:00:00+00:00"
        self.assertFalse(baseline_metadata_is_fresh(record, {**toolchain, "coverage": "different"}, now))
        self.assertFalse(baseline_metadata_is_fresh(record, toolchain, now, expected_revision="other-commit"))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("ci", "local", "full"))
    parser.add_argument(
        "--base",
        default=None,
        help="Git base commit/ref for local runs (default: origin/dev).",
    )
    args = parser.parse_args()

    if args.mode == "local":
        base = args.base or "origin/dev"
    elif args.mode == "ci":
        base = os.environ.get("PLATFORM_TEST_BASE_SHA")
    else:
        base = None
    return run(args.mode, base)


if __name__ == "__main__":
    if len(sys.argv) == 2 and sys.argv[1] == "--self-test":
        unittest.main(argv=[sys.argv[0]])
    else:
        raise SystemExit(main())
