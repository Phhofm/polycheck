"""Tests for the cspell adapter — the parser is pinned to the real
cspell-cli v9.x output captured live:

    fin/sloppy.py:1:5 - Unknown word (caluclate) fix: (calculate)
"""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from polycheck.config import Config
from polycheck.finding import Severity
from polycheck.tools.cspell import CspellTool

_requires = pytest.mark.skipif(
    shutil.which("cspell-cli") is None and shutil.which("npx") is None,
    reason="cspell-cli neither installed nor npx available",
)

_REAL_OUTPUT = """\
fin/sloppy.py:1:5 - Unknown word (caluclate) fix: (calculate)
fin/sloppy.py:1:15 - Unknown word (reuslts) fix: (results)
fin/sloppy.py:4:7 - Unknown word (Werification)
README.md:1:7 - Unknown word (projcet) fix: (project)
CSpell: Files checked: 2, Issues found: 4 in 2 files.
"""


def test_parser_reads_real_output():
    findings = CspellTool._parse(_REAL_OUTPUT)
    assert len(findings) == 4
    first = findings[0]
    assert (first.file, first.line, first.column) == ("fin/sloppy.py", 1, 5)
    assert first.message == "Unknown word 'caluclate' — did you mean 'calculate'?"
    assert first.severity == Severity.LOW
    bare = findings[2]
    assert bare.message == "Unknown word 'Werification'", "no fix suggestion, no invented one"
    assert "CSpell:" not in [f.message for f in findings], "the summary line is skipped"


def test_live_run_flags_hallucinated_identifiers(tmp_path: Path):
    (tmp_path / "sloppy.py").write_text(
        "def caluclate_reuslts(data):\n    return data\n", encoding="utf-8"
    )
    findings = CspellTool(config=Config()).run(tmp_path)
    words = {f.message for f in findings}
    assert any("caluclate" in m for m in words), words
    assert all(f.severity == Severity.LOW for f in findings)


def test_live_run_skips_nested_node_modules(tmp_path: Path):
    nm = tmp_path / "client" / "node_modules" / "pkg"
    nm.mkdir(parents=True)
    (nm / "x.py").write_text("def depenency_typo():\n    pass\n", encoding="utf-8")
    findings = CspellTool(config=Config()).run(tmp_path)
    assert not any("node_modules" in (f.file or "") for f in findings), (
        "nested node_modules must never be scanned (the markdownlint depth lesson)"
    )
