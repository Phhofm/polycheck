"""The history.py module split (2026-12-21): History, Scoring,
Dashboard-HTML, Review-UI live in their own modules.

Guards: scoring is documented and behaviorally pinned; history.py is
thin; the page generators have their real homes.
"""
from __future__ import annotations

from pathlib import Path

import polycheck.scoring as scoring


def test_scoring_module_exists_and_is_documented():
    assert scoring.__doc__ is not None
    for needle in ("CRIT×10", "HIGH×3", "MED×0.5", "LOW×0.1", "INFO×0.05",
                   "density", "cap"):
        assert needle in scoring.__doc__, f"docstring lacks {needle!r}"
    for name in ("score_from_snapshot", "SEV_ORDER", "SEV_SHORT",
                 "_grade", "_severity_cap", "_triviality_cap",
                 "_score_for_page"):
        assert hasattr(scoring, name), name


def test_scoring_formula_behavior_pinned():
    # 1 CRITICAL open in a 1000-LOC repo: weighted 10, density 10,
    # raw score 80 — but an open CRITICAL caps at 49 (grade D).
    snap = {"by_severity": {"CRITICAL": 1}}
    out = scoring.score_from_snapshot(snap, 1000)
    assert out["score"] == 49 and out["grade"] == "D"
    # A spotless-but-for-one-LOW repo is a 99, never 100.
    out = scoring.score_from_snapshot({"by_severity": {"LOW": 1}}, 1000)
    assert out["score"] == 99 and out["grade"] == "A"
    # Zero findings: 100/A.
    out = scoring.score_from_snapshot({"by_severity": {}}, 1000)
    assert out["score"] == 100 and out["grade"] == "A"
    # No LOC measured: honest None.
    out = scoring.score_from_snapshot({"by_severity": {}}, None)
    assert out["score"] is None and out["grade"] is None


def test_history_module_is_thin():
    lines = (Path(__file__).parent.parent / "src" / "polycheck"
             / "history.py").read_text(encoding="utf-8").splitlines()
    assert len(lines) < 700, (
        f"history.py regrew to {len(lines)} lines — the module split "
        "puts page HTML in dashboard.py/review_page.py and the score "
        "in scoring.py")


def test_page_generators_live_in_their_homes():
    from polycheck.dashboard import (
        generate_dashboard,
    )
    from polycheck.review_page import REVIEW_PAGE_TEMPLATE, generate_review_page

    assert callable(generate_dashboard)
    assert callable(generate_review_page)
    assert "{{" not in REVIEW_PAGE_TEMPLATE
