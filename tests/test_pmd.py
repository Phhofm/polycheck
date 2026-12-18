"""pmd adapter tests — Java static analysis via PMD 7.

Parser verified against real PMD 7.30.0 CSV output (captured
2026-12-18, see the adapter docstring). The exit-code contract (0 =
clean, 4 = violations found, other = analysis error) and the not-
installed short-circuit are pinned here.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from polycheck.finding import Severity
from polycheck.tools.pmd import PmdTool

# Verbatim rows from `pmd check --dir . --rulesets
# category/java/errorprone.xml --format csv` on PMD 7.30.0.
_REAL_CSV = (
    '"Problem","Package","File","Priority","Line","Description","Rule set","Rule"\n'
    '"1","","./Tiger.java","3","4","Avoid empty catch blocks",'
    '"Error Prone","EmptyCatchBlock"\n'
    '"2","","./Tiger.java","1","9","Avoid unused private fields",'
    '"Error Prone","UnusedPrivateField"\n'
)


def test_is_applicable_requires_java(tmp_path: Path):
    assert not PmdTool().is_applicable(tmp_path)
    (tmp_path / "App.java").write_text("class App {}\n")
    assert PmdTool().is_applicable(tmp_path)


def test_no_auto_install_refused_without_checksum():
    ok, msg = PmdTool().install()
    assert ok is False
    assert "no checksum file" in msg
    assert "brew install pmd" in msg


def test_run_returns_empty_when_not_installed(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(
        "polycheck.tools.pmd.shutil.which", lambda name: None
    )
    assert PmdTool().run(tmp_path) == []


def test_parses_real_csv_shape(monkeypatch, tmp_path: Path):
    (tmp_path / "App.java").write_text("class App {}\n")
    monkeypatch.setattr(
        "polycheck.tools.pmd.shutil.which", lambda name: "/usr/bin/pmd"
    )
    monkeypatch.setattr(
        "polycheck.tools.pmd.subprocess.run",
        lambda cmd, **kw: subprocess.CompletedProcess(
            cmd, 4, stdout=_REAL_CSV, stderr=""
        ),
    )

    findings = PmdTool().run(tmp_path)

    assert len(findings) == 2
    first = findings[0]
    assert first.rule == "EmptyCatchBlock"
    assert first.severity is Severity.MEDIUM  # priority 3
    assert first.file == "Tiger.java"  # "./" prefix stripped
    assert first.line == 4
    second = findings[1]
    assert second.rule == "UnusedPrivateField"
    assert second.severity is Severity.HIGH  # priority 1


def test_exit_0_is_also_ok(monkeypatch, tmp_path: Path):
    (tmp_path / "App.java").write_text("class App {}\n")
    monkeypatch.setattr(
        "polycheck.tools.pmd.shutil.which", lambda name: "/usr/bin/pmd"
    )
    header = _REAL_CSV.splitlines()[0] + "\n"
    monkeypatch.setattr(
        "polycheck.tools.pmd.subprocess.run",
        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, stdout=header, stderr=""),
    )
    assert PmdTool().run(tmp_path) == []


def test_analysis_error_raises(monkeypatch, tmp_path: Path):
    (tmp_path / "App.java").write_text("class App {}\n")
    monkeypatch.setattr(
        "polycheck.tools.pmd.shutil.which", lambda name: "/usr/bin/pmd"
    )
    monkeypatch.setattr(
        "polycheck.tools.pmd.subprocess.run",
        lambda cmd, **kw: subprocess.CompletedProcess(
            cmd, 2, stdout="", stderr="could not resolve ruleset"
        ),
    )
    with pytest.raises(RuntimeError, match="pmd exited 2"):
        PmdTool().run(tmp_path)
