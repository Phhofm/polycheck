"""tiger-style adapter tests — TigerBeetle's coding standard as rules.

The rule pack lives in ``resources/tiger_style_rules.yaml`` (package
data) and runs on the shared ast-grep harness. The live behaviors —
per-language matching, the Rust ``#[test]`` exclusion via nested
relations (``inside`` → ``function_item`` → ``follows`` attribute) and
the java empty-catch pattern — are covered by the seeded verifier
(``polycheck verify-tools --tool tiger-style``, 9 findings expected);
these tests pin the adapter contract itself.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

from polycheck.finding import Category, Severity
from polycheck.tools.tiger_style import TigerStyleTool

_TIGER_HIT = {
    "text": "a && b && c",
    "range": {
        "byteOffset": {"start": 30, "end": 41},
        "start": {"line": 2, "column": 6},
        "end": {"line": 2, "column": 17},
    },
    "file": "tiger.go",
    "lines": "\tif a && b && c {\n",
    "language": "Go",
    "ruleId": "tiger-go-compound-condition",
    "severity": "warning",
    "message": "compound condition (3+ operands) - TigerStyle: split into nested if/else",
}


def test_is_applicable_accepts_all_six_languages(tmp_path: Path):
    assert not TigerStyleTool().is_applicable(tmp_path)
    for name in ("a.py", "b.ts", "c.js", "d.go", "e.rs", "F.java"):
        (tmp_path / name).write_text("x\n")
    assert TigerStyleTool().is_applicable(tmp_path)


def test_is_not_applicable_for_plain_text(tmp_path: Path):
    (tmp_path / "notes.txt").write_text("plain\n")
    (tmp_path / "data.json").write_text("{}\n")
    assert not TigerStyleTool().is_applicable(tmp_path)


def test_parses_hit_with_language_rules(monkeypatch, tmp_path: Path):
    (tmp_path / "tiger.go").write_text("package main\n")
    monkeypatch.setattr(
        "polycheck.tools.astgrep.shutil.which",
        lambda name: "/usr/bin/ast-grep" if name == "ast-grep" else None,
    )
    monkeypatch.setattr(
        "polycheck.tools.astgrep.subprocess.run",
        lambda cmd, **kw: subprocess.CompletedProcess(
            cmd, 1, stdout=json.dumps([_TIGER_HIT]), stderr=""
        ),
    )

    findings = TigerStyleTool().run(tmp_path)

    assert len(findings) == 1
    f = findings[0]
    assert f.tool == "tiger-style"
    assert f.rule == "tiger-go-compound-condition"
    assert f.line == 3 and f.column == 7  # 0-indexed JSON → 1-indexed schema
    assert f.file == "tiger.go"
    assert f.category is Category.LINT
    assert f.severity is Severity.LOW  # warning maps to LOW


def test_shipped_rules_cover_six_languages():
    import yaml


    rules_path = TigerStyleTool()._rules_path()
    docs = [d for d in yaml.safe_load_all(rules_path.read_text()) if d]
    languages = {d["language"] for d in docs}
    assert languages == {"python", "ts", "js", "go", "rust", "java"}
    ids = {d["id"] for d in docs}
    assert "tiger-rust-unwrap" in ids
    assert "tiger-java-empty-catch" in ids
    # every rule stays on the shared harness contract
    for d in docs:
        assert d["metadata"]["category"] == "slop"


def test_rule_pack_parses_with_real_ast_grep():
    """The whole pack must be a valid ast-grep rule file — one invalid
    pattern silently kills the entire scan (exit 8), so this guard runs
    the real binary when it is available (npx fallback)."""
    import shutil as _shutil

    from polycheck.tools.astgrep import npx_command

    if not _shutil.which("ast-grep") and not _shutil.which("npx"):
        import pytest

        pytest.skip("ast-grep not available")
    cmd = [
        *(_shutil.which("ast-grep") and ["ast-grep"] or npx_command() + ["-p", "@ast-grep/cli", "ast-grep"]),
        "scan", "--rule", str(TigerStyleTool()._rules_path()),
    ]
    import subprocess

    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    # exit 8 = rule/config error; 0/1 = the pack is valid (findings or none)
    assert proc.returncode != 8, proc.stderr[-400:]
