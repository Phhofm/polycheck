"""hadolint — Dockerfile linter.

hadolint is a single binary; default output is one finding per line
in the same gcc-like format as shellcheck.
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

from ..finding import Category, Finding, Severity
from .base import Tool, iter_source_files, parse_gcc_like
from .ghrelease import linux_arch_known, release_install

_HADOLINT_LINE = re.compile(
    r"^(?P<file>[^:]+):(?P<line>\d+)\s*"
    r"(?P<severity>error|warning|info|style):\s*"
    r"(?P<message>.*?)(?:\s*\[(?P<code>[^\]]+)\])?\s*$"
)


class HadolintTool(Tool):
    name = "hadolint"
    category = Category.LINT
    languages = []   # applies to Dockerfiles
    universal = False
    installer = "github-release:hadolint/hadolint"

    def is_applicable(self, repo: Path) -> bool:
        return any(repo.glob("**/Dockerfile*")) or (repo / "Dockerfile").exists()

    def can_auto_install(self) -> bool:
        # Checksums.sha256 ships with every hadolint release, so the
        # verified-or-refused download path applies on Linux. hadolint
        # names its assets x86_64 (not amd64) — its own arch map.
        return linux_arch_known({"x86_64": "x86_64", "aarch64": "arm64"})

    def install(self) -> tuple[bool, str]:
        return release_install(
            "hadolint/hadolint",
            "hadolint-linux-{arch}",
            "checksums.sha256",
            "hadolint",
            arch_map={"x86_64": "x86_64", "aarch64": "arm64"},
        )

    def run(self, repo: Path) -> list[Finding]:
        if shutil.which("hadolint") is None:
            return []
        # Collect project Dockerfiles only; hadolint takes files, not
        # dirs, and node_modules packages ship their own Dockerfiles.
        paths = [
            str(p)
            for p in iter_source_files(
                repo, ("Dockerfile*", "*.dockerfile")
            )
        ]
        if not paths:
            return []
        cmd = ["hadolint", "--no-fail", "--format", "gnu", *self.extra_args()] + paths
        out = subprocess.run(
            cmd, cwd=repo, capture_output=True, text=True, timeout=120
        )
        return self._parse(out.stdout + "\n" + out.stderr)

    def _parse(self, text: str) -> list[Finding]:
        return parse_gcc_like(
            text,
            tool="hadolint",
            category=Category.LINT,
            severity_map={"error": Severity.HIGH, "warning": Severity.MEDIUM, "info": Severity.LOW, "style": Severity.INFO},

            default_severity=Severity.MEDIUM,
        )
