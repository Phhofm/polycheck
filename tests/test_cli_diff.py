"""Tests for `polycheck diff --since <tag>` — findings delta against a
git ref, scanned from a temporary worktree of that ref (hermetic: stub
tool, real git plumbing on a seeded repo)."""
from __future__ import annotations

import subprocess
from pathlib import Path

from conftest import cli_app as _app
from conftest import make_finding
from typer.testing import CliRunner

from polycheck.finding import Category
from polycheck.registry import ToolRegistry
from polycheck.tools.base import Tool


class _TagTool(Tool):
    """F401 always; E501 only when new.py exists; F821 only when
    gone.py exists — findings keyed to the repo's content."""

    name = "stub"
    category = Category.LINT
    languages = []
    universal = True

    def is_applicable(self, repo):
        return True

    def is_installed(self):
        return True

    def run(self, repo):
        out = [make_finding("F401", line=1, tool="stub")]
        if (repo / "new.py").exists():
            out.append(make_finding("E501", line=9, file="new.py",
                                    tool="stub"))
        if (repo / "gone.py").exists():
            out.append(make_finding("F821", line=3, file="gone.py",
                                    tool="stub"))
        return out


def _register(monkeypatch) -> None:
    reg = ToolRegistry()
    reg.register(_TagTool)
    monkeypatch.setattr("polycheck.cli.default_registry", reg)


def _git(repo: Path, *argv: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *argv],
        cwd=repo, check=True, capture_output=True,
    )


def _seeded_repo(tmp_path: Path, *, with_new: bool = False,
                 with_gone: bool = False) -> None:
    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")
    if with_new:
        (tmp_path / "new.py").write_text("y = 2\n", encoding="utf-8")
    if with_gone:
        (tmp_path / "gone.py").write_text("z = 3\n", encoding="utf-8")
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "base")
    _git(tmp_path, "tag", "v1")


def test_diff_reports_new_since_tag(tmp_path: Path, monkeypatch):
    _register(monkeypatch)
    _seeded_repo(tmp_path)  # tag v1 without new.py
    (tmp_path / "new.py").write_text("y = 2\n", encoding="utf-8")

    result = CliRunner().invoke(
        _app(), ["diff", str(tmp_path), "--since", "v1", "--tool", "stub"]
    )

    assert result.exit_code == 1, result.output  # new MEDIUM → gate
    assert "1 new" in result.output
    assert "0 fixed" in result.output
    assert "E501" in result.output  # the actionable finding is listed


def test_diff_reports_fixed_since_tag(tmp_path: Path, monkeypatch):
    _register(monkeypatch)
    _seeded_repo(tmp_path, with_gone=True)  # tag v1 with gone.py
    (tmp_path / "gone.py").unlink()

    result = CliRunner().invoke(
        _app(), ["diff", str(tmp_path), "--since", "v1", "--tool", "stub"]
    )

    assert result.exit_code == 0, result.output  # nothing new → no gate hit
    assert "0 new" in result.output
    assert "1 fixed" in result.output


def test_diff_clean_when_nothing_changed_since_tag(tmp_path: Path,
                                                   monkeypatch):
    _register(monkeypatch)
    _seeded_repo(tmp_path)

    result = CliRunner().invoke(
        _app(), ["diff", str(tmp_path), "--since", "v1", "--tool", "stub"]
    )

    assert result.exit_code == 0, result.output
    assert "0 new" in result.output and "0 fixed" in result.output


def test_diff_unknown_ref_fails_honestly(tmp_path: Path, monkeypatch):
    _register(monkeypatch)
    _seeded_repo(tmp_path)

    result = CliRunner().invoke(
        _app(), ["diff", str(tmp_path), "--since", "no-such-tag",
                 "--tool", "stub"]
    )

    assert result.exit_code == 2, result.output
    assert "no-such-tag" in result.output


def test_diff_requires_git_repo(tmp_path: Path, monkeypatch):
    _register(monkeypatch)

    result = CliRunner().invoke(
        _app(), ["diff", str(tmp_path), "--since", "v1", "--tool", "stub"]
    )

    assert result.exit_code == 2, result.output
    assert "git" in result.output.lower()
