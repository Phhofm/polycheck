"""tsc — TypeScript compiler (type checking only).

We run ``tsc --noEmit`` to get the well-known text output:

    path/to/file.ts(12,5): error TS2322: Type 'string' is not assignable to type 'number'.

The (line,col) format in parens differs from mypy's, so it gets its
own parser.
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

from ..finding import Category, Finding, Severity
from .base import Tool, discover_subpackages, npx_command, prefix_subpackage

_TSC_LINE = re.compile(
    r"^(?P<file>[^:(][^:]*?)\((?P<line>\d+),(?P<col>\d+)\):\s*"
    r"(?P<severity>error|warning|info)\s+(?P<code>TS\d+):\s*"
    r"(?P<message>.*)$"
)


class TscTool(Tool):
    name = "tsc"
    category = Category.TYPE
    languages = ["javascript", "typescript"]
    installer = "npm:typescript"

    def is_applicable(self, repo: Path) -> bool:
        return any(True for _ in discover_subpackages(repo, ("tsconfig.json",)))
    def not_applicable_reason(self, repo: Path) -> str | None:
        return "no tsconfig.json (in the repo root or any subpackage)"

    def run(self, repo: Path) -> list[Finding]:
        if shutil.which("tsc") is None and shutil.which("npx") is None:
            return []
        # Prefer the local binary if it exists; fall back to npx (which
        # needs the module name as its first argument).
        findings: list[Finding] = []
        for sub in discover_subpackages(repo, ("tsconfig.json",)):
            if shutil.which("tsc"):
                cmd = ["tsc", "--noEmit", "--pretty", "false", *self.extra_args()]
            else:
                cmd = [*npx_command(), "tsc", "--noEmit", "--pretty", "false", *self.extra_args()]
            out = subprocess.run(
                cmd, cwd=repo / sub, capture_output=True, text=True, timeout=300
            )
            batch = self._parse(out.stdout + "\n" + out.stderr)
            prefix_subpackage(batch, sub)
            findings.extend(batch)
        return findings

    @staticmethod
    def _parse(text: str) -> list[Finding]:
        findings: list[Finding] = []
        for raw in text.splitlines():
            m = _TSC_LINE.match(raw.strip())
            if not m:
                continue
            severity = {
                "error": Severity.HIGH,
                "warning": Severity.MEDIUM,
                "info": Severity.INFO,
            }.get(m.group("severity"), Severity.MEDIUM)
            findings.append(
                Finding(
                    tool="tsc",
                    rule=m.group("code"),
                    severity=severity,
                    category=Category.TYPE,
                    message=m.group("message"),
                    file=m.group("file"),
                    line=int(m.group("line")),
                    column=int(m.group("col")),
                    fixable=False,
                    raw={"line": raw},
                )
            )
        return findings
