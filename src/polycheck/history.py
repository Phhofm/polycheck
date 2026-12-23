"""Scan history: snapshots, the scan index, and the workflow state.

Every run appends a snapshot to ``<report-dir>/history/<ts>.json`` and
updates ``<report-dir>/scan-index.json``. Deltas are content-key based
(``tool|rule|file|message`` — location-tolerant, so a refactor's line
shifts don't show as new/fixed churn) and computed at snapshot time
against the previous entry, so the index is self-contained. The finding
fingerprint itself keeps the line and stays the dedupe identity.

The rendered pages live in :mod:`polycheck.dashboard` (findings
dashboard, runtime lane, projects index) and
:mod:`polycheck.review_page` (LLM review lane); the score formula in
:mod:`polycheck.scoring`.
"""
from __future__ import annotations

import json
import shutil
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

from .finding import fingerprint as _finding_fingerprint
from .runner import BASELINE_FILENAME, load_baseline
from .scoring import score_from_snapshot

SCAN_INDEX_FILENAME = "scan-index.json"
RUNTIME_INDEX_FILENAME = "runtime-index.json"
RUNTIME_INDEX_PATH = Path("runtime-index.json")
STATE_RESCAN_CLEAN = "rescan clean"

RUNTIME_TOOLS = ("lighthouse", "axe-core")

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
        "message": getattr(r, "message", "") or getattr(r, "error", "") or "",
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
            # the remediation plan reads the fix hints from the
            # snapshot (the dashboard builds it from here)
            "fixable": f.fixable,
            "fix_command": f.fix_command,
        }
        for f in findings
    ]


def _all_runtime_tools(tools) -> bool:
    """True when a non-empty plan or result list is all runtime analyzers."""
    return bool(tools) and all(t in RUNTIME_TOOLS for t in tools)


def _snapshot_lane(results: list, planned_tools: list[str] | None) -> str:
    """'runtime' when the plan — or, failing that, every tool that ran —
    is all runtime analyzers; a runtime attempt must never displace the
    static findings dashboard's latest state."""
    if _all_runtime_tools(planned_tools):
        return "runtime"
    if results and all(r.tool in RUNTIME_TOOLS for r in results):
        return "runtime"
    return "static"


def _snapshot_doc(
    ts: str,
    findings: list,
    results: list,
    coverage: dict | None,
    profile: str | None,
    repo: str,
    repo_path: str,
) -> tuple[dict[str, Any], Counter]:
    """The snapshot document written to <ts>.json, with its severity
    counts (the index entry deltas against them)."""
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
    return snap, by_sev


def _add_repo_score(snap: dict, report_dir: Path) -> None:
    """Lines-of-code + weighted score, only for snapshots that record
    where the repo lives — an unlocatable repo has no density to score."""
    repo_path = snap["repo_path"]
    if not repo_path:
        return
    snap["repo_loc"] = count_source_lines(repo_path)
    snap["score"] = score_from_snapshot(
        snap, snap["repo_loc"], exclude=load_baseline(report_dir))


def _append_index_entry(report_dir: Path, entry: dict, lane: str) -> None:
    """Append the entry to its lane's index file on disk."""
    index_file = (report_dir / RUNTIME_INDEX_FILENAME if lane == "runtime"
                  else report_dir / SCAN_INDEX_FILENAME)
    index = (load_runtime_index(report_dir) if lane == "runtime"
             else load_index(report_dir))
    index.append(entry)
    index_file.write_text(
        json.dumps(index, ensure_ascii=False, indent=1), encoding="utf-8"
    )


