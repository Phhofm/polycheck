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
import urllib.request
from pathlib import Path

import pytest

from polycheck.detect import detect
from polycheck.tools import axe_core, lighthouse
from polycheck.tools.coverage import CoverageTool
from polycheck.tools.lighthouse import LighthouseTool
from polycheck.tools.runtime import (
    resolve_runtime_target,
    web_app_packages,
)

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


def _lh_partial(argv: list, cwd: Path | None, repo: Path
                ) -> subprocess.CompletedProcess:
    """The landingpage package fails (rc 1), every other package gets
    the real lighthouse fixture report."""
    if cwd == repo / "landingpage":
        return subprocess.CompletedProcess(argv, 1, "", "Runtime error")
    fixture = json.loads(
        (Path(__file__).parent / "resources" / "lighthouse-fixture.json")
        .read_text(encoding="utf-8"))
    out = next(a for a in argv if a.startswith("--output-path="))
    Path(out.split("=", 1)[1]).write_text(json.dumps(fixture), encoding="utf-8")
    return subprocess.CompletedProcess(argv, 0, "", "")


def _coverage_fake_run(calls: list, argv: list, **kwargs):
    """One coverage CLI invocation: record it, and serve the fixture
    payload when the command is `coverage json`."""
    calls.append((argv, kwargs.get("cwd")))
    if argv[:2] == ["coverage", "json"]:
        out = Path(argv[argv.index("-o") + 1])
        out.write_text(json.dumps(_COV_PAYLOAD), encoding="utf-8")
    return subprocess.CompletedProcess(argv, 0, "", "")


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


def test_lighthouse_partial_failure_keeps_good_packages(tmp_path, monkeypatch):
    """One broken package must not discard the other packages' results:
    the good package's findings survive, the failure becomes its own
    named finding (D1: a failed audit never reads as clean); only when
    EVERY package fails does the run raise."""
    repo = _ionic_like(tmp_path)
    bad = repo / "landingpage"
    bad.mkdir()
    (bad / "index.html").write_text("<h1>x</h1>", encoding="utf-8")
    calls: list[Path | None] = []

    def fake_run(argv, **kwargs):
        calls.append(kwargs.get("cwd"))
        return _lh_partial(argv, kwargs.get("cwd"), repo)

    monkeypatch.setattr(lighthouse.subprocess, "run", fake_run)
    findings = LighthouseTool().run(repo)

    assert len(calls) == 2
    real = [f for f in findings if f.rule != "lighthouse-runtime-error"]
    assert real, "the good package's findings must survive"
    errors = [f for f in findings if f.rule == "lighthouse-runtime-error"]
    assert len(errors) == 1 and "landingpage" in errors[0].message


def test_axe_partial_failure_keeps_good_packages(tmp_path, monkeypatch):
    repo = _ionic_like(tmp_path)
    bad = repo / "landingpage"
    bad.mkdir()
    (bad / "index.html").write_text("<h1>x</h1>", encoding="utf-8")

    def fake_run(argv, **kwargs):
        if kwargs.get("cwd") == repo / "landingpage":
            return subprocess.CompletedProcess(argv, 1, "", "driver crashed")
        return subprocess.CompletedProcess(
            argv, 0, json.dumps(_AXE_PAYLOAD), "")

    monkeypatch.setattr(axe_core.subprocess, "run", fake_run)
    findings = __import__(
        "polycheck.tools.axe_core", fromlist=["AxeCoreTool"]
    ).AxeCoreTool().run(repo)

    assert [f.rule for f in findings if f.rule != "axe-core-runtime-error"] \
        == ["button-name"]
    errors = [f for f in findings if f.rule == "axe-core-runtime-error"]
    assert len(errors) == 1 and "landingpage" in errors[0].message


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


def test_web_app_packages_skips_nested_packages(tmp_path: Path):
    """Capacitor-style repos carry copies of the built app inside
    android/ and ios/ plus subpage dirs (public/privacy) — auditing
    each copy duplicates the real package's findings and multiplies a
    HEAVY run. Only the top-most package per tree counts (the sonarless
    adapter excludes android/ios build outputs for the same reason)."""
    repo = _ionic_like(tmp_path)
    landing = repo / "landingpage"
    landing.mkdir()
    (landing / "package.json").write_text(
        json.dumps({"scripts": {"dev": "astro dev"}}), encoding="utf-8")
    (landing / "index.html").write_text("<h1>x</h1>", encoding="utf-8")
    for nested in ("client/public/privacy",
                   "client/android/app/src/main/assets/public",
                   "client/ios/App/App/public"):
        d = repo / nested
        d.mkdir(parents=True)
        (d / "index.html").write_text("<h1>copy</h1>", encoding="utf-8")
    assert web_app_packages(repo) == [Path("client"), Path("landingpage")]


