"""java-slop — polycheck-authored ast-grep slop rules for Java.

TS/JS batch D of the scb-check porting plan (2026-12-18): the SlopCodeBench
slop signatures PMD's errorprone category does not cover. Rules live in
``resources/java_slop_rules.yaml`` (package data), every one live-probed
against a seeded defect before shipping (batch discipline):

- ``System.out/err.println`` debugging left in library paths
- ``else`` after ``return`` in the then-branch (redundant nesting; the
  boolean ladder has its own, more specific rule to avoid double-flagging)
- if/else returning booleans instead of returning the expression

ast-grep ships via ``npm:@ast-grep/cli`` (same npx package-name fallback
as ts-slop). Java needs no manifest: detection is file-extension based.
"""

from __future__ import annotations

from pathlib import Path

from .astgrep import AstGrepSlopTool
from .base import iter_source_files


class JavaSlopTool(AstGrepSlopTool):
    name = "java-slop"
    languages = ["java"]

    _rules_file = "java_slop_rules.yaml"
    _default_rule_id = "java-slop-violation"

    def is_applicable(self, repo: Path) -> bool:
        return any(
            file.suffix == ".java"
            for file in iter_source_files(repo, ("*.java",))
        )
