"""Codebase scoring — the dashboard's rating formula, in one place.

The formula (v1, calibrated; mirrored in DOCS.md):

    weighted findings = CRIT×10 + HIGH×3 + MED×0.5 + LOW×0.1 + INFO×0.05
    density = weighted / kLOC
    score = max(0, 100 − round(density × 2))     (the 2× scale is the
    v1 calibration constant — see DOCS)
    Grades: ≥90 A · ≥75 B · ≥50 C · <50 D.

Three caps sit on top of the density score and are applied in order:

1. Severity cap — density dilution must not promote open work. One
   open CRITICAL caps the score at 49 (D), an open HIGH at 89 (B).
2. Any-finding cap — ANY open finding, even LOW, caps at 99: a perfect
   100 is reserved for zero open findings of any severity. LOW findings
   are real quality signal too (the tiger-style rules ride in the LOW
   tail), so a spotless-but-for-LOW repo is a 99, not a 100 — 100
   should be an achievement, not a rounding artifact of the density
   formula (which would otherwise round 99.5 up to 100 with a big
   enough repo diluting the last few findings).
3. Triviality cap — below 100 LOC nothing is measured yet, so the
   rating caps at B: write some code, then earn the 100.

``score_from_snapshot`` measures the *untriaged* state: ``exclude`` is
the set of baselined fingerprints (accepted decisions are not open
work). Honest scope: v1 counts every untriaged finding — config-noise
(cspell/markdownlint on unconfigured repos) dominates until baselined;
the score is designed to move as you triage.
"""
from __future__ import annotations

from collections import Counter
from pathlib import Path

from .runner import load_baseline

SEV_ORDER = {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2, "LOW": 3, "INFO": 4}
SEV_SHORT = {"CRITICAL": "CRIT", "HIGH": "HIGH", "MEDIUM": "MED", "LOW": "LOW", "INFO": "INFO"}


def _grade(score: int) -> str:
    """The A/B/C/D grade ladder for a density score inside its
    severity band."""
    if score >= 90:
        return "A"
    if score >= 75:
        return "B"
    if score >= 50:
        return "C"
    return "D"


def _severity_cap(sev: dict, score: int) -> int:
    """Severity caps: density dilution must not promote open work.

    - CRITICAL open → cap 49 (D)
    - HIGH open → cap 89 (B)
    - ANY finding open, even LOW → cap 99: a perfect 100 is reserved
      for zero open findings of any severity (see the module docstring).
    """
    if sev.get("CRITICAL", 0):
        return min(score, 49)
    if sev.get("HIGH", 0):
        return min(score, 89)
    total_open = sum(sev.values())
    if total_open:
        return min(score, 99)
    return score


def _triviality_cap(repo_loc: int | None, score: int) -> int:
    """An empty or near-empty codebase must not earn a perfect score:
    there is nothing measured yet. Below 100 LOC the rating caps at B —
    write some code, then earn the 100."""
    if repo_loc is not None and repo_loc < 100:
        return min(score, 89)
    return score


def _score_for_page(
    report_dir: Path, snap: dict, historical: bool,
) -> dict:
    """The page's score: the untriaged state against the CURRENT baseline
    for the current dashboard; historical pages keep the score recorded
    at scan time (that scan's baseline, not today's)."""
    if historical:
        recorded = snap.get("score")
        if isinstance(recorded, dict) and recorded.get("score") is not None:
            return recorded
    return score_from_snapshot(
        snap, snap.get("repo_loc"), exclude=load_baseline(report_dir))


def score_from_snapshot(
    snap: dict, repo_loc: int | None, exclude: set[str] | None = None,
) -> dict:
    """Codebase rating, Lighthouse-style but with a documented formula —
    see the module docstring for weights, caps, and calibration.

    ``exclude`` is the set of baselined fingerprints: the score measures
    the *untriaged* state, so baselined findings (accepted decisions)
    are not open work and do not move the score. Requires the snapshot's
    per-finding rows; without them the raw severity counts stay the
    basis.
    """
    sev: dict = snap.get("by_severity", {})
    if exclude:
        rows = snap.get("findings") or []
        if rows:
            open_rows = [r for r in rows
                         if r.get("fingerprint") not in exclude]
            sev = dict(Counter(r.get("severity") for r in open_rows))
    weighted = (
        sev.get("CRITICAL", 0) * 10
        + sev.get("HIGH", 0) * 3
        + sev.get("MEDIUM", 0) * 0.5
        + sev.get("LOW", 0) * 0.1
        + sev.get("INFO", 0) * 0.05
    )
    if not repo_loc or repo_loc <= 0:
        return {"score": None, "grade": None, "weighted": weighted, "density": None}
    density = weighted / max(1.0, repo_loc / 1000)
    score = _severity_cap(sev, max(0, round(100 - density * 2)))
    score = _triviality_cap(repo_loc, score)
    grade = _grade(score)
    return {"score": score, "grade": grade, "weighted": int(weighted),
            "density": round(density, 2)}
