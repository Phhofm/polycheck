"""The static dashboard pages: findings dashboard, runtime lane, and
the multi-project index.

Every page is a static HTML file with the data embedded (the embedded
``window.__PC_DATA__`` blob is what scripts and LLMs read directly; the
visual page is for humans, the data is for machines). The shared System
card (``_SYSCARD_HTML`` / ``_SYSTEM_JS``) is one source used by all
three lanes — the findings dashboard, review.html, and runtime.html.

The score itself lives in :mod:`polycheck.scoring`; the scan history
and index it renders live in :mod:`polycheck.history`.
"""
from __future__ import annotations

import html as html_mod
import json
from pathlib import Path
from typing import Any

from .finding import AUDIT_TOOLS, npm_audit_group_key
from .history import (
    RUNTIME_TOOLS,
    STATE_RESCAN_CLEAN,
    compute_state,
    ingest_report_json,
    load_index,
    load_runtime_index,
    rescan_possible,
)
from .runner import BASELINE_FILENAME
from .scoring import SEV_ORDER, SEV_SHORT, score_for_page


def _esc(s: Any) -> str:
    return html_mod.escape(str(s), quote=True)


# The brand square as the tab icon — inline SVG, no extra request, so
# it also works on statically opened pages.
_FAVICON = (
    '<link rel="icon" '
    'href="data:image/svg+xml,%3Csvg xmlns=\'http://www.w3.org/2000/svg\' '
    "viewBox='0 0 32 32'%3E%3Crect x='2' y='2' width='28' height='28' "
    "rx='6' fill='%23f0b429'/%3E%3C/svg%3E\">"
)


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


def _next_action(
    total: int, state_info: dict, has_baseline: bool, has_history: bool,
) -> tuple[str, str]:
    """The next-action box as the dashboard's coach: it names the stage
    in the loop (triage → fix → rescan) and states the rhythm — pr
    gates every push, default sweeps the whole repo between deep
    passes, deep is the periodic full-depth pass."""
    rhythm = ("Rhythm: pr gates every push · default sweeps the whole "
              "repo between deep passes · deep is the periodic "
              "full-depth pass.")
    if total == 0:
        if has_history and state_info.get("escalation"):
            return (
                "ESCALATION WINDOW",
                "Deterministic layer clean — logic and auth-flow issues are outside "
                "static templates. Next rung: LLM-assisted code review, then dynamic "
                "testing against a local instance. " + rhythm,
            )
        return (
            "NOTHING PENDING",
            "Clean scan. Re-scan after changes — polycheck --diff reports only "
            "new findings against the baseline. " + rhythm,
        )
    state = state_info["state"]
    if state == "triaged / baselined":
        return (
            "FIX",
            "The accepted tail is baselined. Work the HIGH findings first, then "
            "MEDIUM clusters — the next rescan reports only what is new.",
        )
    if state == "fixed":
        return (
            "RESCAN",
            "Nothing from the previous scan recurred. Rescan to confirm the cycle "
            "settled — new findings put you back in the loop.",
        )
    if has_baseline:
        return (
            "TRIAGE NEW",
            "Work the findings that are not baselined yet — HIGH first. The "
            "accepted tail stays baselined. " + rhythm,
        )
    return (
        "TRIAGE",
        "Triage with your LLM — work the CRITICAL findings first, then HIGH by "
        "cluster. The LOW tail is baseline material, not homework: run "
        "polycheck baseline after triage, so later scans report only what is "
        "new. Building a web app? Runtime analyzers (Lighthouse, axe-core) catch "
        "what static analysis cannot — performance and accessibility of the "
        "running app. " + rhythm,
    )


def _findings_rows(snapshot: dict, cap: int = 600) -> list[dict]:
    """Embedded findings: CRITICAL/HIGH in full, then MEDIUM up to the cap."""
    rows = [f for f in snapshot["findings"] if f["severity"] in ("CRITICAL", "HIGH")]
    rest = [f for f in snapshot["findings"] if f["severity"] not in ("CRITICAL", "HIGH")]
    rest.sort(key=lambda f: (SEV_ORDER.get(f["severity"], 9), f["tool"], f["file"] or ""))
    return (rows + rest)[:cap]


