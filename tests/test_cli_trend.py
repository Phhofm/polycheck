"""Tests for `polycheck trend` — the score/findings trend over the
scan history (reads the same scan-index.json the dashboard uses)."""
from __future__ import annotations

import json
from pathlib import Path

from conftest import cli_app as _app
from typer.testing import CliRunner


def _write_index(tmp_path: Path, entries: list[dict]) -> None:
    rd = tmp_path / "polycheck-reports"
    rd.mkdir(exist_ok=True)
    (rd / "scan-index.json").write_text(
        json.dumps(entries), encoding="utf-8"
    )


def _grade(score: int | None) -> str | None:
    if score == 100:
        return "A"
    return "B" if score and score >= 75 else None


def _entry(ts: str, total: int, score: int | None, new: int = 0,
           fixed: int = 0, profile: str = "default") -> dict:
    return {
        "ts": ts, "ts_display": ts, "file": f"history/{ts}.json",
        "profile": profile, "repo": "demo", "repo_path": "",
        "total": total, "by_severity": {}, "tools": [],
        "new": new, "fixed": fixed, "prev_total": 0,
        "loc": 1000,
        "score": score,
        "grade": _grade(score),
    }


def test_trend_prints_history_oldest_first(tmp_path: Path):
    _write_index(tmp_path, [
        _entry("20261220-100000", 10, 90),
        _entry("20261221-100000", 4, 96, new=1, fixed=7),
    ])

    result = CliRunner().invoke(_app(), ["trend", str(tmp_path)])

    assert result.exit_code == 0, result.output
    assert "20261220-100000" in result.output
    # oldest first: the first scan appears before the latest one
    assert result.output.index("20261220-100000") \
        < result.output.index("20261221-100000")
    assert "96" in result.output  # latest score


def test_trend_summarizes_the_latest_delta(tmp_path: Path):
    _write_index(tmp_path, [
        _entry("20261220-100000", 10, 90),
        _entry("20261221-100000", 4, 96, new=1, fixed=7),
    ])

    result = CliRunner().invoke(_app(), ["trend", str(tmp_path)])

    assert result.exit_code == 0, result.output
    assert "1 new" in result.output and "7 fixed" in result.output


def test_trend_without_history_fails_honestly(tmp_path: Path):
    (tmp_path / "polycheck-reports").mkdir()

    result = CliRunner().invoke(_app(), ["trend", str(tmp_path)])

    assert result.exit_code == 1
    assert "no scan history" in result.output
