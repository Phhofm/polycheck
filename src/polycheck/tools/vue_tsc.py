"""vue-tsc — TypeScript type checking including .vue SFCs.

We run ``vue-tsc --noEmit`` to get the well-known text output:

    path/to/file.ts(12,5): error TS2322: Type 'string' is not assignable to type 'number'.

The (line,col) format in parens differs from mypy's, so it gets its
own parser.
"""
from __future__ import annotations

from pathlib import Path

from .base import discover_subpackages, iter_source_files
from .tsc import TscTool, _declares_vue_tsc  # noqa: F401 — re-exported for tests

__all__ = ["VueTscTool", "_declares_vue_tsc"]


class VueTscTool(TscTool):
    name = "vue-tsc"
    _binary = "vue-tsc"
    languages = ["vue"]
    installer = "npm:vue-tsc"

    def is_applicable(self, repo: Path) -> bool:
        return any(True for _ in self._select_subpackages(repo))
    def not_applicable_reason(self, repo: Path) -> str | None:
        return ("no subpackage type-checks with vue-tsc (tsconfig.json + "
                "vue-tsc dependency + .vue files)")

    def _select_subpackages(self, repo: Path) -> list[Path]:
        """Subpackages that type-check with vue-tsc: a tsconfig, at
        least one .vue SFC, and vue-tsc declared in the package.json."""
        selected: list[Path] = []
        for sub in discover_subpackages(repo, ("tsconfig.json",)):
            if not _declares_vue_tsc(repo / sub / "package.json"):
                continue
            if any(True for _ in iter_source_files(repo / sub, ("*.vue",))):
                selected.append(sub)
        return selected
