"""Tests for the language detector."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from polycheck.detect import detect

_DETECT_CASES = [
    pytest.param(
        {"pyproject.toml": "[project]\nname='x'\n", "main.py": "print('hi')"},
        "python", id="python-manifest"),
    pytest.param(
        {"package.json": "{}", "index.js": "// js"}, "javascript", id="js"),
    pytest.param(
        {"tsconfig.json": "{}", "index.ts": "// ts"}, "typescript", id="ts"),
    # Repos like polycheck-less script collections: scripts/*.py with no
    # pyproject.toml must still detect Python (first external live test).
    pytest.param(
        {"scripts/run_eval.py": "print('hi')\n"}, "python", id="python-subdir"),
    pytest.param(
        {"src/app.ts": "const x = 1;\n"}, "typescript", id="ts-subdir"),
    pytest.param(
        {"tools/bin/deploy.sh": "echo hi\n"}, "shell", id="shell-nested"),
    pytest.param(
        {"client/App.vue": "<template><div/></template>\n"}, "vue", id="vue"),
    pytest.param(
        {"docs/guide.md": "# guide\n"}, "markdown", id="markdown"),
]


@pytest.mark.parametrize(("files", "expected"), _DETECT_CASES)
def test_detect_language(tmp_path: Path, files: dict, expected: str):
    for rel, content in files.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
    assert expected in {lang.slug for lang in detect(tmp_path)}


def test_detect_ignores_vendored_extensions(tmp_path: Path):
    venv = tmp_path / ".venv" / "lib"
    venv.mkdir(parents=True)
    (venv / "vendored.py").write_text("x = 1\n")

    slugs = {lang.slug for lang in detect(tmp_path)}

    assert "python" not in slugs




def test_web_detected_for_root_index_html(tmp_path: Path):
    (tmp_path / "index.html").write_text("<h1>x</h1>", encoding="utf-8")
    assert "web" in {lang.slug for lang in detect(tmp_path)}


def test_web_detected_for_serve_script(tmp_path: Path):
    (tmp_path / "package.json").write_text(
        json.dumps({"scripts": {"serve": "vite preview"}}), encoding="utf-8")
    assert "web" in {lang.slug for lang in detect(tmp_path)}


def test_web_not_detected_for_plain_package_json(tmp_path: Path):
    (tmp_path / "package.json").write_text(
        json.dumps({"name": "lib", "main": "index.js"}), encoding="utf-8")
    assert "web" not in {lang.slug for lang in detect(tmp_path)}
