"""Tests for scan history snapshots, deltas, and the dashboard generator."""
from __future__ import annotations

import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import make_finding

from polycheck.dashboard import (
    _triage_prompt,
    generate_dashboard,
    generate_projects_index,
    refresh_parent_index,
)
from polycheck.finding import Category, Finding, Severity
from polycheck.history import (
    delta_content_keys,
    load_index,
    load_runtime_index,
    prune_history,
    snapshot_history,
)
from polycheck.scoring import score_from_snapshot


def _finding(tool: str, rule: str, file: str = "app.py", line: int = 1,
             severity: Severity = Severity.MEDIUM) -> Finding:
    return Finding(
        tool=tool, rule=rule, severity=severity, category=Category.LINT,
        message=f"{tool}:{rule}", file=file, line=line, column=0,
        fixable=False, fix_command=None, doc_url=None,
    )


def _fake_result(name: str, status: str = "ok", count: int = 0, duration: float = 1.0):
    return SimpleNamespace(
        tool=name, status=status, finding_count=count, duration_sec=duration
    )


def test_snapshot_writes_history_file_and_index(tmp_path: Path):
    findings = [_finding("ruff", "F401"), _finding("mypy", "misc", severity=Severity.HIGH)]
    results = [_fake_result("ruff", "ok", 1, 0.2), _fake_result("mypy", "ok", 1, 0.3)]
    snapshot_history(tmp_path, findings, results, coverage=None, profile="default")

    index = load_index(tmp_path)
    assert len(index) == 1
    entry = index[0]
    assert entry["profile"] == "default"
    assert entry["total"] == 2
    assert entry["by_severity"]["HIGH"] == 1
    assert entry["tools"][0]["name"] == "ruff"

    snap = json.loads((tmp_path / entry["file"]).read_text())
    assert snap["total"] == 2
    fps = [f["fingerprint"] for f in snap["findings"]]
    assert len(fps) == 2 and all(fps)


def test_second_snapshot_appends_to_index(tmp_path: Path):
    findings = [_finding("ruff", "F401")]
    snapshot_history(tmp_path, findings, [_fake_result("ruff", "ok", 1)], None, "default")
    snapshot_history(tmp_path, findings, [_fake_result("ruff", "ok", 1)], None, "default")
    assert len(load_index(tmp_path)) == 2


def test_delta_ignores_line_shifts():
    """A finding that only moved keeps its identity — the 16:32 rescan
    counted 1081 'new' where 1066 were pure line shifts (fingerprint
    churn), inverting the dashboard's trust signal."""
    prev = [{"tool": "ruff", "rule": "F401", "file": "app.py",
             "line": 3, "message": "unused import os"}]
    curr = [{"tool": "ruff", "rule": "F401", "file": "app.py",
             "line": 9, "message": "unused import os"}]
    new, fixed = delta_content_keys(curr, prev)
    assert (new, fixed) == (0, 0)


def test_delta_counts_real_changes_and_multiplicity():
    prev = [
        {"tool": "ruff", "rule": "F401", "file": "app.py", "line": 3, "message": "m1"},
        {"tool": "markdownlint", "rule": "MD012", "file": "CHANGELOG.md", "line": 10, "message": "blank"},
        {"tool": "markdownlint", "rule": "MD012", "file": "CHANGELOG.md", "line": 40, "message": "blank"},
    ]
    curr = [
        {"tool": "ruff", "rule": "F401", "file": "app.py", "line": 3, "message": "m1"},
        {"tool": "markdownlint", "rule": "MD012", "file": "CHANGELOG.md", "line": 12, "message": "blank"},
        {"tool": "mypy", "rule": "misc", "file": "b.py", "line": 1, "message": "new error"},
    ]
    new, fixed = delta_content_keys(curr, prev)
    assert (new, fixed) == (1, 1)  # mypy added; one duplicate MD012 removed


def test_snapshot_delta_ignores_line_shift(tmp_path: Path):
    """End to end: the same finding rescanned at a different line must
    not appear as new/fixed in the index entry."""
    snapshot_history(tmp_path, [_finding("ruff", "F401", line=10)],
                     [_fake_result("ruff", "ok", 1)], None, "default",
                     repo_path=str(tmp_path))
    entry = snapshot_history(tmp_path, [_finding("ruff", "F401", line=20)],
                             [_fake_result("ruff", "ok", 1)], None, "default",
                             repo_path=str(tmp_path))
    assert entry is not None  # a second snapshot on the same day appends
    assert (entry["new"], entry["fixed"]) == (0, 0)


def test_dashboard_notes_findings_truncation(tmp_path: Path):
    """The findings table caps the embed at 600 rows (CRITICAL/HIGH
    always in full) — a repo with thousands of findings must SAY so,
    never show a quietly partial table (D1: silent nothing)."""
    from polycheck.dashboard import generate_dashboard

    findings = [_finding("ruff", "F401", file=f"f{i}.py")
                for i in range(700)]
    snapshot_history(tmp_path, findings, [_fake_result("ruff")],
                     None, "default", repo="web")
    html = generate_dashboard(tmp_path, project="web").read_text(
        encoding="utf-8")
    assert "showing 600 of 700 findings" in html


def test_dashboard_no_truncation_note_when_everything_fits(tmp_path: Path):
    from polycheck.dashboard import generate_dashboard

    snapshot_history(tmp_path, [_finding("ruff", "F401")],
                     [_fake_result("ruff")], None, "default", repo="web")
    html = generate_dashboard(tmp_path, project="web").read_text(
        encoding="utf-8")
    assert "showing " not in html


def test_generated_pages_have_main_landmark_and_description(tmp_path: Path):
    """Lighthouse flagged the generated pages (MEDIUM): no <main>
    landmark, no meta description, and touch targets too small — the
    product's own pages must pass its own runtime tool."""
    from polycheck.dashboard import (
        generate_dashboard,
        generate_projects_index,
        generate_runtime_page,
    )
    from polycheck.review_page import generate_review_page

    project = tmp_path / "proj"
    snapshot_history(project, [_finding("ruff", "F401")],
                     [_fake_result("ruff")], None, "default", repo="web",
                     repo_path=str(tmp_path))
    index_path = generate_projects_index(tmp_path)
    assert index_path is not None  # the project above has scan history
    pages = {
        "dashboard": generate_dashboard(project, project="proj").read_text(
            encoding="utf-8"),
        "runtime": generate_runtime_page(
            project, project="proj").read_text(encoding="utf-8"),
        "review": generate_review_page(
            project, project="proj").read_text(encoding="utf-8"),
        "index": index_path.read_text(encoding="utf-8"),
    }
    for name, html in pages.items():
        assert "<main" in html, f"{name}: no main landmark"
        assert 'name="description"' in html, f"{name}: no meta description"


def test_dashboard_selects_have_accessible_names(tmp_path: Path):
    """axe-core flagged our own generated dashboard (HIGH select-name):
    a <select> without an accessible name is unusable for screen
    readers — the product's own UI must pass its own a11y tool."""
    from polycheck.dashboard import (
        generate_dashboard,
        generate_projects_index,
        generate_runtime_page,
    )

    project = tmp_path / "proj"
    snapshot_history(project, [_finding("ruff", "F401")],
                     [_fake_result("ruff")], None, "default", repo="web",
                     repo_path=str(tmp_path))
    dash = generate_dashboard(project, project="proj").read_text(
        encoding="utf-8")
    assert 'aria-label="Profile for the rescan"' in dash
    index_path = generate_projects_index(tmp_path)
    assert index_path is not None
    assert 'aria-label="Scan profile"' in index_path.read_text(
        encoding="utf-8")
    runtime = generate_runtime_page(project, project="proj").read_text(
        encoding="utf-8")
    assert "<select" not in runtime  # the runtime lane has no select


def test_dashboard_generation_embeds_truth_and_state(tmp_path: Path):
    findings = [
        _finding("cargo-audit", "RUSTSEC-X", file="Cargo.lock", severity=Severity.CRITICAL),
        _finding("clippy", "bool_cmp", severity=Severity.MEDIUM),
    ]
    results = [
        _fake_result("cargo-audit", "ok", 1, 3.2),
        _fake_result("clippy", "ok", 1, 10.4),
    ]
    snapshot_history(tmp_path, findings, results, None, "default")
    out = generate_dashboard(tmp_path, project="impeccable")

    html = out.read_text(encoding="utf-8")
    assert "TRIAGE" in html  # the state-specific action label, not a generic one
    assert "Triage with your LLM" in html
    assert "RUSTSEC-X" in html
    assert "clippy" in html
    assert "CRITICAL" in html
    assert "window.__PC_DATA__" in html  # LLMs and scripts read the embedded data directly


def test_dashboard_rescan_handler_reads_a_defined_pc_global(tmp_path: Path):
    """The rescan button's handler reads PC.repo_path/PC.profile/PC.project
    — a PC reference without a PC definition made the button dead since
    0.3.43 (console: 'PC is not defined', status stuck at 'Starting
    rescan…'). The embedded __PC_DATA__ blob must be bridged to PC."""
    snapshot_history(tmp_path, [_finding("ruff", "F401")],
                     [_fake_result("ruff", "ok", 1)], None, "default",
                     repo_path=str(tmp_path))
    html = generate_dashboard(tmp_path, project="demo").read_text(encoding="utf-8")

    assert 'var PC = window.__PC_DATA__;' in html
    assert 'PC.repo_path' in html  # the handler that needs it is present


