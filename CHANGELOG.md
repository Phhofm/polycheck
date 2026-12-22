# Changelog

## 0.3.48 - 2026-12-21 (release candidate — NOT published, user tests first)

Added — dashboard UX round 3 (RC test, continued):

  * **Lane separation completed**: the findings dashboard shows only
    findings — the Runtime section and the LLM Review teaser moved to
    their own lanes (runtime.html, review.html). Every lane carries
    the System card (VRAM/RAM/disk + model load/unload); its JS was
    MISSING from the dashboard template entirely (lost in the history
    split — the card could never work; root cause of the stuck
    "checking model…" state). The Runtime tab is a first-class lane
    now: Run buttons for Lighthouse/axe-core on the runtime page,
    results from runtime-only runs AND from full scans that included
    runtime tools.
  * Internal: the xalgorix name is dropped from the public log and the
    development notes (Philip's call after a mixed external
    experience); the underlying GUI/progress decisions stay documented.

Added — dashboard UX round 2 (from the user's live RC test):

  * **Scan progress is alive**: the running tool shows a spinner +
    "running" with animated dots (`. → .. → ...`), done rows stay
    check-marked, pending rows stay dim — no more "is it frozen?"
    A "Refresh now" button re-polls on demand.
  * **Project cards get a delete button** (red ×, confirm dialog):
    removes the project's scan artifacts (index, snapshots, generated
    pages, report files). Baselines and the review history are kept —
    card cleanup, never a data purge.
  * **The Runtime lane is real** (`runtime.html`, the top-right tab
    now navigates): runtime-only runs (Lighthouse, axe-core) record
    into `runtime-index.json` + `runtime-history/` and can NEVER
    displace the findings dashboard's latest static state — running
    Lighthouse no longer makes the previous report "disappear". The
    dashboard's Runtime section merges the runtime lane's last state
    so Run buttons and summaries survive a static-only snapshot.
  * **Historical lane links fixed**: the LLM Review / Runtime links on
    a historical snapshot page point at the project's live lane pages
    instead of a 404 inside `history/<ts>/`.
  * **Styled 404 page** in the dashboard design (dark, wordmark, hint)
    instead of a white default error page.

Added — self-test round + LLM-context export:

  * **Export from the dashboard** (user request): every review-history
    card carries "Copy as LLM context" + "Download .md" — the review
    doc (model, validation verdicts, score, suggestions with evidence)
    serializes to LLM-ready markdown client-side from an embedded JSON
    payload, no server code, static pages stay static. The findings
    dashboard gains "Copy findings as markdown" (renders the embedded
    findings table to markdown).
  * **polycheck on itself, full pass**: deep static scan (18/18 tools)
    + live qwen4 deep-dive (12 suggestions, validation 5/7/0, score 100) — see DEVELOPMENT.md for the
    contention-stress data point.

Fixed — two release blockers the self-test caught:

  * `resources/review_prompt.md` was missing from package-data: the
    review lane raised FileNotFoundError in EVERY pip-installed copy
    (the source tree masked it). Regression guard test added.
  * Doubled f-string braces in the review page template shipped as
    invalid JavaScript and killed the entire review.html script block
    (run form, live dive progress, system card) in the browser.
    Template guard test added.
  * Unused parameters (review_score/validation, load_reviews/limit),
    self-import in dashserver (PYTHONPATH pinning now resolves the
    package via `__file__`), nested ternary in history, float-equality
    assertions in the review-score test, empty-stub comments in the
    fake HTTP handlers (sonarless S1186).
  * Docs drift the dive caught: DOCS.md claimed the runtime adapters
    were "on the roadmap" while the same document ships them; README
    architecture box had a stray duplicated Java line; the LLM review
    lane section is now linked from the Contents list.

## 0.3.47 - 2026-12-18

