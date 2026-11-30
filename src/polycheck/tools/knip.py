"""knip — find unused files, exports, and dependencies in JS/TS.

Two output schemas are parsed (the npx fallback floats and upstream
drifted; the seeded verifier caught it on 2026-11-30):

  * knip 5 flat map: ``{"files": [...], "exports": [...], ...}`` with
    entries ``{"filePath": ..., "symbol": ...}``.
  * knip 6 per-file wrapper: ``{"issues": [{"file": "app.js",
    "files": [{"name": ...}], "dependencies": [{"name", "line",
    "col"}], ...}]}`` — categories carry per-item line/col.

Exit contract (pinned live on 6.49.0): 0 = clean, 1 = issues found,
2 = run/config error. exit 1 with an empty stdout is a broken run and
raises — returning "no findings" there would be the silent-nothing
failure mode the seeded verifier exists to prevent.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

from ..finding import Category, Finding, Severity
from .base import PKG_MARKERS, Tool, discover_subpackages, npx_command, prefix_subpackage, run_tool


def _singular(category: str) -> str:
    """dependencies -> dependency (naive rstrip('s') gives 'dependencie')."""
    if category.endswith("ies"):
        return category[:-3] + "y"
    return category.rstrip("s")


# Knip issue type → polycheck (category, severity)
_TYPE_MAP = {
    "files": (Category.DEAD_CODE, Severity.MEDIUM),
    "exports": (Category.DEAD_CODE, Severity.LOW),
    "types": (Category.DEAD_CODE, Severity.LOW),
    "nsExports": (Category.DEAD_CODE, Severity.LOW),
    "nsTypes": (Category.DEAD_CODE, Severity.LOW),
    "dependencies": (Category.DEPS, Severity.MEDIUM),
    "devDependencies": (Category.DEPS, Severity.LOW),
    "optionalPeerDependencies": (Category.DEPS, Severity.LOW),
    "unlisted": (Category.DEPS, Severity.MEDIUM),
    "binaries": (Category.DEPS, Severity.LOW),
    "duplicates": (Category.DEPS, Severity.LOW),
    "enumMembers": (Category.DEAD_CODE, Severity.LOW),
    "classMembers": (Category.DEAD_CODE, Severity.LOW),
    "namespaceMembers": (Category.DEAD_CODE, Severity.LOW),
}


class KnipTool(Tool):
    name = "knip"
    category = Category.DEAD_CODE
    languages = ["javascript", "typescript"]
    installer = "npm:knip"

    def is_installed(self) -> bool:
        # Usable without a global install: run() falls back to npx knip.
        return shutil.which("knip") is not None or shutil.which("npx") is not None

    def is_applicable(self, repo: Path) -> bool:
        return any(True for _ in discover_subpackages(repo, PKG_MARKERS))
    def not_applicable_reason(self, repo: Path) -> str | None:
        return "no package.json (in the repo root or any subpackage)"

    def run(self, repo: Path) -> list[Finding]:
        if shutil.which("knip") is None and shutil.which("npx") is None:
            return []
        findings: list[Finding] = []
        for sub in discover_subpackages(repo, PKG_MARKERS):
            stdout = self._knip_stdout(repo / sub)
            if not stdout:
                continue
            batch = self._findings_from(json.loads(stdout))
            prefix_subpackage(batch, sub)
            findings.extend(batch)
        return findings

    def _knip_stdout(self, cwd: Path) -> str:
        """One knip invocation set in cwd (global binary first, then the
        major-pinned npx fallback); raises on hopeless runs, "" when the
        run is legitimately empty."""
        attempts: list[list[str]] = []
        if shutil.which("knip"):
            attempts.append(["knip", "--reporter=json", "--no-progress", *self.extra_args()])
        if shutil.which("npx"):
            # Pin the major: npx floats to latest otherwise, and a
            # breaking upstream release would silently change the
            # payload the parser is pinned to.
            attempts.append(
                [*npx_command(), "knip@6", "--reporter=json", "--no-progress", *self.extra_args()]
            )
        if not attempts:
            return ""
        out = None
        for cmd in attempts:
            out = run_tool(
                cmd, cwd=cwd, tool=self.name, ok_codes=(0, 1), timeout=300
            )
            if out.stdout.strip():
                return out.stdout
        # rc 1 with an empty stdout is a broken binary (observed live: a
        # global knip crash with a missing oxc-parser native binding) —
        # fall through to the next attempt; if none survives, raise with
        # the real stderr instead of reporting a silent zero.
        detail = (out.stderr or "").strip()[:300] if out else "no output"
        if out is not None and out.returncode == 1:
            raise RuntimeError(f"knip exited 1 with no JSON output: {detail}")
        return ""

    def _findings_from(self, data: dict) -> list[Finding]:
        if isinstance(data.get("issues"), list):
            # knip 6 per-file wrapper.
            return self._findings_v6(data["issues"])
        return self._findings_v5(data)

    def _findings_v6(self, issues: list) -> list[Finding]:
        """knip 6 per-file wrapper: {"issues": [{"file": ..., "files":
        [{"name": ...}], "dependencies": [{"name", "line", "col"}]}]}."""
        findings: list[Finding] = []
        for entry in issues:
            src = entry.get("file")
            for issue_type in _TYPE_MAP:
                for item in entry.get(issue_type) or []:
                    name = (
                        item.get("name") if isinstance(item, dict) else str(item)
                    )
                    category, severity = _TYPE_MAP[issue_type]
                    findings.append(
                        Finding(
                            tool=self.name,
                            rule=issue_type,
                            severity=severity,
                            category=category,
                            message=f"Unused {_singular(issue_type)}: {name}",
                            file=src,
                            line=int(item.get("line", 0) or 0) if isinstance(item, dict) else 0,
                            column=int(item.get("col", 0) or 0) if isinstance(item, dict) else 0,
                            fixable=False,
                            raw=item,
                        )
                    )
        return findings

    def _findings_v5(self, data: dict) -> list[Finding]:
        """Knip v5 schema: {"files": [...], "exports": [...], ...} with
        entries {"filePath": "...", "symbol": "..."}."""
        findings: list[Finding] = []
        for issue_type, items in data.items():
            if not isinstance(items, list):
                continue
            category, severity = _TYPE_MAP.get(issue_type, (Category.DEAD_CODE, Severity.LOW))
            for item in items:
                findings.append(
                    Finding(
                        tool=self.name,
                        rule=issue_type,
                        severity=severity,
                        category=category,
                        message=f"Unused {_singular(issue_type)}: {item.get('symbol') or item.get('filePath')}",
                        file=item.get("filePath"),
                        line=item.get("line", 0),
                        column=item.get("col", 0),
                        fixable=False,
                        raw=item,
                    )
                )
        return findings
