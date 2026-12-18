"""Lighthouse adapter tests — parser pinned against REAL Lighthouse 12
output (captured 2026-12-18 on a seeded page with an unlabeled button,
an img without alt and a document.write; the fixture in
tests/resources/ is a verbatim trimmed subset of that run)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from polycheck.finding import Category, Severity
from polycheck.tools.lighthouse import LighthouseTool, chrome_binary

_FIXTURE = Path(__file__).parent / "resources" / "lighthouse-fixture.json"


def _tool() -> LighthouseTool:
    return LighthouseTool()


def _parse():
    """(findings, tool) — the same instance that parsed, so scan_metrics
    set during the parse is visible to the caller."""
    report = json.loads(_FIXTURE.read_text(encoding="utf-8"))
    tool = _tool()
    return tool._parse(report, "http://127.0.0.1:8899/index.html"), tool


def _findings() -> list:
    return _parse()[0]


def test_failed_audits_become_findings():
    findings = _findings()
    rules = {f.rule for f in findings}
    assert "button-name" in rules and "image-alt" in rules
    assert "document-title" not in rules  # score 1 → passing, no finding


def test_severity_mapping_score_zero_is_medium():
    findings = {f.rule: f for f in _findings()}
    assert findings["button-name"].severity == Severity.MEDIUM


def test_a11y_findings_carry_accessibility_category():
    findings = {f.rule: f for f in _findings()}
    assert findings["button-name"].category == Category.ACCESSIBILITY


def test_file_is_the_page_path_line_zero():
    findings = _findings()
    assert all(f.file == "/index.html" and f.line == 0 for f in findings)


def test_scan_metrics_carry_scores_and_core_web_vitals():
    _, tool = _parse()
    metrics = tool.scan_metrics
    assert metrics["score_performance"] == 1
    assert metrics["score_accessibility"] == pytest.approx(0.48)
    assert "lcp_ms" in metrics and "cls" in metrics


def test_runtime_error_is_a_loud_failure():
    report = {"runtimeError": {"message": "Chrome prevented page load"},
              "categories": {}, "audits": {}}
    with pytest.raises(RuntimeError, match="Chrome prevented page load"):
        _tool()._parse(report, "http://127.0.0.1:1/")


def test_informative_and_manual_audits_are_skipped():
    report = {"runtimeError": None, "requestedUrl": "http://x/",
              "categories": {},
              "audits": {
                  "informative-thing": {"score": None,
                                        "scoreDisplayMode": "informative",
                                        "title": "Inf"},
                  "manual-thing": {"score": None, "scoreDisplayMode": "manual",
                                   "title": "Man"},
              }}
    assert _tool()._parse(report, "http://x/") == []


def test_is_applicable_needs_a_web_surface(tmp_path: Path):
    assert _tool().is_applicable(tmp_path) is False
    (tmp_path / "index.html").write_text("<h1>x</h1>", encoding="utf-8")
    assert _tool().is_applicable(tmp_path) is True


def test_chrome_binary_found_or_none():
    # on a machine without Chrome this stays None — the adapter reports
    # not installed with a browser hint either way
    name = chrome_binary()
    assert name is None or "chrom" in name
