"""Monorepo discovery for the deep-profile runtime + coverage adapters.

Field failure (ionic-vue-new deep scan, 2026-12-22): of the four
DEEP_ONLY_TOOLS only lychee appeared — lighthouse/axe-core were dropped
before candidacy (web-app detection probes the repo root only; the app
lives in client/) and coverage never candidates on a no-Python repo,
while its applicability probe crashes outright on a repo without a root
pyproject.toml (the guarded call then silently drops the tool — no row,
no reason).
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from polycheck.detect import detect
from polycheck.tools import axe_core, lighthouse
from polycheck.tools.coverage import CoverageTool
from polycheck.tools.lighthouse import LighthouseTool
from polycheck.tools.runtime import web_app_packages

_AXE_PAYLOAD = [
    {"url": "http://127.0.0.1:1/index.html",
     "violations": [{"id": "button-name", "impact": "critical",
                     "help": "Buttons must have discernible text",
                     "helpUrl": "https://example.com/x",
                     "nodes": [{"html": "<button></button>",
                                "target": ["button"],
                                "failureSummary": "fix any"}]}],
     "passes": [], "inapplicable": []}]

_COV_PAYLOAD = {
    "totals": {"num_statements": 10, "covered_lines": 5,
               "percent_covered": 50.0},
    "files": {"mod.py": {"summary": {
        "missing_lines": 5, "num_statements": 10,
        "covered_lines": 5, "percent_covered": 50.0},
        "missing_lines": [1]}}}


def _ionic_like(tmp_path: Path) -> Path:
    """Root is tooling-only (no web surface); the app lives in client/."""
    (tmp_path / "package.json").write_text(
        json.dumps({"scripts": {"check": "tsc"}}), encoding="utf-8")
    client = tmp_path / "client"
    client.mkdir()
    (client / "package.json").write_text(
        json.dumps({"scripts": {"dev": "vite", "build": "vite build"}}),
        encoding="utf-8")
    (client / "index.html").write_text("<h1>x</h1>", encoding="utf-8")
    return tmp_path


# --- detection + applicability -------------------------------------------

def test_detect_web_language_from_subpackage(tmp_path: Path):
    _ionic_like(tmp_path)
    assert "web" in {lang.slug for lang in detect(tmp_path)}


def test_web_app_packages_lists_subpackage_not_root(tmp_path: Path):
    _ionic_like(tmp_path)
    assert web_app_packages(tmp_path) == [Path("client")]


def test_web_app_packages_root_when_root_is_the_app(tmp_path: Path):
    (tmp_path / "index.html").write_text("<h1>x</h1>", encoding="utf-8")
    assert web_app_packages(tmp_path) == [Path(".")]


def test_lighthouse_applicable_per_subpackage(tmp_path: Path):
    tool = LighthouseTool()
    assert tool.is_applicable(_ionic_like(tmp_path)) is True


def test_axe_applicable_per_subpackage(tmp_path: Path):
    from polycheck.tools.axe_core import AxeCoreTool

    assert AxeCoreTool().is_applicable(_ionic_like(tmp_path)) is True


def test_not_applicable_tools_state_a_reason(tmp_path: Path):
    (tmp_path / "package.json").write_text(
        json.dumps({"scripts": {"check": "tsc"}}), encoding="utf-8")
    reason = LighthouseTool().not_applicable_reason(tmp_path)
    assert reason, "a non-web repo must get an honest not-applicable reason"


# --- execution per subpackage --------------------------------------------

def test_lighthouse_runs_each_web_package(tmp_path: Path, monkeypatch):
    repo = _ionic_like(tmp_path)
    admin = repo / "admin"
    admin.mkdir()
    (admin / "index.html").write_text("<h1>x</h1>", encoding="utf-8")
    fixture = json.loads(
        (Path(__file__).parent / "resources" / "lighthouse-fixture.json")
        .read_text(encoding="utf-8"))
    calls: list[tuple[list, Path | None]] = []

    def fake_run(argv, **kwargs):
        calls.append((argv, kwargs.get("cwd")))
        out = next(a for a in argv if a.startswith("--output-path="))
        Path(out.split("=", 1)[1]).write_text(
            json.dumps(fixture), encoding="utf-8")
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(lighthouse.subprocess, "run", fake_run)
    findings = LighthouseTool().run(repo)

    assert len(calls) == 2, f"one lighthouse run per web package: {calls}"
    assert {cwd for _, cwd in calls} == {repo / "client", repo / "admin"}
    assert findings, "the fixture's failed audits must still be reported"


def test_axe_runs_each_web_package(tmp_path: Path, monkeypatch):
    from polycheck.tools.axe_core import AxeCoreTool

    repo = _ionic_like(tmp_path)
    calls: list[tuple[list, Path | None]] = []

    def fake_run(argv, **kwargs):
        calls.append((argv, kwargs.get("cwd")))
        return subprocess.CompletedProcess(
            argv, 0, json.dumps(_AXE_PAYLOAD), "")

    monkeypatch.setattr(axe_core.subprocess, "run", fake_run)
    findings = AxeCoreTool().run(repo)

    assert len(calls) == 1, f"one axe run for the one web package: {calls}"
    assert calls[0][1] == repo / "client"
    assert [f.rule for f in findings] == ["button-name"]


def test_runtime_url_config_runs_once_not_per_package(
        tmp_path: Path, monkeypatch):
    """An explicitly configured URL names the app to audit: one run, not
    one per discovered package hitting the same URL."""
    from polycheck.config import Config

    repo = _ionic_like(tmp_path)
    admin = repo / "admin"
    admin.mkdir()
    (admin / "index.html").write_text("<h1>x</h1>", encoding="utf-8")
    calls: list[list] = []

    def fake_run(argv, **kwargs):
        calls.append(argv)
        out = next(a for a in argv if a.startswith("--output-path="))
        Path(out.split("=", 1)[1]).write_text(
            json.dumps({"categories": {}, "audits": {}}), encoding="utf-8")
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(lighthouse.subprocess, "run", fake_run)
    LighthouseTool(config=Config(runtime={"url": "http://127.0.0.1:9999"})).run(
        repo)

    assert len(calls) == 1, "configured URL audits one target, not N copies"


# --- coverage: universal candidacy + subpackage discovery -----------------

def test_coverage_is_a_universal_candidate():
    """The coverage row must appear in deep scans of every repo — a
    no-Python repo gets an honest not-applicable, never silence."""
    assert CoverageTool.universal is True


def test_coverage_applicability_survives_missing_root_pyproject(
        tmp_path: Path):
    (tmp_path / "main.py").write_text("x = 1\n", encoding="utf-8")
    # raised FileNotFoundError before the fix (the `or` short-circuit
    # still read pyproject.toml) and the guard silently dropped the tool
    assert CoverageTool().is_applicable(tmp_path) is False


def test_coverage_discovers_python_subpackage(tmp_path: Path):
    (tmp_path / "package.json").write_text("{}", encoding="utf-8")
    server = tmp_path / "server"
    server.mkdir()
    (server / "pyproject.toml").write_text(
        "[tool.pytest.ini_options]\n", encoding="utf-8")
    (server / "tests").mkdir()
    assert CoverageTool().is_applicable(tmp_path) is True


def test_coverage_runs_each_python_package(tmp_path: Path, monkeypatch):
    repo = tmp_path
    for pkg in ("server", "tools"):
        pkg_dir = repo / pkg
        (pkg_dir / "tests").mkdir(parents=True)
        (pkg_dir / "pyproject.toml").write_text(
            "[tool.pytest.ini_options]\n", encoding="utf-8")
        (pkg_dir / "mod.py").write_text(
            "def f():\n    return 1\n", encoding="utf-8")
    calls: list[tuple[list, Path | None]] = []

    def fake_run(argv, **kwargs):
        calls.append((argv, kwargs.get("cwd")))
        if argv[:2] == ["coverage", "json"]:
            out = Path(argv[argv.index("-o") + 1])
            out.write_text(json.dumps(_COV_PAYLOAD), encoding="utf-8")
            return subprocess.CompletedProcess(argv, 0, "", "")
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr("polycheck.tools.coverage.subprocess.run", fake_run)
    tool = CoverageTool()
    findings = tool.run(repo)

    suite_cwds = {cwd for argv, cwd in calls if argv[:2] == ["coverage", "run"]}
    assert suite_cwds == {repo / "server", repo / "tools"}, (
        f"one suite run per python package: {calls}")
    files = {f.file for f in findings}
    assert files == {"server/mod.py", "tools/mod.py"}, (
        "per-package findings must carry the subpackage prefix")
    metrics = tool.scan_metrics or {}
    assert metrics["coverage_percent"] == 50.0
    assert metrics["files_uncovered"] == 2


def test_coverage_not_applicable_reason_names_the_criteria(tmp_path: Path):
    reason = CoverageTool().not_applicable_reason(tmp_path)
    assert reason and "pytest" in reason.lower()
