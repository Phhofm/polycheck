"""axe-core adapter tests — parser pinned against REAL @axe-core/cli
4.14.1 output (captured 2026-12-18 on the seeded fixture page; verbatim
in tests/resources/axe-fixture.json)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from polycheck.finding import Category, Severity
from polycheck.tools.axe_core import AxeCoreTool

_FIXTURE = Path(__file__).parent / "resources" / "axe-fixture.json"


def _parse():
    """(findings, tool) — the same instance that parsed, so scan_metrics
    set during the parse is visible to the caller."""
    results = json.loads(_FIXTURE.read_text(encoding="utf-8"))
    tool = AxeCoreTool()
    return tool._parse(results, "http://127.0.0.1:8899/index.html"), tool


def _findings() -> list:
    return _parse()[0]


def test_violations_become_findings():
    findings = _findings()
    rules = {f.rule for f in findings}
    assert {"button-name", "image-alt", "html-has-lang"} <= rules
    assert len(findings) == 6  # the fixture's violation count


def test_impact_severity_mapping():
    by_rule = {f.rule: f for f in _findings()}
    assert by_rule["button-name"].severity == Severity.HIGH      # critical
    assert by_rule["html-has-lang"].severity == Severity.MEDIUM  # serious
    assert by_rule["landmark-one-main"].severity == Severity.LOW  # moderate


def test_category_and_doc_url():
    by_rule = {f.rule: f for f in _findings()}
    assert by_rule["button-name"].category == Category.ACCESSIBILITY
    assert (by_rule["button-name"].doc_url or "").startswith(
        "https://dequeuniversity.com/rules/axe/")


def test_file_is_the_page_path():
    assert all(f.file == "/index.html" and f.line == 0 for f in _findings())


def test_scan_metrics_count_elements():
    _, tool = _parse()
    metrics = tool.scan_metrics
    assert metrics["rules_violated"] == 6
    assert metrics["violations"] >= 6


def test_non_array_payload_is_a_loud_failure():
    with pytest.raises(RuntimeError, match="no JSON result array"):
        AxeCoreTool()._parse({"error": "junk"}, "http://x/")


def test_is_applicable_needs_a_web_surface(tmp_path: Path):
    tool = AxeCoreTool()
    assert tool.is_applicable(tmp_path) is False
    # a dev script alone no longer qualifies: serving a dir without
    # index.html would 404 the audit — a PAGE (own or built) is required
    (tmp_path / "package.json").write_text(
        json.dumps({"scripts": {"dev": "vite"}}), encoding="utf-8")
    reason = tool.not_applicable_reason(tmp_path)
    assert reason and "index.html" in reason
    (tmp_path / "index.html").write_text("<h1>x</h1>", encoding="utf-8")
    assert tool.is_applicable(tmp_path) is True