def _dependency_groups_html(snapshot: dict) -> str:
    """The grouped dependency view (the markdown report has it too):
    npm-audit advisories by package+range with advisory count, worst
    severity, and the fix command — a 500-row flood reads as ~10 rows
    instead of burying the findings table."""
    groups: dict[tuple[str, str], list[dict]] = {}
    for row in snapshot.get("findings", []):
        if row.get("tool") not in AUDIT_TOOLS:
            continue
        key = npm_audit_group_key(row.get("message", ""))
        if key == ("", ""):
            continue
        groups.setdefault(key, []).append(row)
    if not groups:
        return ""
    rows = []
    for (pkg, rng), group in sorted(groups.items()):
        max_sev = max(
            (str(g["severity"]) for g in group), key=lambda s: SEV_ORDER[s])
        fix = next((r["fix_command"] for r in group if r.get("fix_command")),
                   "manual — no automatic fix available")
        rows.append(
            f"<tr><td>{_esc(pkg)}</td><td>{_esc(rng)}</td>"
            f"<td>{len(group)}</td><td>{max_sev}</td><td>{_esc(fix)}</td></tr>")
    return (
        '<div id="depgroups"><h2>Dependency vulnerabilities '
        '(npm-audit, grouped)</h2><table class="deptable">'
        "<tr><th>package</th><th>range</th><th>advisories</th>"
        "<th>worst</th><th>fix</th></tr>"
        + "".join(rows) + "</table></div>")


def _truncation_note(snapshot: dict, cap: int = 600) -> str:
    """The table shows a capped slice of the findings — say so instead
    of showing a quietly partial list (D1: silent nothing)."""
    total = len(snapshot.get("findings", []))
    shown = min(total, cap)
    if total <= shown:
        return ""
    return (
        f'<div class="dim" id="truncation-note">showing {shown} of {total} '
        "findings — CRITICAL/HIGH are always in full; the full list is in "
        "polycheck-report.json and window.__PC_DATA__</div>")


def _fmt_duration(seconds: float | None) -> str:
    """Humanized scan duration: s → m:ss → h:mm:ss → d h:mm."""
    if seconds is None:
        return "—"
    total = max(0, int(round(seconds)))
    days, rem = divmod(total, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, secs = divmod(rem, 60)
    if days:
        return f"{days}d {hours}:{minutes:02d}"
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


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
           if t.get("message") else "")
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
    has_history = len(index) > 1 or any(e["total"] for e in index[:-1])
    state_info = compute_state(report_dir, snap, index)
    has_baseline = (report_dir / BASELINE_FILENAME).exists()
    entry = (index[-1] if ts is None
             else next((e for e in index if e["ts"] == ts), index[-1]))
    elapsed = entry.get("elapsed_sec")
    label, action = _next_action(total, state_info, has_baseline, has_history)
    sev = snap.get("by_severity", {})
    counts = {k: sev.get(k, 0) for k in ("CRITICAL", "HIGH", "MEDIUM", "LOW", "INFO")}
    rows = _findings_rows(snap)
    score_info = score_for_page(report_dir, snap, historical)
    report_abs = str(report_dir.resolve())
    run_log = report_dir / "run-latest.log"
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
        "elapsed": elapsed,
        "run_log": run_log.exists(),
        "triage_prompt": _triage_prompt(report_abs),
        "remediation": _remediation_plan(snap),
        "finding_rows": _finding_rows_html(rows),
        "findings_note": _truncation_note(snap),
        "depgroups": _dependency_groups_html(snap),
        "tool_rows": _tool_rows_html(tools),
        "data": data,
    })
    return ctx


_REMEDIATION_ORDER = {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2,
                      "LOW": 3, "INFO": 4}


def _remediation_plan(snapshot: dict) -> str:
    """The copyable remediation plan: the findings' OWN fix commands,
    deduplicated and ordered by severity, each with its finding count.
    The hints are already in the data — the plan makes them actionable
    in one paste instead of one command per advisory row."""
    rows = [r for r in snapshot.get("findings", [])
            if r.get("fixable") and r.get("fix_command")]
    if not rows:
        return ""
    groups: dict[str, dict] = {}
    for r in sorted(rows, key=lambda x: _REMEDIATION_ORDER.get(
            str(x.get("severity")), 9)):
        cmd = str(r["fix_command"])
        entry = groups.setdefault(cmd, {"count": 0, "worst": ""})
        entry["count"] += 1
        if not entry["worst"]:
            entry["worst"] = str(r.get("severity"))
    lines = [
        "# Remediation plan",
        f"{len(rows)} fixable findings -> {len(groups)} distinct commands",
        "Run from the repository root, then re-scan (polycheck run .) "
        "to confirm.",
        "",
    ]
    for cmd, entry in groups.items():
        lines.append(
            f"- [ ] {cmd}   # {entry['count']} finding(s), "
            f"worst {entry['worst']}")
    return "\n".join(lines)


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


_RUNTIME_SUMMARY_KEYS = {
    # metrics keys → card summary, in render order
    "lighthouse": ("score_performance", "score_accessibility",
                   "score_best-practices", "score_seo"),
    "axe-core": ("violations",),
}

_RUNTIME_LABELS = {"lighthouse": "Lighthouse", "axe-core": "axe-core"}

