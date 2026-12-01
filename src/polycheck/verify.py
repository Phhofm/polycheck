"""Supported-tool verification helpers."""
from __future__ import annotations

import json
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from .registry import ToolRegistry, default_registry
from .tools.base import Tool

HEAVY_TOOLS = {"sonarless", "semgrep", "pip-audit", "npm-audit"}

# Minimum findings each tool must report on its seeded synthetic repo
# (_seed_repo plants defects for each of these). A tool that runs clean
# here is silently broken — the exact false-confidence failure mode
# polycheck exists to prevent — so the verifier reports it as
# "missed-defects" instead of "no-findings". Tools without an entry keep
# the permissive behavior until their seed is verified.
_EXPECTED_FINDINGS: dict[str, int] = {
    "ruff": 1,        # unused import in app.py
    "coverage": 1,    # seeded test never imports app.py -> untested module
    "mypy": 1,        # incompatible annotation in app.py
    "vulture": 1,     # unused_helper
    "deptry": 1,      # requests declared but never imported
    "eslint": 1,      # unused variable in app.js
    "knip": 1,        # left-pad dependency is never imported
    "zizmor": 1,      # unpinned action ref -> template-injection/unpinned-uses family
    "tsc": 1,         # bad.ts type error
    "gitleaks": 1,    # AWS key in secret.txt
    "shellcheck": 1,  # unquoted $HOME in script.sh
    "hadolint": 1,    # untagged FROM ubuntu
    "actionlint": 1,  # unknown "runz:" key in ci.yml
    "depcheck": 1,    # unused left-pad dependency
    "scb-check": 3,   # two slop patterns + one duplicated block
    "tach": 1,        # widgets/ imports app without declaring the dependency
    "dependency-cruiser": 1,  # cycleA.js <-> cycleB.js, no-circular rule
    "ts-slop": 3,     # index-for-push + as-unknown-as + `: any` param in sloppy.ts
    "test-slop": 1,   # the unassertive test (a test that cannot fail proves nothing)
    "vue-tsc": 1,     # the SFC type error (number assigned a string, inside <script setup lang="ts">)
    "markdownlint-cli2": 4,  # heading jump + duplicate heading + bare URL + trailing space
    "lychee": 1,      # README links to a deleted local file (network-free defect)
}


@dataclass(frozen=True)
class ToolVerification:
    """Result of verifying one supported analyzer."""

    tool: str
    status: str
    installed: bool
    applicable: bool
    findings: int = 0
    duration_sec: float = 0.0
    message: str = ""


def verify_tools(
    registry: ToolRegistry | None = None,
    *,
    install: bool = False,
    include_heavy: bool = False,
    tools: list[str] | None = None,
    work_dir: Path | None = None,
) -> list[ToolVerification]:
    """Run every supported tool against a synthetic repo.

    Missing tools are reported as skipped, not errors. Heavy tools that use
    Docker or network access are skipped unless ``include_heavy`` is true.
    """
    reg = registry or default_registry
    base = work_dir or Path(tempfile.mkdtemp(prefix="polycheck-verify-"))
    selected = list(tools or [])
    results: list[ToolVerification] = []

    for cls in reg.all():
        if selected and cls.name not in selected:
            continue
        repo = base / cls.name
        repo.mkdir(parents=True, exist_ok=True)
        _seed_repo(cls.name, repo)
        results.append(
            verify_one(
                cls,
                repo,
                install=install,
                include_heavy=include_heavy,
            )
        )
    return results


def verify_one(
    tool_cls: type[Tool],
    repo: Path,
    *,
    install: bool = False,
    include_heavy: bool = False,
) -> ToolVerification:
    """Verify one tool class."""
    tool = tool_cls()
    if tool_cls.name in HEAVY_TOOLS and not include_heavy:
        return ToolVerification(
            tool=tool_cls.name,
            status="skipped-heavy",
            installed=tool.is_installed(),
            applicable=_safe_applicable(tool, repo),
            message="pass --include-heavy to run Docker/network-heavy tools",
        )

    if install and not tool.is_installed() and tool.can_auto_install():
        ok, msg = tool.install()
        if not ok:
            return ToolVerification(
                tool=tool_cls.name,
                status="install-failed",
                installed=False,
                applicable=_safe_applicable(tool, repo),
                message=msg,
            )

    if not tool.is_installed():
        return ToolVerification(
            tool=tool_cls.name,
            status="skipped-not-installed",
            installed=False,
            applicable=_safe_applicable(tool, repo),
            message=tool.install_hint(),
        )

    if not _safe_applicable(tool, repo):
        return ToolVerification(
            tool=tool_cls.name,
            status="skipped-not-applicable",
            installed=True,
            applicable=False,
        )

    start = time.monotonic()
    try:
        findings = tool.run(repo)
    except subprocess.TimeoutExpired:
        return ToolVerification(
            tool=tool_cls.name,
            status="timeout",
            installed=True,
            applicable=True,
            duration_sec=time.monotonic() - start,
            message="tool timed out",
        )
    except Exception as exc:  # noqa: BLE001 — verification should capture tool crashes
        return ToolVerification(
            tool=tool_cls.name,
            status="error",
            installed=True,
            applicable=True,
            duration_sec=time.monotonic() - start,
            message=f"{type(exc).__name__}: {exc}",
        )

    expected = _EXPECTED_FINDINGS.get(tool_cls.name, 0)
    if len(findings) < expected:
        return ToolVerification(
            tool=tool_cls.name,
            status="missed-defects",
            installed=True,
            applicable=True,
            findings=len(findings),
            duration_sec=time.monotonic() - start,
            message=(
                f"expected >= {expected} findings on the seeded repo, "
                f"got {len(findings)} — adapter is likely silently broken"
            ),
        )

    return ToolVerification(
        tool=tool_cls.name,
        status="ok" if findings else "no-findings",
        installed=True,
        applicable=True,
        findings=len(findings),
        duration_sec=time.monotonic() - start,
    )


