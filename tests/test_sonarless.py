"""Tests for sonarless install behavior."""
from __future__ import annotations

import subprocess
from datetime import datetime, timezone
from pathlib import Path

import pytest

from polycheck.tools import sonarless
from polycheck.tools.sonarless import SonarlessTool


def test_sonarless_missing_tool_dict_marks_manual_install(monkeypatch):
    from polycheck import mcp_server

    payload = mcp_server._missing_tool_to_dict(SonarlessTool)

    assert payload["name"] == "sonarless"
    assert payload["auto_installable"] is False
    assert "curl" in payload["install_hint"]


def test_sonarless_install_is_manual_hint_only(monkeypatch):
    """Installing by piping a remote script into bash is a supply-chain
    risk; polycheck declines and hands the user the command instead."""
    monkeypatch.setattr(SonarlessTool, "is_installed", lambda self: False)
    monkeypatch.setattr(sonarless.subprocess, "run", lambda *args, **kwargs: pytest.fail("unexpected run"))

    ok, message = SonarlessTool().install()

    assert ok is False
    assert "no automatic installer" in message
    assert "curl -sSL" in message
    assert SonarlessTool().can_auto_install() is False


def test_sonarless_install_hint_is_official_script():
    assert SonarlessTool().install_hint() == (
        "curl -sSL https://raw.githubusercontent.com/gitricko/sonarless/main/install.sh | bash"
    )


# --- PATH-independent detection (0.3.14) ---------------------------------------


def test_sonarless_detected_at_well_known_location(monkeypatch, tmp_path):
    """The sonarless installer targets ~/.sonarless but does not promise
    a PATH entry — live test 2026-11-27: an installed sonarless was
    reported missing for months because only shutil.which() was probed."""
    monkeypatch.setattr(sonarless.shutil, "which", lambda name: None)
    monkeypatch.setattr(sonarless.Path, "home", staticmethod(lambda: tmp_path))
    tool = SonarlessTool()

    assert tool.is_installed() is False  # not installed yet

    launcher = tmp_path / ".sonarless" / "sonarless"
    launcher.parent.mkdir()
    launcher.write_text("#!/bin/bash\nexit 0\n")
    launcher.chmod(0o755)

    assert tool.is_installed() is True
    assert tool.binary == str(launcher)


def test_sonarless_run_invokes_resolved_path(monkeypatch, tmp_path):
    """A PATH-less install must still be runnable — the adapter invokes
    the resolved absolute path, never the bare name."""
    monkeypatch.setattr(sonarless.shutil, "which", lambda name: None)
    monkeypatch.setattr(sonarless.Path, "home", staticmethod(lambda: tmp_path))
    launcher = tmp_path / ".sonarless" / "sonarless"
    launcher.parent.mkdir(parents=True, exist_ok=True)
    launcher.write_text("#!/bin/bash\nexit 0\n")
    launcher.chmod(0o755)

    captured = {}

    class _Proc:
        returncode = 0
        stdout = "issues: 0"
        stderr = ""

    def fake_run(argv, **kwargs):
        captured["argv"] = argv
        return _Proc()

    monkeypatch.setattr(sonarless.subprocess, "run", fake_run)
    monkeypatch.setattr(
        SonarlessTool, "_ce_task",
        lambda self, name: {"status": "SUCCESS",
                            "submittedAt": datetime.now(timezone.utc).isoformat()},
    )
    monkeypatch.setattr(SonarlessTool, "_query_issues", lambda self, name: [])
    SonarlessTool().run(tmp_path)

    assert captured["argv"][0] == str(launcher)


def test_query_issues_paginates_past_first_page(monkeypatch):
    """api/issues/search caps at 500 issues per page (observed live on
    ionic-vue-new: total 1195 — the unpaged query silently lost 695)."""
    pages = {
        "1": {"total": 501, "issues": [
            {"rule": "python:S930", "severity": "MINOR", "type": "CODE_SMELL",
             "component": f"demo:file{i}.py", "line": i, "message": "m"}
            for i in range(500)]},
        "2": {"total": 501, "issues": [
            {"rule": "python:S930", "severity": "MINOR", "type": "CODE_SMELL",
             "component": "demo:last.py", "line": 1, "message": "m"}]},
    }
    seen = []

    def fake_get(url, params=None, auth=None, timeout=None):
        seen.append(params["p"])

        class _R:
            def raise_for_status(self):
                return None

            def json(self):
                return pages[params["p"]]

        return _R()

    monkeypatch.setattr("requests.get", fake_get)

    findings = SonarlessTool()._query_issues("proj")

    assert len(findings) == 501
    assert seen == ["1", "2"]