Added — the runtime lane:

  * **Lighthouse adapter**: Core Web Vitals + accessibility/best-
    practices/seo of the BUILT app (`deep` profile only, needs Chrome +
    npx). Audits a configured `runtime.url` or serves the repo root
    (or `runtime.serve_dir`) on a free loopback port itself. Parser
    pinned against real Lighthouse 12 output (461 KB captured run;
    trimmed verbatim fixture in the test suite). Failed audits become
    findings (score 0 → MEDIUM, partial → LOW); category scores and
    the five Core Web Vitals publish as scan metrics.
  * **axe-core adapter**: accessibility audit via `@axe-core/cli`
    (deep profile, Chrome + chromedriver; impact → severity: critical
    → HIGH, serious → MEDIUM, moderate/minor → LOW). Empty
    `--chromedriver-path` falls through to selenium-manager (verified:
    the npx-cached driver shim alone can be broken).
  * **`web` language detection**: index.html at the repo root or a
    package.json serve/build/start/dev script — one shared
    `tools/runtime.is_web_app` helper drives both detection and
    adapter applicability. Non-web repos render no runtime UI.
  * **`.polycheck.yml` `runtime:` section**: `url`, `serve_dir`,
    `port`, `page` — audit an already-running app or let polycheck
    serve a build output directory.
  * **Dashboard Runtime section**: a card per runtime tool with the
    last result summary (category scores / violation count) and a
    Run button in `--serve` mode → `POST /api/run-runtime` (deep scan
    restricted to that tool; tool allowlisted, repo path taken from
    the project's own scan history, never the request).
  * **37 bundled analyzers**; tool-row schema now carries optional
    `metrics` (scan metrics per tool row, consumed by the Runtime
    cards).

Validation: 505 unit tests pass, ruff + mypy clean, verify-tools ok —
lighthouse and axe-core verified ok via `--include-heavy` against the
seeded fixture page (unlabeled button + img without alt).

## 0.3.46 - 2026-12-18

Added — detection expansion + score v1.2 + docs overhaul:

  * **TigerStyle rule pack** (`tiger-style`): TigerBeetle's coding
    standard as an ast-grep rule pack — compound conditions (3+
    operands), compound assertions (Python), Rust `.unwrap()` unhandled
    errors, Java empty catch / `printStackTrace`. Languages: python,
    ts, js, go, rust, java.
  * **JavaScript slop coverage**: `ts-slop` now scans `.js`/`.mjs`/
    `.cjs`/`.jsx` with `language: js` variants of the language-agnostic
    rules (verified gap: identical slop in .ts was flagged, in .js was not).
  * **TS/JS slop batch A**: 9 pattern classes × ts+js = 18 rules ported
    from SlopCodeBench (bool-comparison, pointless-bool-cast,
    redundant-bool-ternary, ternary-same-value, if-pass-else-action,
    catch-sentinel-return, bare-reraise, unnecessary-lambda).
  * **Skeleton-test rules** (`test-slop`): `assert True` tests and bare
    `pytest.raises(Exception)` without `match=`.
  * **PMD adapter (Java)**: PMD 7 `errorprone` category; manual install
    only (no per-asset checksum → verified-or-refused contract).
  * **Score v1.2**: LOW carries density weight (LOW×0.1, INFO×0.05) —
    a million unbaselined LOW findings no longer score 99 behind the
    cap; the 99-cap, severity caps, and triviality cap stay. A single
    LOW in a large repo still cannot reach 100.
  * **Baseline-aware score**: baselined findings are accepted
    decisions, not open work — they no longer move the score (per-scan
    scores exclude the baseline present at scan time; the current
    dashboard grades against the current baseline; historical pages
    keep their recorded score).
  * **Severity + triviality caps on the rating** (unreleased since the
    0.3.45 tree): an open CRITICAL caps at 49 (D), an open HIGH at 89
    (B), any open finding at 99, and repos below 100 source lines cap
    at B — density dilution must not promote open work, and a
    near-empty codebase must not earn a perfect rating.
  * **GUI progress panel**: current tool + elapsed time in the live view.
  * **Dashboard URL aliases** and runtime-lane notes in README/DOCS.
  * **README + DOCS overhaul**: architecture diagram, feature table,
    0.3.46 quickstart, full 34-tool matrix (tiger-style + pmd rows),
    dashboard CLI verbs documented.

Validation: 469 unit tests pass, ruff + mypy clean, verify-tools all
seed expectations ok.

## 0.3.45 - 2026-12-16

Fixed — the projects back link 404'd: the dashboard lives in a project
subdirectory, so the relative link pointed at `<project>/index.html`
instead of the root's index. Back link now targets `../index.html`
(verified: the resolved URL serves the projects index).

## 0.3.44 - 2026-12-16

Added — **the workflow state machine + the codebase rating** (Philip's GUI
feedback round 3):

  * **The stepper is computed, not static**: the dashboard derives the
    project's workflow state from data — never scanned → findings open →
    triaged / baselined (every current finding fingerprint is in the
    baseline) → fixed (rescan with 0 new, >0 fixed) → rescan clean
    (zero findings) → escalation window (deterministic layer clean:
    the next rung is LLM review, then local DAST).
  * **Codebase rating**, Lighthouse-style but with a documented
    formula: weighted findings (CRIT×10 + HIGH×3 + MED×0.5; LOW/INFO =
    noise floor — baseline them) per 1000 source lines, score =
    100 − 2×density, grades A/B/C/D. The ring shows the score, the
    components sit next to it, the formula lives in DOCS.md. Line
    counts are captured per scan (hidden/vendor dirs excluded, capped).
  * The scan history table carries the score per scan — the
    improvement trend is now visible („hat sich verbessert").

Validation:

  * 437 unit tests pass (8 new: state transitions incl. baseline
    coverage and clean-escalation, source-line counting with guards,
    score density math incl. the unknown-LOC case)
  * ruff + mypy clean

## 0.3.43 - 2026-12-16

Added — **navigation + depth in the project dashboard** (Philip's GUI feedback
round 2):

  * **Back link** (`← projects`) in the dashboard header — semantic check:
    it appears only when the parent directory holds a real polycheck
    projects index, so stray index.html files never produce a dead link.
  * **Rescan now shows the live progress card** — percentage bar,
    per-tool PENDING → ✓ with finding counts and durations — plus a
    **Stop scan** button (`POST /api/stop`, terminate; the previous
    dashboard stays, an honest stop writes nothing).
  * **Findings rows expand on click**: full message, the finding's
    reference link (doc_url — snapshots store it now) and its
    fingerprint for baseline cross-referencing.
  * Test-isolation fix: the back-link test's parent-index fixture
    polluted the shared pytest run directory for the following test.

Validation:

  * 433 unit tests pass (4 new: back-link semantic check with/without
    parent index, doc_url in snapshots, job stop lifecycle, stop HTTP
    endpoint)
  * ruff + mypy clean

## 0.3.42 - 2026-12-16

Changed — **dashboard UX pass from Philip's first real use**:

  * Tool status labels speak human: `CLEAN` (ran, found nothing) instead
    of NO-FINDINGS, `N/A` instead of NOT-APPLICABLE, `NOT INSTALLED`,
    `SKIPPED`, `ERROR`, `TIMEOUT`. The raw statuses stay in the JSON.
  * Non-ok tool rows carry their **reason** inline — the sonarless
    "Docker is not running or not installed…" warning now surfaces in
    the GUI, not only in the markdown report.
  * The findings section has **Copy triage prompt** — one click puts a
    ready LLM prompt on the clipboard (report paths included: read,
    check legitimacy, fix one bug at a time, summarize, rerun the
    scan), plus **Copy report path**. Clipboard works on 127.0.0.1
    (secure context); without it the prompt shows as selectable text.
  * Project dashboards have a **Rescan** button (serve mode: posts the
    scan with the same repo + profile and reloads when it lands; static
    mode: hidden — old snapshots without a repo path get no dead
    button). Snapshots now store the absolute repo path.
  * The hero shows the **scan counter** (`Scan #2 · Last scan …`) — the
    history table was always there, now the count is visible up top.

Validation:

  * 429 unit tests pass (4 new: label mapping + reason surfacing,
    triage prompt with absolute path, rescan presence/absence, scan
    counter)
  * ruff + mypy clean

## 0.3.41 - 2026-12-16

Fixed — GUI field-test findings from the first real end-to-end use:

  * The folder-picker modal rendered without its panel container (the
    `.nsmpanel` CSS existed, the wrapper div did not) — the directory
    list floated unstyled over the page. Panel added, plus a
    type-to-filter input for large directory listings.
  * The GUI server now launches scans via `python -m polycheck` with
    PYTHONPATH pinned to the server's own code — never a stale
    installed binary (a live scan ran 0.3.36 features under the 0.3.40
    GUI, silently). New `polycheck.__main__` entry point.
  * The job child runs with PYTHONUNBUFFERED=1 and the index page's
    polling loop survives failed fetches — the live progress card went
    blind and dead on transient errors before.
  * The projects index ingests pre-0.3.37 report directories
    automatically and regenerates each project dashboard on view.
  * Favicon placeholder (the 404 console noise).

Validation:

  * 425 unit tests pass; ruff + mypy clean
  * verified live with Playwright: browse → navigate → filter →
    select → scan → per-tool PENDING→✓ progress card

## 0.3.40 - 2026-12-16

Added — **live scan progress** (per-tool progress animation):

  * The runner emits progress events: the plan up front, then one event
    per finished tool — in sequential AND parallel mode (as_completed
    drives the callback). A broken progress sink can never kill the
    scan (errors swallowed, progress disabled).
  * The CLI prints one plain line per tool during the scan
    (`✓ ruff — 12 findings (0.2s)` / `✗ mypy — error` /
    `– tach — not applicable`, plus the `planned:` line) — plain print,
    no rich wrapping, so the job log stays machine-parseable. The job
    child runs with `PYTHONUNBUFFERED=1` — block-buffered stdout used
    to deliver the lines only at exit.
  * The GUI's New-scan form now shows the live progress card while a
    scan runs: planned tools as PENDING chips flipping to ✓ with
    finding counts and durations (fetched from
    `GET /api/jobs/<id>/progress`, parsed from the job log).
  * The live view also shows tools that ran outside the plan
    (not-applicable rows, discovered adapters).

Validation:

  * 425 unit tests pass (5 new: runner progress events, log parsing,
    live progress endpoint through the real HTTP server, GUI rendering
    markers)
  * ruff + mypy clean

## 0.3.39 - 2026-12-16

Added — **folder browser in the GUI** ("select a folder on my PC"):

  * The New-scan form gains a **Browse…** button opening a folder-picker
    modal: navigate directories, up-navigation, "Scan this folder".
    Starts in the developer's repo home (`~/Documents/GitHub` when it
    exists). The server lives on the same machine as the browser — that
    is how "select a folder" works locally: browsers never hand out
    absolute paths, the local server lists them itself.
  * `GET /api/browse` — directories only, no hidden entries, parent for
    up-navigation. Trusted like the user's own shell (localhost, no
    auth): the browser can reach anything the user could `cd` into.
  * The repo path stays pasteable — Browse is the friendly path, not
    the only one.

Validation:

  * 423 unit tests pass (3 new: browse listing with hidden/file
    filtering, parent navigation, missing-path errors)
  * ruff + mypy clean

## 0.3.38 - 2026-12-16

