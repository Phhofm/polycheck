"""Tests for the post-scan concentration diagnostics: a tool whose
findings concentrate in gitignored-committed files or build-output
trees gets a hint naming the exclusion mechanism (field case: 99 % of
eslint findings in the committed PDF.js build, 81 k cspell findings
without config)."""
from __future__ import annotations

import subprocess
from pathlib import Path

from conftest import make_finding

from polycheck.diagnostics import concentration_hints
from polycheck.finding import Category


def _git(repo: Path, *argv: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *argv],
        cwd=repo, check=True, capture_output=True,
    )


def test_hint_for_gitignored_committed_build_files(tmp_path: Path):
    def git(*argv):
        _git(tmp_path, *argv)

    (tmp_path / ".gitignore").write_text("android/\nios/\n")
    bundle = tmp_path / "android" / "bundle.js"
    bundle.parent.mkdir(parents=True)
    for i in range(120):
        (tmp_path / f"src{i}.js").write_text(f"var x{i} = 1;\n")
        (bundle.parent / f"b{i}.js").write_text("minified();\n")
    git("init", "-q")
    git("add", "-A", "-f")
    git("commit", "-q", "-m", "init")

    findings = [make_finding(f"R{i}", file=f"src{i}.js", tool="eslint")
                for i in range(20)]
    findings += [make_finding("S3776", file=f"android/b{i}.js", tool="eslint")
                 for i in range(120)]

    hints = concentration_hints(findings, tmp_path)
    print('HINTS:', hints)

    assert any("eslint" in h and "android" in h for h in hints)
    assert any("ignorePatterns" in h or ".eslintignore" in h for h in hints)


def test_no_hint_when_findings_are_well_distributed(tmp_path: Path):
    for i in range(30):
        (tmp_path / f"src{i}.js").write_text(f"var x{i} = 1;\n")
    findings = [make_finding(f"R{i}", file=f"src{i}.js", tool="eslint")
                for i in range(30)]

    assert concentration_hints(findings, tmp_path) == []


def test_no_hint_below_minimum_count(tmp_path: Path):
    (tmp_path / "android").mkdir()
    (tmp_path / "android" / "b.js").write_text("minified();\n")
    (tmp_path / "a.js").write_text("x;\n")
    findings = [make_finding("R", file="android/b.js", tool="eslint")] * 5 \
        + [make_finding("R2", file="a.js", tool="eslint")] * 2

    assert concentration_hints(findings, tmp_path) == []


def test_hint_names_the_tools_own_config_mechanism():
    findings = [make_finding("unknown-word",
                             file=f"public/b{i}.js", tool="cspell") for i in range(120)]
    findings += [make_finding("unknown-word",
                              file=f"src{i}.ts", tool="cspell") for i in range(20)]

    hints = concentration_hints(findings, Path.cwd())

    assert any("cspell.json" in h for h in hints)


def test_concentration_hints_reach_cli_and_markdown(tmp_path: Path, monkeypatch):
    """The diagnostics surface in both consumption points: the CLI's
    diagnostics section and the markdown report."""
    from conftest import cli_app as _app
    from typer.testing import CliRunner

    from polycheck.registry import ToolRegistry
    from polycheck.tools.base import Tool

    class _FloodTool(Tool):
        name = "flood"
        category = Category.LINT
        languages = []
        universal = True

        def is_applicable(self, repo):
            return True

        def is_installed(self):
            return True

        def run(self, repo):
            return [make_finding(f"F{i}", file="android/b.js", tool="flood")
                    for i in range(150)]

    import subprocess
    (tmp_path / ".gitignore").write_text("android/\n")
    (tmp_path / "android").mkdir()
    (tmp_path / "android" / "b.js").write_text("minified();\n")
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)

    reg = ToolRegistry()
    reg.register(_FloodTool)
    monkeypatch.setattr("polycheck.cli.default_registry", reg)

    result = CliRunner().invoke(
        _app(), ["run", str(tmp_path), "--tool", "flood",
                 "--fail-on", "CRITICAL"])

    assert result.exit_code == 0, result.output
    assert "Concentration hints" in result.output
    assert "android" in result.output

    report = (tmp_path / "polycheck-reports" / "polycheck-report.md") \
        .read_text(encoding="utf-8")
    assert "### Concentration hints" in report
    assert "android" in report


def _gitleaks_finding(path: str):
    from polycheck.finding import Severity

    return make_finding("generic-api-key", file=path, tool="gitleaks",
                        severity=Severity.CRITICAL)


def test_gitleaks_hint_for_test_fixture_clusters(tmp_path: Path):
    """Field case (ionic-vue, 2026-12-22): gitleaks CRITICALs clustered
    in committed *.spec.ts test files — fake secrets in fixtures. The
    repo-side allowlist is a .gitleaksignore paths entry; the hint
    names it. Test clusters are NOT the build-tree case (they are
    tracked, small) so this hint has its own tighter floor."""
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    findings = [_gitleaks_finding(f"src/x{i}.spec.ts") for i in range(12)]
    hints = concentration_hints(findings, tmp_path)
    assert any(".gitleaksignore" in h and "spec.ts" in h for h in hints), hints


def test_no_gitleaks_hint_when_findings_spread_over_src(tmp_path: Path):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    findings = [_gitleaks_finding(f"src/m{i}.ts") for i in range(12)]
    assert concentration_hints(findings, tmp_path) == []
