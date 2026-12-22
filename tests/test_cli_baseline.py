"""Tests for the baseline and --diff CLI flow (hermetic, stub tools)."""
from __future__ import annotations

import json
from pathlib import Path

from conftest import cli_app as _app
from conftest import make_finding
from typer.testing import CliRunner

from polycheck.finding import Category, Finding
from polycheck.registry import ToolRegistry
from polycheck.tools.base import Tool


class _StubTool(Tool):
    """Two stable findings; fingerprints depend only on rule/line."""

    name = "stub"
    category = Category.LINT
    languages = []
    universal = True

    def is_applicable(self, repo):
        return True

    def is_installed(self):
        return True

    def run(self, repo):
        return [
            self._finding("F401", 1),
            self._finding("F821", 2),
        ]

    @staticmethod
    def _finding(rule: str, line: int) -> Finding:
        return make_finding(rule, line=line, tool="stub")





def _register(monkeypatch) -> None:
    reg = ToolRegistry()
    reg.register(_StubTool)
    monkeypatch.setattr("polycheck.cli.default_registry", reg)


def test_baseline_writes_fingerprint_file(tmp_path: Path, monkeypatch):
    _register(monkeypatch)
    result = CliRunner().invoke(
        _app(), ["baseline", str(tmp_path), "--tool", "stub"]
    )

    assert result.exit_code == 0, result.output
    path = tmp_path / "polycheck-reports" / "polycheck-baseline.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    assert len(data["fingerprints"]) == 2
    assert "2 findings" in result.output


def test_diff_reports_nothing_new_when_unchanged(tmp_path: Path, monkeypatch):
    _register(monkeypatch)
    assert CliRunner().invoke(_app(), ["baseline", str(tmp_path), "--tool", "stub"]).exit_code == 0

    result = CliRunner().invoke(
        _app(), ["run", str(tmp_path), "--diff", "--tool", "stub"]
    )

    assert result.exit_code == 0, result.output
    assert "0 new" in result.output


def test_diff_reports_new_finding_when_code_grew(tmp_path: Path, monkeypatch):
    _register(monkeypatch)
    assert CliRunner().invoke(_app(), ["baseline", str(tmp_path), "--tool", "stub"]).exit_code == 0

    class _Grown(_StubTool):
        def run(self, repo):
            return _StubTool.run(self, repo) + [self._finding("E501", 3)]

    reg = ToolRegistry()
    reg.register(_Grown)
    monkeypatch.setattr("polycheck.cli.default_registry", reg)

    result = CliRunner().invoke(
        _app(), ["run", str(tmp_path), "--diff", "--tool", "stub"]
    )

    assert result.exit_code == 1, result.output  # new MEDIUM finding → fails gate
    assert "1 new" in result.output


def test_diff_without_baseline_reports_all_with_hint(tmp_path: Path, monkeypatch):
    _register(monkeypatch)

    result = CliRunner().invoke(
        _app(), ["run", str(tmp_path), "--diff", "--tool", "stub"]
    )

    assert result.exit_code == 1  # 2 MEDIUM findings, no baseline
    assert "no baseline" in result.output


def test_suppress_removes_finding_from_run(tmp_path: Path, monkeypatch):
    _register(monkeypatch)
    (tmp_path / ".polycheck.yml").write_text("suppress:\n  - F401\n")

    result = CliRunner().invoke(
        _app(), ["run", str(tmp_path), "--tool", "stub"]
    )

    assert result.exit_code == 1  # F821 alone still fails the MEDIUM gate
    report = json.loads(
        (tmp_path / "polycheck-reports" / "polycheck-report.json")
        .read_text(encoding="utf-8")
    )
    rules = [f["rule"] for f in report["findings"]]
    assert rules == ["F821"]


# --------------------------------------------------------------------------
# baseline flag parity with `run` (2026-12-21): --profile and --install,
# the recorded profile, and the run --diff mismatch warning.


def _baseline_payload(tmp_path: Path) -> dict:
    return json.loads(
        (tmp_path / "polycheck-reports" / "polycheck-baseline.json")
        .read_text(encoding="utf-8")
    )


def test_baseline_accepts_profile_and_records_it(tmp_path: Path, monkeypatch):
    _register(monkeypatch)
    result = CliRunner().invoke(
        _app(), ["baseline", str(tmp_path), "--tool", "stub",
                 "--profile", "deep"]
    )

    assert result.exit_code == 0, result.output
    assert _baseline_payload(tmp_path)["profile"] == "deep"


