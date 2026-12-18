"""Tests for test-slop — the assertion-less Python test detector."""
from __future__ import annotations

from pathlib import Path

from polycheck.tools.test_slop import TestSlopTool


def test_applicability_follows_test_files(tmp_path: Path):
    (tmp_path / "test_app.py").write_text(
        "def test_x():\n    assert True\n", encoding="utf-8"
    )
    assert TestSlopTool().is_applicable(tmp_path) is True
    (tmp_path / "app.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "test_app.py").unlink()
    assert TestSlopTool().is_applicable(tmp_path) is False


def test_docstring_describes_the_python_tool():
    """The class was a copy-paste of ts_slop's (TsSlopTool, TS docstring);
    pin that the docs describe what this module actually does."""
    import polycheck.tools.test_slop as m

    doc = m.__doc__ or ""
    assert "Python" in doc
    assert "TypeScript" not in doc
