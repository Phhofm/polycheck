"""Monorepo / subpackage discovery — the 2026-11-30 backlog item 1.

A monorepo with `client/` + `server/` and NO root package.json /
tsconfig.json / pyproject.toml must still be scanned by the
manifest-anchored adapters: they run per subpackage and report paths
repo-relative. The runner additionally normalizes any absolute path a
tool leaks (observed live: ruff printed /tmp/... in a scan of an
absolute-path repo).
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from polycheck.config import Config
from polycheck.finding import Category, Severity
from polycheck.tools.base import discover_subpackages


def _make_pkg(base: Path, rel: str, *, pkg: bool = False, py: bool = False,
              ts: bool = False) -> None:
    d = base / rel
    d.mkdir(parents=True, exist_ok=True)
    if pkg:
        (d / "package.json").write_text('{"name": "x", "private": true}')
    if py:
        (d / "pyproject.toml").write_text('[project]\nname = "x"\n')
    if ts:
        (d / "tsconfig.json").write_text("{}")


def test_discover_subpackages_finds_markers_in_named_subdirs(tmp_path: Path):
    _make_pkg(tmp_path, "client", pkg=True)
    _make_pkg(tmp_path, "server", py=True)

    found = {str(p) for p in discover_subpackages(tmp_path, ("package.json", "pyproject.toml"))}
    assert found == {"client", "server"}


def test_discover_subpackages_includes_root_marker(tmp_path: Path):
    _make_pkg(tmp_path, ".", pkg=True)
    _make_pkg(tmp_path, "packages/app", pkg=True)

    found = {p.as_posix() for p in discover_subpackages(tmp_path, ("package.json",))}
    assert found == {".", "packages/app"}, "root package.json keeps root-scoped behavior"


def test_discover_subpackages_prunes_vendored_and_hidden(tmp_path: Path):
    _make_pkg(tmp_path, "client", pkg=True)
    _make_pkg(tmp_path, "client/node_modules/pkg", pkg=True)
    _make_pkg(tmp_path, ".git/hooks", pkg=True)
    _make_pkg(tmp_path, ".venv/lib/pkg", pkg=True)
    _make_pkg(tmp_path, "polycheck-reports/deep", pkg=True)

    found = {str(p) for p in discover_subpackages(tmp_path, ("package.json",))}
    assert found == {"client"}, "generated/vendored/hidden trees are not subpackages"


def test_discover_subpackages_no_marker_anywhere(tmp_path: Path):
    _make_pkg(tmp_path, "client")
    assert discover_subpackages(tmp_path, ("package.json",)) == []


def test_runner_normalizes_absolute_paths(tmp_path: Path):
    """A tool leaking an absolute path under the repo (ruff did, live,
    2026-11-30) must not reach the report unnormalized."""
    from polycheck.finding import Finding
    from polycheck.runner import normalize_finding_paths

    repo = tmp_path / "monorepo"
    _make_pkg(repo, "server", py=True)
    (repo / "server" / "app.py").write_text("x = 1\n")
    outside = tmp_path / "elsewhere" / "leak.py"

    findings = [
        Finding(tool="t", rule="r", severity=Severity.LOW, category=Category.LINT,
                message="m", file=str(repo / "server" / "app.py"), line=1),
        Finding(tool="t", rule="r", severity=Severity.LOW, category=Category.LINT,
                message="m", file=str(outside), line=1),
        Finding(tool="t", rule="r", severity=Severity.LOW, category=Category.LINT,
                message="m", file="already/relative.py", line=1),
        Finding(tool="t", rule="r", severity=Severity.LOW, category=Category.LINT,
                message="m", file=None, line=1),
    ]
    normalize_finding_paths(findings, repo)

    assert findings[0].file == "server/app.py"
    assert findings[1].file == str(outside).replace("\\", "/"), \
        "outside the repo: left as-is (separators normalized)"
    assert findings[2].file == "already/relative.py"
    assert findings[3].file is None


def test_runner_normalizes_windows_backslash_paths():
    """Windows tool output (clippy on CI, live 2026-12-18) reports
    backslash separators; the report schema's file field is POSIX-style
    so dashboards, fingerprints, and path assertions stay portable."""
    from polycheck.finding import Finding
    from polycheck.runner import normalize_finding_paths

    findings = [
        Finding(tool="t", rule="r", severity=Severity.LOW, category=Category.LINT,
                message="m", file="src\\main.rs", line=1),
        Finding(tool="t", rule="r", severity=Severity.LOW, category=Category.LINT,
                message="m", file="nested\\dir\\app.py", line=1),
    ]
    normalize_finding_paths(findings, Path("."))
    assert findings[0].file == "src/main.rs"
    assert findings[1].file == "nested/dir/app.py"


def test_knip_runs_per_subpackage_and_prefixes_paths(monkeypatch, tmp_path: Path):
    """One knip run per package.json-bearing subpackage, cwd set to the
    subpackage, findings prefixed with the subpackage dir."""
    from polycheck.tools.knip import KnipTool

    _make_pkg(tmp_path, "client", pkg=True)
    _make_pkg(tmp_path, "server", py=True)
    payload = json.dumps(
        {"issues": [{"file": "app.js", "files": [{"name": "app.js"}],
                     "dependencies": [], "devDependencies": [], "binaries": []}]}
    )
    seen: list[tuple[str, list[str]]] = []

    def fake_run(argv, **kwargs):
        seen.append((str(kwargs["cwd"]), list(argv)))

        class _Out:
            returncode = 1
            stdout = payload
            stderr = ""

        return _Out()

    monkeypatch.setattr(
        "polycheck.tools.knip.shutil.which",
        lambda name: "/usr/bin/npx" if name == "npx" else None,
    )
    monkeypatch.setattr("polycheck.tools.base.subprocess.run", fake_run)

    findings = KnipTool(config=Config()).run(tmp_path)

    assert len(seen) == 1, "only the package.json-bearing subpackage runs"
    assert seen[0][0].endswith("client"), "knip runs with cwd=client"
    assert findings[0].file == "client/app.js", "paths become repo-relative"


def test_depcheck_and_deptry_per_subpackage(monkeypatch, tmp_path: Path):
    from polycheck.tools.depcheck import DepcheckTool
    from polycheck.tools.deptry import DeptryTool

    _make_pkg(tmp_path, "client", pkg=True)
    _make_pkg(tmp_path, "server", py=True)
    seen: list[str] = []

    def fake_run(argv, **kwargs):
        seen.append(str(kwargs["cwd"]))

        class _Out:
            returncode = 0
            stdout = "Unused dependencies\n* left-pad\n" if "client" in str(kwargs["cwd"]) else ""
            stderr = ""

        return _Out()

    for mod in ("polycheck.tools.depcheck.subprocess.run",
                "polycheck.tools.deptry.subprocess.run"):
        monkeypatch.setattr(mod, fake_run)
    monkeypatch.setattr("polycheck.tools.depcheck.shutil.which",
                        lambda name: "/usr/bin/npx")
    monkeypatch.setattr("polycheck.tools.deptry.shutil.which",
                        lambda name: "/usr/bin/deptry")

    depcheck = DepcheckTool(config=Config()).run(tmp_path)
    deptry = DeptryTool(config=Config()).run(tmp_path)

    assert len(seen) == 2, "depcheck runs in client/, deptry runs in server/"
    assert depcheck and depcheck[0].file == "left-pad"
    assert deptry == [], "server has an empty deptry report"


def test_tsc_per_tsconfig_subpackage(monkeypatch, tmp_path: Path):
    from polycheck.tools.tsc import TscTool

    _make_pkg(tmp_path, "frontend", ts=True)
    seen: list[str] = []

    def fake_run(argv, **kwargs):
        seen.append(str(kwargs["cwd"]))

        class _Out:
            returncode = 2
            stdout = "app.ts(3,7): error TS2322: Type 'string' is not assignable to type 'number'.\n"
            stderr = ""

        return _Out()

    monkeypatch.setattr("polycheck.tools.tsc.subprocess.run", fake_run)
    monkeypatch.setattr("polycheck.tools.base.shutil.which",
                        lambda name: "/usr/bin/tsc")

    findings = TscTool(config=Config()).run(tmp_path)

    assert seen and seen[0].endswith("frontend")
    assert findings[0].file == "frontend/app.ts", "repo-relative with subpackage prefix"


def test_pip_audit_and_npm_audit_applicable_in_subdirs(tmp_path: Path):
    from polycheck.tools.npm_audit import NpmAuditTool
    from polycheck.tools.pip_audit import PipAuditTool

    _make_pkg(tmp_path, "client", pkg=True)
    _make_pkg(tmp_path, "server", py=True)

    assert NpmAuditTool(config=Config()).is_applicable(tmp_path) is True
    assert PipAuditTool(config=Config()).is_applicable(tmp_path) is True


def test_eslint_is_applicable_in_subdir(tmp_path: Path):
    from polycheck.tools.eslint import EslintTool

    _make_pkg(tmp_path, "web", pkg=True)
    assert EslintTool(config=Config()).is_applicable(tmp_path) is True


def test_rootless_monorepo_live_knip(tmp_path: Path):
    """Live: knip via npx inside a client/ subpackage of a root-less
    monorepo finds the unused dependency."""
    import shutil

    if shutil.which("npx") is None:
        pytest.skip("npx not available")
    client = tmp_path / "client"
    _make_pkg(tmp_path, "client", pkg=True)
    (client / "package.json").write_text(
        '{\n  "name": "client",\n  "private": true,\n  "dependencies": {"left-pad": "1.3.0"}\n}\n'
    )
    (client / "index.js").write_text("console.log('hi');\n")

    from polycheck.tools.knip import KnipTool

    findings = KnipTool(config=Config()).run(tmp_path)
    rules = {f.rule for f in findings}
    assert "dependencies" in rules, rules
    assert all(f.file and f.file.startswith("client/") for f in findings
               if f.file), "all file findings carry the client/ prefix"
