"""cargo-audit — Rust dependency CVEs via the RustSec advisory DB.

Runs ``cargo-audit audit --json`` against the repo's Cargo.lock and
turns every vulnerability into a CRITICAL finding, matching the
pip-audit adapter's CVE convention; the fix hint is the advisory's
patched range. The 0.23+ CLI uses the ``audit`` subcommand layout;
older versions accepted ``cargo-audit --json`` directly — the adapter
tries both, treating "JSON on stdout" as the contract, and surfaces a
RuntimeError when neither invocation produced a report.

Applicability requires Cargo.lock: the audit scans the lockfile, so a
lib repo with a gitignored lock has nothing to audit until one is
generated. Fixture note: verify-tools must ship a REAL generated
lockfile — cargo-audit silently skips lockfile packages without
checksums (a hand-written checksum-less lock audited clean, live).

Only vulnerabilities are reported; the report's ``warnings`` section
(unmaintained / yanked crates) is informational and stays out of the
finding stream for now.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

from ..finding import Category, Finding, Severity
from .base import Tool


class CargoAuditTool(Tool):
    name = "cargo-audit"
    category = Category.CVE
    languages = ["rust"]
    installer = "cargo:cargo-audit"

    def is_applicable(self, repo: Path) -> bool:
        return (repo / "Cargo.lock").exists()

    def not_applicable_reason(self, repo: Path) -> str | None:
        return self._not_applicable(repo, (
            "no Cargo.lock — cargo-audit scans the lockfile "
            "(generate one with `cargo generate-lockfile` and commit it)"
        ))

    def run(self, repo: Path) -> list[Finding]:
        if shutil.which(self.binary) is None:
            return []
        report = self._audit_json(repo)
        return self._parse_findings(report)

    def _audit_json(self, repo: Path) -> dict:
        """Both CLI layouts tried, JSON-on-stdout as the contract."""
        last = ""
        for argv in (
            [self.binary, "audit", "--json"],
            [self.binary, "--json"],
        ):
            out = subprocess.run(
                argv, cwd=repo, capture_output=True, text=True, timeout=600
            )
            stripped = (out.stdout or "").strip()
            if stripped.startswith("{"):
                return json.loads(stripped)
            last = (
                f"`{' '.join(argv)}` exited {out.returncode}: "
                f"{(out.stderr or out.stdout).strip()[:200]}"
            )
        raise RuntimeError(f"cargo-audit produced no JSON report; {last}")

    def _parse_findings(self, data: object) -> list[Finding]:
        """Tolerates any malformed payload (list, null, junk) as no-findings."""
        if not isinstance(data, dict):
            return []
        vulns = data.get("vulnerabilities") or {}
        return [self._vuln_finding(item) for item in vulns.get("list") or []]

    def _vuln_finding(self, item: dict) -> Finding:
        """One RustSec vulnerability entry as a CRITICAL finding."""
        advisory = item.get("advisory") or {}
        package = item.get("package") or {}
        patched = (item.get("versions") or {}).get("patched") or []
        name, version = self._pkg_identity(package, advisory)
        return Finding(
            tool=self.name,
            rule=advisory.get("id") or "RUSTSEC-UNKNOWN",
            severity=Severity.CRITICAL,
            category=self.category,
            message=(
                f"{name} {version}: "
                f"{(advisory.get('title') or '')[:200]}{self._fix_suffix(patched)}"
            ),
            file=name,
            line=0,
            column=0,
            fixable=bool(patched),
            fix_command=None,
            doc_url=advisory.get("url"),
            raw={"advisory": advisory, "package": package,
                 "versions": item.get("versions")},
        )

    @staticmethod
    def _pkg_identity(package: dict, advisory: dict) -> tuple[str, str]:
        """(name, version) with the advisory fallbacks the payload shape
        forces (some entries carry the identity only in the advisory)."""
        name = package.get("name") or advisory.get("package") or "?"
        return name, package.get("version") or "?"

    @staticmethod
    def _fix_suffix(patched: list) -> str:
        if patched:
            return f" (fix: {', '.join(patched)})"
        return ""
