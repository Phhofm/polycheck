"""sonarless failure-detection tests (external live tests #7 and #9).

Live test #7 field failure: `sonarless scan` printed "SonarQube scanning
failed!" and exited 0 (the SonarQube Java analyzer aborted on
Capacitor's uncompiled .java files). polycheck saw rc 0, queried the
issues API, got zero issues and reported **no-findings** — a failed
scan reading as a clean bill of health (the D1 failure mode).

Live test #9 field failure (2026-11-30, ionic-vue-new, ~100k LOC): the
project's `analysisDate` goes fresh when the scanner UPLOADS the report,
but the Compute Engine finishes indexing later (analysisDate fresh at
+2 min, CE SUCCESS 39 s later). The issues query in that window
returned 0, so a fully analyzed 100k-line repo reported **no-findings**
— the same D1 failure mode through a different race.

Rule after this block: a sonarless run whose Compute Engine task did
not finish successfully raises instead of reporting clean, and the
issue query paginates instead of truncating at 500.
"""
from __future__ import annotations

import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from polycheck.tools import sonarless
from polycheck.tools.sonarless import SonarlessTool


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _fast_poll(monkeypatch) -> None:
    monkeypatch.setattr(sonarless, "_CE_POLL_INTERVAL_S", 0.01)
    monkeypatch.setattr(sonarless, "_CE_POLL_TIMEOUT_S", 0.05)


def _fake_scan(stdout: str = "SonarQube scanning done", returncode: int = 0):
    def fake_run(cmd, **kw):
        return subprocess.CompletedProcess(cmd, returncode, stdout=stdout, stderr="")
    return fake_run


def _task(status: str | None, submitted: str | None = None, error: str = "") -> dict:
    task: dict = {}
    if status is not None:
        task["status"] = status
    if submitted is not None:
        task["submittedAt"] = submitted
    if error:
        task["errorMessage"] = error
    return task


def _api_with_task(task: dict | None, issues: list | None = None):
    """Fake the three API calls: ce/activity (task state),
    navigation/component (analysisDate, legacy signal), issues/search."""

    def fake_get(url, **kwargs):
        class _Resp:
            status_code = 200

            def raise_for_status(self):
                return None

            def json(self):
                if "ce/activity" in url:
                    return {"tasks": [task] if task else []}
                if "navigation/component" in url:
                    return {"analysisDate": None}
                return {"issues": issues or [], "facets": []}

        return _Resp()

    return fake_get


def test_scan_failure_marker_raises(monkeypatch, tmp_path: Path):
    """The live failure: sonarless prints 'SonarQube scanning failed!'
    and exits 0 — polycheck must raise, never report clean."""
    tool = SonarlessTool()
    monkeypatch.setattr("polycheck.tools.sonarless.subprocess.run", _fake_scan(
        stdout="ERROR Error during SonarScanner Engine execution\n"
               "SonarQube scanning failed!",
        returncode=0,
    ))
    monkeypatch.setattr("requests.get", _api_with_task(None))

    with pytest.raises(RuntimeError, match="failed"):
        tool.run(tmp_path)


def test_no_ce_task_raises(monkeypatch, tmp_path: Path):
    _fast_poll(monkeypatch)
    """No Compute Engine task at all — the scan never landed (Loop 5:
    'lastAnalysis=undefined and null scan tasks')."""
    tool = SonarlessTool()
    monkeypatch.setattr(
        "polycheck.tools.sonarless.subprocess.run",
        _fake_scan(stdout="SonarQube scanning done"),
    )
    monkeypatch.setattr("requests.get", _api_with_task(None))

    with pytest.raises(RuntimeError, match="analysis"):
        tool.run(tmp_path)


def test_pre_scan_task_does_not_pass_for_a_fresh_run(monkeypatch, tmp_path: Path):
    _fast_poll(monkeypatch)
    """A PREVIOUS scan's task must not pass for a fresh run: the task
    has to have been submitted after this scan started."""
    tool = SonarlessTool()
    monkeypatch.setattr(
        "polycheck.tools.sonarless.subprocess.run",
        _fake_scan(stdout="SonarQube scanning done"),
    )
    stale = (_now() - timedelta(hours=2)).isoformat()
    monkeypatch.setattr(
        "requests.get", _api_with_task(_task("SUCCESS", stale))
    )

    with pytest.raises(RuntimeError, match="analysis"):
        tool.run(tmp_path)