def test_history_rows_link_to_per_scan_pages(tmp_path: Path):
    """Every history-table row links to a per-scan dashboard so old
    results stay navigable instead of being overwritten by the next
    scan."""
    snapshot_history(tmp_path, [_finding("ruff", "F401")],
                     [_fake_result("ruff", "ok", 1)], None, "default",
                     repo_path=str(tmp_path))
    snapshot_history(tmp_path, [_finding("ruff", "F401"),
                                _finding("ruff", "E501")],
                     [_fake_result("ruff", "ok", 2)], None, "default",
                     repo_path=str(tmp_path))
    html = generate_dashboard(tmp_path, project="demo").read_text(encoding="utf-8")

    old_ts = load_index(tmp_path)[0]["ts"]
    assert f'href="history/{old_ts}/dashboard.html"' in html


def test_historical_dashboard_shows_old_scan_with_banner(tmp_path: Path):
    """A per-scan page renders that scan's findings and carries a clear
    'this is not the current state' banner; it offers no Rescan. The
    latest scan's per-scan page is the current state — no banner."""
    snapshot_history(tmp_path, [_finding("ruff", "F401")],
                     [_fake_result("ruff", "ok", 1)], None, "default",
                     repo_path=str(tmp_path))
    snapshot_history(tmp_path, [_finding("ruff", "F401"),
                                _finding("ruff", "E501")],
                     [_fake_result("ruff", "ok", 2)], None, "default",
                     repo_path=str(tmp_path))
    index = load_index(tmp_path)
    old_ts, latest_ts = index[0]["ts"], index[-1]["ts"]

    old_html = generate_dashboard(tmp_path, project="demo", ts=old_ts).read_text(encoding="utf-8")
    assert "HISTORICAL SCAN" in old_html
    assert 'href="../../dashboard.html"' in old_html  # back to current
    assert 'id="rescanbtn"' not in old_html  # archives don't rescan
    assert "PC.historical" in old_html

    latest_html = generate_dashboard(tmp_path, project="demo", ts=latest_ts).read_text(encoding="utf-8")
    assert "HISTORICAL SCAN" not in latest_html
    assert 'id="rescanbtn"' in latest_html


def test_per_scan_page_of_latest_scan_uses_nested_relative_paths(tmp_path: Path):
    """A per-scan page lives under history/<ts>/ even when it is the
    latest scan (rendered as current, no banner) — its relative links
    must account for the extra directory level, or navigation 404s."""
    root = tmp_path
    proj = root / "demo"
    proj.mkdir()
    (root / "index.html").write_text("<html>polycheck — projects</html>", encoding="utf-8")
    snapshot_history(proj, [_finding("ruff", "F401")],
                     [_fake_result("ruff", "ok", 1)], None, "default",
                     repo_path=str(tmp_path))
    snapshot_history(proj, [_finding("ruff", "F401"),
                            _finding("ruff", "E501")],
                     [_fake_result("ruff", "ok", 2)], None, "default",
                     repo_path=str(tmp_path))
    index = load_index(proj)
    old_ts, latest_ts = index[0]["ts"], index[-1]["ts"]

    html = generate_dashboard(proj, project="demo", ts=latest_ts).read_text(encoding="utf-8")
    assert 'href="../../index.html"' in html  # ← projects back link
    assert f'href="../../history/{old_ts}/dashboard.html"' in html


def test_dashboard_rescan_disabled_while_scan_running(tmp_path: Path):
    """A second Rescan click while a scan runs must be impossible: the
    button disables during the scan, and a dashboard loaded mid-scan
    resumes the live view instead of offering a parallel scan (one job
    at a time is a JobRunner invariant)."""
    snapshot_history(tmp_path, [_finding("ruff", "F401")],
                     [_fake_result("ruff", "ok", 1)], None, "default",
                     repo_path=str(tmp_path))
    html = generate_dashboard(tmp_path, project="demo").read_text(encoding="utf-8")

    assert 'rescanbtn.disabled = true' in html
    assert "x.project === PC.project" in html  # resume filter on load
    assert "x.status === 'running'" in html


def test_dashboard_clean_scan_announces_escalation_window(tmp_path: Path):
    # first scan with findings, then a clean one → escalation window
    snapshot_history(tmp_path, [_finding("ruff", "F401")],
                     [_fake_result("ruff", "ok", 1)], None, "default")
    snapshot_history(tmp_path, [], [_fake_result("ruff", "clean", 0)], None, "default")
    out = generate_dashboard(tmp_path, project="demo")
    html = out.read_text(encoding="utf-8")
    assert "escalation window" in html.lower()


def test_projects_index_lists_project_cards(tmp_path: Path):
    for name in ("impeccable", "fiber"):
        proj = tmp_path / name
        proj.mkdir()
        snapshot_history(proj, [_finding("ruff", "F401")],
                         [_fake_result("ruff", "ok", 1)], None, "default")
        generate_dashboard(proj, project=name)

    out = generate_projects_index(tmp_path)
    assert out is not None
    html = out.read_text(encoding="utf-8")
    assert "impeccable" in html and "fiber" in html
    assert "nsbrowse" in html  # the folder-picker button is part of the GUI
    assert (tmp_path / "impeccable" / "dashboard.html").exists()
    assert (tmp_path / "fiber" / "dashboard.html").exists()


def test_refresh_parent_index_picks_up_new_project(tmp_path: Path):
    root = tmp_path / "projects"  # isolated: refresh writes the index HERE, not into the shared run dir
    for name in ("alpha", "beta"):
        proj = root / name
        proj.mkdir(parents=True)
        snapshot_history(proj, [_finding("ruff", "F401")],
                         [_fake_result("ruff", "ok", 1)], None, "default")
        generate_dashboard(proj, project=name)
    # a brand-new project appears in the parent index after one refresh
    fresh = root / "gamma"
    fresh.mkdir()
    snapshot_history(fresh, [_finding("ruff", "F401")],
                     [_fake_result("ruff", "ok", 1)], None, "default")
    generate_dashboard(fresh, project="gamma")
    out = refresh_parent_index(fresh)
    assert out is not None
    html = out.read_text(encoding="utf-8")
    assert all(n in html for n in ("alpha", "beta", "gamma"))


def test_projects_index_ingests_pre_history_reports(tmp_path: Path):
    """A report directory from before 0.3.37 (polycheck-report.json, no
    history) becomes a card automatically."""
    legacy = tmp_path / "legacy"
    legacy.mkdir()
    (legacy / "polycheck-report.json").write_text(
        '{"generated_at":"2026-12-01","repo":"legacy",'
        '"summary":{"by_severity":{"HIGH":2}},'
        '"tools":[{"name":"ruff","status":"ok","final_count":2,"finding_count":2,"duration_sec":0.1}],'
        '"findings":[{"tool":"ruff","rule":"F401","severity":"HIGH",'
        '"file":"a.py","line":1,"column":0,"message":"unused"}],'
        '"coverage":null}',
        encoding="utf-8",
    )
    out = generate_projects_index(tmp_path)
    assert out is not None
    html = out.read_text(encoding="utf-8")
    assert "legacy" in html
    assert (legacy / "scan-index.json").exists()
    assert (legacy / "dashboard.html").exists()


def test_dashboard_status_labels_and_reasons(tmp_path: Path):
    """Labels speak human (CLEAN / N/A), and non-ok rows carry their
    reason — the sonarless Docker warning must surface in the GUI."""
    findings = [_finding("ruff", "F401")]
    results = [
        _fake_result("ruff", "ok", 1, 0.2),
        _fake_result("sonarless", "not-applicable", 0, 0.0),
        _fake_result("tsc", "no-findings", 0, 1.0),
    ]
    results[1].message = "Docker is not running or not installed — the SonarQube deep analysis needs it"
    snapshot_history(tmp_path, findings, results, None, "default", repo="demo")
    html = generate_dashboard(tmp_path, project="demo").read_text(encoding="utf-8")
    assert ">CLEAN<" in html          # ran, found nothing
    assert ">N/A<" in html            # did not apply
    assert "Docker is not running" in html


def test_triage_prompt_paths_are_forward_slashed():
    """The prompt is pasted into shells and LLM chats on any platform —
    a Windows report path must not carry backslash separators (CI,
    live 2026-12-18: the mixed-separator path broke the dashboard test
    and reads wrong in the prompt)."""
    prompt = _triage_prompt("C:\\Users\\r\\repo\\polycheck-reports")
    assert "C:/Users/r/repo/polycheck-reports/polycheck-report.json" in prompt
    assert "\\" not in prompt


