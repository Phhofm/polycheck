"""mypy — Python static type checker.

mypy doesn't have a stable JSON output yet (the ``--output json`` flag
was experimental). We use plain text and parse the well-known
``path:line: severity: message [code]`` format. This format has been
stable across mypy 0.x and 1.x.

mypy has no auto-fix; type errors are reported and the LLM triages.
"""
from __future__ import annotations

import re
import shutil
from pathlib import Path

from ..finding import Category, Finding, Severity
from .base import Tool, iter_source_files, run_tool

# mypy's "file:line[:col]: severity: message" line. The optional error
# code in brackets is parsed separately. The column is optional because
# mypy only emits it with --show-column, which we pass.
_MYPY_LINE = re.compile(
    r"^(?P<file>[^:]+):(?P<line>\d+)(?::(?P<column>\d+))?:\s*"
    r"(?P<severity>error|warning|note):\s*"
    r"(?P<message>.*?)(?:\s*\[(?P<code>[^\]]+)\])?\s*$"
)


class MypyTool(Tool):
    name = "mypy"
    category = Category.TYPE
    languages = ["python"]
    installer = "pipx:mypy"

    def is_applicable(self, repo: Path) -> bool:
        return (repo / "pyproject.toml").exists() or any(repo.glob("**/*.py"))

    def run(self, repo: Path) -> list[Finding]:
        # Explicit project file list: mypy on "." would also walk
        # .venv/site-packages copies under the repo and type-check
        # other people's code.
        files = [
            str(p)
            for p in iter_source_files(repo, ("*.py",))
            # vulture's whitelist fixture intentionally references
            # undefined names - not mypy's business.
            if p.name != ".vulture-whitelist.py"
        ]
        if not files:
            return []
        cmd = ["mypy", "--no-error-summary", "--show-column", *self.extra_args(), *files]
        if shutil.which("mypy") is None:
            return []
        # mypy: 0 = clean, 1 = findings, 2 = fatal error - surface the
        # fatal case, never parse failure as silence.
        out = run_tool(cmd, repo, tool=self.name, ok_codes=(0, 1), timeout=300)
        text = out.stdout + "\n" + out.stderr
        return self._parse(text)

    @staticmethod
    def _parse(text: str) -> list[Finding]:
        findings: list[Finding] = []
        for raw in text.splitlines():
            m = _MYPY_LINE.match(raw.strip())
            if not m:
                continue
            severity = {
                "error": Severity.HIGH,
                "warning": Severity.MEDIUM,
                "note": Severity.INFO,
            }.get(m.group("severity"), Severity.MEDIUM)
            # "import not found" / "library stubs not installed" are
            # environment noise, not code defects. Mark them LOW so
            # they sort below real type errors.
            msg = m.group("message")
            if "Cannot find implementation" in msg or "Library stubs not installed" in msg:
                severity = Severity.LOW
            column_text = m.group("column")
            findings.append(
                Finding(
                    tool="mypy",
                    rule=m.group("code") or "unknown",
                    severity=severity,
                    category=Category.TYPE,
                    message=msg,
                    file=m.group("file"),
                    line=int(m.group("line")),
                    column=int(column_text) if column_text else None,
                    fixable=False,
                    doc_url=f"https://mypy.readthedocs.io/en/stable/_refs.html#code-{m.group('code') or 'unknown'}",
                    raw={"line": raw},
                )
            )
        return findings
