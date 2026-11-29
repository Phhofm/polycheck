"""The shared gcc-like parser — one parser for the shellcheck / hadolint
/ actionlint output family (duplicate-structure consolidation)."""
from __future__ import annotations

from polycheck.finding import Category, Severity
from polycheck.tools.base import parse_gcc_like


def test_parses_shellcheck_shape():
    findings = parse_gcc_like(
        "scripts/x.sh:3:7: warning: Quote this [SC2046]",
        tool="shellcheck",
        category=Category.LINT,
        severity_map={"warning": Severity.MEDIUM},
    )
    f = findings[0]
    assert (f.file, f.line, f.column) == ("scripts/x.sh", 3, 7)
    assert f.severity is Severity.MEDIUM
    assert f.rule == "SC2046"


def test_parses_hadolint_shape_without_column():
    findings = parse_gcc_like(
        "Dockerfile:23 warning: pin versions [DL3008]",
        tool="hadolint",
        category=Category.LINT,
        severity_map={"warning": Severity.MEDIUM},
    )
    f = findings[0]
    assert (f.file, f.line, f.column) == ("Dockerfile", 23, None)
    assert f.rule == "DL3008"


def test_parses_actionlint_shape_without_severity():
    findings = parse_gcc_like(
        '.github/workflows/ci.yml:9:5: unexpected key "runz" [syntax_check]',
        tool="actionlint",
        category=Category.LINT,
        default_rule="syntax_check",
        default_severity=Severity.MEDIUM,
    )
    f = findings[0]
    assert (f.file, f.line, f.column) == (".github/workflows/ci.yml", 9, 5)
    assert f.rule == "syntax_check"
    assert f.severity is Severity.MEDIUM