def test_dashboard_triage_prompt_rescan_and_scan_counter(tmp_path: Path):
    (tmp_path / "app.py").write_text("x = 1\n", encoding="utf-8")
    findings = [_finding("ruff", "F401")]
    snapshot_history(tmp_path, findings, [_fake_result("ruff", "ok", 1)],
                     None, "deep", repo="demo", repo_path=str(tmp_path))
    snapshot_history(tmp_path, findings, [_fake_result("ruff", "ok", 1)],
                     None, "deep", repo="demo", repo_path=str(tmp_path))
    html = generate_dashboard(tmp_path, project="demo").read_text(encoding="utf-8")
    # the triage prompt embeds the report path with forward slashes on
    # every platform (pasted into shells/LLMs on Windows too)
    expected_report = (str(tmp_path.resolve()).replace("\\", "/")
                       + "/polycheck-report.json")
    assert expected_report in html   # absolute report path
    assert "Copy triage prompt" in html
    assert "stroke-dasharray" in html                         # score ring (loc known)
    assert "Codebase rating" in html
    assert "one bug at a time" in html                        # the LLM prompt body
    assert 'id="rescanbtn"' in html
    pc_data = json.loads(html.split("window.__PC_DATA__ = ")[1].split(";</script>")[0])
    assert pc_data["repo_path"] == str(tmp_path)  # the Rescan button knows the repo
    assert "Scan #2" in html                                  # the history counter


def test_dashboard_without_repo_path_hides_rescan(tmp_path: Path):
    snapshot_history(tmp_path, [_finding("ruff", "F401")],
                     [_fake_result("ruff", "ok", 1)], None, "default")
    html = generate_dashboard(tmp_path, project="demo").read_text(encoding="utf-8")
    assert 'id="rescanbtn"' not in html  # old snapshots without repo_path: no dead button


def test_dashboard_back_link_and_doc_url(tmp_path: Path):
    findings = [_finding("cargo-audit", "RUSTSEC-X", file="Cargo.lock",
                         severity=Severity.CRITICAL)]
    findings[0].doc_url = "https://rustsec.org/advisories/RUSTSEC-X"
    # isolated report dir: its parent carries the projects index
    reports = tmp_path / "reports"
    # encoding explicit: on Windows the default is cp1252 and the
    # em-dash would corrupt the projects-index marker (CI, 2026-12-18)
    (tmp_path / "index.html").write_text(
        "<title>polycheck — projects</title>", encoding="utf-8")
    snapshot_history(reports, findings, [_fake_result("cargo-audit", "ok", 1)],
                     None, "default", repo="demo", repo_path="/abs/demo")
    html = generate_dashboard(reports, project="demo").read_text(encoding="utf-8")
    assert 'href="../index.html"' in html       # back to the projects overview (parent)
    assert "RUSTSEC-X" in html
    assert "rustsec.org/advisories/RUSTSEC-X" in html  # doc_url embedded for the detail view


def test_dashboard_without_parent_index_has_no_back_link(tmp_path: Path):
    reports = tmp_path / "reports"  # isolated parent: no projects index here
    snapshot_history(reports, [_finding("ruff", "F401")],
                     [_fake_result("ruff", "ok", 1)], None, "default")
    html = generate_dashboard(reports, project="solo").read_text(encoding="utf-8")
    assert 'href="index.html"' not in html


def test_compute_state_transitions(tmp_path: Path):
    from polycheck.history import compute_state

    # findings open (no baseline)
    snapshot_history(tmp_path, [_finding("ruff", "F401")],
                     [_fake_result("ruff", "ok", 1)], None, "default")
    index = load_index(tmp_path)
    snap = json.loads((tmp_path / index[-1]["file"]).read_text())
    state = compute_state(tmp_path, snap, index)
    assert state["state"] == "findings open"

    # rescan clean → escalation window
    snapshot_history(tmp_path, [], [_fake_result("ruff", "clean", 0)], None, "default")
    index = load_index(tmp_path)
    snap = json.loads((tmp_path / index[-1]["file"]).read_text())
    state = compute_state(tmp_path, snap, index)
    assert state["state"] == "rescan clean"
    assert state["escalation"] is True


def test_compute_state_triaged_when_baseline_covers(tmp_path: Path):
    from polycheck.finding import fingerprint as fp
    from polycheck.history import compute_state, snapshot_history
    from polycheck.runner import BASELINE_FILENAME

    findings = [_finding("ruff", "F401")]
    snapshot_history(tmp_path, findings, [_fake_result("ruff", "ok", 1)], None, "default")
    # baseline covers exactly the current findings
    fps = sorted({fp(f.tool, f.rule, f.file, f.line, f.column) for f in findings})
    (tmp_path / BASELINE_FILENAME).write_text(
        json.dumps({"fingerprints": fps}), encoding="utf-8")
    index = load_index(tmp_path)
    snap = json.loads((tmp_path / index[-1]["file"]).read_text())
    state = compute_state(tmp_path, snap, index)
    assert state["state"] == "triaged / baselined"


def test_source_line_count_with_guards(tmp_path: Path):
    from polycheck.history import count_source_lines

    (tmp_path / "a.py").write_text("x = 1\ny = 2\n", encoding="utf-8")
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "huge").write_text("z\n" * 1000, encoding="utf-8")
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "dep.js").write_text("q\n", encoding="utf-8")
    loc = count_source_lines(tmp_path)
    assert loc == 2  # hidden + vendor dirs excluded


def test_score_density_based(tmp_path: Path):
    from polycheck.scoring import score_from_snapshot

    snap = {"by_severity": {"CRITICAL": 12, "HIGH": 1409, "MEDIUM": 10982,
                            "LOW": 20624, "INFO": 50},
            "total": 33077}
    # impeccable: 436k LOC → weighted 11902.9 (v1.2: LOW×0.1 + INFO×0.05
    # included) / 435.777 ≈ 27.31/kLOC → density score 45; 12 open
    # CRITICAL findings also cap the grade at D (the density score grades
    # inside the severity band, not above it).
    s = score_from_snapshot(snap, repo_loc=435777)
    assert s["score"] == 45
    assert s["grade"] == "D"
    # clean repo → 100
    clean = {"by_severity": {}, "total": 0}
    assert score_from_snapshot(clean, repo_loc=5000)["score"] == 100
    assert score_from_snapshot(clean, repo_loc=5000)["grade"] == "A"
    # unknown LOC → no score (None), the ring hides
    assert score_from_snapshot({"by_severity": {}}, repo_loc=None)["score"] is None


def test_high_findings_open_score_reflects_density_and_cap():
    snap = {"total": 5, "by_severity": {"HIGH": 3, "MEDIUM": 39, "LOW": 3000}}
    out = score_from_snapshot(snap, 38000)
    # v1.2: the 3000 LOW weigh (×0.1) — weighted 328.5, density 8.64/kLOC
    # → density score 83; the HIGH cap (89) does not promote it.
    assert out["score"] == 83 and out["grade"] == "B"
    assert out["weighted"] == 328


def test_score_caps_at_d_with_critical_findings_open():
    snap = {"total": 1, "by_severity": {"CRITICAL": 1}}
    out = score_from_snapshot(snap, 50000)
    assert out["score"] <= 49 and out["grade"] == "D"


def test_score_can_reach_a_when_no_high_or_critical():
    snap = {"total": 0, "by_severity": {}}
    out = score_from_snapshot(snap, 10000)
    assert out["score"] == 100 and out["grade"] == "A"


def test_snapshot_records_polycheck_version(tmp_path):
    entry = snapshot_history(tmp_path, [], [], None, repo="r")
    assert entry is not None
    import json

    snap = json.loads((tmp_path / "history" / (entry["ts"] + ".json")).read_text())
    from polycheck import __version__

    assert snap["polycheck_version"] == __version__


def test_score_caps_at_99_with_any_open_finding_even_low():
    # density would round up to 100 — the 99-cap makes 100 mean something
    snap = {"total": 3, "by_severity": {"LOW": 3}}
    out = score_from_snapshot(snap, 100000)
    assert out["score"] == 99 and out["grade"] == "A"


def test_score_caps_at_99_when_dilution_would_round_to_100():
    snap = {"total": 1000, "by_severity": {"LOW": 1000}}
    # weighted 100, 500k LOC → density 0.2 → density score 100 −
    # round(0.4) = 100. The any-finding cap holds it at 99: the
    # rounding artifact must not mint a perfect score.
    out = score_from_snapshot(snap, 500000)
    assert out["score"] == 99 and out["grade"] == "A"


def test_score_100_requires_zero_findings_of_any_severity():
    snap = {"total": 0, "by_severity": {}}
    out = score_from_snapshot(snap, 5000)
    assert out["score"] == 100 and out["grade"] == "A"


def test_trivial_repo_caps_at_b():
    snap = {"total": 0, "by_severity": {}}
    out = score_from_snapshot(snap, 50)
    assert out["score"] == 89 and out["grade"] == "B"
    # None repo_loc (no repo path recorded) = no rating at all — the
    # dashboard shows "—", which is even stricter than the triviality cap
    out = score_from_snapshot(snap, None)
    assert out["score"] is None and out["grade"] is None


