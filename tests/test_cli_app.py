"""Tests for `polycheck app` — ensure the GUI server runs, then open
the browser (the graceful 'start it like an app' path), plus the
sonarless status the command reports."""
from __future__ import annotations

import subprocess
from pathlib import Path

from conftest import cli_app as _app
from typer.testing import CliRunner


def _probe_sequence(values: list[bool], monkeypatch):
    calls: list[str] = []

    def fake_probe(port):
        calls.append(str(port))
        return values.pop(0) if values else False

    monkeypatch.setattr("polycheck.dashserver._polycheck_gui_on", fake_probe)
    return calls


def test_app_opens_browser_when_server_already_running(
        tmp_path: Path, monkeypatch):
    opened: list[str] = []
    spawned: list[list[str]] = []
    _probe_sequence([True], monkeypatch)
    monkeypatch.setattr("webbrowser.open", opened.append)
    monkeypatch.setattr(subprocess, "Popen",
                        lambda *a, **k: spawned.append(a))

    result = CliRunner().invoke(
        _app(), ["app", str(tmp_path), "--port", "8137"])

    assert result.exit_code == 0, result.output
    assert "already running" in result.output
    assert opened == ["http://127.0.0.1:8137"]
    # no second server spawned (docker-info probes from the sonarless
    # status are subprocess.run, not dashboard spawns)
    assert not any("dashboard" in str(x) for x in spawned)


def test_app_spawns_server_then_opens_browser(tmp_path: Path, monkeypatch):
    opened: list[str] = []
    spawned: list[tuple] = []
    _probe_sequence([False, True, True], monkeypatch)
    monkeypatch.setattr("webbrowser.open", opened.append)
    def fake_popen(argv, **kwargs):
        spawned.append(argv)
        return type("P", (), {"poll": lambda s: 0})()

    monkeypatch.setattr(subprocess, "Popen", fake_popen)
    monkeypatch.setattr("time.sleep", lambda s: None)

    result = CliRunner().invoke(
        _app(), ["app", str(tmp_path), "--port", "8199"])

    assert result.exit_code == 0, result.output
    assert spawned, "server was not spawned"
    argv = spawned[0]
    assert "dashboard" in argv and "--serve" in argv and "8199" in argv
    assert opened == ["http://127.0.0.1:8199"]


def test_app_fails_honestly_when_server_never_comes_up(
        tmp_path: Path, monkeypatch):
    opened: list[str] = []
    _probe_sequence([], monkeypatch)  # always False
    monkeypatch.setattr("webbrowser.open", opened.append)
    monkeypatch.setattr("time.sleep", lambda s: None)
    monkeypatch.setattr(subprocess, "Popen",
                        lambda argv, **k: type("P", (), {"poll": lambda s: 0})())

    result = CliRunner().invoke(
        _app(), ["app", str(tmp_path), "--port", "8199"])

    assert result.exit_code == 1, result.output
    assert "did not come up" in result.output
    assert opened == []  # no browser for a dead server
