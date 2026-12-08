"""depcheck — find unused / missing JS/TS dependencies.

Parses depcheck's plain text output. Each finding is one line of the
form::

    Missing: package-name
    Unused: another-package
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

from ..finding import Category, Finding, Severity
from .base import PKG_MARKERS, Tool, discover_subpackages, npx_command


class DepcheckTool(Tool):
    name = "depcheck"
    category = Category.DEPS
    languages = ["javascript", "typescript"]
    installer = "npm:depcheck"

    def is_applicable(self, repo: Path) -> bool:
        return any(True for _ in discover_subpackages(repo, PKG_MARKERS))
    def not_applicable_reason(self, repo: Path) -> str | None:
        return "no package.json (in the repo root or any subpackage)"

    def run(self, repo: Path) -> list[Finding]:
        if shutil.which("depcheck") is None and shutil.which("npx") is None:
            return []
        # depcheck's JSON output is unstable across versions, so we
        # use text. -q makes it print only findings. Prefer the local
        # binary; npx needs the module name as its first argument.
        findings: list[Finding] = []
        for sub in discover_subpackages(repo, PKG_MARKERS):
            if shutil.which("depcheck"):
                cmd = ["depcheck", ".", "-q", "--no-dev", *self.extra_args()]
            else:
                cmd = [*npx_command(), "depcheck", ".", "-q", "--no-dev", *self.extra_args()]
            out = subprocess.run(
                cmd, cwd=repo / sub, capture_output=True, text=True, timeout=300
            )
            # depcheck reports package names, not paths - no prefixing.
            # Findings go to stdout; stderr is error text and must not be
            # mis-parsed into phantom dependency findings.
            findings.extend(self._parse(out.stdout))
        return findings

    @staticmethod
    def _parse(text: str) -> list[Finding]:
        findings: list[Finding] = []
        # Current depcheck prints headings ("Unused dependencies",
        # "Missing dependencies") followed by "* package" bullets.
        current: str | None = None
        for raw in text.splitlines():
            line = raw.strip()
            if line.startswith("Missing dependenc"):
                current = "Missing"
                continue
            if line.startswith(("Unused dependenc", "Unused devDependenc")):
                current = "Unused"
                continue
            m = re.match(r"^\*\s*(.+)$", line)
            if current and m:
                kind, pkg = current, m.group(1).strip()
                severity = Severity.MEDIUM if kind == "Missing" else Severity.LOW
                findings.append(
                    Finding(
                        tool="depcheck",
                        rule=f"depcheck-{kind.lower()}",
                        severity=severity,
                        category=Category.DEPS,
                        message=f"{kind} dependency: {pkg}",
                        file=pkg,
                        line=0,
                        column=0,
                        fixable=False,
                        raw={"line": line},
                    )
                )
                continue
            # Legacy one-line format: "Missing: pkg" / "Unused: pkg".
            m = re.match(r"^(Missing|Unused):\s*(.+)$", line)
            if m:
                kind, pkg = m.group(1), m.group(2)
                severity = Severity.MEDIUM if kind == "Missing" else Severity.LOW
                findings.append(
                    Finding(
                        tool="depcheck",
                        rule=f"depcheck-{kind.lower()}",
                        severity=severity,
                        category=Category.DEPS,
                        message=f"{kind} dependency: {pkg}",
                        file=pkg,
                        line=0,
                        column=0,
                        fixable=False,
                        raw={"line": line},
                    )
                )
        return findings