def test_web_app_packages_needs_a_page_not_just_a_start_script(tmp_path):
    """A NestJS-style API backend has start/build scripts but no page
    to audit — lighthouse against an API is noise. A package counts
    when it HAS a page: its own index.html or a built dist/build one."""
    server = tmp_path / "server"
    server.mkdir()
    (server / "package.json").write_text(
        json.dumps({"scripts": {"start": "nest start",
                                "build": "nest build"}}), encoding="utf-8")
    assert web_app_packages(tmp_path) == []


def test_web_app_packages_built_page_counts_without_scripts(tmp_path: Path):
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<h1>x</h1>", encoding="utf-8")
    (tmp_path / "package.json").write_text("{}", encoding="utf-8")
    assert web_app_packages(tmp_path) == [Path(".")]


def test_audit_server_answers_the_system_probe(tmp_path: Path):
    """The generated pages' system card polls /api/system — against the
    audit server that is a 404 and lighthouse logs 'Browser errors were
    logged to the console' (MEDIUM). The temporary server answers the
    probe with ok:false so the page degrades to its static state."""
    (tmp_path / "index.html").write_text("<h1>x</h1>", encoding="utf-8")
    from urllib.parse import urlsplit

    url, shutdown = resolve_runtime_target(tmp_path, None)
    origin = f"{urlsplit(url).scheme}://{urlsplit(url).netloc}"
    try:
        with urllib.request.urlopen(origin + "/api/system", timeout=5) as resp:
            body = json.loads(resp.read())
        assert body == {"ok": False}
    finally:
        if shutdown:
            shutdown()


# --- serving the built app (runtime URL workflow) -------------------------

def test_resolve_runtime_target_serves_the_built_app(tmp_path: Path):
    """A built app (dist/index.html) is the auditable surface — the
    package root's Vite dev index cannot execute without its dev
    server (field case: ionic-vue-new's lighthouse run died on
    'Runtime error' while serving client/ directly)."""
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<h1>built</h1>", encoding="utf-8")
    url, shutdown = resolve_runtime_target(tmp_path, None)
    try:
        body = urllib.request.urlopen(url, timeout=5).read()
        assert b"built" in body
    finally:
        if shutdown:
            shutdown()


def test_resolve_runtime_target_without_build_serves_the_package(
        tmp_path: Path):
    (tmp_path / "index.html").write_text("<h1>src</h1>", encoding="utf-8")
    url, shutdown = resolve_runtime_target(tmp_path, None)
    try:
        body = urllib.request.urlopen(url, timeout=5).read()
        assert b"src" in body
    finally:
        if shutdown:
            shutdown()


# --- per-project runtime URL ----------------------------------------------

def test_run_runtime_url_flag_reaches_the_adapters(
        tmp_path: Path, monkeypatch):
    """`polycheck run --runtime-url <url>` overrides the config's
    runtime.url so a dashboard-configured app URL reaches the runtime
    adapters without touching the repo's .polycheck.yml."""
    from typer.testing import CliRunner

    from polycheck.cli import app
    from polycheck.finding import Category
    from polycheck.registry import ToolRegistry
    from polycheck.tools.base import Tool

    seen: list[dict] = []

    class _Probe(Tool):
        name = "probe"
        category = Category.LINT
        languages: list = []
        universal = True

        def is_applicable(self, repo):
            return True

        def is_installed(self):
            return True

        def run(self, repo):
            runtime = getattr(self.config, "runtime", None) or {}
            seen.append(dict(runtime))
            return []

    registry = ToolRegistry()
    registry.register(_Probe)
    monkeypatch.setattr("polycheck.cli.default_registry", registry)
    result = CliRunner().invoke(
        app, ["run", str(tmp_path),
              "--runtime-url", "http://127.0.0.1:8173"])
    assert result.exit_code == 0, result.output
    assert seen == [{"url": "http://127.0.0.1:8173"}]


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
        return _coverage_fake_run(calls, argv, **kwargs)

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
    assert metrics["coverage_percent"] == pytest.approx(50.0)
    assert metrics["files_uncovered"] == 2


def test_coverage_not_applicable_reason_names_the_criteria(tmp_path: Path):
    reason = CoverageTool().not_applicable_reason(tmp_path)
    assert reason and "pytest" in reason.lower()
