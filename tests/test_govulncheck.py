"""Tests for the govulncheck adapter — Go CVEs from the vuln DB stream.

The fixture objects are recorded from a live `govulncheck -json ./...`
run against a module importing golang.org/x/text v0.3.0: GO-2021-0113
arrives as the full trace hierarchy (module → package → called with a
source position in main.go:11), GO-2020-0015 only at module level.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from polycheck.tools.govulncheck import GovulncheckTool

_RECORDING = """\
{
  "config": {
    "protocol_version": "v1.0.0",
    "scanner_name": "govulncheck"
  }
}
{
  "osv": {
    "id": "GO-2020-0015",
    "summary": "Infinite loop when decoding some inputs in golang.org/x/text"
  }
}
{
  "osv": {
    "id": "GO-2021-0113",
    "summary": "Out-of-bounds read in golang.org/x/text/language"
  }
}
{
  "finding": {
    "osv": "GO-2020-0015",
    "fixed_version": "v0.3.3",
    "trace": [
      {
        "module": "golang.org/x/text",
        "version": "v0.3.0"
      }
    ]
  }
}
{
  "finding": {
    "osv": "GO-2021-0113",
    "fixed_version": "v0.3.7",
    "trace": [
      {
        "module": "golang.org/x/text",
        "version": "v0.3.0"
      }
    ]
  }
}
{
  "finding": {
    "osv": "GO-2021-0113",
    "fixed_version": "v0.3.7",
    "trace": [
      {
        "module": "golang.org/x/text",
        "version": "v0.3.0",
        "package": "golang.org/x/text/language"
      }
    ]
  }
}
{
  "finding": {
    "osv": "GO-2021-0113",
    "fixed_version": "v0.3.7",
    "trace": [
      {
        "module": "golang.org/x/text",
        "version": "v0.3.0",
        "package": "golang.org/x/text/language",
        "function": "Parse",
        "position": {
          "filename": "language/parse.go",
          "offset": 5808,
          "line": 228,
          "column": 6
        }
      },
      {
        "module": "verify",
        "package": "verify",
        "function": "main",
        "position": {
          "filename": "main.go",
          "offset": 107,
          "line": 11,
          "column": 24
        }
      }
    ]
  }
}
"""


def test_applicable_with_go_mod(tmp_path: Path):
    (tmp_path / "go.mod").write_text("module verify\n\ngo 1.24\n", encoding="utf-8")
    assert GovulncheckTool().is_applicable(tmp_path) is True
    assert GovulncheckTool().not_applicable_reason(tmp_path) is None


def test_not_applicable_without_go_mod(tmp_path: Path):
    assert GovulncheckTool().is_applicable(tmp_path) is False
    reason = GovulncheckTool().not_applicable_reason(tmp_path)
    assert reason and "go.mod" in reason


def test_stream_dedupes_to_deepest_trace_per_osv():
    findings = {f.rule: f for f in GovulncheckTool()._parse_stream(_RECORDING)}
    assert sorted(findings) == ["GO-2020-0015", "GO-2021-0113"]

    called = findings["GO-2021-0113"]
    assert called.severity.name == "CRITICAL"
    assert called.file == "main.go"
    assert called.line == 11
    assert "[called]" in called.message
    assert "fix: v0.3.7" in called.message
    assert "Out-of-bounds read" in called.message

    imported = findings["GO-2020-0015"]
    assert imported.severity.name == "HIGH"
    assert imported.file == "golang.org/x/text"
    assert imported.line == 0
    assert "[imported/required]" in imported.message
    assert imported.fixable is True


def test_clean_stream_yields_no_findings():
    clean = '{\n  "config": {\n    "scanner_name": "govulncheck"\n  }\n}\n'
    assert GovulncheckTool()._parse_stream(clean) == []


def test_truncated_stream_keeps_decoded_prefix():
    """An interrupted run keeps the fully decoded objects — cut right at
    the closing braces of the GO-2020-0015 finding object."""
    start = _RECORDING.index('"osv": "GO-2020-0015"')
    truncated = _RECORDING[: _RECORDING.index("}\n}", start) + 4]
    findings = GovulncheckTool()._parse_stream(truncated)
    assert [f.rule for f in findings] == ["GO-2020-0015"]
    assert findings[0].severity.name == "HIGH"


def test_exit_three_is_normal_with_findings(monkeypatch, tmp_path: Path):
    """govulncheck exits 3 when vulnerabilities were found — normal."""
    monkeypatch.setattr(
        "polycheck.tools.govulncheck.shutil.which", lambda _: "/usr/bin/govulncheck"
    )
    monkeypatch.setattr(
        "polycheck.tools.govulncheck.subprocess.run",
        lambda *a, **kw: _FakeOut(3, '{\n  "finding": {}\n}\n', ""),
    )
    assert GovulncheckTool().run(tmp_path) == []  # no osv id → skipped, no raise


class _FakeOut:
    def __init__(self, returncode: int, stdout: str, stderr: str):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


def test_failure_without_findings_raises(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(
        "polycheck.tools.govulncheck.shutil.which", lambda _: "/usr/bin/govulncheck"
    )
    monkeypatch.setattr(
        "polycheck.tools.govulncheck.subprocess.run",
        lambda *a, **kw: _FakeOut(1, "", "govulncheck: no such module"),
    )
    with pytest.raises(RuntimeError):
        GovulncheckTool().run(tmp_path)
