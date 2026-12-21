"""Scan history + the static dashboard.

Every run appends a snapshot to ``<report-dir>/history/<ts>.json`` and
updates ``<report-dir>/scan-index.json``. The dashboard generator turns
the latest snapshot + the index into a static ``dashboard.html`` (the
Signal design, data embedded — no server, no CORS, and the embedded
``window.__PC_DATA__`` blob is what scripts and LLMs read directly; the
visual page is for humans, the data is for machines).

Deltas are content-key based (``tool|rule|file|message`` — location-
tolerant, so a refactor's line shifts don't show as new/fixed churn)
and computed at snapshot time against the previous entry, so the index
is self-contained. The finding fingerprint itself keeps the line and
stays the dedupe identity.
"""
from __future__ import annotations

import html as html_mod
import json
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

from .finding import fingerprint as _finding_fingerprint
from .runner import BASELINE_FILENAME, load_baseline

SEV_ORDER = {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2, "LOW": 3, "INFO": 4}
SEV_SHORT = {"CRITICAL": "CRIT", "HIGH": "HIGH", "MEDIUM": "MED", "LOW": "LOW", "INFO": "INFO"}
SCAN_INDEX_FILENAME = "scan-index.json"
STATE_RESCAN_CLEAN = "rescan clean"


# --------------------------------------------------------------------------
# history

def _tool_row(r) -> dict:
    """Normalize the two result shapes: ToolResult (real runs — `tool`
    is the name string, `findings` is the finding list) and
    ToolVerification (verify-tools — `findings` is a count)."""
    name = r.tool if isinstance(r.tool, str) else getattr(r.tool, "name", "?")
    findings = getattr(r, "findings", 0)
    count = len(findings) if isinstance(findings, list) else (findings or 0)
    return {
        "name": name,
        "status": getattr(r, "status", ""),
        "findings": count,
        "duration_sec": round(getattr(r, "duration_sec", 0.0) or 0.0, 2),
        "message": getattr(r, "message", "") or "",
        "metrics": (dict(getattr(r, "metrics", None) or {})
                    if isinstance(getattr(r, "metrics", None), dict) else None),
    }


def _snapshot_ts(history_dir: Path) -> str:
    """Collision-free snapshot timestamp: second precision, then -N."""
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    base = ts
    n = 1
    while (history_dir / f"{ts}.json").exists():
        n += 1
        ts = f"{base}-{n}"
    return ts


def _finding_rows_raw(findings: list) -> list[dict]:
    """The snapshot finding rows: full findings with fingerprints — the
    delta and the dashboard read from here; JSON reports stay untouched."""
    return [
        {
            "tool": f.tool,
            "rule": f.rule,
            "severity": f.severity.name,
            "file": f.file,
            "line": f.line,
            "fingerprint": f.fingerprint(),
            "message": f.message,
            "doc_url": f.doc_url,
        }
        for f in findings
    ]


