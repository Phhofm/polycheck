"""pmd — Java static analysis via PMD 7 (bugs + design smells).

Java was polycheck's biggest language gap (no adapter at all until
0.3.46). The ``errorprone`` category covers the bug classes the SlopCodeBench
failure modes map to (swallowed errors, broken assignments). The
ruleset is fixed for scan comparability — fingerprints must be stable
across runs.

Install contract: PMD publishes no per-asset checksum file (only a GPG
``.asc`` signature, which the verified-download path does not verify) —
so per the verified-or-refused rule there is NO auto-install; the user
installs pmd manually (``brew install pmd`` or a release zip from
https://github.com/pmd/pmd/releases) and the adapter picks it up from
PATH. Verified against real PMD 7.30.0 CSV output (captured 2026-12-18):
``Problem,Package,File,Priority,Line,Description,Rule set,Rule``, one
quoted row per finding, ``./file`` relative paths with ``--dir .``,
exit 0 both with and without violations, language auto-detected from
file extensions (``--force-language`` exists but is not needed).
"""
from __future__ import annotations

import csv
import io
import shutil
import subprocess
from pathlib import Path

from ..finding import Category, Finding, Severity
from .base import Tool, iter_source_files

# errorprone only for v1: design.xml references a deprecated rule name
# (AvoidCatchingGenericException), which makes PMD exit 4 on every run
# (analysis warning) — verified against PMD 7.30.0, 2026-12-18.
_RULESETS = "category/java/errorprone.xml"

_PRIORITY_TO_SEVERITY = {
    "1": Severity.HIGH,
    "2": Severity.HIGH,
    "3": Severity.MEDIUM,
    "4": Severity.LOW,
    "5": Severity.LOW,
}

_MANUAL_HINT = (
    "pmd ships no checksum file, so polycheck refuses to download it "
    "unverified - install manually: brew install pmd (macOS) or grab "
    "pmd-dist-*-bin.zip from https://github.com/pmd/pmd/releases and "
    "put pmd-bin-*/bin on PATH"
)


class PmdTool(Tool):
    name = "pmd"
    languages = ["java"]
    installer = "manual:brew install pmd"

    def is_applicable(self, repo: Path) -> bool:
        return any(
            file.suffix == ".java"
            for file in iter_source_files(repo, ("*.java",))
        )

    def is_installed(self) -> bool:
        return shutil.which("pmd") is not None

    def install(self) -> tuple[bool, str]:
        if shutil.which("pmd"):
            return True, "pmd is already installed"
        return False, _MANUAL_HINT

    def version(self) -> str | None:
        out = subprocess.run(
            ["pmd", "--version"], capture_output=True, text=True, timeout=60
        )
        return out.stdout.strip() or None

    def _command(self) -> list[str]:
        # cwd=repo: "--dir ." yields relative paths (./Foo.java), which
        # keep the fingerprints stable across machines.
        return [
            "pmd", "check",
            "--dir", ".",
            "--rulesets", _RULESETS,
            "--format", "csv",
            "--no-progress",
        ]

    def run(self, repo: Path) -> list[Finding]:
        if shutil.which("pmd") is None:
            return []
        out = subprocess.run(
            self._command(), cwd=repo, capture_output=True, text=True,
            timeout=600,
        )
        # PMD 7 exit contract: 0 = no violations, 4 = violations found
        # (verified against 7.30.0); anything else is an analysis error.
        if out.returncode not in (0, 4):
            detail = (out.stderr or out.stdout).strip()[:200]
            raise RuntimeError(f"pmd exited {out.returncode}: {detail}")
        return self._parse_csv(out.stdout, self.name)

    @staticmethod
    def _parse_csv(text: str, tool: str) -> list[Finding]:
        rows = list(csv.reader(io.StringIO(text)))
        if not rows:
            return []
        header = [h.strip().strip('"') for h in rows[0]]
        idx = {name: i for i, name in enumerate(header)}
        findings: list[Finding] = []
        for row in rows[1:]:
            if len(row) <= max(idx.values()):
                continue  # summary/progress noise is not CSV rows
            findings.append(PmdTool._row_finding(row, idx, tool))
        return findings

    @staticmethod
    def _row_finding(row: list[str], idx: dict[str, int], tool: str) -> Finding:
        file_path = row[idx["File"]].removeprefix("./")
        priority = row[idx["Priority"]].strip()
        rule = row[idx["Rule"]].strip()
        ruleset = row[idx["Rule set"]].strip()
        line_text = row[idx["Line"]].strip()
        return Finding(
            tool=tool,
            rule=rule,
            severity=_PRIORITY_TO_SEVERITY.get(priority, Severity.LOW),
            category=Category.LINT,
            message=row[idx["Description"]].strip(),
            file=file_path or None,
            line=int(line_text) if line_text.isdigit() else 0,
            fixable=False,
            doc_url=(
                "https://docs.pmd-code.org/latest/pmd_rules_java_"
                + ruleset.split("/")[-1].replace(".xml", "").replace("-", "_")
                + ".html#" + rule.lower().replace("_", "-")
            ),
            raw={"priority": priority, "rule_set": ruleset},
        )
