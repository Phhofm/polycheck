"""Post-scan concentration diagnostics.

A tool whose findings concentrate in files that should never have been
scanned — committed-but-gitignored build outputs, generated/vendor
trees — is reporting noise, not code quality. The hint names the share,
an example path, and the exclusion mechanism that fixes it. Field
origin: 99 % of eslint findings inside the committed PDF.js build and
81 k cspell findings on a repo without cspell.json.

Deliberately narrow: hints fire only on gitignored files or known
build-output directory names (≥70 % share, ≥100 findings) — a tool
legitimately concentrated in ``src/`` must stay quiet.
"""
from __future__ import annotations

import re
import subprocess
from collections import Counter, defaultdict
from pathlib import Path

_MIN_SHARE = 0.7
_MIN_COUNT = 100
_BUILD_DIR_NAMES = frozenset({
    "public", "dist", "build", "out", "vendor", "generated",
    "node_modules", "bundle", "bundles", "coverage", "target",
})

_MECHANISMS = {
    "eslint": "ignorePatterns in .eslintrc (or ignores in eslint.config.js)",
    "cspell": "ignorePaths in cspell.json",
    "sonarless": "sonar.exclusions in sonar-project.properties",
    "depcheck": "ignoreDirs/ignores in .depcheckrc",
    "tsc": "exclude in tsconfig.json",
    "vue-tsc": "exclude in tsconfig.json",
    "gitleaks": "paths entry in .gitleaksignore",
}


def _counts_by_tool(findings: list) -> dict[str, Counter]:
    """Findings per tool and per file path — the raw material for hints."""
    by_tool: dict[str, Counter] = defaultdict(Counter)
    for f in findings:
        if f.file:
            by_tool[f.tool][f.file.replace("\\", "/")] += 1
    return by_tool


def _ignored_share_hint(tool: str, counter: Counter, total: int,
                        ignored: set[str]) -> str | None:
    """The git-ignored-tree hint for one tool, or None below the share."""
    ignored_count = sum(
        n for path, n in counter.items() if _is_ignored(path, ignored))
    if ignored_count / total < _MIN_SHARE:
        return None
    match = {p: n for p, n in counter.items()
             if _is_ignored(p, ignored)}
    example = Counter(match).most_common(1)[0][0]
    mechanism = _MECHANISMS.get(tool, "the tool's ignore configuration")
    return (
        f"{tool}: {round(100 * ignored_count / total)}% of "
        f"{total:,} findings sit in git-ignored files (e.g. "
        f"{example}) — exclude that tree via {mechanism}"
    )


def _build_share_hint(tool: str, counter: Counter, total: int) -> str | None:
    """The build-output-tree hint for one tool, or None below the share."""
    public_count = sum(
        n for path, n in counter.items() if _build_named(path))
    if public_count / total < _MIN_SHARE:
        return None
    match = {p: n for p, n in counter.items() if _build_named(p)}
    example = Counter(match).most_common(1)[0][0]
    mechanism = _MECHANISMS.get(tool, "the tool's ignore configuration")
    return (
        f"{tool}: {round(100 * public_count / total)}% of "
        f"{total:,} findings sit in build-output files (e.g. "
        f"{example}) — exclude that tree via {mechanism}"
    )


_TEST_FILE_RE = re.compile(
    r"(^|/)(test|tests|spec|specs|fixtures|__tests__)(/|\.|_|-)"
    r"|\.(spec|test)\.(ts|tsx|js|jsx|mjs|cjs|py)$",
)


def _test_share_hint(tool: str, counter: Counter, total: int) -> str | None:
    """The test-fixture hint: findings concentrated in committed test
    files (field case: gitleaks CRITICALs on fake secrets in *.spec.ts
    fixtures — the repo-side allowlist is a .gitleaksignore paths
    entry). CRITICAL clusters are small, so the floor is tight (10)."""
    if tool != "gitleaks" or total < 10:
        return None
    match = {p: n for p, n in counter.items() if _TEST_FILE_RE.search(p)}
    if sum(match.values()) / total < _MIN_SHARE:
        return None
    example = Counter(match).most_common(1)[0][0]
    return (
        f"gitleaks: {round(100 * sum(match.values()) / total)}% of "
        f"{total} findings sit in test files (e.g. {example}) — likely "
        "fixture strings; a paths entry in .gitleaksignore allowlists "
        "them repo-side")


def concentration_hints(findings: list, repo: Path) -> list[str]:
    """Hints for tools whose findings concentrate in unscannable trees."""
    by_tool = _counts_by_tool(findings)
    ignored = _git_ignored_files(repo, sorted(
        {path for counter in by_tool.values() for path in counter}))
    hints: list[str] = []
    for tool, counter in sorted(by_tool.items()):
        total = sum(counter.values())
        hint = _test_share_hint(tool, counter, total)
        if hint:
            hints.append(hint)
            continue
        if total < _MIN_COUNT:
            continue
        hint = (_ignored_share_hint(tool, counter, total, ignored)
                or _build_share_hint(tool, counter, total))
        if hint:
            hints.append(hint)
    return hints


def _is_ignored(path: str, ignored: set[str]) -> bool:
    if path in ignored:
        return True
    parts = path.split("/")
    return any("/".join(parts[:i]) in ignored for i in range(1, len(parts)))


def _build_named(path: str) -> bool:
    """A path whose directory chain carries a build-output name — the
    'public/assets' of a bundled web app, a 'dist' tree, and so on."""
    return any(part in _BUILD_DIR_NAMES for part in path.split("/")[:-1])


def _git_ignored_files(repo: Path, files: list[str]) -> set[str]:
    """The subset of ``files`` git considers ignored — including
    tracked ones (--no-index): Capacitor-style repos commit their
    build outputs while gitignoring them."""
    if not files:
        return set()
    cur = repo.resolve()
    if not any((p / ".git").exists() for p in (cur, *cur.parents)):
        return set()
    try:
        out = subprocess.run(
            ["git", "check-ignore", "--stdin", "-z", "--no-index"],
            cwd=repo, capture_output=True, text=True, timeout=60,
            input="\0".join(files) + "\0",
        )
    except (subprocess.TimeoutExpired, OSError):
        return set()
    if out.returncode not in (0, 1):
        return set()
    return {name for name in out.stdout.split("\0") if name}
