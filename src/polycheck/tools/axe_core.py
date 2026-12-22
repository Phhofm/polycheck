"""axe-core — accessibility of the BUILT app via ``@axe-core/cli``.

Runtime lane (deep-only, HEAVY): runs axe-core against a served URL
(see tools/runtime.py) and parses the JSON results. Applies to web-app
repos only (detect's ``web`` language). Needs Chrome + a chromedriver —
webdriverio resolves the driver via selenium-manager when
``--chromedriver-path`` is not pinned; the adapter passes an explicit
path when one is on PATH and the empty-string fallback (verified live:
selenium-manager cache) otherwise.

Parser pinned against real @axe-core/cli 4.14.1 output (captured
2026-12-18 on a seeded fixture with an unlabeled button, an img without
alt and a missing lang attribute; verbatim in
tests/resources/axe-fixture.json): ``--stdout`` emits a JSON ARRAY with
one entry per URL — ``violations[]`` carry ``id``/``impact``/
``nodes[]`` (``target``/``html``/``failureSummary``), plus ``passes``
and ``inapplicable``. Only violations become findings.

Severity: axe impact → polycheck severity — critical→HIGH,
serious→MEDIUM, moderate/minor/null→LOW. Exit contract: without
``--exit`` the CLI exits 0 even with violations (verified) — parse,
never trust; any non-zero exit raises (a broken chromedriver must
never read as "no findings", D1).
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

from ..finding import Category, Finding, Severity
from .base import Tool
from .runtime import resolve_runtime_target, url_path, web_app_packages

_IMPACT_TO_SEVERITY = {
    "critical": Severity.HIGH,
    "serious": Severity.MEDIUM,
    "moderate": Severity.LOW,
    "minor": Severity.LOW,
    None: Severity.LOW,
}


class AxeCoreTool(Tool):
    name = "axe-core"
    category = Category.ACCESSIBILITY
    languages = ["web"]
    installer = None  # runs via npx; Chrome + driver are system prerequisites

    def is_applicable(self, repo: Path) -> bool:
        # any package with a served web surface — root or subpackage
        return bool(web_app_packages(repo))

    def not_applicable_reason(self, repo: Path) -> str | None:
        return self._not_applicable(
            repo,
            "no served web app surface — no index.html and no "
            "package.json with a serve/build/start/dev script at the "
            "repo root or in any subpackage; the runtime lane audits "
            "the built app",
        )

    def is_installed(self) -> bool:
        from .base import npm_bin_available

        return npm_bin_available("axe") and (
            shutil.which("chromedriver") is not None or chrome_present()
        )

    def install_hint(self) -> str:
        if not chrome_present():
            return "install Chrome/Chromium (the runtime lane needs a browser)"
        return "npx @axe-core/cli (Node/npm present is enough; Chrome required)"

    def run(self, repo: Path) -> list[Finding]:
        cfg = (getattr(self.config, "runtime", None)
               if self.config else None) or {}
        # A configured URL names THE app to audit: one run, never one
        # per discovered package against the same target.
        if cfg.get("url"):
            url, shutdown = resolve_runtime_target(repo, cfg)
            try:
                return self._run_url(repo, url)
            finally:
                if shutdown:
                    shutdown()
        return self._run_packages(repo, cfg, "axe-core-runtime-error")
    def _run_packages(self, repo: Path, cfg: dict,
                      error_rule: str) -> list[Finding]:
        """One audit per web-app package (root '.' included). Partial
        failure keeps the good packages' findings: each failure becomes
        its own named finding (D1: a failed audit never reads as clean);
        only when EVERY package fails does the run raise."""
        findings: list[Finding] = []
        errors: list[str] = []
        packages = web_app_packages(repo)
        for sub in packages:
            pkg = repo / sub
            url, shutdown = resolve_runtime_target(pkg, cfg)
            try:
                findings.extend(self._run_url(pkg, url))
            except Exception as exc:  # noqa: BLE001 — see docstring
                errors.append(f"{sub}: {exc}")
            finally:
                if shutdown:
                    shutdown()
        if errors and len(errors) == len(packages):
            raise RuntimeError("; ".join(errors))
        findings.extend(self._error_finding(e) for e in errors)
        return findings


    def _error_finding(self, error: str) -> Finding:
        return Finding(
            tool=self.name,
            rule="axe-core-runtime-error",
            severity=Severity.MEDIUM,
            category=self.category,
            message=f"axe-core could not audit {error}",
            file=error.split(":")[0] + "/",
            line=0,
            column=0,
            fixable=False,
            fix_command=None,
            doc_url=None,
        )

    def _run_url(self, cwd: Path, url: str) -> list[Finding]:
        argv = [
            "npx", "--yes", "@axe-core/cli", url,
            "--stdout", "--timeout=60",
            *self._driver_flags(),
            *self.extra_args(),
        ]
        out = subprocess.run(
            argv, cwd=cwd, capture_output=True, text=True, timeout=300
        )
        if out.returncode != 0:
            raise RuntimeError(
                f"axe-core failed (rc {out.returncode}): "
                f"{(out.stderr or out.stdout or '').strip()[:300]}"
            )
        results = json.loads(out.stdout)
        return self._parse(results, url)

    @staticmethod
    def _driver_flags() -> list[str]:
        """Pin the chromedriver when one is on PATH; otherwise the empty
        ``--chromedriver-path`` makes webdriverio fall through to
        selenium-manager (verified live 2026-12-18 — the npx-cached
        chromedriver shim alone can be broken)."""
        driver = shutil.which("chromedriver")
        return [f"--chromedriver-path={driver or ''}"]

    def _parse(self, results: object, url: str) -> list[Finding]:
        if not isinstance(results, list):
            raise RuntimeError("axe-core produced no JSON result array")
        findings: list[Finding] = []
        total_violations = 0
        for entry in results:
            if not isinstance(entry, dict):
                continue
            page = url_path(entry.get("url") or url)
            for violation in entry.get("violations") or []:
                findings.append(self._violation_finding(violation, page))
                total_violations += len(violation.get("nodes") or [])
        self.scan_metrics = {
            "violations": total_violations,
            "rules_violated": len(findings),
        }
        return findings

    def _violation_finding(self, violation: dict, page: str) -> Finding:
        nodes = violation.get("nodes") or []
        message = violation.get("help") or violation.get("id") or "axe violation"
        if len(nodes) > 1:
            message = f"{message} ({len(nodes)} elements)"
        return Finding(
            tool=self.name,
            rule=violation.get("id") or "axe-unknown",
            severity=_IMPACT_TO_SEVERITY.get(
                violation.get("impact"), Severity.LOW),
            category=self.category,
            message=message,
            file=page,
            line=0,
            column=0,
            fixable=False,
            fix_command=None,
            doc_url=violation.get("helpUrl"),
        )


def chrome_present() -> bool:
    from .lighthouse import chrome_binary

    return chrome_binary() is not None
