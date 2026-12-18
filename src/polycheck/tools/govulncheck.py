"""govulncheck — Go vulnerability analysis (stdlib + modules).

Runs ``govulncheck -json ./...`` and parses the stream of pretty-printed
JSON objects (config / SBOM / progress / osv / finding — NOT NDJSON:
each object is multi-line, the stream must be decoded incrementally).

The finding objects form a trace hierarchy per vulnerability: module
level, package level, and symbol (called) level with a source position.
The adapter deduplicates to one finding per OSV id at the deepest
available trace:

* called at symbol level (trace carries a source position) → CRITICAL —
  an exploitation path exists in this codebase;
* present at module/package level only → HIGH — exposed dependency, no
  proven call path (ceiling: reachability analysis only, a ponytail-grade
  simplification of govulncheck's own called/imported distinction).

Stdlib findings are real signal (the Go toolchain itself is vulnerable;
fix = upgrade the toolchain), reported against the pseudo-path
``stdlib``. Severity is reachability-based, not CVSS-based: the OSV
severity for every entry is advisory-level and govulncheck does not
map it.

Exit-code contract: govulncheck exits 3 when vulnerabilities were
found (normal), 0 clean; anything else without findings is a failure.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

from ..finding import Category, Finding, Severity
from .base import Tool


class GovulncheckTool(Tool):
    name = "govulncheck"
    category = Category.CVE
    languages = ["go"]
    installer = "go:golang.org/x/vuln/cmd/govulncheck@latest"

    def is_applicable(self, repo: Path) -> bool:
        return (repo / "go.mod").exists()

    def not_applicable_reason(self, repo: Path) -> str | None:
        return self._not_applicable(repo, "no go.mod (no Go module)")

    def run(self, repo: Path) -> list[Finding]:
        if shutil.which(self.binary) is None:
            return []
        out = subprocess.run(
            [self.binary, "-json", "./..."],
            cwd=repo,
            capture_output=True,
            text=True,
            timeout=600,
        )
        stream = out.stdout or ""
        findings = self._parse_stream(stream)
        if out.returncode not in (0, 3) and not findings:
            detail = (out.stderr or stream).strip()[:200]
            raise RuntimeError(f"govulncheck exited {out.returncode}: {detail}")
        return findings

    def _parse_stream(self, stream: str) -> list[Finding]:
        """Incrementally decode the multi-line JSON object stream."""
        objects: list[dict] = []
        decoder = json.JSONDecoder()
        idx = 0
        text = stream.strip()
        while idx < len(text):
            while idx < len(text) and text[idx] in " \n\t\r":
                idx += 1
            if idx >= len(text):
                break
            try:
                obj, end = decoder.raw_decode(text, idx)
            except json.JSONDecodeError:
                break  # trailing partial line (interrupted run) — keep what we have
            objects.append(obj)
            idx = end
        return self._dedupe(objects)

    def _dedupe(self, objects: list[dict]) -> list[Finding]:
        """One finding per OSV id at the deepest available trace."""
        summaries = {
            obj["osv"]["id"]: obj["osv"].get("summary") or ""
            for obj in objects
            if "osv" in obj and obj["osv"].get("id")
        }
        deepest = self._deepest_by_osv(objects)
        return [
            self._finding_for(osv_id, summaries, finding)
            for osv_id, finding in sorted(deepest.items())
        ]

    def _deepest_by_osv(self, objects: list[dict]) -> dict[str, dict]:
        """Keep the first finding per OSV, upgrading to one with a call-site
        position when none of the kept ones has one. Same OSV called in
        several places: first position wins (per-callsite findings if
        triage ever needs them)."""
        deepest: dict[str, dict] = {}
        for obj in objects:
            finding = obj.get("finding") or {}
            osv_id = finding.get("osv")
            if not osv_id:
                continue
            position = self._position(finding.get("trace") or [])
            if self._upgrades(deepest.get(osv_id), position):
                deepest[osv_id] = {**finding, "_position": position}
        return deepest

    @staticmethod
    def _upgrades(current: dict | None, position: dict | None) -> bool:
        """A finding replaces the kept one when it is the first for its
        OSV or the first carrying a call-site position."""
        return current is None or bool(position and not current.get("_position"))

    def _finding_for(
        self, osv_id: str, summaries: dict[str, str], finding: dict
    ) -> Finding:
        trace = finding.get("trace") or []
        position = finding.get("_position")
        fixed = finding.get("fixed_version") or ""
        summary = summaries.get(osv_id) or osv_id
        called = position is not None
        module = self._trace_value(trace, "module")
        version = self._trace_value(trace, "version")
        pos = position or {}
        return Finding(
            tool=self.name,
            rule=osv_id,
            severity=self._vuln_severity(called),
            category=self.category,
            message=(
                f"{module} {version}: {summary[:180]}{self._fix_suffix(fixed)}"
                + self._reach_tag(called)
            ),
            file=pos.get("filename") or module,
            line=pos.get("line") or 0,
            column=pos.get("column") or 0,
            fixable=bool(fixed),
            fix_command=None,
            doc_url=f"https://pkg.go.dev/vuln/{osv_id}",
            raw=finding,
        )

    @staticmethod
    def _vuln_severity(called: bool) -> Severity:
        return Severity.CRITICAL if called else Severity.HIGH

    @staticmethod
    def _fix_suffix(fixed: str) -> str:
        return f" (fix: {fixed})" if fixed else ""

    @staticmethod
    def _reach_tag(called: bool) -> str:
        return " [called]" if called else " [imported/required]"

    @staticmethod
    def _trace_value(trace: list[dict], key: str) -> str:
        """First matching frame value, falling back to the last, else '?'."""
        if not trace:
            return "?"
        return trace[0].get(key) or trace[-1].get(key) or "?"

    @staticmethod
    def _position(trace: list[dict]) -> dict | None:
        """The deepest frame with a source position (the call site)."""
        for frame in reversed(trace):
            position = frame.get("position")
            if position and position.get("filename"):
                return position
        return None
