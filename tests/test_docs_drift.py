"""Tests for the docs-drift adapter — deterministic checks only:
missing repo files referenced by docs, and stale version badges."""
from __future__ import annotations

from pathlib import Path

from polycheck.config import Config
from polycheck.finding import Severity
from polycheck.tools.docs_drift import DocsDriftTool


def _repo(tmp_path: Path) -> Path:
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "health_gate.py").write_text("print(1)\n")
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "x"\nversion = "1.2.4"\n')
    (tmp_path / "README.md").write_text(
        "See `scripts/health_gate.py` and `scripts/gone.py`.\n"
        "[![Version](https://img.shields.io/badge/version-1.2.3-blue.svg)](x)\n"
        "Run `pipx install polycheck` first.\n"
    )
    return tmp_path


def test_missing_referenced_file_flagged(tmp_path: Path):
    findings = DocsDriftTool(config=Config()).run(_repo(tmp_path))
    missing = [f for f in findings if f.rule == "missing-file"]
    assert len(missing) == 1
    assert missing[0].raw["path"] == "scripts/gone.py"
    assert missing[0].severity == Severity.MEDIUM


def test_existing_referenced_file_not_flagged(tmp_path: Path):
    findings = DocsDriftTool(config=Config()).run(_repo(tmp_path))
    assert not any(
        f.rule == "missing-file" and f.raw["path"] == "scripts/health_gate.py"
        for f in findings
    )


def test_stale_version_badge_flagged(tmp_path: Path):
    findings = DocsDriftTool(config=Config()).run(_repo(tmp_path))
    stale = [f for f in findings if f.rule == "stale-version"]
    assert len(stale) == 1
    assert stale[0].message.endswith("the repo declares 1.2.4")


def test_commands_without_slash_ignored(tmp_path: Path):
    repo = _repo(tmp_path)
    (repo / "README.md").write_text("Run `pipx install polycheck` and `--health`.\n")
    findings = DocsDriftTool(config=Config()).run(repo)
    assert not any(f.rule == "missing-file" for f in findings)
