"""docs-drift — documentation claims verified against the repository.

The drift class Philip caught three times by hand (stale version
badges, a fleet line missing a shipped tool, references to files that
moved): the docs say something the code no longer does.

v1 checks, deterministic only:

  * Every backtick-quoted repo path (``scripts/health_gate.py``) in
    README.md / DOCS.md must exist. Paths are only considered when
    they contain a slash, end in a known file extension, and are not
    under a generated/vendored directory.
  * A version badge (``version-X.Y.Z``) in README/DOCS must match the
    version declared in pyproject.toml or package.json.

Both flags are MEDIUM: stale docs read as truth.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from ..finding import Category, Finding, Severity
from .base import EXCLUDED_DIRS, Tool

_MD_FILES = ("README.md", "DOCS.md")
_PATH_RE = re.compile(
    r"`(?P<path>[A-Za-z0-9_][A-Za-z0-9_./-]*/[A-Za-z0-9_.-]+\.(?:py|md|json|ya?ml|toml|sh|tsx?|js|html|txt))`"
)
_VERSION_RE = re.compile(r"version-(?P<v>\d+\.\d+\.\d+)")
_EXTENSIONS = (".py", ".md", ".json", ".yml", ".yaml", ".toml", ".sh", ".ts", ".js", ".html", ".txt")


class DocsDriftTool(Tool):
    name = "docs-drift"
    category = Category.LINT
    languages = ["markdown"]
    universal = True

    def is_applicable(self, repo: Path) -> bool:
        return any((repo / name).exists() for name in _MD_FILES)

    def run(self, repo: Path) -> list[Finding]:
        findings: list[Finding] = []
        declared = self._declared_version(repo)
        for name in _MD_FILES:
            doc = repo / name
            if not doc.exists():
                continue
            text = doc.read_text(encoding="utf-8", errors="replace")
            findings.extend(self._dead_paths(name, text, repo))
            findings.extend(self._version_drift(name, text, declared))
        return findings

    def _dead_paths(self, doc_name: str, text: str, repo: Path) -> list[Finding]:
        findings: list[Finding] = []
        for m in _PATH_RE.finditer(text):
            rel = m.group("path")
            if any(part in EXCLUDED_DIRS for part in rel.split("/")[:-1]):
                continue  # generated/vendored trees are skipped by design
            if (repo / rel).exists():
                continue
            findings.append(
                Finding(
                    tool=self.name,
                    rule="missing-file",
                    severity=Severity.MEDIUM,
                    category=Category.LINT,
                    message=f"{doc_name} references '{rel}' which does not exist in the repo",
                    file=doc_name,
                    fixable=False,
                    raw={"path": rel},
                )
            )
        return findings

    def _version_drift(
        self, doc_name: str, text: str, declared: str | None
    ) -> list[Finding]:
        if declared is None:
            return []
        findings: list[Finding] = []
        for m in _VERSION_RE.finditer(text):
            if m.group("v") == declared:
                continue
            findings.append(
                Finding(
                    tool=self.name,
                    rule="stale-version",
                    severity=Severity.MEDIUM,
                    category=Category.LINT,
                    message=(
                        f"{doc_name} references version {m.group('v')} but the "
                        f"repo declares {declared}"
                    ),
                    file=doc_name,
                    fixable=False,
                    raw={"documented": m.group("v"), "declared": declared},
                )
            )
        return findings

    @staticmethod
    def _declared_version(repo: Path) -> str | None:
        pyproject = repo / "pyproject.toml"
        if pyproject.exists():
            # Regex over the text (tomllib is 3.11+; the fleet floor is
            # 3.10) — the version line is exactly one assignment.
            m = re.search(
                r'^version\s*=\s*"(?P<v>[^"]+)"',
                pyproject.read_text(encoding="utf-8"),
                re.MULTILINE,
            )
            if m:
                return m.group("v")
        pkg = repo / "package.json"
        if pkg.exists():
            try:
                v = json.loads(pkg.read_text(encoding="utf-8")).get("version")
                if isinstance(v, str):
                    return v
            except (OSError, ValueError):
                pass
        return None