_SYSCARD_HTML = """<div class="syscard" id="syscard">
  <div class="sysrow"><b>System</b>
    <span id="sysver" class="mono"></span>
    <span id="sysmodel" class="dim">checking model…</span>
    <button type="button" id="sysload" class="hidden">Load LLM model</button>
    <button type="button" id="sysunload" class="hidden">Unload LLM model (free resources)</button>
  </div>
  <div class="sysbar">CPU <div class="pbar"><div class="pfill" id="scpufill"></div></div><span id="scpulabel" class="mono"></span></div>
  <div class="sysbar">VRAM <div class="pbar"><div class="pfill" id="srvram"></div></div><span id="svram" class="mono"></span></div>
  <div class="sysbar">RAM <div class="pbar"><div class="pfill" id="sram"></div></div><span id="sramv" class="mono"></span></div>
  <div class="sysbar">Disk <div class="pbar"><div class="pfill" id="sdisk"></div></div><span id="sdiskv" class="mono"></span></div>
  <div class="sysbar">SonarQube <span id="ssq" class="mono"></span></div>
</div>"""

_SYSTEM_CSS = """
button{min-height:24px;box-sizing:border-box}
.syscard{background:var(--card);border:1px solid var(--line);border-radius:var(--radius);
padding:12px 14px;margin-bottom:10px;font-size:12.5px}
.sysrow{display:flex;align-items:center;gap:10px;margin-bottom:8px;flex-wrap:wrap}
.sysrow button{background:var(--bg);border:1px solid var(--line);color:var(--muted);
font-size:11px;padding:5px 10px;cursor:pointer}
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
function sysStatic() {
  var model = document.getElementById('sysmodel');
  if (model) model.textContent = 'no server — static page';
  var sq = document.getElementById('ssq');
  if (sq) sq.textContent = 'unknown (no server)';
}
function refreshSystem() {
  fetch('/api/system').then(function(r) { return r.json(); }).then(function(d) {
    if (!d.ok) { sysStatic(); return; }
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
    var ver = document.getElementById('sysver');
    if (ver && d.server_version) ver.textContent = 'server v' + d.server_version;
    model.textContent = d.local_model_loaded
      ? 'Qwen4 loaded (warm) — LLM review ready'
      : 'Qwen4 not loaded — LLM review loads it on demand';
    loadBtn.classList.toggle('hidden', d.local_model_loaded);
    unloadBtn.classList.toggle('hidden', !d.local_model_loaded);
    loadBtn.onclick = function() { modelAction('load', loadBtn); };
    unloadBtn.onclick = function() { modelAction('unload', unloadBtn); };
    var sq = document.getElementById('ssq');
    if (sq && d.sonarless) {
      sq.textContent = d.sonarless.docker && d.sonarless.installed
        ? 'ready — deep scans start it on demand'
        : (d.sonarless.docker
          ? 'sonarless binary missing (deep scans skip it)'
          : 'Docker not running — deep sonarless scans will skip');
    }
  }).catch(function() {
    sysStatic();
  });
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
.lane{font-size:12px;padding:6px 12px;border:1px solid var(--line);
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


def _runtime_finding_rows(snap: dict) -> str:
    """The findings table body of a runtime card: ONLY the runtime
    tools' findings (a full static scan that ran runtime tools keeps
    its runtime results visible here — its coverage rows belong to the
    findings dashboard), capped so one huge scan cannot bloat the
    page."""
    return "".join(
        f'<tr><td><span class="sev {_esc(str(f.get("severity")))}">'
        f'{_esc(str(f.get("severity")))}</span></td>'
        f'<td class="mono">{_esc(str(f.get("tool")))} · '
        f'{_esc(str(f.get("rule")))}</td>'
        f'<td class="mono">{_esc(str(f.get("file") or ""))}:'
        f'{_esc(str(f.get("line") or ""))}</td>'
        f'<td>{_esc(str(f.get("message", "")))}</td></tr>'
        for f in (snap.get("findings") or [])[:40]
        if str(f.get("tool")) in RUNTIME_TOOLS)


def _runtime_tool_cards(snap: dict) -> list[str]:
    """One labeled card per runtime tool the snapshot ran."""
    cards = []
    for t in snap.get("tools") or []:
        if t.get("name") not in RUNTIME_TOOLS:
            continue
        summary = _runtime_card_summary(t.get("name", ""), t.get("metrics"))
        cards.append(
            f'<div><b>{_esc(_RUNTIME_LABELS.get(t.get("name", ""), t.get("name", "")))}</b> '
            f'<span class="dim">{_esc(str(t.get("status", "")))} · '
            f'{t.get("findings", 0)} findings</span>'
            + (f'<div class="rtsum">{_esc(summary)}</div>' if summary else "")
            + "</div>")
    return cards


def _runtime_scan_card(entry: dict, snap: dict) -> str:
    """One runtime-results card: tool rows with summaries + the findings
    table, shared by the runtime lane's history and full-scan results."""
    rows = _runtime_finding_rows(snap)
    tool_cards = _runtime_tool_cards(snap)
    return (
        f'<div class="rtcard"><b>{_esc(str(entry.get("ts_display", entry.get("ts", ""))))}</b>'
        + "".join(f'<div style="margin-top:8px">{c}</div>' for c in tool_cards)
        + (f'<table><tr><th>sev</th><th>tool · rule</th><th>location</th>'
           f'<th>message</th></tr>{rows}</table>' if rows else "")
        + "</div>")


