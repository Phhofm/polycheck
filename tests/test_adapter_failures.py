"""Adapter failure surfacing: a crashing analyzer must never parse as a
clean run. The silent-failure class (empty/invalid stdout -> []) is the
worst failure mode a verification pipeline has - it reports false-clean."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from polycheck.config import Config
from polycheck.tools.eslint import EslintTool
from polycheck.tools.mypy import MypyTool
from polycheck.tools.ruff import RuffTool
from polycheck.tools.semgrep import SemgrepTool
from polycheck.tools.vulture import VultureTool

# The stubs are POSIX shell scripts (#/bin/sh shebangs) - Windows cannot
# exec them. The failure-surfacing code under test (run_tool's exit-code
# contract) is platform-neutral; only the stub mechanism is POSIX.
pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="POSIX shell-script stubs"
)


def stub_bin(home: Path, name: str, body: str) -> None:
    d = home / "bin"
    d.mkdir(parents=True, exist_ok=True)
    f = d / name
    f.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
    f.chmod(0o755)


def stub_path(monkeypatch, home: Path) -> None:
    # adapters inherit the process environment - the stub dir must be
    # FIRST on PATH or the real analyzer runs and the stub is ignored.
    monkeypatch.setenv("PATH", f"{home}/bin:/usr/bin:/bin")
    monkeypatch.setenv("HOME", str(home))


def repo_with_python(tmp_path: Path) -> Path:
    (tmp_path / "app.py").write_text("x = 1\n", encoding="utf-8")
    return tmp_path


def test_ruff_crash_surfaces_as_error(tmp_path: Path, monkeypatch):
    stub_path(monkeypatch, tmp_path)
    repo = repo_with_python(tmp_path)
    stub_bin(tmp_path, "ruff", "echo 'config error' >&2; exit 2")
    with pytest.raises(RuntimeError, match="ruff exited 2"):
        RuffTool(config=Config()).run(repo)


def test_ruff_invalid_json_surfaces_as_error(tmp_path: Path, monkeypatch):
    stub_path(monkeypatch, tmp_path)
    repo = repo_with_python(tmp_path)
    stub_bin(tmp_path, "ruff", "echo 'not json'; exit 0")
    with pytest.raises(RuntimeError, match="invalid JSON"):
        RuffTool(config=Config()).run(repo)


def test_ruff_clean_exit0_still_parses_clean(tmp_path: Path, monkeypatch):
    stub_path(monkeypatch, tmp_path)
    repo = repo_with_python(tmp_path)
    stub_bin(tmp_path, "ruff", "echo '[]'; exit 0")
    assert RuffTool(config=Config()).run(repo) == []


def test_semgrep_crash_surfaces_as_error(tmp_path: Path, monkeypatch):
    stub_path(monkeypatch, tmp_path)
    repo = repo_with_python(tmp_path)
    stub_bin(tmp_path, "semgrep", "echo 'segfault' >&2; exit 2")
    with pytest.raises(RuntimeError, match="semgrep exited 2"):
        SemgrepTool(config=Config()).run(repo)


def test_mypy_fatal_surfaces_as_error(tmp_path: Path, monkeypatch):
    stub_path(monkeypatch, tmp_path)
    repo = repo_with_python(tmp_path)
    stub_bin(tmp_path, "mypy", "echo 'mypy: fatal' >&2; exit 2")
    with pytest.raises(RuntimeError, match="mypy exited 2"):
        MypyTool(config=Config()).run(repo)


def test_eslint_fatal_surfaces_as_error(tmp_path: Path, monkeypatch):
    stub_path(monkeypatch, tmp_path)
    (tmp_path / "package.json").write_text("{}", encoding="utf-8")
    (tmp_path / "index.js").write_text("var x = 1;\n", encoding="utf-8")
    stub_bin(tmp_path, "eslint", "echo 'fatal config' >&2; exit 2")
    with pytest.raises(RuntimeError, match="eslint exited 2"):
        EslintTool(config=Config()).run(tmp_path)


def test_vulture_crash_surfaces_as_error(tmp_path: Path, monkeypatch):
    stub_path(monkeypatch, tmp_path)
    repo = repo_with_python(tmp_path)
    stub_bin(tmp_path, "vulture",
             "echo 'Traceback (most recent call last):' >&2; "
             "echo 'ValueError: boom' >&2; exit 1")
    with pytest.raises(RuntimeError, match="vulture crashed"):
        VultureTool(config=Config()).run(repo)


def test_vulture_empty_stdout_without_traceback_stays_clean(tmp_path: Path, monkeypatch):
    stub_path(monkeypatch, tmp_path)
    repo = repo_with_python(tmp_path)
    stub_bin(tmp_path, "vulture", "exit 0")
    assert VultureTool(config=Config()).run(repo) == []