Added — **the interactive GUI server** (`polycheck dashboard <root> --serve`):

  * A localhost-only GUI (127.0.0.1, stdlib `http.server` — no new
    dependencies): the projects index gains a **New scan** form — point
    it at any local directory or a freshly cloned GitHub repo, pick the
    profile (deep / default / pr), hit Start scan.
  * The scan runs as an argv-list subprocess (no shell) with a log file
    per job; the index page polls the job and reloads into the fresh
    dashboard when it lands. One scan at a time (resource guard).
  * Security model: bound to 127.0.0.1 only; targets must be existing
    directories (resolved, traversal-checked); scanning the projects
    root itself is rejected (recursion); project names are validated;
    no auto-installs in this path; no authentication — treat the port
    like your own shell, do not expose it.
  * The repo may live inside the projects root (the normal
    clone-it-here case); the root itself is the only forbidden target.
  * HTTP API: `POST /api/new-scan`, `GET /api/jobs` (+ log tails) —
    the same data the static dashboard embeds.
  * Server restarts keep the scan's child process alive; it finishes
    and writes its own dashboard via the 0.3.37 auto-flow.

Validation:

  * 420 unit tests pass (14 new: request validation incl. traversal
    and recursion guards, job lifecycle, one-at-a-time guard, HTTP
    end-to-end on an ephemeral port with a 400-on-bad-request check)
  * ruff + mypy clean

## 0.3.37 - 2026-12-16

Added — **scan history + the static dashboard**:

  * Every `polycheck run` appends a snapshot to
    `<report-dir>/history/<ts>.json` (full post-dedupe findings with
    fingerprints) and updates `scan-index.json`. Deltas are
    fingerprint-based: the index carries new/fixed vs. the previous
    scan, so the history is self-contained.
  * `polycheck dashboard <dir>` generates a static `dashboard.html`
    (no server, no framework): KPI band, per-tool status table,
    start-here section, scan history with deltas, severity-filterable
    findings table. The header carries the project state machine —
    including the escalation window when the deterministic layer runs
    clean.
  * Projects root: `polycheck dashboard <root>` writes an `index.html`
    with one card per project that has scan history.
  * Pre-0.3.37 report directories are ingested on the fly (the
    dashboard command reads `polycheck-report.json` and backfills the
    first snapshot — fingerprints recomputed).
  * The embedded `window.__PC_DATA__` blob makes the dashboard file
    itself machine-readable: scripts and LLMs read the data directly,
    the visual page is for humans.
  * Auto-generated after every run; a dashboard failure never breaks
    the scan (dim console note).

Validation:

  * 406 unit tests pass (11 new: history snapshots, fingerprint
    deltas, dashboard generation, CLI command, report ingestion)
  * ruff + mypy clean on the new modules

## 0.3.36 - 2026-12-16

Added — **Rust and Go support** (user request: coworker may bring
Rust/Go repos; the goal is third-party usability):

  * **clippy**: `cargo clippy --message-format json --all-targets`,
    workspace-aware, rides the repo's own rustup toolchain. Compiler
    errors → HIGH, lint warnings → MEDIUM; code-bearing diagnostics
    only (rendered help/note lines and compile-abort summaries are
    noise). Exit-code contract: 101 with error findings is normal.
  * **cargo-audit**: RustSec CVEs from Cargo.lock, CRITICAL per the
    pip-audit CVE convention, fix hint from the advisory's patched
    range. Supports both CLI layouts (0.23+ `audit --json`, older
    `--json` direct), with JSON-on-stdout as the contract.
  * **govulncheck**: Go vulnerability analysis. The `-json` output is a
    stream of multi-line JSON objects (config/osv/finding), parsed
    incrementally. Findings deduplicate per OSV at the deepest trace:
    called-at-symbol-level (source position) → CRITICAL, present at
    module/package level → HIGH. Stdlib findings are real signal — the
    fix is a toolchain upgrade.
  * **golangci-lint**: v2 `run --output.json.path stdout`; the JSON
    document is followed by a plain-text summary line that is display
    output. Default linters run configless (errcheck, govet,
    staticcheck, ineffassign, unused, gosimple). Empty issue severity →
    MEDIUM, `error` → HIGH. Exit 1 with findings is normal.
  * New installer kinds `cargo:` and `go:` in the base tool install
    dispatch, with package-manager availability checks.

