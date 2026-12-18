"""Tests for the markdownlint-cli2 adapter — the parser is pinned to the
real v0.24.2 output shape captured live:

    seed.md:3 error MD001/heading-increment Heading levels ... [Expected: h2; Actual: h3]
    seed.md:9:11 error MD034/no-bare-urls Bare URL used [Context: "..."]

plus the four banner/summary lines, exit 0 = clean / exit 1 = findings.
"""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from conftest import expect_finding, expect_not_applicable, same_tool

from polycheck.config import Config
from polycheck.finding import Severity
from polycheck.tools.markdownlint import MarkdownlintTool, parse_markdownlint_output

_requires_cli2 = pytest.mark.skipif(
    shutil.which("markdownlint-cli2") is None and shutil.which("npx") is None,
    reason="markdownlint-cli2 neither installed nor npx available",
)

_REAL_OUTPUT = """\
seed.md:3 error MD001/heading-increment Heading levels should only increment by one level at a time [Expected: h2; Actual: h3]
seed.md:7 error MD024/no-duplicate-heading Multiple headings with the same content [Context: "Dup Title"]
seed.md:7 error MD025/single-title/single-h1 Multiple top-level headings in the same document [Context: "Dup Title"]
seed.md:9:11 error MD034/no-bare-urls Bare URL used [Context: "https://example.com"]
seed.md:11:15 error MD009/no-trailing-spaces Trailing spaces [Expected: 0 or 2; Actual: 3]
"""
def test_parser_reads_real_cli2_output():
    findings = parse_markdownlint_output(_REAL_OUTPUT, tool="markdownlint-cli2")

    assert len(findings) == 5
    by_rule = {f.rule: f for f in findings}
    assert set(by_rule) == {"MD001", "MD024", "MD025", "MD034", "MD009"}
    expect_finding(by_rule["MD034"], rule="MD034", file="seed.md",
                   line=9, column=11, severity=Severity.MEDIUM)
    expect_finding(by_rule["MD009"], rule="MD009", file="seed.md",
                   line=11, column=15, severity=Severity.MEDIUM)
    expect_finding(by_rule["MD001"], rule="MD001", file="seed.md",
                   severity=Severity.MEDIUM)

    jump = by_rule["MD001"]
    assert jump.column is None
    assert "Heading levels" in jump.message
    assert same_tool(findings, "markdownlint-cli2")


def test_parser_ignores_banner_and_summary_lines():
    text = (
        "markdownlint-cli2 v0.24.2 (markdownlint v0.42.2)\n"
        "Finding: **/*.md !node_modules\n"
        "Linting: 2 files\n"
        "Summary: 8 issues in 2 files\n" + _REAL_OUTPUT
    )
    findings = parse_markdownlint_output(text, tool="markdownlint-cli2")
    assert len(findings) == 5
    assert all(f.file and f.file.endswith(".md") for f in findings)


def test_md013_line_length_maps_to_low():
    findings = parse_markdownlint_output(
        "long.md:12:81 error MD013/line-length Line length [Expected: 80; Actual: 134]\n",
        tool="markdownlint-cli2",
    )
    assert findings[0].severity == Severity.LOW


def test_formatting_preference_rules_map_to_low():
    """List/table/spacing style is preference, not rot (measured on this
    repo: MD007 x120, MD031 x71, MD032 x68, MD004 x68, MD060 x32) —
    visible but never gate-relevant. Rot rules stay MEDIUM."""
    text = (
        "a.md:1 error MD007/ul-indent Unordered list indentation [Expected: 2; Actual: 4]\n"
        "a.md:2 error MD004/ul-style Unordered list style [Expected: dash; Actual: asterisk]\n"
        "a.md:3 error MD060/table-column-style Table column style [Expected: padded; Actual: compact]\n"
        "a.md:4 error MD022/blanks-around-headings Headings should be surrounded by blank lines\n"
        "a.md:5 error MD031/blanks-around-fences Fenced code blocks should be surrounded by blank lines\n"
        "a.md:6 error MD032/blanks-around-lists Lists should be surrounded by blank lines\n"
        "a.md:7 error MD024/no-duplicate-heading Multiple headings with the same content\n"
    )
    by_rule = {
        f.rule: f for f in parse_markdownlint_output(text, tool="markdownlint-cli2")
    }
    for style_rule in ("MD007", "MD004", "MD060", "MD022", "MD031", "MD032"):
        assert by_rule[style_rule].severity == Severity.LOW, style_rule
    assert by_rule["MD024"].severity == Severity.MEDIUM


def test_not_applicable_without_markdown(tmp_path: Path):
    expect_not_applicable(MarkdownlintTool(config=Config()), tmp_path, "markdown")


def test_applicable_with_readme(tmp_path: Path):
    (tmp_path / "README.md").write_text("# ok\n", encoding="utf-8")
    tool = MarkdownlintTool(config=Config())
    assert tool.is_applicable(tmp_path) is True


def test_unexpected_exit_code_raises(tmp_path: Path, monkeypatch):
    """exit 0 = clean, exit 1 = findings; anything else is a run error
    that must surface (gitleaks precedent), never parse as silence."""

    class _Out:
        returncode = 2
        stdout = ""
        stderr = "boom: bad config"

    monkeypatch.setattr("polycheck.tools.base.subprocess.run", lambda *a, **k: _Out())
    (tmp_path / "README.md").write_text("# ok\n", encoding="utf-8")

    with pytest.raises(RuntimeError, match="boom"):
        MarkdownlintTool(config=Config()).run(tmp_path)


@_requires_cli2
def test_live_run_skips_nested_node_modules(tmp_path: Path):
    """The #node_modules negation must prune nested node_modules too —
    a monorepo's dependency docs flooded real reports with 104k
    findings (external live test #10, ionic-vue-new)."""
    (tmp_path / "docs.md").write_text(
        "# Title\n\n### Skipped Level\n", encoding="utf-8"
    )
    nm = tmp_path / "client" / "node_modules" / "pkg"
    nm.mkdir(parents=True)
    (nm / "broken.md").write_text(
        "# Dup\n\n# Dup\n\nBad: https://example.com\n", encoding="utf-8"
    )

    findings = MarkdownlintTool(config=Config()).run(tmp_path)

    assert not any("node_modules" in (f.file or "") for f in findings), (
        "nested node_modules must never be linted"
    )
    assert any(f.rule == "MD001" for f in findings), "the real defect is still found"


@_requires_cli2
def test_live_run_flags_seeded_defects(tmp_path: Path):
    """Real run: the four backlog defects are caught, MD013 stays muted
    by the adapter's base config, and paths stay repo-relative."""
    (tmp_path / "docs.md").write_text(
        "# Title\n"
        "\n"
        "### Skipped Level\n"
        "\n"
        "## Dup Title\n"
        "\n"
        "## Dup Title\n"
        "\n"
        "Link: https://example.com\n"
        "Trailing space \n",
        encoding="utf-8",
    )

    findings = MarkdownlintTool(config=Config()).run(tmp_path)

    rules = {f.rule for f in findings}
    assert {"MD001", "MD024", "MD034", "MD009"} <= rules, rules
    assert not any(f.rule == "MD013" for f in findings), (
        "MD013 must be muted by the adapter's base config"
    )
    for f in findings:
        assert f.file == "docs.md", f"repo-relative paths only: {f.file}"
        assert f.line and f.line >= 1
