"""golangci-lint — the Go lint aggregator (default-enabled linters:
errcheck, govet, staticcheck, ineffassign, unused, gosimple).

Runs ``golangci-lint run --output.json.path stdout`` and parses the
JSON report. The stdout stream is the JSON document followed by a
plain-text per-linter summary ("* errcheck: 1") — only the first JSON
document is parsed, the summary text is display output. Exit-code
contract: 1 with findings is normal, 0 clean; any other non-zero exit
without findings is a scan failure.

v2 issue shape: ``FromLinter`` (the rule), ``Text`` (the message),
``Pos`` (1-indexed file position), ``Severity`` (empty unless the
project config sets one — empty maps to MEDIUM, the lint default;
``error`` maps to HIGH).
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

from ..finding import Category, Finding, Severity
from .base import Tool, guard_exit

_SEVERITY_MAP = {"error": Severity.HIGH, "warning": Severity.MEDIUM}


class GolangciLintTool(Tool):
    name = "golangci-lint"
    category = Category.LINT
    languages = ["go"]
    installer = "go:github.com/golangci/golangci-lint/v2/cmd/golangci-lint@latest"

    def is_applicable(self, repo: Path) -> bool:
        return (repo / "go.mod").exists()

    def not_applicable_reason(self, repo: Path) -> str | None:
        return self._not_applicable(repo, "no go.mod (no Go module)")

    def run(self, repo: Path) -> list[Finding]:
        if shutil.which(self.binary) is None:
            return []
        out = subprocess.run(
            [self.binary, "run", "--output.json.path", "stdout"],
            cwd=repo,
            capture_output=True,
            text=True,
            timeout=600,
        )
        findings = self._parse_stdout(out.stdout or "")
        guard_exit(self.name, out, (0, 1), findings)
        return findings

    def _parse_stdout(self, stdout: str) -> list[Finding]:
        """Decode the first JSON document; the trailing summary text is
        display output and stops the incremental decode."""
        doc = self._leading_json(stdout)
        if doc is None:
            return []
        return [self._issue_finding(issue) for issue in doc.get("Issues") or []]

    @staticmethod
    def _leading_json(stdout: str) -> dict | None:
        """The first decoded JSON document when it is an object."""
        text = stdout.strip()
        if not text:
            return None
        try:
            doc, _ = json.JSONDecoder().raw_decode(text)
        except json.JSONDecodeError:
            return None
        return doc if isinstance(doc, dict) else None

    def _issue_finding(self, issue: dict) -> Finding:
        pos = issue.get("Pos") or {}
        severity = _SEVERITY_MAP.get(
            (issue.get("Severity") or "").lower(), Severity.MEDIUM
        )
        return Finding(
            tool=self.name,
            rule=issue.get("FromLinter") or "golangci-lint",
            severity=severity,
            category=self.category,
            message=(issue.get("Text") or "").split("\n")[0],
            file=pos.get("Filename"),
            line=pos.get("Line") or 0,
            column=pos.get("Column") or 0,
            fixable=False,
            fix_command=None,
            doc_url=None,
            raw=issue,
        )
