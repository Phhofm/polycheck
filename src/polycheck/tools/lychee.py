"""lychee — broken-link verifier for documentation (deep profile).

Docs rot is code rot: LLMs hallucinate, linters don't. lychee extracts
every link from the repo's markdown/html and verifies it — dead local
files, 404s, DNS failures — the docs-drift counterpart of the code
analyzers.

Real behavior pinned live (lychee 0.24.2):

  * ``--format json`` writes ONE clean JSON object to stdout; hints go
    to stderr. exit 0 = clean, 2 = problems found (1 tolerated for
    version drift); anything else is a run error, never parsed as
    silence.
  * Results live in ``error_map`` keyed by SOURCE FILE; entries carry
    ``url``, ``status.text`` and ``span`` (line/column). Local file
    errors ("File not found ...") and HTTP rejections ("Rejected status
    code: 404 Not Found") both land there.
  * Network failures carry a ``Network error:`` status prefix. When
    every external check failed network-class and none succeeded, the
    scan cannot distinguish a dead site from a dead network — the
    adapter re-runs with ``--offline`` (external links excluded, local
    checks kept) and marks scan_metrics ``{"mode": "offline-degraded"}``
    instead of flooding noise or hard-failing the scan.
  * ``.gitignore`` IS honored; RFC-2606-style URLs (example.com,
    .example, localhost) are in lychee's default excludes. Fragment
    (anchor) checking is opt-in (``--include-fragments``) — off in v1
    to keep false positives low.
  * deep-only by design: external-link checking is network-bound
    (``DEEP_ONLY_TOOLS``, like coverage); the fast profiles stay fast.
  * Verified install: releases publish per-asset ``.sha256`` sidecars,
    so the checksum-gated GitHub-release path applies on Linux
    (x86_64/aarch64, glibc); brew covers macOS.
"""
from __future__ import annotations

import json
import platform
import shutil
from pathlib import Path

from ..finding import Category, Finding, Severity
from .base import Tool, iter_source_files, run_tool
from .ghrelease import install_github_release

_DOC_PATTERNS = ("*.md", "*.markdown", "*.html", "*.htm")


def _is_external(url: str) -> bool:
    return url.startswith(("http://", "https://"))


def is_network_failure(entry: dict) -> bool:
    """True when a lychee error entry is a connectivity failure (DNS,
    refused connection) rather than a verified broken link."""
    text = str((entry.get("status") or {}).get("text", ""))
    return text.startswith("Network error:") or "error sending request" in text


def _findings_from_payload(payload: dict, *, tool: str) -> list[Finding]:
    findings: list[Finding] = []
    for src, entries in (payload.get("error_map") or {}).items():
        for entry in entries:
            status = entry.get("status") or {}
            span = entry.get("span") or {}
            findings.append(
                Finding(
                    tool=tool,
                    rule="dead-link",
                    severity=Severity.MEDIUM,
                    category=Category.LINT,
                    message=(
                        f"{status.get('text', 'unreachable')} "
                        f"[{entry.get('url', '')}]"
                    ),
                    file=str(src),
                    line=int(span.get("line", 1)),
                    column=int(span["column"]) if span.get("column") else None,
                    fixable=False,
                    raw=entry,
                )
            )
    return findings


def parse_lychee_json(text: str, *, tool: str) -> list[Finding]:
    """Parse one lychee ``--format json`` payload into findings."""
    return _findings_from_payload(json.loads(text), tool=tool)


class LycheeTool(Tool):
    name = "lychee"
    category = Category.LINT
    languages = ["markdown"]
    installer = "github-release:lycheeverse/lychee"

    def is_applicable(self, repo: Path) -> bool:
        return any(True for _ in iter_source_files(repo, _DOC_PATTERNS))

    def not_applicable_reason(self, repo: Path) -> str | None:
        return "no markdown/html documents (*.md, *.html)"

    def can_auto_install(self) -> bool:
        if platform.system() != "Linux":
            return False
        return platform.machine().lower() in ("x86_64", "aarch64")

    def install(self) -> tuple[bool, str]:
        if self.is_installed():
            return True, "lychee is already installed"
        if platform.system() != "Linux":
            return False, (
                "no verified GitHub-release install for this platform - "
                "install manually: brew install lychee (macOS) or fetch "
                "a binary from https://github.com/lycheeverse/lychee/releases"
            )
        machine = platform.machine().lower()
        if machine not in ("x86_64", "aarch64"):
            return False, (
                f"no verified release asset for {machine} - install via "
                "cargo/brew or from https://github.com/lycheeverse/lychee/releases"
            )
        asset = f"lychee-{machine}-unknown-linux-gnu.tar.gz"
        return install_github_release(
            "lycheeverse/lychee",
            asset,
            f"{asset}.sha256",
            "lychee",
            Path.home() / ".local" / "bin",
        )

    def run(self, repo: Path) -> list[Finding]:
        if not self.is_installed():
            return []
        paths = [
            str(p) for p in iter_source_files(repo, _DOC_PATTERNS)
        ]
        if not paths:
            return []

        payload = self._scan(repo, paths, offline=False)
        findings = _findings_from_payload(payload, tool=self.name)
        degraded = self._should_degrade(payload)
        if degraded:
            # Cannot distinguish dead sites from a dead network —
            # degrade to offline mode instead of flooding noise.
            findings = _findings_from_payload(
                self._scan(repo, paths, offline=True), tool=self.name
            )
        self.scan_metrics = {"mode": "offline-degraded" if degraded else "online"}
        return findings

    @staticmethod
    def _should_degrade(payload: dict) -> bool:
        """True when EVERY error is a network failure and no external
        link succeeded — the signature of a dead network, not dead docs."""
        errors = [
            entry
            for entries in (payload.get("error_map") or {}).values()
            for entry in entries
        ]
        network_errors = [e for e in errors if is_network_failure(e)]
        if not network_errors:
            return False
        external_ok = sum(
            1
            for entries in (payload.get("success_map") or {}).values()
            for entry in entries
            if _is_external(str(entry.get("url", "")))
        )
        return not external_ok and len(network_errors) == len(errors)

    def _scan(self, repo: Path, paths: list[str], *, offline: bool) -> dict:
        binary = shutil.which("lychee")
        if binary is None:
            return {}
        cmd = [
            binary, "--no-progress", "--format", "json",
            "--max-retries", "1", *self.extra_args(),
        ]
        if offline:
            cmd.append("--offline")
        out = run_tool(
            [*cmd, *paths], cwd=repo, tool=self.name, ok_codes=(0, 1, 2), timeout=600
        )
        if not out.stdout.strip():
            raise RuntimeError(
                f"lychee produced no JSON (exit {out.returncode}): "
                f"{(out.stderr or '').strip()[:200]}"
            )
        try:
            return json.loads(out.stdout)
        except json.JSONDecodeError as exc:
            raise RuntimeError(f"lychee JSON unparseable: {exc}") from exc