def _runtime_scan_button(run_enabled: bool) -> str:
    """One Scan button for the whole runtime lane — runs every runtime
    tool in a single job, like the Findings lane's Rescan. The
    per-tool Run buttons stay for targeted runs."""
    if not run_enabled:
        return ""
    return (
        '<button type="button" class="runtime-run" id="runruntime-all" '
        'style="margin:0 0 10px">Scan — all runtime tools</button>'
        '<span id="runtimestatus" class="dim"></span>'
    )


RUNTIME_URL_FILE = "runtime.json"  # lives in the report dir, never the repo


def load_runtime_url(report_dir: Path) -> str:
    """The project's persisted runtime app URL (report dir, never the
    repo — a repo may be read-only), or '' when unset."""
    try:
        data = json.loads(
            (Path(report_dir) / RUNTIME_URL_FILE).read_text(
                encoding="utf-8"))
        return str(data.get("url") or "")
    except (OSError, json.JSONDecodeError, AttributeError):
        return ""


def _runtime_url_card(run_enabled: bool, project: str, url: str) -> str:
    """The Runtime lane's per-project app URL field. Only on live pages
    (a static page has no API to save into and no project to save for)."""
    if not run_enabled or not project:
        return ""
    return (
        '<div class="rtcard"><b>App URL</b> — the served app the runtime '
        'tools audit. Empty: polycheck serves the built app (dist/, '
        'build/) or the project directory itself.<br>'
        f'<input id="rturl" type="url" placeholder="http://127.0.0.1:8173" '
        f'value="{_esc(url)}" style="margin-top:6px;padding:4px 8px;'
        f'background:var(--bg);color:var(--fg);border:1px solid var(--border);'
        f'font-family:var(--sans);font-size:12px;width:60%">'
        '<button type="button" class="runtime-run" id="rturlsave">'
        'Save</button> <span id="rturlstatus" class="dim"></span></div>')


def _static_entry_has_runtime_tools(entry: dict) -> bool:
    """True when a full static scan's tool list includes a runtime tool."""
    return any(t.get("name") in RUNTIME_TOOLS
               for t in (entry.get("tools") or []))