Fixed:

  * **sonarless no longer skips silently when Docker is down**: the
    not-applicable row now carries the reason ("Docker is not running
    or not installed…") plus the manual install hint — the
    `not_applicable_reason` hook built for exactly this in 0.3.7 was
    never used by its own flagship adapter. The module docstring's
    "skips silently" claim is corrected too.
  * **test-slop lost its copy-paste identity**: the class was
    `TsSlopTool` with a verbatim ts-slop docstring (TypeScript rules)
    while the tool actually scans Python test files with the
    assertion-less-test rule. Renamed to `TestSlopTool`, docstring
    rewritten from the real rule file, first tests added.
  * DOCS.md said 22 analyzers where the registry has 32 — Tool Matrix
    synced, the misplaced hadolint row moved back into the table, the
    missing cspell/docs-drift rows added.

Validation:

  * 395 unit tests pass (19 new: adapters, parsers, fixtures,
    consistency guards); ruff + mypy clean on the new code.
  * All four new adapters verified through the real `verify_tools`
    path on their seeded synthetic repos (clippy: bool_comparison;
    cargo-audit: RUSTSEC-2020-0071 via a real generated lockfile;
    golangci-lint: errcheck; govulncheck: the x/text call chain) —
    cargo-audit additionally verified live end-to-end.
  * Fixture finding: cargo-audit silently skips lockfile packages
    without checksums — the verify seed ships a real generated
    Cargo.lock, not a hand-written one (a checksum-less lock audited
    clean, live).

## 0.3.35 - 2026-12-08

### Changed

  * Adapter failure surfacing: ruff, semgrep, mypy and eslint now route
    through ``run_tool`` with their real exit-code contracts (0 = clean,
    1 = findings, anything else raises) — a crashed or misconfigured
    analyzer surfaces as a tool error instead of silently parsing as a
    clean run. Invalid JSON output raises too.
  * vulture: an empty stdout with a traceback in stderr raises instead
    of passing as clean (vulture's exit code is the finding count and
    carries no error signal).
  * depcheck: findings parse from stdout only; stderr error text can no
    longer become phantom dependency findings.
  * finding.fingerprint docstring now states the real dedup semantics
    (per-tool; cross-tool merging would need rule normalization).

Validation:
  * 363 unit tests pass (8 new crash-surfacing tests with stubbed
    analyzers; the false-clean path is covered for five adapters)
  * Self-lints clean (ruff + mypy)
## 0.3.34 (2026-12-02)

Fixed — **the SonarQube server degraded under repeated scans** (ES
request failures on the embedded Elasticsearch after a day of large
scans — the server accumulated every scanned project's indexes):

  * **The server is disposable infrastructure**: sonarless now deletes
    the scan's project via the admin API after the issues are fetched —
    the embedded ES never accumulates indexes, so repeated scans can't
    exhaust it. The findings are already local before the cleanup.
  * Cleanup failure is non-fatal: the fetched findings survive,
    surfaced as a warning.
  * The one-time server reset (restart + stale-project cleanup) stays
    with the operator — the adapter prevents the accumulation going
    forward, for every user.

## 0.3.33 (2026-12-02)

Fixed — **semgrep's `--config=auto` had a 9+ minute cold registry
fetch** (found by a 20-minute-hanging self-scan; live-measured):
pinned to the registry's `p/default` ruleset — 4 s cold AND warm, and
the seeded defect stays detected under it. Deterministic latency beats
adaptive fetches.

## 0.3.32 (2026-12-02)

Added — **`docs-drift` adapter: README/DOCS claims verified against
the repository** (mechanizes the doc-drift fixes Philip did by hand
three times in one session):

  * Every backtick-quoted repo path in README.md / DOCS.md must exist
    (missing referenced file → MEDIUM) — paths are only considered
    when they contain a slash, end in a known file extension, and are
    not under a generated/vendored directory.
  * A version badge (`version-X.Y.Z`) must match the version declared
    in pyproject.toml / package.json (stale badge → MEDIUM).
  * No external tool — pure Python, deterministic. The seed: a README
    referencing a deleted file + a stale badge → 2 findings.
  * Fleet: 28 bundled analyzers.

## 0.3.31 (2026-12-01)

Added — **`vue-tsc` adapter: TypeScript type checking including .vue
SFCs** (the biggest blind spot of Philip's own stack — the whole Ionic
client's SFCs were invisible to the fleet):

  * vue-tsc is the project's own type-checker (Ionic's build script
    runs `vue-tsc && vite build`); the adapter runs it per subpackage
    (tsconfig + a vue-tsc dependency + at least one .vue file).
  * **tsc defers per subpackage** where the project type-checks with
    vue-tsc — the superset covers the same .ts errors plus the SFCs,
    so double-reporting is avoided by construction.
  * Output format verified live: identical to tsc's
    (`broken.vue(2,7): error TS2322: ...`) — the parser is shared with
    TscTool. Seeded defect: a number assigned a string inside
    `<script setup lang="ts">` — `ok findings: 1`.
  * `vue` language detection added to `detect.py` (.vue anywhere).

## 0.3.30 (2026-12-01)

Added — **per-tool severity breakdown in the reports** (triggered by
the ionic-vue-new scan-report review: the tool table said 1.205
sonarless findings while the findings array carried 1.182 — raw vs
post-dedupe, silently mixed):

  * JSON report: `summary.severity_by_tool` — C/H/M/L/I per tool,
    computed from the report's own (post-dedupe) findings.
  * JSON report: every `tools[]` entry now carries `final_count`
    beside `finding_count` — raw vs post-dedupe, explicit, never
    ambiguous again.
  * Markdown report: the tool-execution table gained C/H/M/L columns
    and counts from the post-dedupe truth.

## 0.3.29 (2026-11-30)

Added — **`test-slop` adapter: the assertion-less test verifier**
(Philip's test-pattern question: "we are not flagging the test
patterns themselves?"). scb-check 0.2.0's 197 rules are not
extensible, so the rule ships as polycheck's own ast-grep rule set
(`resources/test_slop_rules.yaml`, validated live against ast-grep
0.51.3): a Python test function with no `assert` and no
`pytest.raises` is flagged MEDIUM — "a test that cannot fail proves
nothing". Tests are scanned like any other code (no adapter excludes
them — the deep self-scan flagged 29 scb-check findings inside
tests/), and now the tests-that-neutralize-checks defect class is
caught deterministically. Seeded defect: an assertion-less test next
to a proper one — `ok findings: 1`. Fleet: 25 bundled analyzers.

## 0.3.28 (2026-11-30)

Changed — **the self-findings triage iteration** (dogfooding: the
analyzers cleaned up their own codebase; scb-check MEDIUM+ 84 → 69,
sonarless 25 → 17, zizmor 1 → 0, deptry 11 → 10):

  * `run_tool` — the shared subprocess exit-code contract in base.py;
    markdownlint/lychee/knip migrated.
  * Decompositions: knip dual-schema parsers, ghrelease
    archive-extraction + checksum fetch, scb-check parser
    pending-builders, sonarless 3-step pipeline (_ensure_scanner_
    properties/_run_scanner/_await_analysis), annotate_track_status
    (_track_sets/_apply_tracks), base Tool.install
    (_no_installer_message/_run_installer), session summary helpers,
    runner coverage row builders, mcp_server _install_phase/_scan_phase,
    initializer _result builder.
  * Quick wins: anyio declared as a dependency, pypi-publish pinned to
    the v1.14.3 peeled commit (zizmor known-vulnerability + the
    aef6c9b6 tag-object-SHA mystery solved), duplicate H1s and list
    indentation fixed.
  * Baseline taken over the accepted classes (comprehension data
    shapers, essential CLI orchestration, race-handling state
    machines) — each documented in DEVELOPMENT.md.

## 0.3.27 (2026-11-30)

Fixed — **nested node_modules flooded markdownlint reports** (external
live test #10, ionic-vue-new): the `#node_modules` negation only pruned
the root copy — a monorepo's dependency docs produced 104k of the
repo's 105k findings. Negations now match at any depth
(`#**/<dir>`); the same repo drops to 168 findings on its ~20 real
docs. Discovered by the first real monorepo run; the repo-side
`ai/**`/`.kilo/**` excludes ride in its own `.markdownlint-cli2.jsonc`.

## 0.3.26 (2026-11-30)

Fixed — **sonarless reported a fully analyzed ~100k-line repo as
"no-findings"** (external live test #9, ionic-vue-new):

  * **Race between the analysis timestamp and issue indexing**: the
    project's `analysisDate` goes fresh when the scanner UPLOADS the
    report, but SonarQube's Compute Engine finishes processing later
    (observed: analysisDate fresh at +2 min, CE SUCCESS 39 s later;
    the issues query in that window returned 0). The adapter now polls
    the **CE task status** (`api/ce/activity`): our scan's task SUCCESS
    = issues indexed; FAILED/CANCELED raises with the task's
    errorMessage; a pre-scan task never passes for a fresh run; no
    task at all raises (live test #7 preserved). Verified live: the
    same repo now returns **1,199 findings** (4 CRITICAL, 345 HIGH,
    349 MEDIUM, 497 LOW) where it reported zero.
  * **Issue pagination**: `api/issues/search` caps at 500 per page —
    the unpaged query silently lost 695 of ionic-vue-new's 1195
    issues. The query follows the reported total (capped at 20 pages).
  * Poll timeout raised 120 s → 300 s (CE processing on large repos).

## 0.3.25 (2026-11-30)

Added — **monorepo / subpackage discovery** (backlog item 1; a live
root-less fixture — `client/` + `server/`, no root manifests — confirmed
the documented gap: 7 of 19 candidate tools ran, leaving the dependency
tools blind):

  * `discover_subpackages(repo, markers)` in `base.py`: walks the repo
    (pruned at the excluded/vendor/hidden trees), collects every
    directory holding a marker file, and reports the root as "." when
    IT carries a marker — single-package repos keep root-scoped
    behavior exactly.
  * The manifest-anchored adapters now run per subpackage with
    cwd=subpackage and repo-relative path prefixes: `knip`,
    `depcheck`, `deptry`, `pip-audit`, `eslint`, `tsc`, `npm-audit`.
    depcheck and npm-audit findings carry package names, not paths —
    no prefixing there.
  * `normalize_finding_paths` in the runner: any tool leaking absolute
    paths under the scanned repo (observed live: ruff when the repo
    sits outside the invoking cwd) is normalized repo-relative at
    collection time — one place, every adapter.
  * `eslint` gained the npx-aware `is_installed` the other npm-class
    adapters already had (it was invisible to scans on machines where
    only npx exists).
  * knip message fix: naive `rstrip('s')` produced "Unused
    dependencie"; categories singularize correctly now.
  * Live fixture after the fix: 12 findings across both subfolders
    from 7 tools, with `client/package.json:5` line attribution from
    knip v6. Suite: 333 tests.

## 0.3.24 (2026-11-30)

Fixed — the 0.3.23 fresh-pipx E2E found the verifier table red on
knip, and the seeded-defect verifier caught real drift twice over:

  * **knip 6 payload schema**: the npx fallback floats to latest knip,
    and knip 6 replaced the v5 flat map (`{"files": [...]}` with
    `{filePath, symbol}` entries) by a per-file wrapper
    (`{"issues": [{"file": "app.js", "files": [{"name": ...}],
    "dependencies": [{"name", "line", "col"}], ...}]}`). The old parser
    would have emitted "Unused issue: None" garbage with no file
    attribution. The parser reads both schemas now; v6 carries
    per-item line/col, so the findings got more precise.
  * **A broken global knip binary** on this machine (missing
    oxc-parser native binding — the notorious npm
    optional-dependencies bug) crashed with rc 1 and an EMPTY stdout,
    which the adapter read as "no findings" — the silent-nothing
    failure mode D1 bans. The adapter now tries the global binary and
    falls through to the npx fallback (`knip@6`, major-pinned against
    further drift) when a run produces no JSON, and raises with the
    real stderr (the crash reason) when both attempts fail.
  * Exit contract pinned: 0 = clean, 1 = issues found, 2 = run/config
    error (raises with stderr detail).

## 0.3.23 (2026-11-30)

Added — **documentation verifiers** (docs-rot backlog, both
seeded-expectation verified live against the real binaries):

  * **`markdownlint-cli2` adapter**: heading structure, duplicates,
    bare URLs, whitespace with fixed rules. Pinned live facts:
    findings print to stderr (the parser reads both streams); MD013
    line-length is enabled by default and floods real repos, so the
    adapter passes a base `--config` muting it — a repo's own
    markdownlint config overrides the base (verified live);
    formatting-preference rules (list indent/style, table column
    style, blank-line placement) map to LOW — visible, never
    gate-relevant — while rot rules stay MEDIUM. npm-class install
    with npx fallback; `markdown` detection added to `detect.py`.
    Seeded defects (heading jump, duplicate heading, bare URL,
    trailing whitespace): `ok findings: 4`.
  * **`lychee` adapter** (deep profile): broken-link verification for
    markdown/html. Pinned live facts: `error_map` is keyed by source
    file with line/column spans; exit 0 clean / 2 problems; network
    failures carry a "Network error:" status prefix — when every
    external check failed network-class and none succeeded, the scan
    cannot distinguish a dead site from a dead network, so the adapter
    re-runs `--offline` (external links excluded, local checks kept)
    and marks `scan_metrics {"mode": "offline-degraded"}` instead of
    flooding noise or hard-failing the scan. Fragment (anchor)
    checking stays opt-in-off in v1. Checksum-verified GitHub-release
    install on Linux (x86_64/aarch64, per-asset `.sha256` sidecars);
    brew covers macOS. Seeded defect (link to a deleted local file,
    network-free): `ok findings: 1`.
  * Fixed the 11 gate-relevant findings in this repo's own markdown
    (MD012 double blanks, MD040 language-less fences, MD038 spaces in
    code spans) so the self-scan stays clean under the new analyzer.

## 0.3.22 (2026-11-28)

Fixed — the gitleaks adapter now passes its x64 arch map to the verified
installer (the 0.3.21 helper fix alone was not enough: the adapter called
the helper without the map, so gitleaks installs still refused with "no
release asset" — caught by the second harness container run).

## 0.3.21 (2026-11-28)

Fixed — **gitleaks verified install worked for nothing**: the release
helper's generic arch map produced `linux_amd64`, but gitleaks names
its assets `linux_x64` — the download refused with "no release asset"
despite a matching asset existing. `install_github_release` now accepts
a per-tool `arch_map` (found by the vibecode-harness container
simulation, which is exactly what it is for).

## 0.3.20 (2026-11-28)

Fixed — the zizmor adapter strips empty `GH_TOKEN`/`GITHUB_TOKEN` env
vars from the zizmor subprocess: zizmor exits 2 ("invalid value '' for
--gh-token") when a CI job exports an unset secret as an empty string,
which failed the vibecode-harness e2e verify (root cause extracted from
the runner's wrapped verify-tools table).

## 0.3.19 (2026-11-28)

Added — **gitleaks joins the verified-release family**: releases ship
`gitleaks_<v>_checksums.txt`, so the universal secrets scanner is now
agent-installable on Linux (sha256 verified, refuses unverified),
instead of a manual human step.

## 0.3.18 (2026-11-28)

Added — **`zizmor` adapter** (new): CI/CD security analysis for GitHub
Actions — template injection, credential persistence, excessive
permissions, impostor commits. Where actionlint checks workflow
syntax, zizmor checks the security semantics; the seeded verify repo
now carries both an actionlint defect (unparseable `runz:` key) and a
zizmor defect (unpinned action ref) in separate files, and both
expectations verify live. pipx-installable, so the doctor executor tag
is `agent`.

Fixed — Windows CI: the Linux-only ghrelease tests skip on non-Linux
platforms; the README analyzer-count test reads UTF-8 explicitly
(cp1252 decode crash on Windows).

Also — knip seeded expectation added (left-pad unused dependency,
verified live); hadolint/actionlint verified-release installs
exercised against the real network (sha256 verified, `2.15.1` /
`1.7.12`).

## 0.3.17 (2026-11-28) (2026-11-28)

Added — the test-coverage signal and checksum-verified installs:

  * **`coverage` adapter (deep-only, new `test-coverage` category)**:
    runs the project's own pytest suite under `coverage`, then reports
    untested modules (MEDIUM) and partially covered files (LOW), with a
    `coverage_percent` scan metric. Deep-only by design — it executes
    the user's test suite, which is too slow for the default scan and
    pointless in the pr gate (`DEEP_ONLY_TOOLS` in profiles). Tolerant
    of failing tests: test failures are pytest's business, coverage is
    measured regardless. Needs `coverage` + `pytest` in the environment
    polycheck runs from.
  * **Checksum-verified GitHub-release installs** (hadolint, actionlint):
    the `can_auto_install` docstring removed unverified release
    downloads on purpose — this is the checksum-gated way back in.
    `tools/ghrelease.py` downloads the release asset, verifies SHA-256
    against the release's published checksum file, and refuses when no
    checksum exists (shellcheck v0.11.0 publishes none, so it stays
    manual with an enriched hint naming apt/dnf/brew). Linux-only v1;
    refusals say so. On Linux these two tools are now
    agent-installable (doctor executor tag: `agent`).
  * **zizmor queued** as the next D1 adapter (CI/CD security —
    template injection, credential persistence, excessive permissions),
    with the seeded-expectation plan in DEVELOPMENT.md.

## 0.3.16 (2026-11-27) (2026-11-27)

Fixed — `polycheck.doctor` declares the MCP `readOnlyHint` tool
annotation, so clients can treat it as side-effect-free on the wire
without reading the description; the workflow tools honestly carry no
read-only hint (they write reports and may install). Spec-convention
hygiene on the current SDK — no framework needed.

## 0.3.15 (2026-11-27)

Added — MCP readiness parity and structured install failures:

  * **`polycheck.doctor` MCP tool** (read-only): the module docstring
    promised a doctor tool the surface never shipped; an MCP-first
    agent had to shell out to the CLI for the 0.3.14 readiness payload
    and per-profile plan. Now the surface is two workflow tools plus
    one read-only readiness tool — installs stay behind the guided
    flow's consent gate, so doctor can never change the machine.
  * **Structured install failures**: a bare `EACCES` from npm-global
    installs (system-node layouts) now carries the concrete fix —
    user-prefix config or sudo — instead of raw npm stderr for every
    agent to rediscover.

## 0.3.14 (2026-11-27)

Added — scan coverage and per-profile setup plans: a report can no
longer present an incomplete profile as complete, and an agent can ask
what to install _before_ burning a scan (found by the
heart-nerve_trainner live test, where a deep run silently omitted
SonarQube because sonarless was not installed — the report footer was
the only hint):

  * **Run coverage**: `polycheck run` now records, per applicable tool,
    whether it ran, failed, was not applicable, was skipped by the
    profile, or is missing — surfaced as a `⚠ … SCAN INCOMPLETE`
    banner + `## Coverage` section in the markdown report, a
    `coverage` object in the JSON report, and a console warning.
    A missing or failed tool makes the profile INCOMPLETE;
    `not-applicable` and profile skips never do.
  * **`doctor --json` profile plan**: `polycheck doctor --json [PATH]`
    now detects the repo's languages and reports, per profile,
    `applicable` / `ready` / `missing` — each missing entry carries
    the install command and an `executor` tag (`agent` for
    package-manager installs polycheck can run after user approval,
    `human` for apt / remote-script installs policy reserves for the
    user). The MCP `polycheck.run` reports carry the same coverage.
  * **Shared eligibility**: the runner, the CLI missing-tool check, and
    the readiness plan now derive from one `candidate_tools` function,
    so doctor and run can never disagree about what would apply to a
    repo.
  * **PATH-independent sonarless detection**: the sonarless installer
    targets `~/.sonarless` without promising a PATH entry — an
    installed sonarless was reported as missing for months because the
    adapter only probed `shutil.which` (live test 2026-11-27: Docker
    was healthy the whole time, the CLI was simply unreachable by
    name). The adapter now resolves the CLI from PATH _or_
    `~/.sonarless/sonarless` and invokes the absolute path, so a
    PATH-less install scans instead of silently vanishing from the
    deep profile.

## 0.3.13 (2026-11-25)

Fixed — sonarless could report a FAILED SonarQube scan as **no-findings**
(found by the ionic-vue/nestjs live test):

  * **Failure detection**: sonarless exits 0 even when the SonarQube
    scan fails (e.g. the Java analyzer aborting on Capacitor's
    uncompiled `.java` stubs). The adapter now raises on failure
    markers, non-zero exits, timeouts, and issues-API errors — a run
    whose analysis did not land on the server never reads as clean.
  * **Success verification**: the adapter polls the SonarQube server
    for the fresh analysis timestamp after the scan. Field-verified
    endpoint on Community Build 26.4: `api/navigation/component` →
    `analysisDate` (`components/show.lastAnalysis` is always null on
    this build).
  * **Default scanner exclusions**: the adapter writes a
    `sonar-project.properties` with `sonar.exclusions`
    (`**/node_modules/**`, `**/dist/**`, `**/build/**`,
    `**/android/**`, `**/ios/**`) when the repo has none — without it
    the Java analyzer aborts on Capacitor stubs — and removes the file
    after the scan. Existing properties files are left untouched.
  * **npm-audit reported installed=False forever** — the default
    binary check used the tool name (`npm-audit` is not an
    executable); the binary is `npm`.
  * Session state: `.polycheck/` is kept out of git automatically
    (appended once to `.gitignore`); `polycheck-reports/` stays
    tracked by design.

Fixed — one shared root cause, found by the ionic-vue/nestjs live test:

  * **gitleaks reported ABSOLUTE file paths** (the adapter passed the
    repo root absolute to `--source`), which broke three things at
    once: the relative-anchored gitignore allowlist never matched —
    so 1408 CRITICAL findings from gitignored build assets flooded a
    live report (the 0.3.3 gitignore-awareness was silently dead in
    every run since; the gitleaks tests are monkeypatch-fake and never
    exercised the allowlist against the real binary) — tracked files
    were bucketed "untracked" — and baseline fingerprints became
    machine-dependent. `--source` is now relative (`.`), gitleaks
    reports repo-relative paths. Regression: a real-binary nested-
    `.gitignore` integration test (monkeypatch-fake tests cannot catch
    flag-level path semantics).
  * **ts-slop had the same absolute-path bug** (absolute scan-path
    argument) — same consequences for ts-slop findings; the scan path
    is relative now.
  * `tests/test_gitleaks_ignores.py` contains a seeded AWS-key-shaped
    fixture; the repo's own scan surfaced it and two more
    secret-shaped documentation strings — all suppressed durably in
    the repo's new `.polycheck.yml` with reasons (seeded defect, test
    fixture, documentation example). polycheck's own repo is back to
    0 findings at MEDIUM+.

  * **`ts-slop` gains `ts-any-annotation`** — flags `: any` type
    annotations (parameters, variables) as slop. Found in the field:
    an ionic-vue/nestjs codebase screenshot showed `function
    openPDF(pdf: any)` — the untyped function signature is a stronger
    erosion marker than an `as any` cast. Seeded expectation now 3.

**`ts-slop` — polycheck's own TypeScript slop rule set** (first
extension of the SlopCodeBench approach beyond Python):

  * New adapter running **polycheck-authored ast-grep rules** for
    TypeScript: index `for` loops over arrays, type-system escape
    hatches (`as any`, `as unknown as T`, empty-object casts,
    `@ts-ignore`), empty catch blocks, and mechanical verbosity
    (`!!x`, if/else returning booleans). Why authored, not ported:
    scb-check 0.2.0 ships 197 rules, all Python, and its extra-rules
    mechanism does not reach the analysis pipeline (verified in
    source) — the degradation forms are agent behavior, so the rules
    are written fresh per language, not translated.
  * ast-grep ships via `npm:@ast-grep/cli` with an npx fallback
    (package-name form — `npx ast-grep` cannot resolve the bin);
    Windows-safe via the 0.3.9 `cmd /c` routing.
  * Rule file ships as package data; every rule verified against a
    seeded TypeScript defect; seeded-verifier expectation `ts-slop: 2`
    verified `ok` against the real binary (0.5 s).
  * Known gap, documented with evidence: Vue SFCs (`.vue`) are
    silently skipped by ast-grep 0.51 (no builtin language) — `.ts`
    files (NestJS backends, Ionic services) are covered fully.

## 0.3.9 (2026-11-25)

  * **Fixed: the npm-family npx/npm fallbacks crashed on Windows**
    (`WinError 2` — npm's `.cmd` shims cannot be spawned directly).
    knip, depcheck, eslint, tsc, dependency-cruiser, and npm-audit now
    route through `cmd /c` on Windows; caught by the cross-platform
    smoke test, verified green on windows-latest (all three Python
    versions).
  * **CI: macOS removed from the test matrix.** The hosted macOS pools
    starved for days — macos jobs waited hours for a runner while
    ubuntu/windows picked one up in seconds, keeping runs stuck
    "in progress". macOS coverage is suspended until capacity is
    dependable (ubuntu-latest + windows-latest × 3.10/3.12/3.13 remain).

## 0.3.8 (2026-11-25)

The SlopCodeBench composites become first-class scan metrics:

  * **`polycheck-report.json` carries a top-level `metrics` key** with
    scb-check's SlopCodeBench composites — `verbosity`, `erosion`,
    `cog_erosion` plus the detail counts — on every scan that runs
    scb-check. Diff them across runs to measure whether an
    agent-assisted codebase stays stable or erodes turn over turn. The
    markdown report gains a "Scan metrics" section. The key is omitted
    entirely when no tool publishes metrics, keeping the schema stable
    for consumers that diff reports.
  * The scb-check adapter makes a second `scb-check check . --report`
    invocation after the finding run (the human output carries no
    composites); a failed metrics run never breaks the findings.
  * Fixed: the run table swallowed bracket tokens like `[tool.tach]`
    in not-applicable reasons — rich parsed them as style markup; cell
    content is escaped now.
  * Fixed: deptry's not-applicable row carried an empty reason; it now
    states "no pyproject.toml" like the other manifest adapters.

(Both fixes found by the second external reviewer loop.)

## 0.3.7 (2026-11-25)

Fixes from the first external live test (a full reviewer loop in
another repo, scan trajectory 590 → 2):

  * **Not-applicable tools are now visible in the run table.** A deep
    run silently dropped installed tools whose config or dependency
    manifest was absent (tach without `tach.toml`, pip-audit without a
    manifest, dependency-cruiser without its config) — understanding
    why required a doctor cross-check. The run now shows every such
    tool as `not-applicable` with the adapter's reason (e.g.
    "no dependency manifest (pyproject.toml, requirements.txt, …)").
    Scan-coverage math excludes these rows.
  * **`polycheck doctor --json` embeds a `skill` block** — pointer to
    the `polycheck://setup` resource and the raw `polycheck-skill.md`
    URL with an install hint, so any agent reaches the full usage guide
    in one hop without a host-specific skill preinstalled.
  * README documents that suppressing a **mitigated** finding via
    `suppress:` is legitimate — persist the verdict with a comment
    documenting the mitigation (context: semgrep inline suppression
    does not stick for taint rules; `.polycheck.yml` suppress is the
    reliable path).

## 0.3.6 (2026-11-25)

The JS/TS structural adapter, a machine-readable readiness surface for
LLM agents, and a README that now leads with the why:

Features:
  * **`dependency-cruiser` adapter** — second structural adapter
    (`ARCHITECTURE` category, deep profile): circular dependencies and
    path/layer rules from `depcruise --output-type json`. Runs when the
    repo carries a `.dependency-cruiser.*` config. Shape-pinned against
    real 18.9.0 output (violations live in `summary.violations`;
    violations do not change the exit code; the npm fallback must use
    the package name, `npx depcruise` resolves a placeholder).
  * **LLM readiness surface** — `polycheck doctor --json`: every
    analyzer with `installed`/`install_hint`/`auto_installable` and the
    scan `profiles` it participates in, system prerequisites (Docker for
    sonarless), profile guidance, and the install policy (what polycheck
    installs itself — and what it never does). New MCP resource
    `polycheck://setup` (setup/operations guide for agents) and a
    `profile_guidance` block in both scan responses.
  * `/polycheck` workflow gains a readiness preflight step before the
    first deep run: propose missing prerequisites (Docker, sonarless) to
    the user; never auto-install either.
  * **`polycheck-skill.md`** — a ready-to-install agent skill encoding
    the optimal usage (readiness first, profile choice, triage →
    suppress → baseline, hard rules). Claude Code users get a skill via
    `polycheck init`; this is the standalone version.
  * README: leads with the why — SlopCodeBench (Orlanski et al., 2026,
    arXiv:2603.24755) measured that coding agents degrade codebases
    across iterative extension (erosion in 77 % of trajectories, agent
    code 2.3× more verbose than human repos) and that prompt-level
    quality guidance does not change the degradation rate. polycheck
    applies those findings as deterministic checks. Plus: anti-AI-slop
    section and a restructure (most important first).

Fixed:
  * **knip** reported not-installed on machines without a global knip
    binary even though its `run()` falls back to `npx knip` — the
    fallback was unreachable. Same fix applied to dependency-cruiser.
  * mypy surfaced latent false positives against the mcp SDK's dynamic
    decorator API — handled with a documented `follow_imports = skip`
    override instead of scattered ignores.

CI:
  * docs-only pushes skip the 9×3 test matrix; a release commit pushed
    to dev AND main runs the matrix once (SHA concurrency group).

## 0.3.5 (2026-11-25)

Fixed:
  * **`--profile pr` gate hole (found by the post-release pipx E2E)**: on
    a repository with no upstream — the first push to a fresh remote —
    the changed-file scope was empty once everything was committed, so a
    committed HIGH finding could be pushed straight through the pre-push
    gate. No upstream means nothing has been pushed yet: the pr scope now
    covers every tracked file in that case (committed + staged), and the
    gate blocks. Repositories with an upstream keep the narrow
    merge-base + working-tree scope.

## 0.3.4 (2026-11-25)

Profiles, the first structural adapter, and a cross-model audit of the
heavy analyzers against real tool output:

Features:
  * **Scan profiles** — `--profile pr` (fast tools only, findings scoped
    to changed tracked files, HIGH gate; the pre-push hook now runs it)
    and `--profile deep` (every tool including heavy ones, no gate —
    output feeds triage → baseline). The default scan is unchanged
    (whole repo, MEDIUM gate). Profiles are presets over existing
    primitives — tool selection, scoping, gate — no new engines.
  * **`tach` adapter** — first structural adapter (`ARCHITECTURE`
    category): undeclared cross-module dependencies and, with
    `forbid_circular_dependencies`, dependency cycles from
    `tach check --output json`. Runs when the repo carries a
    `tach.toml` (or `[tool.tach]`); deep-profile family. Chosen over
    import-linter on real-output evidence: tach emits JSON,
    import-linter only human text.
  * Reviewer subagent: "Quality questions (deep profile)" section —
    SRP, SOLID, Law of Demeter, naming, comments-why, design patterns,
    observability, scalability as checklist QUESTIONS for the user,
    never fabricated findings.
  * MCP `polycheck.run` / `audit_run` accept `profile: "pr" | "deep"`
    (pr presets the HIGH severity floor); the `/polycheck` workflow
    documents the mode argument.

Fixed (cross-model audit against real CLI/API payloads):
  * **semgrep**: findings carried no line/column — the parser read
    `extra.start`, but real semgrep output has `start` on the result
    object. Every semgrep location was silently `None` before.
  * **pip-audit**: the pyproject.toml fallback wrote its temporary
    requirements file into the repo (`.polycheck-pip-audit-reqs.txt`)
    and never removed it — pollution the next gitleaks run would scan.
    Now a temp file outside the repo, removed after the run.
  * **pip-audit**: a non-object JSON payload crashed the parser;
    it is now tolerated as "no findings" while the documented object
    shape parses unchanged.

## 0.3.3 (2026-11-24)

From the bigger-repo live test (1717 raw findings on first scan):

Features:
  * **Track-status buckets**: every finding is annotated
    `tracked` / `untracked` / `ignored` (batch git calls, zero per-finding
    cost). The severity headline and the `--fail-on` gate count only what a
    push can carry (tracked + untracked); gitignored files cannot reach the
    repo, so ~1690 "CRITICAL" noise findings in a real repo stopped being
    alarms. Reports show the buckets explicitly.
  * gitleaks excludes the repo's **gitignored paths** (build outputs,
    Playwright traces with throwaway tokens, backups) via the generated
    allowlist — the source of the 1717 raw findings.
  * Reviewer agent: suggested actions with concrete config keys/values are
    doc-verified or phrased generically with an applicability condition
    (invented keys/units are worse than no value); triage reads the cited
    lines before proposing actions (action already satisfied → FALSE
    POSITIVE with evidence); the return format carries a coverage-gap line
    (e.g. "npm-audit not installed — no CVE scan this run").
  * New `scb-check` adapter: AI-slop metrics from SlopCodeBench —
    duplicated AST blocks (DUPLICATION), slop patterns like
    `range(len(x))` and `dict.get(k, None)` (LINT), and erosion
    findings for functions above the complexity threshold (COMPLEXITY).

## 0.3.2 (2026-11-24)

Features:
  * `.polycheck.yml` `extra_args` now reaches the tool command lines
    (`mypy: ["--python-executable", ".venv/bin/python"]` for project
    venvs, ruff/eslint/semgrep/shellcheck/vulture/hadolint/tsc/knip/
    depcheck/deptry/gitleaks/scb-check alike). pip-audit, npm-audit and
    sonarless follow in a later release.

Fixed:
  * gitleaks regression caught by the seeded-defect verifier: a custom
    `--config` replaces gitleaks' default ruleset — the generated
    exclusion config now extends the defaults (`[extend] useDefault =
    true`) so secrets are detected again while our paths stay excluded.

## 0.3.1 (2026-11-24)

Fixes from the first external live test (Philip's vibecode-skill repo):
  * Gitignored directories are no longer scanned — discovery uses
    `git ls-files -co --exclude-standard` in git repos (walker fallback
    elsewhere). A repo with gitignored harness code dropped from 591
    findings to 39, all from project code.
  * Language detection works from file presence anywhere in the project
    (`.py`, `.ts`, `.sh`, ...), not only from manifests at the root —
    repos without `pyproject.toml` now run ruff/mypy/vulture/scb-check.
  * actionlint is no longer silently dropped from every run (it declared
    no languages, so the candidate filter excluded it).

## 0.3.0 (2026-11-24)

The reviewer release: polycheck becomes a delegable code-review step that
keeps the main chat clean.

Features:
  * `polycheck init` now writes a **`polycheck-reviewer` subagent** for
    Kilo (`.kilo/agent/`), OpenCode (`.opencode/agent/`), and Claude
    (`.claude/agents/`): it runs polycheck, triages every finding
    (REAL BUG / REAL SMELL / FALSE POSITIVE / DEFERRED), writes a ranked,
    actionable checklist to `polycheck-reports/polycheck-review-checklist.md`
    (severity, tool:rule, exact location, concrete action, effort estimate),
    persists FALSE-POSITIVE verdicts into `.polycheck.yml`, and returns only
    a compact summary — the main chat stays clean
  * `--no-agents` / `--agents-only` flags to control agent generation
  * `polycheck init --git-hook pre-push` installs a dev-cycle quality gate
    (`.git/hooks/pre-push` runs `polycheck run . --parallel --fail-on HIGH`;
    never overwrites an existing hook)
  * Guided workflow prefers the reviewer subagent when available
  * Vendored/build directories (`.venv`, `node_modules`, `dist`, `vendor`,
    …) are excluded from file-collecting analyzers — no more false
    positives from other people's code in dependency trees
  * MCP progress notifications (`notifications/progress`) during
    `polycheck.run` when the client requests them

Simplifications:
  * MCP server slimmed to two tools (`polycheck.run`, `polycheck.audit_run`);
    diagnostics, listings, explanations, and installs are CLI-only
    (`polycheck doctor` / `install` / `list-tools` / `explain`)
  * GitHub-release binary downloads and `curl | bash` installs removed from
    all installers — polycheck no longer fetches unverified executables;
    package-manager installs (pipx/pip/npm/brew/apt) and explicit hints remain

## 0.2.1 (2026-11-23)

Fixes:
  * `polycheck --version` printed 0.1.0 in the 0.2.0 wheel (hardcoded
    `__version__` missed in the version bump). A consistency test now
    enforces pyproject.toml ↔ `__init__.py` ↔ CHANGELOG.md.

Maintenance:
  * GitHub Actions bumped to current majors (checkout v7, setup-python v7,
    upload-artifact v7, download-artifact v8, gh-action-pypi-publish pinned
    to v1.14.3) — clears the Node 20 deprecation warnings.
  * Explicit least-privilege `permissions` on both workflows.
  * Markdown report caps each rule at 5 example rows (with an exact
    "and N more" count) so LLM triage reads bounded, relevant output.

## 0.2.0 (2026-11-23)

Every bundled analyzer is now guarded by a seeded-defect verifier, and the
daily-driver features landed.

Features:
  * `polycheck baseline` + `run --diff` — report only findings that are new
    since the baseline (fingerprint-based, stored in `polycheck-reports/`)
  * Durable suppressions: `.polycheck.yml` `suppress:` list (`rule` or
    `rule@file`) persists FALSE-POSITIVE triage verdicts across runs
  * Guided MCP workflow teaches the baseline/suppress loop; `polycheck.run`
    gained a `diff` parameter and reports `baseline` known/new counts
  * `verify-tools` fails with `missed-defects` when an analyzer runs clean on
    a repo seeded with defects it must catch (per-tool expectations)
  * Claude Code skill template now ships the required YAML frontmatter

Fixes (silently broken adapters — all verified against real tool output):
  * eslint, tsc, knip, depcheck: argv duplication (`tsc tsc ...`) when the
    binary was on PATH
  * shellcheck: passed a directory argument; parses `note:` severity now
  * gitleaks: parses the JSON report from `--report-path`, scans the working
    tree (`--no-git`), surfaces real failures as errors
  * mypy: parses `--show-column` output
  * vulture: exit code is the finding count, not an error signal
  * deptry: reads findings from stderr, parses file-level DEP002 lines
  * depcheck: parses the heading+bullet output format
  * ruff: bug-shaped rules (F821/F811) are HIGH, E7xx MEDIUM, so real bugs
    survive the default MEDIUM filter

Quality gates:
  * GitHub Actions CI: 9-job OS/Python matrix (lint, strict-ish mypy, tests)
    plus a self-check job that dogfoods polycheck on this repo
  * `mypy src/polycheck` and `mypy .` (whole repo) pass; pragmatic config
  * Test suite: 134 tests

## 0.1.0 (2026-06-05)

Initial MVP. polycheck — static-first, LLM-triage-ready code analysis.

Features:
  * Single ``Finding`` schema, fingerprint-based dedup, severity filter
  * Three reporters: markdown (LLM-friendly), JSON (canonical), SARIF
  * CLI: ``run``, ``list-tools``, ``explain``, ``detected``, ``prompt``, ``doctor``, ``install``, ``mcp``
  * MCP server: ``polycheck.audit_run``, ``list_tools``, ``explain_finding`` tools
    plus ``polycheck://triage/prompt`` resource
  * ``polycheck doctor`` lists installed/missing tools with install hints
  * ``polycheck install [--all] [tool ...]`` auto-installs via pipx/npm/brew/apt
  * ``polycheck run --install`` installs missing tools then runs
  * ``polycheck run --fail-on SEVERITY`` exits 1 in CI when findings exceed threshold
  * Configurable via ``.polycheck.yml`` / ``.polycheck.toml``
  * Auto-discovery of tool adapters via ``pkgutil``
  * Every tool has a populated ``installer`` class attribute (pipx/npm/brew/…)

Supported languages:
  * Python — ruff, mypy, vulture, pip-audit, deptry
  * JavaScript / TypeScript — eslint, tsc, knip, npm-audit, depcheck
  * Universal — gitleaks, semgrep
  * GitHub Actions — actionlint
  * Shell — shellcheck
  * Docker — hadolint

Validation:
  * 52 unit tests pass (including a smoke test on the LUCID repo)
  * Self-lints clean with ``ruff check``
  * Self-host: 0 findings at MEDIUM+ severity
  * End-to-end run on LUCID detected 13 critical CVEs in torch, 1 lint finding

Initial MVP. polycheck — static-first, LLM-triage-ready code analysis.

Supported languages:
  * Python — ruff, mypy, vulture, pip-audit, deptry
  * JavaScript / TypeScript — eslint, tsc, knip, npm-audit, depcheck
  * Universal — gitleaks, semgrep
  * GitHub Actions — actionlint
  * Shell — shellcheck
  * Docker — hadolint

Features:
  * Single ``Finding`` schema, fingerprint-based dedup, severity filter
  * Three reporters: markdown (LLM-friendly), JSON (canonical), SARIF
  * ``polycheck run``, ``list-tools``, ``explain``, ``detected`` CLI commands
  * MCP server: ``polycheck.audit_run``, ``list_tools``, ``explain_finding`` tools
    plus ``polycheck://triage/prompt`` resource
  * Configurable via ``.polycheck.yml`` / ``.polycheck.toml``
  * Auto-discovery of tool adapters via ``pkgutil``

Validation:
  * 34 unit tests pass (including a smoke test on the LUCID repo)
  * Self-lints clean with ``ruff check``
  * End-to-end run on LUCID detected 13 critical CVEs in torch, 1 lint finding
