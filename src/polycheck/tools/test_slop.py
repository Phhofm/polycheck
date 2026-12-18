"""test-slop — flags assertion-less Python tests.

A test that cannot fail proves nothing: the shipped ast-grep rule
``unassertive-test`` (``resources/test_slop_rules.yaml``, package data)
matches ``def test_*`` functions containing neither an ``assert`` nor a
``pytest.raises`` — the assertion-less test shape that survives green
suites while verifying nothing (the SlopCodeBench "tests stay green"
failure mode, applied to the test layer itself).

Applicability: repos with ``test_*.py`` / ``*_test.py`` files. The scan
runs ast-grep (``npm:@ast-grep/cli``) directly when installed, else via
the npx fallback (``npx -p @ast-grep/cli ast-grep`` — the explicit
``-p`` form is required because ``npx ast-grep`` cannot resolve the bin
from the package name). ast-grep's ``--json`` lines are 0-indexed; the
Finding schema is 1-indexed.

The seeded verifier (``polycheck verify-tools``) writes one
assertion-less and one real test and expects exactly the assertion-less
one flagged.
"""
from __future__ import annotations

from pathlib import Path

from .astgrep import AstGrepSlopTool
from .base import iter_source_files


class TestSlopTool(AstGrepSlopTool):
    name = "test-slop"
    languages = ["python"]

    _rules_file = "test_slop_rules.yaml"
    _default_rule_id = "test-slop-violation"

    def is_applicable(self, repo: Path) -> bool:
        return any(
            file.name.startswith("test_") or file.name.endswith("_test.py")
            for file in iter_source_files(repo, ("test_*.py", "*_test.py"))
        )
