"""Tests for the vue-tsc adapter — the drop-in tsc wrapper that
understands .vue SFCs. The output format is identical to tsc's
(verified live: `broken.vue(2,7): error TS2322: ...`, vue-tsc 3.x),
so the parser is shared with TscTool."""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from polycheck.config import Config
from polycheck.finding import Severity
from polycheck.tools.tsc import TscTool
from polycheck.tools.vue_tsc import VueTscTool

_requires = pytest.mark.skipif(
    shutil.which("vue-tsc") is None and shutil.which("npx") is None,
    reason="vue-tsc neither installed nor npx available",
)


def test_defers_to_vue_tsc_where_declared(tmp_path: Path):
    """tsc must NOT double-report in a subpackage that type-checks with
    vue-tsc (same .ts errors plus the SFCs)."""
    (tmp_path / "tsconfig.json").write_text("{}")
    (tmp_path / "package.json").write_text(
        '{"devDependencies": {"vue-tsc": "^2.0.0"}}'
    )
    (tmp_path / "App.vue").write_text("<template><div/></template>")
    tsc_selected = TscTool(config=Config())._select_subpackages(tmp_path)
    assert tsc_selected == [], "tsc defers where vue-tsc is declared"
    vue_selected = VueTscTool(config=Config())._select_subpackages(tmp_path)
    assert vue_selected == [Path(".")], "vue-tsc picks the subpackage up"


def test_selects_subpackages_with_tsconfig_dep_and_sfc(tmp_path: Path):
    (tmp_path / "client").mkdir()
    (tmp_path / "client" / "tsconfig.json").write_text("{}")
    (tmp_path / "client" / "package.json").write_text(
        '{"devDependencies": {"vue-tsc": "^2.0.0"}}'
    )
    (tmp_path / "client" / "App.vue").write_text("<template><div/></template>")
    (tmp_path / "server").mkdir()
    (tmp_path / "server" / "tsconfig.json").write_text("{}")

    selected = VueTscTool(config=Config())._select_subpackages(tmp_path)

    assert selected == [Path("client")], "tsconfig alone is not enough"


def test_parse_reads_the_shared_tsc_format():
    findings = VueTscTool._parse(
        "broken.vue(2,7): error TS2322: Type 'string' is not assignable to type 'number.'\\n",
        tool="vue-tsc",
    )
    assert len(findings) == 1
    f = findings[0]
    assert (f.tool, f.rule, f.file, f.line, f.column) == (
        "vue-tsc", "TS2322", "broken.vue", 2, 7,
    )
    assert f.severity == Severity.HIGH


@_requires
def test_live_run_flags_the_sfc_type_error(tmp_path: Path):
    (tmp_path / "package.json").write_text(
        '{"name": "v-verify", "private": true, '
        '"devDependencies": {"vue-tsc": "^2.0.0"}}'
    )
    (tmp_path / "tsconfig.json").write_text(
        '{"compilerOptions": {"target": "ES2022", "module": "ESNext", '
        '"moduleResolution": "bundler", "strict": true, "noEmit": true}, '
        '"include": ["*.vue", "*.ts"]}'
    )
    (tmp_path / "broken.vue").write_text(
        '<script setup lang="ts">\\n'
        'const count: number = "not a number";\\n'
        "</script>\\n\\n<template>\\n  <div>{{ count }}</div>\\n</template>\\n"
    )

    findings = VueTscTool(config=Config()).run(tmp_path)

    assert findings, "the SFC type error must be flagged"
    f = findings[0]
    assert f.file == "broken.vue"
    assert f.rule.startswith("TS")
    assert f.severity == Severity.HIGH
