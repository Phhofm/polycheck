# polycheck

[![CI](https://github.com/Phhofm/polycheck/actions/workflows/ci.yml/badge.svg)](https://github.com/Phhofm/polycheck/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/polycheck)](https://pypi.org/project/polycheck/)
[![Python](https://img.shields.io/pypi/pyversions/polycheck)](https://pypi.org/project/polycheck/)

A polyglot static-analysis pipeline, dashboard, and MCP server that lets deterministic analyzers do the cheap exhaustive pass so your LLM only triages verified findings.

## Why

polycheck started when a teammate's *"Bug Hunting with Claude Code"* post concluded: massive tokens burned, barely anything usable came out. The counter-proposal was simple — don't let the LLM spray-and-pray at your codebase; let deterministic analyzers do the cheap exhaustive pass and hand the LLM only verified findings to triage.

AI coding agents degrade codebases over iterative tasks: *SlopCodeBench* ([arXiv:2603.24755](https://arxiv.org/abs/2603.24755)) measured structural erosion rising in **80%** of trajectories and verbosity in **89.8%**. Prompting the agent to write cleaner code improves the initial quality but does not stop the degradation rate.

Static analyzers catch what prompts miss, and handing an LLM a structured findings list costs a fraction of having it re-read your whole repo.

## Architecture

```text
                        ┌─────────────────────────────────────────────┐
                        │ repo                                        │
                        └──────────────┬──────────────────────────────┘
                                       ▼
                        ┌─────────────────────────────────────────────┐
                        │ detect: languages, manifests, subpackages   │
                        └──────────────┬──────────────────────────────┘
                                       ▼
        ┌──────────────────────────────────────────────────────────────┐
        │ 37 bundled adapters (each one Tool: run → parse → Finding)   │
        │                                                              │
        │  Python     ruff · mypy · vulture · pip-audit · deptry       │
        │             tach · coverage · test-slop                      │
        │  JS/TS      eslint · tsc · vue-tsc · knip · npm-audit        │
        │             depcheck · dependency-cruiser · ts-slop          │
        │  Rust/Go    clippy · cargo-audit · golangci-lint             │
        │             govulncheck                                      │
        │  Java       pmd · tiger-style · java-slop                    │
        │  Security   gitleaks · semgrep · zizmor · actionlint         │
        │  Universal  scb-check · sonarless (SonarQube, Docker)        │
        │             cspell · shellcheck · hadolint                   │
        │  Runtime    lighthouse · axe-core (the built app, Chrome)    │
        │  Docs       markdownlint-cli2 · lychee · docs-drift          │
        └──────────────┬───────────────────────────────────────────────┘
                       ▼
        ┌─────────────────────────────────────────────┐
        │ normalize + dedupe → one Finding schema     │
        │ (tool, rule, severity, file, line)          │
        └──────────────┬──────────────────────────────┘
                       ▼
        ┌─────────────────────────────────────────────┐    ┌──────────────────────┐
        │ polycheck-reports/                          │    │ polycheck baseline   │
        │  report.{md,json,sarif} + history/<ts>.json │──▶ │ .polycheck.yml       │
        │  scan-index.json + dashboard.html           │    │  suppress:           │
        └──────────────┬──────────────────────────────┘    └──────────────────────┘
                       ▼
        ┌─────────────────────────────────────────────┐
        │ consumers:                                  │
        │  · dashboard / GUI server (humans)          │
        │  · MCP polycheck.run (the LLM reads the     │
        │    report, triages, fixes, re-scans)        │
        └─────────────────────────────────────────────┘
```

1. **Deterministic sweep:** Runs applicable analyzers across your repo and normalizes every result to one schema (`tool`, `rule`, `severity`, `file`, `line`).
2. **Built-in anti-slop metrics:** `scb-check` (a separate pipx package, installed alongside the other analyzers via `polycheck install`) measures duplicated AST blocks, slop patterns, and complexity-mass erosion; `ts-slop`, `test-slop`, and the `tiger-style` pack are polycheck-authored ast-grep rule packs.
3. **Slim MCP + triage loop:** Exposes `polycheck.run` and `polycheck.audit_run` so the LLM reads compact reports, triages real bugs vs false positives (`.polycheck.yml` `suppress:`), and snapshots accepted state (`polycheck baseline`).
4. **Self-auditing fleet:** `polycheck verify-tools` tests installed analyzers against seeded defects so silently broken tools never give a false bill of health.

## Features

| Feature | What you get |
|---------|--------------|
| Analyzer fleet | One command runs 37 bundled analyzers across Python, JS/TS, Vue, Rust, Go, Java, shell, Docker, GitHub Actions, docs — no per-tool setup |
| Profiles | `--profile deep` for repo onboarding, `--profile pr` for fast changed-file pre-push gates |
| Scan history | Every run snapshots findings with fingerprints into `<report-dir>/history/` and computes new/fixed deltas against the previous scan |
| Dashboard + GUI | Static `dashboard.html` (Signal design) or the interactive GUI server: project state machine, severity-filterable findings, rescan button, live progress |
| Codebase rating | Documented density formula with severity caps, 99-cap, and triviality cap — Lighthouse-style ring, grade per scan in the history |
| Baseline & suppressions | `polycheck baseline` + `run --diff` shows only what is new; `FALSE-POSITIVE` verdicts persist in `.polycheck.yml` |
| Pre-push gate | `polycheck init --git-hook pre-push` blocks pushes with HIGH+ findings in changed files |
| Reviewer subagent | `polycheck init` writes a `polycheck-reviewer` agent for Kilo/OpenCode/Claude — triage runs off the main chat |
| Seeded verification | `polycheck verify-tools` catches silently broken analyzers before they give a false bill of health |
| MCP server | Two tools (`polycheck.run`, `polycheck.audit_run`) + five resources; reports stay file-backed per Code Mode |
| Docs verifiers | `markdownlint-cli2`, `lychee`, and `docs-drift` — stale badges, broken links, and claims that no longer match the repo |
| Runtime lane | `lighthouse` + `axe-core` audit the built web app in the deep profile; the dashboard gains a Runtime section with per-tool cards and a Run button |
| LLM review lane | A dashboard card that asks an OpenAI-compatible endpoint for judgment-based improvements structure/docs/architecture/UX — curated bundle, credential guard, separate history, never in the score |

**Want the full coding harness?** **[vibecode-harness](https://github.com/Phhofm/vibecode-harness)** installs `polycheck` + `vibecode-skill` together in one command.

## Quickstart

### Install with an AI Agent (Recommended)

Paste this prompt into your coding agent (Claude Code, OpenCode, Kilo Code, Antigravity, etc.):

```text
Inspect https://github.com/Phhofm/polycheck (read README.md and DOCS.md first).

1. Check my machine for `pipx`, `docker`, `sonarless`, and existing agent configs (`~/.claude`, `~/.config/kilo`, `~/.config/opencode`).
2. Explain what is missing — specifically note that Docker + sonarless unlock SonarQube's 30+ language deep analysis (optional, everything else works without Docker), and separate agent-installable packages from human-only commands (Docker, sonarless, system binaries).
3. Summarize the planned installs and config changes, and wait for my confirmation before running anything.
4. Once confirmed, install `polycheck` via `pipx`, run `polycheck init --host all --scope global --yes`, run `polycheck doctor --json .` + `polycheck verify-tools`, and offer to run a scan on my current repo.
```

### Manual Quickstart

```bash
pipx install polycheck
polycheck setup . --yes                              # one command: readiness + install hints + project wiring
polycheck init --host all --scope global --dry-run   # preview host wiring (setup only writes project scope)
polycheck init --host all --scope global             # wire Kilo / OpenCode / Claude
polycheck verify-tools                               # smoke-test installed analyzers
polycheck run .                                      # first scan (writes polycheck-reports/)
polycheck dashboard .                                # static dashboard.html
polycheck dashboard ~/Documents/GitHub --serve       # or the GUI: new scans from the browser
```

Then restart your coding assistant and run `/polycheck` (or `polycheck run .` in any repo).

## Foundations & References

- **SlopCodeBench** ([arXiv:2603.24755](https://arxiv.org/abs/2603.24755), [scbench.ai](https://www.scbench.ai)) — erosion and verbosity metrics for agent-written code.
- **No AI Slop Manifesto** ([slopmanifesto.com](https://www.slopmanifesto.com/)) — Resolution 12: anything a linter or automated check can catch, let it catch.
- **Code Mode** ([Cloudflare](https://blog.cloudflare.com/code-mode/)) — tiny MCP tool surface, file-backed reports, CLI for composition.
- **TigerStyle** ([TigerBeetle](https://github.com/tigerbeetle/tigerbeetle/blob/main/docs/TIGER_STYLE.md), [tigerstyle.dev](https://tigerstyle.dev)) — safety, performance, developer experience as explicit coding rules; polycheck ships a detectable subset as the `tiger-style` rule pack.
- **Runtime lane:** polycheck is static analysis — it sees the code, not the running app. For web apps, the `lighthouse` and `axe-core` adapters audit the **built app** (Core Web Vitals + accessibility) in the deep profile, with a Runtime section on the dashboard.

## Documentation

See **[DOCS.md](DOCS.md)** for the full 34-tool matrix, scan profiles, `.polycheck.yml` configuration schema, CLI reference, MCP server & manual JSON setup, `sonarless`/Docker setup, the dashboard & codebase-rating formula, and extending `polycheck`.
