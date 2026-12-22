"""lighthouse — Core Web Vitals and quality categories of the BUILT app.

Runtime lane (deep-only, HEAVY): runs Google's Lighthouse CLI against a
served URL (see tools/runtime.py) and parses the JSON report. Applies to
web-app repos only (detect's ``web`` language: index.html at the root or
a package.json serve/build/start/dev script). Needs Chrome on the
machine — without it the adapter reports not installed with a hint.

Parser pinned against real Lighthouse 12 output (captured 2026-12-18,
461 KB full report; the test fixture is a verbatim trimmed subset):
``categories.<slug>.score`` is 0–1 (null when the run errored), audits
carry ``score``/``scoreDisplayMode``/``displayValue``/``numericValue``.
Failed audits (score < 0.9, scoreDisplayMode binary/numeric/
metricSavings) become findings: score 0 → MEDIUM, partial → LOW. The
category a finding belongs to comes from the categories' ``auditRefs``.
Category scores and the five Core Web Vitals numbers are published via
``scan_metrics`` for the dashboard's Runtime cards.

Exit contract: 0 = report valid (parse it); anything else raises — a
runtime analyzer that failed must never read as "no findings" (D1).
"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from pathlib import Path

from ..finding import Category, Finding, Severity
from .base import Tool, npm_bin_available
from .runtime import resolve_runtime_target, url_path, web_app_packages

_CHROME_CANDIDATES = ("google-chrome", "google-chrome-stable", "chromium",
                      "chromium-browser", "chrome")
_CATEGORIES = ("performance", "accessibility", "best-practices", "seo")
# audits whose numericValue is a Core Web Vital worth publishing
_AUDIT_CATEGORIES = {
    "performance": Category.PERFORMANCE,
    "accessibility": Category.ACCESSIBILITY,
}
# a11y beats perf/seo when an audit is referenced by several categories
_CATEGORY_PRIORITY = ("accessibility", "best-practices", "performance", "seo")
_METRIC_AUDITS = {
    "first-contentful-paint": "fcp_ms",
    "largest-contentful-paint": "lcp_ms",
    "total-blocking-time": "tbt_ms",
    "cumulative-layout-shift": "cls",
    "speed-index": "si_ms",
}


def _ref_id(ref: object) -> str:
    """An auditRefs entry is an object with an ``id`` in real reports;
    a bare string id is tolerated."""
    if isinstance(ref, dict):
        return str(ref.get("id"))
    return str(ref)


def chrome_binary() -> str | None:
    """The first Chrome/Chromium executable on PATH, or None."""
    found = next((b for b in _CHROME_CANDIDATES if shutil.which(b)), None)
    return str(found) if found else None


class LighthouseTool(Tool):
    name = "lighthouse"
    category = Category.PERFORMANCE
    languages = ["web"]
    installer = None  # runs via npx; Chrome is a system prerequisite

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
        return npm_bin_available("lighthouse") and chrome_binary() is not None

    def install_hint(self) -> str:
        if chrome_binary() is None:
            return "install Chrome/Chromium (the runtime lane needs a browser)"
        return "npx lighthouse (Node/npm present is enough; Chrome required)"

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
        return self._run_packages(repo, cfg, "lighthouse-runtime-error")

    def _run_packages(self, repo: Path, cfg: dict,
                      error_rule: str) -> list[Finding]:
        """One audit per web-app package (root '.' included). Partial
        failure keeps the good packages' findings: each failure becomes
        its own named finding (D1: a failed audit never reads as clean);
        only when EVERY package fails does the run raise. Per-package
        metrics overwrite — single-metric keys cannot be merged across
        packages, so the last package's scores win."""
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
            rule="lighthouse-runtime-error",
            severity=Severity.MEDIUM,
            category=self.category,
            message=f"lighthouse could not audit {error}",
            file=error.split(":")[0] + "/",
            line=0,
            column=0,
            fixable=False,
            fix_command=None,
            doc_url=None,
        )

    def _run_url(self, cwd: Path, url: str) -> list[Finding]:
        with tempfile.NamedTemporaryFile(
            suffix=".json", delete=False
        ) as fh:
            out_path = fh.name
        argv = [
            "npx", "--yes", "lighthouse", url,
            "--output=json", f"--output-path={out_path}",
            "--quiet",
            "--chrome-flags=--headless=new --no-sandbox "
            "--disable-dev-shm-usage",
            "--only-categories=" + ",".join(_CATEGORIES),
            *self.extra_args(),
        ]
        out = subprocess.run(
            argv, cwd=cwd, capture_output=True, text=True, timeout=600
        )
        if out.returncode != 0:
            raise RuntimeError(
                f"lighthouse failed (rc {out.returncode}): "
                f"{(out.stderr or out.stdout or '').strip()[:300]}"
            )
        report = json.loads(Path(out_path).read_text(encoding="utf-8"))
        try:
            return self._parse(report, url)
        finally:
            Path(out_path).unlink(missing_ok=True)

    def _parse(self, report: dict, url: str) -> list[Finding]:
        runtime_error = (report.get("runtimeError") or {}).get("message")
        if runtime_error:
            raise RuntimeError(f"lighthouse runtime error: {runtime_error}")
        self.scan_metrics = self._metrics(report)
        # audits are referenced by several categories (image-alt sits in
        # accessibility AND seo, live 2026-12-18) — fixed priority wins,
        # last-wins in JSON order mislabels a11y findings as performance
        audit_category = self._audit_categories(report)
        page = url_path(report.get("requestedUrl") or url)
        findings: list[Finding] = []
        for audit_id, audit in (report.get("audits") or {}).items():
            finding = self._audit_finding(
                audit_id, audit, audit_category.get(audit_id), page)
            if finding is not None:
                findings.append(finding)
        return findings

    @staticmethod
    def _audit_categories(report: dict) -> dict[str, str]:
        """Audit id → owning category (fixed priority wins: image-alt
        sits in accessibility AND seo, and last-wins JSON order once
        mislabeled a11y findings as performance — live 2026-12-18)."""
        audit_category: dict[str, str] = {}
        for cat in _CATEGORY_PRIORITY:
            body = (report.get("categories") or {}).get(cat) or {}
            for ref in body.get("auditRefs", []):
                audit_category.setdefault(_ref_id(ref), cat)
        return audit_category

    @staticmethod
    def _metrics(report: dict) -> dict:
        scores = {
            cat: (body or {}).get("score")
            for cat, body in (report.get("categories") or {}).items()
        }
        metrics = {f"score_{k}": v for k, v in scores.items() if v is not None}
        for audit_id, key in _METRIC_AUDITS.items():
            audit = (report.get("audits") or {}).get(audit_id) or {}
            if audit.get("numericValue") is not None:
                metrics[key] = round(audit["numericValue"], 1)
        return metrics

    def _audit_finding(
        self, audit_id: str, audit: dict, category_slug: str | None,
        page: str,
    ) -> Finding | None:
        score = audit.get("score")
        mode = audit.get("scoreDisplayMode")
        if score is None or mode not in ("binary", "numeric", "metricSavings"):
            return None
        if score >= 0.9:
            return None
        severity = Severity.MEDIUM if score == 0 else Severity.LOW
        message = audit.get("title") or audit_id
        display = audit.get("displayValue")
        if display:
            message = f"{message} ({display})"
        return Finding(
            tool=self.name,
            rule=audit_id,
            severity=severity,
            category=(_AUDIT_CATEGORIES.get(category_slug, self.category)
                      if category_slug else self.category),
            message=message,
            file=page,
            line=0,
            column=0,
            fixable=False,
            fix_command=None,
            doc_url=None,
        )