def test_failed_ce_task_raises_with_reason(monkeypatch, tmp_path: Path):
    _fast_poll(monkeypatch)
    tool = SonarlessTool()
    monkeypatch.setattr(
        "polycheck.tools.sonarless.subprocess.run",
        _fake_scan(stdout="SonarQube scanning done"),
    )
    ours = _now().isoformat()
    monkeypatch.setattr(
        "requests.get",
        _api_with_task(_task("FAILED", ours, error="JavaSensor blew up")),
    )

    with pytest.raises(RuntimeError, match="JavaSensor blew up"):
        tool.run(tmp_path)


def test_successful_ce_task_proceeds_to_issues(monkeypatch, tmp_path: Path):
    _fast_poll(monkeypatch)
    """Happy path: rc 0, our scan's CE task SUCCESS, and the issues API
    returns hits — findings flow as before."""
    tool = SonarlessTool()
    monkeypatch.setattr(
        "polycheck.tools.sonarless.subprocess.run",
        _fake_scan(stdout="SonarQube scanning done"),
    )
    ours = _now().isoformat()
    issues = [{
        "rule": "python:S930",
        "severity": "BLOCKER",
        "type": "BUG",
        "component": "demo:app.py",
        "line": 3,
        "message": "bug",
    }]
    monkeypatch.setattr("requests.get", _api_with_task(_task("SUCCESS", ours), issues))

    findings = tool.run(tmp_path)

    assert len(findings) == 1
    assert findings[0].severity.name == "CRITICAL"


def test_ce_task_timeout_raises(monkeypatch, tmp_path: Path):
    _fast_poll(monkeypatch)
    _fast_poll(monkeypatch)
    """The task exists and is ours but stays IN_PROGRESS past the
    deadline — raise, never report clean."""
    tool = SonarlessTool()
    monkeypatch.setattr(
        "polycheck.tools.sonarless.subprocess.run",
        _fake_scan(stdout="SonarQube scanning done"),
    )
    ours = _now().isoformat()
    monkeypatch.setattr(
        "requests.get", _api_with_task(_task("IN_PROGRESS", ours))
    )

    with pytest.raises(RuntimeError, match="analysis"):
        tool.run(tmp_path)


def test_issues_api_failure_raises_instead_of_clean(monkeypatch, tmp_path: Path):
    _fast_poll(monkeypatch)
    """A scan that landed but whose issues API call fails must raise —
    not read as zero findings."""
    tool = SonarlessTool()
    monkeypatch.setattr(
        "polycheck.tools.sonarless.subprocess.run",
        _fake_scan(stdout="SonarQube scanning done"),
    )
    ours = _now().isoformat()

    import requests

    def fake_get(url, **kwargs):
        if "ce/activity" in url:
            class _Ok:
                status_code = 200

                def raise_for_status(self):
                    return None

                def json(self):
                    return {"tasks": [_task("SUCCESS", ours)]}

            return _Ok()
        raise requests.RequestException("connection reset")

    monkeypatch.setattr("requests.get", fake_get)

    with pytest.raises(RuntimeError):
        tool.run(tmp_path)


def test_nonzero_scan_exit_raises(monkeypatch, tmp_path: Path):
    tool = SonarlessTool()
    monkeypatch.setattr(
        "polycheck.tools.sonarless.subprocess.run",
        _fake_scan(stdout="boom", returncode=3),
    )

    with pytest.raises(RuntimeError, match="sonarless scan failed"):
        tool.run(tmp_path)


def test_scanner_properties_written_and_removed(monkeypatch, tmp_path: Path):
    _fast_poll(monkeypatch)
    """The SonarScanner reads sonar-project.properties; the adapter
    writes default exclusions (node_modules, capacitor android/ios)
    when the repo has none — and removes the file after the scan."""
    tool = SonarlessTool()
    seen: dict = {}

    def fake_run(cmd, **kw):
        props = tmp_path / "sonar-project.properties"
        seen["existed_during_scan"] = props.exists()
        seen["content"] = props.read_text(encoding="utf-8") if props.exists() else ""
        return subprocess.CompletedProcess(cmd, 0, stdout="SonarQube scanning done", stderr="")

    monkeypatch.setattr(
        "polycheck.tools.sonarless.subprocess.run", fake_run
    )
    ours = _now().isoformat()
    monkeypatch.setattr("requests.get", _api_with_task(_task("SUCCESS", ours)))

    tool.run(tmp_path)

    assert seen["existed_during_scan"] is True
    assert "node_modules" in seen["content"]
    assert "android" in seen["content"]
    assert not (tmp_path / "sonar-project.properties").exists()


