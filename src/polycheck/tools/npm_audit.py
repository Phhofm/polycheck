"""npm audit — scan JS/TS dependencies for known CVEs.

Calls ``npm audit --json``. The output shape is stable across npm
versions 7+: a top-level object with ``vulnerabilities`` (per-package
details) and ``metadata`` (counts). We flatten to one Finding per
vuln×package combo.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

from ..finding import Category, Finding, Severity
from .base import PKG_MARKERS, Tool, discover_subpackages, npm_command

# npm's severity string → our Severity
_NPM_SEV = {
    "critical": Severity.CRITICAL,
    "high": Severity.HIGH,
    "moderate": Severity.MEDIUM,
    "low": Severity.LOW,
    "info": Severity.INFO,
}


class NpmAuditTool(Tool):
    name = "npm-audit"
    category = Category.CVE
    languages = ["javascript", "typescript"]
    installer = None   # npm comes with Node.js; no separate install needed
    binary = "npm"  # the default binary IS the tool name — "npm-audit"
    # is not an executable, so the base is_installed() never matched
    # (live test #7: the tool reported installed=False forever).

    def is_applicable(self, repo: Path) -> bool:
        return any(True for _ in discover_subpackages(repo, PKG_MARKERS))
    def not_applicable_reason(self, repo: Path) -> str | None:
        return "no package.json (in the repo root or any subpackage)"

    def run(self, repo: Path) -> list[Finding]:
        if shutil.which("npm") is None:
            return []
        findings: list[Finding] = []
        for sub in discover_subpackages(repo, PKG_MARKERS):
            out = subprocess.run(
                [*npm_command(), "audit", "--json"],
                cwd=repo / sub, capture_output=True, text=True, timeout=300
            )
            # npm audit exits non-zero on findings; we ignore that.
            if not out.stdout.strip():
                continue
            try:
                data = json.loads(out.stdout)
            except json.JSONDecodeError:
                continue
            findings.extend(self._parse_audit(data))
        return findings

    def _parse_audit(self, data: dict) -> list[Finding]:
        findings: list[Finding] = []
        for pkg_name, info in data.get("vulnerabilities", {}).items():
            severity = _NPM_SEV.get(info.get("severity"), Severity.MEDIUM)
            for via in info.get("via", []):
                if not isinstance(via, dict):
                    continue
                findings.append(
                    Finding(
                        tool=self.name,
                        rule=via.get("source") or "CVE-UNKNOWN",
                        severity=severity,
                        category=self.category,
                        message=f"{pkg_name} {info.get('range','')}: {via.get('title','')}",
                        file=pkg_name,
                        line=0,
                        column=0,
                        fixable=bool(info.get("fixAvailable")),
                        fix_command=f"npm install {pkg_name}@latest",
                        doc_url=via.get("url"),
                        raw=info,
                    )
                )
        return findings
