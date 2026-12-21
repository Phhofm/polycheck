"""Packaging consistency: every bundled resource must ship in the wheel.

The review lane loads `resources/review_prompt.md` via importlib.resources
(review._prompt_template) — a resource missing from package-data works in
the source tree and breaks in every pip-installed copy (regression caught
live on 2026-12-21: pipx install of the dev tree shipped no review_prompt).
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _pyproject() -> dict:
    if sys.version_info >= (3, 11):
        import tomllib
        return tomllib.loads(
            (ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    import tomli as tomllib
    return tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))


def test_every_loaded_resource_dir_is_in_package_data():
    patterns = _pyproject()["tool"]["setuptools"]["package-data"]["polycheck"]
    assert any("resources/" in p and "*.md" in p for p in patterns), (
        f"resources/*.md missing from package-data: {patterns}")


def test_review_prompt_resource_is_present_and_loadable():
    from polycheck.review import _prompt_template

    prompt = _prompt_template()
    assert "suggestion" in prompt.lower()
