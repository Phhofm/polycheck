"""Reporter registry.

Maps a format name to a renderer. The CLI uses this to dispatch.
"""

from __future__ import annotations

from pathlib import Path

from ..finding import Finding
from ..runner import ToolResult
from . import json_reporter, markdown_reporter, sarif_reporter

REPORTERS = {
    "json": json_reporter.render,
    "markdown": markdown_reporter.render,
    "sarif": sarif_reporter.render,
}


def render(
    fmt: str,
    repo: Path,
    findings: list[Finding],
    results: list[ToolResult],
    *,
    report_dir: Path,
    coverage: dict | None = None,
) -> list[Path]:
    """Dispatch to the right renderer. Unknown format → empty list."""
    fn = REPORTERS.get(fmt)
    if fn is None:
        return []
    return fn(repo, findings, results, report_dir=report_dir,
              coverage=coverage)


def write_reports(
    formats: list[str], repo: Path, findings: list[Finding],
    results: list[ToolResult], report_dir: Path,
    coverage: dict | None = None,
) -> list[Path]:
    """Render every configured format into report_dir — the single home
    of the render loop (was duplicated in cli.py and twice in
    mcp_server.py; scb-check duplicate-structure, 2026-11-30)."""
    written: list[Path] = []
    for fmt in formats:
        written.extend(
            render(fmt, repo, findings, results,
                          report_dir=report_dir, coverage=coverage)
        )
    return written