def test_sonarless_not_installed_without_home_dir(monkeypatch, tmp_path):
    monkeypatch.setattr(sonarless.shutil, "which", lambda name: None)
    monkeypatch.setattr(sonarless.Path, "home", staticmethod(lambda: tmp_path))
    assert SonarlessTool().is_installed() is False


def test_docker_absent_reason_names_the_prerequisite(monkeypatch):
    """Docker-down must not read as 'not relevant': the reason row names
    the missing prerequisite and the manual install path (the runner
    prints not_applicable_reason verbatim; the base default is None,
    which renders an empty message)."""
    monkeypatch.setattr(sonarless, "_docker_available", lambda: False)
    reason = SonarlessTool().not_applicable_reason(Path("/any/repo"))
    assert reason is not None
    assert "Docker" in reason

def test_docker_present_means_applicable(monkeypatch):
    monkeypatch.setattr(sonarless, "_docker_available", lambda: True)
    assert SonarlessTool().not_applicable_reason(Path("/any/repo")) is None
    assert SonarlessTool().is_applicable(Path("/any/repo")) is True


# --- scan runoff: sonar-project.properties (0.3.41 field finding) --------------


def _init_git_repo(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", str(path)], check=True, capture_output=True)


def _fake_analysis(monkeypatch):
    monkeypatch.setattr(
        SonarlessTool, "_ce_task",
        lambda self, name: {"status": "SUCCESS",
                            "submittedAt": datetime.now(timezone.utc).isoformat()},
    )
    monkeypatch.setattr(SonarlessTool, "_query_issues", lambda self, name: [])


def test_sonarless_runoff_properties_invisible_to_git_during_scan(monkeypatch, tmp_path):
    """0.3.41 field finding: the adapter-written sonar-project.properties
    sat in the repo root for the whole scan window and a `git add -A` on
    the scanned repo picked it up. While we own the file, git must not
    see it (.git/info/exclude); file and exclude entry are gone after."""
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    captured = {}

    def fake_scan(self, repo_path):
        captured["status"] = subprocess.run(
            ["git", "status", "--porcelain"], cwd=repo_path,
            capture_output=True, text=True,
        ).stdout

    monkeypatch.setattr(SonarlessTool, "_run_scanner", fake_scan)
    _fake_analysis(monkeypatch)

    SonarlessTool().run(repo)

    assert "sonar-project.properties" not in captured["status"]
    assert not (repo / "sonar-project.properties").exists()
    exclude = (repo / ".git" / "info" / "exclude").read_text(encoding="utf-8")
    assert "sonar-project.properties" not in exclude


def test_sonarless_runoff_leaves_preexisting_exclude_and_properties_alone(monkeypatch, tmp_path):
    """A repo with its OWN sonar-project.properties must not be touched
    (created=False → no exclusion either way), and a user exclude entry
    for the name must never be removed or duplicated."""
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    (repo / "sonar-project.properties").write_text("sonar.sources=src\n", encoding="utf-8")
    exclude_dir = repo / ".git" / "info"
    exclude_dir.mkdir(parents=True, exist_ok=True)
    (exclude_dir / "exclude").write_text("my-notes.txt\n", encoding="utf-8")

    monkeypatch.setattr(SonarlessTool, "_run_scanner", lambda self, r: None)
    _fake_analysis(monkeypatch)

    SonarlessTool().run(repo)

    assert (repo / "sonar-project.properties").read_text(encoding="utf-8") == "sonar.sources=src\n"
    assert (exclude_dir / "exclude").read_text(encoding="utf-8") == "my-notes.txt\n"


def test_sonarless_runoff_tolerates_non_git_repo(monkeypatch, tmp_path):
    """No .git → no exclusion machinery, current create/cleanup behavior."""
    repo = tmp_path / "repo"
    repo.mkdir()
    monkeypatch.setattr(SonarlessTool, "_run_scanner", lambda self, r: None)
    _fake_analysis(monkeypatch)

    SonarlessTool().run(repo)

    assert not (repo / "sonar-project.properties").exists()
