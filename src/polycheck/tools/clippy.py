"""clippy — the definitive Rust linter, via ``cargo clippy``.

Runs ``cargo clippy --message-format json --all-targets`` in the repo
root (workspace-aware: all members are linted in one pass) and parses
the NDJSON compiler messages. Kept diagnostics are code-bearing lint
and compiler messages — ``clippy::*`` lints and ``rustc`` lints alike;
rendered help/note lines and compile-abort summaries (no code span)
are noise, not findings.

Severity: compiler errors HIGH, warnings MEDIUM — matching the ruff
adapter's error/warning split. Exit-code contract: cargo exits 0 on
warnings and 101 on compile errors; 101 is normal when the lint run
found errors (the errors themselves are the findings), any other
non-zero exit is a scan failure.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

from ..finding import Category, Finding, Severity
from .base import Tool


class ClippyTool(Tool):
    name = "clippy"
    category = Category.LINT
    languages = ["rust"]
    installer = None  # clippy ships with the repo's own rustup toolchain

    def is_applicable(self, repo: Path) -> bool:
        return (repo / "Cargo.toml").exists()

    def not_applicable_reason(self, repo: Path) -> str | None:
        if self.is_applicable(repo):
            return None
        return "no Cargo.toml (no Rust manifest)"

    def is_installed(self) -> bool:
        # clippy rides the rustup toolchain: cargo present + the clippy
        # component (clippy-driver) installed. A cargo without the
        # component is a partial toolchain — point at the component.
        return shutil.which("cargo") is not None and shutil.which(
            "clippy-driver"
        ) is not None

    def install_hint(self) -> str:
        if shutil.which("cargo") is None:
            return "install Rust via rustup (https://rustup.rs)"
        return "rustup component add clippy"

    def run(self, repo: Path) -> list[Finding]:
        out = subprocess.run(
            ["cargo", "clippy", "--message-format", "json", "--all-targets"],
            cwd=repo,
            capture_output=True,
            text=True,
            timeout=600,
        )
        findings = self._parse_lines(
            line for line in (out.stdout or "").splitlines() if line.strip()
        )
        if out.returncode not in (0, 101) and not findings:
            detail = (out.stderr or out.stdout).strip()[:200]
            raise RuntimeError(f"clippy exited {out.returncode}: {detail}")
        return findings

    def _parse_lines(self, lines) -> list[Finding]:
        findings: list[Finding] = []
        for line in lines:
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            if obj.get("reason") != "compiler-message":
                continue
            message = obj.get("message") or {}
            level = message.get("level")
            if level not in ("warning", "error"):
                continue  # note/help/failure-note are advice, not findings
            code = (message.get("code") or {}).get("code")
            if not code:
                continue  # compile-abort summaries, not lint diagnostics
            span = self._primary_span(message)
            findings.append(
                Finding(
                    tool=self.name,
                    rule=code,
                    severity=Severity.HIGH if level == "error" else Severity.MEDIUM,
                    category=self.category,
                    message=(message.get("message") or "").split("\n")[0],
                    file=span.get("file_name"),
                    line=span.get("line_start"),
                    column=span.get("column_start") or 0,
                    fixable=False,
                    fix_command=None,
                    doc_url=None,
                    raw=message,
                )
            )
        return findings

    @staticmethod
    def _primary_span(message: dict) -> dict:
        for span in message.get("spans") or []:
            if span.get("is_primary"):
                return span
        return (message.get("spans") or [{}])[0] if message.get("spans") else {}