def test_baseline_without_profile_records_none(tmp_path: Path, monkeypatch):
    _register(monkeypatch)
    result = CliRunner().invoke(
        _app(), ["baseline", str(tmp_path), "--tool", "stub"]
    )

    assert result.exit_code == 0, result.output
    assert _baseline_payload(tmp_path)["profile"] is None


def test_baseline_supports_install_flag(tmp_path: Path, monkeypatch):
    _register(monkeypatch)
    result = CliRunner().invoke(
        _app(), ["baseline", str(tmp_path), "--tool", "stub", "--install"]
    )

    assert result.exit_code == 0, result.output
    assert len(_baseline_payload(tmp_path)["fingerprints"]) == 2


def test_run_diff_warns_on_profile_mismatch(tmp_path: Path, monkeypatch):
    _register(monkeypatch)
    assert CliRunner().invoke(
        _app(), ["baseline", str(tmp_path), "--tool", "stub",
                 "--profile", "deep"]
    ).exit_code == 0

    result = CliRunner().invoke(
        _app(), ["run", str(tmp_path), "--diff", "--tool", "stub"]
    )

    assert result.exit_code == 0, result.output
    assert "0 new" in result.output  # the diff itself still works
    assert "was created with profile" in result.output


def test_run_diff_stays_quiet_on_matching_profile(tmp_path: Path, monkeypatch):
    _register(monkeypatch)
    assert CliRunner().invoke(
        _app(), ["baseline", str(tmp_path), "--tool", "stub"]
    ).exit_code == 0

    result = CliRunner().invoke(
        _app(), ["run", str(tmp_path), "--diff", "--tool", "stub"]
    )

    assert result.exit_code == 0, result.output
    assert "was created with profile" not in result.output



def test_profile_default_is_an_explicit_alias(tmp_path: Path, monkeypatch):
    """'default' is the unset profile — accepted everywhere a profile
    name is (CLI flag, GUI form), not an error. Found live: the New
    scan form's default option 400'd server-side."""
    _register(monkeypatch)
    result = CliRunner().invoke(
        _app(), ["run", str(tmp_path), "--profile", "default",
                 "--tool", "stub", "--fail-on", "CRITICAL"])

    assert result.exit_code == 0, result.output


def test_run_records_total_wall_time(tmp_path: Path, monkeypatch):
    """Every scan records its total wall time in the index entry — the
    dashboard shows how long each scan took."""
    import json as _json

    _register(monkeypatch)
    result = CliRunner().invoke(
        _app(), ["run", str(tmp_path), "--tool", "stub",
                 "--fail-on", "CRITICAL"])

    assert result.exit_code == 0, result.output
    index = _json.loads(
        (tmp_path / "polycheck-reports" / "scan-index.json")
        .read_text(encoding="utf-8"))
    assert isinstance(index[-1].get("elapsed_sec"), (int, float))
    assert index[-1]["elapsed_sec"] >= 0


def test_empty_plan_writes_no_reports(tmp_path: Path, monkeypatch):
    """A scan with an empty plan (no applicable tools) must not
    overwrite the previous reports with an empty one — field case: a
    runtime attempt blanked the ionic report files, and the LLM review
    then read the empty report."""
    import json as _json

    class _NotApplicableTool(Tool):
        name = "never"
        category = Category.LINT
        languages = []
        universal = False

        def is_applicable(self, repo):
            return False

        def is_installed(self):
            return True

        def run(self, repo):
            return []  # never reached: the tool is never applicable

    reg = ToolRegistry()
    reg.register(_NotApplicableTool)
    monkeypatch.setattr("polycheck.cli.default_registry", reg)

    result = CliRunner().invoke(
        _app(), ["run", str(tmp_path), "--tool", "never"])

    assert result.exit_code == 0, result.output
    assert "nothing ran" in result.output
    assert not (tmp_path / "polycheck-reports" / "polycheck-report.json") \
        .exists()
    index = _json.loads(
        (tmp_path / "polycheck-reports" / "scan-index.json")
        .read_text(encoding="utf-8")) if (
        tmp_path / "polycheck-reports" / "scan-index.json").exists() else []
    assert index == []
