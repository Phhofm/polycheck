"""Tests for the zizmor adapter — real run against a seeded workflow
(zizmor is pipx-installed on this machine and in CI's tool job)."""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from polycheck.config import Config
from polycheck.finding import Severity
from polycheck.tools.zizmor import ZizmorTool

_requires_zizmor = pytest.mark.skipif(
    shutil.which("zizmor") is None,
    reason="zizmor not installed",
)


def _seed(tmp_path: Path) -> Path:
    wf = tmp_path / ".github" / "workflows"
    wf.mkdir(parents=True)
    (wf / "ci.yml").write_text(
        "name: ci\n"
        "on: push\n"
        "jobs:\n"
        "  build:\n"
        "    runs-on: ubuntu-latest\n"
        "    steps:\n"
        "      - uses: actions/checkout@v4\n",
        encoding="utf-8",
    )
    return tmp_path


def test_zizmor_not_applicable_without_workflows(tmp_path: Path):
    assert ZizmorTool(config=Config()).is_applicable(tmp_path) is False


@_requires_zizmor
def test_zizmor_flags_unpinned_action_ref(tmp_path: Path):
    findings = ZizmorTool(config=Config()).run(_seed(tmp_path))

    rules = {f.rule for f in findings}
    assert "unpinned-uses" in rules or "artipacked" in rules, rules
    assert _workflow_relative(findings)
    severities = {f.severity for f in findings}
    assert severities <= {Severity.HIGH, Severity.MEDIUM, Severity.LOW, Severity.INFO}


def _workflow_relative(findings) -> bool:
    """Every zizmor finding points into .github/workflows with a line."""
    return all(
        f.file and f.file.startswith(".github/workflows/") and f.line and f.line >= 1
        for f in findings
    )


@_requires_zizmor
def test_zizmor_survives_empty_gh_token_env(tmp_path: Path, monkeypatch):
    """GH runners export an EMPTY GH_TOKEN when a job references an unset
    secret - zizmor exits 2 ('invalid value '' for --gh-token') unless the
    adapter strips empty token vars from the child env (runner incident
    2026-11-28)."""

    monkeypatch.setenv("GH_TOKEN", "")
    monkeypatch.setenv("GITHUB_TOKEN", "")
    findings = ZizmorTool(config=Config()).run(_seed(tmp_path))

    assert findings, "zizmor must still audit with empty token env vars"