def _static_runtime_entry_card(report_dir: Path, entry: dict) -> str | None:
    """One full static scan's runtime card, or None when it ran no
    runtime tool or its snapshot cannot be read."""
    if not _static_entry_has_runtime_tools(entry):
        return None
    snap_file = report_dir / entry.get("file", "")
    try:
        snap = json.loads(snap_file.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None
    return _runtime_scan_card(entry, snap)


def _runtime_cards_from_static(report_dir: Path, shown_ts: set) -> list[str]:
    """Cards for full static scans that ran runtime tools but have no
    runtime lane entry of their own yet."""
    cards: list[str] = []
    for entry in reversed(load_index(report_dir)):
        if entry.get("ts") in shown_ts:
            continue
        card = _static_runtime_entry_card(report_dir, entry)
        if card is not None:
            cards.append(card)
    return cards


def _runtime_scan_cards(report_dir: Path) -> list[str]:
    """One card per runtime scan, newest first, plus the results of full
    static scans that ran runtime tools as part of them (deep profile on
    web repos) — no duplicate card for a scan already shown."""
    report_dir = Path(report_dir)
    index = load_runtime_index(report_dir)
    cards: list[str] = []

    def _card_for(entry: dict) -> str | None:
        snap_file = report_dir / entry.get("file", "")
        try:
            snap = json.loads(snap_file.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return None
        return _runtime_scan_card(entry, snap)

    for entry in reversed(index):
        card = _card_for(entry)
        if card is not None:
            cards.append(card)
    shown_ts = {e.get("ts") for e in index}
    return cards + _runtime_cards_from_static(report_dir, shown_ts)


def generate_runtime_page(report_dir: Path, project: str = "") -> Path:
    """The Runtime lane view (runtime.html): the runtime tools (Run
    buttons in serve mode, System card) plus one card per runtime scan
    (Lighthouse, axe-core), newest first — findings, category scores,
    violation counts. The runtime scans never touch the findings
    dashboard's data; this page is where they live."""
    report_dir = Path(report_dir)
    run_enabled = rescan_possible(report_dir)
    cards = _runtime_scan_cards(report_dir)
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
    if cards:
        empty = ""
    elif run_enabled:
        empty = ('<div class="rtcard dim">no runtime results yet — hit '
                 'Run on a tool above</div>')
    else:
        empty = '<div class="rtcard dim">no runtime results recorded</div>'
    doc = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
{_FAVICON}
<title>Runtime — {_esc(project) if project else "project"}</title>
<meta name="description" content="polycheck runtime lane — Lighthouse and axe-core audits of the built app">
<style>{_RUNTIME_PAGE_CSS}{_SYSTEM_CSS}
.runtime-run{{background:var(--bg);border:1px solid var(--amber);color:var(--amber);
font-family:var(--sans);font-size:12px;padding:5px 14px;cursor:pointer;margin-top:8px}}
.runtime-run:disabled{{opacity:.5;cursor:default}}
#rtstop{{background:none;border:1px solid var(--crit);color:var(--crit)}}
</style></head>
<body>
<header><a class="lane" href="dashboard.html">← Findings</a>
<span class="wordmark">polycheck</span>
<nav class="lanes">
<a class="lane" href="dashboard.html">Findings</a>
<a class="lane" href="review.html">LLM Review</a>
<a class="lane active" href="runtime.html">Runtime</a>
</nav></header>
<main>
{syscard}
<h2>Runtime tools</h2>
{_runtime_scan_button(run_enabled)}
<button type="button" class="runtime-run" id="rtstop" hidden>Stop scan</button>
{_runtime_url_card(run_enabled, project, load_runtime_url(report_dir))}
{tools_section}
<h2>Runtime results{f" — {_esc(project)}" if project else ""}</h2>
<p class="dim">Runtime scans audit the BUILT app (Lighthouse: Core Web Vitals
and accessibility scores; axe-core: accessibility violations). They record
here and never displace the static findings dashboard's history.</p>
{empty}{"".join(cards)}
{static_note}
</main>
<script>var PC = {{project: {json.dumps(project, ensure_ascii=False)}}};</script>
<script>{_SYSTEM_JS}
var runall = document.getElementById('runruntime-all');
if (runall) runall.addEventListener('click', function() {{
  var st = document.getElementById('runtimestatus');
  runall.disabled = true;
  st.textContent = 'Runtime scan starting…';
  fetch('/api/run-runtime', {{method: 'POST', headers: {{'Content-Type': 'application/json'}},
    body: JSON.stringify({{project: PC.project, tool: 'all'}})}})
  .then(function(r) {{ return r.json(); }}).then(function(d) {{
    if (!d.ok) {{ runall.disabled = false; st.textContent = 'Error: ' + (d.error || 'failed'); return; }}
    pollRuntime(d.job.id);
  }}).catch(function() {{ runall.disabled = false;
    st.textContent = 'GUI server not running — polycheck dashboard --serve'; }});
}});
var rturl = document.getElementById('rturl');
if (rturl) document.getElementById('rturlsave').addEventListener('click', function() {{
  var st = document.getElementById('rturlstatus');
  fetch('/api/runtime-url', {{method: 'POST', headers: {{'Content-Type': 'application/json'}},
    body: JSON.stringify({{project: PC.project, url: rturl.value}})}})
  .then(function(r) {{ return r.json(); }}).then(function(d) {{
    st.textContent = d.ok ? 'Saved.' : 'Error: ' + (d.error || 'failed'); }})
  .catch(function() {{ st.textContent = 'GUI server not running'; }});
}});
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
  var stop = document.getElementById('rtstop');
  if (stop) {{
    stop.hidden = false;
    stop.onclick = function() {{
      stop.disabled = true;
      fetch('/api/stop', {{method: 'POST', headers: {{'Content-Type': 'application/json'}},
        body: JSON.stringify({{job_id: jobId}})}})
      .catch(function() {{}});
    }};
  }}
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


def _append_runtime_lane_rows(rows: list[dict], snap: dict) -> None:
    """Merge the runtime lane's own tool rows the static snapshot lacks,
    so its last state survives a static-only latest snapshot."""
    seen = {t.get("name") for t in rows}
    for t in snap.get("tools") or []:
        name = t.get("name")
        if name in RUNTIME_TOOLS and name not in seen:
            rows.append(t)
            seen.add(name)


def _runtime_html_rows(tools: list[dict], report_dir) -> list[dict]:
    """Runtime-analyzer rows from the latest static snapshot, merged with
    the runtime lane's own last state so the Run buttons and summaries
    survive a static-only latest snapshot."""
    rows = [t for t in tools if t.get("name") in RUNTIME_TOOLS]
    if report_dir is None:
        return rows
    runtime_index = load_runtime_index(report_dir)
    if not runtime_index:
        return rows
    snap_file = report_dir / runtime_index[-1].get("file", "")
    try:
        snap = json.loads(snap_file.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return rows
    _append_runtime_lane_rows(rows, snap)
    return rows


def _runtime_tool_card(t: dict, run_enabled: bool) -> str:
    """One runtime analyzer's card: label, last result summary, and
    (serve mode) a Run button."""
    summary = _runtime_card_summary(t["name"], t.get("metrics"))
    summary_html = f'<div class="rtsum">{_esc(summary)}</div>' if summary else ""
    btn = (f'<button type="button" class="runtime-run" '
           f'data-tool="{_esc(t["name"])}" '
           f'id="runruntime-{_esc(t["name"])}">Run</button>'
           if run_enabled else "")
    return (
        f'<div class="rtcard"><b>{_esc(_RUNTIME_LABELS.get(t["name"], t["name"]))}</b> '
        f'<span class="dim">{_esc(t.get("status", ""))} · '
        f'{t.get("findings", 0)} findings</span>'
        f'{summary_html}{btn}</div>')


def _runtime_html(tools: list[dict], run_enabled: bool, report_dir=None) -> str:
    """The Runtime section: cards for the runtime analyzers the scan
    ran, each with the last result summary and (serve mode) a Run
    button. Runtime-only runs record in the runtime lane — their last
    state merges in here so the Run buttons and summaries survive a
    static-only latest snapshot. A repo whose scans never included a
    runtime tool sees nothing — no dead UI on static repos."""
    rows = _runtime_html_rows(tools, report_dir)
    if not rows:
        return ""
    cards = [_runtime_tool_card(t, run_enabled) for t in rows]
    return (
        '<div class="runtime"><h2>Runtime</h2>'
        + "".join(cards)
        + '<div class="dim">audits the built app — static analysis sees '
          'the code, this sees what the browser does with it</div></div>'
    )


def _rescan_html(snap: dict, historical: bool) -> str:
    """The Rescan control: button + profile picker (preselected to the
    scan's own profile — a default-onboarded project can step up to
    deep here, a deep project can drop to the fast Day-2 pr gate) +
    status span; hidden for archive pages and repos without a recorded
    path (the server cannot rescan those)."""
    if snap.get("repo_path") and not historical:
        recorded = snap.get("profile") or "default"
        options = "".join(
            f'<option value="{p}"{" selected" if p == recorded else ""}>{p}</option>'
            for p in ("deep", "default", "pr")
        )
        return (
            '<button type="button" id="rescanbtn">Rescan</button>'
            f'<select id="rescanprofile" class="rescanprofile" '
            f'aria-label="Profile for the rescan">{options}</select>'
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
    score = score_for_page(report_dir, snap, historical)["score"]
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
    rows_html = []
    for e in hist_rows:
        dur = (f" · {_fmt_duration(e.get('elapsed_sec'))}"
               if e.get("elapsed_sec") else "")
        rows_html.append(
            f'<tr><td class="mono"><a class="hlink" href="{"../../" if nested else ""}history/{_esc(e["ts"])}/dashboard.html">{_esc(e["ts_display"])}{dur}</a></td>'
            f'<td class="mono">{_esc(e["profile"])}</td>'
            f'<td class="num">{e.get("score") if e.get("score") is not None else "—"}</td>'
            f'<td class="num">{e["total"]}</td><td class="num">{e.get("by_severity", {}).get("CRITICAL", 0)}</td>'
            f'<td class="num">{e.get("by_severity", {}).get("HIGH", 0)}</td>'
            f'<td class="num"><span class="f">{e.get("new", 0)}</span> new / <span class="g">{e.get("fixed", 0)}</span> fixed</td></tr>'
        )
    hist_html = "\n".join(rows_html)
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


def _dashboard_fragments(ctx: dict) -> dict:
    """Template fragments whose conditionals would otherwise push the
    giant dashboard f-string over the complexity budget."""
    snap = ctx["snap"]
    return {
        "title": ctx["project"] or "scan",
        "proj_label": ctx["project"] or snap.get("repo") or "scan",
        "active_cls": "" if ctx["nested"] else " active",
        "took": (f" · took {_fmt_duration(ctx['elapsed'])}"
                 if ctx.get("elapsed") else ""),
        "grade": ctx["grade"] or "",
        "hist_cell": (ctx["hist_html"] or
                      '<tr><td colspan="7" class="dim">first scan — '
                      'history starts here</td></tr>'),
        "run_log": (f'<a class="copylink" href="run-latest.log" '
                    f'download="polycheck-run-{snap["ts"]}.log">'
                    f'Download run log</a>' if ctx["run_log"] else ""),
    }


def _top_findings_preview(ctx: dict) -> str:
    """The Start-here list — the first few findings, or a friendly
    empty note when the scan found nothing."""
    items = "".join(
        f'<div><div class="head"><span class="chip {f["severity"].lower()}">{SEV_SHORT[f["severity"]]}</span>'
        f'<span class="loc">{_esc(f["tool"])} · {_esc(f["rule"])}</span></div>'
        f'<div class="msg">{_esc(f["file"] or "")}{(":" + str(f["line"])) if f["line"] else ""} — {_esc(f["message"][:140])}</div></div>'
        for f in _findings_rows(ctx["snap"])[:6]
    )
    return items or '<div class="dim">no findings — nothing to start with</div>'


def _dashboard_doc(ctx: dict) -> str:
    """The dashboard HTML template; every value comes pre-computed in ctx."""
    back_html = ctx["back_html"]
    lane_prefix = ctx["lane_prefix"]
    snap = ctx["snap"]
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
    rescan_html = ctx["rescan_html"]
    counts = ctx["counts"]
    tool_rows = ctx["tool_rows"]
    hist_rows = ctx["hist_rows"]
    rows = ctx["rows"]
    filter_chips = ctx["filter_chips"]
    finding_rows = ctx["finding_rows"]
    findings_note = ctx["findings_note"]
    depgroups = ctx["depgroups"]
    triage_prompt = ctx["triage_prompt"]
    remediation = ctx["remediation"]
    remed_button = ('<button type="button" id="cptremed">'
                    'Copy remediation plan</button>'
                    if remediation else "")
    report_abs = ctx["report_abs"]
    data = ctx["data"]
    frags = _dashboard_fragments(ctx)
    doc = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
{_FAVICON}
<title>polycheck — {_esc(frags["title"])}</title>
<meta name="description" content="polycheck findings dashboard — static analysis results, scores, and triage state">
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
  .lane{{font-family:var(--sans);font-size:12px;padding:6px 12px;border:1px solid var(--line);color:var(--muted);text-decoration:none}}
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
  .copylink{{background:#131316;border:1px solid var(--line);color:var(--amber);
    font-family:var(--mono);font-size:11px;padding:5px 12px;cursor:pointer;
    text-decoration:none}}
  .copylink:hover{{border-color:var(--amber)}}
  #promptbox{{margin:8px 0}}
  #promptbox textarea{{width:100%;min-height:170px;background:#0c0c0e;color:var(--text);
    border:1px solid var(--line);font-family:var(--mono);font-size:11.5px;padding:10px}}
  #rescanbtn{{background:var(--amber);border:none;color:#0c0c0e;font-weight:700;
    font-family:var(--sans);font-size:12px;padding:6px 14px;cursor:pointer;margin-right:8px}}
  .rescanprofile{{background:var(--bg);border:1px solid var(--line);color:var(--text);
    font-family:var(--mono);font-size:11px;padding:5px 8px;margin-right:8px}}
  .runtime{{margin-top:6px}}
  .rtcard{{border:1px solid var(--line);padding:10px 12px;margin-bottom:8px}}
  .rtcard b{{font-size:13px}}
  .rtcard .dim{{font-size:11.5px;margin-left:6px}}
  .rtsum{{font-family:var(--mono);font-size:12px;color:var(--amber);margin-top:4px}}
  .runtime-run{{background:var(--bg);border:1px solid var(--amber);color:var(--amber);
    font-family:var(--sans);font-size:11.5px;padding:4px 12px;cursor:pointer;margin-top:6px}}
  .runtime-run:disabled{{opacity:.5;cursor:default}}
  .rvitem{{padding:8px 0;border-top:1px solid var(--line-soft)}}
  .rvitem .msg{{color:var(--muted);font-size:12.5px;margin-top:2px}}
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
  .fchip{{font-family:var(--mono);font-size:11px;padding:6px 10px;border:1px solid var(--line);color:var(--muted);cursor:pointer;background:none}}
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
  <span class="proj">project <b>{_esc(frags["proj_label"])}</b></span>
  <nav class="lanes">
    <a class="lane{frags["active_cls"]}" href="{lane_prefix}dashboard.html">Findings</a>
    <a class="lane" href="{lane_prefix}review.html">LLM Review</a>
    <a class="lane" href="{lane_prefix}runtime.html" title="runtime lane — audits the built app (Lighthouse, axe-core); runs land here, never in the findings history">Runtime</a>
  </nav>
