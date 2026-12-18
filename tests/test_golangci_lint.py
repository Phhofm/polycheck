"""Tests for the golangci-lint adapter — the Go lint aggregator."""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from conftest import expect_not_applicable, stub_subprocess_run

from polycheck.tools.golangci_lint import GolangciLintTool

# Recorded from a live `golangci-lint run --output.json.path stdout`
# (v2.16.0): the JSON report is followed by a plain-text summary line
# ("* errcheck: 1") that is NOT part of the document.
_REPORT_LINE = (
    '{"Issues":[{"FromLinter":"errcheck",'
    '"Text":"Error return value of `os.Remove` is not checked",'
    '"Severity":"","SourceLines":["\\tos.Remove(\\"f\\")"],'
    '"Pos":{"Filename":"main.go","Offset":140,"Line":13,"Column":2}}],'
    '"Report":{}}'
)
_REPORT_LINE_WITH_SEVERITY = (
    '{"Issues":[{"FromLinter":"govet","Text":"shadowed variable",'
    '"Severity":"error","Pos":{"Filename":"a.go","Offset":0,"Line":4,"Column":1}}]}'
)
_FULL_STDOUT = _REPORT_LINE + "\n* errcheck: 1\n"





def test_applicable_with_go_mod(tmp_path: Path):
    (tmp_path / "go.mod").write_text("module verify\n\ngo 1.24\n", encoding="utf-8")
    assert GolangciLintTool().is_applicable(tmp_path) is True
    assert GolangciLintTool().not_applicable_reason(tmp_path) is None


def test_not_applicable_without_go_mod(tmp_path: Path):
    expect_not_applicable(GolangciLintTool(), tmp_path, "go.mod")


def test_parses_first_json_doc_ignoring_text_summary():
    (f,) = GolangciLintTool()._parse_stdout(_FULL_STDOUT)
    assert f.rule == "errcheck"
    assert f.severity.name == "MEDIUM"  # empty severity = the lint default
    assert f.file == "main.go"
    assert f.line == 13
    assert "os.Remove" in f.message


def test_explicit_error_severity_maps_to_high():
    (f,) = GolangciLintTool()._parse_stdout(_REPORT_LINE_WITH_SEVERITY)
    assert f.rule == "govet"
    assert f.severity.name == "HIGH"


def test_clean_report_yields_no_findings():
    assert GolangciLintTool()._parse_stdout('{"Issues":[],"Report":{}}\n') == []


def test_exit_one_with_findings_is_normal(monkeypatch, tmp_path: Path):
    """golangci-lint exits 1 when issues exist — not a scan failure."""
    monkeypatch.setattr(
        "polycheck.tools.golangci_lint.shutil.which", lambda _: "/usr/bin/golangci-lint"
    )
    monkeypatch.setattr(
        "polycheck.tools.golangci_lint.subprocess.run",
        lambda *a, **kw: subprocess.CompletedProcess(["fake"], 1, stdout=_FULL_STDOUT, stderr=""),
    )
    findings = GolangciLintTool().run(tmp_path)
    assert len(findings) == 1


def test_exit_two_without_findings_raises(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(
        "polycheck.tools.golangci_lint.shutil.which", lambda _: "/usr/bin/golangci-lint"
    )
    stub_subprocess_run(
        monkeypatch, "golangci_lint", returncode=2,
        stderr="command-line-arguments: failed",
    )
    with pytest.raises(RuntimeError):
        GolangciLintTool().run(tmp_path)

