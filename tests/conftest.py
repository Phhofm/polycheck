"""Shared test helpers (wave 4: the fixture idioms scb-check flags).

Scope note: these exist so the repeated Finding-construction and
field-assertion idioms live in exactly one place. Adapters with
genuinely different fixture semantics keep their local builders.
"""
from __future__ import annotations

import subprocess

from polycheck.finding import Category, Finding, Severity


def cli_app():
    """The typer application for CliRunner tests (lazy import so
    collection stays fast)."""
    from polycheck.cli import app

    return app


def make_finding(
    rule: str,
    *,
    file: str | None = "a.py",
    line: int = 1,
    severity: Severity = Severity.MEDIUM,
    tool: str = "t",
    category: Category = Category.LINT,
    message: str | None = None,
) -> Finding:
    """The shared Finding builder for report/CLI/history tests."""
    return Finding(
        tool=tool,
        rule=rule,
        severity=severity,
        category=category,
        message=message or rule,
        file=file,
        line=line,
    )


def expect_finding(
    finding: Finding,
    *,
    rule: str | None = None,
    file: str | None = None,
    line: int | None = None,
    column: int | None = None,
    severity: Severity | None = None,
    tool: str | None = None,
    category: Category | None = None,
) -> None:
    """Assert one finding's fields; None skips the field."""
    checks = (
        ("rule", rule), ("file", file), ("line", line),
        ("column", column), ("severity", severity), ("tool", tool),
        ("category", category),
    )
    for name, expected in checks:
        if expected is None:
            continue
        actual = getattr(finding, name)
        assert actual == expected, f"{name}: {actual!r} != {expected!r}"


def by_rule(findings) -> dict:
    """Findings keyed by rule (rules are unique within one scan)."""
    return {f.rule: f for f in findings}


def same_tool(findings, tool: str) -> bool:
    """True when every finding came from the one expected tool."""
    return all(f.tool == tool for f in findings)


def stub_subprocess_run(
    monkeypatch, module: str, *, returncode: int = 0,
    stdout: str = "", stderr: str = "",
) -> dict:
    """Point ``polycheck.tools.<module>.subprocess.run`` at a fixed
    CompletedProcess — the adapter-test stand-in for a tool run.
    Returns the argv-capture dict (``captured["cmd"]``)."""
    captured: dict = {}

    def fake_run(cmd, **kwargs):
        captured["cmd"] = list(cmd)
        return subprocess.CompletedProcess(cmd, returncode, stdout=stdout, stderr=stderr)

    monkeypatch.setattr(f"polycheck.tools.{module}.subprocess.run", fake_run)
    return captured


def expect_exit_code(findings, threshold: str, expected: int) -> None:
    """The CLI's _exit_code contract over a finding list."""
    from polycheck.cli import _exit_code

    assert _exit_code(findings, threshold) == expected


def expect_not_applicable(tool, tmp_path, token: str) -> None:
    """The applicability + reason contract of a manifest-gated adapter."""
    assert tool.is_applicable(tmp_path) is False
    reason = tool.not_applicable_reason(tmp_path)
    assert reason and token in reason


def expect_applicable(tool, tmp_path, manifest: str, content: str) -> None:
    """The applicable/reason-None contract of a manifest-gated adapter."""
    (tmp_path / manifest).write_text(content, encoding="utf-8")
    assert tool.is_applicable(tmp_path) is True
    assert tool.not_applicable_reason(tmp_path) is None


def one(findings: list, **fields) -> Finding:
    """The single finding matching the given fields (asserts exactly one)."""
    matches = [
        f for f in findings
        if all(getattr(f, key) == value for key, value in fields.items())
    ]
    assert len(matches) == 1, f"expected one {fields}, got {len(matches)}"
    return matches[0]