def test_tiger_style_low_tail_blocks_the_100():
    # 49 LOW tiger-style findings on a clean codebase: 99, not 100
    snap = {"total": 49, "by_severity": {"LOW": 49}}
    out = score_from_snapshot(snap, 38000)
    assert out["score"] == 99 and out["grade"] == "A"


def test_score_1m_low_findings_must_not_score_99():
    # score v1.2: LOW carries density weight — a million unbaselined LOW
    # findings must crush the score, not hide behind the 99-cap
    snap = {"total": 1_000_000, "by_severity": {"LOW": 1_000_000}}
    out = score_from_snapshot(snap, 1_000_000)
    assert out["score"] == 0 and out["grade"] == "D"


def test_single_low_on_large_repo_caps_at_99():
    # the weight alone would round 0.1 weighted / 1000 kLOC up to 100 —
    # the 99-cap keeps 100 an achievement
    snap = {"total": 1, "by_severity": {"LOW": 1}}
    out = score_from_snapshot(snap, 1_000_000)
    assert out["score"] == 99 and out["grade"] == "A"


def test_low_and_info_carry_density_weight():
    # 20 LOW + 20 INFO on 1000 LOC → weighted 3.0 → density 3 → score 94
    # (under v1.1 this scored 99: LOW/INFO sat outside the density)
    snap = {"total": 40, "by_severity": {"LOW": 20, "INFO": 20}}
    out = score_from_snapshot(snap, 1000)
    assert out["weighted"] == 3
    assert out["score"] == 94 and out["grade"] == "A"


def _snap_with_low_rows(n: int) -> dict:
    rows = [
        {"tool": "ruff", "rule": f"F{i}", "severity": "LOW", "file": "a.py",
         "line": i, "fingerprint": f"fp{i}", "message": "m", "doc_url": None}
        for i in range(n)
    ]
    return {"total": n, "by_severity": {"LOW": n}, "findings": rows}


def test_score_excludes_baselined_findings():
    # the score measures the untriaged state: baselined fingerprints are
    # triaged decisions, not open work
    snap = _snap_with_low_rows(5)
    out = score_from_snapshot(snap, 1000, exclude={f"fp{i}" for i in range(5)})
    assert out["score"] == 100 and out["grade"] == "A"
    out = score_from_snapshot(snap, 1000, exclude={f"fp{i}" for i in range(4)})
    assert out["score"] == 99 and out["grade"] == "A"  # 1 open LOW: 99-cap


def test_score_without_findings_rows_ignores_exclude():
    # old snapshots carry no per-finding rows — the exclusion cannot
    # apply, the raw severity counts stay the score's basis
    snap = {"total": 5, "by_severity": {"LOW": 5}}
    out = score_from_snapshot(snap, 1000, exclude={"fp0"})
    assert out["score"] == 99 and out["grade"] == "A"


def test_snapshot_score_reflects_baseline(tmp_path):
    from polycheck.runner import save_baseline

    # 120 LOC: above the triviality cap, so the score reflects the
    # baseline exclusion alone
    (tmp_path / "app.py").write_text("x = 1\n" * 120, encoding="utf-8")
    findings = [_finding("ruff", "C901", severity=Severity.LOW)
                for _ in range(3000)]
    snapshot_history(tmp_path, findings, [_fake_result("ruff", "ok", 3000)],
                     None, "default", repo="demo", repo_path=str(tmp_path))
    first = load_index(tmp_path)[-1]
    assert first["score"] < 90  # unbaselined LOW tail hurts

    save_baseline(tmp_path, findings)
    snapshot_history(tmp_path, findings, [_fake_result("ruff", "ok", 3000)],
                     None, "default", repo="demo", repo_path=str(tmp_path))
    second = load_index(tmp_path)[-1]
    assert second["score"] == 100  # all triaged → honest 100


def test_dashboard_score_excludes_baselined_findings(tmp_path):
    from polycheck.runner import save_baseline

    # 120 LOC: above the triviality cap, so the score reflects the
    # baseline exclusion alone
    (tmp_path / "app.py").write_text("x = 1\n" * 120, encoding="utf-8")
    findings = [_finding("ruff", "C901", severity=Severity.LOW)
                for _ in range(3000)]
    snapshot_history(tmp_path, findings, [_fake_result("ruff", "ok", 3000)],
                     None, "default", repo="demo", repo_path=str(tmp_path))
    save_baseline(tmp_path, findings)
    html = generate_dashboard(tmp_path, project="demo").read_text(encoding="utf-8")
    # the ring grades the untriaged state: A with everything baselined,
    # even though the raw scan still lists the 3000 LOW findings
    assert "Codebase rating</b><br>A " in html


def test_tool_row_carries_metrics(tmp_path: Path):
    from types import SimpleNamespace

    from polycheck.history import snapshot_history

    (tmp_path / "index.html").write_text("<h1>x</h1>", encoding="utf-8")
    result = SimpleNamespace(
        tool="lighthouse", status="ok", finding_count=10, duration_sec=8.0,
        metrics={"score_accessibility": 0.48, "lcp_ms": 602.6})
    snapshot_history(tmp_path, [], [result], None, "deep", repo="web",
                     repo_path=str(tmp_path))
    # a runtime-only run records in the runtime lane, not the static index
    from polycheck.history import load_runtime_index
    entry = load_runtime_index(tmp_path)[-1]
    row = entry["tools"][0]
    assert row["metrics"] == {"score_accessibility": 0.48, "lcp_ms": 602.6}


def test_dashboard_renders_runtime_section_for_runtime_tools(tmp_path: Path):
    """Lane separation: the findings dashboard has NO runtime section —
    runtime results (from a runtime-only run AND from a full scan that
    included runtime tools) live on the runtime page."""
    from types import SimpleNamespace

    from polycheck.dashboard import generate_dashboard, generate_runtime_page
    from polycheck.history import snapshot_history

    (tmp_path / "index.html").write_text("<h1>x</h1>", encoding="utf-8")
    results = [
        SimpleNamespace(tool="ruff", status="ok", finding_count=0,
                        duration_sec=0.1, metrics=None),
        SimpleNamespace(tool="lighthouse", status="ok", findings=[1, 2, 3, 4, 5],
                        duration_sec=8.0,
                        metrics={"score_performance": 0.99,
                                 "score_accessibility": 0.44}),
        SimpleNamespace(tool="axe-core", status="ok", findings=[1, 2, 3, 4, 5, 6],
                        duration_sec=3.0, metrics={"violations": 6}),
    ]
    snapshot_history(tmp_path, [], results, None, "deep", repo="web",
                     repo_path=str(tmp_path))
    html = generate_dashboard(tmp_path, project="web").read_text(encoding="utf-8")
    assert 'id="runruntime-lighthouse"' not in html
    assert "Runtime</h2>" not in html    # no runtime section on findings
    assert 'class="rtsum"' not in html

    rtp = generate_runtime_page(tmp_path, project="web").read_text(
        encoding="utf-8")
    assert "Lighthouse" in rtp and "axe-core" in rtp
    assert "0.99" in rtp and "0.44" in rtp   # card summaries from the scan
    assert 'id="runruntime-lighthouse"' in rtp  # per-card Run buttons
    assert "5 findings" in rtp


def test_dashboard_has_no_runtime_section_for_static_repos(tmp_path: Path):
    (tmp_path / "app.py").write_text("x = 1\n" * 120, encoding="utf-8")
    snapshot_history(tmp_path, [], [_fake_result("ruff", "ok", 0)], None,
                     "default", repo="py", repo_path=str(tmp_path))
    html = generate_dashboard(tmp_path, project="py").read_text(encoding="utf-8")
    assert "Runtime" not in html.split("Findings")[0] or "runruntime" not in html


def test_dashboard_has_no_review_teaser_lanes_pattern(tmp_path: Path):
    """The lanes pattern, complete: the findings dashboard shows only
    findings — review history lives on review.html, reachable via the
    lane tab."""
    from polycheck.dashboard import generate_dashboard
    from polycheck.history import snapshot_history
    from polycheck.review import save_review
    from polycheck.review_page import generate_review_page

    (tmp_path / "app.py").write_text("x = 1\n" * 120, encoding="utf-8")
    snapshot_history(tmp_path, [], [_fake_result("ruff", "ok", 0)], None,
                     "default", repo="py", repo_path=str(tmp_path))
    save_review(tmp_path, {"model": "test-model", "status": "ok",
                           "parse_ok": True, "mode": "dive",
                           "files_read": 10,
                           "suggestions": [
                               {"category": "docs", "title": "Update README",
                                "detail": "stale claim", "priority": "high"}]})
    html = generate_dashboard(tmp_path, project="py").read_text(encoding="utf-8")
    assert "Update README" not in html          # teaser gone from findings
    assert 'href="review.html"' in html         # lane tab still links there
    assert 'id="rvrun"' not in html             # the form lives on review.html
    review = generate_review_page(tmp_path, project="py").read_text(
        encoding="utf-8")
    assert "Update README" in review            # history on the review view


