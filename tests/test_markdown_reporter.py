from __future__ import annotations

from pathlib import Path

from conftest import make_finding

from polycheck.finding import Category, Finding, Severity
from polycheck.reporters import markdown_reporter


def _audit(rule: str, pkg: str, rng: str, sev: str,
           fixable: bool = True) -> Finding:
    """One npm-audit advisory finding for the grouping test."""
    return Finding(
        tool="npm-audit", rule=rule, severity=Severity[sev],
        category=Category.SECURITY,
        message=f"{pkg} {rng}: advisory {rule}",
        file=pkg, line=0, column=0, fixable=fixable,
        fix_command=f"npm install {pkg}@latest" if fixable else None,
        doc_url=None,
    )


def test_npm_audit_findings_are_grouped_by_package(tmp_path: Path):
    """~500 npm-audit advisories read as ~10 package groups: one row per
    package+range with advisory count, max severity, and the fix
    command (field case: ionic-vue's 500-row audit flood)."""
    findings = (
        [_audit(f"12511{i}", "tar", "<=8.0.1", "CRITICAL") for i in range(10)]
        + [_audit(f"1243{i}", "vite", "8.3.0 - 8.3.6", "HIGH") for i in range(2)]
        + [_audit("1109551", "tar-fs", "2.0.0 - 2.1.3", "HIGH", fixable=False)]
        + [make_finding("R1", file="a.py")]
    )
    report_dir = tmp_path / "reports"
    written = markdown_reporter.render(
        tmp_path, findings, [], report_dir=report_dir)

    md = "\n".join(p.read_text(encoding="utf-8") for p in written)
    assert "Dependency vulnerabilities" in md
    assert "| tar | <=8.0.1 | 10 | CRITICAL |" in md
    assert "| vite | 8.3.0 - 8.3.6 | 2 | HIGH |" in md
    assert "| tar-fs | 2.0.0 - 2.1.3 | 1 | HIGH | manual" in md
    assert "npm install tar@latest" in md
    # the group section appears once, not per advisory
    assert md.count("Dependency vulnerabilities") == 1
