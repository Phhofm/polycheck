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
        if self.is_applicable(repo):
            return None
        return "no go.mod (no Go module)"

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
        deepest: dict[str, dict] = {}
        for obj in objects:
            if "finding" not in obj:
                continue
            finding = obj["finding"]
            osv_id = finding.get("osv")
            if not osv_id:
                continue
            trace = finding.get("trace") or []
            position = self._position(trace)
            current = deepest.get(osv_id)
            if current is None or (position and not current.get("_position")):
                deepest[osv_id] = {**finding, "_position": position}
            elif position and current.get("_position"):
                # same OSV called in several places: first position wins
                # (ponytail: per-callsite findings if triage needs them)
                pass
        findings: list[Finding] = []
        for osv_id, finding in sorted(deepest.items()):
            trace = finding.get("trace") or []
            first = trace[0] if trace else {}
            last = trace[-1] if trace else {}
            module = first.get("module") or last.get("module") or "?"
            version = first.get("version") or last.get("version") or "?"
            position = finding.get("_position")
            fixed = finding.get("fixed_version") or ""
            fix = f" (fix: {fixed})" if fixed else ""
            summary = summaries.get(osv_id) or osv_id
            called = position is not None
            findings.append(
                Finding(
                    tool=self.name,
                    rule=osv_id,
                    severity=Severity.CRITICAL if called else Severity.HIGH,
                    category=self.category,
                    message=(
                        f"{module} {version}: {summary[:180]}{fix}"
                        + (" [called]" if called else " [imported/required]")
                    ),
                    file=(position or {}).get("filename") or module,
                    line=(position or {}).get("line") or 0,
                    column=(position or {}).get("column") or 0,
                    fixable=bool(fixed),
                    fix_command=None,
                    doc_url=f"https://pkg.go.dev/vuln/{osv_id}",
                    raw=finding,
                )
            )
        return findings

    @staticmethod
    def _position(trace: list[dict]) -> dict | None:
        """The deepest frame with a source position (the call site)."""
        for frame in reversed(trace):
            position = frame.get("position")
            if position and position.get("filename"):
                return position
        return None