</header>
<main>
<div class="state">{stepper}</div>
<div class="hero">
  <div class="hero-left">
    {hist_banner}
    <div class="total">{total:,} <small>findings</small></div>
    <p class="stateline">Scan #{len(index)} · Last scan <b>{_esc(snap["ts_display"])}</b>{frags["took"]} · {_esc(snap["profile"])} profile · {len(tools)} tools</p>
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
      <div><b>Codebase rating</b><br>{_esc(frags["grade"])} — weighted {_esc(score_info.get("weighted", 0))} findings<br>density {_esc(score_info.get("density"))}/kLOC · <span style="color:var(--dim)">formula in DOCS</span></div>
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
      {_top_findings_preview(ctx)}
    </div>
  </div>
</div>
    <h2>Scan history (latest {len(hist_rows)})</h2>
    <table>
      <tr><th>when</th><th>profile</th><th class="num">score</th><th class="num">total</th><th class="num">crit</th><th class="num">high</th><th class="num">delta</th></tr>
      {frags["hist_cell"]}
    </table>
<h2>Findings ({len(rows):,} of {total:,} embedded)</h2>
<div class="copybar">
  <button type="button" id="cptprompt">Copy triage prompt</button>
  <button type="button" id="cptfindings">Copy findings as markdown</button>
  {remed_button}
  <button type="button" id="cptpath">Copy report path</button>
  {frags["run_log"]}