def test_review_page_local_first_with_dive_default(tmp_path: Path):
    """The dedicated review view: Local (Qwen4, keyless) is the default,
    remote fields hidden, deep dive checked, resource + privacy text
    rendered."""
    from polycheck.history import snapshot_history
    from polycheck.review_page import generate_review_page

    (tmp_path / "app.py").write_text("x = 1\n" * 120, encoding="utf-8")
    snapshot_history(tmp_path, [], [_fake_result("ruff", "ok", 0)], None,
                     "default", repo="py", repo_path=str(tmp_path))
    html = generate_review_page(tmp_path, project="py").read_text(encoding="utf-8")
    assert 'id="rvlocal"' in html and "checked" in html.split('id="rvlocal"')[1][:60]
    assert 'id="rvremotebox" class="hidden"' in html
    assert 'id="rvdive" checked' in html
    assert "code never leaves this machine" in html.lower() or \
        "code never" in html
    assert "127.0.0.1:8138" in html       # the local endpoint default
    assert "36 GB" in html                # resource hint


def test_review_page_static_mode_has_no_form(tmp_path: Path):
    from polycheck.history import snapshot_history
    from polycheck.review_page import generate_review_page

    (tmp_path / "app.py").write_text("x = 1\n" * 120, encoding="utf-8")
    snapshot_history(tmp_path, [], [_fake_result("ruff", "ok", 0)], None,
                     "default", repo="py")  # no repo_path
    html = generate_review_page(tmp_path, project="py").read_text(encoding="utf-8")
    assert 'id="rvrun"' not in html
    assert "Static page" in html


def test_dashboard_review_section_static_mode_has_no_form(tmp_path: Path):
    from polycheck.history import snapshot_history

    (tmp_path / "app.py").write_text("x = 1\n" * 120, encoding="utf-8")
    snapshot_history(tmp_path, [], [_fake_result("ruff", "ok", 0)], None,
                     "default", repo="py")  # no repo_path → static
    html = generate_dashboard(tmp_path, project="py").read_text(encoding="utf-8")
    assert "LLM Review" in html
    assert 'id="rvrun"' not in html      # static page: no form, history only


def test_review_page_resumes_polling_and_has_stop(tmp_path: Path):
    """After a refresh the page must resume the live view on its own
    (poll on load, no click needed) and offer a Stop button."""
    from polycheck.history import snapshot_history
    from polycheck.review_page import generate_review_page

    (tmp_path / "app.py").write_text("x = 1\n" * 120, encoding="utf-8")
    snapshot_history(tmp_path, [], [_fake_result("ruff", "ok", 0)], None,
                     "default", repo="py", repo_path=str(tmp_path))
    html = generate_review_page(tmp_path, project="py").read_text(encoding="utf-8")
    assert 'id="rvstop"' in html
    assert "resumePolling" in html
    assert 'x.profile === "review"' in html
    assert "/api/stop" in html


def test_review_card_splits_verified_and_unverified(tmp_path: Path):
    """Validated runs render two groups: verified findings with a chip,
    unverified ones after an explicit divider."""
    from polycheck.history import snapshot_history
    from polycheck.review import save_review

    (tmp_path / "app.py").write_text("x = 1\n" * 120, encoding="utf-8")
    snapshot_history(tmp_path, [], [_fake_result("ruff", "ok", 0)], None,
                     "default", repo="py", repo_path=str(tmp_path))
    save_review(tmp_path, {"model": "m", "status": "ok", "parse_ok": True,
                           "mode": "dive", "files_read": 4,
                           "validation": {"validated": True, "confirmed": 1,
                                          "rejected": 0, "uncertain": 1},
                           "review_score": {"score": 90, "n": 2},
                           "suggestions": [
                               {"category": "docs", "title": "confirmed one",
                                "detail": "d", "priority": "high",
                                "verified": True},
                               {"category": "ux", "title": "uncertain one",
                                "detail": "d", "priority": "low",
                                "verified": None}]})
    from polycheck.review_page import generate_review_page
    html = generate_review_page(tmp_path, project="py").read_text(encoding="utf-8")
    assert "validated: 1 confirmed" in html
    assert 'class="chip ok"' in html
    assert "confirmed one" in html and "uncertain one" in html
    assert "unverified (1)" in html


def test_review_page_ships_valid_js_no_template_braces(tmp_path: Path):
    """Regression guard: the review template is .replace()-based (plain
    string) — doubled f-string braces ship literally and kill the whole
    script block in the browser (broke the live view + system card in
    the 0.3.47 review-lane code)."""
    from polycheck.history import snapshot_history
    from polycheck.review_page import generate_review_page

    (tmp_path / "app.py").write_text("x = 1\n" * 120, encoding="utf-8")
    snapshot_history(tmp_path, [], [_fake_result("ruff", "ok", 0)], None,
                     "default", repo="py", repo_path=str(tmp_path))
    html = generate_review_page(tmp_path, project="py").read_text(
        encoding="utf-8")
    from polycheck.review_page import REVIEW_PAGE_TEMPLATE
    assert "{{" not in REVIEW_PAGE_TEMPLATE
    assert "}}" not in REVIEW_PAGE_TEMPLATE
    assert "function refreshSystem() {" in html


def _review_card_fixture(tmp_path: Path):
    from polycheck.history import snapshot_history
    from polycheck.review import save_review

    (tmp_path / "app.py").write_text("x = 1\n" * 120, encoding="utf-8")
    snapshot_history(tmp_path, [], [_fake_result("ruff", "ok", 0)], None,
                     "default", repo="py", repo_path=str(tmp_path))
    save_review(tmp_path, {"model": "m", "status": "ok", "parse_ok": True,
                           "mode": "dive", "files_read": 4,
                           "validation": {"validated": True, "confirmed": 1,
                                          "rejected": 0, "uncertain": 1},
                           "review_score": {"score": 90, "n": 2},
                           "suggestions": [
                               {"category": "docs", "title": "confirmed one",
                                "detail": "the detail text", "priority": "high",
                                "verified": True},
                               {"category": "ux", "title": "uncertain one",
                                "detail": "d", "priority": "low",
                                "verified": None}]})


def test_review_page_export_per_card(tmp_path: Path):
    """Each review card carries an LLM-context export: embedded JSON
    payload + Copy + Download buttons (user request 2026-12-21)."""
    from polycheck.review_page import generate_review_page

    _review_card_fixture(tmp_path)
    html = generate_review_page(tmp_path, project="py").read_text(
        encoding="utf-8")
    assert 'class="rvcopy"' in html
    assert 'class="rvdl"' in html
    assert 'data-review="' in html                 # embedded payload per card
    assert '"confirmed one"' in html               # payload carries suggestions
    assert "polycheck-review-" in html             # download filename prefix
    assert "application/json" in html              # JSON script blocks


def test_dashboard_findings_export_button(tmp_path: Path):
    from polycheck.dashboard import generate_dashboard
    from polycheck.history import snapshot_history

    (tmp_path / "app.py").write_text("x = 1\n" * 120, encoding="utf-8")
    snapshot_history(tmp_path, [], [_fake_result("ruff", "ok", 0)], None,
                     "default", repo="py", repo_path=str(tmp_path))
    html = generate_dashboard(tmp_path, project="py").read_text(
        encoding="utf-8")
    assert 'id="cptfindings"' in html


def _runtime_result(name: str, count: int, metrics: dict | None = None):
    from types import SimpleNamespace

    return SimpleNamespace(tool=name, status="ok", findings=count,
                           duration_sec=2.0, metrics=metrics)


def test_runtime_only_scan_lands_in_runtime_index(tmp_path: Path):
    """A runtime-only run (lighthouse/axe-core) records its snapshot in
    runtime-index.json + runtime-history/ — the static scan-index (the
    findings dashboard's data source) must not be touched."""
    from polycheck.history import load_index, snapshot_history

    (tmp_path / "index.html").write_text("<html></html>", encoding="utf-8")
    snapshot_history(tmp_path, [], [_fake_result("ruff", "ok", 0)], None,
                     profile="default", repo="py")
    static_before = load_index(tmp_path)

    snapshot_history(tmp_path, [], [_runtime_result("lighthouse", 4)], None,
                     profile="deep", repo="py")

    assert load_index(tmp_path) == static_before          # static untouched
    runtime = json.loads((tmp_path / "runtime-index.json").read_text())
    assert len(runtime) == 1 and runtime[0]["lane"] == "runtime"
    assert runtime[0]["tools"][0]["name"] == "lighthouse"
    snap = json.loads(
        (tmp_path / runtime[0]["file"]).read_text(encoding="utf-8"))
    assert snap["tools"][0]["name"] == "lighthouse"


def test_runtime_page_lists_runtime_scans(tmp_path: Path):
    from polycheck.dashboard import generate_runtime_page
    from polycheck.history import snapshot_history

    snapshot_history(tmp_path, [], [_runtime_result(
        "lighthouse", 4, {"score_performance": 1, "score_accessibility": 0.86,
                          "score_best-practices": 1, "score_seo": 0.9})],
        None, profile="deep", repo="py")
    out = generate_runtime_page(tmp_path, project="py")
    html = out.read_text(encoding="utf-8")
    assert "Lighthouse" in html
    assert "perf 1 · a11y 0.86 · bp 1 · seo 0.9" in html
    assert "runtime-history" in html or "4 findings" in html


