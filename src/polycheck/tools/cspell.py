"""cspell — deterministic spell checking for code and docs.

The on-theme value for the AI-slop fleet: hallucinated identifiers and
typos in comments, strings and docs (verified live: `caluclate`,
`reuslts`, `Werification` are caught WITH fix suggestions).

Output facts pinned live (cspell-cli v9.x):

  * No --json option; the human lines are regular:
      ``path:line:col - Unknown word (word) [fix: (suggestion)]``
    plus the summary line ``CSpell: Files checked: N, ...`` (skipped).
  * exit 0 = clean, 1 = findings (like grep), worse = error.
  * node_modules is NOT ignored by default — the shared EXCLUDED_DIRS
    negations prune nested copies (the markdownlint depth lesson).
  * Severity LOW: unknown words flood real repos (technical terms) —
    visible, never gate-relevant; repos tune via their own
    ``cspell.json``, which the CLI reads automatically.
"""
from __future__ import annotations

import re
import shutil
from pathlib import Path

from ..finding import Category, Finding, Severity
from .base import EXCLUDED_DIRS, Tool, npm_bin_available, npx_command, run_tool

_TEXT_GLOBS = (
    "**/*.py", "**/*.md", "**/*.js", "**/*.jsx", "**/*.ts", "**/*.tsx",
    "**/*.css", "**/*.scss", "**/*.html", "**/*.yml", "**/*.yaml", "**/*.sh",
)

_CSPELL_LINE = re.compile(
    r"^(?P<file>[^:][^:]*?):(?P<line>\d+):(?P<col>\d+)\s+-\s+"
    r"Unknown word \((?P<word>[^)]+)\)"
    r"(?:.*fix: \((?P<sug>[^)]+)\))?"
)


class CspellTool(Tool):
    name = "cspell"
    _binary = "cspell-cli"
    universal = True
    category = Category.LINT
    installer = "npm:cspell-cli"

    def is_applicable(self, repo: Path) -> bool:
        del repo  # universal: text files exist in every repo
        return True

    def run(self, repo: Path) -> list[Finding]:
        if not npm_bin_available(self._binary):
            return []
        globs = [
            *_TEXT_GLOBS,
            *(f"!**/{d}/**" for d in sorted(EXCLUDED_DIRS)),
        ]
        if shutil.which(self._binary):
            base = [self._binary]
        else:
            base = [*npx_command(), "cspell-cli"]
        out = run_tool(
            [*base, "lint", *globs, "--no-progress", *self.extra_args()],
            cwd=repo, tool=self.name, ok_codes=(0, 1), timeout=300,
        )
        findings = self._parse(out.stdout + "\n" + out.stderr)
        # A spell flood without any cspell configuration is a config
        # gap, not a code finding — say which file fixes it (field
        # case: 81,413 findings on a repo without cspell.json).
        if len(findings) > 500 and not (
                repo / "cspell.json").exists() and not (
                repo / "cspell.config.yaml").exists():
            self.scan_metrics = {"message": (
                f"{len(findings)} spell findings and no cspell.json in "
                "this repo — dictionaries, ignorePaths, and product "
                "words belong there; a language dictionary imports via "
                "npm i -D @cspell/dict-<lang> (see DOCS, cspell section)"
            )}
        return findings

    @staticmethod
    def _parse(text: str, tool: str = "cspell") -> list[Finding]:
        findings: list[Finding] = []
        for raw in text.splitlines():
            m = _CSPELL_LINE.match(raw.strip())
            if not m:
                continue
            word = m.group("word")
            message = f"Unknown word '{word}'"
            if m.group("sug"):
                message += f" — did you mean '{m.group('sug')}'?"
            findings.append(
                Finding(
                    tool=tool,
                    rule="unknown-word",
                    severity=Severity.LOW,
                    category=Category.LINT,
                    message=message,
                    file=m.group("file"),
                    line=int(m.group("line")),
                    column=int(m.group("col")),
                    fixable=False,
                    raw={"line": raw},
                )
            )
        return findings