def test_existing_scanner_properties_left_alone(monkeypatch, tmp_path: Path):
    _fast_poll(monkeypatch)
    tool = SonarlessTool()
    (tmp_path / "sonar-project.properties").write_text("sonar.exclusions=**/custom/**\n")
    before = (tmp_path / "sonar-project.properties").read_text(encoding="utf-8")

    def fake_run(cmd, **kw):
        return subprocess.CompletedProcess(cmd, 0, stdout="SonarQube scanning done", stderr="")

    monkeypatch.setattr(
        "polycheck.tools.sonarless.subprocess.run", fake_run
    )
    ours = _now().isoformat()
    monkeypatch.setattr("requests.get", _api_with_task(_task("SUCCESS", ours)))

    tool.run(tmp_path)

    assert (tmp_path / "sonar-project.properties").read_text(encoding="utf-8") == before


def test_project_is_deleted_after_the_issues_are_fetched(monkeypatch, tmp_path: Path):
    """The SonarQube server is disposable infrastructure: after the
    issues are fetched, the scan's project is deleted via the admin
    API — the server never accumulates indexes (the ES failures under
    repeated big scans, live 2026-12-02)."""
    deleted: list[str] = []

    def fake_get(url, **kwargs):
        class _R:
            status_code = 200

            def raise_for_status(self):
                return None

            def json(self):
                if "ce/activity" in url:
                    from datetime import datetime, timezone
                    now = datetime.now(timezone.utc).isoformat()
                    return {"tasks": [{"status": "SUCCESS", "submittedAt": now}]}
                return {"issues": [], "facets": [], "total": 0}

        return _R()

    def fake_delete(url, **kwargs):
        deleted.append(url)
        class _R:
            status_code = 204

            def raise_for_status(self):
                return None

            def json(self):
                return {}
        return _R()

    monkeypatch.setattr("polycheck.tools.sonarless.subprocess.run",
                        lambda cmd, **kw: type("P", (), {"returncode": 0,
                                                         "stdout": "SonarQube scanning done",
                                                         "stderr": ""})())
    monkeypatch.setattr("requests.get", fake_get)
    monkeypatch.setattr("requests.delete", fake_delete)
    monkeypatch.setattr(sonarless, "_CE_POLL_INTERVAL_S", 0.01)
    monkeypatch.setattr(sonarless, "_CE_POLL_TIMEOUT_S", 1.0)

    findings = SonarlessTool().run(tmp_path)

    assert findings == []
    assert any("/api/projects/delete" in u for u in deleted), (
        "the scan's project must be cleaned up — the server stays pristine"
    )


def test_project_deletion_failure_is_non_fatal(monkeypatch, tmp_path: Path):
    """The findings are already fetched — a failed cleanup must not
    lose them; it surfaces as a warning, not an exception."""
    import requests as _requests

    def fake_get(url, **kwargs):
        class _R:
            status_code = 200

            def raise_for_status(self):
                return None

            def json(self):
                if "ce/activity" in url:
                    from datetime import datetime, timezone
                    now = datetime.now(timezone.utc).isoformat()
                    return {"tasks": [{"status": "SUCCESS", "submittedAt": now}]}
                return {"issues": [{"rule": "python:S930", "severity": "BLOCKER",
                                    "type": "BUG", "component": "p:app.py",
                                    "line": 3, "message": "bug"}], "total": 1}

        return _R()

    def fake_delete(url, **kwargs):
        raise _requests.RequestException("es busy")

    monkeypatch.setattr("polycheck.tools.sonarless.subprocess.run",
                        lambda cmd, **kw: type("P", (), {"returncode": 0,
                                                         "stdout": "SonarQube scanning done",
                                                         "stderr": ""})())
    monkeypatch.setattr("requests.get", fake_get)
    monkeypatch.setattr("requests.delete", fake_delete)
    monkeypatch.setattr(sonarless, "_CE_POLL_INTERVAL_S", 0.01)
    monkeypatch.setattr(sonarless, "_CE_POLL_TIMEOUT_S", 1.0)

    findings = SonarlessTool().run(tmp_path)

    assert len(findings) == 1, "the fetched findings survive the failed cleanup"
