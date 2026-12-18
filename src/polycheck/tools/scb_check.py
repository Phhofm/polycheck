"""scb-check — SlopCodeBench verbosity and erosion metrics.

We run ``scb-check check .`` (human-readable output) and parse the
finding blocks. scb-check detects duplicated AST blocks (DRY slop),
ast-grep slop patterns (``range(len(x))``, ``dict.get(k, None)``,
trivial wrappers, ...), and erosion: functions whose complexity mass
concentrates above the complexity threshold — the measurable proxies
for AI code slop (see https://www.scbench.ai).

Exit codes: 0 = clean, 1 = findings (normal), 2 = usage error.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

from ..finding import Category, Finding, Severity
from .base import Tool, iter_source_files

_LOC = re.compile(r"^\s*┌─\s*(?P<file>[^:]+):(?P<line>\d+)(?::(?P<col>\d+))?\s*$")
_SLOP = re.compile(r"^warning\[(?P<rule>[^\]]+)\]:\s*(?P<msg>.*)$")
_EROSION = re.compile(r"^(?:cog_)?erosion: function `(?P<name>[^`]+)` exceeds (?P<kind>cognitive )?complexity threshold")
_DUP = re.compile(r"^duplicate-structure: duplicated block \((?P<lines>\d+) lines, (?P<n>\d+) instances\)")
_METRIC = re.compile(r"^=\s*(?P<kind>cognitive complexity|complexity): (?P<value>\d+)")

_SEV = {"warning": Severity.LOW}


class ScbCheckTool(Tool):
    name = "scb-check"
    category = Category.DUPLICATION
    languages = ["python"]  # slop rules are Python-only; clones/erosion are cross-language
    universal = False
    installer = "pipx:scb-check"

    def is_applicable(self, repo: Path) -> bool:
        return next(iter_source_files(repo, ("*.py",)), None) is not None

    def run(self, repo: Path) -> list[Finding]:
        if shutil.which("scb-check") is None:
            return []
        out = subprocess.run(
            ["scb-check", "check", ".", *self.extra_args()],
            cwd=repo, capture_output=True, text=True, timeout=600,
        )
        # Exit 1 = findings exist (normal); 2 = usage error.
        if out.returncode >= 2:
            raise RuntimeError(
                f"scb-check exited {out.returncode}: {(out.stderr or out.stdout).strip()[:200]}"
            )
        findings = self._parse(out.stdout)
        self._collect_metrics(repo)
        return findings

    def _collect_metrics(self, repo: Path) -> None:
        """Publish the SlopCodeBench composites via a second, JSON-report
        invocation. The human output carries no composites; metrics are
        additive — a failed report run never breaks the findings."""
        try:
            out = subprocess.run(
                ["scb-check", "check", ".", "--report", *self.extra_args()],
                cwd=repo, capture_output=True, text=True, timeout=600,
            )
            data = json.loads(out.stdout)
            if isinstance(data, dict):
                self.scan_metrics = data
        except (subprocess.TimeoutExpired, OSError, json.JSONDecodeError, RuntimeError):
            self.scan_metrics = None

    @staticmethod
    def _slop_pending(m: re.Match[str]) -> dict:
        return {
            "rule": m.group("rule"),
            "message": m.group("msg"),
            "severity": Severity.LOW,
            "category": Category.LINT,
        }

    @staticmethod
    def _erosion_pending(m: re.Match[str]) -> dict:
        kind = "cognitive " if m.group("kind") else ""
        return {
            "rule": f"{kind.strip()}-erosion" if kind else "cyclomatic-erosion",
            "message": f"function `{m.group('name')}` exceeds "
            f"{kind}complexity threshold",
            "severity": Severity.MEDIUM,
            "category": Category.COMPLEXITY,
            "await_metric": True,
        }

    @staticmethod
    def _dup_pending(m: re.Match[str]) -> dict:
        return {
            "rule": "duplicate-structure",
            "message": (
                f"duplicated block ({m.group('lines')} lines, "
                f"{m.group('n')} instances)"
            ),
            "severity": Severity.MEDIUM,
            "category": Category.DUPLICATION,
        }

    @staticmethod
    def _attach_location(pending: dict | None, loc: re.Match[str]) -> None:
        """Attach the first location of the pending finding; extra boxes
        (secondary duplicate instances) are ignored."""
        if pending and "file" not in pending:
            pending["file"] = loc.group("file")
            pending["line"] = int(loc.group("line"))
            if loc.group("col"):
                pending["column"] = int(loc.group("col"))

    @staticmethod
    def _complete_metric(pending: dict | None, m: re.Match[str]) -> bool:
        """A metric line completes a pending complexity finding; with no
        pending finding it is ignored (the formats are disjoint)."""
        if pending and pending.get("await_metric"):
            pending["message"] = (
                f"{pending['message']} ({m.group('kind')}: {m.group('value')})"
            )
            return True
        return False

    _PENDING_MAKERS = (
        (_SLOP, "_slop_pending"),
        (_EROSION, "_erosion_pending"),
        (_DUP, "_dup_pending"),
    )

    def _parse(self, text: str) -> list[Finding]:
        findings: list[Finding] = []
        pending: dict | None = None
        for raw in text.splitlines():
            pending = self._advance(raw, pending, findings)
        self._flush(pending, findings)
        return findings

    def _flush(self, pending: dict | None, findings: list) -> None:
        if pending and pending.get("file"):
            findings.append(self._finding(**pending))

    def _advance(
        self, raw: str, pending: dict | None, findings: list,
    ) -> dict | None:
        """One output line against the pending finding: a new finding
        kind flushes the old, location/metric lines enrich it."""
        for pattern, maker_name in self._PENDING_MAKERS:
            m = pattern.match(raw)
            if m:
                self._flush(pending, findings)
                return getattr(self, maker_name)(m)
        if loc := _LOC.match(raw):
            self._attach_location(pending, loc)
        elif m := _METRIC.match(raw):
            if self._complete_metric(pending, m):
                self._flush(pending, findings)
        return pending

    @staticmethod
    def _finding(**kw) -> Finding:
        return Finding(
            tool="scb-check",
            rule=kw["rule"],
            severity=kw["severity"],
            category=kw["category"],
            message=kw["message"],
            file=kw.get("file"),
            line=kw.get("line"),
            column=kw.get("column"),
            fixable=False,
        )