def test_runtime_page_empty_state(tmp_path: Path):
    from polycheck.dashboard import generate_runtime_page

    html = generate_runtime_page(tmp_path, project="py").read_text(
        encoding="utf-8")
    assert "no runtime results recorded" in html


def _js_blocks(html: str) -> list:
    """Executable <script> blocks of a generated page — JSON payload
    blocks (type=application/json) are data, not JavaScript."""
    from html.parser import HTMLParser

    class _P(HTMLParser):
        def __init__(self):
            super().__init__()
            self.blocks = []
            self.cur = None
            self.kind = None

        def handle_starttag(self, tag, attrs):
            if tag == "script":
                self.kind = dict(attrs).get("type", "js")
                self.cur = []

        def handle_endtag(self, tag):
            if tag == "script" and self.cur is not None:
                if self.kind == "js":
                    self.blocks.append("".join(self.cur))
                self.cur = None

        def handle_data(self, data):
            if self.cur is not None:
                self.cur.append(data)

    p = _P()
    p.feed(html)
    return p.blocks


def test_generated_lane_pages_ship_valid_javascript(tmp_path: Path):
    """Every generated page's real JS must parse — the history split
    once lost the dashboard's system-card JS entirely and shipped an
    invalid template; a syntax-level guard makes that class of loss
    impossible to miss (node --check per lane page)."""
    import shutil
    import subprocess

    from polycheck.dashboard import (
        generate_dashboard,
        generate_projects_index,
        generate_runtime_page,
    )
    from polycheck.history import snapshot_history
    from polycheck.review import save_review
    from polycheck.review_page import generate_review_page

    if not shutil.which("node"):
        pytest.skip("node not on PATH")
    report_dir = tmp_path / "proj"
    report_dir.mkdir()
    (report_dir / "app.py").write_text("x = 1\n" * 120, encoding="utf-8")
    (report_dir / "index.html").write_text("<h1>demo</h1>", encoding="utf-8")
    snapshot_history(report_dir, [], [_fake_result("ruff", "ok", 0)], None,
                     "default", repo="py", repo_path=str(report_dir))
    snapshot_history(report_dir, [], [_runtime_result(
        "lighthouse", 4, {"score_performance": 1})], None,
        profile="deep", repo="py")
    save_review(report_dir, {"model": "m", "status": "ok", "parse_ok": True,
                             "mode": "dive", "files_read": 2,
                             "suggestions": [
                                 {"category": "docs", "title": "t",
                                  "detail": "d", "priority": "low"}]})
    pages = {
        "dashboard": generate_dashboard(report_dir, project="py"),
        "review": generate_review_page(report_dir, project="py"),
        "runtime": generate_runtime_page(report_dir, project="py"),
        "projects-index": generate_projects_index(tmp_path),
    }
    for name, path in pages.items():
        assert path is not None, name
        blocks = _js_blocks(path.read_text(encoding="utf-8"))
        assert blocks, f"{name}: no executable JS found"
        js_file = path.parent / f".{name}-jscheck.js"
        js_file.write_text("\n;\n".join(blocks), encoding="utf-8")
        proc = subprocess.run(["node", "--check", str(js_file)],
                              capture_output=True, text=True)
        js_file.unlink()
        assert proc.returncode == 0, f"{name}: invalid JS — {proc.stderr[:300]}"


def test_runtime_delta_compares_against_previous_runtime_scan(tmp_path: Path):
    """The runtime lane's delta runs against the previous RUNTIME scan,
    never against the static index (bug found independently by two
    bake-off models on 2026-12-21)."""
    from polycheck.history import load_runtime_index, snapshot_history

    # static scan: finding A
    snapshot_history(tmp_path, [_finding("ruff", "F401")],
                     [_fake_result("ruff", "ok", 1)], None,
                     "default", repo="py", repo_path=str(tmp_path))
    # runtime scan 1: finding B (lighthouse)
    snapshot_history(tmp_path, [_finding("lighthouse", "select-name")],
                     [_runtime_result("lighthouse", 1)], None,
                     "deep", repo="py")
    # runtime scan 2: finding B again — identical fingerprint
    snapshot_history(tmp_path, [_finding("lighthouse", "select-name")],
                     [_runtime_result("lighthouse", 1)], None,
                     "deep", repo="py")

    runtime = load_runtime_index(tmp_path)
    second = runtime[-1]
    assert second["new"] == 0, (
        f"runtime delta must compare against the previous runtime scan, "
        f"got new={second['new']} (compared against the static index)")
    assert second["fixed"] == 0


def test_projects_index_carries_the_system_card(tmp_path: Path):
    """The projects hub is the serve-mode entry page — the System card
    (resources, model, SonarQube readiness) belongs here too, and its
    JS degrades honestly on a static open."""
    from polycheck.dashboard import generate_projects_index

    d = tmp_path / "proj"
    d.mkdir()
    snapshot_history(d, [], [], None, repo="proj")
    index_page = generate_projects_index(tmp_path)
    assert index_page is not None
    html = index_page.read_text(encoding="utf-8")
    assert 'id="syscard"' in html
    assert "refreshSystem" in html
    assert ".syscard{" in html  # the system CSS travels with the card


def test_dashboard_links_the_run_log_when_it_exists(tmp_path: Path):
    """A persisted run log gets a Download link in the copybar — static
    pages can link the sibling file, so tool errors/warnings stay
    debuggable without the server. No log → no dead link."""
    from polycheck.dashboard import generate_dashboard

    d = tmp_path / "proj"
    d.mkdir()
    snapshot_history(d, [], [], None, repo="proj")
    generate_dashboard(d, project="proj")
    html = (d / "dashboard.html").read_text(encoding="utf-8")
    assert "run-latest.log" not in html
    (d / "run-latest.log").write_text("planned: ruff\n✗ mypy — error\n",
                                      encoding="utf-8")
    generate_dashboard(d, project="proj")
    html = (d / "dashboard.html").read_text(encoding="utf-8")
    assert 'href="run-latest.log"' in html
    assert "Download run log" in html


def test_new_scan_form_offers_default_and_deep_only(tmp_path: Path):
    """The New scan form onboards a project — first-pass profiles only.
    The pr gate is a Day-2 re-scan concern (Rescan keeps the recorded
    profile; CLI for pre-push), not an onboarding option."""
    from polycheck.dashboard import generate_projects_index

    d = tmp_path / "proj"
    d.mkdir()
    snapshot_history(d, [], [], None, repo="proj")
    index_page = generate_projects_index(tmp_path)
    assert index_page is not None
    html = index_page.read_text(encoding="utf-8")
    assert 'value="pr"' not in html
    assert 'value="deep"' in html and 'value="default"' in html


def test_rescan_offers_profile_choice(tmp_path: Path):
    """Rescan repeats the recorded profile by default — but the user can
    pick another one (deep after a default onboarding, pr for the
    Day-2 gate) right at the button."""
    from polycheck.dashboard import generate_dashboard

    d = tmp_path / "proj"
    d.mkdir()
    snapshot_history(d, [], [], None, repo="proj", repo_path="src",
                     profile="default")
    generate_dashboard(d, project="proj")
    html = (d / "dashboard.html").read_text(encoding="utf-8")
    assert 'id="rescanprofile"' in html
    assert 'value="default" selected' in html
    assert 'value="deep"' in html and 'value="pr"' in html
    assert "rescanprofile" in html.replace('id="rescanprofile"', "", 1)
    # the click handler reads the picker, falling back to the recorded profile
    assert "|| {}).value || PC.profile" in html


def test_next_action_box_is_loop_aware(tmp_path: Path):
    """The next-action box is the dashboard's coach: it names the stage
    in the daily loop (triage → fix → rescan) and the rhythm
    (default daily · deep periodic · pr before push)."""
    from polycheck.dashboard import generate_dashboard
    from polycheck.runner import save_baseline

    d = tmp_path / "proj"
    d.mkdir()
    f1 = _finding("ruff", "F401")
    f2 = _finding("ruff", "E501", line=2)
    snapshot_history(d, [f1, f2], [_fake_result("ruff", count=2)],
                     None, repo="proj", repo_path="src")
    generate_dashboard(d, project="proj")
    html = (d / "dashboard.html").read_text(encoding="utf-8")
    assert "TRIAGE" in html and "baseline" in html.lower()

    save_baseline(d, [f1, f2])  # every current finding baselined
    generate_dashboard(d, project="proj")
    html = (d / "dashboard.html").read_text(encoding="utf-8")
    assert "FIX" in html and "rescan reports only" in html

    snapshot_history(d, [f1], [_fake_result("ruff", count=1)],
                     None, repo="proj")  # nothing new → fixed
    generate_dashboard(d, project="proj")
    html = (d / "dashboard.html").read_text(encoding="utf-8")
    assert "RESCAN" in html

    snapshot_history(d, [], [], None, repo="proj")  # clean
    generate_dashboard(d, project="proj")
    html = (d / "dashboard.html").read_text(encoding="utf-8")
    assert "deep is the periodic full-depth pass" in html  # the rhythm is stated on clean


