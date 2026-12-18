"""Shared ast-grep scan harness for the slop adapters (ts-slop, test-slop).

Both adapters run the same shape: an ast-grep ``scan`` with a shipped
rule file (package data), ``--json`` output, relative ``.`` scan path
(cwd=repo — live test #6: absolute paths broke track buckets and
fingerprints), and the grep-like exit contract (1 = findings, >= 2 =
error). Only the rule file, the default rule id and applicability
differ — everything mechanical lives here once.
"""
from __future__ import annotations

import abc
import shutil
import subprocess
from importlib import resources
from pathlib import Path

from ..finding import Category, Finding, Severity
from .base import Tool, npm_bin_available, npx_command, parse_json_report

_SEVERITY_MAP = {
    "error": Severity.MEDIUM,
    "warning": Severity.LOW,
    "hint": Severity.INFO,
    "info": Severity.INFO,
}


class AstGrepSlopTool(Tool):
    """Common harness for the ast-grep-backed slop adapters."""

    category = Category.LINT
    installer = "npm:@ast-grep/cli"

    _rules_file = ""
    _default_rule_id = ""

    @abc.abstractmethod
    def is_applicable(self, repo: Path) -> bool: ...

    def is_installed(self) -> bool:
        # Usable without a global install: npx can fetch and run the
        # CLI package (the runner skips tools that report not-installed).
        return npm_bin_available(self.binary)

    def _rules_path(self) -> Path:
        """The shipped rule file as a real filesystem path."""
        return Path(
            str(resources.files("polycheck.tools") / "resources" / self._rules_file)
        )

    def _command(self) -> list[str]:
        if shutil.which("ast-grep"):
            return ["ast-grep", "scan", "--rule", str(self._rules_path()), "--json"]
        return [
            *npx_command(), "-p", "@ast-grep/cli", "ast-grep",
            "scan", "--rule", str(self._rules_path()), "--json",
        ]

    def run(self, repo: Path) -> list[Finding]:
        if not npm_bin_available("ast-grep"):
            return []
        cmd = [*self._command(), *self.extra_args(), "."]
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
                f"{self.name} (ast-grep) exited {out.returncode}: {detail}"
            )
        data = parse_json_report(out, f"{self.name} (ast-grep)")
        if data is None or not isinstance(data, list):
            return []
        return [self._parse_hit(hit) for hit in data if isinstance(hit, dict)]

    def _parse_hit(self, hit: dict) -> Finding:
        rule_id = hit.get("ruleId", self._default_rule_id)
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
