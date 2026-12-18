"""Session logging for guided polycheck workflows."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def new_run_id() -> str:
    """Return a stable, sortable run id for a workflow invocation."""
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def run_dir(repo: Path, run_id: str) -> Path:
    """Return the per-run log directory."""
    return repo / ".polycheck" / "runs" / run_id


def _ensure_session_gitignore(repo: Path) -> None:
    """Keep `.polycheck/` (machine-local session state) out of git.

    `polycheck-reports/` stays tracked by design (README: reports are
    git-tracked); the session directory is working state. Appends the
    entry once, marked with a polycheck comment.
    """
    gitignore = repo / ".gitignore"
    try:
        existing = gitignore.read_text(encoding="utf-8") if gitignore.exists() else ""
        if ".polycheck/" in existing:
            return
        with gitignore.open("a", encoding="utf-8") as f:
            if existing and not existing.endswith("\n"):
                f.write("\n")
            f.write("# polycheck session state (machine-local)\n.polycheck/\n")
    except OSError:
        return  # session state must never fail a scan over gitignore upkeep


def append_event(repo: Path, run_id: str, event: dict[str, Any]) -> Path:
    """Append one structured progress event to the run log."""
    directory = run_dir(repo, run_id)
    directory.mkdir(parents=True, exist_ok=True)
    _ensure_session_gitignore(repo)
    path = directory / "run.jsonl"
    payload = {"timestamp": datetime.now(timezone.utc).isoformat(), **event}
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(payload, default=str) + "\n")
    return path


def write_run_summary(repo: Path, run_id: str, summary: dict[str, Any]) -> Path:
    """Write a human-readable summary for one guided run."""
    directory = run_dir(repo, run_id)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "summary.md"
    path.write_text(_render_summary(summary), encoding="utf-8")
    return path


def write_session_summary(repo: Path, payload: dict[str, Any]) -> dict[str, str]:
    """Write the latest workflow summary under ``.polycheck/``."""
    base = repo / ".polycheck"
    sessions = base / "sessions"
    sessions.mkdir(parents=True, exist_ok=True)

    run_id = new_run_id()
    md_path = sessions / f"{run_id}.md"
    json_path = sessions / f"{run_id}.json"

    md_path.write_text(_render_summary(payload), encoding="utf-8")
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")

    latest_md = base / "latest.md"
    latest_json = base / "latest.json"
    latest_md.write_text(_render_summary(payload), encoding="utf-8")
    latest_json.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")

    return {
        "markdown": str(md_path),
        "json": str(json_path),
        "latest_markdown": str(latest_md),
        "latest_json": str(latest_json),
    }


def _md_table(out: list[str], header: str, sep: str, rows: list[tuple[str, str]]) -> None:
    """Append one markdown table with the exact header/separator strings
    the callers already emit (cyclomatic-erosion refactor, 2026-11-30)."""
    out.extend([header, sep])
    for a, b in rows:
        out.append(f"| {a} | {b} |")
    out.append("")


def _md_missing(out: list[str], title: str, items: list[dict]) -> None:
    """Append one '## <title>' section with `- name: install_hint`
    bullets — shared by missing_tools and missing_system_dependencies."""
    if not items:
        return
    out.extend([f"## {title}", ""])
    for tool in items:
        out.append(f"- {tool.get('name', '')}: {tool.get('install_hint', '')}")
    out.append("")


def _tools_run_section(tools_run: list[dict]) -> list[str]:
    """The markdown 'Tools run' block."""
    lines = ["## Tools run", ""]
    if not tools_run:
        return [*lines, "No tools ran.", ""]
    lines.extend(["| Tool | Status | Findings |", "|------|--------|----------|"])
    for tool in tools_run:
        lines.append(
            f"| {tool.get('name', '')} | {tool.get('status', '')} | "
            f"{tool.get('finding_count', 0)} |"
        )
    lines.append("")
    return lines


def _report_section(reports: list) -> list[str]:
    """The markdown 'Reports' block."""
    if not reports:
        return []
    lines = ["## Reports", ""]
    for report in reports:
        lines.append(f"- `{report}`")
    lines.append("")
    return lines


def _render_summary(payload: dict[str, Any]) -> str:
    lines = [
        "# polycheck session",
        "",
        f"**Repo:** `{payload.get('repo', '')}`",
        f"**Status:** {payload.get('status', '')}",
        "",
        "## Next action",
        "",
        payload.get("next_action", "none"),
        "",
        "## Findings",
        "",
        f"Total: {payload.get('total_findings', 0)}",
        "",
    ]

    by_severity = payload.get("by_severity", {})
    if by_severity:
        _md_table(lines, "| Severity | Count |", "|----------|-------|",
                  list(by_severity.items()))

    lines.extend(_tools_run_section(payload.get("tools_run", [])))

    _md_missing(lines, "Missing tools", payload.get("missing_tools", []))
    _md_missing(lines, "Missing system dependencies",
                payload.get("missing_system_dependencies", []))

    lines.extend(_report_section(payload.get("reports", [])))

    session = payload.get("session", {})
    if session:
        lines.extend(["## Session files", ""])
        for key, value in session.items():
            lines.append(f"- {key}: `{value}`")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"