def _safe_applicable(tool: Tool, repo: Path) -> bool:
    try:
        return tool.is_applicable(repo)
    except Exception:  # noqa: BLE001
        return False


def _seed_repo(tool_name: str, repo: Path) -> None:
    """Create a synthetic repo that makes most tools applicable."""
    (repo / ".git").mkdir(exist_ok=True)
    (repo / "pyproject.toml").write_text(
        """
[project]
name = "polycheck-verify"
version = "0.0.0"
dependencies = ["requests==2.0.0"]
""".strip()
        + "\n",
        encoding="utf-8",
    )
    (repo / "requirements.txt").write_text("requests==2.0.0\n", encoding="utf-8")
    (repo / "app.py").write_text(
        "import os\n\nx: int = 'bad'\n\ndef unused_helper() -> None:\n    pass\n",
        encoding="utf-8",
    )
    # coverage seed: a test suite that never imports app.py, so the
    # adapter must report the untested module.
    tests_dir = repo / "tests"
    tests_dir.mkdir(exist_ok=True)
    (tests_dir / "test_nothing.py").write_text(
        "def test_nothing():\n    assert 1 + 1 == 2\n", encoding="utf-8"
    )
    # zizmor seed: a VALID workflow with an unpinned action ref — zizmor
    # flags it; it must not reuse ci.yml, which the actionlint seed
    # deliberately makes unparseable (zizmor fatal-fails on bad yaml).
    wf_dir = repo / ".github" / "workflows"
    wf_dir.mkdir(parents=True, exist_ok=True)
    (wf_dir / "deploy.yml").write_text(
        "name: deploy\n"
        "on: push\n"
        "jobs:\n"
        "  build:\n"
        "    runs-on: ubuntu-latest\n"
        "    steps:\n"
        "      - uses: actions/checkout@v4\n",
        encoding="utf-8",
    )
    # scb-check seeds: two slop patterns + one duplicated block.
    (repo / "slop.py").write_text(
        "def sloppy_names(files):\n"
        "    out = []\n"
        "    for i in range(len(files)):\n"
        "        out.append(files[i].name)\n"
        "    return out\n"
        "\n\n"
        "def sloppy_value(cfg):\n"
        "    return cfg.get('a', None)\n",
        encoding="utf-8",
    )
    (repo / "dup.py").write_text(
        "def dup_a(items):\n"
        "    total = 0\n"
        "    for item in items:\n"
        "        total += item\n"
        "    return total\n"
        "\n\n"
        "def dup_b(items):\n"
        "    total = 0\n"
        "    for item in items:\n"
        "        total += item\n"
        "    return total\n",
        encoding="utf-8",
    )
    (repo / "package.json").write_text(
        json.dumps(
            {
                "name": "polycheck-verify",
                "private": True,
                "type": "module",
                "scripts": {
                    "lint": "eslint .",
                    "typecheck": "tsc --noEmit",
                },
                "dependencies": {"left-pad": "1.3.0"},
                "devDependencies": {
                    "eslint": "latest",
                    "typescript": "latest",
                },
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    (repo / "eslint.config.js").write_text(
        """
export default [
  {
    files: ["**/*.js"],
    languageOptions: {
      ecmaVersion: 2022,
      sourceType: "module",
    },
    rules: {
      "no-unused-vars": "error",
    },
  },
];
""".strip()
        + "\n",
        encoding="utf-8",
    )
    (repo / "app.js").write_text(
        "const unused = 1;\n// intentionally unused: seeds an eslint no-unused-vars defect\n",
        encoding="utf-8",
    )
    (repo / "tsconfig.json").write_text(
        json.dumps(
            {
                "compilerOptions": {
                    "target": "ES2022",
                    "module": "ESNext",
                    "strict": True,
                    "noEmit": True,
                },
                "include": ["*.ts"],
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    (repo / "bad.ts").write_text("const value: number = 'bad';\n", encoding="utf-8")
    (repo / "Dockerfile").write_text("FROM ubuntu\nRUN rm -rf /tmp\n", encoding="utf-8")
    (repo / "script.sh").write_text("#!/bin/sh\necho $HOME\n", encoding="utf-8")
    workflows = repo / ".github" / "workflows"
    workflows.mkdir(parents=True, exist_ok=True)
    (workflows / "ci.yml").write_text(
        """
name: ci
on: push
jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - runz: echo hello
""".strip()
        + "\n",
        encoding="utf-8",
    )

    if tool_name == "gitleaks":
        # gitleaks allowlists the full AWS config key names
        # (aws_access_key_id / aws_secret_access_key); use a key name its
        # generic-api-key rule actually flags.
        (repo / "secret.txt").write_text(
            "aws_key = AKIAQW7YJ2KX9P3M4NB8\n",
            encoding="utf-8",
        )

    if tool_name == "tach":
        # tach seeds: a module boundary violation — widgets imports app
        # but declares no dependency on it. tach only reports violations
        # the user's tach.toml defines, so the contract ships with the seed.
        (repo / "tach.toml").write_text(
            "forbid_circular_dependencies = true\n"
            'source_roots = ["."]\n'
            "\n"
            "[[modules]]\n"
            'path = "app"\n'
            "depends_on = []\n"
            "\n"
            "[[modules]]\n"
            'path = "widgets"\n'
            "depends_on = []\n",
            encoding="utf-8",
        )
        widgets = repo / "widgets"
        widgets.mkdir(parents=True, exist_ok=True)
        (widgets / "__init__.py").write_text("", encoding="utf-8")
        (widgets / "w1.py").write_text(
            "import app\n\ndef w() -> int:\n    return 1\n",
            encoding="utf-8",
        )

    if tool_name == "dependency-cruiser":
        # dependency-cruiser seeds: a circular dependency between two
        # CommonJS modules, flagged by the stock no-circular rule.
        # Rules are user-defined, so the contract ships with the seed.
        (repo / ".dependency-cruiser.json").write_text(
            '{"forbidden":[{"name":"no-circular","severity":"error",'
            '"from":{},"to":{"circular":true}}]}',
            encoding="utf-8",
        )
        (repo / "cycleA.js").write_text(
            'const { b } = require("./cycleB.js");\n'
            "module.exports = { a: () => b() };\n",
            encoding="utf-8",
        )
        (repo / "cycleB.js").write_text(
            'const { a } = require("./cycleA.js");\n'
            "module.exports = { b: () => a() };\n",
            encoding="utf-8",
        )

    if tool_name == "lychee":
        # lychee seed: a link to a deleted local file — deliberately
        # network-free so the seeded verification never depends on DNS.
        (repo / "README.md").write_text(
            "# Verify\n\n- [gone](./deleted.md)\n", encoding="utf-8"
        )

    if tool_name == "markdownlint-cli2":
        # markdownlint seeds: the four documentation-verifier backlog
        # defects — heading-level jump, duplicate heading, bare URL,
        # trailing whitespace (exactly one space: two would be a legal
        # hard line break per the rule's default).
        (repo / "docs.md").write_text(
            "# Title\n"
            "\n"
            "### Skipped Level\n"
            "\n"
            "## Dup Title\n"
            "\n"
            "## Dup Title\n"
            "\n"
            "Link: https://example.com\n"
            "Trailing space \n",
            encoding="utf-8",
        )

    if tool_name == "vue-tsc":
        # vue-tsc seed: package.json declares the dep, tsconfig includes
        # the SFC, and the SFC carries the type error. No vue import —
        # the seeded repo has no node_modules to resolve against.
        (repo / "package.json").write_text(
            '{\n  "name": "v-verify",\n  "private": true,\n'
            '  "devDependencies": {"vue-tsc": "^2.0.0"}\n}\n',
            encoding="utf-8",
        )
        (repo / "tsconfig.json").write_text(
            '{\n  "compilerOptions": {"target": "ES2022", "module": "ESNext", '
            '"moduleResolution": "bundler", "strict": true, "noEmit": true},\n'
            '  "include": ["*.vue", "*.ts"]\n}\n',
            encoding="utf-8",
        )
        (repo / "broken.vue").write_text(
            '<script setup lang="ts">\n'
            'const count: number = "not a number";\n'
            "</script>\n\n<template>\n  <div>{{ count }}</div>\n</template>\n",
            encoding="utf-8",
        )

    if tool_name == "test-slop":
        # test-slop seed: one assertion-less test (flagged) next to a
        # proper test with an assert (must NOT be flagged).
        (repo / "test_unassertive.py").write_text(
            "def test_proves_nothing():\n"
            "    x = 1\n"
            "\n"
            "\n"
            "def test_proves_something():\n"
            "    assert 1 == 1\n",
            encoding="utf-8",
        )

    if tool_name == "ts-slop":
        # ts-slop seeds: three of the shipped TypeScript slop patterns —
        # an index for-loop pushing into a new array, an
        # `as unknown as` double cast, and an untyped `: any` parameter
        # (the pattern LLM assistants leave in function signatures).
        (repo / "sloppy.ts").write_text(
            "const out: string[] = [];\n"
            "for (let i = 0; i < users.length; i++) {\n"
            "  out.push(users[i].name);\n"
            "}\n"
            "const anyVal = data as unknown as string;\n"
            "function openPdf(pdf: any) {\n"
            "  return pdf;\n"
            "}\n",
            encoding="utf-8",
        )
