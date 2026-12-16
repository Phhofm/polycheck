"""test-slop — flags assertion-less Python tests.

A test that cannot fail proves nothing: the shipped ast-grep rule
``unassertive-test`` (``resources/test_slop_rules.yaml``, package data)
matches ``def test_*`` functions containing neither an ``assert`` nor a
``pytest.raises`` — the assertion-less test shape that survives green
suites while verifying nothing (the SlopCodeBench "tests stay green"
failure mode, applied to the test layer itself).

Applicability: repos with ``test_*.py`` / ``*_test.py`` files. The scan
runs ast-grep (``npm:@ast-grep/cli``) directly when installed, else via
the npx fallback (``npx -p @ast-grep/cli ast-grep`` — the explicit
``-p`` form is required because ``npx ast-grep`` cannot resolve the bin
from the package name). ast-grep's ``--json`` lines are 0-indexed; the
Finding schema is 1-indexed.

The seeded verifier (``polycheck verify-tools``) writes one
assertion-less and one real test and expects exactly the assertion-less
one flagged.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from importlib import resources
from pathlib import Path

from ..finding import Category, Finding, Severity
from .base import Tool, iter_source_files, npx_command

_RULES_FILE = "test_slop_rules.yaml"

_SEVERITY_MAP = {
    "error": Severity.MEDIUM,
    "warning": Severity.LOW,
    "hint": Severity.INFO,
    "info": Severity.INFO,
}


def _rules_path() -> Path:
    """The shipped rule file as a real filesystem path."""
    return Path(str(resources.files("polycheck.tools") / "resources" / _RULES_FILE))


class TestSlopTool(Tool):
    name = "test-slop"
    category = Category.LINT
    languages = ["python"]
    installer = "npm:@ast-grep/cli"

    def is_applicable(self, repo: Path) -> bool:
        return any(
            file.name.startswith("test_") or file.name.endswith("_test.py")
            for file in iter_source_files(repo, ("test_*.py", "*_test.py"))
        )

    def is_installed(self) -> bool:
        # Usable without a global install: npx can fetch and run the
        # CLI package (the runner skips tools that report not-installed).
        return (
            shutil.which(self.binary) is not None
            or shutil.which("npx") is not None
        )

    def _command(self, repo: Path) -> list[str]:
        if shutil.which("ast-grep"):
            return ["ast-grep", "scan", "--rule", str(_rules_path()), "--json"]
        return [
            *npx_command(), "-p", "@ast-grep/cli", "ast-grep",
            "scan", "--rule", str(_rules_path()), "--json",
        ]

    def run(self, repo: Path) -> list[Finding]:
        if shutil.which("ast-grep") is None and shutil.which("npx") is None:
            return []
        cmd = [*self._command(repo), *self.extra_args(), "."]
        # The scan path is "." (relative, with cwd=repo): an absolute
        # path makes ast-grep report ABSOLUTE file paths, which broke
        # the track buckets (tracked files bucketed untracked), the
        # pr change-scope matching, and fingerprint portability
        # (live test #6).
        out = subprocess.run(
            cmd, cwd=repo, capture_output=True, text=True, timeout=300
        )
        # ast-grep scan exits 1 when findings exist (like grep); only
        # worse exits are errors.
        if out.returncode >= 2:
            detail = (out.stderr or out.stdout).strip()[:200]
            raise RuntimeError(
                f"test-slop (ast-grep) exited {out.returncode}: {detail}"
            )
        if not out.stdout.strip():
            return []
        try:
            data = json.loads(out.stdout)
        except json.JSONDecodeError:
            detail = out.stdout.strip()[:200] or out.stderr.strip()[:200]
            raise RuntimeError(
                f"test-slop (ast-grep) produced no JSON report: {detail}"
            ) from None
        if not isinstance(data, list):
            return []
        return [self._parse_hit(hit) for hit in data if isinstance(hit, dict)]

    def _parse_hit(self, hit: dict) -> Finding:
        rule_id = hit.get("ruleId", "test-slop-violation")
        severity = _SEVERITY_MAP.get(
            hit.get("severity", "warning"), Severity.LOW
        )
        start = hit.get("range", {}).get("start", {}) or {}
        # ast-grep --json is 0-indexed; the Finding schema is 1-indexed.
        line = (start.get("line") or 0) + 1
        column = (start.get("column") or 0) + 1
        return Finding(
            tool=self.name,
            rule=rule_id,
            severity=severity,
            category=Category.LINT,
            message=hit.get("message", ""),
            file=hit.get("file"),
            line=line,
            column=column,
            fixable=False,
            doc_url="https://ast-grep.github.io/guide/rule-config.html",
            raw=hit,
        )