</div>
<div id="promptbox" class="hidden"><textarea readonly>{_esc(triage_prompt)}</textarea></div>
<div id="remedbox" class="hidden"><textarea readonly>{_esc(remediation)}</textarea></div>
{depgroups}
<div class="filters">{filter_chips}</div>
<table id="ftable">
  <tr><th>sev</th><th>tool · rule</th><th>location</th><th>message</th></tr>
  {finding_rows}
</table>
{findings_note}
</main>
<footer>
  generated from scan history · static page, no server · open findings = not baselined ·
  for LLMs and scripts: window.__PC_DATA__ or polycheck-report.json
</main>
</footer>
</div>
<script>window.__PC_DATA__ = {_js(data)};</script>
<script>
function fmtElapsed(sec) {{
  var s = Math.max(0, Math.round(sec || 0));
  var d = Math.floor(s / 86400); s %= 86400;
  var h = Math.floor(s / 3600); s %= 3600;
  var m = Math.floor(s / 60); s %= 60;
  var pad = function(n) {{ return (n < 10 ? "0" : "") + n; }};
  var core = pad(m) + ":" + pad(s);
  if (h || d) core = pad(h) + ":" + core;
  return (d ? d + "d " : "") + core;
}}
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
var REMEDIATION = {_js(remediation)};
var REPORT_PATH = {_js(report_abs)};
document.getElementById('cptprompt').addEventListener('click', function(){{
  navigator.clipboard.writeText(TRIAGE_PROMPT).then(function(){{
    document.getElementById('cptprompt').textContent = 'Copied ✓';
  }}).catch(function(){{ document.getElementById('promptbox').classList.remove('hidden'); }});
}});
var rembtn = document.getElementById('cptremed');
if (rembtn) rembtn.addEventListener('click', function(){{
  navigator.clipboard.writeText(REMEDIATION).then(function(){{
    rembtn.textContent = 'Copied ✓';
  }}).catch(function(){{ document.getElementById('remedbox').classList.remove('hidden'); }});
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
    body: JSON.stringify({{repo_path: PC.repo_path,
      profile: (document.getElementById('rescanprofile') || {{}}).value || PC.profile,
      name: PC.project}})}})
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
        document.getElementById('slelapsed').textContent = fmtElapsed(p.elapsed_sec);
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
{_FAVICON}
<title>polycheck — projects</title>
<meta name="description" content="polycheck projects index — scan history, scores, and dashboards">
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
  .pdel{{position:absolute;top:6px;right:6px;width:26px;height:26px;line-height:24px;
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
{_SYSTEM_CSS}
</style>
</head>
<body>
<div class="wrap">
<header>
<h1 class="wordmark">polycheck</h1>
<div class="sub">projects with scan history — open a project dashboard</div>
</header>
<main>
{_SYSCARD_HTML}
<div class="newscan">
  <div class="nstitle">New scan</div>
  <form id="nsform">
    <input id="nsrepo" type="text" placeholder="pick a folder with the Browse button, or paste a path" autocomplete="off">
    <button type="button" id="nsbrowse">Browse…</button>
    <select id="nsprofile" aria-label="Scan profile">
      <option value="deep" selected>deep — first pass, everything incl. link checks</option>
      <option value="default">default — whole repo, MEDIUM gate</option>
    </select>
    <input id="nsname" type="text" placeholder="project name (optional — defaults to the folder name)" autocomplete="off">
    <button type="submit">Start scan</button>
  </form>
  <div id="nsstatus" class="nsnote">Add a project and hit Start scan. The card appears here when the scan lands.</div>
  <div class="nsnote">Rhythm: pr gates every push · default sweeps the whole repo between deep passes · deep is the periodic full-depth pass. Triage after the first scan, then baseline the accepted tail — later scans report only what is new.</div>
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
function fmtElapsed(sec) {{
  var s = Math.max(0, Math.round(sec || 0));
  var d = Math.floor(s / 86400); s %= 86400;
  var h = Math.floor(s / 3600); s %= 3600;
  var m = Math.floor(s / 60); s %= 60;
  var pad = function(n) {{ return (n < 10 ? "0" : "") + n; }};
  var core = pad(m) + ":" + pad(s);
  if (h || d) core = pad(h) + ":" + core;
  return (d ? d + "d " : "") + core;
}}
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
    var elapsed = document.getElementById('nselapsed');
    if (!elapsed) {{
      elapsed = document.createElement('div');
      elapsed.id = 'nselapsed';
      elapsed.className = 'prow run';
      box.insertBefore(elapsed, box.firstChild);
    }}
    elapsed.textContent = '⏱ ' + fmtElapsed(p.elapsed_sec) + ' elapsed';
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
</main>
<script>
{_SYSTEM_JS}
</script>
</body>
</html>
"""
    out = root / "index.html"
    out.write_text(doc, encoding="utf-8")
    return out
