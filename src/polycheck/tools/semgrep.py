"""semgrep — multi-language pattern-based static analyzer.

semgrep's JSON output (``--json``) is an envelope with ``results`` and
``errors`` arrays. We take results only; errors are reported via the
ToolResult.error channel.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

from ..finding import Category, Finding, Severity
from .base import Tool, run_tool

_SEVERITY_MAP = {
    "INFO": Severity.INFO,
    "WARNING": Severity.MEDIUM,
    "ERROR": Severity.HIGH,
}


class SemgrepTool(Tool):
    name = "semgrep"
    category = Category.SECURITY
    languages = [
        "python", "javascript", "typescript", "go", "rust", "java",
        "ruby", "php", "csharp", "kotlin", "swift", "scala",
    ]
    installer = "pipx:semgrep"

    def is_applicable(self, repo: Path) -> bool:
        # semgrep is applicable everywhere there's source code.
        return any(repo.glob("**/*.*"))

    def run(self, repo: Path) -> list[Finding]:
        if shutil.which("semgrep") is None:
            return []
        # Pinned to the registry's p/default ruleset — measured live
        # (2026-12-02): --config=auto's cold registry fetch took 9+
        # minutes once; p/default is 4 s cold AND warm, and the seeded
        # defect is still caught. Deterministic > adaptive.
        # The pinned config covers most common patterns without
        # requiring users to download the full ruleset.
        cmd = [
            "semgrep", "scan",
            "--config", "p/default",
            "--json",
            "--quiet",
            "--error",    # exit non-zero on findings so we can ignore the code
            "--no-rewrite-rule-ids",
            # Never scan polycheck's own artifacts or vendored trees.
            "--exclude=polycheck-reports/**",
            "--exclude=.polycheck/**",
            "--exclude=.venv/**",
            "--exclude=node_modules/**",
            "--exclude=dist/**",
            "--exclude=vendor/**",
        ]
        # semgrep: 0 = clean, 1 = findings, anything else = crashed or a
        # broken config - surface it, never parse failure as silence.
        out = run_tool(cmd, repo, tool=self.name, ok_codes=(0, 1), timeout=600)
        if not out.stdout.strip():
            return []
        try:
            data = json.loads(out.stdout)
        except json.JSONDecodeError as e:
            raise RuntimeError(f"{self.name}: invalid JSON output: {e}") from e

        findings: list[Finding] = []
        for r in data.get("results", []):
            extra = r.get("extra", {})
            severity = _SEVERITY_MAP.get(extra.get("severity", "WARNING"), Severity.MEDIUM)
            # start/end live on the result object, not under `extra`
            # (cross-model audit against real semgrep 1.x output, 0.3.4).
            start = r.get("start", {}) or {}
            findings.append(
                Finding(
                    tool=self.name,
                    rule=r.get("check_id", "?").rsplit(".", 1)[-1],
                    severity=severity,
                    category=Category.SECURITY,
                    message=extra.get("message", "").splitlines()[0] if extra.get("message") else "",
                    file=r.get("path"),
                    line=start.get("line"),
                    column=start.get("col"),
                    fixable=bool(extra.get("fix")),
                    fix_command=None,
                    doc_url=r.get("check_id"),
                    raw=r,
                )
            )
        return findings
