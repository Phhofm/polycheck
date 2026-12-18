"""pip-audit — scan Python dependencies for known CVEs.

pip-audit's ``--format json`` output is a list of dependencies with
their vulnerabilities. We flatten to one Finding per CVE, with the
package name in the file field and a synthetic line of 0. This way
the dedupe / grouping logic in reporters treats them like any other
finding.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from ..finding import Category, Finding, Severity
from .base import PY_MARKERS, Tool, discover_subpackages, json_or_none

# Canonical name for the requirements file used by pip-audit.
_REQUIREMENTS_TXT = "requirements.txt"


class PipAuditTool(Tool):
    name = "pip-audit"
    category = Category.CVE
    languages = ["python"]
    installer = "pipx:pip-audit"

    def is_applicable(self, repo: Path) -> bool:
        # pip-audit is applicable to any Python project that has a
        # lockable dependency manifest - in the repo root or any
        # subpackage (monorepo discovery, 2026-11-30).
        return any(True for _ in discover_subpackages(repo, PY_MARKERS))
    def not_applicable_reason(self, repo: Path) -> str | None:
        return ("no dependency manifest (pyproject.toml, requirements.txt, "
                "Pipfile, poetry.lock, uv.lock)")

    def run(self, repo: Path) -> list[Finding]:
        if shutil.which("pip-audit") is None:
            return []

        # The temp requirements file (pyproject fallback) lives outside
        # the repo and is removed after the run — writing it into the
        # repo polluted the tree (cross-model audit, 0.3.4) and left it
        # for gitleaks to scan on the next run. One run per manifest
        # subpackage (monorepo discovery); findings carry no paths.
        findings: list[Finding] = []
        for sub in discover_subpackages(repo, PY_MARKERS):
            findings.extend(self._audit_subpackage(repo / sub))
        return findings

    def _audit_subpackage(self, sub: Path) -> list[Finding]:
        """One manifest subpackage audited in a throwaway temp dir (the
        requirements fallback lives outside the repo — writing it into
        the repo polluted the tree (cross-model audit, 0.3.4) and left
        it for gitleaks to scan on the next run)."""
        with tempfile.TemporaryDirectory(prefix="polycheck-pip-audit-") as tmp_name:
            cmd = self._build_command(sub, Path(tmp_name))
            if cmd is None:
                return []
            out = subprocess.run(
                cmd, cwd=sub, capture_output=True, text=True, timeout=300
            )
        data = json_or_none(out.stdout)
        if data is None:
            return []
        return self._parse_findings(data)

    def _build_command(self, repo: Path, tmp_dir: Path) -> list[str] | None:
        """Build the pip-audit command."""
        if (repo / _REQUIREMENTS_TXT).exists():
            return ["pip-audit", "-r", _REQUIREMENTS_TXT, "--format", "json", "--no-deps"]

        reqs = self._extract_requirements(repo)
        if not reqs:
            return None

        tmp = tmp_dir / "requirements.txt"
        tmp.write_text("\n".join(reqs), encoding="utf-8")
        return ["pip-audit", "-r", str(tmp), "--format", "json", "--no-deps"]

    def _parse_findings(self, data: dict) -> list[Finding]:
        """Parse pip-audit JSON output into Finding objects."""
        # A non-dict payload (empty list, envelope change) parses as no
        # findings — pip-audit's documented shape is an object with
        # "dependencies", but the parser must not crash on anything else.
        if not isinstance(data, dict):
            return []
        findings: list[Finding] = []
        for dep in data.get("dependencies", []):
            seen_ids: set[str] = set()
            for vuln in dep.get("vulns", []):
                rule_id = vuln.get("id", "CVE-UNKNOWN")
                if rule_id in seen_ids:
                    continue
                seen_ids.add(rule_id)
                findings.append(self._make_finding(dep, vuln, rule_id))
        return findings

    def _make_finding(self, dep: dict, vuln: dict, rule_id: str) -> Finding:
        """Create a Finding from a dependency vulnerability."""
        fix_versions = ",".join(vuln.get("fix_versions", []))
        return Finding(
            tool=self.name,
            rule=rule_id,
            severity=Severity.CRITICAL,
            category=self.category,
            message=(
                f"{dep.get('name','?')} {dep.get('version','?')}: "
                f"{vuln.get('description','')[:200]}"
                + (f" (fix: {fix_versions})" if fix_versions else "")
            ),
            file=dep.get("name"),
            line=0,
            column=0,
            fixable=bool(fix_versions),
            fix_command=None,
            doc_url=None,
            raw={"dep": dep, "vuln": vuln},
        )

    @staticmethod
    def _extract_requirements(repo: Path) -> list[str]:
        """Read ``dependencies`` and ``optional-dependencies`` from
        ``pyproject.toml`` and return a list of bare package specs.
        Returns ``[]`` if pyproject is missing or malformed.
        """
        pyproject = repo / "pyproject.toml"
        if not pyproject.exists():
            return []
        try:
            if sys.version_info >= (3, 11):
                import tomllib
            else:
                import tomli as tomllib
            data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []

        project = data.get("project", {})
        reqs: list[str] = []
        for spec in project.get("dependencies", []):
            reqs.append(str(spec))
        for extras in project.get("optional-dependencies", {}).values():
            for spec in extras:
                reqs.append(str(spec))
        return reqs
