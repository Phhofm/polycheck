"""JSON reporter — emits a single JSON file with the run summary and
all findings. This is the canonical machine-readable output and the
format the LLM-triage prompt is designed to consume."""
from __future__ import annotations

import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from ..runner import ToolResult


def render(
    repo: Path,
    findings: list,
    results: list[ToolResult],
    *,
    report_dir: Path,
    coverage: dict | None = None,
) -> list[Path]:
    """Write ``polycheck-report.json`` to ``report_dir``.

    Returns the list of files written.
    """
    report_dir.mkdir(parents=True, exist_ok=True)
    out = report_dir / "polycheck-report.json"

    payload = _report_payload(repo, findings, results, coverage)
    out.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    return [out]


def _report_payload(
    repo: Path, findings: list, results: list[ToolResult],
    coverage: dict | None,
) -> dict:
    """The report document; optional keys stay omitted for schema
    stability across runs."""
    by_sev = Counter(f.severity.name for f in findings)
    by_cat = Counter(f.category.value for f in findings)
    by_tool = Counter(f.tool for f in findings)
    payload: dict = {
        "schema_version": 1,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "repo": str(repo),
        "summary": {
            "total_findings": len(findings),
            "by_severity": dict(by_sev),
            "by_category": dict(by_cat),
            "by_tool": dict(by_tool),
            "severity_by_tool": _severity_by_tool(findings, by_tool),
            "tools_run": len(results),
            "tools_failed": _failed_tools(results),
        },
        "tools": [_tool_row(r, by_tool) for r in results],
        "findings": [f.to_dict() for f in findings],
    }
    # Scan-level metrics (e.g. scb-check's SlopCodeBench composites) —
    # keyed by tool so future metric sources compose. Omitted entirely
    # when no tool published any, keeping the schema stable for
    # consumers that diff reports across runs.
    metrics_sources = {r.tool: r.metrics for r in results if r.metrics}
    if metrics_sources:
        payload["metrics"] = metrics_sources
    # Coverage (0.3.14) — per-tool truth about what ran, failed, was
    # skipped, or was missing. Omitted when the caller did not supply
    # one, keeping the schema stable for existing consumers.
    if coverage is not None:
        payload["coverage"] = coverage
    return payload


def _severity_by_tool(findings: list, by_tool: Counter) -> dict:
    return {
        tool: dict(Counter(f.severity.name for f in findings if f.tool == tool))
        for tool in by_tool
    }


def _failed_tools(results: list[ToolResult]) -> list[str]:
    return [r.tool for r in results if r.status in ("error", "timeout")]


def _tool_row(r: ToolResult, by_tool: Counter) -> dict:
    return {
        "name": r.tool,
        "status": r.status,
        "duration_sec": round(r.duration_sec, 2),
        "finding_count": len(r.findings),
        "final_count": by_tool.get(r.tool, 0),
        "error": r.error,
    }
