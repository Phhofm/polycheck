"""ts-slop — polycheck-authored ast-grep slop rules for TypeScript.

The first polycheck-owned structural rule set, built because scb-check
0.2.0 ships 197 rules, all `language: python` (verified; its
`SCB_CHECK_EXTRA_SLOP_RULES` env mechanism does not reach the analysis
pipeline). The SlopCodeBench degradation forms are agent behavior, not
Python behavior — so the *intent* of the paper's slop patterns ports to
TypeScript even though every ast-grep pattern is written fresh.

Rules live in ``resources/ts_slop_rules.yaml`` (package data) and
target the TypeScript habits LLM assistants leave behind:

- index `for` loops over arrays instead of `for-of`/`map()`
- escape hatches: `as any`, `as unknown as T`, `@ts-ignore`,
  empty-object casts — the visible markers of type-system erosion
- swallowed errors (empty catch blocks)
- mechanical verbosity (`!!x`, if/else returning booleans)

Every rule was verified against a seeded TypeScript defect and against
real ast-grep output (0.51.3); the seeded verifier expects two findings
from the synthetic repo. ast-grep's `--json` lines are 0-indexed; the
Finding schema is 1-indexed.

Vue SFCs (`.vue`) are NOT covered yet: ast-grep 0.51 silently skips
them (no builtin language; verified — a spike file produced zero
matches with and without `--language vue`). Coverage needs ast-grep's
external-language config (tree-sitter-vue); `.ts` files — NestJS
backends, Ionic services — are the bulk of a TS codebase and are
covered fully.

ast-grep itself ships via ``npm:@ast-grep/cli``; the npx fallback uses
the package name (``npx -p @ast-grep/cli ast-grep``) because
``npx ast-grep`` cannot resolve the bin from the package name.
"""
from __future__ import annotations

from pathlib import Path

from .astgrep import AstGrepSlopTool
from .base import iter_source_files


class TsSlopTool(AstGrepSlopTool):
    name = "ts-slop"
    languages = ["typescript", "javascript"]

    _rules_file = "ts_slop_rules.yaml"
    _default_rule_id = "ts-slop-violation"

    def is_applicable(self, repo: Path) -> bool:
        # .js/.mjs/.cjs/.jsx are covered since 0.3.46: the four
        # language-agnostic rules carry `language: js` variants (verified
        # gap 2026-12-18 — a probe with identical slop patterns in .ts
        # and .js was flagged only for the .ts file).
        return any(
            file.suffix in (".ts", ".tsx", ".js", ".mjs", ".cjs", ".jsx")
            for file in iter_source_files(
                repo, ("*.ts", "*.tsx", "*.js", "*.mjs", "*.cjs", "*.jsx")
            )
        )
