"""actionlint — GitHub Actions workflow linter.

actionlint is a single-binary tool. Default output is a one-line
diagnostic per finding. It exits 1 when findings exist.
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

from ..finding import Category, Finding, Severity
from .base import Tool, parse_gcc_like
from .ghrelease import linux_arch_known, release_install

# actionlint output:
#   .github/workflows/ci.yml:10:5: unexpected key "runs" in workflow ... [syntax_check]
_ACTIONLINT_LINE = re.compile(
    r"^(?P<file>[^:]+):(?P<line>\d+):(?P<col>\d+):\s*"
    r"(?P<message>.*?)(?:\s*\[(?P<code>[^\]]+)\])?\s*$"
)


class ActionlintTool(Tool):
    name = "actionlint"
    category = Category.LINT
    languages = ["github-actions"]  # was [] — the empty list silently
    # excluded actionlint from every run's candidate filter.
    universal = False
    installer = "github-release:rhysd/actionlint"

    def is_applicable(self, repo: Path) -> bool:
        wf = repo / ".github" / "workflows"
        return wf.exists() and any(wf.glob("*.yml")) or any(wf.glob("*.yaml"))

    def can_auto_install(self) -> bool:
        # Every actionlint release ships actionlint_<v>_checksums.txt, so
        # the verified-or-refused download path applies on Linux.
        return linux_arch_known()

    def install(self) -> tuple[bool, str]:
        return release_install(
            "rhysd/actionlint",
            "actionlint_{version}_linux_{arch}.tar.gz",
            "actionlint_{version}_checksums.txt",
            "actionlint",
        )

    def run(self, repo: Path) -> list[Finding]:
        if shutil.which("actionlint") is None:
            return []
        out = subprocess.run(
            ["actionlint", "-no-color"],
            cwd=repo, capture_output=True, text=True, timeout=120
        )
        text = out.stdout + "\n" + out.stderr
        return self._parse(text)

    def _parse(self, text: str) -> list[Finding]:
        return parse_gcc_like(
            text,
            tool="actionlint",
            category=Category.LINT,

            default_rule="syntax_check",
            default_severity=Severity.MEDIUM,
        )
