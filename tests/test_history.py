"""Tests for scan history snapshots, deltas, and the dashboard generator."""
from __future__ import annotations

import json
from pathlib import Path

from polycheck.finding import Category, Finding, Severity
from polycheck.history import (
    delta_fingerprints,
    generate_dashboard,
    generate_projects_index,
    load_index,
    refresh_parent_index,
    snapshot_history,
)


def _finding(tool: str, rule: str, file: str = "app.py", line: int = 1,
             severity: Severity = Severity.MEDIUM) -> Finding:
    return Finding(
        tool=tool, rule=rule, severity=severity, category=Category.LINT,
        message=f"{tool}:{rule}", file=file, line=line, column=0,
        fixable=False, fix_command=None, doc_url=None,
    )


def _fake_result(name: str, status: str = "ok", count: int = 0, duration: float = 1.0):
    class _R:
        pass

    r = _R()
    r.tool = name
    r.status = status
    r.finding_count = count
    r.duration_sec = duration
    return r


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


def test_delta_fingerprints_counts_new_and_fixed():
    prev = ["ruff|F401|app.py|1|0", "mypy|misc|app.py|2|0"]
    curr = ["ruff|F401|app.py|1|0", "ruff|E501|b.py|3|0"]
    new, fixed = delta_fingerprints(curr, prev)
    assert (new, fixed) == (1, 1)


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
    html = out.read_text(encoding="utf-8")
    assert "impeccable" in html and "fiber" in html
    assert "nsbrowse" in html  # the folder-picker button is part of the GUI
    assert (tmp_path / "impeccable" / "dashboard.html").exists()
    assert (tmp_path / "fiber" / "dashboard.html").exists()


def test_refresh_parent_index_picks_up_new_project(tmp_path: Path):
    for name in ("alpha", "beta"):
        proj = tmp_path / name
        proj.mkdir()
        snapshot_history(proj, [_finding("ruff", "F401")],
                         [_fake_result("ruff", "ok", 1)], None, "default")
        generate_dashboard(proj, project=name)
    # a brand-new project appears in the parent index after one refresh
    fresh = tmp_path / "gamma"
    fresh.mkdir()
    snapshot_history(fresh, [_finding("ruff", "F401")],
                     [_fake_result("ruff", "ok", 1)], None, "default")
    generate_dashboard(fresh, project="gamma")
    out = refresh_parent_index(fresh)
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


def test_dashboard_triage_prompt_rescan_and_scan_counter(tmp_path: Path):
    findings = [_finding("ruff", "F401")]
    snapshot_history(tmp_path, findings, [_fake_result("ruff", "ok", 1)],
                     None, "deep", repo="demo", repo_path="/abs/repos/demo")
    snapshot_history(tmp_path, findings, [_fake_result("ruff", "ok", 1)],
                     None, "deep", repo="demo", repo_path="/abs/repos/demo")
    html = generate_dashboard(tmp_path, project="demo").read_text(encoding="utf-8")
    expected_report = str((tmp_path).resolve() / "polycheck-report.json")
    assert expected_report in html   # absolute report path
    assert "Copy triage prompt" in html
    assert "one bug at a time" in html                        # the LLM prompt body
    assert 'id="rescanbtn"' in html
    assert '"repo_path": "/abs/repos/demo"' in html.replace("\\", "\\") or '"repo_path":"/abs/repos/demo"' in html.replace("\\", "")
    assert "Scan #2" in html                                  # the history counter


def test_dashboard_without_repo_path_hides_rescan(tmp_path: Path):
    snapshot_history(tmp_path, [_finding("ruff", "F401")],
                     [_fake_result("ruff", "ok", 1)], None, "default")
    html = generate_dashboard(tmp_path, project="demo").read_text(encoding="utf-8")
    assert 'id="rescanbtn"' not in html  # old snapshots without repo_path: no dead button
