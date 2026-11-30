"""Tests for the lychee adapter — parser pinned to the real 0.24.2 JSON
payload captured live:

    {"error_map": {"fofs.md": [{"url": "...", "status": {"text": ...},
      "span": {"line": 3, "column": 3}, ...}]}, "successful": 0, ...}

Behavioral facts pinned live: exit 0 = clean, 2 = problems found; local
file errors and HTTP rejections both land in error_map; network failures
carry a "Network error:" status prefix; --offline excludes external
links entirely (exit 0) while keeping local-file checks.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from polycheck.config import Config
from polycheck.finding import Severity
from polycheck.profiles import is_skipped, resolve_profile
from polycheck.tools.lychee import LycheeTool, is_network_failure, parse_lychee_json

_requires_lychee = pytest.mark.skipif(
    shutil.which("lychee") is None,
    reason="lychee not installed",
)

_REAL_PAYLOAD = {
    "total": 4,
    "unique": 4,
    "successful": 0,
    "errors": 2,
    "error_map": {
        "fofs.md": [
            {
                "url": "file:///repo/also-gone.md",
                "status": {
                    "text": "File not found. Check if file exists and path is correct",
                    "details": "File not found. Check if file exists and path is correct",
                },
                "span": {"line": 4, "column": 3},
            },
            {
                "url": "https://github.com/lycheeverse/this-repo-does-not-exist",
                "status": {"text": "Rejected status code: 404 Not Found", "code": 404},
                "span": {"line": 3, "column": 3},
            },
        ]
    },
    "success_map": {},
}


def test_parser_reads_real_payload():
    findings = parse_lychee_json(
        json.dumps(_REAL_PAYLOAD), tool="lychee"
    )

    assert len(findings) == 2
    by_url = {f.message: f for f in findings}
    assert len(by_url) == 2
    for f in findings:
        assert f.file == "fofs.md"
        assert f.rule == "dead-link"
        assert f.severity == Severity.MEDIUM
        assert f.line and f.line >= 1
    lines = {f.line for f in findings}
    assert lines == {3, 4}


def test_network_errors_are_classified():
    network = {
        "url": "https://dead-host.example.org/x",
        "status": {
            "text": "Network error: Connection failed. Check network "
            "connectivity and firewall settings (error sending request "
            "for url (https://dead-host.example.org/x))"
        },
    }
    assert is_network_failure(network) is True

    http_reject = {
        "url": "https://github.com/lycheeverse/gone",
        "status": {"text": "Rejected status code: 404 Not Found", "code": 404},
    }
    assert is_network_failure(http_reject) is False

    file_missing = {
        "url": "file:///repo/gone.md",
        "status": {"text": "File not found. Check if file exists and path is correct"},
    }
    assert is_network_failure(file_missing) is False


def test_offline_degrade_rewrites_network_noise(tmp_path, monkeypatch):
    """When every external check failed network-class and none succeeded,
    the scan cannot distinguish a dead site from a dead network — the
    adapter re-runs with --offline (externals excluded, local checks
    kept) and marks the metrics, instead of flooding noise or failing."""
    import polycheck.tools.lychee as mod

    online_payload = {
        "total": 2,
        "successful": 0,
        "errors": 2,
        "error_map": {
            "README.md": [
                {
                    "url": "https://dead-host-a.example.org/x",
                    "status": {"text": "Network error: Connection failed."},
                    "span": {"line": 3, "column": 3},
                },
                {
                    "url": "https://dead-host-b.example.org/y",
                    "status": {"text": "Network error: Connection failed."},
                    "span": {"line": 4, "column": 3},
                },
            ]
        },
        "success_map": {},
    }
    offline_payload = {
        "total": 2,
        "successful": 0,
        "errors": 0,
        "error_map": {},
        "success_map": {},
    }

    calls: list[list[str]] = []

    def fake_run(argv, **kwargs):
        calls.append(list(argv))
        out = offline_payload if "--offline" in argv else online_payload

        class _Out:
            returncode = 0 if "--offline" in argv else 2
            stdout = json.dumps(out)
            stderr = ""

        return _Out()

    monkeypatch.setattr("polycheck.tools.base.subprocess.run", fake_run)
    # CI has no lychee: run() must reach the patched subprocess even
    # when the binary is absent (the sonarless env-dependency lesson —
    # tests that exercise run() patch is_installed and which too).
    monkeypatch.setattr(LycheeTool, "is_installed", lambda self: True)
    monkeypatch.setattr(mod.shutil, "which", lambda name: "/usr/bin/lychee" if name == "lychee" else None)
    (tmp_path / "README.md").write_text("# r\n", encoding="utf-8")

    tool = LycheeTool(config=Config())
    findings = tool.run(tmp_path)

    assert findings == []
    assert len(calls) == 2
    assert "--offline" in calls[1]
    assert tool.scan_metrics == {"mode": "offline-degraded"}


def test_offline_degrade_skipped_when_network_proven(tmp_path, monkeypatch):
    """A 404 next to a working external link proves the network is up:
    no degrade re-run, findings reported as-is."""
    import polycheck.tools.lychee as mod

    payload = {
        "total": 2,
        "successful": 1,
        "errors": 1,
        "error_map": {
            "README.md": [
                {
                    "url": "https://github.com/lycheeverse/gone",
                    "status": {"text": "Rejected status code: 404 Not Found"},
                    "span": {"line": 3, "column": 3},
                }
            ]
        },
        "success_map": {"README.md": [{"url": "https://example.org/"}]},
    }
    calls: list[list[str]] = []

    def fake_run(argv, **kwargs):
        calls.append(list(argv))

        class _Out:
            returncode = 2
            stdout = json.dumps(payload)
            stderr = ""

        return _Out()

    monkeypatch.setattr("polycheck.tools.base.subprocess.run", fake_run)
    monkeypatch.setattr(LycheeTool, "is_installed", lambda self: True)
    monkeypatch.setattr(mod.shutil, "which", lambda name: "/usr/bin/lychee" if name == "lychee" else None)
    (tmp_path / "README.md").write_text("# r\n", encoding="utf-8")

    tool = LycheeTool(config=Config())
    findings = tool.run(tmp_path)

    assert len(calls) == 1
    assert len(findings) == 1
    assert tool.scan_metrics == {"mode": "online"}


def test_unexpected_exit_code_raises(tmp_path, monkeypatch):
    import polycheck.tools.lychee as mod

    class _Out:
        returncode = 3
        stdout = ""
        stderr = "boom"

    monkeypatch.setattr("polycheck.tools.base.subprocess.run", lambda *a, **k: _Out())
    monkeypatch.setattr(LycheeTool, "is_installed", lambda self: True)
    monkeypatch.setattr(mod.shutil, "which", lambda name: "/usr/bin/lychee" if name == "lychee" else None)
    (tmp_path / "README.md").write_text("# r\n", encoding="utf-8")

    with pytest.raises(RuntimeError, match="boom"):
        LycheeTool(config=Config()).run(tmp_path)


def test_lychee_is_deep_only():
    assert is_skipped(LycheeTool, None) is True  # default scan: network-bound
    assert is_skipped(LycheeTool, resolve_profile("pr")) is True
    assert is_skipped(LycheeTool, resolve_profile("deep")) is False


def test_not_applicable_without_documents(tmp_path: Path):
    tool = LycheeTool(config=Config())
    assert tool.is_applicable(tmp_path) is False
    assert "markdown" in (tool.not_applicable_reason(tmp_path) or "")


@_requires_lychee
def test_live_run_flags_deleted_local_file(tmp_path: Path):
    (tmp_path / "README.md").write_text(
        "# Verify\n\n- [gone](./deleted.md)\n", encoding="utf-8"
    )

    findings = LycheeTool(config=Config()).run(tmp_path)

    assert findings, "deleted local file must be flagged"
    f = findings[0]
    assert f.file == "README.md"
    assert f.line == 3
    assert f.severity == Severity.MEDIUM