def test_projects_hub_states_the_rhythm(tmp_path: Path):
    from polycheck.dashboard import generate_projects_index

    d = tmp_path / "proj"
    d.mkdir()
    snapshot_history(d, [], [], None, repo="proj")
    index_page = generate_projects_index(tmp_path)
    assert index_page is not None
    html = index_page.read_text(encoding="utf-8")
    assert "pr gates every push" in html


def test_snapshot_records_elapsed_and_dashboard_shows_it(tmp_path: Path):
    """Total wall time per scan: recorded in the index entry, humanized
    in the history rows (s → m:ss → h:mm:ss → d h:mm) and the
    stateline. Live views format client-side (fmtElapsed)."""
    from polycheck.dashboard import _fmt_duration, generate_dashboard
    from polycheck.history import load_index, snapshot_history

    assert _fmt_duration(42) == "0:42"
    assert _fmt_duration(252.4) == "4:12"
    assert _fmt_duration(3725) == "1:02:05"
    assert _fmt_duration(90061) == "1d 1:01"

    d = tmp_path / "proj"
    d.mkdir()
    snapshot_history(d, [], [], None, repo="proj", elapsed_sec=252.4)
    entry = load_index(d)[-1]
    assert entry["elapsed_sec"] == pytest.approx(252.4)

    generate_dashboard(d, project="proj")
    html = (d / "dashboard.html").read_text(encoding="utf-8")
    assert "4:12" in html          # history row shows the duration
    assert "took 4:12" in html     # stateline
    assert "fmtElapsed" in html    # live view formats client-side


def test_hub_live_progress_shows_elapsed(tmp_path: Path):
    from polycheck.dashboard import generate_projects_index

    d = tmp_path / "proj"
    d.mkdir()
    snapshot_history(d, [], [], None, repo="proj")
    index_page = generate_projects_index(tmp_path)
    assert index_page is not None
    html = index_page.read_text(encoding="utf-8")
    assert "fmtElapsed" in html


def test_all_pages_carry_the_polycheck_favicon(tmp_path: Path):
    """The amber brand square is the favicon — inline SVG, no extra
    file request, on every generated page (also static ones)."""
    from polycheck.dashboard import (
        generate_dashboard,
        generate_projects_index,
        generate_runtime_page,
    )
    from polycheck.review_page import generate_review_page

    d = tmp_path / "proj"
    d.mkdir()
    snapshot_history(d, [], [], None, repo="proj", repo_path="src")
    pages = {
        "dashboard": generate_dashboard(d, project="proj"),
        "review": generate_review_page(d),
        "runtime": generate_runtime_page(d),
        "index": generate_projects_index(tmp_path),
    }
    for name, path in pages.items():
        assert path is not None, name
        html = path.read_text(encoding="utf-8")
        assert "data:image/svg+xml" in html, f"{name} lacks the favicon"
        assert 'href="data:,"' not in html, f"{name} kept the empty icon"


def test_tool_row_surfaces_error_text(tmp_path: Path):
    """An errored tool's reason must reach the dashboard's tool table —
    the field finding: eslint showed `error` with an empty message
    because the row read only ToolResult.message, never .error."""
    from types import SimpleNamespace

    from polycheck.history import _tool_row

    row = _tool_row(SimpleNamespace(
        tool="eslint", status="error", findings=0, duration_sec=0.5,
        message="", error="RuntimeError: eslint exited 2 — legacy config"))
    assert "legacy config" in row["message"]


def test_dashboard_shows_tool_hints_on_ok_rows(tmp_path: Path):
    """Adapter hints (e.g. cspell's missing-config note) render even on
    an OK tool row — the hint is the actionable part, not an error."""
    from types import SimpleNamespace

    from polycheck.dashboard import generate_dashboard
    from polycheck.history import snapshot_history

    d = tmp_path / "proj"
    d.mkdir()
    ok = SimpleNamespace(tool="cspell", status="ok", finding_count=1500,
                         duration_sec=3.0, message="no cspell.json — add one")
    snapshot_history(d, [], [ok], None, repo="proj")
    generate_dashboard(d, project="proj")
    html = (d / "dashboard.html").read_text(encoding="utf-8")
    assert '<div class="treason">no cspell.json — add one</div>' in html


def test_runtime_planned_run_never_pollutes_static_history(tmp_path: Path):
    """A runtime-button run whose tools ended up not-applicable produced
    a 0-tool snapshot into the STATIC lane (field bug: the ionic-vue
    dashboard showed a ghost clean scan). The planned tool set decides
    the lane — even when nothing ran."""
    from polycheck.history import load_index, load_runtime_index, snapshot_history

    d = tmp_path / "proj"
    d.mkdir()
    snapshot_history(d, [], [], None, repo="proj")  # real baseline scan

    entry = snapshot_history(
        d, [], [], {"profile": "deep", "candidates": 0, "ran": 0,
                    "tools": []},
        repo="proj", repo_path="src", profile="deep",
        planned_tools=["lighthouse", "axe-core"])

    assert entry is not None  # runtime lane writes its own snapshot
    assert entry["lane"] == "runtime"
    assert load_runtime_index(d)[-1]["ts"] == entry["ts"]
    # the static index is untouched by the runtime attempt
    assert len(load_index(d)) == 1


def test_empty_scan_without_plan_skips_snapshot(tmp_path: Path):
    """A scan whose plan was EMPTY (zero candidate tools) writes no
    snapshot at all — an empty findings entry is a ghost, not history."""
    from polycheck.history import load_index, snapshot_history

    d = tmp_path / "proj"
    d.mkdir()
    snapshot_history(d, [], [], None, repo="proj")
    before = len(load_index(d))

    out = snapshot_history(
        d, [], [], {"profile": "default", "candidates": 0, "ran": 0,
                    "tools": []},
        repo="proj")

    assert out is None
    assert len(load_index(d)) == before


def test_review_mode_selector_is_mutually_exclusive(tmp_path: Path):
    """Deep dive and bundle mode are one choice, not two independent
    checkboxes (field finding: both selectable at once)."""
    from polycheck.history import snapshot_history
    from polycheck.review_page import generate_review_page

    d = tmp_path / "proj"
    d.mkdir()
    snapshot_history(d, [], [], None, repo="proj", repo_path="src")
    html = generate_review_page(d).read_text(encoding="utf-8")
    assert '<input type="radio" name="rvmode" id="rvdive" checked>' in html
    assert '<input type="radio" name="rvmode" id="rvbundle">' in html
    # the submit handler still keys on the bundle radio
    assert 'document.getElementById("rvbundle").checked' in html
    # the submit handler still keys on the bundle radio
    assert 'document.getElementById("rvbundle").checked' in html


def test_fixed_state_requires_net_progress(tmp_path: Path):
    """'fixed' means the previous problems GONE — not merely 'nothing
    new'. Two scans with identical findings (new=0, fixed=0) must stay
    'findings open', not show a fake fixed state."""
    from conftest import make_finding

    from polycheck.history import compute_state

    d = tmp_path / "proj"
    d.mkdir()
    f1 = make_finding("F401", file="a.py", tool="ruff")
    f2 = make_finding("E501", file="b.py", tool="ruff")
    snapshot_history(d, [f1, f2], [], None, repo="proj")
    snap2_entry = snapshot_history(d, [f1, f2], [], None, repo="proj")
    assert snap2_entry is not None  # a second snapshot on the same day
    snap2 = __import__("json").loads(
        (d / snap2_entry["file"]).read_text(encoding="utf-8"))
    index = __import__("json").loads(
        (d / "scan-index.json").read_text(encoding="utf-8"))

    state = compute_state(d, snap2, index)
    assert state["state"] == "findings open"


def test_findings_dashboard_carries_no_review_page_css(tmp_path: Path):
    """The lanes split moved the review UI to review.html — the
    findings dashboard kept drifted copies of review-only CSS (rvbar,
    rvraw, rvin, rcat, rvrun/rvload ids). The teaser needs rvitem, the
    rest must live on the review page only."""
    import re

    from polycheck.dashboard import generate_dashboard

    project = tmp_path / "proj"
    snapshot_history(project, [_finding("ruff", "F401")],
                     [_fake_result("ruff")], None, "default", repo="web",
                     repo_path=str(tmp_path))
    html = generate_dashboard(project, project="proj").read_text(
        encoding="utf-8")
    css = "".join(re.findall(r"<style>(.*?)</style>", html, re.S))
    for dead in ("rvbar", "rvbarfill", "rvraw", "rvin", "rcat", "rvbusy",
                 "#rvrun", "#rvload"):
        assert dead not in css, f"dead review css: {dead}"
    assert ".rvitem" in css  # the teaser's items stay


