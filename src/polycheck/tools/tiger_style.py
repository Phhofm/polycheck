"""tiger-style — TigerBeetle's coding standard as polycheck rules.

TigerStyle (``docs/TIGER_STYLE.md`` in tigerbeetle/tigerbeetle) is a
coherent coding philosophy — safety, performance, developer experience —
with several rules that are mechanically detectable. This adapter ships
the expressible subset as an ast-grep rule pack (one of polycheck's own
slop rule files, same harness as ts-slop/test-slop):

- compound conditions (3+ operands) split into nested if/else — "push
  ifs up and fors down", every case visibly handled (all languages)
- compound assertions ``assert a and b`` → ``assert(a); assert(b)`` —
  precise failure information (Python)
- ``.unwrap()`` on Result/Option — "all errors must be handled"; 92% of
  catastrophic production failures are mishandled non-fatal errors
  (Rust, tests excluded — unwrap is the test idiom)
- empty catch blocks and ``printStackTrace()`` (Java)

Deliberately NOT in v1: the assertion-density rule (>= 2 assertions per
function is TigerStyle's most distinctive rule, but flagging every
zero-assert function floods ordinary codebases — v2 candidate as an
opt-in), the 70-line function limit (scb-check's erosion metric already
surfaces function size), and line length (ruff E501 covers it).
"""
from __future__ import annotations

from pathlib import Path

from .astgrep import AstGrepSlopTool
from .base import iter_source_files

_TIGER_EXTENSIONS = (
    "*.py", "*.ts", "*.tsx", "*.js", "*.mjs", "*.cjs", "*.jsx",
    "*.go", "*.rs", "*.java",
)


class TigerStyleTool(AstGrepSlopTool):
    name = "tiger-style"
    languages = [
        "python", "typescript", "javascript", "go", "rust", "java",
    ]

    _rules_file = "tiger_style_rules.yaml"
    _default_rule_id = "tiger-violation"

    def is_applicable(self, repo: Path) -> bool:
        return any(
            file.suffix in (".py", ".ts", ".tsx", ".js", ".mjs", ".cjs",
                            ".jsx", ".go", ".rs", ".java")
            for file in iter_source_files(repo, _TIGER_EXTENSIONS)
        )
