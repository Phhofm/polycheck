# polycheck Documentation

Complete reference for `polycheck` CLI, profiles, configuration, analyzers, MCP server, and extending the pipeline.

**Tested with Kilo Code VS Code Extension using GLM 5.3 Flash on Ubuntu Budgie.**

---

## Contents

1. [Host Initialization & `/polycheck` Workflow](#host-initialization--polycheck-workflow)
2. [Report Outputs & Schema](#report-outputs--schema)
3. [Anti AI-Slop Metrics (`scb-check`)](#anti-ai-slop-metrics-scb-check)
4. [Scan Profiles](#scan-profiles)
5. [CLI Reference](#cli-reference)
6. [The Daily Loop (Baseline, Suppressions, Pre-Push, Reviewer)](#the-daily-loop)
7. [Configuration (`.polycheck.yml`)](#configuration)
8. [Tool Matrix (37 Analyzers)](#tool-matrix)
   - [The runtime lane](#the-runtime-lane) · [The LLM review lane](#the-llm-review-lane)
9. [Architecture & `sonarless` (Docker)](#architecture--sonarless-docker)
10. [MCP Server Reference & Manual Setup](#mcp-server-reference)
11. [Standalone LLM Skill](#use-polycheck-from-an-llm-skill)
12. [Verifying Analyzers & Adding Tools](#verifying-analyzers--adding-tools)
13. [Origin, Philosophy & Acknowledgments](#origin--philosophy)

---

## Host Initialization & `/polycheck` Workflow

Initialize slash commands, reviewer subagents, and MCP config globally or per project:

```bash
polycheck init --host all --scope global            # all projects
polycheck init --host all --scope global --dry-run  # preview first
polycheck init --host all --scope project           # single repo only
polycheck init --host kilo,opencode --scope global --yes
polycheck init --host claude --scope project --force
polycheck init --host all --scope global --no-mcp
polycheck init --host all --scope global --mcp-only
```

| Host | Project files | Global files |
| --- | --- | --- |
| Kilo Code | `.kilo/commands/polycheck.md` and `kilo.jsonc` | `~/.config/kilo/commands/polycheck.md` and `~/.config/kilo/kilo.jsonc` |
| OpenCode | `.opencode/commands/polycheck.md` and `opencode.jsonc` | `~/.config/opencode/commands/polycheck.md` and `~/.config/opencode/opencode.jsonc` |
| Claude Code | `.claude/skills/polycheck/SKILL.md` and `.mcp.json` | `~/.claude/skills/polycheck/SKILL.md` and `~/.claude.json` |

Restart your assistant after `polycheck init`, then run `/polycheck` (or ask it to `run polycheck`):
1. Calls `polycheck.run`, checks dependencies, and asks before installing missing tools.
2. Runs applicable analyzers and writes reports to `polycheck-reports/`.
3. Groups findings by tool and severity, asks before applying fixes, and reruns to verify.
4. Suggests `polycheck baseline` for accepted state and `.polycheck.yml` `suppress:` for false positives.
5. Falls back to `polycheck run . --severity MEDIUM` if MCP is unavailable. Session summaries live under `.polycheck/`.

---

## Report Outputs & Schema

`polycheck run <repo>` writes `<repo>/polycheck-reports/`:
- `polycheck-report.md` — human- and LLM-friendly triage report
- `polycheck-report.json` — canonical machine-readable findings
- `polycheck-report.sarif` — IDE / GitHub code-scanning integration

Stable `Finding` schema:

```json
{
  "tool": "sonarless",
  "rule": "sonar:bug:S3776",
  "severity": "HIGH",
  "category": "security",
  "message": "Complexity of this function is too high",
  "file": "src/parser.py",
  "line": 42,
  "fixable": false
}
```

---

## Anti AI-Slop Metrics (`scb-check`)

`scb-check` runs on every scan with zero extra install, derived from [SlopCodeBench](https://www.scbench.ai):

| Metric | Category | What it catches |
|--------|----------|-----------------|
| Duplicated AST blocks | `duplication` | Copy-paste-variant functions that drifted apart |
| Slop patterns | `lint` | `range(len(x))` instead of `enumerate`, `dict.get(k, None)`, trivial pass-through wrappers |
| Complexity-mass concentration | `complexity` | Erosion: total complexity piling up in single functions while file count grows |

- **Language coverage:** Python slop rules + `ts-slop` (ast-grep TypeScript **and JavaScript** rules: index loops, `as any`/`as unknown as`, `@ts-ignore`, empty catch, `!!` casts, bool-cast/ternary/ladder slop from the SlopCodeBench port) + the `tiger-style` pack (py/ts/js/go/rust/java). Duplication and erosion metrics are cross-language. Module boundaries/circular imports are covered by `tach` (Python) and `dependency-cruiser` (JS/TS) in `deep`. Vue SFCs (`.vue`) are not covered yet.
- **Trendable composites:** `polycheck-report.json` includes `verbosity`, `erosion`, and `cog_erosion` under top-level `metrics`. Read all three together — a sprawling `if/elif` ladder can show `0.0` on `erosion` while `verbosity` and `cog_erosion` spike.

---

## Scan Profiles

| Profile | Tools | Scope | Gate |
|---------|-------|-------|------|
| *(default)* | All installed + applicable, fast pass | Whole repo | `MEDIUM` |
| `--profile pr` | Fast tools only (no Docker/network-heavy, no structural) | Changed tracked files (`git diff` vs `HEAD` / merge-base) | `HIGH` |
| `--profile deep` | Everything incl. `sonarless`, `semgrep`, `pip-audit`, `npm-audit`, structural adapters | Whole repo | None (feeds triage → `polycheck baseline`) |

Before your first `--profile deep` run, check `polycheck doctor --json` for missing analyzers and Docker/`sonarless` status.

---

## CLI Reference

```bash
polycheck run [PATH]                      # run all applicable tools (exits 1 at >= --fail-on, default MEDIUM)
polycheck run . --tool ruff --tool mypy    # restrict to specific tools
polycheck run . --severity MEDIUM          # drop INFO / LOW findings
polycheck run . --fail-on HIGH             # exit 1 if any HIGH/CRITICAL (CI)
polycheck run . --install                  # install missing tools, then run
polycheck run . --parallel                 # run tools concurrently
polycheck run . --profile pr               # fast tools, changed-file scope, HIGH gate
polycheck run . --profile deep             # every tool incl. heavy ones, no gate
polycheck run . --output markdown          # markdown only (no JSON / sarif)
polycheck baseline .                       # snapshot current findings
polycheck run . --diff                     # only findings NEW since the baseline
polycheck init --host all --scope global   # initialize /polycheck workflows
polycheck init --dry-run --host all        # preview initialization
polycheck init --host all --agents-only    # write only the reviewer subagent
polycheck init --scope project --git-hook pre-push   # dev-cycle quality gate
polycheck setup                            # one command: doctor's readiness + the missing tools' install commands as next steps + the project-scope init (never installs anything itself)
polycheck doctor                           # show installed/missing tools, exit 0 by default
polycheck doctor --json                    # machine-readable readiness: tools, prerequisites, profiles, install policy
polycheck doctor --fail-on-missing         # exit 1 when tools are missing
polycheck install                          # install every missing tool
polycheck install ruff mypy                # install specific tools
polycheck list-tools                       # list every available analyzer

Scan-history retention (both lanes prune independently; 0 disables):
`.polycheck.yml` -> `history: {keep: 50}` (default 50).
polycheck verify-tools                     # verify supported analyzers on synthetic repos
polycheck verify-tools --install --yes     # install missing auto-installable tools, then verify
polycheck verify-tools --include-heavy     # include Docker/network-heavy tools
polycheck prompt --plain                   # print the triage prompt
polycheck mcp                              # start the MCP server
polycheck detected                         # show the languages polycheck detects here
polycheck dashboard <report-dir>           # generate dashboard.html from scan history
polycheck dashboard <root> --serve         # interactive GUI server (New scan form, port 8137)
polycheck app [PATH]                       # ensure the server runs, then open the browser
polycheck trend [PATH]                     # score/findings trend over the scan history
polycheck baseline [PATH] --profile pr     # snapshot findings as the diff baseline (same flags as run)
polycheck diff [PATH] --since v1.0         # findings delta against a git tag (worktree scan, gate on new)
polycheck explain <tool>                   # install hints for one tool
```

A second `dashboard --serve` never crashes: when the GUI is already up
it reports the URL and exits cleanly (`polycheck app` reuses it too);
a port held by another program gets a `--port` hint. The System card
shows SonarQube (sonarless) readiness — deep scans start the container
on demand, the status is display-only.

---

## The Daily Loop

### Baseline & Durable Suppressions

```bash
polycheck baseline .        # snapshot accepted findings to polycheck-reports/polycheck-baseline.json
polycheck run . --diff      # report only NEW findings
```

Persist `FALSE POSITIVE` or mitigated verdicts in `.polycheck.yml` so they are never re-argued:

```yaml
suppress:
  - F401                       # suppress rule everywhere
  - SC2086@scripts/legacy.sh   # suppress rule in one file only
  - S1172@cli.py@2026-07-01    # DEFERMENT: expires on the date — the finding counts again and the runner asks for re-triage. Undated entries are permanent verdicts.
```

### Pre-Push Gate

```bash
polycheck init --scope project --git-hook pre-push
```

Installs `.git/hooks/pre-push` (never overwrites an existing hook) running `polycheck run . --parallel --profile pr` to block pushes on `HIGH+` findings in changed tracked files.

### Reviewer Subagent (`polycheck-reviewer`)

`polycheck init` writes a `polycheck-reviewer` subagent (Kilo: `.kilo/agent/`, OpenCode: `.opencode/agent/`, Claude: `.claude/agents/`). Delegating reviews keeps the main chat clean: the subagent writes `polycheck-reports/polycheck-review-checklist.md` and returns only counts + top actions. Use `--no-agents` to skip or `--agents-only` to write only the subagent.

### Triage Prompt

```bash
polycheck prompt --plain
```

---

## Configuration

Drop `.polycheck.yml` (or `.polycheck.toml`) at the repo root:

```yaml
enable:                 # only run these tools (default: all applicable)
  - ruff
  - mypy
  - gitleaks
  - sonarless
disable:                # never run these tools
  - pylint
severity_threshold: MEDIUM
timeout: 600            # per-tool seconds
output:
  formats: [markdown, json, sarif]
  report_dir: polycheck-reports
extra_args:             # per-tool extra CLI args
  ruff: ["--select", "E,F"]
  eslint: ["--max-warnings", "0"]
```

To disable `sonarless` even when Docker is running:

```yaml
disable:
  - sonarless
```

---

## Tool Matrix

> **Runtime note:** polycheck is static analysis. For web apps, the runtime
> lane complements it on the **built app** — **Lighthouse** (Core Web Vitals,
> payload size, render-blocking resources) and **axe-core** (accessibility)
> run as dedicated adapters (`deep` profile, heavy: Chrome + npx /
> chromedriver required; see the rows below and `### The runtime lane`).

| Language / Surface | Tool | What it does |
|--------------------|------|--------------|
| Python | `ruff` | Fast linter + import sort |
| Python | `mypy` | Static type checker |
| Python | `vulture` | Dead code (with whitelist support) |
| Python | `pip-audit` | CVE scan in dependencies |
| Python | `deptry` | Missing / unused dependencies |
| Python | `tach` | Module boundaries + circular imports (`tach.toml`, `deep` profile) |
| JS / TS | `eslint` | Linter (ESLint v9 flat config + legacy) |
| JS / TS | `tsc` | TypeScript type checker |
| JS / TS | `knip` | Unused files, exports, dependencies |
| JS / TS | `npm-audit` | CVE scan in dependencies |
| JS / TS | `depcheck` | Missing / unused dependencies |
| JS / TS | `dependency-cruiser` | Module boundaries + circular deps (`.dependency-cruiser.*`, `deep` profile) |
| TypeScript/JS | `ts-slop` | Polycheck-authored TS **and JS** slop rules (`ast-grep`) |
| Universal | `gitleaks` | Secrets in the working tree |
| Universal | `scb-check` | Built-in AI-slop metrics (duplication, slop patterns, erosion) |
| Universal | `semgrep` | Pattern-based multi-language security |
| Universal | `sonarless` | **SonarQube: bugs, vulns, code smells (30+ languages, requires Docker)** |
| GitHub Actions | `actionlint` | Workflow file linter |
| GitHub Actions | `zizmor` | CI/CD security semantics (template injection, permissions) |
| Shell | `shellcheck` | Shell script linter |
| Markdown | `markdownlint-cli2` | Markdown linter — docs rot: heading structure, duplicates, bare URLs, whitespace |
| Markdown | `lychee` | Broken-link verifier for markdown/html (`deep` profile; offline degrades to local-link checks) |
| Tests | `test-slop` | Flags assertion-less Python tests — a test that cannot fail proves nothing |
| Vue | `vue-tsc` | TypeScript type checking including .vue SFCs — tsc defers where the project type-checks with it |
| Tests | `coverage` | Runs `pytest` suite, reports untested modules (`deep` profile) |
| Docker | `hadolint` | Dockerfile linter |
| Rust | `clippy` | The definitive Rust linter — compiler diagnostics via `cargo clippy` (rides the repo's own toolchain) |
| Rust | `cargo-audit` | RustSec CVE scan in `Cargo.lock` |
| Go | `golangci-lint` | Go lint aggregator — errcheck, govet, staticcheck, unused |
| Go | `govulncheck` | Go vulnerability analysis — called vs. imported CVEs in stdlib and modules |
| Java | `java-slop` | Polycheck-authored Java slop rules (`ast-grep`) — debug println, else-after-return, boolean-return ladders |
| Java | `pmd` | PMD 7 `errorprone` rules — swallowed errors, broken assignments (manual install: `brew install pmd` or a release zip; no checksum file, so no auto-install) |
| Java/TS/JS/Py/Go/Rust | `tiger-style` | TigerBeetle's coding standard as an ast-grep pack — compound conditions, compound assertions, Rust `.unwrap()`, Java empty catch / `printStackTrace` |
| Docs | `docs-drift` | Documentation claims verified against the repo — stale badges, missing tools, moved files |
| Web (runtime lane) | `lighthouse` | Core Web Vitals + accessibility/best-practices/seo of the **built app** (`deep` profile, needs Chrome + npx; audits the served URL or serves the repo root itself) |
| Web (runtime lane) | `axe-core` | Accessibility audit of the **built app** via `@axe-core/cli` (`deep` profile, needs Chrome + a chromedriver; impact → severity: critical→HIGH, serious→MEDIUM) |
| Hygiene | `cspell` | Spell checking for code and docs — catches hallucinated identifiers, with fix suggestions |

### The runtime lane

Static analyzers see the code; the two runtime adapters see what the
browser does with the built app. Both run in `--profile deep` on web-app
repos (an `index.html` at the root, or a `package.json` with a
serve/build/start/dev script), report into scan history like every other
tool row, and publish their numbers as scan metrics. The dashboard shows
a **Runtime** section with a card per runtime tool — last result summary
plus a Run button in `--serve` mode (a deep scan restricted to that
tool) — and non-web repos render nothing.

Point the adapters at an already-running app, or let them serve the repo
root (or a build output directory) themselves:

```yaml
runtime:
  url: http://localhost:3000   # audit an already-running app, or:
  serve_dir: dist              # serve this directory instead of the repo root
  port: 4173                   # static server port (default: a free loopback port)
  page: index.html             # the page to audit
```

The JSON parsers are pinned against real tool output (Lighthouse 12,
@axe-core/cli 4.14.1) in the test suite; `polycheck verify-tools
--include-heavy` exercises both against a seeded fixture page with an
unlabeled button and an img without alt.

### The LLM review lane

Static analyzers check rules; the review lane asks a model for **judgment**:
file/folder structure, docs freshness, consolidation opportunities,
architecture and API shape, UX feedback (loading states, responsiveness),
workflow simplification — the things no linter can express.

```yaml
review:
  base_url: https://openrouter.ai/api/v1   # any OpenAI-compatible endpoint
  model: deepseek/deepseek-chat            # or pick from the card's dropdown
  max_chars: 80000                         # source-file budget
  max_files: 25                            # largest-first selection
  extra_notes: "Focus on the CLI onboarding flow."
```

The API key NEVER lives in the config file — set `POLYCHECK_REVIEW_API_KEY`
for the CLI, or type it into the dashboard card (browser memory only, passed
to the review child as an environment variable, never written to disk or
logs). The dashboard card fetches the endpoint's own `/models` list for the
model dropdown, so any OpenAI-shaped endpoint (OpenRouter, DeepSeek direct,
Gemini's compat API, Ollama) works with the same integration.

What gets sent is a **curated bundle**, not the whole repo: the pruned file
tree, the docs, declared entry points, the largest source files under budget,
a **file-metadata map** (size, lines, modification age per file), a **docs
staleness signal** (days each doc is older than the newest source file —
hard evidence for the outdated-docs dimension), a **per-file signature map**
(functions/classes per file, extracted with the bundled ast-grep), and the
latest scan's own summary. A high-precision credential guard refuses the
review when the bundle matches a known secret pattern.

**Quality pipeline** — every review output is mechanically gated:

1. **Evidence requirement**: the prompt demands a `evidence` field per
   suggestion (the exact file path it judges, plus the function or flow).
2. **Citation check (deterministic)**: every citation is verified against
   the repository's real file list — suggestions citing nonexistent files
   are flagged before a human sees them.
3. **Validation pass (LLM judge)**: a second, short LLM call checks each
   suggestion against the cited file's actual content — confirmed /
   rejected / uncertain. Rejected suggestions are dropped; a failed
   validation call degrades honestly (all suggestions kept, marked
   unverified) instead of losing the review.
4. **Scripted score**: `100 × (0.5×verified + 0.3×evidence + 0.2×category
   coverage)` — deterministic, no model involved, shown per review card.
   The review view splits each run into **verified** and **unverified**
   findings.

**Division of labor** is explicit in the prompt: static analyzers own
lint/style/naming, type errors, simple bug patterns, line coverage, the
detectable TigerStyle subset, CVEs, secrets, dead code, complexity metrics —
the LLM reports ONLY what no rule can express: simpler ways to reach the
same goal, intuitive structure, docs drift, workflow/pipeline
simplification, UX flows, product direction, architectural performance
judgments, behavioral test gaps.

Two review modes ship: **deep dive** (default — the model explores the repo
itself via a `read_file` tool, live progress in the view) and **bundle
mode** (single-shot, curated bundle). Experimentally verified (see
DEVELOPMENT.md): the **specialized parallel lanes** pattern (three focused
prompts — architecture / ux+workflows / tests+product — merged) produced
the densest, most actionable output; the **consensus panel** (two models,
title-intersect) yields breadth, not precision.

Review runs land in `<report-dir>/review/` + `review-index.json`; the
dedicated **LLM Review view** (`review.html`) shows local-first config,
live progress, and the prioritized, verified/unverified-split history.
They are deliberately NOT findings — non-deterministic output must never
enter the baseline, the diff, or the score.

```bash
polycheck review . --base-url https://openrouter.ai/api/v1 --model <id> --dry-run
POLYCHECK_REVIEW_API_KEY=sk-... polycheck review .
```

The JSON report's `summary.severity_by_tool` carries the per-tool
C/H/M/L/I breakdown computed from the report's own post-dedupe
findings; every `tools[]` entry carries `finding_count` (what the tool
rawly reported) beside `final_count` (the post-dedupe truth) — both
are the report's numbers, at their respective stages.

Run `polycheck explain <tool>` for install hints.

---

## Architecture & `sonarless` (Docker)

Every analyzer is wrapped by a `Tool` adapter in `src/polycheck/tools/` that runs the subprocess, parses output, and emits deduplicated `Finding` objects keyed by `(tool, rule, file, line, column)`.

```text
repo ─▶ detect (languages, manifests, subpackages)
     ─▶ adapters (one Tool each: run subprocess → parse → Findings)
     ─▶ normalize + cross-tool dedupe
     ─▶ reports: polycheck-reports/{report.md, report.json, report.sarif}
                 history/<ts>.json + scan-index.json + dashboard.html
     ─▶ consumers: dashboard / GUI server, MCP polycheck.run, triage loop
                   (baseline → --diff, suppress: → re-scan clean)
```

`ToolRegistry.discover()` auto-registers every module in `tools/`; the runner consults each adapter's `languages`, manifest/config applicability, and the active profile to build the candidate list. Heavy tools (Docker/network) only run in `--profile deep` and the seeded verifier skips them by default; the doctor plan (`polycheck doctor --json`) reports per-profile readiness.

### `sonarless` Setup

`sonarless` runs a local SonarQube container in Docker and queries its API for 30+ language analysis:
- Requires **Docker** installed and running.
- Install manually (polycheck never pipes remote scripts itself):
  ```bash
  curl -sSL https://raw.githubusercontent.com/gitricko/sonarless/main/install.sh | bash
  export PATH="$HOME/.sonarless:$PATH"
  ```
- Web UI: `http://localhost:9234` (`admin` / `Son@rless123`) · Cleanup: `sonarless docker-clean`.
- **OpenCode snap note:** If using OpenCode in a sandboxed environment, install Docker via `sudo apt install docker.io` instead of snap so Docker is accessible.

---

## MCP Server Reference

`polycheck` exposes a deliberately slim MCP surface (three tools + five resources) following [Code Mode](https://blog.cloudflare.com/code-mode/) guidance:

| Tool | Description |
|------|-------------|
| `polycheck.run` | Guided workflow: dependency check, optional install approval, scan, reports, coverage metadata, optional `diff: true`, and next action. Emits MCP progress notifications. |
| `polycheck.audit_run` | Low-level scan primitive: report paths, dependency context, and one-line summary. |
| `polycheck.doctor` | Read-only readiness check: installed analyzers, system prerequisites (Docker for sonarless), and a per-profile install plan. |

| Resource | Description |
|----------|-------------|
| `polycheck://session/latest` | Latest `polycheck.run` workflow summary |
| `polycheck://triage/prompt` | Interactive LLM triage prompt |
| `polycheck://setup` | Setup & operations guide for LLM agents |
| `polycheck://findings/markdown` | Last run's markdown report |
| `polycheck://findings/json` | Last run's JSON report |

### Manual MCP Setup

**Claude Code** (`.mcp.json`, `~/.claude/settings.json`, or `~/.claude.json`) / **Generic MCP JSON**:

```json
{
  "mcpServers": {
    "polycheck": {
      "command": "polycheck",
      "args": ["mcp"]
    }
  }
}
```

**Kilo Code** (`kilo.jsonc` / `~/.config/kilo/kilo.jsonc`) & **OpenCode** (`opencode.jsonc` / `~/.config/opencode/opencode.jsonc`):

```json
{
  "mcp": {
    "polycheck": {
      "type": "local",
      "command": ["polycheck", "mcp"],
      "enabled": true
    }
  }
}
```

---

## Use `polycheck` from an LLM Skill

For hosts without `polycheck init` support, install [polycheck-skill.md](polycheck-skill.md) directly:

```bash
mkdir -p ~/.kilo/skills/polycheck
curl -fsSL https://raw.githubusercontent.com/Phhofm/polycheck/main/polycheck-skill.md \
  -o ~/.kilo/skills/polycheck/SKILL.md
```

---

## Verifying Analyzers & Adding Tools

```bash
polycheck verify-tools                        # test installed analyzers against seeded defects
polycheck verify-tools --install --yes        # auto-install supported tools first
polycheck verify-tools --include-heavy        # include sonarless, semgrep, pip-audit, npm-audit
pytest -m heavy                               # heavy suite verification
```

System binaries (`gitleaks`, `actionlint`, `hadolint`, `shellcheck`) are never downloaded automatically; `polycheck doctor` shows package-manager hints.

**Adding a tool:** Drop a `Tool` subclass in `src/polycheck/tools/<name>.py` — `ToolRegistry.discover()` auto-registers it. To add a new language, add its marker to `LANGUAGES` in `src/polycheck/detect.py`.

---

## Origin & Philosophy

`polycheck` started when a coworker spent massive tokens asking an LLM to *"go bug hunting"* across two projects — the LLM was re-reading code that linters and type-checkers already analyze faster and deterministically.

- **Static analyzers are cheap; reading code is expensive.**
- **One schema, many backends.** Every analyzer maps to `Finding`.
- **LLMs are a second pass, not a substitute.**
- **No magic.** Thin subprocess wrapper; reports (`polycheck-reports/`) are plain text and diffable.

Built with [MCP](https://modelcontextprotocol.io), [typer](https://typer.tiangolo.com/), [rich](https://rich.readthedocs.io/), [pydantic](https://docs.pydantic.dev/), and tree-sitter, standing on the 37 analyzers listed above.

**License:** MIT

## Dashboard & Scan History

Every `polycheck run` appends a snapshot to `<report-dir>/history/<ts>.json` (full
post-dedupe findings with fingerprints) and updates `<report-dir>/scan-index.json`;
the index entry carries the fingerprint-based delta against the previous scan
(`new` / `fixed`), so the history is self-contained.

`polycheck dashboard <report-dir>` generates a static `dashboard.html` — the
Signal design, no server, no framework:

- project state machine in the header (never scanned → findings open → triaged →
  fixed → rescan clean → escalation window), with the computed next action —
  including the **escalation window** when the deterministic layer runs clean
- KPI band, per-tool status table, scan history with per-scan deltas
- severity-filterable findings table (CRITICAL/HIGH embedded in full; the full
  list lives in `polycheck-report.json`)
- the data is embedded as `window.__PC_DATA__`: scripts and LLMs read the
  dashboard file directly, humans look at it

On a **projects root** (a directory whose subdirectories carry their own scan
history) it writes an `index.html` with one card per project. Pre-0.3.37 report
directories are ingested automatically: pointing the command at a directory with
a `polycheck-report.json` backfills the first snapshot.

### The GUI server (`--serve`)

`polycheck dashboard <root> --serve` turns the dashboard into an
interactive GUI on `http://127.0.0.1:<port>` (default 8137): the projects
index gains a **New scan** form (repo path, profile, optional project
name), scans run as one-at-a-time subprocesses with per-job log files,
and the index polls the job until the fresh dashboard lands. Bind is
localhost-only and there is no authentication — treat the port like your
own shell and never expose it. The scan child survives a server crash
and completes through the normal run auto-flow.

### Codebase Rating (formula)

The dashboard's score is a documented formula, not a black box:

- **weighted findings** = CRITICAL×10 + HIGH×3 + MEDIUM×0.5 + LOW×0.1 +
  INFO×0.05 — every severity carries density weight in v1.2: a million
  unbaselined LOW findings crush the score instead of hiding behind the
  99-cap, and the documented workflow answers the noise objection (noise
  gets baselined; the score measures the untriaged state honestly)
- **density** = weighted / (source lines / 1000) — source lines are counted
  per scan (hidden and vendor directories excluded, capped at 4000 files)
- **score** = max(0, 100 − round(density × 2)) — the 2× scale is the v1
  calibration constant: ~1 weighted finding per kLOC lands at ~98, ~10/kLOC
  at ~80, ~20/kLOC at ~60
- **severity caps**: an open CRITICAL caps the score at 49 (D), an open
  HIGH at 89 (B) — density dilution must not promote work-now findings:
  A requires zero open CRITICAL and zero open HIGH
- **99-cap**: ANY open finding — even LOW — caps the score at 99. A
  perfect 100 requires zero open findings of every severity: LOW findings
  are real quality signal (the tiger-style rules ride in the LOW tail),
  and without the cap a single LOW in a large repo would dilute into a
  rounded-up 100 (LOW×0.1 over 1000 kLOC would still round to 100)
- **triviality cap**: below 100 source lines the score caps at 89 (B) —
  an empty or near-empty codebase has nothing measured yet and must not
  earn a perfect rating
- **grades**: ≥90 A · ≥75 B · ≥50 C · <50 D

The score measures the *untriaged* state: baselined findings are accepted
decisions, not open work — they don't move the score (the dashboard always
grades against the current baseline; historical pages keep the score
recorded at scan time). Config-noise tools (cspell / markdownlint on an
unconfigured repo) dominate until you baseline them — the score is designed
to move as you triage, and the history table shows it per scan.