def test_dashboard_groups_the_npm_audit_flood(tmp_path: Path):
    """The markdown report groups npm-audit advisories by package+range
    (a 500-row flood reads as ~10 groups) — the findings dashboard gets
    the same grouped section, once, with the fix command."""
    from polycheck.dashboard import generate_dashboard

    findings = [
        Finding(
            tool="npm-audit", rule=f"GHSA-{i}", severity=Severity.CRITICAL,
            category=Category.SECURITY,
            message=f"tar <=8.0.1: advisory GHSA-{i}", file="tar", line=0,
            column=0, fixable=True,
            fix_command="npm install tar@latest", doc_url=None)
        for i in range(10)
    ] + [make_finding(f"GHSA-9{i}", tool="npm-audit", file="vite",
                      severity=Severity.HIGH,
                      message=f"vite 8.3.0 - 8.3.6: advisory GHSA-9{i}")
         for i in range(2)]
    project = tmp_path / "proj"
    snapshot_history(project, findings, [_fake_result("npm-audit")],
                     None, "default", repo="web", repo_path=str(tmp_path))
    html = generate_dashboard(project, project="proj").read_text(
        encoding="utf-8")
    assert "Dependency vulnerabilities" in html
    # the group section appears once, not per advisory
    assert html.count("Dependency vulnerabilities") == 1
    # grouped rows carry the package and its advisory count
    assert re.search(r"tar.*\b10\b", html) or ">tar<" in html





def test_score_floors_at_zero_under_extreme_density():
    snap = {"total": 100, "by_severity": {"CRITICAL": 10}}
    out = score_from_snapshot(snap, 100)
    assert out["score"] == 0 and out["grade"] == "D"


def test_triviality_cap_never_raises_a_severity_capped_score():
    """Cap order: severity caps first, triviality second — a CRITICAL
    repo below 100 LOC stays D (49), it must not be promoted to B."""
    snap = {"total": 1, "by_severity": {"CRITICAL": 1}}
    out = score_from_snapshot(snap, 50)
    assert out["score"] == 49 and out["grade"] == "D"


def test_prune_history_keeps_the_newest_entries(tmp_path: Path):
    """History grows unboundedly otherwise (field case: 8.1 MB after 9
    deep scans — snapshots are ~2 MB each). prune_history keeps the
    newest N per lane and deletes the dropped snapshots."""
    for _ in range(5):
        snapshot_history(tmp_path, [_finding("ruff", "F401")],
                         [_fake_result("ruff")], None, "default", repo="web")
    pruned = prune_history(tmp_path, keep=2)
    index = load_index(tmp_path)
    assert len(index) == 2
    for entry in index:
        assert (tmp_path / entry["file"]).exists(), entry["file"]
    assert pruned == 3
    # the pruned snapshot files are gone
    kept = {Path(e["file"]).name for e in index}
    for f in (tmp_path / "history").glob("*.json"):
        assert f.name in kept


def test_prune_history_covers_both_lanes_and_page_dirs(tmp_path: Path):
    snapshot_history(
        tmp_path, [_finding("ruff", "F401")], [_fake_result("ruff")], None,
        "default", repo="web", planned_tools=["lighthouse", "axe-core"])
    for _ in range(3):
        snapshot_history(tmp_path, [_finding("ruff", "F401")],
                         [_fake_result("ruff")], None, "default", repo="web")
    pruned = prune_history(tmp_path, keep=1)
    # 3 static (keep 1 → 2 pruned) + 1 runtime (keep 1 → 0 pruned):
    # each lane prunes by its own newest-first order, never eating the
    # other lane's slot
    assert pruned == 2
    assert len(load_runtime_index(tmp_path)) == 1
    # a pruned static snapshot's per-scan page dir goes with it
    static_ts = load_index(tmp_path)[-1]["ts"]
    for page_dir in (tmp_path / "history").glob("*/"):
        assert page_dir.name in (static_ts,)


def test_prune_history_keep_zero_keeps_everything(tmp_path: Path):
    for _ in range(3):
        snapshot_history(tmp_path, [_finding("ruff", "F401")],
                         [_fake_result("ruff")], None, "default", repo="web")
    assert prune_history(tmp_path, keep=0) == 0
    assert len(load_index(tmp_path)) == 3


def test_runtime_page_has_a_stop_control(tmp_path: Path):
    """A runtime scan runs minutes (lighthouse/axe per package) — with
    no cancel control the findings lane's Stop had no runtime twin. The
    runtime page gets the same honest stop: POST /api/stop, button
    visible while a job polls as running."""
    from polycheck.dashboard import generate_runtime_page

    project = tmp_path / "proj"
    snapshot_history(project, [_finding("ruff", "F401")],
                     [_fake_result("ruff")], None, "default", repo="web",
                     repo_path=str(tmp_path))
    html = generate_runtime_page(project, project="proj").read_text(
        encoding="utf-8")
    assert 'id="rtstop"' in html
    assert "/api/stop" in html


def test_dashboard_offers_a_remediation_plan(tmp_path: Path):
    """The fix hints are already in the data (fixable + fix_command) —
    the dashboard turns them into one copyable plan: deduplicated
    commands ordered by severity, each with its finding count."""
    from polycheck.dashboard import generate_dashboard

    def fixable(rule, sev, cmd, file="a.py"):
        return Finding(
            tool="npm-audit", rule=rule, severity=sev,
            category=Category.SECURITY, message=f"advisory {rule}",
            file=file, line=0, column=0, fixable=True,
            fix_command=cmd, doc_url=None)

    project = tmp_path / "proj"
    snapshot_history(
        project,
        [fixable(f"G{i}", Severity.CRITICAL, "npm install tar@latest")
         for i in range(3)]
        + [fixable("G9", Severity.LOW, "npm audit fix")],
        [_fake_result("npm-audit")], None, "default", repo="web",
        repo_path=str(tmp_path))
    html = generate_dashboard(project, project="proj").read_text(
        encoding="utf-8")
    assert 'id="cptremed"' in html
    assert "3 finding(s), worst CRITICAL" in html
    assert "1 finding(s), worst LOW" in html
    # severity order: the CRITICAL group's command comes first
    assert html.index("npm install tar@latest") < html.index("npm audit fix")


def test_runtime_cards_show_only_runtime_findings(tmp_path: Path):
    """A full static scan that included runtime tools keeps its runtime
    results visible on the runtime page — but the card's table must
    show ONLY the runtime tools' findings, not the whole scan's
    coverage rows (live UI check, 2026-12-23: scan 8's card listed
    ~90 coverage LOWs under a 'Lighthouse ok · 2 findings' header)."""
    from polycheck.dashboard import generate_runtime_page

    axe = [make_finding("button-name", file="index.html", tool="axe-core")]
    cov = [make_finding("COV-UNCOVERED", file=f"m{i}.py", tool="coverage",
                        severity=Severity.LOW) for i in range(3)]
    snapshot_history(tmp_path, axe + cov, [_fake_result("axe-core")],
                     None, "deep", repo="web",
                     planned_tools=["lighthouse", "axe-core"])
    html = generate_runtime_page(tmp_path, project="web").read_text(
        encoding="utf-8")
    assert "button-name" in html
    assert "COV-UNCOVERED" not in html, (
        "the runtime card must not embed the static scan's other tools")


def test_projects_index_has_h1_and_header_landmark(tmp_path: Path):
    """axe-core's remaining LOWs on the projects index: no level-one
    heading, content outside landmarks. The wordmark becomes the h1,
    the top strip becomes a header."""
    from polycheck.dashboard import generate_projects_index

    (tmp_path / "proj").mkdir()
    (tmp_path / "proj" / "scan-index.json").write_text(
        json.dumps([{"ts": "1", "repo_path": "/tmp/x", "tools": []}]),
        encoding="utf-8")
    index_path = generate_projects_index(tmp_path)
    assert index_path is not None
    html = index_path.read_text(encoding="utf-8")
    assert "<h1" in html
    assert "<header" in html


def test_grouped_view_covers_all_audit_tools(tmp_path: Path):
    """npm-audit, pip-audit and cargo-audit share the `pkg version: ...`
    message shape — the grouped section covers all three (round 3,
    confirmed). Non-audit tools with a similar shape stay ungrouped."""
    from polycheck.dashboard import generate_dashboard

    def adv(tool, rule, msg, file=None):
        return Finding(tool=tool, rule=rule, severity=Severity.HIGH,
                       category=Category.SECURITY, message=msg,
                       file=file or tool, line=0, column=0,
                       fixable=False, fix_command=None, doc_url=None)

    findings = [
        adv("pip-audit", "GHSA-1", "requests 2.28.0: ReDoS advisory"),
        adv("pip-audit", "GHSA-2", "requests 2.28.0: second advisory"),
        adv("cargo-audit", "RUSTSEC-1", "tokio 1.0: unsound drop"),
        adv("ruff", "E501", "requests 2.28.0: line too long"),
    ]
    project = tmp_path / "proj"
    snapshot_history(project, findings, [_fake_result("pip-audit")],
                     None, "default", repo="web", repo_path=str(tmp_path))
    html = generate_dashboard(project, project="proj").read_text(
        encoding="utf-8")
    assert "Dependency vulnerabilities" in html
    assert "requests" in html and "tokio" in html, (
        "the audit tools' packages group")
    assert html.count("Dependency vulnerabilities") == 1
