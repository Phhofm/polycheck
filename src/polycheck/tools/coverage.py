"""Test-coverage measurement — the one quality signal no static tool sees.

Static analyzers read code; only the test suite can say which code the
tests actually exercise. This adapter runs the project's own suite
under ``coverage``, then reports per-file coverage gaps: untested
modules (MEDIUM) and partially covered ones (LOW), plus a
``coverage_percent`` scan metric for the report's metric table.

Deliberately deep-only: it executes the user's test suite, which is
far too slow for the default scan and pointless in the fast pr gate
(``DEEP_ONLY_TOOLS`` in profiles). It is also deliberately tolerant of
failing tests — test failures are pytest's business; this adapter
reports coverage only. Requires ``coverage`` and ``pytest`` in the
environment polycheck runs from (the user's, not polycheck's venv).

Universal candidacy (monorepo field case, 2026-12-22): a deep scan of
a no-Python repo must show the coverage row with an honest
not-applicable reason, never silence. Applicability and execution are
per package: every directory with a Python manifest (root reported as
``.``) that holds tests/ or test/ (or declares tool.pytest) gets its
own suite run with ``--source`` scoped to that package.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from pathlib import Path

from ..finding import Category, Finding, Severity
from .base import Tool, all_on_path, discover_subpackages, prefix_subpackage

_PY_MARKERS = ("pyproject.toml", "setup.py", "setup.cfg",
               "tox.ini", "pytest.ini")


class CoverageTool(Tool):
    name = "coverage"
    category = Category.TEST_COVERAGE
    languages = ["python"]
    universal = True  # deep scans show the row (or its reason) everywhere

    def is_applicable(self, repo: Path) -> bool:
        """Applicable when any package (root or subpackage) has tests
        to measure."""
        return bool(self._test_packages(repo))

    def not_applicable_reason(self, repo: Path) -> str | None:
        return self._not_applicable(
            repo,
            "no Python test suite (tests/ or test/ directory, or "
            "tool.pytest in pyproject.toml) at the repo root or in "
            "any subpackage",
        )

    def _test_packages(self, repo: Path) -> list[Path]:
        """Packages (repo-relative, root as ``.``) with a Python test
        suite. The root always gets the historical root-only check; a
        root without a manifest but with tests/ still qualifies."""
        subs = discover_subpackages(repo, _PY_MARKERS)
        if Path(".") not in subs:
            subs.append(Path("."))
        return [sub for sub in subs if self._has_py_tests(repo / sub)]

    @staticmethod
    def _has_py_tests(pkg: Path) -> bool:
        if (pkg / "tests").is_dir() or (pkg / "test").is_dir():
            return True
        pyproject = pkg / "pyproject.toml"
        return pyproject.is_file() and "tool.pytest" in pyproject.read_text(
            encoding="utf-8", errors="ignore"
        )

    def is_installed(self) -> bool:
        """The suite runs in polycheck's invocation environment: both
        ``coverage`` and ``pytest`` must be importable there."""
        return all_on_path("coverage", "pytest")

    def install_hint(self) -> str:
        return (
            "pip install coverage pytest (in the environment you run "
            "polycheck from - this adapter executes YOUR test suite)"
        )

    def can_auto_install(self) -> bool:
        # Installing test tooling into the user's environment from a
        # static-analysis run is a consent-class decision, not a
        # package fetch - the guided flow asks instead.
        return False

    def _uncovered_finding(self, rel: str, entry: dict) -> Finding | None:
        """One file's uncovered-statements finding; None when covered."""
        summary = entry.get("summary", {})
        missing = summary.get("missing_lines", 0)
        if missing <= 0:
            return None
        statements = summary.get("num_statements", 0)
        first_missing = (entry.get("missing_lines") or [1])[0]
        fully_untested = summary.get("covered_lines", 0) == 0
        severity = Severity.MEDIUM if fully_untested else Severity.LOW
        message = (
            f"untested module: {missing}/{statements} statements "
            "have no test coverage"
            if fully_untested
            else (
                f"{missing}/{statements} statements uncovered "
                f"({summary.get('percent_covered', 0):.0f}% covered)"
            )
        )
        return Finding(
            tool=self.name,
            rule="COV-UNCOVERED",
            severity=severity,
            category=self.category,
            file=rel,
            line=max(int(first_missing), 1),
            message=message,
        )

    def run(self, repo: Path) -> list[Finding]:
        findings: list[Finding] = []
        statements = covered = 0.0
        files_uncovered = 0
        for sub in self._test_packages(repo):
            batch, pkg = self._run_package(repo / sub)
            prefix_subpackage(batch, sub)
            findings.extend(batch)
            statements += pkg.get("num_statements", 0)
            covered += pkg.get("covered_lines", 0)
            files_uncovered += pkg.get("files_uncovered", 0)
        self.scan_metrics = {
            "coverage_percent": round(
                100.0 * covered / statements if statements else 0.0, 1),
            "files_uncovered": files_uncovered,
        }
        return findings

    def _run_package(self, pkg: Path) -> tuple[list[Finding], dict]:
        """Run one package's suite under coverage; returns (findings,
        totals) with the package's statement totals for aggregation."""
        findings: list[Finding] = []
        tmp = Path(tempfile.mkdtemp(prefix="polycheck-cov-"))
        data_file = pkg / ".coverage"
        # config may be None when the adapter is instantiated directly
        # (verify-tools, smoke tests): fall back to the runner default.
        timeout = getattr(self.config, "timeout", None) or 600
        try:
            suite = subprocess.run(
                ["coverage", "run", "--source", str(pkg), "-m", "pytest",
                 "-q"],
                cwd=pkg,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
            if suite.returncode not in (0, 1, 5):
                raise RuntimeError(
                    f"coverage run -m pytest exited {suite.returncode}: "
                    f"{(suite.stderr or suite.stdout).strip()[:200]}"
                )

            report = tmp / "coverage.json"
            subprocess.run(
                ["coverage", "json", "-o", str(report)],
                cwd=pkg,
                capture_output=True,
                text=True,
                timeout=120,
                check=True,
            )
            data = json.loads(report.read_text(encoding="utf-8"))

            totals = data.get("totals", {})
            totals["files_uncovered"] = sum(
                1
                for f in data.get("files", {}).values()
                if f.get("summary", {}).get("missing_lines", 0) > 0
            )

            for rel, entry in sorted(data.get("files", {}).items()):
                finding = self._uncovered_finding(rel, entry)
                if finding is not None:
                    findings.append(finding)
            return findings, totals
        finally:
            data_file.unlink(missing_ok=True)
            shutil.rmtree(tmp, ignore_errors=True)
