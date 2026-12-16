"""Tests for the polycheck dashboard CLI command."""
from __future__ import annotations

from pathlib import Path

from typer.testing import CliRunner

from polycheck.cli import app
from polycheck.finding import Finding
from polycheck.verify import verify_tools

runner = CliRunner()


def _seed_project(tmp_path: Path, name: str) -> Path:
    """A real report directory with history, via the actual verifier."""
    proj = tmp_path / name
    proj.mkdir()
    default_registry = __import__("polycheck.registry", fromlist=["default_registry"]).default_registry
    default_registry.discover()
    results = verify_tools(
        tools=["ruff"], include_heavy=False, work_dir=tmp_path / "_work"
    )
    from polycheck.history import snapshot_history

    findings: list[Finding] = []
    snapshot_history(proj, findings, results, None, "default", repo=name)
    return proj


def test_dashboard_command_generates_html(tmp_path: Path):
    proj = _seed_project(tmp_path, "demo")
    result = runner.invoke(app, ["dashboard", str(proj)])
    assert result.exit_code == 0, result.output
    assert (proj / "dashboard.html").exists()
    assert "dashboard written" in result.output


def test_dashboard_command_ingests_report_json(tmp_path: Path, monkeypatch):
    """Pre-0.3.37 report directories (field runs) get ingested on the fly."""
    proj = tmp_path / "legacy"
    proj.mkdir()
    # minimal report.json the ingest can consume
    (proj / "polycheck-report.json").write_text(
        '{"generated_at":"2026-12-16","repo":"legacy",'
        '"summary":{"by_severity":{"MEDIUM":1}},'
        '"tools":[{"name":"ruff","status":"ok","final_count":1,"finding_count":1,"duration_sec":0.1}],'
        '"findings":[{"tool":"ruff","rule":"F401","severity":"MEDIUM",'
        '"file":"app.py","line":1,"column":0,"message":"unused import"}],'
        '"coverage":null}',
        encoding="utf-8",
    )
    result = runner.invoke(app, ["dashboard", str(proj)])
    assert result.exit_code == 0, result.output
    assert "report ingested" in result.output
    assert (proj / "dashboard.html").exists()
    assert (proj / "scan-index.json").exists()


def test_dashboard_projects_root_builds_index(tmp_path: Path):
    _seed_project(tmp_path, "alpha")
    _seed_project(tmp_path, "beta")
    result = runner.invoke(app, ["dashboard", str(tmp_path)])
    assert result.exit_code == 0, result.output
    assert (tmp_path / "index.html").exists()
    assert "projects index written" in result.output


def test_dashboard_on_empty_directory_fails_cleanly(tmp_path: Path):
    result = runner.invoke(app, ["dashboard", str(tmp_path)])
    assert result.exit_code == 2
    assert "no scan history" in result.output