def snapshot_history(
    report_dir: Path,
    findings: list,
    results: list,
    coverage: dict | None,
    profile: str | None = None,
    repo: str = "",
    repo_path: str = "",
) -> dict:
    """Append a snapshot + index entry; returns the index entry.

    Lane split: a run whose tools are ALL runtime analyzers
    (RUNTIME_TOOLS — a dashboard runtime "Run" button does exactly
    that) records into runtime-index.json + runtime-history/ so it can
    never displace the static findings dashboard's latest state."""
    report_dir = Path(report_dir)
    results = list(results)
    lane = ("runtime"
            if results and all(r.tool in RUNTIME_TOOLS
                               for r in results)
            else "static")
    if lane == "runtime":
        history_dir = report_dir / "runtime-history"
        index_file = report_dir / "runtime-index.json"
    else:
        history_dir = report_dir / "history"
        index_file = report_dir / SCAN_INDEX_FILENAME
    history_dir.mkdir(parents=True, exist_ok=True)
    ts = _snapshot_ts(history_dir)

    by_sev: Counter = Counter(f.severity.name for f in findings)
    from . import __version__ as polycheck_version

    snap: dict[str, Any] = {
        "ts": ts,
        "ts_display": datetime.now().strftime("%b %d, %Y · %H:%M"),
        "polycheck_version": polycheck_version,
        "profile": profile or "default",
        "repo": repo,
        "repo_path": repo_path,
        "total": len(findings),
        "by_severity": dict(by_sev),
        "tools": [_tool_row(r) for r in results],
        "coverage": coverage,
        "findings": _finding_rows_raw(findings),
    }
    if repo_path:
        snap["repo_loc"] = count_source_lines(repo_path)
        snap["score"] = score_from_snapshot(
            snap, snap["repo_loc"], exclude=load_baseline(report_dir))
    (history_dir / f"{ts}.json").write_text(
        json.dumps(snap, ensure_ascii=False), encoding="utf-8"
    )
    entry = _index_entry(
        report_dir, snap, by_sev, repo, repo_path,
        index_file=None if lane == "static" else index_file)
    entry["lane"] = lane
    if lane == "runtime":
        entry["file"] = f"runtime-history/{ts}.json"
    index = load_runtime_index(report_dir) if lane == "runtime" \
        else load_index(report_dir)
    index.append(entry)
    index_file.write_text(
        json.dumps(index, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    return entry


def load_runtime_index(report_dir: Path) -> list[dict]:
    """The runtime lane's index (oldest first), tolerant of a missing
    file — the runtime-history sibling of load_index."""
    path = Path(report_dir) / "runtime-index.json"
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (json.JSONDecodeError, OSError):
        return []


def _index_entry(
    report_dir: Path, snap: dict, by_sev: Counter,
    repo: str, repo_path: str,
    index_file: Path | None = None,
) -> dict:
    """The scan-index row for a fresh snapshot (delta vs the previous
    entry of the SAME lane — runtime snapshots never delta against the
    static index)."""
    prev_index = (load_index(report_dir) if index_file is None
                  else _load_index_file(report_dir, index_file))
    prev_total = prev_index[-1]["total"] if prev_index else 0
    prev_findings = _entry_findings(report_dir, prev_index[-1]) if prev_index else []
    new, fixed = delta_content_keys(snap["findings"], prev_findings)
    return {
        "ts": snap["ts"],
        "ts_display": snap["ts_display"],
        "file": f"history/{snap['ts']}.json",
        "profile": snap["profile"],
        "repo": repo,
        "repo_path": repo_path,
        "total": snap["total"],
        "by_severity": dict(by_sev),
        "tools": snap["tools"],
        "new": new,
        "fixed": fixed,
        "prev_total": prev_total,
        "loc": snap.get("repo_loc"),
        "score": (snap.get("score") or {}).get("score"),
        "grade": (snap.get("score") or {}).get("grade"),
    }


def load_index(report_dir: Path) -> list[dict]:
    idx = Path(report_dir) / SCAN_INDEX_FILENAME
    if not idx.exists():
        return []
    return json.loads(idx.read_text(encoding="utf-8"))


def _load_index_file(report_dir: Path, index_file: Path) -> list[dict]:
    idx = Path(report_dir) / index_file
    if not idx.exists():
        return []
    return json.loads(idx.read_text(encoding="utf-8"))


def _entry_findings(report_dir: Path, entry: dict) -> list[dict]:
    snap_file = Path(report_dir) / entry["file"]
    if not snap_file.exists():
        return []
    snap = json.loads(snap_file.read_text(encoding="utf-8"))
    return snap.get("findings", [])


def _content_key(f: dict) -> str:
    """Location-tolerant identity for the scan-to-scan delta: the same
    problem keeps its identity when code moves around it. A line in the
    key would count every refactor as new+fixed churn (16:32 rescan:
    1081 'new', 1066 of them pure line shifts). Message changes still
    count as a real change (e.g. a fixed version appearing in a
    vulnerability message) — best effort by design."""
    return f"{f.get('tool')}|{f.get('rule')}|{f.get('file') or ''}|{f.get('message')}"


def delta_content_keys(current: list[dict], previous: list[dict]) -> tuple[int, int]:
    """(new, fixed) between two finding lists as a multiset difference on
    location-tolerant content keys — multiplicities count: two identical
    findings reduced to one is one fixed, not two."""
    cur = Counter(_content_key(f) for f in current)
    prev = Counter(_content_key(f) for f in previous)
    return sum((cur - prev).values()), sum((prev - cur).values())


# --------------------------------------------------------------------------
# dashboard

# --------------------------------------------------------------------------
# workflow state + codebase score

SKIP_DIRS = {
    ".git", "node_modules", ".venv", "venv", "target", "dist", "build",
    "__pycache__", ".mypy_cache", ".ruff_cache", ".pytest_cache",
    ".idea", ".vscode", "vendor", "site-packages",
}
TEXT_EXTS = {
    ".py", ".js", ".ts", ".jsx", ".tsx", ".vue", ".rs", ".go", ".c", ".h",
    ".cpp", ".hpp", ".java", ".kt", ".rb", ".php", ".cs", ".swift", ".sh",
    ".bash", ".zsh", ".md", ".rst", ".txt", ".yml", ".yaml", ".json", ".toml",
    ".html", ".css", ".scss", ".sql", ".tf", ".dockerfile",
}


def count_source_lines(repo_path: str | Path) -> int:
    """Total source lines of the repo, with guards: hidden and vendor
    directories excluded, max 4000 files, max 2 MB read per file. The
    count normalizes the score across repo sizes (density, not volume)."""
    root = Path(repo_path)
    if not root.is_dir():
        return 0
    counter = _LineCounter()
    stack = [root]
    while stack and counter.files < 4000:
        try:
            counter.absorb_dir(stack.pop(), stack)
        except OSError:
            continue
    return counter.total


class _LineCounter:
    """Walking line accumulator shared by the repo-size walk."""

    def __init__(self) -> None:
        self.total = 0
        self.files = 0

    def absorb_dir(self, directory: Path, stack: list[Path]) -> None:
        """Consume one directory's entries; subdirectories go back on
        the walk stack (OSError from iterdir propagates to the walker)."""
        for entry in sorted(directory.iterdir()):
            if self._skipped(entry):
                continue
            if entry.is_dir():
                stack.append(entry)
            else:
                self._absorb_text_file(entry)

    @staticmethod
    def _skipped(entry: Path) -> bool:
        return entry.name.startswith(".") or entry.name in SKIP_DIRS

    def _absorb_text_file(self, entry: Path) -> None:
        if entry.suffix.lower() in TEXT_EXTS and self.files < 4000:
            self._absorb_file(entry)

    def _absorb_file(self, entry: Path) -> None:
        try:
            if entry.stat().st_size <= 2_000_000:
                with entry.open("rb") as fh:
                    self.total += sum(1 for _ in fh)
                self.files += 1
        except OSError:
            pass


def _grade(score: int) -> str:
    """The A/B/C/D grade ladder for a density score inside its
    severity band."""
    if score >= 90:
        return "A"
    if score >= 75:
        return "B"
    if score >= 50:
        return "C"
    return "D"


def _severity_cap(sev: dict, score: int) -> int:
    """Severity caps: density dilution must not promote open work.

    - CRITICAL open → cap 49 (D)
    - HIGH open → cap 89 (B)
    - ANY finding open, even LOW → cap 99: a perfect 100 is reserved
      for zero open findings of any severity. LOW findings are real
      quality signal too (the tiger-style rules ride in the LOW tail),
      so a spotless-but-for-LOW repo is a 99, not a 100 — 100 should be
      an achievement, not a rounding artifact of the density formula
      (which would otherwise round 99.5 up to 100 with a big enough
      repo diluting the last few findings).
    """
    if sev.get("CRITICAL", 0):
        return min(score, 49)
    if sev.get("HIGH", 0):
        return min(score, 89)
    total_open = sum(sev.values())
    if total_open:
        return min(score, 99)
    return score


def _triviality_cap(repo_loc: int | None, score: int) -> int:
    """An empty or near-empty codebase must not earn a perfect score:
    there is nothing measured yet. Below 100 LOC the rating caps at B —
    write some code, then earn the 100."""
    if repo_loc is not None and repo_loc < 100:
        return min(score, 89)
    return score


def _score_for_page(
    report_dir: Path, snap: dict, historical: bool,
) -> dict:
    """The page's score: the untriaged state against the CURRENT baseline
    for the current dashboard; historical pages keep the score recorded
    at scan time (that scan's baseline, not today's)."""
    if historical:
        recorded = snap.get("score")
        if isinstance(recorded, dict) and recorded.get("score") is not None:
            return recorded
    return score_from_snapshot(
        snap, snap.get("repo_loc"), exclude=load_baseline(report_dir))


def score_from_snapshot(
    snap: dict, repo_loc: int | None, exclude: set[str] | None = None,
) -> dict:
    """Codebase rating, Lighthouse-style but with a documented formula:

    weighted findings = CRIT×10 + HIGH×3 + MED×0.5 + LOW×0.1 + INFO×0.05
    density = weighted / kLOC
    score = max(0, 100 − round(density × 2))         (the 2× scale is the
    v1 calibration constant — see DOCS)
    Grades: ≥90 A · ≥75 B · ≥50 C · <50 D.

    ``exclude`` is the set of baselined fingerprints: the score measures
    the *untriaged* state, so baselined findings (accepted decisions)
    are not open work and do not move the score. Requires the snapshot's
    per-finding rows; without them the raw severity counts stay the
    basis.

    Honest scope: v1 counts every untriaged finding — config-noise
    (cspell/markdownlint on unconfigured repos) dominates until
    baselined; the score is designed to move as you triage.
    """
    sev: dict = snap.get("by_severity", {})
    if exclude:
        rows = snap.get("findings") or []
        if rows:
            open_rows = [r for r in rows
                         if r.get("fingerprint") not in exclude]
            sev = dict(Counter(r.get("severity") for r in open_rows))
    weighted = (
        sev.get("CRITICAL", 0) * 10
        + sev.get("HIGH", 0) * 3
        + sev.get("MEDIUM", 0) * 0.5
        + sev.get("LOW", 0) * 0.1
        + sev.get("INFO", 0) * 0.05
    )
    if not repo_loc or repo_loc <= 0:
        return {"score": None, "grade": None, "weighted": weighted, "density": None}
    density = weighted / max(1.0, repo_loc / 1000)
    score = _severity_cap(sev, max(0, round(100 - density * 2)))
    score = _triviality_cap(repo_loc, score)
    grade = _grade(score)
    return {"score": score, "grade": grade, "weighted": int(weighted),
            "density": round(density, 2)}


def compute_state(report_dir: Path, snap: dict, index: list[dict]) -> dict:
    """The workflow state, computed from data — not a static display."""
    if snap.get("total", 0) == 0:
        return {"state": STATE_RESCAN_CLEAN, "escalation": True}
    fixed = _fixed_state(report_dir, snap, index)
    if fixed:
        return fixed
    baselined = _baselined_state(report_dir, snap)
    if baselined:
        return baselined
    return {"state": "findings open", "escalation": False}


def _fixed_state(
    report_dir: Path, snap: dict, index: list[dict],
) -> dict | None:
    """'fixed' when a previous scan had findings and none recur."""
    if len(index) < 2:
        return None
    prev = _entry_findings(report_dir, index[-2])
    if not prev:
        return None
    new, _ = delta_content_keys(snap.get("findings", []), prev)
    if new == 0:
        return {"state": "fixed", "escalation": False}
    return None


def _baselined_state(report_dir: Path, snap: dict) -> dict | None:
    """'triaged / baselined' when every current finding is baselined."""
    baseline = report_dir / BASELINE_FILENAME
    if not baseline.exists():
        return None
    try:
        base_fps = set(json.loads(baseline.read_text(encoding="utf-8"))
                       .get("fingerprints", []))
        cur_fps = {f["fingerprint"] for f in snap.get("findings", [])}
        if cur_fps and cur_fps <= base_fps:
            return {"state": "triaged / baselined", "escalation": False}
    except (OSError, json.JSONDecodeError):
        pass
    return None


def _esc(s: Any) -> str:
    return html_mod.escape(str(s), quote=True)


def _js(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False).replace("</", "<\\/")


def generate_dashboard(report_dir: Path, project: str = "",
                       ts: str | None = None) -> Path:
    """Generate a dashboard from the scan history: the project's current
    dashboard.html (latest snapshot), or — with ts — the per-scan page
    history/<ts>/dashboard.html for navigating old results."""
    report_dir = Path(report_dir)
    index = load_index(report_dir)
    if not index:
        raise FileNotFoundError(f"no scan history under {report_dir}")
    entry: dict[str, Any] | None = (
        index[-1] if ts is None
        else next((e for e in index if e["ts"] == ts), None)
    )
    if entry is None:
        raise KeyError(f"scan {ts} not in history under {report_dir}")
    snap = json.loads((report_dir / entry["file"]).read_text(encoding="utf-8"))
    return _write_dashboard(report_dir, snap, index,
                            project or snap.get("repo", ""), ts=ts)


def _next_action(total: int, has_history: bool) -> tuple[str, str]:
    if total == 0 and has_history:
        label = "ESCALATION WINDOW"
        text = (
            "Deterministic layer clean — logic and auth-flow issues are outside "
            "static templates. Next rung: LLM-assisted code review, then dynamic "
            "testing against a local instance."
        )
        return label, text
    if total == 0:
        return (
            "NOTHING PENDING",
            "Clean scan. Re-scan after changes — polycheck --diff reports only "
            "new findings against the baseline.",
        )
    return (
        "TRIAGE",
        "Triage with your LLM — work the CRITICAL findings first, then HIGH by "
        "cluster. The LOW tail is baseline material, not homework. Building a "
        "web app? Runtime analyzers (Lighthouse, axe-core) catch what static "
        "analysis cannot — performance and accessibility of the running app.",
    )


def _findings_rows(snapshot: dict, cap: int = 600) -> list[dict]:
    """Embedded findings: CRITICAL/HIGH in full, then MEDIUM up to the cap."""
    rows = [f for f in snapshot["findings"] if f["severity"] in ("CRITICAL", "HIGH")]
    rest = [f for f in snapshot["findings"] if f["severity"] not in ("CRITICAL", "HIGH")]
    rest.sort(key=lambda f: (SEV_ORDER.get(f["severity"], 9), f["tool"], f["file"] or ""))
    return (rows + rest)[:cap]


def _ring_svg(score: int) -> str:
    """Lighthouse-style rating ring for the dashboard hero."""
    import math
    circ = 2 * math.pi * 36
    offset = round(circ * (1 - score / 100), 1)
    if score >= 90:
        ring_color = "#58a66b"
    elif score >= 50:
        ring_color = "#f0b429"
    else:
        ring_color = "#ff5d5d"
    return (f'<svg width="84" height="84" viewBox="0 0 84 84">'
            f'<circle cx="42" cy="42" r="36" stroke="#26261f" stroke-width="8" fill="none"/>'
            f'<circle cx="42" cy="42" r="36" stroke="{ring_color}" stroke-width="8" fill="none" '
            f'stroke-dasharray="{circ}" stroke-dashoffset="{offset}" transform="rotate(-90 42 42)" stroke-linecap="round"/>'
            f'<text x="42" y="48" text-anchor="middle" fill="{ring_color}" font-size="22" font-family="ui-monospace,monospace">{score}</text></svg>')


def _finding_rows_html(rows: list[dict]) -> str:
    """The expandable findings table rows (detail row hidden per finding)."""
    parts: list[str] = []
    for i, f in enumerate(rows):
        short = SEV_SHORT.get(f["severity"], "?")
        loc = _esc(f["file"] or "") + (f":{f['line']}" if f["line"] else "")
        detail = f'<div>{_esc(f["message"])}</div>'
        if f.get("doc_url"):
            detail += (
                f'<div>reference: <a href="{_esc(f["doc_url"])}">'
                f'{_esc(f["doc_url"])}</a></div>'
            )
        detail += f'<div class="dim">fingerprint: {_esc(f["fingerprint"])}</div>'
        parts.append(
            f'<tr class="frow" data-sev="{f["severity"]}" data-idx="{i}">'
            f'<td><span class="chip {f["severity"].lower()}">{short}</span></td>'
            f'<td class="mono">{_esc(f["tool"])} · {_esc(f["rule"])}</td>'
            f'<td class="mono">{loc}</td>'
            f'<td class="msg">{_esc(f["message"][:160])}</td></tr>'
            f'<tr class="fdetail" id="fd{i}" hidden><td colspan="4">{detail}</td></tr>'
        )
    return "\n".join(parts) or '<tr><td colspan="4" class="dim">no findings</td></tr>'


def _stepper_html(state_info: dict) -> str:
    """The workflow stepper; the escalation window is the clean state
    past its escalation deadline."""
    states = ["never scanned", "findings open", "triaged / baselined",
              "fixed", STATE_RESCAN_CLEAN, "escalation window"]
    current = state_info["state"]
    if current == STATE_RESCAN_CLEAN and state_info["escalation"]:
        current = "escalation window"
    return "".join(
        f'<span class="{"here" if s == current else ""}">{s}</span><span>▸</span>'
        for s in states
    )


_TOOL_LABELS = {"ok": "OK", "no-findings": "CLEAN", "not-applicable": "N/A",
                "not-installed": "NOT INSTALLED", "skipped": "SKIPPED",
                "error": "ERROR", "timeout": "TIMEOUT"}


def _tool_rows_html(tools: list[dict]) -> str:
    """The per-tool result table; non-ok rows surface their reason."""
    rows = "\n".join(
        f'<tr><td class="mono">{_esc(t["name"])}</td>'
        f'<td><span class="chip t-{_esc(t["status"])}">{_esc(_TOOL_LABELS.get(t["status"], t["status"].upper()))}</span>'
        + (f'<div class="treason">{_esc(t["message"])}</div>'
           if t.get("message") and t["status"] not in ("ok", "no-findings") else "")
        + '</td>'
        f'<td class="num">{t["findings"]}</td><td class="num">{t["duration_sec"]} s</td></tr>'
        for t in tools
    )
    return rows or '<tr><td colspan="4" class="dim">no tool results in this snapshot</td></tr>'


def _tool_status_counts(tools: list[dict]) -> tuple[int, int, int]:
    """(ok, error/timeout, not-applicable) counts over the tool rows."""
    return (
        sum(1 for t in tools if t["status"] == "ok"),
        sum(1 for t in tools if t["status"] in ("error", "timeout")),
        sum(1 for t in tools if t["status"] == "not-applicable"),
    )


def _data_payload(
    snap: dict, project: str, counts: dict, tools: list[dict],
    index: list[dict], rows: list[dict], total: int, historical: bool,
) -> dict:
    """The window.__PC_DATA__ payload embedded for LLMs and scripts."""
    return {
        "project": project,
        "ts": snap["ts"],
        "ts_display": snap["ts_display"],
        "profile": snap["profile"],
        "total": total,
        "by_severity": counts,
        "tools": tools,
        "history": list(reversed(index[-12:])),
        "findings_embedded": len(rows),
        "findings_total": total,
        "repo_path": snap.get("repo_path", ""),
        "scan_number": len(index),
        "historical": historical,
    }


def _dashboard_ctx(
    report_dir: Path, snap: dict, index: list[dict], project: str,
    ts: str | None,
) -> dict:
    """All computed values the dashboard template references."""
    historical = ts is not None and ts != index[-1]["ts"]
    total = snap["total"]
    sev = snap.get("by_severity", {})
    counts = {k: sev.get(k, 0) for k in ("CRITICAL", "HIGH", "MEDIUM", "LOW", "INFO")}
    has_history = len(index) > 1 or any(e["total"] for e in index[:-1])
    label, action = _next_action(total, has_history)
    rows = _findings_rows(snap)
    score_info = _score_for_page(report_dir, snap, historical)
    report_abs = str(report_dir.resolve())
    tools = snap.get("tools", [])
    ok_n, err_n, na_n = _tool_status_counts(tools)
    data = _data_payload(snap, project, counts, tools, index, rows, total, historical)
    ctx = _chrome_ctx(report_dir, snap, index, historical, ts)
    ctx.update(_history_ctx(index, counts, total, ctx["nested"]))
    ctx.update({
        "snap": snap, "project": project, "index": index, "tools": tools,
        "historical": historical, "total": total, "counts": counts,
        "label": label, "action": action, "rows": rows,
        "score_info": score_info,
        "grade": score_info["grade"],
        "ok_n": ok_n, "err_n": err_n, "na_n": na_n,
        "report_abs": report_abs,
        "triage_prompt": _triage_prompt(report_abs),
        "finding_rows": _finding_rows_html(rows),
        "tool_rows": _tool_rows_html(tools),
        "data": data,
    })
    return ctx


def _triage_prompt(report_abs: str) -> str:
    """The copyable triage prompt for the dashboard's copy button.
    Paths are pasted into shells and LLM chats on any platform — the
    report path is normalized to forward slashes."""
    report_abs = report_abs.replace("\\", "/")
    return (
        "Triage the polycheck report for this project.\n\n"
        "Report files:\n"
        f"- {report_abs}/polycheck-report.md (human-readable)\n"
        f"- {report_abs}/polycheck-report.json (machine-readable, full findings)\n\n"
        "1) Read the report and check whether these findings are legitimate "
        "(static analyzers can false-positive).\n"
        "2) Fix them one bug at a time — quality and security first.\n"
        "3) Summarize what you fixed and what you rejected as false positives.\n"
        "4) Rerun the polycheck scan on this project so the dashboard shows the delta."
    )



RUNTIME_TOOLS = ("lighthouse", "axe-core")

_REVIEW_CATEGORIES = {"architecture", "structure", "consolidation", "docs",
                      "api", "ux", "workflow"}


_RUNTIME_SUMMARY_KEYS = {
    # metrics keys → card summary, in render order
    "lighthouse": ("score_performance", "score_accessibility",
                   "score_best-practices", "score_seo"),
    "axe-core": ("violations",),
}

_RUNTIME_LABELS = {"lighthouse": "Lighthouse", "axe-core": "axe-core"}

LOCAL_REVIEW_DEFAULTS = {
    "base_url": "http://127.0.0.1:8138/v1",
    "model": "qwen4-local",
}


def _review_history_cards(report_dir: Path, newest_first: bool = True,
                          limit: int | None = None) -> str:
    """Rendered review-history cards, priority-sorted — shared by the
    dashboard teaser and the dedicated review view."""
    from .review import load_review, load_reviews

    index = load_reviews(report_dir)
    if newest_first:
        index = list(reversed(index))
    if limit:
        index = index[:limit]
    cards: list[str] = []
    for entry in index:
        ts = entry.get("ts", "")
        doc = load_review(report_dir, ts) or {}
        suggestions = sorted(
            doc.get("suggestions") or [],
            key=lambda s: {"high": 0, "medium": 1, "low": 2}.get(
                str(s.get("priority", "low")), 3))
        validation = doc.get("validation") or {}
        if validation.get("validated"):
            confirmed = [s for s in suggestions
                         if s.get("verified") is True]
            uncertain = [s for s in suggestions
                         if s.get("verified") is not True]
            items = (
                f'<div class="dim">validated: {validation.get("confirmed", 0)}'
                f' confirmed · {validation.get("rejected", 0)} rejected'
                f' · score {_esc(str((doc.get("review_score") or {}).get("score", "?")))}/100</div>'
                + "".join(
                    f'<div class="rvitem rvok">'
                    f'<span class="chip ok">verified</span>'
                    f'<span class="chip {_esc(str(s.get("priority", "low"))).lower()}">'
                    f'{_esc(str(s.get("priority", "low")))}</span> '
                    f'<span class="rcat">{_esc(str(s.get("category", "")))}</span> '
                    f'<b>{_esc(str(s.get("title", "")))}</b>'
                    f'<div class="msg">{_esc(str(s.get("detail", ""))[:400])}</div></div>'
                    for s in confirmed)
                + (f'<div class="dim" style="margin-top:8px">unverified '
                   f'({len(uncertain)}) — the validator could not confirm '
                   f'these</div>' if uncertain else "")
                + "".join(
                    f'<div class="rvitem">'
                    f'<span class="chip {_esc(str(s.get("priority", "low"))).lower()}">'
                    f'{_esc(str(s.get("priority", "low")))}</span> '
                    f'<span class="rcat">{_esc(str(s.get("category", "")))}</span> '
                    f'<b>{_esc(str(s.get("title", "")))}</b>'
                    f'<div class="msg">{_esc(str(s.get("detail", ""))[:400])}</div></div>'
                    for s in uncertain))
        else:
            items = "".join(
            f'<div class="rvitem">'
            f'<span class="chip {_esc(str(s.get("priority", "low"))).lower()}">'
            f'{_esc(str(s.get("priority", "low")))}</span> '
            f'<span class="rcat">{_esc(str(s.get("category", "")))}</span> '
            f'<b>{_esc(str(s.get("title", "")))}</b>'
            f'<div class="msg">{_esc(str(s.get("detail", ""))[:400])}</div></div>'
            for s in suggestions[:12])
        if not items and doc.get("raw"):
            items = ('<div class="rvitem dim">model output could not be '
                     'parsed as JSON — raw text kept below</div>'
                     f'<pre class="rvraw">{_esc(str(doc["raw"])[:2000])}</pre>')
        score = doc.get("review_score") or {}
        score_html = (f' · score {_esc(str(score.get("score", "?")))}/100'
                      f' ({_esc(str(score.get("n", 0)))} verified-checked)'
                      if score else "")
        validation = doc.get("validation") or {}
        val_html = (f' · {validation.get("confirmed", 0)} confirmed · '
                    f'{validation.get("rejected", 0)} rejected'
                    if validation.get("validated") else "")
        head = (f'<b>{_esc(str(entry.get("ts_display", ts)))}</b> '
                f'<span class="dim">{_esc(str(entry.get("model", "?")))}'
                + (f' · {_esc(str(doc.get("mode")))}' if doc.get("mode") else "")
                + (f' · {_esc(str(doc.get("files_read", 0)))} files read'
                   if doc.get("mode") == "dive" else "")
                + score_html + val_html + '</span>')
        export = ""
        if suggestions:
            payload = json.dumps(
                {"ts": ts, "ts_display": entry.get("ts_display", ts),
                 "model": entry.get("model"), "mode": doc.get("mode"),
                 "validation": doc.get("validation"),
                 "review_score": doc.get("review_score"),
                 "suggestions": suggestions},
                ensure_ascii=False).replace("</", "<\\/")
            export = (
                '<div class="copybar">'
                f'<button type="button" class="rvcopy" data-ts="{_esc(ts)}">'
                'Copy as LLM context</button>'
                f'<button type="button" class="rvdl" data-ts="{_esc(ts)}">'
                'Download .md</button></div>'
                f'<script type="application/json" data-review="{_esc(ts)}">'
                f'{payload}</script>')
        cards.append(f'<div class="rtcard">{head}{items or ""}{export}</div>')
    return "".join(cards) or (
        '<div class="dim">no reviews yet — judgment calls the static '
        'analyzers cannot make</div>')


_SYSCARD_HTML = """<div class="syscard" id="syscard">
  <div class="sysrow"><b>System</b>
    <span id="sysmodel" class="dim">checking model…</span>
    <button type="button" id="sysload" class="hidden">Load LLM model</button>
    <button type="button" id="sysunload" class="hidden">Unload LLM model (free resources)</button>
  </div>
  <div class="sysbar">CPU <div class="pbar"><div class="pfill" id="scpufill"></div></div><span id="scpulabel" class="mono"></span></div>
  <div class="sysbar">VRAM <div class="pbar"><div class="pfill" id="srvram"></div></div><span id="svram" class="mono"></span></div>
  <div class="sysbar">RAM <div class="pbar"><div class="pfill" id="sram"></div></div><span id="sramv" class="mono"></span></div>
  <div class="sysbar">Disk <div class="pbar"><div class="pfill" id="sdisk"></div></div><span id="sdiskv" class="mono"></span></div>
</div>"""

_SYSTEM_CSS = """
.syscard{background:var(--card);border:1px solid var(--line);border-radius:var(--radius);
padding:12px 14px;margin-bottom:10px;font-size:12.5px}
.sysrow{display:flex;align-items:center;gap:10px;margin-bottom:8px;flex-wrap:wrap}
.sysrow button{background:var(--bg);border:1px solid var(--line);color:var(--muted);
font-size:11px;padding:3px 10px;cursor:pointer}
.sysrow button:hover{color:var(--amber);border-color:var(--amber)}
.hidden{display:none}
.sysbar{display:flex;align-items:center;gap:8px;margin:5px 0;font-family:var(--mono);
font-size:11px;color:var(--muted)}
.pbar{flex:1;height:6px;background:#101013;border-radius:4px;overflow:hidden;min-width:120px}
.pfill{height:100%;background:var(--amber);width:0;transition:width .4s}
"""

# Plain JavaScript (single braces) — interpolated into f-string templates
# via {SYSTEM_JS} and into .replace() templates via __SYSTEM_JS__.
_SYSTEM_JS = """
function refreshSystem() {
  fetch('/api/system').then(function(r) { return r.json(); }).then(function(d) {
    if (!d.ok) return;
    function bar(fillId, labelId, used, total) {
      var pct = total > 0 ? Math.min(100, Math.round(100 * used / total)) : 0;
      document.getElementById(fillId).style.width = pct + '%';
      document.getElementById(labelId).textContent =
        (used / 1073741824).toFixed(1) + ' / ' + (total / 1073741824).toFixed(1) + ' GB (' + pct + '%)';
    }
    if (d.vram) bar('srvram', 'svram', d.vram.used_mib * 1048576, d.vram.total_mib * 1048576);
    if (d.cpu) {
      document.getElementById('scpufill').style.width = d.cpu.percent + '%';
      document.getElementById('scpulabel').textContent = d.cpu.percent + '% busy';
    } else {
      document.getElementById('scpufill').style.width = '0';
      document.getElementById('scpulabel').textContent = 'n/a';
    }
    bar('sram', 'sramv', d.ram.used, d.ram.total);
    bar('sdisk', 'sdiskv', d.disk.used, d.disk.total);
    var model = document.getElementById('sysmodel');
    var loadBtn = document.getElementById('sysload');
    var unloadBtn = document.getElementById('sysunload');
    model.textContent = d.local_model_loaded
      ? 'Qwen4 loaded (warm) — LLM review ready'
      : 'Qwen4 not loaded — LLM review loads it on demand';
    loadBtn.classList.toggle('hidden', d.local_model_loaded);
    unloadBtn.classList.toggle('hidden', !d.local_model_loaded);
    loadBtn.onclick = function() { modelAction('load', loadBtn); };
    unloadBtn.onclick = function() { modelAction('unload', unloadBtn); };
  }).catch(function() {});
}
function modelAction(action, btn) {
  btn.disabled = true;
  fetch('/api/review/model', {method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({action: action})})
  .then(function(r) { return r.json(); }).then(function(d) {
    btn.disabled = false;
    if (!d.ok) { document.getElementById('sysmodel').textContent = d.error; return; }
    refreshSystem();
  }).catch(function() { btn.disabled = false; });
}
refreshSystem();
setInterval(refreshSystem, 5000);
"""

_RUNTIME_PAGE_CSS = """
:root{--bg:#141416;--card:#1b1b1e;--text:#e8e6e1;--muted:#a5a1a0;--dim:#6f6c6a;
--line:#2c2c2f;--line-soft:#232326;--amber:#f5a623;--ok:#6fbf73;--crit:#e05252;
--mono:ui-monospace,SFMono-Regular,Menlo,monospace;--sans:system-ui,sans-serif;
--radius:10px}
*{box-sizing:border-box}body{margin:0 auto;background:var(--bg);color:var(--text);
font-family:var(--sans);padding:0 28px 60px;max-width:1180px}
header{display:flex;align-items:baseline;gap:14px;padding:26px 0 18px;
border-bottom:1px solid var(--line)}
.wordmark{font-weight:800;font-size:20px}
.lanes{display:flex;gap:4px;margin-left:auto}
.lane{font-size:12px;padding:4px 12px;border:1px solid var(--line);
color:var(--muted);text-decoration:none}
.lane.active{background:var(--amber);border-color:var(--amber);color:#0c0c0e;
font-weight:700}
h2{font-size:16px;margin:26px 0 10px}
.rtcard{background:var(--card);border:1px solid var(--line);
border-radius:var(--radius);padding:14px 16px;margin-bottom:12px}
.rtsum{font-family:var(--mono);font-size:12px;color:var(--amber);margin-top:6px}
table{border-collapse:collapse;width:100%;margin-top:10px}
td,th{border-bottom:1px solid var(--line-soft);padding:6px 10px;font-size:12.5px;
text-align:left;vertical-align:top}
th{color:var(--dim);font-weight:400;font-size:11px}
.sev{font-family:var(--mono);font-size:10px;padding:2px 7px;border-radius:5px;
border:1px solid var(--line)}
.sev.CRITICAL,.sev.HIGH{color:var(--crit)}.sev.MEDIUM{color:var(--amber)}
.sev.LOW,.sev.INFO{color:var(--muted)}
.dim{color:var(--muted);font-size:12px}
.mono{font-family:var(--mono);font-size:11px}
"""


def _runtime_scan_card(entry: dict, snap: dict) -> str:
    """One runtime-results card: tool rows with summaries + the findings
    table, shared by the runtime lane's history and full-scan results."""
    rows = "".join(
        f'<tr><td><span class="sev {_esc(str(f.get("severity")))}">'
        f'{_esc(str(f.get("severity")))}</span></td>'
        f'<td class="mono">{_esc(str(f.get("tool")))} · '
        f'{_esc(str(f.get("rule")))}</td>'
        f'<td class="mono">{_esc(str(f.get("file") or ""))}:'
        f'{_esc(str(f.get("line") or ""))}</td>'
        f'<td>{_esc(str(f.get("message", "")))}</td></tr>'
        for f in (snap.get("findings") or [])[:40])
    tool_cards = []
    for t in snap.get("tools") or []:
        if t.get("name") not in RUNTIME_TOOLS:
            continue
        summary = _runtime_card_summary(t.get("name", ""), t.get("metrics"))
        tool_cards.append(
            f'<div><b>{_esc(_RUNTIME_LABELS.get(t.get("name", ""), t.get("name", "")))}</b> '
            f'<span class="dim">{_esc(str(t.get("status", "")))} · '
            f'{t.get("findings", 0)} findings</span>'
            + (f'<div class="rtsum">{_esc(summary)}</div>' if summary else "")
            + "</div>")
    return (
        f'<div class="rtcard"><b>{_esc(str(entry.get("ts_display", entry.get("ts", ""))))}</b>'
        + "".join(f'<div style="margin-top:8px">{c}</div>' for c in tool_cards)
        + (f'<table><tr><th>sev</th><th>tool · rule</th><th>location</th>'
           f'<th>message</th></tr>{rows}</table>' if rows else "")
        + "</div>")


def generate_runtime_page(report_dir: Path, project: str = "") -> Path:
    """The Runtime lane view (runtime.html): the runtime tools (Run
    buttons in serve mode, System card) plus one card per runtime scan
    (Lighthouse, axe-core), newest first — findings, category scores,
    violation counts. The runtime scans never touch the findings
    dashboard's data; this page is where they live."""
    from .review import load_review  # noqa: F401 — parity with review page

    report_dir = Path(report_dir)
    run_enabled = _rescan_possible(report_dir)
    index = load_runtime_index(report_dir)
    cards: list[str] = []
    for entry in reversed(index):
        snap_file = report_dir / entry.get("file", "")
        try:
            snap = json.loads(snap_file.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        cards.append(_runtime_scan_card(entry, snap))
    # full scans that ran runtime tools as part of a static scan keep
    # their runtime results visible here too (deep profile on web repos)
    shown_ts = {e.get("ts") for e in index}
    for entry in reversed(load_index(report_dir)):
        if entry.get("ts") in shown_ts:
            continue
        if not any(t.get("name") in RUNTIME_TOOLS
                   for t in (entry.get("tools") or [])):
            continue
        snap_file = report_dir / entry.get("file", "")
        try:
            snap = json.loads(snap_file.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        cards.append(_runtime_scan_card(entry, snap))
    tools_section = _runtime_html(_latest_static_runtime_rows(report_dir),
                                  run_enabled, report_dir=report_dir)
    if not tools_section:
        tools_section = ('<div class="rtcard dim">no runtime tool has run '
                         'on this project yet — Lighthouse and axe-core '
                         'appear here after their first run</div>')
    static_note = "" if run_enabled else (
        '<div class="dim">Static page — runtime scans run from the GUI '
        '(polycheck dashboard --serve).</div>')
    syscard = _SYSCARD_HTML if run_enabled else ""
    empty = ('<div class="rtcard dim">no runtime results yet — hit Run on '
             'a tool above</div>' if not cards and run_enabled else
             ('' if cards else
              '<div class="rtcard dim">no runtime results recorded</div>'))
    doc = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<link rel="icon" href="data:,">
<title>Runtime — {_esc(project) if project else "project"}</title>
<style>{_RUNTIME_PAGE_CSS}{_SYSTEM_CSS}
.runtime-run{{background:var(--bg);border:1px solid var(--amber);color:var(--amber);
font-family:var(--sans);font-size:12px;padding:5px 14px;cursor:pointer;margin-top:8px}}
.runtime-run:disabled{{opacity:.5;cursor:default}}
</style></head>
<body>
<header><a class="lane" href="dashboard.html">← Findings</a>
<span class="wordmark">polycheck</span>
<nav class="lanes">
<a class="lane" href="dashboard.html">Findings</a>
<a class="lane" href="review.html">LLM Review</a>
<a class="lane active" href="runtime.html">Runtime</a>
</nav></header>
{syscard}
<h2>Runtime tools</h2>
{tools_section}
<h2>Runtime results{f" — {_esc(project)}" if project else ""}</h2>
<p class="dim">Runtime scans audit the BUILT app (Lighthouse: Core Web Vitals
and accessibility scores; axe-core: accessibility violations). They record
here and never displace the static findings dashboard's history.</p>
{empty}{"".join(cards)}
{static_note}
<script>var PC = {{project: {json.dumps(project, ensure_ascii=False)}}};</script>
<script>{_SYSTEM_JS}
document.querySelectorAll('.runtime-run').forEach(function(b) {{
  b.addEventListener('click', function() {{
    b.disabled = true;
    fetch('/api/run-runtime', {{method: 'POST', headers: {{'Content-Type': 'application/json'}},
      body: JSON.stringify({{project: PC.project, tool: b.dataset.tool}})}})
    .then(function(r) {{ return r.json(); }}).then(function(d) {{
      if (!d.ok) {{ b.disabled = false; return; }}
      pollRuntime(d.job.id);
    }}).catch(function() {{ b.disabled = false; }});
  }});
}});
function pollRuntime(jobId) {{
  var poll = setInterval(function() {{
    fetch('/api/jobs').then(function(r) {{ return r.json(); }}).then(function(jd) {{
      var job = (jd.jobs || []).filter(function(x) {{ return x.id === jobId; }})[0];
      if (job && job.status === 'running') return;
      clearInterval(poll);
      location.reload();
    }}).catch(function() {{}});
  }}, 2000);
}}
</script>
</body></html>
"""
    out = report_dir / "runtime.html"
    out.write_text(doc, encoding="utf-8")
    return out


def _review_teaser(report_dir: Path, run_enabled: bool) -> str:
    """Compact LLM Review card on the findings dashboard: the latest
    review's state plus the link into the dedicated review view. The
    full form, live view, and history live on review.html — the lanes
    pattern: one view per analysis type."""
    from .review import load_review, load_reviews

    index = load_reviews(report_dir)
    body: str
    if index:
        latest = index[-1]
        doc = load_review(report_dir, latest.get("ts", "")) or {}
        n = len(doc.get("suggestions") or [])
        top = sorted(
            doc.get("suggestions") or [],
            key=lambda s: {"high": 0, "medium": 1, "low": 2}.get(
                str(s.get("priority", "low")), 3))[:3]
        top_html = "".join(
            '<div class="rvitem"><span class="chip '
            f'{_esc(str(s.get("priority", "low"))).lower()}">'
            f'{_esc(str(s.get("priority", "low")))}</span> '
            f'<b>{_esc(str(s.get("title", "")))}</b></div>' for s in top)
        body = (f'<div class="dim">{_esc(str(latest.get("ts_display", "")))}'
                f' · {_esc(str(latest.get("model", "?")))} · {n} suggestions</div>'
                + top_html)
    else:
        body = ('<div class="dim">no reviews yet — judgment calls the '
                'static analyzers cannot make</div>')
    run_hint = ('<div class="dim">Run reviews from the LLM Review view.'
                '</div>' if run_enabled else "")
    return (
        '<div class="runtime" id="reviewsection"><h2>LLM Review</h2>'
        f'<div class="rtcard">{body}</div>{run_hint}'
        '<a class="lane" href="review.html" style="display:inline-block;'
        'margin-top:8px">Open LLM Review →</a></div>')


def _rescan_possible(report_dir: Path) -> bool:
    """A review can run when the project's scan history records the repo
    path (the GUI starts jobs against it)."""
    index = load_index(report_dir)
    return bool(index and (index[-1].get("repo_path") or "").strip())


REVIEW_PAGE_TEMPLATE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>LLM Review — __TITLE__</title>
<style>
:root{--bg:#141416;--card:#1b1b1e;--text:#e8e6e1;--muted:#a5a1a0;--dim:#6f6c6a;--line:#2c2c2f;--line-soft:#232326;--amber:#f5a623;--mono:ui-monospace,SFMono-Regular,Menlo,monospace;--sans:system-ui,sans-serif;--radius:10px}
*{box-sizing:border-box}body{margin:0 auto;background:var(--bg);color:var(--text);font-family:var(--sans);padding:0 28px 60px;max-width:1180px}
header{display:flex;align-items:baseline;gap:14px;padding:26px 0 18px;border-bottom:1px solid var(--line)}
.wordmark{font-weight:800;font-size:20px}
.lanes{display:flex;gap:4px;margin-left:auto}
.lane{font-size:12px;padding:4px 12px;border:1px solid var(--line);color:var(--muted);text-decoration:none}
.lane.active{background:var(--amber);border-color:var(--amber);color:#0c0c0e;font-weight:700}
h1{font-size:22px;margin:24px 0 6px}
h2{font-size:16px;margin:26px 0 10px}
a{color:var(--amber)}
.rtcard{background:var(--card);border:1px solid var(--line);border-radius:var(--radius);padding:14px 16px;margin-bottom:12px}
.rvin{background:var(--bg);border:1px solid var(--line);color:var(--text);font-family:var(--mono);font-size:12px;padding:6px 8px;margin:0 6px 6px 0;width:270px}
button{background:var(--amber);border:none;color:#0c0c0e;font-weight:700;font-family:var(--sans);font-size:12px;padding:6px 14px;cursor:pointer}
button:disabled{opacity:.5;cursor:default}
.dim,.rvfact{color:var(--muted);font-size:12px}
.mono{font-family:var(--mono);font-size:11px}
.rvfact{margin-bottom:6px}
.hidden{display:none}
.chip{font-family:var(--mono);font-size:10px;padding:1px 6px;border:1px solid var(--line)}
.chip.high{color:#ff6b6b;border-color:#ff6b6b}
.chip.medium{color:var(--amber);border-color:var(--amber)}
.chip.low{color:var(--muted)}
.chip.ok{color:#7dd87d;border-color:#7dd87d}
.rvitem{padding:8px 0;border-top:1px solid var(--line-soft)}
.rvitem .rcat{font-family:var(--mono);font-size:10px;letter-spacing:.08em;color:var(--dim);margin:0 6px}
.rvitem .msg{color:var(--muted);font-size:12.5px;margin-top:2px}
.rvbar{height:6px;background:var(--line);margin:8px 0 4px}
.rvbarfill{height:6px;background:var(--amber);transition:width .6s}
.rvfiles{font-size:10.5px;color:var(--dim);word-break:break-all}
label{font-size:12.5px}
.rvseg{display:flex;gap:18px;margin-bottom:10px}
__SYSTEM_CSS__
</style></head>
<body>
<header>
  <a class="lane" href="dashboard.html">← Findings</a>
  <span class="wordmark">polycheck</span>
  <span class="lanes">
    <a class="lane" href="dashboard.html">Findings</a>
    <a class="lane active" href="review.html">LLM Review</a>
    <a class="lane" href="runtime.html">Runtime</a>
  </span>
</header>
<h1>LLM Review — __TITLE__</h1>
__SYSCARD__
<div class="dim">Judgment-based improvements the static analyzers cannot express — structure, docs, architecture, workflows, UX. Prioritized high → low. Results never enter the baseline or the score.</div>
__FORM__
<div class="rtcard" id="rvlive" hidden><button type="button" id="rvstop">Stop review</button></div>
<h2>Review history</h2>
__CARDS__
__STATIC_NOTE__
<script>
var PC = {project: __PROJECT__, local: __LOCAL__};
var rvrun = document.getElementById("rvrun");
var rvlocal = document.getElementById("rvlocal");
var rvremote = document.getElementById("rvremote");
function syncMode() {
  if (!rvlocal) return;
  document.getElementById("rvlocalbox").className = rvlocal.checked ? "" : "hidden";
  document.getElementById("rvremotebox").className = rvlocal.checked ? "hidden" : "";
}
if (rvlocal) { rvlocal.addEventListener("change", syncMode);
  rvremote.addEventListener("change", syncMode); syncMode(); }
var rvload = document.getElementById("rvload");
if (rvload) rvload.addEventListener("click", function() {
  rvload.disabled = true;
  fetch("/api/review/models", {method:"POST", headers:{"Content-Type":"application/json"},
    body: JSON.stringify({base_url: document.getElementById("rvbase").value.trim(),
      api_key: document.getElementById("rvkey").value})})
  .then(function(r){ return r.json(); }).then(function(d){
    rvload.disabled = false;
    var list = document.getElementById("rvmodels");
    list.innerHTML = "";
    if (!d.ok) { document.getElementById("rvstatus").textContent = "Models: " + (d.error || "failed"); return; }
    (d.models || []).forEach(function(m){
      var opt = document.createElement("option");
      opt.value = m; list.appendChild(opt);
    });
    document.getElementById("rvstatus").textContent = (d.models || []).length + " models loaded";
  }).catch(function(){ rvload.disabled = false;
    document.getElementById("rvstatus").textContent = "GUI server not running"; });
});
function pollReview(jobId) {
  var st = document.getElementById("rvstatus");
  var live = document.getElementById("rvlive");
  var stopBtn = document.getElementById("rvstop");
  if (stopBtn) {
    stopBtn.hidden = false;
    stopBtn.onclick = function() {
      stopBtn.disabled = true;
      st.textContent = "Stopping — freeing VRAM/RAM…";
      fetch("/api/stop", {method:"POST", headers:{"Content-Type":"application/json"},
        body: JSON.stringify({job_id: jobId})});
    };
  }
  var poll = setInterval(function(){
    fetch("/api/jobs").then(function(r){ return r.json(); }).then(function(jd){
      var job = (jd.jobs || []).filter(function(x){ return x.id === jobId; })[0];
      {
        fetch("/api/review/progress?project=" + encodeURIComponent(PC.project))
          .then(function(r){ return r.json(); }).then(function(pd){
          if (!pd.ok || !pd.active) return;
          live.hidden = false;
          var pct = Math.min(100, Math.round(100 * (pd.files_read || 0) / Math.max(pd.files_estimate || 30, 1)));
          var el = pd.started ? Math.max(0, Math.floor(Date.now() / 1000 - pd.started)) : 0;
          var eltxt = Math.floor(el / 60) + ":" + ("0" + (el % 60)).slice(-2);
          live.innerHTML = "<b>Live</b> <div class=dim>" + (pd.phase || "") + " · " + (pd.current || "") + " · " + eltxt + " elapsed</div>"
            + '<div class=rvbar><div class=rvbarfill style="width:' + pct + '%"></div></div>'
            + "<div class=dim>" + (pd.files_read || 0) + " files read · " + (pd.chars_read || 0).toLocaleString() + " chars · " + pct + "% est. coverage</div>"
            + '<div class="mono rvfiles">' + ((pd.files_read_list || []).slice(-6).join(" · ")) + "</div>";
        });
      }
      if (job && job.status === "running") return;
      clearInterval(poll);
      location.reload();
    });
  }, 2000);
}
var diveJobActive = false;
(function resumePolling() {
  if (!rvrun) return;
  fetch("/api/jobs").then(function(r){ return r.json(); }).then(function(jd){
    var job = (jd.jobs || []).filter(function(x){
      return x.profile === "review" && x.status === "running"
        && x.project === PC.project; })[0];
    if (!job) return;
    diveJobActive = true;
    var st = document.getElementById("rvstatus");
    if (st) st.textContent = "A review is running — live progress below.";
    rvrun.disabled = true;
    rvrun.textContent = "A review is currently running";
    pollReview(job.id);
  });
})();
if (rvrun) rvrun.addEventListener("click", function() {
  var st = document.getElementById("rvstatus");
  var isLocal = rvlocal.checked;
  rvrun.disabled = true;
  st.textContent = isLocal ? "Starting the local reviewer (loads Qwen4 on demand)…" : "Reviewing…";
  fetch("/api/review", {method:"POST", headers:{"Content-Type":"application/json"},
    body: JSON.stringify({project: PC.project,
      base_url: isLocal ? PC.local.base_url : document.getElementById("rvbase").value.trim(),
      model: isLocal ? PC.local.model : document.getElementById("rvmodel").value.trim(),
      api_key: isLocal ? "" : document.getElementById("rvkey").value,
      mode: document.getElementById("rvbundle").checked ? "bundle" : "dive"})})
  .then(function(r){ return r.json(); }).then(function(d){
    if (!d.ok) { st.textContent = "Error: " + (d.error || "failed"); rvrun.disabled = false; return; }
    pollReview(d.job.id);
  }).catch(function(){ rvrun.disabled = false;
    st.textContent = "GUI server not running — polycheck dashboard --serve"; });
});
function reviewMd(ts) {
  var el = document.querySelector('script[data-review="' + ts + '"]');
  if (!el) return "";
  var d = JSON.parse(el.textContent);
  var out = ["# polycheck LLM review — " + (d.ts_display || d.ts) +
             " · model " + (d.model || "?")];
  var v = d.validation || {};
  if (v.validated) out.push("validated: " + (v.confirmed || 0) +
    " confirmed · " + (v.rejected || 0) + " rejected" +
    (d.review_score ? " · score " + d.review_score.score + "/100" : ""));
  (d.suggestions || []).forEach(function(s) {
    out.push("", "## [" + (s.priority || "low") + " · " +
      (s.category || "") + "] " + (s.title || ""));
    if (s.detail) out.push(s.detail);
    if (s.evidence) out.push("evidence: " + s.evidence);
    out.push("verified: " + (s.verified === true ? "confirmed" :
      (s.verified === false ? "rejected" : "uncertain")));
  });
  return out.join("\\n");
}
document.querySelectorAll(".rvcopy").forEach(function(b) {
  b.addEventListener("click", function() {
    navigator.clipboard.writeText(reviewMd(b.dataset.ts)).then(function() {
      b.textContent = "Copied ✓";
    });
  });
});
document.querySelectorAll(".rvdl").forEach(function(b) {
  b.addEventListener("click", function() {
    var blob = new Blob([reviewMd(b.dataset.ts)], {type: "text/markdown"});
    var a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = "polycheck-review-" + b.dataset.ts + ".md";
    a.click();
    URL.revokeObjectURL(a.href);
  });
});
__SYSTEM_JS__
</script>
</body></html>
"""


def generate_review_page(report_dir: Path, project: str = "") -> Path:
    """Generate the dedicated LLM Review view (review.html): local-first
    config (Qwen4 keyless on loopback by default, remote endpoints via
    toggle), deep-dive default, live progress, prioritized history.
    One view per analysis lane — the findings dashboard stays lean."""
    report_dir = Path(report_dir)
    local = LOCAL_REVIEW_DEFAULTS
    run_enabled = _rescan_possible(report_dir)
    cards = _review_history_cards(report_dir)
    form = ""
    if run_enabled:
        local_facts = (
            '<div class="rvfact mono">endpoint '
            f'{_esc(local["base_url"])} · model {_esc(local["model"])}</div>'
            '<div class="dim">Runs on this machine: the 36 GB model streams '
            'from the SSD, the MoE experts compute on CPU (that is why VRAM '
            'stays low during a review — attention + quantized KV cache fit '
            'in a sliver of the 12 GB VRAM). The server starts on demand '
            'and STAYS WARM after a review — the next one is fast. Unload '
            'it from any System card to free RAM. Nothing is uploaded '
            'anywhere.</div>')
        form = (
            '<div class="rtcard" id="rvform">'
            '<div class="rvseg">'
            '<label><input type="radio" name="rvwhere" id="rvlocal" checked>'
            ' <b>Local (default)</b> — Qwen4-35B-A3B, keyless, code never '
            'leaves this machine</label>'
            '<label><input type="radio" name="rvwhere" id="rvremote"> '
            '<b>Remote</b> — any OpenAI-compatible endpoint</label>'
            '</div>'
            '<div id="rvlocalbox">' + local_facts + '</div>'
            '<div id="rvremotebox" class="hidden">'
            '<input id="rvbase" class="rvin" '
            'placeholder="https://openrouter.ai/api/v1" autocomplete="off">'
            '<input id="rvmodel" class="rvin" list="rvmodels" '
            'placeholder="model id (or pick below)" autocomplete="off">'
            '<datalist id="rvmodels"></datalist>'
            '<button type="button" id="rvload">Load models</button>'
            '<input id="rvkey" class="rvin" type="password" '
            'placeholder="API key" autocomplete="off">'
            '</div>'
            '<label class="dim"><input type="checkbox" id="rvdive" checked> '
            'deep dive (default — the model explores the repo itself, '
            'live progress below)</label> · '
            '<label class="dim"><input type="checkbox" id="rvbundle"> '
            'bundle mode (single-shot, curated bundle)</label>'
            '<br><button type="button" id="rvrun">Run review</button>'
            '<span id="rvstatus" class="dim"></span>'
            '<div class="dim">A credential guard refuses the run if the '
            'material matches a secret pattern. Suggestions never enter '
            'the baseline, the diff, or the score.</div>'
            '</div>')
    static_note = "" if run_enabled else (
        '<div class="dim">Static page — run reviews from the GUI '
        '(polycheck dashboard --serve).</div>')
    doc = (REVIEW_PAGE_TEMPLATE
           .replace("__TITLE__", _esc(project or "project"))
           .replace("__SYSCARD__", _SYSCARD_HTML if run_enabled else "")
           .replace("__SYSTEM_JS__", _SYSTEM_JS if run_enabled else "")
           .replace("__SYSTEM_CSS__", _SYSTEM_CSS if run_enabled else "")
           .replace("__FORM__", form)
           .replace("__CARDS__", cards)
           .replace("__STATIC_NOTE__", static_note)
           .replace("__PROJECT__", json.dumps(project, ensure_ascii=False))
           .replace("__LOCAL__", json.dumps(local, ensure_ascii=False)))
    out = report_dir / "review.html"
    out.write_text(doc, encoding="utf-8")
    return out



def _runtime_card_summary(tool: str, metrics: dict | None) -> str:
    """The card's last-result summary: Lighthouse category scores,
    axe-core's violation count — 'the last result summary' from the
    scan history's own tool rows."""
    if not metrics:
        return ""
    if tool == "axe-core":
        v = metrics.get("violations")
        if v is None:
            return ""
        plural = "" if v == 1 else "s"
        return f"{v} violation{plural}"
    parts = []
    labels = {"score_performance": "perf", "score_accessibility": "a11y",
              "score_best-practices": "bp", "score_seo": "seo"}
    for key in _RUNTIME_SUMMARY_KEYS.get(tool, ()):
        if key in metrics:
            parts.append(f"{labels[key]} {metrics[key]}")
    return " · ".join(parts)


def _latest_static_runtime_rows(report_dir: Path) -> list[dict]:
    """The latest static snapshot's runtime tool rows (empty when the
    latest scan ran no runtime tools) — the runtime page's Run buttons
    also come from full scans that included lighthouse/axe-core."""
    index = load_index(report_dir)
    if not index:
        return []
    return [t for t in (index[-1].get("tools") or [])
            if t.get("name") in RUNTIME_TOOLS]


def _runtime_html(tools: list[dict], run_enabled: bool, report_dir=None) -> str:
    """The Runtime section: cards for the runtime analyzers the scan
    ran, each with the last result summary and (serve mode) a Run
    button. Runtime-only runs record in the runtime lane — their last
    state merges in here so the Run buttons and summaries survive a
    static-only latest snapshot. A repo whose scans never included a
    runtime tool sees nothing — no dead UI on static repos."""
    rows = [t for t in tools if t.get("name") in RUNTIME_TOOLS]
    if report_dir is not None:
        seen = {t.get("name") for t in rows}
        runtime_index = load_runtime_index(report_dir)
        if runtime_index:
            snap_file = report_dir / runtime_index[-1].get("file", "")
            try:
                snap = json.loads(snap_file.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                snap = {}
            for t in snap.get("tools") or []:
                if t.get("name") in RUNTIME_TOOLS and t.get("name") not in seen:
                    rows.append(t)
                    seen.add(t.get("name"))
    if not rows:
        return ""
    cards = []
    for t in rows:
        summary = _runtime_card_summary(t["name"], t.get("metrics"))
        summary_html = f'<div class="rtsum">{_esc(summary)}</div>' if summary else ""
        btn = (f'<button type="button" class="runtime-run" '
               f'data-tool="{_esc(t["name"])}" '
               f'id="runruntime-{_esc(t["name"])}">Run</button>'
               if run_enabled else "")
        cards.append(
            f'<div class="rtcard"><b>{_esc(_RUNTIME_LABELS.get(t["name"], t["name"]))}</b> '
            f'<span class="dim">{_esc(t.get("status", ""))} · '
            f'{t.get("findings", 0)} findings</span>'
            f'{summary_html}{btn}</div>'
        )
    return (
        '<div class="runtime"><h2>Runtime</h2>'
        + "".join(cards)
        + '<div class="dim">audits the built app — static analysis sees '
          'the code, this sees what the browser does with it</div></div>'
    )


def _rescan_html(snap: dict, historical: bool) -> str:
    """The Rescan button + status span; hidden for archive pages and
    repos without a recorded path (the server cannot rescan those)."""
    if snap.get("repo_path") and not historical:
        return (
            '<button type="button" id="rescanbtn">Rescan</button>'
            '<span id="rescanstatus" class="dim"></span>'
        )
    return ""


def _back_html(report_dir: Path, nested: bool) -> str:
    """The projects back link, only when the parent really is a
    projects index (a semantic check — stray index.html files must not
    produce a dead link)."""
    if not _is_projects_index(report_dir.parent):
        return ""
    parent = "../../" if nested else "../"
    return f'<a class="back" href="{parent}index.html">← projects</a>'


def _chrome_ctx(
    report_dir: Path, snap: dict, index: list[dict],
    historical: bool, ts: str | None,
) -> dict:
    """Page chrome: back link, rescan button, historical banner, stepper,
    rating ring. Nested = per-scan pages sit one level deeper."""
    nested = ts is not None
    rescan_html = _rescan_html(snap, historical)
    back_html = _back_html(report_dir, nested)
    hist_banner = (
        f'<div class="histbanner">HISTORICAL SCAN — {_esc(snap["ts_display"])} · '
        f'this is not the current state — <a href="../../dashboard.html">open the current dashboard</a></div>'
        if historical else ""
    )
    score = _score_for_page(report_dir, snap, historical)["score"]
    return {
        "nested": nested,
        "lane_prefix": "../../" if nested else "",
        "rescan_html": rescan_html,
        "back_html": back_html,
        "hist_banner": hist_banner,
        "stepper": _stepper_html(compute_state(report_dir, snap, index)),
        "ring": _ring_svg(score) if score is not None else "",
    }


def _history_ctx(
    index: list[dict], counts: dict, total: int, nested: bool,
) -> dict:
    """History table rows and the severity filter chips."""
    hist_rows = list(reversed(index[-12:]))
    hist_html = "\n".join(
        f'<tr><td class="mono"><a class="hlink" href="{"../../" if nested else ""}history/{_esc(e["ts"])}/dashboard.html">{_esc(e["ts_display"])}</a></td>'
        f'<td class="mono">{_esc(e["profile"])}</td>'
        f'<td class="num">{e.get("score") if e.get("score") is not None else "—"}</td>'
        f'<td class="num">{e["total"]}</td><td class="num">{e.get("by_severity", {}).get("CRITICAL", 0)}</td>'
        f'<td class="num">{e.get("by_severity", {}).get("HIGH", 0)}</td>'
        f'<td class="num"><span class="f">{e.get("new", 0)}</span> new / <span class="g">{e.get("fixed", 0)}</span> fixed</td></tr>'
        for e in hist_rows
    )
    sev_counts = ", ".join(f"{k} {v:,}" for k, v in counts.items())
    filter_chips = f'<button class="fchip" data-sev="ALL">ALL {total:,}</button>' + "".join(
        f'<button class="fchip" data-sev="{k}">{SEV_SHORT[k]} {counts[k]:,}</button>'
        for k in ("CRITICAL", "HIGH", "MEDIUM", "LOW", "INFO")
        if counts.get(k)
    )
    return {
        "hist_rows": hist_rows,
        "hist_html": hist_html,
        "sev_counts": sev_counts,
        "filter_chips": filter_chips,
    }


def _write_dashboard(
    report_dir: Path, snap: dict, index: list[dict], project: str,
    ts: str | None = None,
) -> Path:
    ctx = _dashboard_ctx(report_dir, snap, index, project, ts)
    doc = _dashboard_doc(ctx)
    out = report_dir / ("dashboard.html" if ts is None
                        else f"history/{ts}/dashboard.html")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(doc, encoding="utf-8")
    return out


def _dashboard_doc(ctx: dict) -> str:
    """The dashboard HTML template; every value comes pre-computed in ctx."""
    back_html = ctx["back_html"]
    lane_prefix = ctx["lane_prefix"]
    nested = ctx["nested"]
    snap = ctx["snap"]
    project = ctx["project"]
    stepper = ctx["stepper"]
    hist_banner = ctx["hist_banner"]
    total = ctx["total"]
    index = ctx["index"]
    tools = ctx["tools"]
    label = ctx["label"]
    action = ctx["action"]
    sev_counts = ctx["sev_counts"]
    ok_n = ctx["ok_n"]
    err_n = ctx["err_n"]
    na_n = ctx["na_n"]
    ring = ctx["ring"]
    score_info = ctx["score_info"]
    grade = ctx["grade"]
    rescan_html = ctx["rescan_html"]
    counts = ctx["counts"]
    tool_rows = ctx["tool_rows"]
    hist_rows = ctx["hist_rows"]
    hist_html = ctx["hist_html"]
    rows = ctx["rows"]
    filter_chips = ctx["filter_chips"]
    finding_rows = ctx["finding_rows"]
    triage_prompt = ctx["triage_prompt"]
    report_abs = ctx["report_abs"]
    data = ctx["data"]
    doc = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<link rel="icon" href="data:,">
<title>polycheck — {_esc(project or "scan")}</title>
<style>
  :root{{
    --bg:#0c0c0e; --line:#232328; --line-soft:#1b1b1f;
    --text:#e8e6e1; --muted:#8f8d86; --dim:#5c5a55;
    --amber:#f0b429; --crit:#ff5d5d; --high:#ff9440; --low:#8f8d86;
    --ok:#58a66b;
    --mono:ui-monospace,'SFMono-Regular',Menlo,Consolas,monospace;
    --sans:-apple-system,'Segoe UI',Roboto,'Helvetica Neue',sans-serif;
  }}
  *{{box-sizing:border-box;margin:0;padding:0}}
  body{{background:var(--bg);color:var(--text);font-family:var(--sans);font-size:15px;line-height:1.5}}
  .wrap{{max-width:1180px;margin:0 auto;padding:0 28px 60px}}
  header{{display:flex;align-items:baseline;gap:14px;padding:26px 0 18px;border-bottom:1px solid var(--line)}}
  .wordmark{{font-weight:800;font-size:20px;letter-spacing:-.02em}}
  .wordmark::after{{content:"";display:inline-block;width:9px;height:9px;background:var(--amber);margin-left:3px}}
  .ver{{font-family:var(--mono);font-size:12px;color:var(--muted)}}
  .proj{{margin-left:auto;font-family:var(--mono);font-size:13px;color:var(--muted)}}
  .lanes{{display:flex;gap:4px;margin-left:auto}}
  .syscard{{background:var(--card);border:1px solid var(--line);border-radius:var(--radius);
    padding:10px 14px;margin:14px 0;font-size:12.5px}}
  .sysrow{{display:flex;gap:10px;align-items:center;margin-bottom:8px;flex-wrap:wrap}}
  .hidden{{display:none}}
  .sysrow button{{background:var(--bg);border:1px solid var(--line);color:var(--muted);
    font-family:var(--sans);font-size:11px;padding:4px 10px;cursor:pointer}}
  .sysrow button:hover{{color:var(--amber);border-color:var(--amber)}}
  .sysbar{{display:flex;align-items:center;gap:8px;margin:4px 0;font-family:var(--mono);font-size:11px;color:var(--muted)}}
  .sysbar .pbar{{flex:0 0 220px;margin:0}}
  .lane{{font-family:var(--sans);font-size:12px;padding:4px 12px;border:1px solid var(--line);color:var(--muted);text-decoration:none}}
  .lane.active{{background:var(--amber);border-color:var(--amber);color:#0c0c0e;font-weight:700}}
  .lane:not(.active):not(.dim):hover{{border-color:var(--amber);color:var(--amber)}}
  .proj b{{color:var(--text);font-weight:600}}
  .state{{display:flex;border:1px solid var(--line);border-top:none;font-family:var(--mono);font-size:11px;overflow-x:auto}}
  .state span{{padding:7px 14px;color:var(--dim);white-space:nowrap;border-right:1px solid var(--line-soft)}}
  .state .here{{color:var(--amber);background:#17130a}}
  .hero{{display:grid;grid-template-columns:minmax(0,1.25fr) minmax(0,1fr);border-bottom:1px solid var(--line)}}
  .hero-left{{padding:30px 34px 30px 0}}
  .total{{font-family:var(--mono);font-weight:700;font-size:84px;line-height:1;color:var(--amber);letter-spacing:-.03em}}
  .total small{{font-size:20px;color:var(--muted);font-weight:400;letter-spacing:0}}
  .stateline{{margin-top:10px;color:var(--muted)}}
  .stateline b{{color:var(--text)}}
  .next{{margin-top:16px;border-left:3px solid var(--amber);padding:8px 0 8px 14px}}
  .next .label{{font-family:var(--mono);font-size:11px;color:var(--amber);letter-spacing:.08em}}
  .next p{{margin-top:3px}}
  .hero-right{{padding:30px 0 30px 34px;border-left:1px solid var(--line);font-family:var(--mono);font-size:12px;color:var(--muted);line-height:1.9}}
  #scanlive{{margin-top:14px;border:1px dashed #4a4122;padding:10px 14px}}
  #scanlive.hidden{{display:none}}
  .sltitle{{color:var(--amber);font-size:10px;letter-spacing:.12em}}
  .pbar{{height:6px;background:#26261f;margin:8px 0 10px}}
  .pfill{{height:6px;background:var(--amber);width:0}}
  .slrow{{font-family:var(--mono);font-size:11.5px;padding:2px 0}}
  .slrow.ok{{color:var(--ok)}}
  .slrow.pend{{color:var(--dim)}}
  .slrow.run{{color:var(--amber)}}
  .slrow.err{{color:var(--crit)}}
  #slstop{{margin-top:8px;background:none;border:1px solid var(--crit);color:var(--crit);
    font-family:var(--mono);font-size:11px;padding:4px 10px;cursor:pointer}}
  .hero-right b{{color:var(--text)}}
  .kpis{{display:grid;grid-template-columns:repeat(5,1fr);border-bottom:1px solid var(--line)}}
  .kpi{{padding:18px 18px 16px;border-right:1px solid var(--line-soft)}}
  .kpi:last-child{{border-right:none}}
  .kpi .n{{font-family:var(--mono);font-size:30px;font-weight:700;letter-spacing:-.02em}}
  .kpi .l{{font-family:var(--mono);font-size:10px;letter-spacing:.12em;color:var(--muted);margin-top:2px}}
  .kpi.crit .n{{color:var(--crit)}} .kpi.high .n{{color:var(--high)}}
  .kpi.med .n{{color:var(--amber)}} .kpi.low .n{{color:var(--low)}}
  .treason{{font-family:var(--mono);font-size:10px;color:var(--dim);margin-top:3px;font-weight:400}}
  .copybar{{display:flex;gap:10px;margin:6px 0 10px;flex-wrap:wrap}}
  .copybar button{{background:#131316;border:1px solid var(--line);color:var(--amber);
    font-family:var(--mono);font-size:11px;padding:5px 12px;cursor:pointer}}
  .copybar button:hover{{border-color:var(--amber)}}
  #promptbox{{margin:8px 0}}
  #promptbox textarea{{width:100%;min-height:170px;background:#0c0c0e;color:var(--text);
    border:1px solid var(--line);font-family:var(--mono);font-size:11.5px;padding:10px}}
  #rescanbtn{{background:var(--amber);border:none;color:#0c0c0e;font-weight:700;
    font-family:var(--sans);font-size:12px;padding:6px 14px;cursor:pointer;margin-right:8px}}
  .runtime{{margin-top:6px}}
  .rtcard{{border:1px solid var(--line);padding:10px 12px;margin-bottom:8px}}
  .rtcard b{{font-size:13px}}
  .rtcard .dim{{font-size:11.5px;margin-left:6px}}
  .rtsum{{font-family:var(--mono);font-size:12px;color:var(--amber);margin-top:4px}}
  .runtime-run{{background:var(--bg);border:1px solid var(--amber);color:var(--amber);
    font-family:var(--sans);font-size:11.5px;padding:4px 12px;cursor:pointer;margin-top:6px}}
  .runtime-run:disabled{{opacity:.5;cursor:default}}
  .rvin{{background:var(--bg);border:1px solid var(--line);color:var(--text);
    font-family:var(--mono);font-size:12px;padding:6px 8px;margin:0 6px 6px 0;width:260px}}
  #rvload,#rvrun{{background:var(--amber);border:none;color:#0c0c0e;font-weight:700;
    font-family:var(--sans);font-size:12px;padding:6px 14px;cursor:pointer;margin-right:8px}}
  #rvrun:disabled,.rvbusy{{opacity:.5;cursor:default}}
  .rvitem{{padding:8px 0;border-top:1px solid var(--line-soft)}}
  .rvitem .rcat{{font-family:var(--mono);font-size:10px;letter-spacing:.08em;
    color:var(--dim);margin:0 6px}}
  .rvitem .msg{{color:var(--muted);font-size:12.5px;margin-top:2px}}
  .rvraw{{font-family:var(--mono);font-size:11px;color:var(--muted);
    white-space:pre-wrap;border:1px solid var(--line);padding:8px;overflow-x:auto}}
  .rvbar{{height:6px;background:var(--line);margin:8px 0 4px}}
  .rvbarfill{{height:6px;background:var(--amber);transition:width .6s}}
  .rvfiles{{font-size:10.5px;color:var(--dim);word-break:break-all}}
  h2{{font-size:13px;font-weight:600;color:var(--muted);letter-spacing:.04em;margin:34px 0 10px}}
  table{{width:100%;border-collapse:collapse;font-size:13.5px}}
  th{{font-family:var(--mono);font-size:10px;letter-spacing:.12em;color:var(--dim);text-align:left;font-weight:400;padding:0 10px 8px 0}}
  td{{padding:7px 10px 7px 0;border-top:1px solid var(--line-soft);vertical-align:top}}
  td.mono,.mono{{font-family:var(--mono);font-size:12.5px}}
  td.msg{{font-size:13px}}
  .num{{text-align:right;font-family:var(--mono)}} th.num{{text-align:right}}
  .chip{{display:inline-block;font-family:var(--mono);font-size:10px;letter-spacing:.08em;padding:2px 7px;border:1px solid}}
  .chip.critical{{color:var(--crit);border-color:#4a2424}}
  .chip.high{{color:var(--high);border-color:#4a3320}}
  .chip.medium{{color:var(--amber);border-color:#4a3d1a}}
  .chip.low{{color:var(--low);border-color:#33333a}}
  .chip.info{{color:#6e7681;border-color:#26303a}}
  .chip.t-ok{{color:var(--ok);border-color:#2c4a36}}
  .chip.t-error,.chip.t-timeout{{color:var(--crit);border-color:#4a2424}}
  .chip.t-no-findings,.chip.t-not-installed{{color:#6e7681;border-color:#26303a}}
  .chip.t-not-applicable,.chip.t-skipped{{color:var(--dim);border-color:#232328}}
  .f{{color:var(--crit)}} .g{{color:var(--ok)}}
  .cols{{display:grid;grid-template-columns:minmax(0,1.5fr) minmax(0,1fr);gap:36px}}
  .start .head{{display:flex;gap:8px;align-items:baseline}}
  .start .loc{{font-family:var(--mono);font-size:11px;color:var(--dim)}}
  .start .msg{{font-size:13px;color:var(--text);margin-top:2px}}
  .start>div{{padding:9px 0;border-top:1px solid var(--line-soft)}}
  .start>div:first-of-type{{border-top:none}}
  .filters{{display:flex;gap:8px;margin:10px 0 12px;flex-wrap:wrap}}
  .back{{color:var(--amber);text-decoration:none;font-family:var(--mono);font-size:12px;margin-right:10px}}
  .histbanner{{background:#3a2b12;border:1px solid var(--amber);color:var(--amber);padding:10px 14px;margin:10px 0;font-family:var(--mono);font-size:12.5px}}
  .histbanner a{{color:var(--amber)}}
  td .hlink{{color:inherit;text-decoration:none}} td .hlink:hover{{color:var(--amber)}}
  .frow{{cursor:pointer}}
  .frow:hover td{{background:#17130a}}
  .fdetail td{{background:#101013;font-size:12.5px}}
  .fdetail a{{color:var(--amber)}}
  .fchip{{font-family:var(--mono);font-size:11px;padding:3px 10px;border:1px solid var(--line);color:var(--muted);cursor:pointer;background:none}}
  .fchip.on{{color:var(--amber);border-color:#8a6d1f;background:#17130a}}
  .dim{{color:var(--dim)}}
  footer{{margin-top:44px;padding-top:14px;border-top:1px solid var(--line);font-family:var(--mono);font-size:11px;color:var(--dim);line-height:1.8}}
  @media (max-width:900px){{.hero,.cols{{grid-template-columns:1fr}}.hero-right{{border-left:none;padding-left:0}}}}
</style>
</head>
<body>
<div class="wrap">
<header>
  {back_html}
  <span class="wordmark">polycheck</span>
  <span class="ver">v{_esc(snap.get("polycheck_version", "?"))} · {_esc(snap["profile"])} profile</span>
  <span class="proj">project <b>{_esc(project or snap.get("repo") or "scan")}</b></span>
  <nav class="lanes">
    <a class="lane{' active' if not nested else ''}" href="{lane_prefix}dashboard.html">Findings</a>
    <a class="lane" href="{lane_prefix}review.html">LLM Review</a>
    <a class="lane" href="{lane_prefix}runtime.html" title="runtime lane — audits the built app (Lighthouse, axe-core); runs land here, never in the findings history">Runtime</a>
  </nav>
</header>
<div class="state">{stepper}</div>
<div class="hero">
  <div class="hero-left">
    {hist_banner}
    <div class="total">{total:,} <small>findings</small></div>
    <p class="stateline">Scan #{len(index)} · Last scan <b>{_esc(snap["ts_display"])}</b> · {_esc(snap["profile"])} profile · {len(tools)} tools</p>
{_SYSCARD_HTML}
<script>
{_SYSTEM_JS}
</script>
<div class="next">
      <div class="label">{_esc(label)}</div>
      <p>{_esc(action)}</p>
    </div>
    <div id="scanlive" class="hidden">
      <div class="sltitle">SCAN IN PROGRESS · <span id="slpct">0%</span> · <span id="slelapsed">0s</span></div>
      <div class="pbar"><div class="pfill" id="slfill"></div></div>
      <div id="sllist"></div>
      <button type="button" id="slstop">Stop scan</button>
    </div>
  </div>
  <div class="hero-right">
    <div><b>Severity</b> {sev_counts}</div>
    <div><b>Tools</b> {ok_n} ok · {err_n} error · {na_n} not applicable</div>
    <div><b>Data</b> polycheck-report.json · scan-index.json · history/</div>
    <div><b>For LLMs</b> window.__PC_DATA__ (embedded) or the JSON report</div>
    <div style="display:flex;gap:14px;align-items:center;margin-top:10px">
      {ring}
      <div><b>Codebase rating</b><br>{_esc(grade or "")} — weighted {_esc(score_info.get("weighted", 0))} findings<br>density {_esc(score_info.get("density"))}/kLOC · <span style="color:var(--dim)">formula in DOCS</span></div>
    </div>
    {rescan_html}
  </div>
</div>
<div class="kpis">
  <div class="kpi crit"><div class="n">{counts["CRITICAL"]:,}</div><div class="l">CRITICAL</div></div>
  <div class="kpi high"><div class="n">{counts["HIGH"]:,}</div><div class="l">HIGH</div></div>
  <div class="kpi med"><div class="n">{counts["MEDIUM"]:,}</div><div class="l">MEDIUM</div></div>
  <div class="kpi low"><div class="n">{counts["LOW"]:,}</div><div class="l">LOW</div></div>
  <div class="kpi"><div class="n">{counts["INFO"]:,}</div><div class="l">INFO</div></div>
</div>
<div class="cols">
  <div>
    <h2>Tools</h2>
    <table>
      <tr><th>tool</th><th>status</th><th class="num">findings</th><th class="num">time</th></tr>
      {tool_rows}
    </table>
  </div>
  <div>
    <h2>Start here</h2>
    <div class="start">
      {"".join(
        f'<div><div class="head"><span class="chip {f["severity"].lower()}">{SEV_SHORT[f["severity"]]}</span>'
        f'<span class="loc">{_esc(f["tool"])} · {_esc(f["rule"])}</span></div>'
        f'<div class="msg">{_esc(f["file"] or "")}{(":" + str(f["line"])) if f["line"] else ""} — {_esc(f["message"][:140])}</div></div>'
        for f in _findings_rows(snap)[:6]
      ) or '<div class="dim">no findings — nothing to start with</div>'}
    </div>
  </div>
</div>
    <h2>Scan history (latest {len(hist_rows)})</h2>
    <table>
      <tr><th>when</th><th>profile</th><th class="num">score</th><th class="num">total</th><th class="num">crit</th><th class="num">high</th><th class="num">delta</th></tr>
      {hist_html or '<tr><td colspan="7" class="dim">first scan — history starts here</td></tr>'}
    </table>
<h2>Findings ({len(rows):,} of {total:,} embedded)</h2>
<div class="copybar">
  <button type="button" id="cptprompt">Copy triage prompt</button>
  <button type="button" id="cptfindings">Copy findings as markdown</button>
  <button type="button" id="cptpath">Copy report path</button>
</div>
<div id="promptbox" class="hidden"><textarea readonly>{_esc(triage_prompt)}</textarea></div>
<div class="filters">{filter_chips}</div>
<table id="ftable">
  <tr><th>sev</th><th>tool · rule</th><th>location</th><th>message</th></tr>
  {finding_rows}
</table>
<footer>
  generated from scan history · static page, no server · open findings = not baselined ·
  for LLMs and scripts: window.__PC_DATA__ or polycheck-report.json
</footer>
</div>
<script>window.__PC_DATA__ = {_js(data)};</script>
<script>
var PC = window.__PC_DATA__;
document.querySelectorAll('.fchip').forEach(function(b){{
  b.addEventListener('click', function(){{
    document.querySelectorAll('.fchip').forEach(function(x){{x.classList.remove('on')}});
    b.classList.add('on');
    var sev = b.dataset.sev;
    document.querySelectorAll('#ftable tr[data-sev]').forEach(function(tr){{
      tr.style.display = (sev === 'ALL' || tr.dataset.sev === sev) ? '' : 'none';
    }});
  }});
}});
document.querySelector('.fchip').classList.add('on');
var TRIAGE_PROMPT = {_js(triage_prompt)};
var REPORT_PATH = {_js(report_abs)};
document.getElementById('cptprompt').addEventListener('click', function(){{
  navigator.clipboard.writeText(TRIAGE_PROMPT).then(function(){{
    document.getElementById('cptprompt').textContent = 'Copied ✓';
  }}).catch(function(){{ document.getElementById('promptbox').classList.remove('hidden'); }});
}});
document.getElementById('cptpath').addEventListener('click', function(){{
  navigator.clipboard.writeText(REPORT_PATH).then(function(){{
    document.getElementById('cptpath').textContent = 'Copied ✓';
  }}).catch(function(){{ document.getElementById('promptbox').classList.remove('hidden'); }});
}});
function findingsMd() {{
  var rows = [];
  document.querySelectorAll('#ftable tr[data-sev]').forEach(function(tr) {{
    var tds = tr.querySelectorAll('td');
    if (tds.length >= 4) rows.push('- [' + tr.dataset.sev + '] ' +
      tds[1].textContent.trim() + ' · ' + tds[2].textContent.trim() +
      ' — ' + tds[3].textContent.trim());
  }});
  return ['# polycheck findings — ' + PC.project + ' · ' +
    (PC.ts_display || PC.ts) + ' · ' + PC.profile + ' profile',
    PC.total + ' findings (' + PC.findings_embedded + ' embedded)', '']
    .concat(rows).join('\\n');
}}
document.getElementById('cptfindings').addEventListener('click', function(){{
  var btn = document.getElementById('cptfindings');
  navigator.clipboard.writeText(findingsMd()).then(function(){{
    btn.textContent = 'Copied ✓';
  }}).catch(function(){{ document.getElementById('promptbox').classList.remove('hidden');
    document.querySelector('#promptbox textarea').value = findingsMd(); }});
}});
var rescanbtn = document.getElementById('rescanbtn');
var activeJobId = null;
var rvload = document.getElementById('rvload');
if (rvload) rvload.addEventListener('click', function(){{
  rvload.disabled = true;
  fetch('/api/review/models', {{method:'POST', headers:{{'Content-Type':'application/json'}},
    body: JSON.stringify({{base_url: document.getElementById('rvbase').value.trim(),
                           api_key: document.getElementById('rvkey').value}})}})
  .then(function(r){{ return r.json(); }}).then(function(d){{
    rvload.disabled = false;
    var list = document.getElementById('rvmodels');
    list.innerHTML = '';
    if (!d.ok) {{ document.getElementById('rvstatus').textContent = 'Models: ' + (d.error || 'failed'); return; }}
    (d.models || []).forEach(function(m){{
      var opt = document.createElement('option');
      opt.value = m;
      list.appendChild(opt);
    }});
    document.getElementById('rvstatus').textContent = (d.models || []).length + ' models loaded';
  }}).catch(function(){{ rvload.disabled = false;
    document.getElementById('rvstatus').textContent = 'GUI server not running'; }});
}});
var rvrun = document.getElementById('rvrun');
if (rvrun) rvrun.addEventListener('click', function(){{
  var st = document.getElementById('rvstatus');
  rvrun.disabled = true;
  st.textContent = 'Reviewing — judgment takes a minute…';
  fetch('/api/review', {{method:'POST', headers:{{'Content-Type':'application/json'}},
    body: JSON.stringify({{project: PC.project,
      base_url: document.getElementById('rvbase').value.trim(),
      model: document.getElementById('rvmodel').value.trim(),
      api_key: document.getElementById('rvkey').value,
      mode: document.getElementById('rvdive') && document.getElementById('rvdive').checked ? 'dive' : 'bundle'}})}})
  .then(function(r){{ return r.json(); }}).then(function(d){{
    if (!d.ok) {{ st.textContent = 'Error: ' + (d.error || 'failed'); rvrun.disabled = false; return; }}
    var live = document.getElementById('rvlive');
    var poll = setInterval(function(){{
      fetch('/api/jobs').then(function(r){{ return r.json(); }}).then(function(jd){{
        var job = (jd.jobs || []).filter(function(x){{ return x.id === d.job.id; }})[0];
        if (d.job.profile === 'review' && live) {{
          fetch('/api/review/progress?project=' + encodeURIComponent(PC.project))
            .then(function(r){{ return r.json(); }}).then(function(pd){{
            if (!pd.ok || !pd.active) return;
            live.hidden = false;
            var pct = Math.min(100, Math.round(100 * (pd.files_read || 0) / Math.max(pd.files_estimate || 30, 1)));
            var el = pd.started ? Math.max(0, Math.floor(Date.now() / 1000 - pd.started)) : 0;
            var eltxt = Math.floor(el / 60) + ":" + ("0" + (el % 60)).slice(-2);
            live.innerHTML = '<b>Live</b> <div class=dim>' + (pd.phase || '') + ' · ' + (pd.current || '') + ' · ' + eltxt + ' elapsed</div>'
              + '<div class=rvbar><div class=rvbarfill style="width:' + pct + '%"></div></div>'
              + '<div class=dim>' + (pd.files_read || 0) + ' files read · ' + (pd.chars_read || 0).toLocaleString() + ' chars · ' + pct + '% est. coverage</div>'
              + '<div class="mono rvfiles">' + ((pd.files_read_list || []).slice(-6).join(' · ')) + '</div>';
          }});
        }}
        if (job && job.status === 'running') return;
        clearInterval(poll);
        location.reload();
      }});
    }}, 2000);
  }}).catch(function(){{ rvrun.disabled = false;
    st.textContent = 'GUI server not running — polycheck dashboard --serve'; }});
}});
if (rescanbtn) rescanbtn.addEventListener('click', function(){{
  var st = document.getElementById('rescanstatus');
  st.textContent = 'Starting rescan…';
  rescanbtn.disabled = true;
  fetch('/api/new-scan', {{method:'POST', headers:{{'Content-Type':'application/json'}},
    body: JSON.stringify({{repo_path: PC.repo_path, profile: PC.profile, name: PC.project}})}})
  .then(function(r){{ return r.json(); }}).then(function(d){{
    if (!d.ok) {{ st.textContent = 'Error: ' + (d.error || 'failed'); rescanbtn.disabled = false; return; }}
    activeJobId = d.job.id;
    document.getElementById('scanlive').classList.remove('hidden');
    st.textContent = '';
    pollScan(activeJobId);
  }}).catch(function(){{ st.textContent = 'GUI server not running — polycheck dashboard --serve'; rescanbtn.disabled = false; }});
}});
(function(){{  // resume any running job on page load — the user must always
  // see WHY nothing is clickable
  if (PC.historical) return;  // archive pages never show live state
  fetch('/api/jobs').then(function(r){{ return r.json(); }}).then(function(d){{
    var mine = null;
    d.jobs.forEach(function(x){{ if (x.status === 'running' && x.project === PC.project) mine = x; }});
    if (!mine) return;
    activeJobId = mine.id;
    var btn = document.getElementById('rescanbtn');
    btn.disabled = true;
    if (mine.profile === 'review') {{
      btn.textContent = 'A review is currently running';
      document.getElementById('rescanstatus').textContent =
        'See the LLM Review view for live progress.';
      return;  // no scan progress UI for a review job
    }}
    btn.textContent = 'A scan is currently running';
    document.getElementById('scanlive').classList.remove('hidden');
    document.getElementById('rescanstatus').textContent = '';
    pollScan(activeJobId);
  }}).catch(function(){{}});
}})();
document.getElementById('slstop').addEventListener('click', function(){{
  if (!activeJobId) return;
  fetch('/api/stop', {{method:'POST', headers:{{'Content-Type':'application/json'}},
    body: JSON.stringify({{job_id: activeJobId}})}});
}});
function pollScan(jobId){{
  fetch('/api/jobs').then(function(r){{ return r.json(); }}).then(function(d){{
    var j = null;
    d.jobs.forEach(function(x){{ if (x.id === jobId) j = x; }});
    if (!j) return;
    if (j.status === 'running') {{
      fetch('/api/jobs/' + jobId + '/progress').then(function(r){{ return r.json(); }}).then(function(p){{
        var pct = p.planned.length ? Math.round(p.done.length / p.planned.length * 100) : 0;
        document.getElementById('slpct').textContent = pct + '%';
        document.getElementById('slfill').style.width = pct + '%';
        document.getElementById('slelapsed').textContent = (p.elapsed_sec || 0) + 's';
        var rows = '';
        var currentShown = false;
        p.planned.forEach(function(name){{
          var done = null;
          p.done.forEach(function(x){{ if (x.tool === name) done = x; }});
          if (done) {{
            var cls = done.status === 'error' ? 'err' : 'ok';
            rows += '<div class="slrow ' + cls + '">✓ ' + name + ' — ' + done.findings + ' findings (' + done.duration_sec + 's)</div>';
          }} else if (!currentShown) {{
            currentShown = true;
            rows += '<div class="slrow run">▶ ' + name + ' — running (' + (p.elapsed_sec || 0) + 's total)</div>';
          }} else {{
            rows += '<div class="slrow pend">○ ' + name + ' — pending</div>';
          }}
        }});
        p.done.forEach(function(done){{
          if (p.planned.indexOf(done.tool) === -1) {{
            var cls = done.status === 'error' ? 'err' : 'ok';
            rows += '<div class="slrow ' + cls + '">✓ ' + done.tool + ' — ' + done.findings + ' findings</div>';
          }}
        }});
        document.getElementById('sllist').innerHTML = rows;
      }}).catch(function(){{}});
      setTimeout(function(){{ pollScan(jobId); }}, 2000);
    }} else {{
      setTimeout(function(){{ location.reload(); }}, 1000);
    }}
  }}).catch(function(){{}});
}}
document.querySelectorAll('.frow').forEach(function(row){{
  row.addEventListener('click', function(){{
    var det = document.getElementById('fd' + row.dataset.idx);
    if (det) det.hidden = !det.hidden;
  }});
}});
</script>
</body>
</html>
"""
    return doc


def refresh_parent_index(report_dir: Path) -> Path | None:
    """Regenerate the multi-project index one level up, when the parent
    directory is a projects root (siblings with their own scan history).
    Safe no-op otherwise (e.g. the parent is the scanned repo itself)."""
    return generate_projects_index(Path(report_dir).parent)


def _is_projects_index(directory: Path) -> bool:
    """True when directory/index.html is a real polycheck projects index —
    a semantic check, so stray index.html files (pytest tmp pollution,
    other tools) never produce a dead back link."""
    idx = directory / "index.html"
    if not idx.exists():
        return False
    try:
        return "polycheck — projects" in idx.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False


def _project_entry(sub: Path) -> dict | None:
    """One project card's data — ingest a pre-0.3.37 report dir when
    needed, keep the card's dashboard current, read the latest entry."""
    index = load_index(sub)
    if not index and (sub / "polycheck-report.json").exists():
        try:
            ingest_report_json(sub, repo=sub.name)
            index = load_index(sub)
        except Exception:  # noqa: BLE001 — a broken report must not kill the index
            pass
    if not index:
        return None
    try:
        generate_dashboard(sub, project=sub.name)  # keep each card's dashboard current
    except Exception:  # noqa: BLE001 — a broken snapshot must not kill the index
        pass
    latest = index[-1]
    return {
        "name": sub.name,
        "last": latest.get("ts_display", ""),
        "total": latest.get("total", 0),
        "crit": latest.get("by_severity", {}).get("CRITICAL", 0),
        "high": latest.get("by_severity", {}).get("HIGH", 0),
        "dashboard": f"{sub.name}/dashboard.html",
    }


def _project_cards(projects: list[dict]) -> str:
    """The index page's project cards."""
    return "\n".join(
        f'<div class="cardwrap">'
        f'<a class="card" href="{_esc(p["dashboard"])}">'
        f'<div class="pname">{_esc(p["name"])}</div>'
        f'<div class="pmeta">last scan {_esc(p["last"])}</div>'
        f'<div class="pnum"><span class="crit">{p["crit"]}</span> crit · <span class="high">{p["high"]}</span> high · {p["total"]:,} total</div>'
        f'<div class="pnext">open dashboard →</div></a>'
        f'<button type="button" class="pdel" data-name="{_esc(p["name"])}" '
        f'title="Remove this project from the dashboard">×</button></div>'
        for p in projects
    )


def generate_projects_index(root: Path) -> Path | None:
    """Write index.html listing every subdirectory that has scan history."""
    root = Path(root)
    projects = [
        entry
        for sub in sorted(p for p in root.iterdir() if p.is_dir())
        if (entry := _project_entry(sub)) is not None
    ]
    if not projects:
        return None
    cards = _project_cards(projects)
    doc = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<link rel="icon" href="data:,">
<title>polycheck — projects</title>
<style>
  :root{{
    --bg:#0c0c0e; --line:#232328; --text:#e8e6e1; --muted:#8f8d86;
    --amber:#f0b429; --crit:#ff5d5d; --high:#ff9440;
    --mono:ui-monospace,'SFMono-Regular',Menlo,Consolas,monospace;
    --sans:-apple-system,'Segoe UI',Roboto,'Helvetica Neue',sans-serif;
  }}
  *{{box-sizing:border-box;margin:0;padding:0}}
  body{{background:var(--bg);color:var(--text);font-family:var(--sans);font-size:15px;line-height:1.5;padding:34px 30px 60px}}
  .wrap{{max-width:1080px;margin:0 auto}}
  .wordmark{{font-weight:800;font-size:20px}}
  .wordmark::after{{content:"";display:inline-block;width:9px;height:9px;background:var(--amber);margin-left:3px}}
  .sub{{color:var(--muted);font-family:var(--mono);font-size:12px;margin:6px 0 26px}}
  .grid{{display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:16px}}
  .card{{display:block;border:1px solid var(--line);padding:18px 20px;text-decoration:none;color:var(--text);background:#131316}}
  .card:hover{{border-color:var(--amber)}}
  .cardwrap{{position:relative}}
  .pdel{{position:absolute;top:6px;right:6px;width:22px;height:22px;line-height:20px;
    padding:0;background:none;border:1px solid transparent;color:#6b2226;
    font-size:15px;font-weight:700;cursor:pointer;border-radius:6px}}
  .pdel:hover{{color:#ff5d5d;border-color:#6b2226;background:#1c0d0f}}
  .pname{{font-weight:700;font-size:16px}}
  .pmeta{{font-family:var(--mono);font-size:11px;color:var(--muted);margin:4px 0 10px}}
  .pnum{{font-family:var(--mono);font-size:13px}}
  .pnum .crit{{color:var(--crit)}} .pnum .high{{color:var(--high)}}
  .pnext{{font-family:var(--mono);font-size:11px;color:var(--amber);margin-top:12px}}
  .newscan{{border:1px dashed #4a4122;padding:14px 18px;margin-bottom:26px}}
  .nstitle{{color:var(--amber);font-size:11px;letter-spacing:.14em;margin-bottom:8px}}
  .nscmd{{font-family:var(--mono);font-size:12px;color:var(--text);padding:2px 0}}
  .nsnote{{font-family:var(--mono);font-size:10px;color:var(--dim);margin-top:8px}}
  #nsprogress{{margin-top:12px}}
  #nsprogress.hidden{{display:none}}
  .prow{{font-family:var(--mono);font-size:12px;padding:4px 0;border-bottom:1px solid var(--line-soft)}}
  .prow.ok{{color:var(--ok)}}
  .prow.err{{color:var(--crit)}}
  .prow.pend{{color:var(--dim)}}
  .prow.run{{color:var(--amber)}}
  .spin{{display:inline-block;width:9px;height:9px;border:2px solid var(--amber);
    border-top-color:transparent;border-radius:50%;margin-right:6px;vertical-align:-1px;
    animation:pcspin 0.9s linear infinite}}
  @keyframes pcspin{{to{{transform:rotate(360deg)}}}}
  .dots::after{{content:"";animation:pcdots 1.2s steps(4,end) infinite}}
  @keyframes pcdots{{0%{{content:""}}25%{{content:"."}}50%{{content:".."}}75%{{content:"..."}}}}
  .nsrefresh{{background:none;border:1px solid var(--line);color:var(--muted);
    font-family:var(--mono);font-size:10px;padding:2px 8px;cursor:pointer;margin-left:8px}}
  .nsrefresh:hover{{color:var(--amber);border-color:var(--amber)}}
  #nsform{{display:flex;gap:10px;flex-wrap:wrap;align-items:center;margin-top:6px}}
  #nsform input[type=text],#nsform select{{
    background:#0c0c0e;border:1px solid var(--line);color:var(--text);
    font-family:var(--mono);font-size:12px;padding:7px 10px;min-width:280px}}
  #nsform select{{min-width:0}}
  #nsform button{{background:var(--amber);border:none;color:#0c0c0e;font-weight:700;
    font-family:var(--sans);font-size:13px;padding:8px 16px;cursor:pointer}}
  #nsform button:hover{{filter:brightness(1.1)}}
  #nsbrowse{{background:#131316;border:1px solid var(--line);color:var(--text);
    font-family:var(--mono);font-size:12px;padding:7px 12px;cursor:pointer}}
  #nsbrowse:hover{{border-color:var(--amber)}}
  #nsmodal{{position:fixed;inset:0;background:rgba(0,0,0,.7);display:flex;
    align-items:center;justify-content:center;z-index:50}}
  #nsmodal.hidden{{display:none}}
  .nsmpanel{{background:#131316;border:1px solid var(--line);width:min(560px,90vw);
    max-height:70vh;display:flex;flex-direction:column;padding:16px}}
  .nsmhead{{display:flex;gap:10px;align-items:center;margin-bottom:10px}}
  .nsmhead button{{background:#0c0c0e;border:1px solid var(--line);color:var(--amber);
    font-family:var(--mono);font-size:11px;padding:4px 10px;cursor:pointer}}
  #nsmpath{{font-family:var(--mono);font-size:11px;color:var(--muted);
    overflow:hidden;text-overflow:ellipsis;white-space:nowrap}}
  #nsmfilter{{width:100%;background:#0c0c0e;border:1px solid var(--line);
    color:var(--text);font-family:var(--mono);font-size:12px;padding:7px 10px;margin-bottom:8px}}
  #nsmlist{{overflow-y:auto;flex:1;border:1px solid var(--line-soft);min-height:200px}}
  .nsmdir{{font-family:var(--mono);font-size:12.5px;padding:8px 12px;cursor:pointer;
    color:var(--text);border-bottom:1px solid var(--line-soft)}}
  .nsmdir::before{{content:"▸ ";color:var(--amber)}}
  .nsmdir:hover{{background:#17130a;color:var(--amber)}}
  .nsmempty{{padding:14px;color:var(--dim);font-family:var(--mono);font-size:12px}}
  .nsmactions{{display:flex;gap:10px;margin-top:12px;justify-content:flex-end}}
  .nsmactions button{{background:var(--amber);border:none;color:#0c0c0e;font-weight:700;
    font-family:var(--sans);font-size:12px;padding:7px 14px;cursor:pointer}}
  #nsmcancel{{background:none;border:1px solid var(--line);color:var(--muted)}}
</style>
</head>
<body>
<div class="wrap">
<div class="wordmark">polycheck</div>
<div class="sub">projects with scan history — open a project dashboard</div>
<div class="newscan">
  <div class="nstitle">New scan</div>
  <form id="nsform">
    <input id="nsrepo" type="text" placeholder="pick a folder with the Browse button, or paste a path" autocomplete="off">
    <button type="button" id="nsbrowse">Browse…</button>
    <select id="nsprofile">
      <option value="deep" selected>deep — first pass, everything incl. link checks</option>
      <option value="default">default — whole repo, MEDIUM gate</option>
      <option value="pr">pr — fast changed-file gate</option>
    </select>
    <input id="nsname" type="text" placeholder="project name (optional — defaults to the folder name)" autocomplete="off">
    <button type="submit">Start scan</button>
  </form>
  <div id="nsstatus" class="nsnote">Add a project and hit Start scan. The card appears here when the scan lands.</div>
  <div id="nsprogress" class="hidden">
    <div class="nstitle">Scan progress<button type="button" id="nsrefresh" class="nsrefresh">Refresh now</button></div>
    <div id="nsprolist"></div>
  </div>
  <div id="nsmodal" class="hidden">
    <div class="nsmpanel">
      <div class="nsmhead">
        <button type="button" id="nsmup">↑ up</button>
        <span id="nsmpath" class="mono"></span>
      </div>
      <input id="nsmfilter" type="text" placeholder="filter folders…" autocomplete="off">
      <div id="nsmlist"></div>
      <div class="nsmactions">
        <button type="button" id="nsmselect">Scan this folder</button>
        <button type="button" id="nsmcancel">Cancel</button>
      </div>
    </div>
  </div>
</div>
<div class="grid">
{cards}
</div>
</div>
<script>
(function(){{
  var form = document.getElementById('nsform');
  var status = document.getElementById('nsstatus');
  var modal = document.getElementById('nsmodal');
  var browsePath = null;
  var filterInput = document.getElementById('nsmfilter');
  filterInput.addEventListener('input', function(){{
    var q = filterInput.value.toLowerCase();
    document.querySelectorAll('#nsmlist .nsmdir').forEach(function(row){{
      row.style.display = row.textContent.toLowerCase().indexOf(q) === -1 ? 'none' : '';
    }});
  }});
  document.getElementById('nsbrowse').addEventListener('click', function(){{
    fetch('/api/browse').then(function(r){{ return r.json(); }}).then(function(d){{
      browsePath = d.path; renderBrowse(d); modal.classList.remove('hidden');
    }}).catch(function(){{
      status.textContent = 'The GUI server is not running — start it with: polycheck dashboard --serve';
    }});
  }});
  function renderBrowse(d){{
    document.getElementById('nsmpath').textContent = d.path;
    document.getElementById('nsmfilter').value = '';
    var list = document.getElementById('nsmlist');
    list.innerHTML = '';
    if (!d.dirs.length) {{
      list.innerHTML = '<div class="nsmempty">no subfolders here</div>';
    }}
    d.dirs.forEach(function(name){{
      var row = document.createElement('div');
      row.className = 'nsmdir';
      row.textContent = name;
      row.addEventListener('click', function(){{
        fetch('/api/browse?path=' + encodeURIComponent(d.path + d.sep + name))
          .then(function(r){{ return r.json(); }})
          .then(function(nd){{ if (nd.error) {{ status.textContent = nd.error; }} else {{ browsePath = nd.path; renderBrowse(nd); }} }});
      }});
      list.appendChild(row);
    }});
  }}
  document.getElementById('nsmup').addEventListener('click', function(){{
    fetch('/api/browse?path=' + encodeURIComponent(browsePath))
      .then(function(r){{ return r.json(); }})
      .then(function(d){{ if (d.parent) {{ fetch('/api/browse?path=' + encodeURIComponent(d.parent))
        .then(function(r){{ return r.json(); }}).then(function(nd){{ browsePath = nd.path; renderBrowse(nd); }}); }} }});
  }});
  document.getElementById('nsmselect').addEventListener('click', function(){{
    document.getElementById('nsrepo').value = browsePath;
    modal.classList.add('hidden');
  }});
  document.getElementById('nsmcancel').addEventListener('click', function(){{
    modal.classList.add('hidden');
  }});
  form.addEventListener('submit', function(ev){{
    ev.preventDefault();
    var payload = {{repo_path: document.getElementById('nsrepo').value,
                   profile: document.getElementById('nsprofile').value}};
    var name = document.getElementById('nsname').value.trim();
    if (name) payload.name = name;
    status.textContent = 'Starting scan…';
    fetch('/api/new-scan', {{method:'POST', headers:{{'Content-Type':'application/json'}},
                           body: JSON.stringify(payload)}})
      .then(function(r){{ return r.json().then(function(j){{ return {{ok:r.ok, j:j}}; }}); }})
      .then(function(r){{
        if (!r.ok) {{ status.textContent = 'Error: ' + (r.j.error || 'request failed'); return; }}
        poll();
      }})
      .catch(function(){{
        status.textContent = 'The GUI server is not running — start it with: polycheck dashboard --serve';
      }});
  }});
  function poll(){{
    setTimeout(poll, 2500);   // always keep polling — a failed fetch never kills the loop
    fetch('/api/jobs').then(function(r){{ return r.json(); }}).then(function(d){{
      var j = d.jobs[d.jobs.length - 1];
      if (!j) return;
      if (j.status === 'running') {{
        status.textContent = 'Scanning ' + j.project + '… (' + j.profile + ')';
        fetch('/api/jobs/' + j.id + '/progress').then(function(r){{ return r.json(); }}).then(function(p){{
          renderProgress(p);
        }}).catch(function(){{}});
      }} else {{
        status.textContent = 'Scan ' + j.status + ' — reloading…';
        setTimeout(function(){{ location.reload(); }}, 1200);
      }}
    }}).catch(function(){{}});
  }}
  function renderProgress(p){{
    var box = document.getElementById('nsprogress');
    box.classList.remove('hidden');
    var doneNames = {{}};
    p.done.forEach(function(x){{ doneNames[x.tool] = x; }});
    var running = null;
    p.planned.forEach(function(name){{
      if (!running && !doneNames[name]) running = name;
    }});
    var rows = '';
    p.planned.forEach(function(name){{
      var done = doneNames[name];
      if (done) {{
        var cls = done.status === 'error' ? 'err' : 'ok';
        rows += '<div class="prow ' + cls + '">✓ ' + name + ' — ' + done.findings + ' findings (' + done.duration_sec + 's)</div>';
      }} else if (name === running) {{
        rows += '<div class="prow run"><span class="spin"></span>' + name + ' — running<span class="dots"></span></div>';
      }} else {{
        rows += '<div class="prow pend">○ ' + name + ' — pending</div>';
      }}
    }});
    p.done.forEach(function(done){{
      if (p.planned.indexOf(done.tool) === -1) {{
        var cls = done.status === 'error' ? 'err' : 'ok';
        rows += '<div class="prow ' + cls + '">✓ ' + done.tool + ' — ' + done.findings + ' findings</div>';
      }}
    }});
    document.getElementById('nsprolist').innerHTML = rows;
  }}
  document.getElementById('nsrefresh').addEventListener('click', function(){{
    fetch('/api/jobs').then(function(r){{ return r.json(); }}).then(function(d){{
      var j = d.jobs[d.jobs.length - 1];
      if (!j) {{ status.textContent = 'No jobs yet — start a scan.'; return; }}
      if (j.status === 'running') {{
        fetch('/api/jobs/' + j.id + '/progress').then(function(r){{ return r.json(); }})
          .then(function(p){{ renderProgress(p); }}).catch(function(){{}});
      }} else {{
        location.reload();
      }}
    }}).catch(function(){{}});
  }});
  document.querySelectorAll('.pdel').forEach(function(b){{
    b.addEventListener('click', function(ev){{
      ev.preventDefault();
      var name = b.dataset.name;
      if (!confirm('Are you sure you want to delete this project?\\n\\n"' + name +
        '" — this removes its scan history (index, snapshots, generated pages) ' +
        'from the dashboard. Baselines and the review history stay.')) return;
      fetch('/api/project?name=' + encodeURIComponent(name), {{method:'DELETE'}})
        .then(function(r){{ return r.json(); }}).then(function(d){{
          if (d.ok) {{ location.reload(); }}
          else {{ status.textContent = 'Delete failed: ' + (d.error || '?'); }}
        }}).catch(function(){{
          status.textContent = 'The GUI server is not running — a static page cannot delete.';
        }});
    }});
  }});
}})();
</script>
</body>
</html>
"""
    out = root / "index.html"
    out.write_text(doc, encoding="utf-8")
    return out


def ingest_report_json(report_dir: Path, repo: str = "") -> dict:
    """Turn an existing polycheck-report.json into the first history
    snapshot — the migration path for report directories created before
    0.3.37 (e.g. field runs). Fingerprints are recomputed here: the JSON
    report serializes findings without them."""
    report_dir = Path(report_dir)
    report_file = report_dir / "polycheck-report.json"
    if not report_file.exists():
        raise FileNotFoundError(f"no polycheck-report.json under {report_dir}")
    report = json.loads(report_file.read_text(encoding="utf-8"))

    findings: list[dict] = []
    for f in report.get("findings", []):
        findings.append(
            {
                "tool": f.get("tool", ""),
                "rule": f.get("rule", ""),
                "severity": f.get("severity", "INFO"),
                "file": f.get("file"),
                "line": f.get("line"),
                "fingerprint": _finding_fingerprint(
                    f.get("tool", ""), f.get("rule", ""),
                    f.get("file"), f.get("line"), f.get("column") or 0,
                ),
                "message": f.get("message", ""),
            }
        )
    by_sev = Counter(f["severity"] for f in findings)
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    snap = {
        "ts": ts,
        "ts_display": datetime.now().strftime("%b %d, %Y · %H:%M"),
        "profile": (report.get("coverage") or {}).get("profile", "default"),
        "repo": repo or report.get("repo", ""),
        "total": len(findings),
        "by_severity": dict(by_sev),
        "tools": [
            {
                "name": t.get("name", ""),
                "status": t.get("status", ""),
                "findings": t.get("final_count", t.get("finding_count", 0)),
                "duration_sec": round(t.get("duration_sec", 0.0) or 0.0, 2),
            }
            for t in report.get("tools", [])
        ],
        "coverage": report.get("coverage"),
        "findings": findings,
    }
    history_dir = report_dir / "history"
    history_dir.mkdir(parents=True, exist_ok=True)
    (history_dir / f"{ts}.json").write_text(
        json.dumps(snap, ensure_ascii=False), encoding="utf-8"
    )
    entry = {
        "ts": ts,
        "ts_display": snap["ts_display"],
        "file": f"history/{ts}.json",
        "profile": snap["profile"],
        "repo": snap["repo"],
        "total": len(findings),
        "by_severity": dict(by_sev),
        "tools": snap["tools"],
        "new": len(findings),
        "fixed": 0,
        "prev_total": 0,
    }
    index = load_index(report_dir)
    index.append(entry)
    (report_dir / SCAN_INDEX_FILENAME).write_text(
        json.dumps(index, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    return entry
