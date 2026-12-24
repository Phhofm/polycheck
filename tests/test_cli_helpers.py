"""Tests for the _exit_code and _missing_tools helpers in the CLI."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from conftest import expect_exit_code, make_finding

from polycheck.finding import Category, Finding, Severity
from polycheck.registry import ToolRegistry
from polycheck.tools.base import Tool


def _f(severity: Severity, tool: str = "t", rule: str = "r") -> Finding:
    return make_finding(rule, severity=severity, tool=tool, file="x", message="x")


def test_exit_code_no_findings():
    from polycheck.cli import _exit_code
    assert _exit_code([], "MEDIUM") == 0


@pytest.mark.parametrize(
    ("severities", "expected"),
    [
        ((Severity.INFO, Severity.LOW), 0),
        ((Severity.LOW, Severity.MEDIUM), 1),
        ((Severity.LOW, Severity.CRITICAL), 1),
    ],
)
def test_exit_code_threshold(severities, expected):
    expect_exit_code([_f(s) for s in severities], "MEDIUM", expected)


def test_exit_code_unknown_threshold_is_permissive():
    """An unknown --fail-on value should not crash the CLI; treat as 'never fail'."""
    from polycheck.cli import _exit_code
    findings = [_f(Severity.CRITICAL)]
    assert _exit_code(findings, "BOGUS") == 0


def test_missing_tools_filters_universal_on_empty_repo(tmp_path: Path, monkeypatch):
    """A universal tool whose binary is missing should be listed, but
    only when the repo has *some* content (otherwise gitleaks on an
    empty dir is just noise).
    """
    reg = ToolRegistry()

    class _MissingUniversal(Tool):
        name = "missing-universal"
        category = Category.LINT
        languages = []
        universal = True

        def is_applicable(self, repo):
            return True

        def is_installed(self):
            return False

        def run(self, repo):
            return []

    reg.register(_MissingUniversal)
    monkeypatch.setattr("polycheck.cli.default_registry", reg)

    from polycheck.cli import _missing_tools

    # Truly empty repo → no missing tools listed (no languages detected).
    assert _missing_tools(tmp_path, only=None, exclude=set()) == []


def test_missing_tools_only_reports_applicable_language_tools(tmp_path: Path, monkeypatch):
    reg = ToolRegistry()

    class _MissingPython(Tool):
        name = "missing-python"
        category = Category.LINT
        languages = ["python"]

        def is_applicable(self, repo):
            return True

        def is_installed(self):
            return False

        def run(self, repo):
            return []

    class _MissingGo(Tool):
        name = "missing-go"
        category = Category.LINT
        languages = ["go"]

        def is_applicable(self, repo):
            return True

        def is_installed(self):
            return False

        def run(self, repo):
            return []

    reg.register(_MissingPython)
    reg.register(_MissingGo)
    monkeypatch.setattr("polycheck.cli.default_registry", reg)

    (tmp_path / "pyproject.toml").write_text("[project]\nname='x'\n")

    from polycheck.cli import _missing_tools

    missing = _missing_tools(tmp_path, only=None, exclude=set())
    assert [cls.name for cls in missing] == ["missing-python"]


def test_doctor_exits_zero_by_default_when_tools_missing(monkeypatch):
    from typer.testing import CliRunner

    from polycheck.cli import app

    reg = ToolRegistry()

    class _MissingPython(Tool):
        name = "missing-python"
        category = Category.LINT
        languages = ["python"]

        def is_applicable(self, repo):
            return True

        def is_installed(self):
            return False

        def run(self, repo):
            return []

    reg.register(_MissingPython)
    monkeypatch.setattr("polycheck.cli.default_registry", reg)

    result = CliRunner().invoke(app, ["doctor"])
    assert result.exit_code == 0
    assert "missing-python" in result.output


def test_doctor_fail_on_missing_exits_one(monkeypatch):
    from typer.testing import CliRunner

    from polycheck.cli import app

    reg = ToolRegistry()

    class _MissingPython(Tool):
        name = "missing-python"
        category = Category.LINT
        languages = ["python"]

        def is_applicable(self, repo):
            return True

        def is_installed(self):
            return False

        def run(self, repo):
            return []

    reg.register(_MissingPython)
    monkeypatch.setattr("polycheck.cli.default_registry", reg)

    result = CliRunner().invoke(app, ["doctor", "--fail-on-missing"])
    assert result.exit_code == 1
    assert "missing-python" in result.output


def _setup_registry(monkeypatch):
    reg = ToolRegistry()

    class _Ready(Tool):
        name = "ready-tool"
        category = Category.LINT
        languages = []

        def is_applicable(self, repo):
            return True

        def is_installed(self):
            return True

        def run(self, repo):
            return []

    class _Missing(Tool):
        name = "missing-tool"
        category = Category.LINT
        languages = []

        def is_applicable(self, repo):
            return True

        def is_installed(self):
            return False

        def run(self, repo):
            return []

    reg.register(_Ready)
    reg.register(_Missing)
    monkeypatch.setattr("polycheck.cli.default_registry", reg)


def test_setup_composes_readiness_and_project_init(tmp_path: Path,
                                                   monkeypatch):
    """One command on a fresh machine: the doctor's readiness summary,
    the missing tools' install commands as NEXT STEPS (never executed),
    then the project-scope init writes."""
    _setup_registry(monkeypatch)
    from typer.testing import CliRunner

    from polycheck.cli import app

    result = CliRunner().invoke(app, ["setup", str(tmp_path), "--yes"])
    assert result.exit_code == 0, result.output
    assert "missing-tool" in result.output, result.output
    assert "1/2" in result.output, result.output
    assert (tmp_path / ".kilo" / "commands" / "polycheck.md").exists(), (
        "setup must compose the project-scope init writes")


def test_setup_never_runs_package_managers(tmp_path: Path, monkeypatch):
    """The consent split: setup composes doctor's READ-ONLY plan and
    init's file writes — package-manager installs stay with the user
    (the remote-script class is printed for the human, never piped)."""
    _setup_registry(monkeypatch)
    from typer.testing import CliRunner

    from polycheck.cli import app

    ran: list = []
    real_run = subprocess.run

    def _recording_run(argv, **kwargs):
        ran.append(argv)
        return real_run(argv, **kwargs)

    monkeypatch.setattr(subprocess, "run", _recording_run)
    result = CliRunner().invoke(app, ["setup", str(tmp_path), "--yes"])
    assert result.exit_code == 0, result.output
    assert not any(
        argv and isinstance(argv, list) and argv[0] in ("pipx", "pip", "npm")
        for argv in ran), ran


def test_runtime_audit_artifacts_refresh_before_the_run(tmp_path: Path,
                                                        monkeypatch):
    """The runtime lane audits the BUILT app — for a self-scan that is
    the repo-root index.html a past run generated. A stale artifact
    would audit last month's UI code (field case: the a11y findings
    recurred until the artifact was regenerated by hand). The pre-run
    refresh regenerates an EXISTING artifact with the current
    generator; it never creates one."""
    from polycheck.cli import _refresh_runtime_audit_artifacts

    stale = tmp_path / "index.html"
    stale.write_text("<html><body>stale</body></html>", encoding="utf-8")
    # a project with scan history: the generator has something to list
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "scan-index.json").write_text(
        json.dumps([{"ts": "1", "repo_path": "/tmp/x", "tools": []}]),
        encoding="utf-8")
    _refresh_runtime_audit_artifacts(tmp_path)
    assert "stale" not in stale.read_text(encoding="utf-8"), (
        "the artifact must reflect the current generator")
    # and never creates one where none exists
    # and never creates one where none exists
    clean = tmp_path / "cleanrepo"
    clean.mkdir()
    _refresh_runtime_audit_artifacts(clean)
    assert not (clean / "index.html").exists()


def test_refresh_runs_only_for_runtime_candidates(tmp_path: Path,
                                                  monkeypatch):
    """The refresh costs a page generation — it must happen only when a
    runtime tool is actually a candidate (the self-audit case)."""
    from polycheck.cli import _refresh_runtime_audit_artifacts

    called: list = []

    def _no_packages(repo):
        called.append(repo)
        return []

    monkeypatch.setattr("polycheck.cli.web_app_packages", _no_packages)
    stale = tmp_path / "index.html"
    stale.write_text("<html><body>stale</body></html>", encoding="utf-8")
    _refresh_runtime_audit_artifacts(tmp_path)
    assert called, "no web packages -> no refresh"
    assert "stale" in stale.read_text(encoding="utf-8"), (
        "without a web-app surface the artifact stays as-is")