def snapshot_history(
    report_dir: Path,
    findings: list,
    results: list,
    coverage: dict | None,
    profile: str | None = None,
    repo: str = "",
    repo_path: str = "",
    elapsed_sec: float | None = None,
    planned_tools: list[str] | None = None,
) -> dict | None:
    """Append a snapshot + index entry; returns the index entry.

    ``elapsed_sec`` is the scan's total wall time, recorded in the
    entry so the dashboard can show how long each scan took.

    ``planned_tools`` is the tool set the run INTENDED to run (the
    CLI's --tool list) — an all-runtime plan records into the runtime
    lane even when its tools end up not-applicable, so a runtime
    attempt can never displace the findings dashboard's history.

    Returns ``None`` (and writes nothing) when the plan was empty —
    a zero-candidate scan has no data; an empty snapshot would read as
    a ghost clean scan (field bug: the findings dashboard showed a
    fake clean state after a runtime attempt whose tools were not
    applicable).

    Lane split: a run whose tools are ALL runtime analyzers
    (RUNTIME_TOOLS — a dashboard runtime "Run" button does exactly
    that) records into runtime-index.json + runtime-history/ so it can
    never displace the static findings dashboard's latest state."""
    if coverage is not None and not coverage.get("candidates") and not results \
            and not _all_runtime_tools(planned_tools):
        return None
    report_dir = Path(report_dir)
    results = list(results)
    lane = _snapshot_lane(results, planned_tools)
    if lane == "runtime":
        history_dir = report_dir / "runtime-history"
        index_file = report_dir / RUNTIME_INDEX_FILENAME
    else:
        history_dir = report_dir / "history"
        index_file = report_dir / SCAN_INDEX_FILENAME
    history_dir.mkdir(parents=True, exist_ok=True)
    ts = _snapshot_ts(history_dir)

    snap, by_sev = _snapshot_doc(ts, findings, results, coverage, profile,
                                 repo, repo_path)
    _add_repo_score(snap, report_dir)
    (history_dir / f"{ts}.json").write_text(
        json.dumps(snap, ensure_ascii=False), encoding="utf-8"
    )
    entry = _index_entry(
        report_dir, snap, by_sev, repo, repo_path,
        index_file=None if lane == "static" else index_file)
    entry["lane"] = lane
    if elapsed_sec is not None:
        entry["elapsed_sec"] = round(elapsed_sec, 1)
    if lane == "runtime":
        entry["file"] = f"runtime-history/{ts}.json"
    _append_index_entry(report_dir, entry, lane)
    return entry


def load_runtime_index(report_dir: Path) -> list[dict]:
    """The runtime lane's index (oldest first), tolerant of a missing
    or corrupt file — the runtime-history sibling of load_index."""
    try:
        data = _load_index_file(report_dir, RUNTIME_INDEX_PATH)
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
    return _load_index_file(report_dir, Path(SCAN_INDEX_FILENAME))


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


# --------------------------------------------------------------------------
# workflow state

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
    """'fixed' when the previous problems are GONE — net progress:
    nothing new recurred AND findings were actually resolved (identical
    consecutive scans are 'findings open', not a fake fixed state)."""
    if len(index) < 2:
        return None
    prev = _entry_findings(report_dir, index[-2])
    if not prev:
        return None
    new, fixed = delta_content_keys(snap.get("findings", []), prev)
    if new == 0 and fixed > 0:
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


def rescan_possible(report_dir: Path) -> bool:
    """A review can run when the project's scan history records the repo
    path (the GUI starts jobs against it)."""
    index = load_index(report_dir)
    return bool(index and (index[-1].get("repo_path") or "").strip())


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


def prune_history(report_dir: Path, keep: int) -> int:
    """Keep the newest ``keep`` snapshots per lane and delete the rest:
    the snapshot JSONs, their per-scan page directories, and the index
    entries. Both lanes prune by their own newest-first order — a
    runtime attempt must never eat a static snapshot's slot. ``keep``
    below 1 keeps everything (retention off). Returns the pruned
    snapshot count."""
    if keep < 1:
        return 0
    pruned = 0
    static = load_index(report_dir)
    if len(static) > keep:
        dropped = static[:-keep]
        for entry in dropped:
            snap_file = report_dir / entry.get("file", "")
            snap_file.unlink(missing_ok=True)
            shutil.rmtree(report_dir / "history" / entry["ts"],
                          ignore_errors=True)
            pruned += 1
        kept = static[-keep:]
        (report_dir / SCAN_INDEX_FILENAME).write_text(
            json.dumps(kept, indent=1), encoding="utf-8")
    runtime = load_runtime_index(report_dir)
    if len(runtime) > keep:
        dropped = runtime[:-keep]
        for entry in dropped:
            (report_dir / "runtime-history" / entry.get("file", "")
             .replace("runtime-history/", "")).unlink(missing_ok=True)
            pruned += 1
        kept = runtime[-keep:]
        (report_dir / RUNTIME_INDEX_FILENAME).write_text(
            json.dumps(kept, indent=1), encoding="utf-8")
    return pruned
