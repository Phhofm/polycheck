"""markdownlint-cli2 — deterministic Markdown linting.

Docs rot is code rot: LLMs hallucinate, linters don't. markdownlint-cli2
checks heading structure, duplicates, link syntax, and whitespace with
fixed rules — the documentation cousins of the code analyzers.

Real-output facts pinned here (markdownlint-cli2 v0.24.2, captured live):

  * Findings print to **stderr**, one line each:
      ``file:line[:col] error MD001/heading-increment Message [Context: ...]``
    stdout carries only the banner and the summary. The parser reads BOTH
    streams so a future version that moves the stream still parses.
  * exit 0 = clean, exit 1 = findings, anything else = run error —
    surface it, never parse failure as silence (gitleaks precedent).
  * MD013 (line-length) IS enabled by default (verified with a 134-char
    line: ``Expected: 80``) and floods real repos with style findings
    (117 on this repo alone), so the adapter passes a base ``--config``
    muting it — a repo's own markdownlint config overrides the base
    (verified: repo ``line_length: 120`` beat the base).
  * ``.gitignore`` is NOT honored — gitignored md files are linted; the
    runner's track buckets classify those findings as ``ignored``.
  * Globs are extended by the shared EXCLUDED_DIRS denylist (``#dir``
    negation) so generated/vendored trees are not linted.
  * Formatting-preference rules (list indent/style, table column style,
    blank-line placement) map to LOW — visible, never gate-relevant.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from ..finding import Category, Finding, Severity
from .base import EXCLUDED_DIRS, Tool, iter_source_files, npx_command

_LINE = re.compile(
    r"^(?P<file>[^:]+):(?P<line>\d+)(?::(?P<col>\d+))?\s+"
    r"(?P<severity>\w+)\s+(?P<rule>MD\d+)(?:/\S+)*\s+"
    r"(?P<message>\S.*?)\s*$"
)

_WORD_SEVERITY = {
    "error": Severity.MEDIUM,
    "warning": Severity.LOW,
    "info": Severity.INFO,
}

# Formatting preferences, not rot: measured style-noise families on this
# repo (MD007 x120, MD031 x71, MD032 x68, MD004 x68, MD060 x32) plus the
# line-length rule the base config mutes. Visible as LOW, never gate.
_LOW_RULES = frozenset({
    "MD013", "MD007", "MD004", "MD060", "MD022", "MD031", "MD032",
})

# Base config only — repo configs override it (verified live).
_BASE_CONFIG = {"MD013": False}


def parse_markdownlint_output(text: str, *, tool: str) -> list[Finding]:
    """Parse markdownlint-cli2 finding lines; ignore banner/summary noise."""
    findings: list[Finding] = []
    for raw in text.splitlines():
        m = _LINE.match(raw.strip())
        if not m:
            continue
        rule = m.group("rule")
        findings.append(
            Finding(
                tool=tool,
                rule=rule,
                severity=(
                    Severity.LOW
                    if rule in _LOW_RULES
                    else _WORD_SEVERITY.get(m.group("severity"), Severity.MEDIUM)
                ),
                category=Category.LINT,
                message=m.group("message"),
                file=m.group("file"),
                line=int(m.group("line")),
                column=int(m.group("col")) if m.group("col") else None,
                fixable=False,
                raw={"line": raw},
            )
        )
    return findings


class MarkdownlintTool(Tool):
    name = "markdownlint-cli2"
    category = Category.LINT
    languages = ["markdown"]
    installer = "npm:markdownlint-cli2"

    def is_installed(self) -> bool:
        # Usable without a global install: run() falls back to npx.
        return (
            shutil.which("markdownlint-cli2") is not None
            or shutil.which("npx") is not None
        )

    def is_applicable(self, repo: Path) -> bool:
        return any(True for _ in iter_source_files(repo, ("*.md",)))

    def not_applicable_reason(self, repo: Path) -> str | None:
        return "no markdown files (*.md)"

    def run(self, repo: Path) -> list[Finding]:
        if not self.is_installed():
            return []
        binary = shutil.which("markdownlint-cli2")
        base = [binary] if binary else [*npx_command(), "markdownlint-cli2"]
        # The negations must match at ANY depth: a plain "#node_modules"
        # only prunes the root copy, and a monorepo's nested
        # node_modules flooded real reports with 104k dependency-doc
        # findings (external live test #10, ionic-vue-new).
        globs = ["**/*.md", *(f"#**/{d}" for d in sorted(EXCLUDED_DIRS))]
        config_path = ""
        try:
            with tempfile.NamedTemporaryFile(
                "w", suffix=".json", prefix="polycheck-markdownlint-",
                delete=False, encoding="utf-8",
            ) as fh:
                json.dump(_BASE_CONFIG, fh)
                config_path = fh.name
            out = subprocess.run(
                [*base, *globs, "--config", config_path, *self.extra_args()],
                cwd=repo, capture_output=True, text=True, timeout=300,
            )
        finally:
            if config_path:
                Path(config_path).unlink(missing_ok=True)
        if out.returncode not in (0, 1):
            detail = (out.stderr or out.stdout).strip()[:300]
            raise RuntimeError(f"markdownlint-cli2 exited {out.returncode}: {detail}")
        # Findings live on stderr in v0.24.2; parse both streams so a
        # version that moves them still parses.
        return parse_markdownlint_output(f"{out.stdout}\n{out.stderr}", tool=self.name)
