"""Tests for the clippy adapter — Rust lints via cargo clippy JSON."""
from __future__ import annotations

import json
from pathlib import Path

from conftest import expect_not_applicable

from polycheck.tools.clippy import ClippyTool

_CARGO_TOML = """\
[package]
name = "verify"
version = "0.1.0"
edition = "2021"
"""

_MAIN_RS = """\
fn main() {
    let flag = true;
    if flag == true {
        println!("hello");
    }
}
"""

# One realistic clippy compiler-message line (NDJSON, abridged but
# shape-faithful: level/code/message/spans with a primary span).
_CLIPPY_LINE = json.dumps(
    {
        "reason": "compiler-message",
        "message": {
            "rendered": "warning: equality checks against true are unnecessary",
            "code": {"code": "clippy::bool_comparison", "explanation": None},
            "level": "warning",
            "message": "equality checks against true are unnecessary",
            "spans": [
                {
                    "file_name": "src/main.rs",
                    "is_primary": True,
                    "line_start": 3,
                    "line_end": 3,
                    "column_start": 8,
                    "column_end": 20,
                }
            ],
        },
    }
)

_ERROR_LINE = json.dumps(
    {
        "reason": "compiler-message",
        "message": {
            "code": {"code": "E0425", "explanation": None},
            "level": "error",
            "message": "cannot find value `x` in this scope",
            "spans": [
                {
                    "file_name": "src/main.rs",
                    "is_primary": True,
                    "line_start": 2,
                    "line_end": 2,
                    "column_start": 9,
                    "column_end": 10,
                }
            ],
        },
    }
)





def test_applicable_with_cargo_toml(tmp_path: Path):
    (tmp_path / "Cargo.toml").write_text(_CARGO_TOML, encoding="utf-8")
    assert ClippyTool().is_applicable(tmp_path) is True


def test_not_applicable_without_cargo_toml(tmp_path: Path):
    expect_not_applicable(ClippyTool(), tmp_path, "Cargo.toml")


def test_parses_clippy_warning_with_primary_span():
    findings = ClippyTool()._parse_lines([_CLIPPY_LINE])
    assert len(findings) == 1
    f = findings[0]
    assert f.rule == "clippy::bool_comparison"
    assert f.severity.name == "MEDIUM"
    assert f.file == "src/main.rs"
    assert f.line == 3
    assert "equality checks" in f.message


def test_maps_compiler_error_to_high():
    (f,) = ClippyTool()._parse_lines([_ERROR_LINE])
    assert f.severity.name == "HIGH"
    assert f.rule == "E0425"


def test_skips_non_message_and_non_diagnostic_lines():
    noise = [
        json.dumps({"reason": "compiler-artifact", "target": {}}),
        "   Compiling verify v0.1.0",
        "",
    ]
    assert ClippyTool()._parse_lines(noise) == []


def test_e2e_real_clippy_on_seeded_crate(tmp_path: Path):
    """Local Rust toolchain required (cargo + clippy component); the
    seeded `flag == true` must yield the bool_comparison lint. The
    findings run through the runner's path normalization — on Windows
    cargo reports backslash separators (CI, live 2026-12-18)."""
    from polycheck.runner import normalize_finding_paths

    if __import__("shutil").which("cargo") is None:
        __import__("pytest").skip("cargo not on PATH")
    (tmp_path / "Cargo.toml").write_text(_CARGO_TOML, encoding="utf-8")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "main.rs").write_text(_MAIN_RS, encoding="utf-8")
    findings = ClippyTool().run(tmp_path)
    normalize_finding_paths(findings, tmp_path)
    assert any(
        f.rule == "clippy::bool_comparison" and f.file == "src/main.rs"
        for f in findings
    ), [f.rule for f in findings]
