"""eslint — JS/TS linter (with JSON output via --format=json).

We treat ESLint findings as LOW severity by default (style). The
LLM-triage step usually wants to focus on bugs and security, so we
keep ESLint informational. Users can bump the severity in
``.polycheck.yml`` if they prefer.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

from ..finding import Category, Finding, Severity
from .base import (
    ESLINT_MARKERS,
    Tool,
    discover_subpackages,
    iter_source_files,
    npx_command,
    prefix_subpackage,
    run_tool,
)


class EslintTool(Tool):
    name = "eslint"
    category = Category.LINT
    languages = ["javascript", "typescript"]
    installer = "npm:eslint"

    def is_applicable(self, repo: Path) -> bool:
        # Any subpackage with an eslint config or a package.json
        # (monorepo discovery, 2026-11-30) - the per-subpackage run
        # resolves configs from the package directory upward.
        return any(True for _ in discover_subpackages(repo, ESLINT_MARKERS))

    def is_installed(self) -> bool:
        # Usable without a global install: run() falls back to npx.
        return (
            shutil.which("eslint") is not None
            or shutil.which("npx") is not None
        )

    def not_applicable_reason(self, repo: Path) -> str | None:
        return ("no eslint config (eslint.config.*, .eslintrc*, or "
                "eslint in package.json)")

    def run(self, repo: Path) -> list[Finding]:
        if shutil.which("eslint") is None and shutil.which("npx") is None:
            return []
        findings: list[Finding] = []
        for sub in discover_subpackages(repo, ESLINT_MARKERS):
            pkg_dir = repo / sub
            # Explicit project file list per subpackage: eslint's default
            # ignores cover node_modules but not .venv/dist, so linting
            # "." reports vendored code.
            files = [
                str(p)
                for p in iter_source_files(
                    pkg_dir, ("*.js", "*.jsx", "*.mjs", "*.cjs", "*.ts", "*.tsx")
                )
            ]
            if not files:
                continue
            # Prefer the local binary if it exists; fall back to npx
            # (which needs the module name as its first argument).
            if shutil.which("eslint"):
                cmd = ["eslint", "--format=json", "--no-warn-ignored", *self.extra_args(), *files]
            else:
                cmd = [*npx_command(), "eslint", "--format=json", "--no-warn-ignored", *self.extra_args(), *files]
            # eslint: 0 = clean, 1 = lint errors, 2 = fatal (bad config,
            # crash) - surface the fatal case per subpackage.
            out = run_tool(cmd, pkg_dir, tool=self.name, ok_codes=(0, 1), timeout=300)
            if not out.stdout.strip():
                continue
            try:
                data = json.loads(out.stdout)
            except json.JSONDecodeError as e:
                raise RuntimeError(f"{self.name}: invalid JSON output: {e}") from e
            batch = self._parse(data)
            prefix_subpackage(batch, sub)
            findings.extend(batch)
        return findings

    def _parse(self, data: list) -> list[Finding]:
        findings: list[Finding] = []
        for file_result in data:
            for msg in file_result.get("messages", []):
                # Map ESLint severity (1=warn, 2=error) to ours.
                severity = {
                    1: Severity.LOW,
                    2: Severity.MEDIUM,
                }.get(msg.get("severity"), Severity.LOW)
                rule_id = msg.get("ruleId") or "unknown"
                findings.append(
                    Finding(
                        tool=self.name,
                        rule=rule_id,
                        severity=severity,
                        category=self.category,
                        message=msg.get("message", ""),
                        file=file_result.get("filePath"),
                        line=msg.get("line"),
                        column=msg.get("column"),
                        fixable=msg.get("fix") is not None,
                        fix_command="eslint --fix ." if any(
                            m.get("fix") for fr in data for m in fr.get("messages", [])
                        ) else None,
                        doc_url=f"https://eslint.org/docs/rules/{rule_id}" if rule_id != "unknown" else None,
                        raw=msg,
                    )
                )
        return findings
