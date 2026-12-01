"""tsc — TypeScript compiler (type checking only).

We run ``tsc --noEmit`` to get the well-known text output:

    path/to/file.ts(12,5): error TS2322: Type 'string' is not assignable to type 'number'.

The (line,col) format in parens differs from mypy's, so it gets its
own parser.
"""
from __future__ import annotations

import json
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
    _binary = "tsc"
    category = Category.TYPE
    languages = ["javascript", "typescript"]
    installer = "npm:typescript"

    def is_applicable(self, repo: Path) -> bool:
        return any(True for _ in discover_subpackages(repo, ("tsconfig.json",)))
    def not_applicable_reason(self, repo: Path) -> str | None:
        return "no tsconfig.json (in the repo root or any subpackage)"

    def _select_subpackages(self, repo: Path) -> list[Path]:
        """Subpackages this tool type-checks. tsc defers to vue-tsc
        where the project type-checks with it (the superset: same .ts
        errors plus the SFCs) — double-reporting avoided."""
        return [
            sub for sub in discover_subpackages(repo, ("tsconfig.json",))
            if not _declares_vue_tsc(repo / sub / "package.json")
        ]

    def run(self, repo: Path) -> list[Finding]:
        if shutil.which(self._binary) is None and shutil.which("npx") is None:
            return []
        # Prefer the local binary if it exists; fall back to npx (which
        # needs the module name as its first argument).
        findings: list[Finding] = []
        for sub in self._select_subpackages(repo):
            if shutil.which(self._binary):
                cmd = [self._binary, "--noEmit", "--pretty", "false", *self.extra_args()]
            else:
                cmd = [*npx_command(), self._binary, "--noEmit", "--pretty", "false", *self.extra_args()]
            out = subprocess.run(
                cmd, cwd=repo / sub, capture_output=True, text=True, timeout=300
            )
            batch = self._parse(out.stdout + "\n" + out.stderr, tool=self.name)
            prefix_subpackage(batch, sub)
            findings.extend(batch)
        return findings

    @staticmethod
    def _parse(text: str, tool: str = "tsc") -> list[Finding]:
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
                    tool=tool,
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
        return findings


def _declares_vue_tsc(pkg_path: Path) -> bool:
    """True when the package.json declares vue-tsc (dev or normal
    dependencies) — the marker that the project type-checks with it."""
    if not pkg_path.exists():
        return False
    try:
        deps = json.loads(pkg_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return any(
        "vue-tsc" in (deps.get(section) or {})
        for section in ("devDependencies", "dependencies")
    )
