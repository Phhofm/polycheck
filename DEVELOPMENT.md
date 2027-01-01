# DEVELOPMENT.md

Single log for progress, decisions, and experiments. Task checklists live in
`MASTERPLAN.md` (task-by-task with commit messages) and `implementation_plan.md`
(milestones); this file records *state* and *why*, so nothing goes stale.

## Next session start here

State (2026-12-21, end of the CUDA/model session): **0.3.48 release
candidate on dev/runtime-lane — pushed to dev (NOT main), NOT
tagged/published.** Tag v0.3.48 only on Philip's explicit go. 567
tests green, ruff/mypy clean. pipx installs from the LOCAL checkout
(pipx install --force `<repo>`) — branch-independent.

THE session finding: the whole local review lane ran CPU-only for
weeks — the unsloth llama.cpp build (b13171, variant cuda13-newer)
needs LD_LIBRARY_PATH=/usr/local/lib/ollama/cuda_v13 for
libcudart.so.13; without it --list-devices reports none. With it:
Qwen4-35B 25.7 tok/s (was 6.2, 4.1×; warm dive 158 s vs 13-32 min),
Mellum2.1-12B 193 tok/s full-GPU. The auto-start detects and injects
the lib path now (review.local.ld_library_path overrides) —
guard-tested. Model files are PERMANENT real files on the SSD:
/media/phhofm/SSD/models/Qwen4-35B-A3B-UD-Q4_K_XL/ (36.2 GB, shard 2
re-downloaded after the dangling-symlink-to-deleted-HF-cache bug) and
/media/phhofm/SSD/models/mellum21/ (8.07 GB).

Model bake-off verdict (E7, bundle mode): Qwen4-35B-A3B stays the
review model (most specific, found 2 real bugs we fixed: runtime-lane
delta vs static index, MCP tool-count docs drift). Mellum: 193 tok/s
but review quality not competitive yet (1 stale suggestion in bundle,
dive read 1 file). Remote dive re-runs via OpenRouter limped in
recovery loops (cause unconfirmed — rate limits or turn timeouts);
the dive-mode model comparison was done LOCALLY instead: dive scored
100/11 suggestions in 158 s. Caveat honored: bundle ≠ dive — the
bundle-vs-dive difference was smaller than expected on the CUDA basis.

ENVIRONMENT (working state, do not break): GUI server 8137
(python3 /tmp/kilo/serve_gui.py, root /home/polycheck-projects —
started via background_process, restart it after code changes);
Qwen4 llama-server on 8138 with LD_LIBRARY_PATH set (persistent
background process); OpenRouter dev key /tmp/kilo/orkey; the review
lane's keyless-local env contract is POLYCHECK_REVIEW_API_KEY="" (empty
string, not unset). NO PUSHES TO MAIN without Philip's go — dev-only
pushes are safe (CI branches: [main, dev] does not match
dev/runtime-lane, so dev pushes trigger nothing).

**Next session queue (in order):**
1. User tests the 0.3.48 RC (dashboard on another codebase). On
   explicit go: tag v0.3.48 + publish.
   RC test round 1 feedback SHIPPED (commit 94afffa): live scan
   progress (spinner + animated dots + refresh), project-card delete
   (DELETE /api/project — scan artifacts only, baseline/review kept),
   REAL runtime lane: runtime-only runs record in runtime-index.json +
   runtime-history/ and never displace the static findings dashboard;
   runtime.html is the top-right tab; historical lane links point at
   the live lane pages; styled 404. ENVIRONMENT CHANGE: the GUI server
   root is now /home/phhofm/polycheck-projects (a dedicated projects
   dir) — pointing serve() at a repo parent made scans write
   scan-index.json INTO the repos (polluted; cleaned up + migrated the
   legacy runtime entry into the lane). NO PUSHES until Philip says so
   (his call 2026-12-21 12:32) — RC polish commits stay local on
   dev/runtime-lane.
   RC test round 2 SHIPPED (local commit, unpublished): lane separation
   complete — findings dashboard shows only findings; runtime.html got
   Run buttons + System card; review.html got the System card; the
   dashboard's system-card JS was MISSING entirely (lost in the
   history split — root cause of the stuck "checking model…"), now one
   shared _SYSCARD_HTML/_SYSTEM_JS source for all three lanes. The
   xalgorix name is dropped from CHANGELOG + DEVELOPMENT.md (Philip's
   call after a mixed coworker experience; decisions stay documented
   without the name).
2. **Stretch goal (user): perfect 100 on polycheck itself** — zero
   findings via REAL fixes + legitimate config only (cspell project
   dictionary, markdownlint style), suppression stays FP-only. The
   dashboard score formula already defines 100 = zero findings
   (test_score_100_requires_zero_findings_of_any_severity). Biggest
   honest block: 78 test-coverage LOWs = real tests, not config.
   Includes the 5 S3776 complexity refactors (review_dive.run 41,
   cli.review 29, history cards 28, validate_with_llm 25,
   chat_messages 19) and the remaining duplicate blocks.
3. Backlog from the dive: ScanPipeline extraction, --json-summary CI
   flag (cheap + useful), scan alias (verify+run+dashboard), tool-level
   dashboard progress, _tool_row result-shape standardization,
   install-missing logic shared between run/verify-tools, --no-dedupe
   removal (needs user call), typed Tool metrics contract,
   chunked whole-repo dive, LongCodeZip/Repofuse v4 ideas.
   DONE 2026-12-21 (this session, local commits on dev/runtime-lane):
   history.py module split (→ history/scoring/dashboard/review_page,
   scoring formula in a documented module) and baseline flag parity
   (--profile/--install, recorded profile, run --diff mismatch
   warning) — see the session section below.

**Environment (this machine):**

- GUI dev server: port 8137 (`python3 /tmp/kilo/serve_gui.py`,
  persistent background process; RESTART IT after any polycheck code
  change — it caches modules; this bit us three times).
- Local reviewer: llama-server port 8138 (unsloth build b13171,
  `/home/phhofm/.unsloth/llama.cpp/llama-server`, model at
  `/media/phhofm/SSD/models/Qwen4-35B-A3B-UD-Q4_K_XL/` — 34 GB
  UD-Q4_K_XL, ctx 131072, KV q8_0, -ngl 99 + exps=CPU: attention on
  the 12 GB GPU, experts in RAM, weights mmap from SSD). Measured:
  prefill ~50-65 tok/s, decode ~6.2 tok/s, warm dive ~13 min. The
  review child auto-starts it if down (keyless) and leaves it warm.
- OpenRouter dev key: was at /tmp/kilo/orkey (user approved polycheck
  code going to OpenRouter for dev-speed tests; /tmp may not survive
  a reboot — ask the user to re-provide if missing).
- bf-cache note: the HF cache leftover on the SSD was deleted
   (2026-12-21); the server uses the plain model dir only.

## Session: dashboard status display (2026-12-22, later morning)

User asked whether the dashboard shows version/system/health. Audit:
most already existed (System card with CPU/VRAM/RAM/disk + model
load/unload in serve mode; snapshot version in the page header;
sonarless readiness row since this morning). One real gap fixed:
`/api/system` now carries `server_version`, and the System card shows
"server v`<ver>`" — making version drift between the serving code and
the recorded scan snapshots visible (the exact stale-pipx failure
mode hit the same morning). Decision on SonarQube container state:
NOT probed — polycheck delegates the container lifecycle to the
sonarless binary and never names the container; guessing an external
tool's container naming would be brittle coupling. Docker+binary
readiness stays the honest abstraction.

## Session: graceful GUI lifecycle + runtime scan-all + polycheck app (2026-12-22)

Three user-requested UX gaps, test-first, 593 tests green:

- **Graceful port handling**: a second `dashboard --serve` no longer
  tracebacks with EADDRINUSE. `make_server` probes the busy port —
  a polycheck GUI answers → `GuiAlreadyRunningError` → serve prints
  the URL and exits 0; anything else → `PortTakenError` → honest
  `--port` hint, exit 2. Decision: NO automatic kill/restart — killing
  another instance is a destructive action; `polycheck app` is the
  explicit replacement path.
- **Runtime "Scan" button**: `/api/run-runtime` accepts `tool: "all"`
  (allowlisted alongside lighthouse/axe-core); `JobRunner` expands it
  to one `--tool` flag per RUNTIME_TOOLS entry, so the run stays a
  pure runtime-lane job (runtime history, never the findings lane).
  Non-applicable runtime tools report honest not-applicable rows.
  runtime.html gets one "Scan — all runtime tools" button; the
  per-tool Run buttons stay. More runtime tools: deliberately not
  added now — each needs the Chrome/npx ecosystem; queue only when a
  field repo actually needs one.
- **`polycheck app`**: ensures the GUI (reuse running instance, else
  spawn detached `python -m polycheck dashboard --serve` with the
  JobRunner's PYTHONPATH pinning, bounded 10s readiness probe, log in
  /tmp), then opens the browser; reports sonarless readiness. The
  System card gained a SonarQube row via /api/system's new
  `sonarless` field — display-only BY DECISION: the sonarless binary
  owns its container lifecycle (deep scans start it on demand); a
  polycheck-managed Start button would duplicate that and risk
  fighting the binary's own docker-clean.
- Naming guard: the new command is `app_cmd` with
  `@app.command(name="app")` — a function named `app` shadows the
  Typer instance and breaks every later decorator.

## Review triage: qwen4-local dive 17:00 (2026-12-21, score 100)

11 suggestions, 2 confirmed / 9 uncertain. Fixed same-session: the ONE
real one — CLI command boilerplate (run/baseline/diff_against repeated
resolve-profile + load-config + header + repo resolve; diff was added
hours earlier and made it a third copy) → `_prepare_scan()` helper,
pure refactor, 584 green + ruff/mypy clean. Verdicts on the rest:

- REJECTED (false positive, dive read too shallow): tool count 37 vs
  34 — README body says 37, the ASCII diagram lists all 37 names
  (counted from the registry: 8+8+4+3+4+5+2+3), the DOCS Tool Matrix
  covers all 37. Cancel button for scans — exists: dashboard.html
  `#slstop` "Stop scan" → `/api/stop`, dashserver serves it,
  review.html has "Stop review".
- Backlog (structural, Philip's call): review/ sub-package
  (review.py + review_dive.py + review_page.py + llm.py), dashboard
  templates-vs-data split (note: dashboard.py just moved today — a
  second same-day reshuffle churns for little gain), mcp_server split,
  review_quality.py split.
- Backlog (already queued): Tool metrics TypedDict = the existing
  "typed Tool metrics contract" item.
- Philip's call (product): `polycheck ci` alias (overlaps the queued
  "scan alias" item — one decision covers both), baseline tip after
  first run, MASTERPLAN/implementation_plan location (DEVELOPMENT.md
  references them deliberately; moving them is his call).

Lesson (recurring): the dive's evidence discipline works — the two
rejections both cite code paths that exist but sit outside what the
dive read; the confirmed ones name real lines.

## Original handoff plan (2026-12-22, end of day)

## Session: Phases 1+2 shipped — autonomous vacation run (2026-12-22, evening)

Philip left for a week+ vacation with a standing order: work
autonomously on the phased plan, quality/security/docs first, LLM
reviews via OPENROUTER ONLY (the local GPU goes to another agent's
training run — qwen4-local was UNLOADED, llama-server 8138 stopped on
his explicit instruction), wakeups every 2h, no tag/publish without
his explicit go, ionic-vue-new stays read-only, no pipx reinstall.

Environment changes this session: llama-server 8138 STOPPED (GPU freed
for the other agent's training). GUI server 8137 restarted after every
code change. OpenRouter key at /tmp/kilo/orkey (verified present).

### Phase 1 SHIPPED (commit 47c3390) — monorepo discovery, test-first
The ionic-vue-new deep scan carried only lychee of the four
DEEP_ONLY_TOOLS. Root causes went DEEPER than the handoff's
applicability theory: lighthouse/axe-core were dropped BEFORE candidacy
(detect's web language probes the repo root only; the app lives in
client/ — root package.json has no serve/build/start/dev script), and
coverage never candidates on a no-Python repo while its applicability
probe CRASHED outright on a repo without a root pyproject.toml
(FileNotFoundError via the `or` short-circuit — the guarded call then
silently dropped the tool: no row, no reason).

- runtime.web_app_packages(): discover_subpackages pattern
- detect: web language fires when ANY package has a web surface
- lighthouse/axe-core: applicability + execution per web package;
  a configured runtime.url audits exactly one target
- coverage: universal candidacy (deep scans show the row or its honest
  reason everywhere — deep-only skipping still keeps it out of
  default/pr), crash fix, per-package suite runs (--source scoped to
  the package, findings subpackage-prefixed, metrics aggregated)
- FIELD EVIDENCE: axe-core ok with 15 real findings from client/;
  lighthouse ran (honest error row at that stage); coverage
  not-applicable WITH its reason. The deep candidate split now shows
  all four deep tools on ionic-vue-new.

### Phase 2 SHIPPED (commits e0b742e, 0fb0a57, 789ae16) — runtime URL workflow
Field quote: "no runtime tool run when i scan with runtime tools".

- resolve_runtime_target serves the BUILT app (dist/, build/) when one
  exists — the Vite dev index cannot execute without its dev server
  (manual lighthouse against client/dist: perf 0.46, a11y 0.96, bp 1,
  seo 1 — the identical run against client/ died on 'Runtime error')
- per-project app URL: persisted in the project's REPORT DIR
  (runtime.json, never the repo), editable in the runtime lane UI
  (App URL field + Save), http(s)-validated with a host (LAN dev
  servers are the normal target, unlike the review endpoint's
  loopback-only rule)
- `polycheck run --runtime-url`: JobRunner reads runtime.json and
  passes the flag; the adapters audit exactly that one target
- TWO more field-root-caused fixes found by live GUI runs:
  (a) nested web packages (Capacitor's android/ios build copies,
  public/privacy subpages) are dropped — top-most package per tree
  wins, same reason sonarless excludes android/ios; the ionic audit
  list went 7 targets → ['client', 'landingpage']
  (b) a NestJS backend (start/build scripts, no page) is not a
  lighthouse target — detection stays broad (web_app_candidates) so a
  script-only repo gets an honest not-applicable row, but the audit
  list (web_app_packages) requires an actual page (own index.html or
  built dist/build one)
  (c) partial failure semantics: one broken package no longer
  discards the others' findings — the failure becomes its own named
  MEDIUM finding (rule lighthouse-runtime-error / axe-core-runtime-
  error); only when EVERY package fails does the run raise
- FINAL FIELD PROOF via the real GUI chain (JobRunner → polycheck run
  → runtime lane): lighthouse ok, 25 findings, Core Web Vitals
  recorded (perf 1.0, a11y 0.92, seo 0.61 on the built apps)

Suite: 656 green (629 at handoff + 27 new), ruff clean, mypy has 8
PRE-EXISTING errors in test files this session never touched
(test_dashserver x2 test_history x4-ish, test_cli_baseline x1 — they
were hidden until the pipx build/ dir was removed; queued for Phase 4
triage). Everything committed on dev/runtime-lane, NOT pushed yet
(push after Phase 3+4 batches, still no tag/publish).

### Next in this run (autonomous)
1. ~~Phase 3~~ SHIPPED (2026-12-22 late): OpenRouter bundle review
   (qwen/qwen4-35b-a3b, 12 suggestions, validation 3/0/9) — 4 verified
   + fixed test-first: dashboard truncation notice (D1), adapter-count
   consistency test vs the registry, public renames for cross-module
   private imports, diff-surface help disambiguation. The 5 structural
   suggestions (seed-per-adapter, dashboard web/ split, base.py
   policy extraction, suppress command, app consolidation) + 3 feature
   ideas (docs layout, metrics ratchet, fixable pipeline) are recorded
   as backlog, deliberately not auto-fixed.
2. ~~Phase 4~~ SHIPPED (2026-12-22 evening): SELF-SCAN **100 / A**
   (from 84/B at session start). The measured path:
   - deep scan 1 (17:58): 4315 findings, 16 HIGH — ALL triaged real
     and fixed: axe select-name in our own generated dashboards,
     S1192 x8 (literals to named constants incl. runtime-index.json),
     S3776 x7 cognitive-complexity outliers phase-extracted (with a
     subagent batch for 20 functions; src is erosion-clean), S5797
     dead test ternary.
   - sonarless S1244/S3358 (pytest.approx, ternaries), markdownlint
     16 (live-verified with markdownlint-cli2), lighthouse 6 (our
     pages now carry `<main>`, meta descriptions, 24px+ touch targets,
     and the audit server answers the system-card probe with
     ok:false so a static audit logs no console errors — the product
     UI passes its own runtime tool end to end).
   - scb-check: 26 over-threshold functions → all <= 10; dup
     findings triaged 4 real (consolidated onto the existing _fail
     helper + a shared `_run_error` test helper) + ~52 documented
     matcher-granularity (2-instance 3-6-line idioms; the four
     one-behavior-per-test score tests flagged as "duplicated" are
     correct as-is).
   - mypy CLEAN on the whole repo (the 8 pre-existing test errors
     fixed — gate table honest).
   - the tail (56 granularity MEDIUM + LOW noise) BASELINED with the
     written verdict above; `polycheck baseline` snapshot 4231
     findings → scan 6 measures the untriaged state: 0 HIGH, 0
     untriaged MEDIUM, score 100/A. `run --diff` now judges only new
     findings.
   Suite 664 green, ruff clean, mypy clean at every commit.

### Next in this run (autonomous) — queue

- ~~Small backlog~~ SHIPPED (2026-12-22 night, all four items):
  - gitleaks test-fixture hint: CRITICAL clusters in committed test
    files (*.spec.ts etc.) now point at the .gitleaksignore paths
    allowlist (diagnostics gained a gitleaks-only hint with a tighter
    floor — share >= 70%, count >= 10; test trees are tracked, so
    this is not the build-tree case).
  - grouped dependency view on the findings dashboard: the markdown
    report's npm-audit grouping (package+range, advisory count, worst
    severity, fix command) renders as one card above the findings
    table; the message parse lives in finding.npm_audit_group_key —
    one source for markdown + dashboard.
  - dead review JS/CSS: the findings dashboard's drifted review CSS
    (rvbar/rvbarfill/rvraw/rvin/rcat/rvbusy + rvrun/rvload ids) is
    gone — review.html owns the real ones, the teaser keeps
    rvitem/.msg/rvfiles; a consistency test pins it; .nscmd on the
    projects index was never referenced and is gone. No dead JS
    functions on any generated page.
  - Python floor check: verified, no changes needed — requires-python
    >=3.10, ruff target py310, no 3.11+ syntax (no match statements),
    tomllib guarded with the tomli fallback AND tomli declared for
    py<3.11.
- Then a fresh OpenRouter review round — SHIPPED (2026-12-22, 19:58):
  12 suggestions, validation 1 confirmed / 2 rejected / 9 uncertain,
  review score 93 (round 1: 100 on a dirtier base). NO bugs surfaced —
  every suggestion is a structural or feature decision that shapes the
  architecture and deserves Philip's call. Recorded as the reviewed
  backlog (do NOT auto-implement):
  1. [confirmed, high] Move the page shell + System Card out of
     dashboard.py into resources (== the round-1 "dashboard web/"
     split — the strongest structural candidate).
  2. [high] Split the 1668-line cli.py into a cli package by command
     group.
  3. [high] Behavioral tests for the score formula's caps.
  4. [high] Triage affordance in the findings table (beyond the
     fingerprint copy).
  5. [medium] Cancel control for a running scan job.
  6. [medium] Per-lane retention for the scan history.
  7. [low] detection under languages/ or drop the empty package.
  8. [medium] One `polycheck setup` composing doctor+install+init.
  9. [medium] Remediation plan from the fix hints already in the data.
  10. [medium] Suppression expiry so the rating cannot rot.
  Review artifacts: /tmp/kilo/self-review2/review/20261222-195815.json
  (copy into the project's review history when Philip is back, or keep
  as-is — the repo's own review lane has none for this round).

### Vacation-run status (2026-12-22, ~20:00 — updated ~20:45)
Phases 1+2 (monorepo deep tools, runtime URL workflow), Phase 3
(OpenRouter review round 1 + fixes), Phase 4 (self-scan 84/B → 100/A
with the documented triage baseline) and the small backlog (all four
items) SHIPPED. 671 tests green, ruff + mypy clean, scb erosion-clean.
~35 commits on dev/runtime-lane, all pushed. qwen4-local UNLOADED per
Philip's order; all LLM work ran via OpenRouter. NO tag, NO publish,
ionic-vue-new untouched, no pipx reinstall. The cron wakeup continues
the loop every 2h.

Reviewed-backlog progress (wakeup 1, ~20:45):

- item 3 DONE: behavioral tests for the score caps — the flagship
  any-finding case (1000 LOW on 500k LOC: density rounds to 100, the
  cap holds 99), the score floor (0/D), and the cap ORDER (triviality
  must never raise a severity-capped score).
- item 7 DONE: the empty languages/ package dropped (only a docstring
  describing submodules that never materialized; nothing imported it).
- LESSON: chained `cmd && cmd | tail` gates let a ruff failure slip
  into a commit (the duplicate test name, fixed 82a35aa). Run gates as
  SEPARATE tool calls from now on, never chained after a pipe.
- item 8 DONE (wakeup 2, 21:35): `polycheck setup <path>` — the
  doctor's readiness summary, the missing analyzers' install commands
  printed as next steps (never executed), then the project-scope init
  writes. The consent split holds by construction and a guard test
  asserts setup never invokes pipx/pip/npm. Live-smoked on a probe
  repo (33/37 ready, 4 install hints, plan applied).
- item 6 DONE (wakeup 3, ~23:50): per-lane history retention —
  prune_history(report_dir, keep) trims static + runtime lanes
  independently by their own newest-first order (a runtime attempt
  never eats a static slot), deleting snapshot JSONs, per-scan page
  dirs, and index entries; keep < 1 disables. Wired into every scan
  (history.keep in .polycheck.yml, default 50, dim note when pruned).
  Field case: 8.1 MB after 9 deep scans.
- item 5 DONE (wakeup 4, ~01:45): runtime lane stop control — the
  findings lane's Stop had no runtime twin; the runtime page now
  POSTs /api/stop with the polling job's id while a job runs (crit
  color, hidden when idle). Endpoint semantics were already tested;
  678 tests green.
- item 9 DONE (wakeup 5, ~03:40): the remediation plan on the
  findings dashboard — one copybar button ("Copy remediation plan")
  turning the findings' own fix commands into a deduplicated,
  severity-ordered checklist with finding counts; the snapshot rows
  now carry fixable/fix_command so the plan builds from the
  dashboard's own data source.
- LAST reviewed-backlog item: 10 (suppression expiry — design note
  written below, decision open). Items 1/2/4 still need Philip.

### Review round 3 (wakeup 14, ~22:35): score 96, 12 suggestions, 0 bugs
Validation 2 confirmed / 0 rejected / 9 uncertain — up from round 2's
93. NO bugs surfaced again; the confirmed items are feature/scoping:

- [confirmed] Group EVERY audit tool's advisories, not just npm-audit
  (pip-audit/cargo-audit need per-tool message parsers before the
  grouped view generalizes — backlog).
- [confirmed] Extract the shared page chrome out of dashboard.py
  (== the round-2 structural item; Philip's call).
- ALREADY SHIPPED, reviewer missed it: the advertised-count
  consistency test (round-2 item) and the rating caps' direct
  boundary tests (this week's score-cap suite).
- Backlog additions: review-bundle per-file content cap; rating
  ratchet in CI; setup/install front-door merge; docs_stake signal
  sharpening; agent templates out of `workflows/__init__.py` (271 lines,
  stable content — deliberate non-churn for now); MCP tool surface
  vs doctor reconciliation. Round-3 artifacts archived into
  the project's review/ lane (note: copied files carry no index
  entry — save_review builds it; a reindex path is a small gap).

### Daily loop closed (wakeup 8, ~09:40): scan 8 = 100/A
The loop worked exactly as designed and caught its own operator: scan
7 (05:27) measured 93/A because the wakeups' feature commits added
untriaged findings — including 3 markdownlint findings in THIS log's
own prose (bare `<main>`, bare `_run_error_`, a bare URL). Fixed with code
spans, the remaining untriaged set re-baselined (same documented
granularity verdict), scan 8 confirms 100/A. The new features are now
documented: `polycheck setup` + `history.keep` in DOCS.md's command
reference, setup in README's quickstart. MD060 pre-existing table
findings verified untouched.

### Visual UI pass + a live product bug (wakeup 9, ~11:45)
The §6 discipline earned its keep: the Playwright pass over the served
pages found a REAL bug the tests missed — a full static scan's runtime
card embedded the WHOLE findings list (~90 coverage LOW rows) under a
"Lighthouse ok · 2 findings" header. `_runtime_finding_rows` filters
to RUNTIME_TOOLS now (test-first), the GUI was restarted, and the
fixed page was re-verified live: the runtime lane's history now reads
as the a11y story it is (the HIGH select-name and the landmark
MEDIUMs appear in the Dec 21-22 cards and are GONE from Dec 23 —
the dogfooding narrative visible in the product). The findings
dashboard's visual pass: main landmark, rating ring, severity counts,
honest Disk 89% in the System card, cspell message wraps cleanly.
The diff-mode PR gate against the baseline reports 0 new findings.
680 tests green.

### Wakeup 10 (~13:45): the index's own axe LOWs fixed
The projects index gets an h1 (the wordmark, margin-reset) and a
header landmark — the last two axe findings on our own generated
pages. 681 tests green, pushed. QUEUE STATE: every reviewed-backlog
item is now shipped or design-gated (item 10) or Philip-gated
(items 1/2/4). The remaining wakeups run as verification cycles:
the daily deep scan (next due tomorrow), triage of new findings, and
the baseline dance.

### Wakeup 19 (~07:45): a lesson about WHICH lint config is the truth
The morning MD050 catch was real and fixed — but the MD032/MD004
"sweep" that followed chased rules the project DELIBERATELY MUTES
(the markdownlint adapter's base config mutes MD013/MD007/MD004/
MD060/MD022/MD031/MD032 as LOW noise; a repo config overrides). My
ad-hoc /tmp config muted only MD013, so I fought 133 findings the
project does not count. With the adapter's actual base config:
DEVELOPMENT.md is 0-issue clean. The sweep commits are harmless churn
(their list-dash conversions are valid), but the lesson is logged:
always verify against the ADAPTER's base config, not an ad-hoc one.

### Wakeup 29 (~07:30): the pre-run refresh's first live run — clean
Scan 15 (96/A, 2 new / 1 fixed): the morning scan exercised the
artifact-refresh path live for the first time — and axe-core reported
no-findings (0) for the FIRST time ever: the projects index passes the
full a11y audit with the h1/header fix and the refreshed artifact.
Lighthouse keeps only the honest performance facts (FID 230ms, 13 KiB,
the network-tree insight — inherent to the single-file embed). The
staleness era is over in every dimension: no manual regeneration, no
stale findings, the product audits the UI it ships.

### Wakeup 113 (~07:35): day 7's morning scan — one week full
Scan 22: 96/A (1 new / 0 fixed — the shifted documented class, 0
MEDIUM+). Re-baselined. SEVEN DAYS in the loop, zero real findings —
the full vacation week at equilibrium. The handoff file is current,
everything pushed, Philip's open items are exactly the three he
decides on.

### Wakeup 101 (~07:35): day 6's morning scan
Scan 21: 96/A (1 new / 0 fixed — the shifted documented class, 0
MEDIUM+). Re-baselined. Six days, zero real findings.

### Wakeup 89 (~07:35): day 5's morning scan
Scan 20: 96/A (2 new / 2 fixed — the shifted documented class, 0
MEDIUM+). Re-baselined. Five days, zero real findings.

### Wakeup 77 (~07:35): day 4's morning scan
Scan 19: 96/A (3 new / 2 fixed — the shifted documented class, 0
MEDIUM+). Re-baselined. Four days, zero real findings.

### Wakeup 65 (~07:35): day 3's morning scan
Scan 18: 96/A (3 new / 2 fixed — the shifted documented class, 0
MEDIUM+). Re-baselined. Three days, zero real findings.

### Wakeup 53 (~07:35): day 2's morning scan
Scan 17: 96/A (2 new / 0 fixed — the cspell LOW class from the log
prose). Re-baselined. Two days in, the equilibrium holds without a
single real finding.

### Wakeup 41 (~07:35): the daily loop's morning scan
Scan 16: 96/A (3 new / 2 fixed — the shifted documented class, 0
MEDIUM+). Re-baselined. The equilibrium holds into the second day.

### Wakeup 30 (~09:35): the routine dance
Scan 15's 2 content-new rows triaged: the cspell LOW prose tail (the
documented deferred class) — re-baselined, nothing real. The loop's
steady state holds.

### Wakeup 26 (~23:35): equilibrium confirmed
Scan 14: 96/A (3 new / 1 fixed — the cspell LOW rows from the log
prose, the documented deferred class). The loop is in equilibrium:
scan, triage the few real ones, re-baseline the documented class,
push. No code changes needed; the queue stays Philip-gated.

### Wakeup 24 (~19:40): the tail re-baselined
The routine line-shift findings from scan 13 re-baselined (same
documented granularity verdict — 2-instance 3-6-line idioms); the
next scan measures the clean state. Environment: disk stable at 94%
(55G free, no growth from this loop's side), RAM healthy, retention
at 13/50 snapshots.

### Wakeup 23 (~17:45): the staleness fix VERIFIED live
Scan 13 (16:26): the runtime lane shows only the honest remainder —
page-has-heading-one and region are GONE without any manual
regeneration (the pre-run refresh did it), select-name was already
gone. The remaining findings are the true performance facts of a
4294-findings dashboard page (max-potential-fid 210ms LOW, 13 KiB
document latency LOW, the network-tree MEDIUM insight — inherent to
the single-file design). The staleness cycle is proven dead. 94/A
with the routine line-shift dance baselined at the next cycle.

### Wakeup 22 (~13:45): the audit-artifact staleness fixed at the root
Scan 12 (94/A) still showed the index a11y findings — the artifact
again predated the generator fix (I had regenerated by hand after the
aria-labels but not after the h1/header commit). Root-caused instead
of hand-patched: _refresh_runtime_audit_artifacts(repo) regenerates an
EXISTING repo-root index.html with the current generator before the
tool run — never creates (a hand-made root page is not polycheck's),
never deletes (indistinguishable from a real landing page), only when
a web-app surface exists. Wired into the run command. 688 tests green.

### Wakeup 20 (~09:45): the confirmed round-3 item shipped
The grouped dependency view covers ALL audit tools now (npm-audit,
pip-audit, cargo-audit — one message shape, AUDIT_TOOLS in finding.py,
a shape guard so messages without a range segment skip instead of
becoming garbage keys; the ruff row in the test proves non-audit tools
stay ungrouped). Round 3's confirmed list is now fully handled:
audit-tool grouping SHIPPED, page-chrome split stays Philip's call.
686 tests green. LESSON (again): backticks in commit messages die in
bash — one pushed commit message lost a phrase (190b394, cosmetic,
no force-push).

### Wakeup 17 (~03:45): the loop's third cycle
Scan 10: 96/A (15 new / 8 fixed). Triage: the suppression-expiry edit
pushed apply_suppressions over the scb threshold — the entry
classification is `_active_entries()` now (complexity clean). The
log's `workflows/__init__.py` mention gets code spans (the MD050s).
cspell.json evaluated and DEFERRED: top-25 unknown words cover only
34% of 3363 findings — honest curation is a real task, the LOW tail
is baselined, and a half-config would be sprawl. The next morning
scan confirms the fixes.

### Wakeup 16 (~01:30): two more round-3 items verified already-shipped
The reviewer's "cap per-file content in the review bundle" — the
bundle already caps EACH file at _FILE_CAP and the whole bundle at the
char budget (review.py, truncated-marker included). Second verified
shipped item this round. Daily deep scan launched (covers the review
lane orphan fix + docs).

### Wakeup 15 (~00:30): the review lane self-heals
The MCP-surface reconciliation (round 3) checked out clean — DOCS
lists exactly the 3 real tools, one readiness() source for CLI and
MCP, no drift. The review-lane reindex gap is closed instead:
load_reviews merges review/*.json the index does not list (D1 — a
hand-copied artifact or a crashed save can never silently vanish);
save_review reads the RAW index so the just-written file cannot merge
back as an orphan (the test's triple-m assertion caught that exact
interaction). The round-2/3 artifacts now surface on the polycheck
project's own review page. 685 tests green.

### Wakeup 13 (~19:45): the daily loop's second cycle closed
Scan 9 measured 94/A (24 new / 5 fixed — the day's commits). Triage:
2 real catches fixed (the expired-note loop I wrote twice during the
suppression wiring — a genuine copy-paste dup; the item-10 doc line's
bare underscores/element), the line-shifted granularity tail
re-baselined. The loop keeps earning its keep: it finds the operator's
own slop every cycle.

### Wakeup 11 (~15:45): item 10 SHIPPED — the reviewed backlog is complete
The recommended design (option 2, per-entry date suffix) is
implemented test-first: `suppress: ["S1172@cli.py@2026-07-01"]` —
undated entries stay permanent verdicts, a dated entry is a DEFERMENT
that re-opens the finding after its date, and the runner prints a dim
re-triage note (expired_suppressions()) so nothing goes silent. The
parse error mode is benign (an unparsable suffix stays permanent).
DOCS.md documents the syntax. 684 tests green. The REVIEW ROUND 2
BACKLOG IS NOW FULLY SHIPPED (items 3,5,6,7,8,9,10) — items 1/2/4
remain Philip's calls on the two big structural refactors.

### Design note (original): suppression expiry (review item 10)

The concern is real: a suppression that was right once hides new
occurrences of the same pattern forever, so the rating can rot behind
it. Three candidate mechanisms, in increasing invasiveness:

1. **Global expiry date** (`.polycheck.yml`: `suppress_until: 2026-07-01`):
   one knob, one line of code — but all-or-nothing: every suppression
   re-opens at once, including the documented matcher-granularity ones
   that are PERMANENT verdicts, not temporary deferments. Wrong tool
   for the two different kinds of suppressions.
2. **Per-entry suffix** (`suppress: ["S1172@cli.py@2026-07-01"]`): the
   last @-segment parsed as a date when it looks like one. Compact,
   backwards-compatible (entries without a suffix never expire), and
   the syntax error mode is benign (an undated suffix stays permanent).
   Expired entries: the suppression is NOT applied, the finding counts
   again, and the runner prints a dim note
   ("suppression expired: `S1172@cli.py` — re-triage or renew").
3. **A sidecar JSON** (`polycheck-suppressions.json` with until/reason
   per entry): structured, but a SECOND triage surface next to
   .polycheck.yml — the file the docs already teach.

Recommendation: option 2, plus the dashboard's suppression view (if
any) showing expiry dates. The distinction that matters: PERMANENT
verdicts (matcher granularity, designed fixtures — no suffix) vs
DEFERMENTS (until a fix lands or a date passes — suffix). What this
needs from Philip: agreement that the two-kind split is the right
model, and whether the suffix syntax reads well enough in the yml.

- NEED PHILIP: items 1 (dashboard resources split) and 2 (cli package
  split) — the two big structural refactors; item 4 (triage
  affordance) is a UX decision worth his input too.

--- (the original handoff plan follows; Phases 1+2 shipped above) ---

Field validation today: ionic-vue-new (production repo, READ-ONLY for
us — another agent owns the fixes; our triage report for them:
/home/phhofm/polycheck-projects/ionic-vue-new/triage-report-2026-12-22.md).
Three scans ran; the improvement list below comes from that + the
polycheck self-scan (85/B, 4.1k findings untriaged).

### Phase 1 (SHIPPED 47c3390) — was: Monorepo discovery for coverage/lighthouse/axe-core
The deep profile ran WITHOUT its four signature tools on ionic-vue
(only lychee ran): coverage checks tests/ + tool.pytest at the repo
root; lighthouse/axe via is_web_app at the root — ionic's test suite
and web app live in client/. Fix test-first with the
discover_subpackages pattern (see the eslint adapter fix in
base.py/tools/eslint.py as the template): applicability per
subpackage AND execution per subpackage (coverage runs the package's
own test command). Acceptance: a deep scan of ionic-vue-new includes
coverage + lighthouse/axe rows (or honest not-applicable with reasons).

### Phase 2 (SHIPPED e0b742e/0fb0a57/789ae16) — was: Runtime URL workflow
Two field sources: lighthouse/axe need a SERVED app; a static build
has no URL (field quote: "no runtime tool run when i scan with runtime
tools"). Design sketch: the runtime lane takes a per-project app URL
(persisted in the report dir, editable in the UI) or serves the build
dir itself; the Run buttons target that URL. Also improve the
not-applicable reason to say exactly what is missing.

### Phase 3 — LLM review on polycheck itself
Run the dive against THIS repo, triage findings against the code
(verify before fixing — the qwen round had 2 of 4 false positives),
fix the real ones test-first. UPDATE: per Philip's vacation order,
reviews run via OPENROUTER (qwen4-35b-a3b remote), not the local
server — the GPU goes to the other agent's training run.

### Phase 4 — Deep self-scan with triage/fix iterations until the score
is appropriately high
The own repo sits at 85/B with 4.1k untriaged findings: baseline the
LOW tail (cspell/markdownlint noise), fix the real CRIT/HIGH/MEDIUM
iteratively (the daily loop: scan → triage → fix → rescan), target
"appropriately high" (A-range) — not a vanity 100.

### Smaller backlog
gitleaks .gitleaksignore hint; dashboard-side grouped dependency view
(markdown has it); dead review JS/CSS cleanup on the findings
dashboard; Python floor check (py3.10 target — ruff already flags
3.12-only syntax).

### Don'ts
No tag/publish without Philip's explicit go. ionic-vue-new: read-only.
No pipx reinstall without explicit request. The concentration
diagnostics (polycheck/diagnostics.py) and the fixed-state semantics
(net progress) are new — keep their tests green.

## Session: history.py module split + backlog features (2026-12-21, afternoon)

State: dev/runtime-lane, local commits 9eedb6c (split) + 616be2c
(features). 584 tests green, ruff/mypy clean. NOT pushed, NOT tagged —
0.3.48 RC tag/publish still waits for Philip's explicit go; these two
commits ride on top of the RC and would ship with the next version.

**Module split (commit 9eedb6c).** history.py was 2412 lines / 55
top-level defs; three review rounds demanded the split. New shape:
history.py 418 (snapshots, index, deltas, workflow state, ingest),
scoring.py 128 (the documented formula — weights, severity cap,
any-finding cap 99, triviality cap, plus SEV_ORDER/SEV_SHORT),
dashboard.py 1490 (findings dashboard, runtime lane, projects index,
shared System card source, _esc/_js), review_page.py 430 (review.html
template, cards, teaser). Import graph acyclic: scoring → history →
dashboard → review_page; RUNTIME_TOOLS moved INTO history (snapshot
lane detection needs it without a dashboard import). cli/dashserver/
test imports updated to the real homes; no compat shim. Evidence: all
four rendered pages byte-identical old vs new under frozen time
(frozen-datetime + fixed repo_path, sha256 diff — the first comparison
showed only env artifacts: tmpdir path and src/ LOC, which changed
because the src tree itself changed mid-comparison). tests/
test_module_split.py guards the homes, the thin history.py (<700
lines), the documented scoring docstring, and pins the formula
behaviorally (CRIT→49, LOW-only→99, clean→100, no-LOC→None). Pre-
existing dead code found, NOT deleted: _review_teaser (no caller) and
_REVIEW_CATEGORIES (unused) — both live in review_page.py now.

**Baseline flag parity (commit 616be2c).** The backlog's "baseline
--profile bug": baseline ignored profiles entirely, so a baseline from
the default plan skewed every pr/deep diff run. Now baseline accepts
--profile and --install like run, resolves through the same
resolve_profile, runs the SAME tool plan (run_with_coverage) — but
deliberately does NOT apply change scoping or the gate (a baseline is
the accepted state, breadth over the plan; a pr-scoped baseline would
let old unchanged-file debt resurface as "new"). save_baseline records
the profile (backward-compatible field); run --diff prints a warning
when the baseline's profile differs from the run's, with the exact
re-baseline command. Old baselines (no field) behave as "default".

**polycheck trend (commit 616be2c).** New CLI command reading
scan-index.json: one rich table row per scan (oldest first: #, when,
profile, score, total, new, fixed) + a latest-state line. Exit 1 with
an honest message when there is no history.

**polycheck diff --since `<ref>` (commit 616be2c).** New CLI command:
scans the repo NOW and at the given git tag/branch/commit (temporary
detached worktree, removed in finally), both with the same tool plan,
and reports the delta with the location-tolerant content identity
(history's _content_key — a refactor between tag and now doesn't
masquerade as churn). Lists the new findings (cap 20), exit code
follows the gate over the NEW findings only (CI-ready); unknown ref or
non-git repo → exit 2 with the reason. Hermetic tests seed a real git
repo with a stub tool keyed to file existence (new.py/gone.py).

Verdict: ACCEPTED — all three shipped test-first; the frozen-time
page diff is the evidence pattern to reuse for future pure refactors.

## Backlog: modern-web-guidance legacy-scan adapter (2026-12-01, REJECTED — spiked)

googlechrome/modern-web-guidance ships `legacy-scan .` — spiked
2026-12-01: it scanned 2 seeded files (52 active rules, 38 guides,
--json) and returned 0 findings on textbook legacy patterns — JS
(var, document.write, innerHTML, eval, setInterval) and CSS
(-webkit- prefixes, float layouts, px media queries, centering hacks).
A fleet verifier must catch its own seeded defects deterministically;
this tool cannot — adapter REJECTED. The tool's real value stays in
`search`/`retrieve` (277 guides), which the vibecode skill references
since v2.26.

## Backlog: self-findings triage + test-quality verifier (2026-11-30, user-authorized)

From the 0.3.24 deep self-scan (sonarless verified complete against the
server: 25 = 25) and Philip's test-pattern question:

1. **Self-findings fixes (the dogfood iteration):** scb-check
   duplicate-structure x45 + cyclomatic-erosion x39 and sonarless
   S3776 x15 / S3358 x2 in our own code — fix real, suppress-with-
   reason only proven false positives; then `polycheck baseline .` so
   later runs judge only new findings. Quick wins first: deptry DEP001
   x1 (unused dependency), zizmor known-vulnerable-actions x1 (bump
   the pinned action), markdownlint MD025 x2 / MD005 x1 (headings).
   markdownlint style ~399 LOW stays visible, never gate.
2. **Test-quality verifier (assertion-less tests):** Philip's point —
   tests that neutralize slop-checks. A test with zero assertions
   looks clean to every analyzer we run. Seed a test-defect in the
   verify suite (an assertion-less test that "passes") and flag
   assertion-less test functions deterministically (ast-based, per
   pytest function: zero assert/pytest.raises/expected-failure marks
   → MEDIUM). Also covers duplicate test bodies via scb-check's
   existing duplication (tests are scanned — deep scan flagged 29
   scb-check findings inside tests/, no analyzer excludes tests).
3. Truncation/async audit (2026-11-30): clean — sonarless was the only
   async/indexed analyzer (fixed in 0.3.26); every other adapter is
   run-to-completion; the only caps are error-detail excerpts and the
   report's display examples.

## Backlog: scb-rule porting — make every language as strong as Python (2026-12-18, analyzed)

The scb-check 197 rules are **ast-grep YAML** (same format as our own
ts-slop/tiger-style packs) in
`scb_check/resources/slop_rules/*.yaml` — 8 families, all
`language: python`. Porting is mechanical per rule, but NOT 1:1: the
value is in the families native linters do NOT cover — the LLM
over-defensive/verbosity slop signatures:

| family | rules | slop-unique? | native overlap |
|---|---|---|---|
| conditionals (verbose if/elif/else ladders, guard chains) | 46 | **yes — port first** | eslint has some |
| defensive (isinstance-guard-heavy, try-soup, sentinel returns) | 26 | **yes — the core** | none |
| loops_and_comprehensions (manual sum/count/find loops, append-in-loop) | 35 | **yes** | partial |
| dict_patterns (get-default chains, verbose key iteration) | 29 | **yes** | partial |
| misc (except-pass, banner comments, identity wrappers) | 23 | partial | flake8 |
| boolean_and_comparison | 16 | low | eslint/ruff/clippy cover |
| type_conversions | 16 | low | flake8/eslint cover |
| type_annotations (typing imports, Any) | 6 | python-only | skip |

Plan, one batch per iteration (each batch: port → live-probe per
language → seeded verifier):
1. **TS/JS batch A: SHIPPED 2026-12-18** — 9 pattern classes × ts+js = 18
   rules appended to ts-slop (29 total): bool-comparison, pointless-bool-cast
   (`if (Boolean(x))` needs the `{ $$$B }` body in the pattern — bare
   `if (...)` never matches), redundant-bool-ternary, ternary-same-value
   (metavariable unification across branches works), if-pass-else-action,
   catch-sentinel-return (swallow-and-sentinel), bare-reraise,
   unnecessary-lambda, and the scb `boolean-return-if-else` was NOT ported
   (ts-if-bool-return already covers it — porting 1:1 would double-flag).
   Live-probed on a 9-defect fixture: 18/18 expected findings; seeded
   verifier unchanged (ts-slop 3); polycheck self-scan clean.
2. **TS/JS batch B — defensive family** (source:
   `slop_rules/defensive.yaml`, 26 rules; port the expressible ~10):
   `multi-none-or-chain` (≥3-link null-check chains), `none-continue-in-
   loop`, `parse-and-fallback-exception` (try { parse } catch { default }),
   `wrap-raise-fstring` (catch → wrap-and-rethrow), `sentinel-fallback-
   function` (whole-body try/except → default), `return-none-guard-
   ladder`. COUNTING rules (3+ isinstance guards, 2+ catch blocks per
   function) need correlation the pattern language cannot express —
   decide at implementation: adapter post-processing or skip in v1.
3. **TS/JS batch C — conditionals + loops + dicts** (source:
   conditionals.yaml 46 / loops.yaml 35 / dict_patterns.yaml 29; port
   ~15): `consecutive-if-same-variable` (same-var unification across
   two ifs), `repeated-if-continue` (`if (a) continue; if (b) continue`
   → `if (a || b) continue`), `manual-min-max` (→ Math.max),
   `duplicate-wrapper-assign-branches` (`x = f(a) else x = f(b)` →
   `x = f(c ? a : b)`), `conditional-same-target-append/extend/subscript`
   (same target in both branches), manual counter/sum loops,
   `for (const k in Object.keys(o))` → `for (const k in o)`,
   `membership-test-list-literal` ([a,b,c].includes in a loop → Set).
4. **Java batch** — PMD categories first (design.xml covers several
   verbosity rules; the deprecated-ref warning needs a pinned PMD
   version or ruleset workaround), ast-grep java for: empty else after
   return/throw, System.out.println debugging (NEW rule — classic LLM
   slop signature, missing today), boolean-return ladders.
5. **Go/Rust minimal** — clippy (needless_return, if_same_then_else,
   manual_map, ...) and golangci-lint already cover most verbosity
   rules; port only the defensive slop signatures they lack (~5 each),
   e.g. Go panic() in library paths, Rust expect-without-context.
6. **Batch discipline** (learned in batch A): bare `if (...)` patterns
   never match — include the body `{ $$$B }`; check the existing rule
   set for coverage BEFORE porting (scb's boolean-return-if-else
   collided with our if-bool-return — 1:1 porting double-flags);
   live-probe a per-rule fixture; re-derive the seeded expected count
   (sloppy.ts may trip new rules).
7. Dashboard/browser tests: API-level tests exist; NO automated browser
   tests today. Add pytest-playwright smoke suite (load, filter chips,
   row detail, rescan disable) — verified manually via Playwright MCP
   2026-12-18 (all green, evidence in session).

## Experiment: LLM review A/B — OpenRouter, identical bundle (2026-12-18)

Hypothesis: the review lane's quality varies by model; a cheap local MoE
may close most of the gap to a frontier API model.
Metric: same 105k-char bundle of polycheck itself, same prompt, one model
variable. Spot-verified findings against the code afterwards.
Setup: OpenRouter, temp per vendor spec (inkling 1.0, qwen4 1.0 thinking,
deepseek 0.2). Runs: inkling-2-mini 8 suggestions/26s, qwen4-35b-a3b
11/31s, deepseek-v4.1-flash-1214 10/28s — all parsed clean.
Result: ALL THREE independently found the three real top issues
(history.py split at 1634 lines, duplicated triage prompt cli.py:919 vs
history.py:614, shared scan-finalization pipeline). Qwen4-35B-A3B most
specific and most novel (duck-typed ToolResult shapes, double
load_index per snapshot — both verified real). DeepSeek close second,
slightly more generic. Inkling 2 Mini strong-for-size, thinnest list.
Verdict: ACCEPTED as direction — Qwen4-35B-A3B is the local candidate
(Phase B: llama.cpp UD-Q4_K_XL on the SSD, same bundle locally vs API
to measure the local-vs-API gap). Nemotron Bolt 74B-A9B is NOT served
on OpenRouter (local-only test later if wanted).

## Experiment: LOCAL Qwen4-35B-A3B vs API — same bundle (2026-12-18)

Setup: UD-Q4_K_XL (36.2 GB, SHA-verified) on the SSD; llama-server
b13171, 64k ctx, KV q8_0, -ngl 99 + exps=CPU (attention on the 12 GB
GPU, experts in RAM). Same 105k bundle, temp 0.7 (non-thinking spec).
Result: 11 suggestions, parsed clean, 803 s INCLUDING the full 29k
cold prefill (1578 out tokens ≈ 15 tok/s decode; warm slot cache
skips the prefill next run). Zero literal overlap with the API run of
the same model — but identical theme coverage, and the local run was
MORE file-specific (named cli.py/mcp_server.py as the duplication
sites). Lessons: (1) HF snapshot_download hung twice at finalize —
recovered by verifying the .incomplete blob against the LFS sha256
and finalizing manually, then a broken hand-made symlink (4 ups
instead of 3) made the unsloth server resolver truncate the blob to
0 — plain-dir download via curl -C - is the robust path; (2) the
stock unsloth prebuilt was too old for qwen4 (unknown pre-tokenizer),
`unsloth studio update` fixed it; (3) thinking mode burned 25 min —
disabled via chat_template_kwargs enable_thinking=false.
Verdict: ACCEPTED — local Qwen4-35B-A3B delivers API-class review
quality on this hardware. OpenRouter stays for frontier anchoring
(DeepSeek V4.1 Flash 1214) and pre-screening.

## Feature + experiment: map-then-dive review (2026-12-18)

Built: `review_dive.py` — read_file agent loop (sandboxed to the repo,
24k/file cap, 150k total budget, 40 turns, progress JSON per step for
the dashboard live view), local server auto-start/stop in the review
CLI (--dive; never kills a server it didn't start), dashboard deep-dive
checkbox + live progress (phase, current, files read, coverage bar).
539 tests green; live dive against the local qwen4: 5 turns, 10 files,
150k chars, 959 s, 8 suggestions parsed clean.
Quality signal: findings the bundle mode could NOT make — README java
tool entry duplicated/miscounted, timestamp-collision helper duplicated
between history.py and review.py (cross-file insight; real, created
today), ~100-line triage prompt in mcp_server.py → move to a resource,
stale DOCS runtime note, _LAST_RUN module state. The dive critiqued
today's own code (review.py/review_dive.py relationship) — honest.
Verdict: ACCEPTED as the default review lane for local runs; bundle
mode stays for API/frontier anchoring. Next: apply the dive's quick
fixes (docs row, timestamp dedup), then map-then-dive over the whole
repo in chunks.

## Experiment: prompt ablation v1 vs v2 — one run, all dimensions (2026-12-19)

Hypothesis: a unified prompt (v2: sharpened ux-flows tracing + product
ideas as its own category) adds the UX and product dimensions to a
single dive run WITHOUT losing the core quality findings.
Setup: same repo state, same local qwen4 (UD-Q4_K_XL, ctx now 131072),
temp 0.7, no thinking; prompt_override ablation in review_dive.py.
Result: v1 10 suggestions (architecture/consolidation/docs only, all
medium/low); v2 13 suggestions — same core findings PLUS 2 ux-flow
findings ("rescan gives no progress feedback until completion" — the
exact class we fixed from the user's confusion today; "MCP guided tool
silently swallows install failures" — plausible, needs a look) and 2
grounded product ideas ("polycheck fix for auto-fixable findings",
"GitHub Actions annotation reporter"). v2 was also more decisive:
2 turns/4 files vs v1's meandering.
Infrastructure lessons en route: dives hit the 65536 ctx ceiling
(HTTP 400) → ctx raised to 131072 + max_prompt_chars guard forces the
final answer before the wall; a transient 503 during model load
poisoned a dive → per-turn retry (3x, 10s) before forced final; the
real decode rate is ~6.2 tok/s (CPU experts), warm dive ~13 min.
Verdict: ACCEPTED — v2 prompt is the default; the category list gains
"simplification|product". UX verdict stands: code-visible UX gaps are
findable with the right prompt; lived experience remains the human's.

## Experiment: E3 bundle ablation v2 vs v3 via OpenRouter + repo research (2026-12-21)

E3 (bundle ablation, OpenRouter qwen4-35b-a3b, same repo state, dive
prompt v2): v2-arm explored 4 files (2 turns) → 13 suggestions;
v3-arm read ZERO files — the signature+metadata map replaced
exploration entirely → 14 suggestions. Both arms' findings are
grounded (history split, triage prompt, README java row); zero title
overlap again (LLM variance); ux + product findings present in both
arms. Verdict: the signatures+metadata layer carries enough signal
that file reads become OPTIONAL for a first-pass review; v3 bundle
stays default. Speed note: OpenRouter arms ran in ~9-10 s per dive
(provider prompt caching) — dev testing goes via OpenRouter (user
approved: polycheck code is not secret), local runs for private repos
(TURN_TIMEOUT raised to 900 s: a cold 30k prefill at ~50 tok/s beats
the old 300 s, and unsloth padding defeats short timeouts).

Repo research (user's scored list) — steal-list:

- alibaba/open-code-review (ocr scan): language/directory-based
  batching for whole-repo, 60-round tool budget, summarization between
  phases, six-layer false-positive defense (precision over recall —
  matches our philosophy). → E5: OCR-style chunked batches vs our dive.
- xronocode/smart-review: mode-picking + specialized passes +
  file:line evidence requirement + scripted score + lint gate.
  → steal: evidence requirement (cite file:line) + scripted score for
  LLM suggestions.
- Airwhale/local-gemini-code-review: multi-model consensus panels +
  eval harness. → E4: consensus panel via OpenRouter (qwen4 + inkling,
  intersect findings) — cheap, tests precision gain.
- jordanhubbard/ai-code-reviewer: hierarchical directory → file →
  function passes; persona; auto-fix+commit (rejected: contradicts
  our no-auto-commit philosophy).
- PurCL/RepoAudit: LLMSCAN + validator to reduce hallucinations →
  validation pass over dive suggestions (second short LLM pass
  checking each suggestion against the cited file).
- nilenso RAG indexing; LongCodeZip perplexity ranking (our local
  qwen4 could be the scorer); Repofuse dependency graph → v4 notes.
Open question resolved: E3 arms via OpenRouter ran in seconds —
provider prompt caching; NOT a measurement error (4 tool calls =
parallel tool_calls in one turn).

## Experiment: E4 consensus panel + E5 specialized parallel lanes (2026-12-21)

User's Kilo-Code observation validated: parallel SPECIALIZED review
lanes (one lane per focus, merged report) — the polycheck adapter-fleet
pattern applied to LLM review. Both via OpenRouter (bundle mode,
single-shot; ~15-40 s per lane).

E4 consensus panel (qwen4 + inkling, same bundle): consensus=0 —
ZERO fuzzy title overlap; the models are complementary (13+15=28
distinct findings), not convergent. Title-matching is too naive for a
precision filter; semantic matching (embeddings or a judge LLM pass)
would be needed. Panel verdict: breadth, not precision.

E5 specialized lanes (3 focused prompts, qwen4): 58 suggestions —
the densest, most actionable output of the whole review program.
Spot-verified: "baseline ignores --profile" is a REAL bug (Runner
without profile → default-scope baseline vs deep run --diff =
mismatched fingerprints); "layering inversion history→runner" real
(BASELINE_FILENAME/load_baseline import); "no way to cancel a running
scan from the GUI" partially wrong (slstop exists in the scan live
panel — discoverability issue, not absence). Also one hallucination:
"dashserver HTTP surface never exercised end-to-end" (test_dashserver
e2e exists) — lanes need the RepoAudit-style validation pass.
New verified backlog items: unknown --severity/--tool fail open
(plausible, needs check), doctor exits 0 with missing analyzers,
findings have fixable/fix_command but no fixer, missing-analyzer
warnings arrive only after the scan, history unbounded retention,
GUI ports hardcoded, first-run fails by default.
Verdict: ACCEPTED — specialized parallel lanes are the best review
mode found (coverage per dimension, wall-time = single dive on
OpenRouter; locally feasible via llama-server's 4 slots, each lane
slower from shared compute). The Kilo/polycheck pattern transfers.

## Feature + live proof: review quality pipeline (2026-12-21)

Built: (1) evidence requirement — every suggestion must cite the file
it judges (prompt v3 division-of-labor: static analyzers' territory
explicitly excluded, LLM exclusive territory explicit); (2) stage-1
deterministic citation check against the bundle's real file list;
(3) stage-2 LLM validation pass (RepoAudit pattern — a short judge
call confirming/rejecting each suggestion against the cited content;
degrades honestly to verified=None on endpoint failure, never drops
findings); (4) scripted review score = 100 × (0.5×verified +
0.3×evidence + 0.2×category-coverage), shown per history card.

Live dive proof (OpenRouter qwen4-35b-a3b, dive, temp 1.0): 11
suggestions, evidence_ratio 1.0 (every citation names file + symbols —
including unread files via the v3 signature map: "tests/test_llm.py —
_FakeOpenAI, endpoint()"), validation confirmed 4 / uncertain 7 /
rejected 0, score 98/100. Findings match the known backlog themes
with precise anchors. 551 tests green.
Verdict: ACCEPTED — the review output is now mechanically quality-
gated; hallucinated citations are dropped before a human sees them.

## E6: the review lane was CPU-only the whole time — CUDA lib path (2026-12-21)

The "Qwen4 too slow" hypothesis (6.2 tok/s decode, warm dive ~13 min)
had a mundane root cause: the unsloth llama.cpp build ships
libggml-cuda.so, but its CUDA-13 runtime deps (libcudart.so.13,
libcublas.so.13) were never on the loader path — `--list-devices`
reported none and EVERY local inference ran pure CPU. The "12 GB
VRAM / attention on GPU" story in earlier notes was aspirational, not
real. Fix: LD_LIBRARY_PATH=/usr/local/lib/ollama/cuda_v13 (or any dir
with libcudart.so.13). The auto-start now detects and injects it
(review.local.ld_library_path overrides), guard-tested.

Measured (same prompt, 400 completion tokens, thinking disabled):
  * Qwen4-35B-A3B UD-Q4_K_XL: 6.2 tok/s (CPU-only) → **25.7 tok/s**
    with CUDA (4.1×; attention + KV on GPU ~7.5 GB, experts on CPU
    as designed). Warm dive estimate: ~13 min → ~4 min.
  * Mellum2.1-12B-A2.5B Q4_K_M (full model on GPU, 9.5 GB):
    8.1 tok/s CPU-only → **193 tok/s** (24×, 98 % GPU util).
E6's planned --n-cpu-moe/--moe-cache-mib sweep is DEFERRED: with CUDA
working, the placement flags optimize from 25.7 upward only if the
4× speedup still feels slow. VERDICT: the lib path was the fix.

Related environment repair: Qwen4 shard 2 was a dangling symlink into
the deleted HF cache (the 2026-12-21 "bf-cache cleanup" note was wrong
— the server "using the plain model dir" kept shard 2 alive only via
its open mmap handle). Both shards are now real files under
/media/phhofm/SSD/models/Qwen4-35B-A3B-UD-Q4_K_XL/ (36.2 GB total);
Mellum2.1 Q4_K_M lives at /media/phhofm/SSD/models/mellum21/ (8.07 GB).

## E7: review-model bake-off (2026-12-21, bundle mode + partial dive)

Same repo (polycheck itself), same prompt, candidates over OpenRouter
+ local. Bundle-mode results (score = scripted evidence score,
val = validation pass confirmed/rejected/uncertain):
  * qwen4-35b-a3b (remote): 10 sugg, score 98, val 2C/2R/8U — WINNER:
    specific, found 2 real bugs independently (runtime-lane delta vs
    static index — fixed with regression test; MCP tool count docs
    drift — fixed).
  * muse-glimmer-1.5: 13 sugg, score 48 — sharp (independently found
    the same delta bug + docs drift) but weak evidence discipline.
  * nemotron-3-nano-omni-30b-a3b-reasoning:free: 14 sugg, score 100,
    val 14C/1R — self-validation bias caveat (its own model judged it);
    content included already-shipped work → shallow read.
  * inkling-2-mini: 15 sugg, score 98, val 1C/14U — safe, generic.
  * nemotron-3-nano-30b-a3b: 3 sugg, val 3C/6R — weak, mostly rejected.
  * mellum2.1-12b (local, full GPU): bundle 1 sugg (a stale-state
    claim — runtime lane separation shipped hours earlier); dive read
    1 file and reported 0 suggestions. Speed spectacular (193 tok/s),
    review quality NOT competitive yet.
Method caveat (Philip's, correct): bundle ≠ dive. Remote dive re-runs
were attempted; the qwen4 remote dive limped in recovery loops
(cause unconfirmed — provider rate limits or turn timeouts) and was
stopped; nemotron/inkling dives not completed. The dive-mode quality
comparison remains OPEN.
VERDICT: Qwen4-35B-A3B stays the review model; with the CUDA fix at
25.7 tok/s the speed case for a model swap collapsed. Mellum stays a
speed reference only until its quality improves.

## Self-test: polycheck on polycheck — deep scan + dive under GRPO contention (2026-12-21)

The full session queue item 1+2: deep static self-scan (all 18
applicable tools — complete deep, 9 HIGH / 74 MED new since the
12-18 baseline; triage verdicts in .polycheck.yml + fixes in this
session's commit) and a live LLM dive (qwen4-local) — while GRPO
training held 10.4/12.3 GB VRAM at 73 % util, load average 13.8.

Dive result: completed — 12 suggestions, 5 files / 62k chars, parse_ok,
validation 5 confirmed / 7 uncertain / 0 rejected, score 100/100, in
1910 s vs the ~960 s warm-idle baseline (2× slower, did not break).
Cheap real suggestions fixed same-session: README java row duplicate
(stray misaligned line; java-slop merged into the real Java row), DOCS
runtime note claimed adapters were "on the roadmap" while the same
document ships them, review-lane docs missing from the Contents list.
Structural suggestions logged in the queue above (ScanPipeline,
--json-summary, module split, ...).

The self-test caught two REAL release blockers no static tool saw:
1. `resources/review_prompt.md` missing from package-data — the review
   lane crashed with FileNotFoundError in every pip-installed copy
   (source tree masked it). Fixed + consistency guard test.
2. Doubled f-string braces in REVIEW_PAGE_TEMPLATE shipped literally
   (`function refreshSystem() {{`) — invalid JS killed the ENTIRE
   review.html script block in the browser (form, live polling, system
   card). Regression from the history-split commit; found by reading
   the generated HTML, not by any analyzer. Fixed + template guard test.
3. Windows portability (CI 9x3 caught both; Linux never sees them):
   (a) the ast-grep rules tempfile's mkstemp fd was never closed, so
   the unlink raised WinError 32 on an open handle; (b) `_signatures`
   hardcoded `["npx", ...]` — CreateProcess cannot execute npm .cmd
   shims, now routes through the existing portable npx_command().

Verdict: ACCEPTED — dogfooding works and is worth the session; the
contention run doubles as a stress-test data point (lane degrades
gracefully under GPU/CPU contention).

## Backlog spec: score v1.2 — LOW/INFO get density weight (decided 2026-12-18, SHIPPED 0.3.46)

Question that surfaced the flaw: "a codebase with 1 million LOW findings
would still score a 99?" — TRUE under the current formula (LOW is
weight-0 in the density, so volume is invisible) and unacceptable.

**Spec:**

- weighted = CRIT×10 + HIGH×3 + MEDIUM×0.5 + **LOW×0.1 + INFO×0.05**
- keep the 99-cap (any open finding blocks 100) — the weight alone would
  still round a single LOW up to 100 in a large repo
- keep the triviality cap (<100 LOC → B) and the severity caps
- rationale: LOW findings are real quality signal (tiger-style rules ride
  in the LOW tail); the config-noise objection (cspell floods) is answered
  by the documented workflow — noise gets BASELINED, and baselined
  findings are triaged state, not open. The score measuring the
  untriaged state honestly means unbaselined noise hurts; that is the
  feature that makes you baseline.
- effect on polycheck itself: ~3156 unbaselined LOW → ~83/B until the
  LOW tail is baselined, then ~99/A. That is honest.
- update DOCS formula section + the density tests + add: 1M-LOW case must
  NOT score 99+; 1 LOW on a large repo must NOT score 100 (99-cap).

## Detection expansion — SHIPPED 0.3.46: TigerStyle pack + JS slop + skeleton tests + PMD; NEXT: runtime lane

Goal: polycheck's detection quality on par for every popular language, so
triage leads to genuinely great codebases — structure, design, simplicity,
readability.

1. **TigerStyle rule pack** (SHIPPED) — TigerBeetle's
   coding standard (docs/TIGER_STYLE.md) as polycheck's own ast-grep
   rule pack, adapter `tiger-style` on the AstGrepSlopTool base. v1
   rules per language: no-recursion (MEDIUM — TigerStyle: bounded control
   flow), compound conditions 3+ operands split into nested ifs (LOW),
   compound assertions `assert a and b` split (Python, LOW), Rust
   `.unwrap()` unhandled errors (MEDIUM — TigerStyle: all errors must be
   handled), Java empty catch + `printStackTrace`. Languages: python, ts,
   js, go, rust, java (all ast-grep built-ins).
2. **JavaScript slop coverage** (verified gap 2026-12-18: probe repo with
   identical slop patterns in .ts and .js → ts-slop flagged only .ts) —
   add `language: js` variants of the language-agnostic ts-slop rules
   (for-index, if-bool-return, double-not, empty-catch) + extend the
   adapter's is_applicable to .js/.mjs/.cjs/.jsx.
3. **Skeleton-test rules** (from the vibecode skill §3) — extend
   test-slop: `assert True` (a test that always passes), bare
   `pytest.raises(Exception)` without `match=`.
4. **Java via PMD** — new adapter, java-design/codesize categories.
   PMD publishes no per-asset checksum file → likely manual-install
   hint (verified-or-refused contract); brew installs pmd.
5. **Runtime lane** (next iterations): Lighthouse adapter (Core Web
   Vitals, JSON output, HEAVY — needs Chrome) + axe-core adapter
   (a11y, `@axe-core/cli` against a served fixture page, HEAVY).
   is_applicable = web app present (package.json with a serve/build
   script, or index.html at the root). Seeded: a page with an obvious
   LCP violation / an unlabeled button — the verifier serves it and
   expects the findings.

   **Dashboard integration (user requirement, 2026-12-18):** runtime
   analysis is a first-class dashboard step WHEN APPLICABLE — a web-app
   repo gets a Runtime section next to the Tools table: Lighthouse and
   axe-core cards, each with a Run button and the last result summary
   (Lighthouse score / a11y violation count), results recorded in scan
   history like tool rows, and the rescan flow runs them after the
   static tools. Non-web repos see nothing (no dead UI). Needs: JSON
   parsers verified against real tool output first, a served/built app
   URL (polycheck starts a static server for the fixture when none is
   configured; `.polycheck.yml` runtime section for URL/port
   overrides), and Chrome present (HEAVY lane — skipped by default
   like sonarless, surfaced in readiness/doctor).
6. **AI pentest agents** (analyzed 2026-12-18, name dropped from the
   log on Philip's call 2026-12-21 after a mixed external experience —
   22-phase DYNAMIC methodology, attack-surface mapping, exploit
   re-verification; no SAST engine inside). Extractable: the
   verify-everything philosophy + 22-phase taxonomy → security
   checklist for the LLM review lane. Optional later: a HEAVY
   runtime-security adapter.
7. **README + DOCS overhaul** (separate docs pass): 0.3.45-era quickstart,
   architecture diagram, feature table, DOCS.md current.

Already covered (verified, do not duplicate): bash → shellcheck adapter;
Dockerfile `:latest` pinning → hadolint DL3007; SQL string-building,
eval/exec, unsafe deserialization → semgrep; GH Action pinning → zizmor.

## Backlog: MEDIUM residue — 17 small dup idioms (2026-12-17, after wave 4)

Wave 4 cleared every test-layer erosion (all 14) and 30 of 33 test dups via
the conftest/parametrize route. What remains is **17 duplicate-structure
findings** (6 in src, 11 in tests) — all 2-instance blocks of 3–7 lines
where the two "instances" differ semantically (the two CLI exit-2 tests,
lychee-vs-markdownlint not-applicable bodies, ghrelease's internal
error-return pair in `_extract_binary_from_archive`, the scb-check
matcher's 3-line grain across unrelated modules). Disposition: these are
the documented floor of the structural matcher's granularity. They stay
visible (no suppression); they are only worth touching when one of the
paired files is edited anyway. Re-triaging them further is matcher-chasing,
not debt: forcing merges would couple genuinely independent tests.

## Backlog: MEDIUM fourth wave — test-layer only (2026-12-17, after wave 3)

Wave 3 (same day) cleared every src MEDIUM: all 26 cyclomatic-erosion
functions, all 31 cognitive-erosion functions (previously invisible — see
the adapter fix in the Experiments entry), and 5 of 10 src dup idioms.
What remains is **47 MEDIUM, all in `tests/`**: 33 duplicate-structure
(repeated monkeypatch/fake-run fixture idioms, dependency_cruiser x18 /
mcp_server x10 class) + 14 cyclomatic-erosion test bodies. Fix class:
conftest fixtures and parametrization — NOT suppressions. Wave 3's
starters are the model: `_FakeOut` classes replaced by
`subprocess.CompletedProcess` directly (cargo_audit/golangci_lint/
govulncheck), the crash-surfacing tests parametrized
(test_adapter_failures). Next iteration: shared conftest fixtures for the
fake-run idiom, parametrize the repeated setup/assert idioms
(test_detect x3, test_dashserver x3, test_mcp_server x3), and split the
14 over-long test bodies. Deliberate scope boundary: 2-instance 3-line
setup idioms across independent test files stay local — conftest-coupling
every 3-line setup is churn, not signal; suppress-with-reason remains
reserved for proven false positives only.

## Backlog: MEDIUM third wave — erosion + small dup idioms (2026-12-17, triaged)

After the 2026-12-17 triage round (queue item 2), 78 MEDIUM remain from the
131. Dispositions, per the no-suppress-to-zero rule — these stay visible in
every deep scan until the refactors land:

1. **26 src cyclomatic-erosion functions** — the second wave of the HIGH
   round's complexity refactors, same treatment (extract helpers, one
   iteration per cluster). Biggest: `verify_one`/`_seed_repo` (verify.py),
   `candidate_tools` (runner.py), `_handle_polycheck`/`_audit_summary`/
   `_workflow_summary`/`_next_action` (mcp_server.py), `snapshot_history`/
   `_write_dashboard`/`generate_projects_index` (history.py),
   `changed_files` (profiles.py), `iter_source_files`/`_track_sets`
   (base.py), `install_github_release` (ghrelease.py).
2. **10 src duplicate-structure idioms (3–7 lines each)** — cross-file
   adapter patterns where scb-check matches structurally similar shapes:
   exit-guard blocks (`clippy`/`golangci_lint`/`gitleaks`/`tach`/`lychee`/
   `zizmor` — each raises with a tool-specific detail line),
   `not_applicable_reason`/`is_installed` 3–4-liners (`clippy`/`coverage`/
   `eslint`/`pip_audit`), ghrelease tar-error returns, `cli._print_failures`
   ↔ `markdown_reporter._track_section`. Each fix is a shared helper whose
   indirection must earn its keep — batch them into one "adapter idiom
   consolidation" iteration with the parse_gcc_like/astgrep precedent as
   the model, not one-off squeezes.
3. **29 test duplicate-structure + 13 test erosion** — repeated
   monkeypatch/fake-run fixture idioms (dependency_cruiser x18, mcp_server
   x10). Fix class: conftest fixtures, NOT suppressions; the risk is
   coupling tests to shared fixtures, so it gets its own iteration.

## Backlog: Monorepo, Vue.js & JS/TS Coverage (2026-11-30)

User stacks to support cleanly: **Ionic/VueJS + NestJS**, **Three.js + Strapi**, and general **monorepos** with arbitrarily named subfolders (`client/` + `server/`, `frontend/` + `backend/`, etc.) without a root `package.json` / `tsconfig.json`.

Currently `detect.py` (`_detect_by_file_extension`) already walks subdirectories, so TypeScript/JavaScript is detected — **but** adapters like `TscTool` (`src/polycheck/tools/tsc.py`) and `EslintTool` (`src/polycheck/tools/eslint.py`) only check `(repo / "tsconfig.json")` or `(repo / "package.json")` at the repo root and otherwise report `not applicable`.

Proposed work items (one per iteration, with seeded-defect tests):

1. **Monorepo / Subpackage Discovery (`src/polycheck/tools/base.py`)** —
   **done in 0.3.25** (discover_subpackages + per-subpackage runs for
   knip/depcheck/deptry/pip-audit/eslint/tsc/npm-audit + runner-level
   path normalization):
   - Add a pruned helper (e.g. `discover_subpackages(repo)` skipping `node_modules`, `dist`, `.git`, etc.) that finds all directories containing `tsconfig.json`, `package.json`, or `eslint.config.*` regardless of folder names (`client/`, `server/`, `frontend/`, `backend/`, `apps/*`, `packages/*`).
   - Update `tsc`, `eslint`, `npm_audit`, `knip`, and `depcheck` to run per subpackage and normalize reported file paths relative to the repo root (e.g. `client/src/...`, `server/src/...`).
2. **Vue.js Type-Checking & SFC Support:**
   - Add a `vue-tsc` adapter (`vue-tsc --noEmit --pretty false`, reusing `TscTool._parse`) for packages/subpackages with `vue` in `package.json` so `<template>` type errors in `.vue` SFCs are caught.
   - Extend `ts-slop` (`src/polycheck/tools/ts_slop.py`) to extract `<script lang="ts">` / `<script setup lang="ts">` blocks from `.vue` files and run the existing `ast-grep` slop rules on them.
3. **JS/TS Test Coverage (`vitest` / `jest`, `deep` profile):**
   - Add JS/TS coverage support (either extending `CoverageTool` or adding `js-coverage` in `DEEP_ONLY_TOOLS`): detect `vitest` / `jest` per subpackage, run with `--coverage` JSON summary (`coverage-summary.json`), and emit `MEDIUM`/`LOW` `Finding`s for untested/partially covered `.ts`/`.vue` files plus `coverage_percent` in `scan_metrics`.
4. **Tests:**
   - Add a synthetic monorepo fixture (`frontend/` with `.vue` + `tsconfig.json`, `backend/` with `.ts` + `tsconfig.json`) in `tests/` verifying subpackage discovery, repo-relative path normalization, and `vue-tsc` / JS coverage parsing.

## Backlog: Documentation verifiers (2026-11-30)

User direction (harness session, 2026-11-30): deterministic verifiers for
documentation quality, same architecture as every other adapter
(one-file Tool, install class per `can_auto_install`, seeded-defect
tests, one item per iteration). Docs rot is the same failure class as
code rot — LLMs hallucinate, linters don't — and several of these are
agent-installable (npm/binary), so the doctor plan can drive them like
any other analyzer.

1. **`markdownlint` adapter (`markdownlint-cli2`, JS/Universal):**
   npm-class install, `markdownlint-cli2 "**/*.md" "!node_modules"` with
   JSON output parser (`markdownlint-cli2 -o` / `--json`), rules map to
   MEDIUM/LOW findings. Deep + pr profiles (docs touched in PRs).
   Seeded defects: heading-level jump, duplicate heading, bare URL,
   trailing whitespace block.
2. **`lychee` adapter (broken links):** binary install (cargo/brew/apt
   class — likely `human` unless a package-manager mapping holds on
   Ubuntu + macOS; check `build_install_command` coverage first).
   `lychee --no-progress --format json .` → map dead links/anchors to
   findings with file:line. Offline mode must degrade to `not
   applicable`/`skipped:offline`, never hard-fail the scan. Seeded
   defect: README link to a deleted file.
3. **Python docstring verifiers (`darglint`, `interrogate`):** pipx-class
   installs. `darglint` = docstring/signature mismatch (raises/params
   undocumented), `interrogate` = docstring coverage percent →
   `scan_metrics` field + LOW findings below threshold. Seeded defects:
   function with undocumented raise, public function without docstring.
4. **`docs-drift` checks (deterministic, no external tool):** own
   adapter or scb-check extension — (a) version strings in
   README/DOCS vs `pyproject.toml`/`package.json` version;
   (b) README/backlog file references vs files that actually exist;
   (c) documented CLI verbs vs the CLI's real command list (typer
   introspection for our own case). Motivated live: the 2026-11-30
   harness session audited three READMEs by hand — every check done
   manually there is mechanical and seedable. Seeded defects: badge
   version behind pyproject, README link to renamed file.

## Current state (verified 2026-11-28, 0.3.16–0.3.22 block)

0.3.26 is the latest release on PyPI; main carries the 2026-11-30
block: documentation verifiers (markdownlint-cli2, lychee), knip
v6-schema + broken-binary fixes, and monorepo subpackage discovery
(333 tests). Next: the Documentation verifiers backlog items 3–4
(darglint/interrogate, docs-drift) and Monorepo items 2–3 (vue-tsc,
JS coverage).

Environment updates (2026-11-30): the langsmith pytest-plugin breakage
is fixed (declared dep installed user-level), so plain `pytest -q` is
the baseline command again — `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1` is
obsolete and actually breaks the MCP protocol tests (it disables the
anyio plugin). `coverage` is installed user-level for the
coverage-adapter tests.

## Current state (verified 2026-11-27, 0.3.15 work block)

0.3.15 (same evening as 0.3.14): **MCP readiness parity** — the MCP
surface now carries the read-only `polycheck.doctor` tool (readiness +
profile plan for a repo arg) that its own docstring had promised but
never shipped; surface is two workflow tools + one read-only tool,
installs stay behind the guided flow's consent gate. Plus structured
install failures (npm EACCES → concrete prefix/sudo remediation).
Follows the same live test session as 0.3.14: the user asked for
overnight agentic hardening of the polycheck MCP server.

0.3.14 (unreleased → released same day): **run coverage + doctor
profile plan** — motivated by the heart-nerve_trainner onboarding live
test, where a deep run without an installed sonarless exited 0 and the
report footer was the only hint that SonarQube never ran. The runner
now computes a per-candidate coverage record (ran / failed /
not-applicable / skipped:profile / missing with install hint and
executor tag); incomplete profiles get a report banner, a Coverage
section, a JSON `coverage` object, and a console warning.
`doctor --json [PATH]` gains `profile_plan` (applicable/ready/missing
per profile) plus per-tool `applicable` flags; runner, CLI
missing-tool check, and readiness now share one `candidate_tools`
function. MCP `polycheck.run`/`audit_run` reports carry the coverage.
The external live test also validated the 0.3.6 readiness loop itself
(doctor → install → run → baseline drove the whole onboarding).

Environment: Python 3.12, tooling installed to `~/.local` (pipx-style).
`polycheck` on PATH = local source install (`pipx install --force
/home/phhofm/Documents/GitHub/polycheck`); refresh it after every feature
block so hook/CLI E2E runs test the new code. `scb-check` also
pipx-installed.

| Gate | Command | Result |
| --- | --- | --- |
| Lint | `ruff check src tests` | clean (exit 0) |
| Types | `mypy .` (whole repo incl. tests; project env) | clean — 0.3.14 code needed 4 fixes (reporter signature unification, Optional profile access, stub `run` decl) |
| Tests | `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 pytest -q` | 271 passed, 0 failed, 1 skipped (LUCID_PATH env) |

| Tests | `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 pytest -q` | 274 passed, 0 failed, 1 skipped (LUCID_PATH env) |

Follow-up in the same block (live test, 2026-11-27): **sonarless was
installed all along** at `~/.sonarless` (June install) but that dir is
on no PATH — the adapter's `shutil.which`-only probe reported it
missing for months while Docker sat healthy. The adapter now resolves
the CLI from PATH or `~/.sonarless/sonarless` and invokes the absolute
path; the heart-nerve_trainner deep re-run then executed the full
SonarQube pass (sonarless ok, ~500 s, 414 findings that every earlier
scan had silently lacked). Note: `pipx install --force <local repo>`
leaves a gitignored `build/` dir in the source tree that breaks
`mypy .` with a duplicate-module error until removed.

Live verification (scratch fixture + polycheck repo itself): deep run
on a fixture emits the banner and lists sonarless as missing/human;
self `--profile pr` scan flags its own missing actionlint and still
passes the HIGH gate (exit 0) after the mypy fixes.

Latest release: **0.3.22** on PyPI (JSON API verified + fresh pipx E2E);
v0.3.0–v0.3.22 all released via Trusted Publishing. CI note: GitHub runner
capacity queued CI matrix runs for hours on 2026-11-23/24 — 2026-11-25
the ~30 stale queued runs were canceled and the trigger fixed (docs-only
pushes skip the matrix; same-SHA dev+main pushes dedupe via a
concurrency group). Local gates remain the verification chain.

Environment notes discovered this session:

* **tach 0.35.3 is pipx-installed** (`pipx install tach`) — needed by the
  tach adapter's seeded verification. import-linter 2.17 was installed
  for the adapter evaluation only (human-text output, no JSON) and can be
  removed with `pipx uninstall import-linter`.
- The bash tool resets cwd between calls — scratch-repo work must pass an
  explicit `workdir` per call; a bare `git add -A && git commit` once ran
  in the polycheck repo instead of a scratch dir (accidental `tach.toml`
  + "seed" commit, immediately reset — see the 0.3.4 experiment entry).
* `typer` 0.23 was installed without its `shellingham` dependency → `import typer`
  (and therefore the whole CLI) failed. Fixed by `pip install --user
  --break-system-packages shellingham`. Root cause: typer 0.23 split into
  typer-slim; the global env predates the fix.
* ~~The globally installed **langsmith pytest plugin** breaks pytest
  collection (`ModuleNotFoundError: requests_toolbelt`)~~ — fixed
  2026-11-30 by installing the declared dep user-level. Plain `pytest -q`
  is the baseline command again; with `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`
  the anyio pytest plugin is also disabled and the MCP protocol tests
  fail (caught 2026-11-30 as a pre-existing-red baseline).
* **`coverage` must be in the environment polycheck runs from** (0.3.17
  adapter) — installed user-level 2026-11-30 after the coverage-adapter
  tests failed with `FileNotFoundError: 'coverage'`.
* **mypy runs in an isolated pipx venv** (`~/.local/pipx/venvs/mypy`), so it
  cannot see user site-packages. The runtime deps + stubs must be injected:
  `pipx inject mypy mcp pyyaml requests typer rich anyio tomli types-PyYAML
  types-requests`. **Pin the injected mcp to the runtime version**
  (`pipx inject mypy "mcp==1.27.0"`) — an unpinned inject pulled mcp 2.3.0,
  whose renamed pydantic fields (`mime_type`, `input_schema`) produced false
  API-mismatch errors against the 1.27.0 runtime.
* ~~`tests/test_sonarless.py::test_sonarless_install_requires_docker` is
  env-dependent~~ — fixed 2026-11-23 (test patches `is_installed` too).

Known silently-broken analyzers: **all resolved 2026-11-23** — the seeded-defect
verifier (implementation_plan 1.13) now guards every adapter with an
expectation (`_EXPECTED_FINDINGS` in verify.py), and the locally installed set
(ruff, mypy, vulture, deptry, gitleaks, shellcheck, tsc, actionlint, depcheck)
all report `ok` on their seeded repos. eslint's expectation is in place but
unverified locally (eslint not installed on this machine); knip has no
expectation yet (its argv bug is fixed, but the synthetic repo may legitimately
produce no knip findings).

## Decisions

Format: id, date, decision, reason, status. User decisions override anything here.

* **D1 (2026-11-23) — Signal quality over breadth.** No new analyzers until the
  four broken ones above are fixed and every adapter has a seeded-defect
  regression test (implementation_plan 1.13). A scan that silently returns
  nothing produces false confidence — the exact failure mode polycheck exists
  to prevent. Status: ACCEPTED (user approved continuing with review roadmap).
* **D2 (2026-11-23) — Baseline + diff is the strategic core.** `polycheck
  baseline` + diff against it ("what's new in my PR?") plus durable
  suppressions (`.polycheck.yml` `suppress:` list, persisted FALSE-POSITIVE
  verdicts) are the features that convert polycheck from an occasional audit
  tool into a daily driver. Priority over CI and PyPI polish.
  Status: ACCEPTED as roadmap priority; implementation pending.
* **D3 (2026-11-23) — Reposition README claim.** Lead with "your LLM triages a
  verified report instead of hallucinating a review" (grounding, precision,
  reproducibility) rather than token savings, which the on-prem LLM shift
  weakens. Status: PENDING.
* **D4 (2026-11-23) — Cut product surface.** Installer zoo reduced to
  pipx/pip/npm (drop brew/apt/GitHub-release auto-download — maintenance and
  supply-chain surface; print hints instead). MCP surface cut to
  `polycheck.run` + `audit_run` (+ resources); `doctor`/`explain_finding`/
  `install` become CLI-only. Guided-workflow protocol simplified. SARIF
  shelved. sonarless stays as the semantic-analysis differentiator but becomes
  opt-in with manual-first install. Status: PENDING (execute after D2).
* **D5 (2026-11-23) — gitleaks scans the working tree only** (`--no-git`),
  matching the adapter docstring; history scanning is a deliberate opt-in to
  add later if wanted. README tool matrix corrected accordingly.
  Status: ACCEPTED (implemented with the gitleaks fix).

## Experiments

Format per §7: date, hypothesis/recommendation, metric + command, before →
after, verdict, reason.

* **2026-12-17 (Abend) — Welle 4: die Test-Layer-MEDIUM.** Hypothese aus
  der Wellen-3-Triage: die 47 Rest-MEDIUM stecken in tests/ und haben die
  Fix-Klasse conftest-Fixtures + Parametrisierung. Umsetzung: tests/
  conftest.py neu (cli_app, make_finding, expect_finding mit
  Feld-Asserts, by_rule/same_tool, one, stub_subprocess_run mit
  argv-capture, expect_exit_code, expect_not_applicable, expect_applicable)
  und die Idiome dagegen gezogen: `_app`() ×2 und die `_finding`-Builder
  ×4 → conftest; die 12- und 10-fachen fake-run/`_FakeRunner`-Blöcke →
  _capturing_run/_runner_returning; die Crash-Tests (ruff/semgrep/mypy,
  ruff/vulture clean-exit), detect-Suite (8 Fälle in eine parametrierte
  Tabelle), CLI-Profil-Rejections und die Windows-cmd.exe-Shim-Paarung
  parametrisiert; die assert-dichten Parser-Tests (markdownlint, lychee,
  govulncheck, tach, dependency-cruiser, gitleaks, knip, scb-check,
  readiness, coverage, initializer, mcp progress, dashserver e2e)
  auf expect_finding-Helfer umgestellt bzw. in Fokus-Tests gespalten
  (knip v6: Attribution vs. Singularisierung). Ergebnis: MEDIUM
  47 → 17 (erosion 14 → 0, komplett; src 6 + tests 11 Rest-dup sind
  dokumentierte Matcher-Granularität, siehe Backlog), Suite 441 → 437
  (−4 durch Parametrisierung, Abdeckung identisch), ruff/mypy clean,
  verify-tools alle Seed-Erwartungen ok. Zur Integritätsfrage (wird der
  Detektor besiegt?): Nein — keine scb-check-Regel oder Schwelle
  angefasst, der einzige Adapter-Eingriff der Welle 3/4 war der
  Sichtbarkeits-Fix (cog_erosion), der MEHR Findings sichtbar machte;
  die Counts sinken, weil die Duplikate real weg sind (gelöschte
  Klassen statt umbenannte). Verdict: KEPT. Rest → Backlog "Residue".

* **2026-12-17 (Nachmittag) — Welle 3: alle src-MEDIUM der 131er-Triage
  beseitigt.** Befund zuerst: der scb-check-Adapter war blind für die
  eigene zweite Metrik — das Regex `^erosion:` verschluckte jede
  `cog_erosion:`-Zeile, d. h. 31 kognitive-Erosion-Funde (MEDIUM) waren
  in KEINEM Report sichtbar, während der Unit-Test sie mit dem falschen
  Fixture-Präfix "erosion:" als abgedeckt behauptete. Adapter-Regex auf
  `^(?:cog_)?erosion:` gestellt, Fixture auf das echte Präfix gepinnt
  (TDD: erst der Sichtbarkeits-Fix, dann die Refactors). Dann alle
  src-Funktionen unter die Komplexitätsschwellen gebracht, Phase-Extraktion
  pro Funktion: verify (verify_one → `_precheck`/`_run_seeded` + `_tv`-Builder;
  `_seed_repo` → 12 benannte Seeder + `_EXTRA_SEEDS`-Dispatch), mcp_server
  (_handle_polycheck → _run_options/_maybe_diff/_remember_run + tick-Sink;
  _audit_summary/_workflow_summary teilen jetzt _severity_counts/
  _tool_counts/_tools_run_rows/_failed_tools — zugleich Dup-Fix;
  `_next_action` → `_missing_tools_action`), history (snapshot_history →
  `_snapshot_ts`/`_finding_rows_raw`/`_index_entry`; `_write_dashboard` →
  `_dashboard_ctx`/`_chrome_ctx`/`_history_ctx`/`_dashboard_doc` — Template
  byte-identisch erhalten; generate_projects_index → _project_entry/
  _project_cards; absorb_dir/compute_state zerlegt), runner
  (candidate_tools → `_matches_languages`/`_apply_enable_disable`;
  `_split_candidates` → `_candidate_verdict`; `_coverage` → `_ran_row`;
  apply_suppressions → `_suppress_entries`), cli (verify_tools_cmd,
  init_cmd → 4 Guards-Helper, doctor → `_doctor_json`/`_doctor_table`,
  `_missing_tools` → `_missing_candidate`), plus dashserver, readiness,
  registry, profiles, detect, session, json/markdown-Reporter und die
  Tool-Parser (cargo_audit, clippy, golangci_lint, govulncheck, mypy,
  depcheck, scb_check, coverage, pip_audit, zizmor, lychee,
  ghrelease). Dup-Idiome an der Wurzel: base.py `guard_exit`
  (4× Exit-Contract), `all_on_path` (2×), `parse_json_report`
  (ast-grep/dependency-cruiser), Tool._not_applicable (4×), Tests:
  _FakeOut-Klassen → subprocess.CompletedProcess direkt, Crash-Tests
  parametrisiert. Metric: scb-check MEDIUM 86 → 47, davon src 49 → 0
  (dup 10 → 5, Rest Matcher-Rauschen: statische Strings, 3-Zeilen-Grain,
  inhärente Vertrags-Paare — bewusst offen dokumentiert); ruff/mypy
  clean, 441 passed, verify-tools alle Seed-Erwartungen ok, pr-Gate
  Exit 0. Verdict: KEPT. Rest → Backlog "Vierte Welle" (Test-Layer).

* **2026-12-17 — Triage-Queue-Item 2: die 131 MEDIUM des Deep-Scans
  (13:59-Snapshot) getriagt und die Dedup-Welle an der Wurzel gefixt.**
  Befund: die 131 verteilten sich anders als im Queue-Item vermutet —
  nicht nur "neue Module", sondern: scb-check duplicate-structure x63 +
  cyclomatic-erosion x45 über ~60 Dateien (src UND tests), markdownlint
  MD012/MD024 im CHANGELOG x9/x4 (echt: der Changelog-Insert hatte vier
  Versions-Headings DOPPELT eingefügt), MD033/MD037/MD049/MD050 x9,
  sonarless x7 (2× toter `return argv`/`return findings` — je einer davon
  ein Copy-Paste-Artefakt der 0.3.25-Subpackage-Refaktors). Fix (TDD,
  Suite 441 grün nach jeder Stufe): (1) markdownlint-Gruppe komplett
  (doppelte Headings gelöscht, Blank-Lines kollabiert, Underscore-Namen
  in Backticks statt Emphasis-Fights); (2) alle 7 sonarless; (3) die
  Dup-Wurzel: vue_tsc war ein 1:1-Klon von tsc trotz Vererbung (erbt
  jetzt run/_parse, hält nur noch _select_subpackages), test-slop/
  ts-slop teilten einen ~60-Zeilen-ast-grep-Harness (jetzt
  tools/astgrep.py als abstrakte Basis, Registry überspringt abstrakte
  Klassen), Shared-Helpers in base.py (`binary_command`, `npm_bin_available`
  statt 11× which-Or-npx, `json_output`/`json_or_none` statt 4×
  try-json.loads, `guarded_applicable` statt fail-open/fail-closed-Zwillinge
  in readiness+verify), ghrelease `release_install`+`linux_arch_known`
  (hadolint/actionlint/gitleaks-Install-Blöcke kollabiert), Config.
  load_tolerant (doctor+MCP), dashserver `_job_or_404`, initializer
  `_planned_action`+Feature-Loop, cli `_fail`. Test-Monkeypatches
  folgen dem neuen subprocess/which-Heim (etabliertes Muster). Metric:
  131 → 78 MEDIUM (src-dup 17 → 10), ruff/mypy clean, 441 passed,
  verify-tools ALLE Seed-Erwartungen ok (tsc 1, vue-tsc 2, ts-slop 3,
  test-slop 1 über die echten Binaries). Verdict: KEPT. Rest → Backlog
  "Dritte Welle" (Erosion + 3-Zeilen-Idiome + Test-Fixtures), bewusst
  nicht unterdrückt.

* **2026-12-16 — sonarless-Runoff-Fix: sonar-project.properties unsichtbar
  für git während des Scan-Fensters (Queue-Item 5).** Befund (0.3.41,
  jetzt gefixt): der Adapter schreibt `sonar-project.properties` ins
  Repo-Root, das Löschen lief erst NACH dem Scanner — im ~500-s-Fenster
  fing ein `git add -A` des gescannten Repos die Datei ein. Beweis, dass
  es keinen Ausweg am Dateiort gibt: sonarless fixiert
  `SONAR_SCANNER_OPTS` selbst (makefile.sh:125) und mountet nur den
  Git-Root — Extra-`-Dsonar.exclusions` sind nicht durchreichbar, die
  Datei im Repo-Root ist der einzige Injection-Punkt. Fix (TDD): solange
  der Adapter die Datei besitzt (`created=True`), trägt er
  `sonar-project.properties` in `.git/info/exclude` ein (local-only,
  wird nie committet, von `git status`/`ls-files` nie gesehen) und
  entfernt File + Eintrag im `finally`; Repos mit EIGENER properties
  und Non-Git-Repos bleiben unberührt (3 neue Tests, RED beweiste
  zunächst `?? sonar-project.properties` im Scan-Fenster). Metric:
  Suite 448 passed / 0 failed, ruff+mypy clean; schwere Smoke-Tests
  grün am echten sonarless (51 s). Verdict: KEPT.

* **2026-12-16 — Vorfall + Diagnose: docker-clean riss den SonarQube-Server
  ein; frische Boots scheiterten an der ES-Disk-Watermark.** Ablauf: zum
  Abklären der sonarless-CLI-Optionen lief versehentlich ein echter
  `sonarless scan` im vibecode-harness-CWD (das Binary kennt kein
  `--help` — Lehre: sonarless nie zur Options-Recherche aufrufen);
  anschließend riss `sonarless docker-clean` den 7 Tage warmen
  sonar-server samt Volumes/Images ab (dokumentiert destruktiv — Scan-
  History weg, Images mussten neu gezogen werden). Danach scheiterte
  jeder frische Boot deterministisch:
  `no_shard_available_action_exception` auf `metadatas` → „Background
  initialization failed. Stopping SonarQube". Root Cause (ES-Logs):
  `high disk watermark [90%] exceeded ... free: 71.6gb [7.8%]` — die
  Host-Disk ist 92 % voll, und über der Watermark alloziert ES auf
  einem Single-Node-Cluster keine Shards mehr. Der alte Container war
  bei vollem Bootfenster auf leererer Disk gestartet. Bridge (DISPOSABLE
  INFRA, nicht Code): Wassermarks im laufenden Container auf
  persistent 95/97/99 % gesetzt (`/_cluster/settings`, via perl im
  Container — sie überleben Restarts, solange das Volume lebt);
  danach Boot grün, Smoke-Test 51 s. Zwei offene Punkte: (1) **Die
  Host-Disk (92 %) muss aufgeräumt werden — das ist der eigentliche
  Fix, nicht die Watermark-Brücke.** (2) Backlog-Kandidat: der
  sonarless-Adapter könnte eine Disk-Watermark-Blockade im
  Error-Detail benennen, statt „scan failed" mit Boot-Log (D1-Klasse:
  stiller Fehlschlag vermeiden).

* **2026-12-16 — GUI-Rescan-Bug: das Live-View-Feature war seit 0.3.43
  tot (shipped broken).** Befund: der Rescan-Button setzte nur
  „Starting rescan…" und nie die Live-Anzeige. Root Cause (Playwright
  reproduziert): der Click-Handler liest `PC.repo_path/PC.profile/
  PC.project`, aber `var PC = window.__PC_DATA__` wurde NIE emittiert —
  ReferenceError bei jedem Klick, in JEDEM Release seit 0.3.43. Der
  Test-Run (436 grün) hat es nie gemerkt, weil kein Test das
  Dashboard-JS ausführt; die API-Endpunkte funktionierten alle (probe:
  new-scan → progress → stop live verifiziert). Zweiter Befund aus
  derselben Sitzung: dashboard.html wird nur nach Scan-Abschluss neu
  geschrieben — der Server servierte deshalb 12:17-er Files (Label
  „v0.3.36", das ist die beim Scan gespeicherte Version, nicht die
  Serving-Version). Fix (TDD): (1) `var PC = window.__PC_DATA__` im
  Template (Consistency-Test pinnt den Vertrag), (2) der GUI-Server
  regeneriert dashboard.html bei jedem GET aus der scan history —
  gleiche Policy wie der Projects-Index, damit alte Files nie wieder
  stille Feature-Brüche liefern. Verifikation: ruff/mypy clean,
  Suite 438 passed; Playwright-Click-Through am echten Server: Klick →
  Live-View erscheint → 75 % mit ✓/○-Tool-Zeilen → Stop → Job
  „stopped" (API-geprüft). Lehre: generiertes JS braucht einen Test,
  der zumindest die referenzierten Globals gegen die emittierten
  Definitionen prüft — und Live-UI-Features werden am laufenden Server
  geklickt, nicht nur am API-Mock. Verdict: KEPT.

* **2026-12-16 — GUI-Nachzug: Rescan-Button sperrt während eines Laufs;
  Dashboard nimmt laufende Scans beim Laden wieder auf.** Befund aus
  Philips GUI-Nutzung: zweiter Rescan-Klick während eines Laufs war
  möglich (JobRunner wirft korrekt 409, aber die UI lud dazu ein). Fix
  (TDD, Consistency-Test): Button `disabled` ab Klick, Re-Enable bei
  Fehler; beim Laden prüft das Dashboard `/api/jobs` auf einen
  `running`-Job des eigenen Projekts und setzt Live-View + Polling
  fort. Verifikation: ruff/mypy clean, 438 passed. Verdict: KEPT.

* **2026-12-16 — GUI-Nachzug: Scan-History ist navigierbar.** Wunsch aus
  Philips GUI-Nutzung: alte Scans anklickbar, mit klarer Kennzeichnung.
  Umsetzung (TDD): jede History-Zeile verlinkt
  `history/<ts>/dashboard.html`; der Server regeneriert Per-Scan-Seiten
  beim GET aus dem Snapshot (gleiche Fresh-on-View-Policy); historische
  Seiten tragen ein gelbes Banner („HISTORICAL SCAN — `<Datum>` · not the
  current state — Link zum aktuellen Dashboard"), bieten keinen
  Rescan-Button, überspringen die Live-View-Aufnahme (PC.historical)
  und korrigieren die relativen Pfade (../../). Der neueste Scan rendert
  seine Per-Scan-Seite ohne Banner (= aktueller Stand). Live verifiziert
  (Playwright): Klick auf die 13:59-Zeile → Historien-Seite zeigt 2.353
  Findings / 23 HIGH / Score 93 exakt wie damals, Banner + Rescan-frei.
  Suite 441 passed. Verdict: KEPT.

* **2026-12-16 — Fingerprint-Churn im Delta behoben: Content-Keys statt
  Fingerabdrücke für new/fixed.** Hypothese: das Delta "new/fixed"
  überzeichnet jede Editier-Sitzung, weil der Fingerabdruck die
  Zeilennummer enthält — dieselbe Zeilenverschiebung erzeugt new+fixed
  Paare (nachgewiesen: 1066/1081 des 16:32-Rescans). Fix (TDD): das
  Delta rechnet mit `_content_key` = tool|rule|file|message als
  Multiset-Differenz (`delta_content_keys`) — Multiplizitäten zählen
  (zwei identische MD012 auf einen reduziert = ein fixed), der
  Finding-Fingerprint selbst bleibt Zeilen-basiert und Dedupe-Identität
  (zwei identische Findings in einer Datei dürfen nicht kollabieren).
  compute_state nutzt dieselben Keys für den "fixed"-Zustand (auch dort
  war Churn = falscher Zustand). Keine Migration nötig: alte Snapshots
  speichern Messages bereits. Rückwirkende Verifikation auf den echten
  Snapshots: 1081 new/734 fixed → **391 new/44 fixed** (Rest = echte
  Inhalts-Änderungen, v.a. neu geschriebener Text in DEVELOPMENT.md/
  CHANGELOG.md mit neuen cspell-Wörtern). Suite 444 passed. Verdict:
  KEPT.

* **2026-12-16 — HIGH-Triage-Runde: die 23 HIGH des GUI-Deep-Scans
  gefixt (10 mypy + 13 sonarless).** Gegenstand: der eigene Deep-Scan
  (GUI, 16.12.) flaggte First-Party-Debt aus dem Rapid-Building der
  GUI-Runde. (1) **mypy auf tests/**: die CI-Matrix gated nur
  `mypy src/polycheck` — aber der Dogfood-Selfcheck
  (`polycheck run . --tool mypy --fail-on HIGH`) scanned das ganze
  Repo, die 10 HIGH in tests/ hätten den CI-Gate beim nächsten Push
  rot gemacht. Gefixt: _R-Stub → SimpleNamespace, Optional-Path
  Narrowing (assert), fehlende Annotationen,
  `CargoAuditTool._parse_findings`-Annotation `dict` → `object` (die
  Toleranz gegenüber Malformed-Payloads ist Runtime-Verhalten, der Test
  prüft sie zu Recht). (2) **sonarless Complexity (11 Funktionen ≤15
  gebracht)**: govulncheck._dedupe (36! → Phasen extrahiert:
  `_deepest_by_osv` + `_finding_for`), knip._findings_v6 (21 →
  _v6_finding-Builder), cli.run (18) + verify_tools_cmd (20 →
  _print_progress/_finalize_findings/_print_diagnostics +
  _confirm_missing_installs/_print_verify_table),
  sonarless._await_analysis (19 → `_task_is_ours`/`_task_finished`),
  dashserver.make_server (17 → API-Handler-Methoden), runner.
  run_with_coverage (16 → `_progress_sink`/`_run_applicable`),
  history._write_dashboard (16 → `_ring_svg`/`_finding_rows_html`),
  readiness.profile_plan (16 → `_profile_counts`), depcheck._parse (16 →
  `_dep_finding`), initializer.normalize_hosts (16 → `_dedupe_hosts`),
  plus SCAN_INDEX_FILENAME-Konstante statt 3× Literal. (3)
  **Nebenfund 1 — Debug-Block im Release-Commit**: 0.3.43 (58a86e5)
  hatte ein `_traced`-Monkeypatch-Debug-Instrumentament in
  tests/test_history.py committet (GPI-CALL-Prints bei jedem Test,
  E402 → lokaler ruff-Gate war rot). Entfernt — verhaltensneutral, das
  Lambda replizierte exakt refresh_parent_index. Lehre: Release-Commits
  ohne lokalen Gate-Lauf. (4) **Nebenfund 2 — Extraktions-Bug
  selbst erwischt**: der erste `_await_analysis`-Refactor ließ SUCCESS
  in der Poll-Schleife weiterlaufen (return aus dem Helper statt aus
  der Schleife) — happy-path-Tests pollten die vollen 300 s
  (Suite 373 s statt 50 s, Hang in test_sonarless.py). Gefixt mit
  booleschem `_task_finished`. (5) **Nebenfund 3 — Test-Flakiness
  (pre-existing)**: `_NOW` war Import-Zeit-Konstante mit 5-min-Toleranz
  — bei Suiten >5 min drifted der "ours"-Check past die Toleranz
  (Fehlschläge nur im Langlauf, einzeln grün). `_now()` pro Testaufruf.
  Metric: ruff clean, `mypy .` 10 errors → 0, `pytest -q -m "not
  heavy"` 436 passed / 0 failed / 50 s (vorher 7 failed, 373 s).
  Verdict: KEPT.

* **2026-12-01 — 0.3.30: per-tool severity reporting.** Philip
  reviewed the ionic-vue-new scan graphic and caught the raw-vs-final
  mismatch (tool table 1205, findings array 1182). Fix: the JSON
  summary carries `severity_by_tool` (post-dedupe), every tools[]
  entry carries `final_count` beside `finding_count`, and the
  markdown tool table shows C/H/M/L columns from the same truth. The
  scan-report graphic workflow (vibecode skill v2.21) consumes this.
  Metric: reporter tests 13, suite 340. Verdict: KEPT.

* **2026-11-30 (evening) — 0.3.29: the assertion-less test verifier
  (test-slop adapter).** Triggered by Philip's question about test
  patterns neutralizing the checks. ast-grep rule (function_definition
  + regex on the name + not/any/has with stopBy: end) validated live
  before the adapter: exactly the assertion-less test matches,
  assert/pytest.raises/nested-assert tests do not. Seeded defect
  verifies ok/1; the proper test stays clean. Verdict: KEPT.

* **2026-11-30 (evening) — 0.3.26: sonarless read a fully analyzed
  ~100k-line repo as "no-findings" (external live test #9,
  ionic-vue-new).** The instrumented timeline reproduction found the
  race: analysisDate goes fresh at scanner-upload, the Compute Engine
  finished indexing 39 s later, and the issues query in between
  returned 0. The adapter now polls the CE task status (SUCCESS /
  FAILED-with-reason / pre-scan guard), the issues query paginates
  past the 500-per-page cap (the repo's 1195 issues were silently
  truncated), and the poll timeout is 300 s. Verified live: 1,199
  findings (4 CRITICAL, 345 HIGH, 349 MEDIUM, 497 LOW) where the
  previous run reported zero. Verdict: KEPT.

* **2026-11-30 (later still) — 0.3.25: monorepo / subpackage discovery
  (backlog item 1).** Triggered by Philip asking whether the stack
  handles server/client monorepos; a live root-less fixture (server/
  pyproject.toml + client/package.json, no root manifests) confirmed
  the documented gap: 7 of 19 candidate tools ran — depcheck/knip/
  npm-audit/deptry/pip-audit/eslint/tsc all bailed with "no
  package.json"-class reasons while the file-glob tools (ruff, mypy,
  vulture, sonarless — which found real defects in both subfolders
  against the real SonarQube server) worked fine. Fix:
  `discover_subpackages` (pruned walk, root as ".") + per-subpackage
  runs with cwd=subpackage and repo-relative prefixes for the seven
  manifest-anchored adapters, runner-level absolute-path
  normalization (ruff leaked /tmp/... when the repo sat outside the
  invoking cwd), eslint's npx-aware is_installed, knip message
  singularization. Metric: same fixture 7/19 tools → all applicable
  tools ran; 12 findings across both subfolders with `client/
  package.json:5` line attribution; suite 333. Remaining backlog
  items (vue-tsc SFC support, JS test coverage) stay queued.
  Verdict: KEPT.

* **2026-11-30 (later) — 0.3.24: the seeded verifier caught knip drift
  in the 0.3.23 fresh-pipx E2E — two real adapter bugs behind one red
  verify row.** (1) knip 6 (the npx fallback floats to latest) replaced
  the v5 flat-map JSON with a per-file wrapper — the old parser would
  have emitted "Unused issue: None" garbage with no file attribution;
  both schemas parse now, and v6's per-item line/col made the findings
  more precise. (2) The "empty stdout" was NOT a flake — my first two
  theories (npx --yes semantics, a stdout flush race) were both wrong;
  the instrumented same-argv bisect found the real cause: a GLOBAL
  knip at /usr/local/lib/node_modules is broken (oxc-parser native
  binding missing — the npm optional-dependencies bug) and crashes rc 1
  + empty stdout, which the adapter read as "no findings". Now: global
  binary first, fall through to npx (`knip@6`, major-pinned) when a run
  produces no JSON, raise with the real stderr when both fail; exit
  contract 0/1/2 pinned by tests. Metric: verify-tools knip row
  missed-defects/0 → ok/6 (the richer v6 payload); suite 322.
  Verdict: KEPT.

* **2026-11-30 — 0.3.23: documentation verifiers items 1–2
  (markdownlint-cli2, lychee), agentic batch user-authorized ("improve
  this whole vibecode stack" for coworker recommendability).** Every
  parser written against facts captured live from the real binaries
  first. (1) **markdownlint-cli2**: findings print to STDERR
  (banner/summary on stdout) — two early greps discarded stderr and
  briefly "proved" MD013 off; the full-stream capture corrected it
  (MD013 IS default-on, 117 findings on this repo alone). The adapter
  passes a base `--config {"MD013": false}` and a repo-config override
  test proved the base is overridable (repo `line_length: 120` beat
  the base). Formatting-preference rules map to LOW (measured style
  histogram: MD007 x120, MD031 x71, MD032 x68, MD004 x68, MD060 x32) —
  visible, never gate-relevant; rot rules stay MEDIUM. Seeded defects
  (heading jump, duplicate heading, bare URL, one trailing space): `ok
  findings: 4` in 1.1 s. `markdown` language detection added to
  detect.py (.md/.markdown anywhere, walker-based). The 11
  gate-relevant findings on this repo's own markdown were fixed in the
  files (MD012 x5, MD040 x4, MD038 x2) — the interesting one:
  implementation_plan.md's fence at line 868 was flagged as an OPENING
  fence because its closing fence sat one space lower than the opening
  (5 vs 6 spaces of pre-existing indentation slop inside a nested
  list) — whitespace is semantics in markdown, which is exactly the
  doc-rot class the tool hunts. (2) **lychee** (deep-only,
  DEEP_ONLY_TOOLS like coverage — external-link checking is
  network-bound): schema pinned live (error_map keyed by SOURCE file
  with span line/col; exit 0 clean / 2 problems; status.text carries
  the discriminator — "Network error:" prefix = connectivity class,
  "Rejected status code: 404" = verified rot). Two fixture lessons:
  RFC-2606 URLs (.example, example.com) are silently default-excluded
  (my first dead link never got checked), and `--offline` excludes all
  external links while keeping local checks (exit 0). Offline degrade:
  when every external check failed network-class and none succeeded,
  the scan cannot distinguish a dead site from a dead network — the
  adapter re-runs `--offline` and marks scan_metrics
  {"mode": "offline-degraded"} instead of flooding noise or
  hard-failing; pinned by a monkeypatched-payload unit test per the
  cross-model-audit pattern. Fragment (anchor) checking deliberately
  off in v1 (--include-fragments is opt-in upstream). Verified install
  exercised live: per-asset .sha256 sidecar, `lychee-v0.24.2 installed
  to ~/.local/bin (sha256 verified)`. Seeded defect (link to a deleted
  local file, deliberately network-free): `ok findings: 1` in 0.0 s.
  (3) Release: chained ruff && mypy && 318 tests && commit && push &&
  tag v0.3.23 && push tag; local pipx refreshed (0.3.23 on PATH).
  Verdict: KEPT.

* **2026-11-28 — 0.3.16–0.3.22 block (backfilled 2026-11-30; the block
  shipped via CHANGELOG + commits only, this entry corrects the log
  hole).** (1) **zizmor adapter** (0.3.18): CI/CD security for GitHub
  Actions — template injection, credential persistence, excessive
  permissions, impostor commits; pipx-installable (doctor executor
  `agent`); the seeded verify repo now carries an actionlint defect
  (unparseable `runz:`) and a zizmor defect (unpinned action ref) in
  separate files, both expectations verify live. (2) **coverage
  adapter** (0.3.17, deep-only, new `test-coverage` category): runs the
  project's own pytest suite under `coverage`, flags untested modules
  (MEDIUM) and partially covered files (LOW) with a `coverage_percent`
  metric; tolerant of failing tests — test failures are pytest's
  business. (3) **Checksum-verified GitHub-release installs**
  (0.3.17/0.3.19/0.3.21/0.3.22): sha256-gated `ghrelease.py` makes
  hadolint, actionlint, and gitleaks agent-installable on Linux again —
  with two real bugs found by the vibecode-harness container
  simulation: gitleaks names assets `linux_x64`, not the generic
  `linux_amd64` (per-tool `arch_map` added), and zizmor exits 2 on an
  empty `GH_TOKEN` env var (stripped in 0.3.20). (4) 0.3.16:
  `polycheck.doctor` MCP tool carries the `readOnlyHint` annotation.
  (5) Unreleased-on-main refactor batch: deep self-scan triaged per the
  no-suppress-to-zero rule — real fixes shipped (initializer/readiness/
  session flow, scb_check parse loop as if/elif chain with suppressions
  lifted, duplicate-structure consolidation into one shared gcc-like
  parser for the shellcheck/hadolint/actionlint family, vulture
  whitelist via the tool-native mechanism, every GitHub Action pinned
  to a full 40-char SHA), suppressions reduced to false-positive
  classes only, protocol-level MCP roundtrip test added (298→301
  tests), README/DOCS split. Verdict: KEPT.

* **2026-11-25 — 0.3.4: profiles + first structural adapter + cross-model
  audit of the heavy adapters.** What: (1) `--profile pr|deep` as presets
  over existing primitives (profiles.py): pr = fast tools only (heavy +
  structural skipped), findings scoped to changed tracked files (git diff
  vs HEAD plus merge-base-ahead when an upstream exists), gate HIGH; deep
  = every tool incl. heavy, no gate; default unchanged (MEDIUM gate).
  Pre-push hook switched to `--profile pr`; MCP `polycheck.run` and
  `audit_run` gained a `profile` param (pr presets the HIGH severity
  floor); `/polycheck` workflow template documents the mode argument.
  (2) First structural adapter **tach** (Category.ARCHITECTURE, new
  `structural` Tool flag): chosen over import-linter on evidence —
  import-linter 2.17 emits human text with ASCII art and no JSON, tach
  0.35.3 emits clean JSON (`check --output json`); tach needs declared
  `depends_on` edges, so the adapter runs only when tach.toml /
  `[tool.tach]` exists. Seeded verifier expectation `tach: 1` verified
  `ok` against the real binary (0.2s). (3) Reviewer template gained the
  "Quality questions (deep profile)" section — SRP/SOLID/LoD/names/
  comments-why/patterns/observability/scalability as checklist QUESTIONS,
  never findings. (4) Cross-model audit of the heavy adapters against
  real CLI/API payloads: **pip-audit** — real payload matched the parser
  (54/54 unique vuln IDs, pillow==9.0.0) but the pyproject fallback wrote
  `.polycheck-pip-audit-reqs.txt` into the repo and never removed it
  (fixed: tempfile outside the repo, removed after the run) and crashed
  on a non-dict JSON payload (fixed: tolerant parse). **npm-audit** —
  real payload matched (6/6 via-entries, lodash 4.17.20). **semgrep** —
  the parser read `extra.start` but real 1.186.0 output carries
  `start.line/col` on the result object, so every location was silently
  None (fixed; verified against a real local-rule run). **sonarless** —
  full live run against the real SonarQube API matched the parse
  (`sonar:bug:python:S930`, BLOCKER→CRITICAL). Note: semgrep OSS
  `--config=auto` selects a rule subset (327 of 1074 rules on the seed)
  and misses textbook defects like `yaml.load` without login-tier rules —
  tiering behavior, not a polycheck bug. Verification chain: gates green
  (ruff/mypy/201 tests), live scratch-repo runs of all three profiles
  (default exit 1 on HIGH mypy — unchanged; pr exit 0 with only
  src/new.py findings in scope, exit 1 after planting a HIGH F821 in the
  changed file; deep ran pip-audit/semgrep/sonarless and exited 0),
  bare-remote pre-push hook E2E (HIGH finding in changed file → push
  blocked; fix → push lands). Process note: a   scratch-repo `git add -A
  && git commit` ran in this repo by mistake (cwd reset) — accidental
  tach.toml commit reset immediately (`git reset a0798b3`), lesson
  recorded in environment notes. Verdict: KEPT.

* **2026-11-25 — 0.3.5: pr-scope gate hole found by the post-release E2E.**
  Hypothesis check during the fresh-pipx E2E: on a repo with no upstream
  (first push to a fresh remote), `changed_files()` returned only the
  working-tree diff — the scope was empty once everything was committed,
  and a committed HIGH finding pushed to a new remote sailed through the
  pre-push gate. That is the exact silent-nothing failure mode D1 bans.
  Metric: `polycheck run . --profile pr --tool mypy` on a no-upstream repo
  with a committed HIGH finding. Before: exit 0, "0 changed tracked
  file(s) in scope". After (0.3.5): exit 1, all tracked files in scope —
  no upstream means nothing has been pushed yet, so everything tracked is
  pushable and must be gated. The with-upstream path (merge-base + working
  tree) is unchanged. Verdict: KEPT. Process note: the fix could not ride
  on v0.3.4 (already published) —   new release 0.3.5 instead of rewriting
  shared history.

* **2026-11-25 — 0.3.6 work block: dependency-cruiser structural adapter
  + README anti-AI-slop section.** What: (1) second structural adapter
  **dependency-cruiser** (Category.ARCHITECTURE, `structural = True`,
  languages js/ts) — shapes captured from real 18.9.0 output:
  `summary.violations[]` with `{type, from, to, rule: {name, severity}}`,
  cycle violations carry no line numbers (file = the `from` module);
  severity error→MEDIUM, warn→LOW, info→INFO. CLI quirks pinned in the
  adapter docstring and tests: the npm bin is `depcruise` but
  `npx depcruise` resolves a placeholder package, so the npx fallback
  must pass the package name `dependency-cruiser`; violations do NOT
  change the exit code (exit 0 with findings) — parse, never trust;
  `output.violations` is tolerated as a version-drift alias. Runs only
  when a `.dependency-cruiser.*` config exists. Seeded expectation
  `dependency-cruiser: 1` verified `ok` against the real binary via the
  npx fallback (0.6 s); live deep-profile run on a scratch JS repo
  produced `no-circular: a.js -> b.js (cycle)` (MEDIUM/architecture) and
  exited 0. (2) Same-fix-class repair in **knip**: its `run()` already
  fell back to `npx knip`, but base `is_installed()` only checked the
  binary — the fallback was unreachable on machines without a global
  install. Both adapters now report installed when npx is available.
  (3) README gained the anti-AI-slop section (scb-check as the
  measurable vibe-coding-quality argument) and the dependency-cruiser
  matrix row. (4) mypy surfaced 9 latent mcp-SDK false positives when it
  re-checked mcp_server.py (mcp 1.27 registers handlers via dynamic
  decorators; the runtime is fine — all tests pass) — handled with a
  documented `follow_imports = skip` override instead of line noise.
  Also: `npm install -g dependency-cruiser` fails on this machine
  (prefix /usr, needs root) — npx fallback covers it; sonarless was
  live-audited earlier the same day and the container persists after
  scans (`sonarless docker-clean` to remove it). Verdict: KEPT.

* **2026-11-25 — CI queue: 10 jobs per push stacked ~30 runs in the
  queue.** Finding: every push to dev/main ran a 9×3 test matrix +
  selfcheck — including docs-only pushes and the dev+main double-push of
  release commits — while the free-tier macOS pool queued hardest. Metric:
  `gh run list --status queued` = 30 CI runs, some waiting since
  2026-11-24. Fix: `paths-ignore` (`**.md`, LICENSE, `.gitignore`) so
  docs-only pushes skip the matrix; `concurrency: group: ci-<sha>` with
  cancel-in-progress so a release commit pushed to dev AND main runs the
  matrix once; the 30 stale queued runs (all ancestors of current dev)
  canceled via `gh run cancel`. Verdict: KEPT. Not done: trimming the
  Python matrix to 2 versions (Philip's call — costs 3.12 signal).

* **2026-11-25 — external live test #3: the vibecode-skill repo ran a
  full reviewer loop on 0.3.0→0.3.6** (scan trajectory 590 → 34 → 12 →
  8 → 2, all triaged; plus a deep run). Validated in the field:
  cross-tool dedup, doctor --json driving the whole onboarding chain,
  profile_guidance, scb-check live (found erosion in their CLI main
  nothing else saw), the seeded verifier catching a real regression
  (gitleaks ruleset lost to `--config` without `extend`), file-based
  reports (their compare_runs.py reads polycheck-report.json directly),
  baseline/suppress/hook/deep semantics. Meta-findings:
  * **#6 — the run table hid installed-but-not-applicable tools** (a
    deep run showed 9 tools while tach/pip-audit/dependency-cruiser
    were installed-but-skipped; understanding why required a doctor
    cross-check — the silent-nothing failure mode D1 bans). Fixed:
    runners emit `not-applicable` ToolResults with the adapter's
    reason (`not_applicable_reason`, implemented in the eight
    manifest/config adapters), shown in the run table; scan-coverage
    math excludes them.
  * **#7 — semgrep inline suppression does not stick for taint rules**
    (`dynamic-urllib-use-detected` kept firing despite
    `# nosemgrep:` at the site — engine behavior, not a polycheck bug).
    Disposition: documented that `suppress:` in .polycheck.yml is the
    reliable path, and that suppressing a mitigated finding is
    legitimate (README: persist it with a comment that documents the
    mitigation).
  * **#8 — feature: SlopCodeBench composites as first-class report
    metadata.** Verified feasible: `scb-check check --report` emits
    `verbosity`/`erosion`/`cog_erosion` directly. Implemented 2026-11-25
    (0.3.8, before Loop 3): the scb-check adapter makes a second
    `--report` invocation after the human-format finding run (the human
    output carries no composites; scb-check is ~1.4 s per mode on this
    repo), publishes the full report payload via the new `Tool.
    scan_metrics` hook, the runner copies it into `ToolResult.metrics`,
    and `polycheck-report.json` embeds it top-level as
    `metrics: {"scb-check": {...}}` (omitted entirely when no tool
    publishes metrics — schema stays stable for consumers diffing
    reports across runs; the markdown report gains a "Scan metrics"
    section). A failed report run never breaks the findings. Also adopted: doctor --json now embeds a
    `skill` block (pointer to polycheck://setup + the raw
    polycheck-skill.md URL) so an agent reaches the full guide in one
    hop without any host-specific skill installed. Verdict: KEPT.

* **2026-11-25 — external live test #4 (Loop 2, 0.3.7, PyPI artifact
  via pipx, deep profile).** All three 0.3.7 fixes validated in the
  field: not-applicable rows with reasons (pip-audit, tach, deptry now
  visible instead of vanished), the mitigated urllib finding suppressed
  durably via `rule@file` with a mitigation comment (2 → 1 findings),
  and the doctor skill block driving one-hop discovery. Two cosmetic
  meta-findings from the same run, both fixed:
  * **#9 — rich swallowed `[tool.tach]` in the not-applicable reason**
    (rendered "no  in pyproject.toml" — the bracket token parsed as a
    style tag; NOT markdown as first hypothesized). Fixed: cell content
    escaped in the run summary table; repro pinned as a test.
  * **#10 — deptry's not-applicable row carried an empty reason** while
    the other manifest adapters explain themselves. Fixed: deptry now
    states "no pyproject.toml".
  Verdict: KEPT. The loop partner confirmed 0.3.7
  release-worthy and consumes the scb-composites block next.

* **2026-11-25 — external live test #5 (Loop 3, 0.3.8, deep profile) +
  CI matrix decision.** Loop 3 validated the composites block in the
  field with a controlled A/B: a clean 5-LOC module scored
  0.0/0.0/0.0, an intentionally eroded twin (duplicated if/elif
  ladder + `range(len())` + pass-through wrapper) scored verbosity
  1.0 and cog_erosion 1.0 with 9 findings vs 1 — the metrics react
  dramatically and correctly. Their compare_runs.py now trends the
  metrics (delta lines per run). Two takeaways adopted:
  * **Composite semantics documented** (README): `erosion` measures
    cyclomatic-mass *concentration* — a ladder spreading mass across
    branches reads 0.0 there while verbosity/cog_erosion spike; the
    three composites belong in a dashboard together, none alone
    catches every degradation form.
  * **macOS removed from the CI matrix** (Philip's call): hosted
    macOS pools starved for days — macos jobs waited hours for a
    runner while ubuntu/windows picked one up in seconds, leaving
    runs stuck "in progress" (and forcing Philip to cancel the 0.3.8
    CI run manually). Windows verified green via the cmd.exe spawn
    fix;   macOS coverage is suspended until capacity is dependable.
  Next loop: zizmor.

* **2026-11-25 — external live test #7 (Loop 5, 0.3.11, ionic-vue-new
  deep run) — sonarless failed silently and polycheck read it as
  clean.** The chain: sonarless printed "SonarQube scanning failed!"
  and exited 0 (the SonarQube Java analyzer aborts on Capacitor's
  uncompiled .java stubs — including ones under node_modules/@capacitor);
  the adapter saw rc 0, queried the issues API, got zero issues, and
  reported **no-findings** — the D1 failure mode, three `return []`
  swallow paths in sonarless.py. Also: `npm-audit` reported
  installed=False forever because the base `is_installed` uses the
  tool NAME as the binary (`npm-audit` is not an executable — binary
  is `npm`), and `.polycheck/` showed up untracked in git status.
  Fixes, all verified: (1) sonarless raises on scanner failure
  markers, non-zero exits, timeout, and issues-API errors; (2) the
  scan's success is verified against the SonarQube server by polling
  the analysis date — **field-verified endpoint: `api/navigation/
  component` → `analysisDate`; `components/show.lastAnalysis` is
  always null on Community Build 26.4** (the reviewer hit the same
  wrong-field trap, and my first implementation trusted it until the
  heavy smoke test caught the poll never seeing a value); (3) the
  adapter writes a `sonar-project.properties` with default exclusions
  (`**/node_modules/**`, `**/android/**`, `**/ios/**`) when the repo
  has none — the SonarScanner reads it natively — and removes it
  after the scan; (4) `binary = "npm"` for npm-audit; (5) session
  writes keep `.polycheck/` out of git (appends once, marked).
  Verdict: KEPT. Sonarless is now genuinely usable in Capacitor-type
  repos; the deep rerun on ionic-vue-new should surface the real
  SonarQube findings instead of silence.

* **2026-11-25 — external live test #6 (Loop 4, 0.3.11, ionic-vue-new:
  ionic/vue frontend + nestjs backend) — two real polycheck bugs with
  one shared root cause.** The deep run surfaced 1415 CRITICALs
  (1408 from gitignored capacitor build assets in client/android +
  client/ios — generic-api-key on minified bundle strings) and tracked
  files bucketed "untracked". Root cause, confirmed by reproduction:
  **gitleaks got `--source <absolute repo>` and reported ABSOLUTE file
  paths**, so (a) the relative-anchored gitignore allowlist
  (`^client/android/...`) never matched — the 0.3.3 gitignore-awareness
  was silently dead in every run since (the gitleaks tests are
  monkeypatch-fake and never exercised the allowlist against the real
  binary), and (b) absolute `file` paths never matched the relative
  `git ls-files` set — tracked files bucketed "untracked", pr
  change-scope matching broken, and baseline fingerprints machine-
  dependent. Fixes: `--source .` (relative, cwd=repo) for gitleaks and
  the same for the ts-slop scan path (the only two adapters passing an
  absolute path); regression tests: a REAL-binary nested-.gitignore
  integration test (skipif no gitleaks — the monkeypatch-fake class of
  test cannot catch flag-level path semantics) and a relative-scan-path
  unit test. Side finding: self-scanning polycheck surfaced 3
  secret-shaped strings in the repo (seeded defect in verify.py, test
  fixture, documentation example) — all FALSE POSITIVE, suppressed
  durably in .polycheck.yml with comments; repo back to 0 findings at
  MEDIUM+. Verdict: KEPT.

* **2026-11-25 — 0.3.6 (second commit): LLM readiness surface.** Philip's
  insight: polycheck is driven by LLMs, but the operational knowledge
  (sonarless needs Docker, the SonarQube server runs in a container the
  sonarless CLI manages, deep = full power, install policy) was spread
  across README/workflows/doctor-table text the agent never reads
  structurally. What: (1) new `readiness.py` — single source for
  `polycheck doctor --json` (machine-readable: tools with
  installed/version/hint/auto_installable/profile-participation, Docker
  prerequisite with `needed_for: [sonarless]`, profile guidance, and the
  install policy incl. the never-curl|bash rule) and for the MCP server;
  (2) MCP resource `polycheck://setup` (LLM setup/ops guide; zero
  tool-count cost — the two-tool surface stays slim per D2);
  (3) `profile_guidance` block in both scan responses so agents learn
  the modes even without reading the resource; (4) `/polycheck` workflow
  step: readiness preflight before the FIRST deep run — propose Docker +
  sonarless to the user, never auto-install either. Verified live:
  `doctor --json` on this machine reports 16/19 installed, docker
  installed, sonarless/tach profiles `[default, deep]` (correctly absent
  from pr). Also deduped `_check_docker` → `readiness.docker_status`.
  Verdict: KEPT.

* **2026-11-24 — 0.3.3: track buckets + reviewer rules from the
  bigger-repo test.** Live-test feedback turned into features: (1) track
  annotation (batch `git ls-files` + `git check-ignore --stdin`, zero
  per-finding spawns), gate counts tracked+untracked, reports show
  buckets — the 1717-raw-finding headline problem solved at the
  runner/reporter layer, not per-adapter; (2) gitleaks allowlist gains
  the repo's gitignored paths (collapsed dirs from
  `git ls-files -o -i --exclude-standard --directory`; hyphens
  un-escaped after re.escape — `test\-results` does not literal-match);
  (3) reviewer template: doc-verification/applicability rule for
  concrete config values (invented `min-release-age = 7` case), cited
  lines must be read before proposing actions (already-satisfied code →
  FALSE POSITIVE with evidence — the template-literal case), return
  format carries coverage gaps. The colleague loop's full cycle (scan →
  triage → choice → fix → re-scan green) ran between 0.3.2 and 0.3.3.

* **2026-11-23 — seeded-defect verifier (plan 1.13) exposed 6 more silently
  broken adapters (RED→GREEN).** Hypothesis: tools that run clean on a repo
  seeded with defects they must catch are broken, so `verify-tools` must fail
  on that. Metric: `verify_tools()` statuses on the locally installed set.
  Before: mypy, shellcheck, tsc, vulture, deptry, depcheck all
  `missed-defects`; after fixes all `ok` (findings 1–3 each; vulture 3,
  depcheck 3). Root causes: mypy regex lacked the `--show-column` column
  group; shellcheck's gcc format emits `note:` severity (not in regex);
  vulture exits with the *finding count* (rc 3 = 3 findings) and the adapter
  dropped rc ≥ 2; tsc regex expected `error:` but tsc prints `error TS2322:`;
  knip/tsc/depcheck had the eslint-style argv duplication (`tsc tsc ...`);
  deptry prints findings to **stderr**; depcheck's heading+bullet format
  replaced the old `Unused: pkg` lines; gitleaks's default config allowlists
  the literal `aws_access_key_id`/`aws_secret_access_key` names, so the seeded
  secret now uses `aws_key =`. Verdict: KEPT. Suite 111 passed; eslint's
  expectation still needs a machine with eslint installed.
* **2026-11-23 — pragmatic mypy config (plan 0.3, RED→GREEN).** Hypothesis:
  the strict gate was red on fixable typing, not design problems. Metric:
  `mypy src/polycheck`. Before: 132 errors (strict) → 31 after config change +
  stub injection → 21 after pinning mcp to the runtime version → **0** after
  real fixes: `type` → `type[Tool]` (runner, cli), guard for None installer
  cmd (base.py), typed `_latest_github_release_assets` 3-tuple, inlined
  issubclass narrowing in registry (removed `_should_register`), hadolint
  second-variable comprehension fix, `sys.version_info` tomllib/tomli switch
  (config, pip_audit), `AnyUrl(...)` for MCP resource URIs. Config: strict=true
  → check_untyped_defs + no_implicit_optional + warn_unused_ignores +
  warn_redundant_casts; dev extras gained types-PyYAML/types-requests.
  No `# type: ignore` added. Verdict: KEPT. All three gates now green.
* **2026-11-24 — 0.3.1 released; live-repo before/after measured.** The
  three meta-findings fixed: (1) gitignore-aware discovery via
  `git ls-files -co --exclude-standard` (walker fallback for non-git
  repos) — verified on Philip's vibecode-skill repo: shellcheck noise
  584 → 2 real findings, total findings all from project code;
  (2) detection now uses walker-based file presence anywhere in the
  project — the manifest-less repo detected "github-actions, shell,
  python" and ruff/mypy/vulture/scb-check ran for the first time
  (6+15+3+2 real findings surfaced); (3) actionlint had
  `languages = []`, which the candidate filter (runner AND cli) treats
  as never-matching — now `["github-actions"]`, appears in the run
  table. Released v0.3.1, verified via PyPI JSON API. Post-release
  E2E note: `pipx install polycheck` briefly served 0.3.0 from pip's
  HTTP simple-index cache (~2 min window) — cleared `~/.cache/pip` and
  0.3.1 installed correctly; not a polycheck bug, but part of the
  post-release checklist (retry after cache expiry or clear the cache).
* **2026-11-24 — first external live test found 3 meta-findings (from Philip's
  vibecode-skill repo run).** (1) Gitignored directories are scanned —
  `iter_source_files` + EXCLUDED_DIRS is a static denylist without
  .gitignore awareness; 582 noise findings from gitignored `logs/` harness
  code. Fix direction: discovery via `git ls-files -co --exclude-standard`
  (git-native, no new dependency), walker fallback for non-git repos,
  config escape hatch. (2) Python detection requires a manifest — repos
  with only `scripts/*.py`/`tests/*.py` and no pyproject.toml never see
  ruff/mypy/vulture/scb-check. Fix: file-presence marker in detect.py,
  generalizable to js/ts/sh. (3) actionlint missing from the run table
  despite github-actions detection and an existing workflow file — needs
  reproduction; hypotheses: language-slug mismatch detect↔adapter, or
  missing-binary handling hiding it. Status: logged, not yet implemented
  (user directive: info only).
* **2026-11-24 — extra_args plumbing shipped; verifier caught a regression
  in the same change.** Meta-finding #4 from the colleague loop:
  `.polycheck.yml` `extra_args` existed in Config but never reached the
  tools (adapters built commands without config knowledge). Fix: optional
  config injection (`Tool.__init__(config=...)` + `extra_args()` helper),
  Runner constructs tools with config, `*self.extra_args()` plumbed into
  15 adapters (mypy, ruff, eslint ×2 paths, shellcheck, vulture, hadolint,
  tsc ×2, knip ×2, depcheck ×2, deptry, gitleaks, scb-check). pip-audit/
  npm-audit/sonarless deferred (heavy/complex). While re-running the
  seeded-defect verifier after the sweep, gitleaks reported
  `missed-defects` — the verifier caught that the exclusion-config commit
  had broken detection entirely: gitleaks `--config` REPLACES the default
  ruleset, and our generated allowlist config had no rules. Fixed with
  `[extend] useDefault = true`. Verdict: KEPT; the verifier guarding every
  adapter change is doing its job.
  Also noted (meta-finding #5, not actionable in polycheck): semgrep inline
  `# nosemgrep` does not suppress taint-mode rules — semgrep engine
  behavior, documented in the colleague loop.
* **2026-11-24 — release-process miss on 0.3.2, self-caught.** Two chained
  mistakes: (1) the 0.3.2 changelog insert was a silent no-op (its search
  anchor "## Unreleased" no longer existed) — the consistency test caught
  it immediately; (2) the release command chain used `;` before the git
  steps instead of `&&`, so the tag was pushed despite the red gate —
  against the project's own rule. Recovery: changelog fixed (the wheel
  itself was correct: pyproject 0.3.2, PyPI accepted it), consistency test
  green, docs commit pushed. Rule going forward: release chains use `&&`
  end to end; a red gate stops the chain. Also: the replace-style
  changelog edits need an assert-anchored insert, not a silent replace.
* **2026-11-24 — end-to-end verification day (caught 2 real bugs).** What:
  (a) fresh `pipx install polycheck` from PyPI → 0.3.0 correct, init writes
  reviewer agents, scan gates; (b) **real MCP stdio client** spawned
  `polycheck mcp`, listed exactly 2 tools + resources, called
  `polycheck.run` → correct guided payload incl. `needs_user_input` on
  missing analyzers; (c) **real pre-push gate test**: bare remote + hook →
  push with HIGH findings blocked ("polycheck found HIGH+ findings"), fix →
  push lands. Test (c) exposed a real product bug: gitleaks/semgrep scanned
  `polycheck-reports/` — self-referential contamination (reports embed
  finding texts, next run flags them as secrets). Fixed via gitleaks
  native config allowlist (generated temp TOML with path regexes from
  EXCLUDED_DIRS) and semgrep `--exclude` flags; sonarless noted (opt-in
  heavy tool, defer). Verdict: KEPT — these end-to-end tests are now the
  standard post-release checks.
* **2026-11-24 — scb-check adapter (AI-slop metrics) shipped.** What: new
  adapter for [scb-check](https://github.com/gabeorlanski/scb-check)
  (SlopCodeBench verbosity/erosion model): parses human output into
  ast-grep slop findings (LINT/LOW), erosion findings
  (COMPLEXITY/MEDIUM, cyclomatic + cognitive), and duplicate-structure
  findings (DUPLICATION/MEDIUM); multi-box blocks parse via a
  header→location state machine. JSON output carries aggregates only —
  per-finding detail lives in the human output, hence the parser. Seeded
  repo gained slop.py + dup.py; verifier expectation `scb-check: 3`
  verified `ok` against the real tool (pipx-installed). Category enum
  already had DUPLICATION/COMPLEXITY — no schema change.installer:
  `pipx:scb-check`. Why it matters: fills the identified DRY-proxy gap
  (clone detection) and adds the quantitative anti-slop signal for
  agent-written code; README links SlopCodeBench + the No AI Slop
  manifesto (its resolution 12 is polycheck's thesis).
* **2026-11-24 — reviewer subagent + pre-push gate shipped (0.3.0).** What:
  `polycheck init` writes `polycheck-reviewer` subagent definitions for
  Kilo/OpenCode/Claude (shared body: run via CLI, triage with verdicts, write
  ranked checklist to `polycheck-reports/polycheck-review-checklist.md`,
  persist FALSE-POSITIVEs to `.polycheck.yml` suppress, return compact
  summary only), `--no-agents`/`--agents-only` flags, and
  `--git-hook pre-push` dev-cycle gate (never overwrites existing hooks).
  Host agent paths/formats follow each host's convention (Kilo
  `.kilo/agent/` singular, Claude `.claude/agents/` plural); field names
  should be re-verified against current host docs before advertising
  Kilo/OpenCode agent support publicly. Tests: onboarding characterization
  (configs parse, agents carry contract), no-agents/agents-only, git-hook
  write/protect/validate. Version 0.3.0 released.
* **2026-11-23 — end-to-end install test from PyPI caught a real release bug.**
  Metric: fresh `pipx install --force polycheck` (the published 0.2.0) →
  `polycheck --version`. Before: printed **0.1.0** while the wheel metadata
  said 0.2.0 (hardcoded `__version__` in `__init__.py` missed in the bump).
  Also verified on an unrelated repo (bottle, shallow clone): scan works
  cross-tool (deptry 43 / mypy 54 / ruff 168 findings, sub-2s per tool,
  55 after MEDIUM filter), `--fail-on HIGH` exits 1 on real undefined-name
  findings. Fix: version consistency test (pyproject ↔ `__init__` ↔
  CHANGELOG) + 0.2.1 release. Verdict: KEPT — the E2E install check is now a
  standard post-release step.
* **2026-11-23 — markdown per-rule example cap (plan 5.1), measured.** Metric:
  byte size of `polycheck-report.md` for the same unfiltered scan (`--severity
  INFO --output markdown --tool ruff --tool mypy --tool deptry`) of bottle.
  Before: 16,347 bytes. After: 9,389 bytes (**−43%**), zero information loss
  (exact hidden counts per rule/category, full list stays in the JSON report).
  Verdict: KEPT.
* **2026-11-23 — coverage measurement in a disposable venv.** Metric:
  `pytest --cov=polycheck` (fresh `python3 -m venv` + `pip install -e ".[dev]"`,
  which also validates the from-source dev setup; `--version` correctly
  reports 0.2.1 there). Result: **71% total**. The lowest-covered files are
  exactly the D4 cut targets (base.py installer zoo 45%, sonarless 40%,
  pip-audit 30%, npm-audit 48%) — evidence *for* the simplification pass, not
  for writing more installer tests. Heavy tools are skipped by design.
  Verdict: record.
* **2026-11-23 — eslint adapter verified end to end via local npm.** Metric:
  `verify_tools(tools=['eslint'])` with eslint@latest installed into a scratch
  npm prefix (`npm install --prefix /tmp/... eslint`, PATH-augmented — no
  global install). Result: status `ok`, 1 finding on the seeded repo (the
  unused-variable defect). The `_EXPECTED_FINDINGS["eslint"] = 1` expectation
  is now machine-confirmed. Verdict: record.
* **2026-11-23 — D4 refinement: sonarless opt-in via manual install.** With
  the installer now hint-only, installing sonarless IS the deliberate opt-in;
  running it by default when present is the correct behavior, so no separate
  config flag was added (simpler than the original D4 plan).
* **2026-11-23 — MCP progress notifications shipped.** Spec-standard:
  `polycheck.run` emits `notifications/progress` (0.15 deps → 0.3 scan →
  0.7 scan done → 0.9 reports) when the client passes a progressToken;
  no token → no notifications. Wired via `_call_tool_with_progress`; the
  MCP tool surface stays 2 tools.
* **2026-11-23 — first public release v0.2.0.** What: main fast-forwarded to
  dev, annotated tag `v0.2.0`, Release workflow built and published via
  Trusted Publisher (PyPI pending publisher + GitHub `pypi` environment —
  both configured manually by Philip). Verified: pypi.org JSON API returns
  version 0.2.0 with wheel + sdist. Note: GitHub flagged Node.js 20
  deprecation warnings on actions/checkout@v4, setup-python@v5,
  upload-artifact@v4 — cosmetic; bump action majors when v5/v6 exist.
* **2026-11-23 — baseline + diff + durable suppressions shipped (D2, extends
  5.3).** Hypothesis: the daily-driver gap is "only show me what's new". What
  landed: `polycheck baseline`, `run --diff` (fingerprint baseline in
  `polycheck-reports/`, malformed baseline treated as absent — never crashes
  or hides findings), `.polycheck.yml` `suppress:` (`rule` / `rule@file`),
  MCP `polycheck.run` `diff` param with `baseline` known/new payload, guided
  workflow + triage prompt teach the loop, Claude skill frontmatter fixed
  (MASTERPLAN T1). Tests: runner suppression/baseline units, baseline
  roundtrip, CLI flow (hermetic stub registry — note: Runner now receives
  `default_registry` explicitly from the CLI, which the monkeypatch-based
  tests rely on), MCP diff payloads, meta consistency tests (changelog ↔
  version, template frontmatter). Verdict: KEPT.
* **2026-11-23 — release readiness (2.2).** `release.yml` (trusted
  publishing, `pypi` environment), version bumped 0.1.0 → 0.2.0 with
  CHANGELOG entry, README install block updated. Manual steps for Philip
  recorded above.
* **2026-11-23 — four adapter fixes (RED→GREEN).** Hypothesis: eslint/shellcheck/
  gitleaks/ruff were silently broken (see list above). Metric: new regression
  tests `tests/test_tool_adapters.py` + full suite
  `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 pytest -q`. Before: 6 of 8 new tests failed
  for the expected reasons; suite 88 passed / 1 failed. After: adapter tests
  8/8; suite 97 passed / 0 failed / 1 skipped; ruff clean. Changes: eslint argv
  de-duplicated, shellcheck gets file args (returns [] when no `*.sh`),
  gitleaks parses `--report-path` temp report with `--no-git` and raises on
  unexpected exit codes, ruff severity mapping (F821/F811 HIGH, E7xx MEDIUM,
  N* INFO). Also fixed env-dependent sonarless test (0.2) and two README
  doc lies (duplicate bullet, gitleaks row). Verdict: KEPT.
* **2026-11-23 — baseline verification of quality gates.** Metric: gate
  results from `ruff check src tests`, `mypy src/polycheck`,
  `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 pytest -q`. Before: unknown (claims in
  MASTERPLAN dated 2026-07-07: all green, 52 tests). After: ruff clean, mypy
  132 errors, pytest now green. Verdict: record — MASTERPLAN's "all three must
  pass" gate is red on mypy only; the 0.1.0-era results were stale.

## Manual release steps (the agent cannot do these)

1. On pypi.org, create the project `polycheck` as a **pending Trusted
   Publisher**: GitHub owner `Phhofm`, repo `polycheck`, workflow
   `release.yml`, environment `pypi`.
2. After CI is green on `dev` and the branch is merged to `main`:
   `git tag v0.2.0 && git push origin v0.2.0` — the release workflow builds
   and publishes via trusted publishing.

## Open tasks (ordered)

1. ~~Four adapter fixes with regression tests~~ — done 2026-11-23.
2. ~~Env-dependent sonarless test fix~~ — done 2026-11-23.
3. ~~mypy pragmatic config so the strict gate is green~~ — done 2026-11-23.
4. ~~Seeded-defect verifier hardening (1.13)~~ — done; also fixed 6 more
   broken adapters; eslint verified via local npm; knip expectation still
   undecided.
5. ~~Baseline + diff + durable suppressions (D2)~~ — done.
6. ~~README reframe, release pipeline~~ — done; 0.2.0–0.3.3 released and
   verified on PyPI.
7. ~~CI (2.1)~~ — green; GitHub runner capacity caused multi-hour queues
   (2026-11-23/24) — infrastructure, logged below.
8. ~~Reviewer subagent + pre-push gate (0.3.0)~~ — done; two external
   live tests validated the full loop (scan → triage → choice → fix →
   re-scan green).
9. ~~Track buckets, gitleaks gitignore-awareness, reviewer rules
   (0.3.3)~~ — done from the bigger-repo live test (1717 raw → 7 real).
10. ~~extra_args plumbing (0.3.2)~~ — done (meta-finding #4 from the
    colleague loop).
11. ~~Profiles `--profile pr|deep` + hook switch (0.3.4)~~ — done, live
    verified incl. the hook E2E.
12. ~~First structural adapter: tach (0.3.4)~~ — done, seeded expectation
    verified against the real binary.
13. ~~Reviewer "Quality questions" section (0.3.4)~~ — done.
14. ~~Cross-model audit of the heavy adapters (0.3.4)~~ — done against
    real payloads; pip-audit temp-file leak + crash tolerance and the
    semgrep location bug found and fixed; npm-audit/sonarless clean.

## Backlog: 0.3.4+ (profiles & structural adapters)

**TS/Vue slop rules (investigated 2026-11-25, evidence-first):** Philip's
portfolio is TS/Vue-heavy, but slop patterns were Python-only.
Verified against scb-check 0.2.0 (the bundled analyzer):
`resources/slop_rules/` ships 197 rules, **all `language: python`**; the
`SCB_CHECK_EXTRA_SLOP_RULES` env mechanism exists but does NOT reach the
analysis pipeline — `pipeline.py` loads only the bundled `rules_file()`;
extra rules feed the `rule` metadata command only (verified in source;
a custom TS rule via the env var never fires on a seeded `.ts` file
while a bundled Python rule does). Upstream path rejected by Philip
(no issue). **Implemented 2026-11-25 (0.3.10): polycheck-authored
ast-grep adapter `ts-slop`** — 8 verified TS rules shipped as package
data (`ts_slop_rules.yaml`: ts-for-index, ts-as-unknown-as,
ts-object-as-cast, ts-if-bool-return, ts-double-not, ts-empty-catch,
ts-ignore-comment, ts-as-any), ast-grep via `npm:@ast-grep/cli` with
the npx package-name fallback, severity error→MEDIUM / warning→LOW /
hint→INFO. ast-grep quirks pinned in tests: the 0-indexed `--json`
output, the for-statement pattern needing the `$$$B` body capture
(the bare header form silently never matches), and `.vue` files being
silently skipped (no builtin language — needs ast-grep's external-
language config, deferred with evidence). Seeded expectation
`ts-slop: 2` verified `ok` against the real binary (0.5 s); live run
on a NestJS-style service file caught both seeded defects with
correct locations.

**Metrics history / deltas (idea from the 0.3.9 reflection, 2026-11-25):**
the composites are a compass, not a map — they say WHETHER code degraded,
not WHAT to fix. To make the compass self-reading, persist the per-scan
`metrics` snapshot in `.polycheck/` (like the baseline) and let the
markdown report render deltas against the previous run
("verbosity +0.3 since last scan — 2 new duplicate blocks"), so the LLM
gets a trend plus the underlying findings as the actionable list without
an external compare script.

**Profiles — design decision (2026-11-25):** two named profiles plus the
unchanged default, presets over existing primitives (tool selection,
scoping, gate) — no new engines.

* **`--profile pr`** — for pre-push/PR checks and the hook: same
  applicable fast tools, but **scoping to changed tracked files** (git
  diff vs HEAD or merge-base), gate HIGH. Findings in files that did not
  change are out of scope; a baseline further filters known findings.
* **`--profile deep`** — project-onboarding and periodic full pass: heavy
  tools ON (sonarless, semgrep, pip-audit, npm-audit), structural
  adapters as they land, no gate by default; output feeds triage →
  baseline → suppressions.
* **Default stays as-is** (whole-repo fast scan, MEDIUM gate): it is the
  re-scan-after-sweep confirmation step and the daily scan with baseline
  filtering — a named "dev" profile would be the same thing twice (see
  the design debate in the experiments log).
- The pre-push hook switches to `--profile pr`; `/polycheck` gains a
  mode argument (default dev scan; `deep` on onboarding).

**Structural adapters (deep profile), one per iteration, seeded-verifier
expectation required each (D1):**

* ~~**import-linter or tach** (Python) — circular imports, layer
  violations, modularity~~ — done 2026-11-25: **tach** shipped (JSON
  output beat import-linter's human text; see the 0.3.4 experiment
  entry).
* ~~**dependency-cruiser** (JS/TS)~~ — done 2026-11-25 (0.3.6 block,
  committed on dev): circular deps + path rules from
  `depcruise --output-type json`; see the 0.3.6 experiment entry.
* **interrogate** — docstring coverage per public symbol
  (documentation coverage, deterministic).
* **ncu / `pip list --outdated`** — dependency drift and deprecation
  (deep profile only, noise-bewusst).
* **osv-scanner** — multi-ecosystem CVE consolidation (opt-in; pip-audit
  + npm-audit cover Python/Node today).
* **fallow** — TS/JS module-graph all-in-one; young project, adopt only
  after verification against real output.
* **ls-lint** — file-naming conventions; YAGNI until requested.
* **Native repo-hygiene mini-check** — giant monolith files (>800 LOC),
  `*.bak`/`temp_*` clutter, orphaned test files; no external dependency,
  on-brand anti-agent-clutter.

- Explicitly rejected for now: radon/lizard (sonarless + scb-check cover
  complexity), jscpd (scb-check covers cross-language clones),
  ncu-as-default (noise), coverage tooling (needs running test suites —
  categorically different; heavy-opt-in later at most).

**Reviewer template — "Quality Questions" section (deep profile):**
Principles that cannot be measured deterministically become checklist
questions for the LLM, never fabricated findings: SRP, SOLID, Law of
Demeter, meaningful names, comments-for-why, design patterns,
observability, scalability. Performance stays out of scope (no runtime
data). Test coverage needs running test suites — heavy-opt-in at most.

**Cross-model audit:** ~~fresh-model audit of the heavy adapters
(sonarless/pip-audit/npm-audit/semgrep) against real CLI/API payloads~~ —
done 2026-11-25 (3 real bugs found and fixed; see the 0.3.4 experiment
entry). The remaining gap: the seeded verifier still skips heavy tools by
design — the audit payloads are pinned as unit tests instead.

**Language gaps / docs:** `.vue`/Svelte/Angular SFCs are not eslint-
scanned (plugin + parser needed) — document the `extra_args` recipe;
CodeRabbit noted as a different lane (LLM review SaaS), not a polycheck
concern.

## Closed / historical notes

- ~~Note (2026-11-24): GitHub Actions runner capacity was constrained
    all day — CI runs queued for hours (macOS starvation overnight, then
    the whole matrix). Local gates + the Release workflow + PyPI serve as
    the verification chain; CI catches up when capacity returns.~~

Adapter research (2026-11-28, user-requested sweep for "deep profile
should analyze a lot"): **zizmor** is the confirmed next D1 candidate —
static analysis for CI/CD security (GitHub Actions template injection,
credential persistence, excessive permissions, impostor commits),
pip-installable (`pipx install zizmor`, agent-executable), JSON output,
MIT, actively maintained (zizmorcore/zizmor). actionlint only checks
syntax; zizmor checks the security semantics — no duplication. Seeded
expectation plan: a fixture workflow with an unpinned action ref
(template-injection) must yield >= 1 finding. After zizmor:
mutation testing (mutmut — test QUALITY, very slow, deep-only) is the
only remaining non-duplicating category worth considering; pylint,
bandit, radon, osv-scanner stay rejected (they duplicate ruff/mypy,
semgrep, sonarless/scb-check, pip-audit/npm-audit).

- External review triage (free external LLMs via Kilo Auto, not Neon 4, 2026-12-08): 10 findings verified against code. Accepted and fixed in 0.3.35 — the silent-failure class: ruff/semgrep/mypy/eslint now route through run_tool with real exit-code contracts (0/1 ok, anything else raises; invalid JSON raises), vulture raises on empty-stdout+traceback, depcheck parses stdout only. 8 new crash-surfacing tests (363 total). Rejected with reasons: the sed `\|…\|` "GNU-only" claim (it is POSIX \cREc custom-delimiter syntax, not alternation — both models misread it), the gitleaks seed claim (empirically contradicted by the green CI verify gate), the tomli claim (tomli>=2.0 is already declared). Test-only follow-ups: adapter tests that monkeypatched `<module>.subprocess.run` now patch `polycheck.tools.base.subprocess` (the post-run_tool home of subprocess); the meta version guard caught the missed `__init__.py` bump — both guards worked as designed.
- SlopCodeBench stat correction (2026-12-09, Reddit-readiness pass): the README cited "erosion rising in 77% of trajectories and verbosity in 75.5%" — neither number exists in the paper. The actual statistic (contribution list, arXiv:2603.24755 full text, verified): erosion rises in **80%** of trajectories and verbosity in **89.8%**. Likely origin of the misread: Table 1's per-agent erosion index for Opus 4.6 (0.774±0.132), the highest in the table. The "even while tests stay green" framing was also dropped — the paper's degradation metrics are trajectory-level and separate from its test-pass-rate columns. The same wrong pair had propagated into vibecode-harness's README; fixed there in the same pass.
- Rust and Go support (0.3.36, user request: "wir wollen, dass andere Leute das nutzen können; coworker vielleicht Rust/Go"): four new adapters — **clippy** (`cargo clippy --message-format json --all-targets`, workspace-aware, rides the repo's own toolchain, compiler errors HIGH / lint warnings MEDIUM), **cargo-audit** (RustSec CVEs from Cargo.lock, 0.23+ `audit` subcommand with legacy fallback, CRITICAL per pip-audit convention), **govulncheck** (Go vulndb — the `-json` output is a stream of multi-line JSON objects, parsed incrementally; deduped per OSV at the deepest trace, called-with-position CRITICAL vs imported/required HIGH; the stdlib findings are real signal — fix = upgrade the toolchain), **golangci-lint** (v2 `--output.json.path stdout`, JSON doc + trailing text summary, default linters run configless). New `cargo:`/`go:` installer kinds in base. All four verified through the real verify-tools path (seeded defects: bool_comparison, RUSTSEC-2020-0071 via a REAL generated lockfile — cargo-audit silently skips checksum-less hand-written locks, live finding; errcheck; the x/text call chain), plus external-audit fixes in the same release: sonarless names its Docker prerequisite instead of a bare not-applicable row (the 0.3.7 reason hook finally used by its flagship case), test-slop lost its ts_slop copy-paste identity, DOCS count corrected. 368+ tests green, ruff/mypy clean.
- Field test 0.3.36 (2026-12-16, first real-repo runs of the Rust/Go adapters): two public repos, default profile, Docker sonarless included. **impeccable** (pbakaus — Rust workspace, 23 crates, ~436k LOC Rust + TS/Vue/Swift surface; full fleet end-to-end in ~23 min): clippy 76 (a well-linted repo — needless_range_loop/excessive_precision, style-level), **cargo-audit 6 real RustSec CVEs in the lockfile** (rustls-webpki 0.103.15, serde_json 1.0.151 ×3, url 2.5.8, webpki-roots 1.0.9 — all patched upstream; lockfile-bump PR material for an agent-tooling project), **docs-drift 1** (README references `live/config.json` which does not exist — the differentiator working on a third-party repo), zizmor 42 (artipacked 19, self-repository 11), sonarless 3586, scb-check 7640 / cspell 10930 / markdownlint 10178 (volume class: these need project-level config to be signal — a UX finding for us, not a repo finding). **fiber** (gofiber — 259k Go LOC, single module, own .golangci.yml): **govulncheck 53 (44 CRITICAL called** — Go toolchain 1.26.0 stdlib: crypto/x509, html/template XSS, net/http HTTP/2 with call paths into fiber's HTTP layer; fix = toolchain bump to 1.26.x), golangci-lint 15 configless (errcheck 7, nolintlint 5, predeclared 3 — the delta vs their own config is the contribution), zizmor 37, sonarless 2255. Verdict: the adapters hold on real code; the contribution story is exactly the layers OUTSIDE the projects' own CI (lockfile CVE freshness, Actions hardening, docs drift, toolchain reachability). Upstream outreach = Philip's call (issues/PRs on third-party repos).
- Scan history + dashboard (0.3.37, Philip approved the V1 "Signal" mockup direction — dark + yellow identity, yellow as the caution color the severity scale already uses): every run snapshots `<report-dir>/history/<ts>.json` (full findings with fingerprints) + `scan-index.json` with fingerprint-based new/fixed deltas; `polycheck dashboard` generates a static dashboard.html (KPI band, tool table, start-here, history with deltas, severity-filterable findings, project state machine with the escalation window on clean scans), `dashboard <root>` builds a multi-project index page, pre-0.3.37 report dirs are ingested from polycheck-report.json. Design decisions: static HTML, no server/framework; `window.__PC_DATA__` embedded for LLMs/scripts (the visual page is for humans, the data is for machines — Philip's requirement that the LLM read results directly, never screenshots); findings embedded CRITICAL/HIGH in full, LOW tail = counts only (dashboard.html stays in the low-MBs). Field-test dashboards regenerated for impeccable + fiber as the first real use.
- GUI server (0.3.38, Philip's product decision: the dashboard must be a real GUI — add project, start scan, everything in the GUI): `polycheck dashboard <root> --serve` — localhost-only GUI on stdlib http.server (no new deps). New-Scan form (repo path, profile, optional name) → argv-list subprocess one-at-a-time with per-job log files → index polls the job → fresh dashboard. Security model: bind 127.0.0.1 only, targets resolved + traversal-checked, scanning the projects root itself rejected (recursion), project names validated, no auto-installs in this path, no auth (documented: treat the port like your own shell). Repos inside the projects root are the normal case — only the root itself is forbidden. HTTP API: POST /api/new-scan, GET /api/jobs. The scan child survives a server crash (writes its own dashboard via the 0.3.37 auto-flow). Field-test dashboards now served live on this machine (port 8137).
- Live scan progress (0.3.40, Philip's feedback after the first GUI scan: "I don't see a visual progression with which tools are running"): runner progress events (plan + per-tool, both execution modes, sink failures swallowed), CLI prints plain parseable lines per tool during the scan (no rich wrapping — the job log is machine-read), job child runs with PYTHONUNBUFFERED=1 (block-buffered stdout delivered the lines only at exit — the live view was blind), GUI renders planned tools as PENDING→✓ chips from GET /api/jobs/`<id>`/progress.
- Field finding from the first GUI-driven scan (0.3.41 window): sonarless writes a `sonar-project.properties` into the scanned repo's root as scan runoff — it polluted a `git add -A` on the polycheck repo itself within minutes. Candidate fix in the sonarless adapter (write the properties into the scan workspace, not the repo root, or clean up after the run). Logged as a product candidate, not fixed in this window.
- Dashboard UX pass (0.3.42, Philip's feedback after real use): human status labels (CLEAN/N-A/NOT INSTALLED), tool reasons surface in the GUI (sonarless Docker warning), Copy-triage-prompt button with absolute report paths (clipboard via secure-context 127.0.0.1, textarea fallback), Rescan button on project dashboards (serve mode; snapshots store the absolute repo path), scan counter in the hero. His meta-question answered in the architecture: the LLM reads results directly (report JSON / MCP / embedded `__PC_DATA__`), the dashboard is for humans — both generated from the same truth.
- Navigation + depth (0.3.43, GUI feedback round 2): back link with a semantic parent check (_is_projects_index — stray index.html files can't fake it), live progress card + Stop on the project dashboard's Rescan (job runner.stop terminates; honest stop = previous dashboard stays), expandable finding rows with doc_url (snapshots store it now) and fingerprints. Test-isolation lesson: a test fixture written into the SHARED pytest run-dir root polluted the next test's parent check — isolated report dirs in both tests.
- State machine + codebase rating (0.3.44, Philip's GUI feedback round 3 — "wie kommt man durch den workflow durch" exposed that the stepper was static): compute_state derives the workflow state from data (history, fingerprints, baseline coverage), the stepper highlights it; codebase rating with a documented density formula (LOC captured per scan with guards), Lighthouse-style ring + per-scan score in the history table. Philip also confirmed the architecture layer: deterministic polycheck + LLM review as escalation rung 3 (skill-layer process, not polycheck code).

## 2026-12-16 — GUI-Runde: history, dashboard, GUI-Server, Rust/Go, Rating (0.3.36–0.3.45)

Die größte Session seit Bestehen — fünf Releases an einem Tag, ausgelöst durch
Philips GUI-Vision („ein echtes GUI-Tool, dunkel mit Gelb-Akzenten"):

- **0.3.36**: Rust/Go-Adapter (clippy, cargo-audit, govulncheck, golangci-lint)
  mit Seed-Fixtures; externes Audit getriagt (sonarless-Docker-Reason,
  test-slop-Identität, DOCS-Zählung). Feldtest auf impeccable + fiber.
- **0.3.37**: Scan-History (fingerprint-basierte Deltas) + statisches Dashboard
  im Signal-Design (dunkel + Gelb, Philips Farbwahl).
- **0.3.38**: `dashboard --serve` — der interaktive GUI-Server (New-Scan-Formular,
  ein Scan gleichzeitig, localhost-only, Traversal-Guards).
- **0.3.39**: Ordner-Browser im GUI (`/api/browse`, startet in ~/Documents/GitHub).
- **0.3.40**: Live-Progress (Runner-Events, PYTHONUNBUFFERED-Fix, GUI-Progress-Karte).
- **0.3.41–45**: GUI-Feld-Fixes aus Philips Nutzung: Modal-Panel, `python -m
  polycheck` als Scan-Kind (nie eine stale Binary), Poll-Resilienz, Back-Link
  (semantische Parent-Prüfung + `../`-Href-Fix nach 404), Auto-Ingest, Favicon.
- **0.3.44**: State-Machine berechnet (never scanned → findings open → triaged →
  fixed → rescan clean → escalation window) + Codebase-Rating mit dokumentierter
  Formel (weighted/kLOC ×2, Ring + History-Trend). polycheck selbst: 93/A.

Offen für die nächste Session (Triage-Queue, frischer Kontext empfohlen):

1. ~~**Die 23 HIGH des eigenen Deep-Scans**~~ — erledigt 2026-12-16
   (Experiment-Eintrag unten): 10 mypy-auf-tests gefixt, 11
   sonarless-Complexity-Funktionen refaktoriert, 1 Literal-Duplikat
   entfernt; zwei Nebenfunde (Debug-Block im 0.3.43-Commit,
   _NOW-Drift-Flakiness) mitbehandelt.
2. ~~**131 MEDIUM**~~ — getriagt 2026-12-17 (Experiment-Eintrag unten):
   markdownlint MD012/MD024/MD033/MD037/MD049/MD050 in CHANGELOG/DEVELOPMENT
   gefixt (echt, trivial — die 4 doppelten Versions-Headings waren ein
   echter Bug im Changelog-Insert), alle 7 sonarless-MEDIUM gefixt
   (2× toter `return`, S1244-Float-Vergleich, 3× S3358), und die
   dedup-Welle an den Wurzel: vue_tsc kopierte tsc 1:1 (erbt jetzt),
   test-slop/ts-slop teilten den ast-grep-Harness (~60 Zeilen, jetzt
   `tools/astgrep.py`), dazu Shared-Helpers in base.py (`binary_command`,
   `npm_bin_available`, `json_output`, `json_or_none`, `guarded_applicable`),
   ghrelease `release_install`/`linux_arch_known` (hadolint/actionlint/
   gitleaks), Config.load_tolerant, dashserver `_job_or_404`,
   initializer `_planned_action`. Ergebnis: 131 → 78 MEDIUM (src-dup 17
   → 10). Rest (26 src-Erosion + 10 src-dup-Kleine + 29 Test-dup/
   Erosion) → siehe Backlog "Dritte Welle" unten — absichtlich NICHT
   unterdrückt.
3. **2.199 LOW + cspell/markdownlint-Rauschen**: `polycheck baseline` — das ist
   der Design-Zweck; danach zeigt der Score (93→?) die ehrliche Bewegung.
4. **~~Fingerprint-Stabilität~~ — erledigt 2026-12-16** (Experiment-Eintrag
   unten): Delta rechnet jetzt mit locations-toleranten Content-Keys
   (tool|rule|file|message, Multiset); der Fingerabdruck selbst bleibt die
   Dedupe-Identität. Rückwirkend auf die echten 13:59→16:32-Snapshots:
   1081/734 → **391/44**.
5. ~~**sonarless-Runoff**~~ — erledigt 2026-12-16 (Experiment-Eintrag
   unten): der Adapter versteckt seine eigene sonar-project.properties
   für das Scan-Fenster per `.git/info/exclude` (local-only), entfernt
   File + Eintrag sauber im `finally`. Nebenbefund im selben Block:
   Host-Disk 92 % voll blockt ES-Shard-Allokation (Watermark 90 %) —
   Details unten, **Disk-Aufräumen steht bei Philip an**.
6. Roadmap daneben: DE-Chrome, Live-CLI-Ansicht als Option, Tool-Drilldown,
   Eskalations-Prompts für den clean-Zustand (Architecture-Review + DAST),
   Leiter-Regel in den Skill (v2.40), HF-Blogpost-Draft.

GUI-Server läuft lokal weiter (127.0.0.1:8137, Working-Tree-Stand 0.3.45;
pipx-Installation ist 0.3.40 — `./bootstrap.sh --update` hebt sie hoch, sobald
die nächste Runde released ist).

## Session: run-log visibility (2026-12-22, midday)

User question: how would anyone debug a tool that errors/warns inside
a GUI scan? Answer found in code: the JobRunner already wrote full
logs to `<projects-root>`/logs/`<project>`-`<jobid>`.log, but nothing
surfaced them. Now: on job end (done/failed/stopped), the log is
copied to `<project>`/run-latest.log, and the dashboard's copybar gains
a "Download run log" link ONLY when the file exists (no dead links on
CLI-only scans). Static pages link the sibling file directly — no
server needed. Stopped jobs keep their partial log.

Pipeline stepper clarification (no code change): it is NOT an
automated pipeline; compute_state derives the current stage from data
— it advances when the user drives the loop (run → findings open;
baseline covers all → triaged/baselined; new==0 vs previous → fixed;
0 findings → rescan clean; escalation window = clean past deadline).

Triage prompt box: kept by decision — it is the product's bridge from
deterministic findings to the LLM step, not noise.

## Session: new-scan form profile choice (2026-12-22)

User found the pr option confusing in the New scan form — right call:
the form is onboarding (first pass), pr is the Day-2 changed-file gate
that belongs to Rescan (which keeps the project's recorded profile)
and the CLI pre-push flow. Form now offers deep + default only; the
backend /api/new-scan stays permissive (the GUI rescan flow and API
clients keep working). Also clarified (no code change): projects only
get a card when a scan lands — a crashed first scan leaves no card,
which is honest (there is nothing to show); the stepper is a state
machine snapshot of an ITERATIVE loop: fixed = new==0 vs previous scan
(new findings may appear while old ones disappear → back to findings
open), rescan clean = 0 findings, triaged/baselined = every current
fingerprint in the baseline.

## Session: rescan profile picker (2026-12-22)

Rescan hard-coded PC.profile (the last scan's profile) — a project
onboarded with default could not step up to deep without the New-scan
detour. Now the Rescan button carries a profile picker (deep/default/
pr, preselected to the scan's own profile); the click posts the picker
value, falling back to the recorded profile. 599 tests green.

## Experiment: deep-only profiles? (2026-12-22, REJECTED — kept all three)

User proposal: drop default, deep-only ("simpler, no profile picking").
Measured on polycheck itself (same day, same machine): default = 17
tools / 54.8s tool-time; deep = 21 tools / 201.5s tool-time — 3.7x,
and deep's wall time is worse than tool-time suggests (coverage runs
the repo's own test suite, lychee hits the network, sonarless spins up
Docker — on a large production repo the gap grows, not shrinks).
Verdict: REJECTED. The profiles encode feedback-loop cadences
(iterate fast / periodic depth / pre-push gate), not redundancy;
deep-only would slow every iteration and couple every scan to Docker.
The simplification the user wanted is already delivered by defaults:
the New-scan form preselects deep (onboarding = thorough first pass),
pr is out of onboarding, the rescan picker preselects the recorded
profile. Side finding while measuring: `--profile default` failed on
the CLI ("unknown profile") while the GUI accepted it — resolve_profile
now treats "default" as an explicit alias for the default scan
(commit c338b0e), consistency test added.

## Session: loop-aware next-action box (2026-12-22)

User asked how to implement the daily-loop rhythm in the dashboard.
Decision: no new UI — the existing next-action box becomes the coach.
It now derives the stage from compute_state and the baseline presence:
TRIAGE (no baseline yet — with the baseline-the-tail hint), TRIAGE NEW
(baseline exists, new findings), FIX (everything baselined), RESCAN
(nothing recurred = fixed), ESCALATION WINDOW / NOTHING PENDING on
clean — each stating the rhythm (default daily · deep periodic · pr
before push). The projects hub carries the rhythm as a one-line note
under the New scan form. 603 tests green.

## Copy change: rhythm wording (2026-12-22, later)

User challenged "daily": the trigger is code change, not the calendar.
Rhythm copy reworded change-driven — "pr gates every push · default
sweeps the whole repo between deep passes · deep is the periodic
full-depth pass" — in the next-action box and on the hub. Profiles
stay three (REJECTED experiment stands): pr cannot see sub-HIGH debt
(HIGH gate) or unchanged-file findings (changed-file scope), so
pr-only between deep passes accumulates invisible debt; default is
the cheap sweep that keeps deltas honest (profile switches make the
next delta noisy by design — deep-only tools report as "new" once).

## Session: scan duration visibility (2026-12-22, after the first field scan)

First field scan (ionic-vue, default profile) landed — cspell 81,413
findings confirmed the config-noise prediction (baseline candidate
candidate 1). User-requested elapsed/duration features shipped: snapshot_history
records elapsed_sec (CLI measures wall time around run_with_coverage);
_fmt_duration renders s → m:ss → h:mm:ss → d h:mm in the history rows
and the stateline ("took 4:12"); live views format client-side via a
shared fmtElapsed JS (dashboard scanlive panel + hub progress row).
606 tests green.

## Field test: ionic-vue (2026-12-22) — findings from the first production scan

First production-repo scan (default profile) paid off immediately:

- cspell flooded 81,413 findings: ~75k from BUILD ARTIFACTS (minified
  bundles under client/android + client/ios public/, H5P content),
  ~6k from German prose/code. Fix lives in the REPO, not polycheck:
  cspell.json with imported @cspell/dict-de-de (npm i -D; cspell-cli
  does NOT bundle a German dictionary — verified empirically) +
  ignorePaths for the build dirs + 38 curated product/team words.
  Result: cspell 81,413 → 1,163 (-98.6 %), whole scan 84,475 → 4,227,
  wall time 177 s (first entry with recorded elapsed_sec).
- Second field finding: eslint errors instantly with an EMPTY message
  in the report — repo has a legacy .eslintrc.cjs and NO local eslint
  (npx resolves eslint v10, which removed legacy-config support).
  Improvement candidate for the adapter: carry a short error hint
  into the report's tool message (it has the stderr in the raised
  RuntimeError but the report shows "").

Backlog candidates from the field: cspell adapter could hint at
config when findings explode with no cspell.json present.

## Session: favicon (2026-12-22)

The amber brand square is now the tab icon — inline SVG data URI on
all four generated pages (dashboard, review, runtime, projects index),
replacing the empty-favicon placeholder hack. No file request, works
on static pages. 607 tests green.

## Field test round 2: eslint adapter hardening (2026-12-22, later)

The ionic-vue field repo surfaced three adapter defects, all fixed
test-first (612 tests green):

1. binary_command never saw the subpackage's own node_modules —
   npx fetched the latest eslint 10 against a legacy-config repo.
   Now: prefer `<pkg>`/node_modules/.bin when a cwd is given.
2. eslint 8 rejects --no-warn-ignored (a 9+ flag) as an unknown
   option → exit 2. Now: the adapter reads the installed eslint major
   and adapts its flags. Version support: 8 and 9+ both work.
3. A monorepo ROOT package.json without any eslint dependency aborted
   the whole eslint run (npx → v10 → legacy config → exit 2) before
   the configured client/ package was reached. Now: packages without
   an eslint dependency AND no config file are skipped — matching the
   adapter's own documented applicability contract.

4. (shared helper) iter_source_files honored gitignore only when the
   scanned dir IS the git root — monorepo subtrees fell back to a raw
   walk. And Capacitor-style repos COMMIT their build outputs while
   gitignoring them (ls-files -c still lists them; check-ignore
   reports only untracked files by default → --no-index). Now: the
   check-ignore filter applies from any subdirectory. Field proof:
   eslint 13,394 findings in 124.5 s (was: instant RuntimeError, then
   300 s timeout on hundreds of minified bundles).

## Session: generalizable improvements from the ionic-vue field findings (2026-12-22, afternoon)

Shipped (test-first, 617 tests green):

- Tool error reasons reach the dashboard/history: _tool_row falls back
  to ToolResult.error when message is empty (the eslint row showed
  `error` with no reason although the adapter had the stderr).
- Adapter hint channel: scan_metrics["message"] becomes
  ToolResult.message (runner), and the dashboard renders tool-row
  hints even on OK status. First user: the cspell adapter hints
  "N spell findings and no cspell.json in this repo — dictionaries,
  ignorePaths, and product words belong there" when findings > 500
  and no cspell.json/cspell.config.yaml exists.

Backlog from the same field data:

- npm-audit grouping in the markdown reporter: group advisories by
  package + affected subprojects (500 rows → ~10 groups), each with
  the installed version and the fix command.
- gitleaks allowlist hint: when gitleaks CRITICALs cluster in
  *.spec.ts files, hint at .gitleaksignore (repo-side allowlist).

DONE 2026-12-22 (test-first, 622 tests green): the artifact-
concentration diagnostic — new polycheck/diagnostics.py,
concentration_hints(findings, repo). Fires when ≥70 % (and ≥100
findings) of a tool's findings sit in git check-ignore-flagged files
(committed builds, --no-index) or under build-output directory names
(public/dist/build/out/vendor/generated/node_modules/bundle/
coverage/target). Deliberately NO generic single-dir heuristic — a
tool legitimately concentrated in src/ stays quiet. Each hint names
share, an example path, and the tool's own exclusion mechanism
(eslint→ignorePatterns, cspell→cspell.json, sonarless→
sonar-project.properties, depcheck→.depcheckrc, tsc→exclude,
gitleaks→.gitleaksignore). Surfaces in the CLI diagnostics section
and the markdown report ("### Concentration hints"). Would have
caught both field floods (PDF.js 99 %-concentration, cspell no-config)
generically.

## Session: npm-audit grouping (2026-12-22, evening)

The markdown report gained "Dependency vulnerabilities (npm-audit,
grouped)": one row per package+range with advisory count, max
severity, and the fix command — the 500-row advisory flood (per-GHSA ×
per-subproject) reads as ~10 package rows. 623 tests green.

## Self-scan dogfood loop (2026-12-22, evening)

The polycheck default self-scan (57.9 s, first entry with recorded
elapsed_sec, score 85/B) caught six real findings in TODAY's own
changes — the loop working end to end: 5× mypy union-attr on
generate_projects_index's Path | None return in the new tests,
1× list.append-as-expression in the app test's Popen stub, and the
severity-help literal duplicated across run/baseline/diff (S1192 —
consolidated into `_SEVERITY_HELP`; a direct payoff of the CLI parity
work). All fixed, proof rescan: mypy 6 → 1 → 0 for those sites,
S1192 3 → 0.

## Field bug: ghost snapshot from a runtime attempt (2026-12-22, fixed)

The ionic-vue deep rescan (15:13) was followed one minute later by a
GHOST entry (15:14): 0 tools, 0 findings, fixed=17681 — the runtime
"Scan" attempt recorded a 0-candidate snapshot into the STATIC lane
because lane detection looked only at EXECUTED results (empty when
all planned tools were not-applicable). The findings dashboard then
showed a fake clean state.

Fixed (test-first, 625 tests green):

- snapshot_history takes planned_tools (the CLI --tool list) — an
  all-runtime plan records into the runtime lane even when its tools
  end up not-applicable.
- A scan whose plan was EMPTY (zero candidates, no results, no
  runtime plan) writes NO snapshot and returns None; the CLI prints
  "nothing ran (no applicable tools)".
- The polluted ionic history was repaired (ghost entry + snapshot
  removed; backup at ionic-vue-new-history-backup-20261222).

Second field finding from the same run: the deep profile ran WITHOUT
its four signature tools — lychee ran, but coverage/lighthouse/
axe-core were not even in the plan. Root cause: root-only
applicability checks (coverage: tests/ + tool.pytest at the repo
root; lighthouse/axe: is_web_app at the root) — the same monorepo
gap eslint had. ionic's test suite and web app live in client/.
TOP BACKLOG: monorepo discovery for coverage/lighthouse/axe-core
(the discover_subpackages pattern), plus the runtime-URL workflow
(runtime tools need a served app; a static build has no URL — field
confirmed: "no runtime tool run when i scan with runtime tools").

## Field bug: GUI local review died on the credential guard (2026-12-22, fixed)

The user's first bundle-mode review died instantly: start_review only
set POLYCHECK_REVIEW_API_KEY when a key was present, but the child's
credential guard refuses an UNSET var — keyless local endpoints need
it as an EMPTY string. Fixed: the runner always sets the var
(api_key or "").

Two follow-ups from the same incident:

- The review page now surfaces a failed review job on load (status +
  exit code + log tail in rvstatus) — before, the button re-enabled
  after a crash with no explanation and no history.
- The 15:14 ghost runtime attempt had ALSO overwritten the project's
  polycheck-report.md/json with the empty report (reports are written
  before the snapshot skip). Fixed in cli.run: an empty plan (zero
  candidates) writes no reports and no snapshot. The ionic report
  files were repaired from the deep snapshot (17,681 findings
  restored), so the re-run review reads real data.

## UI fix: review mode selector (2026-12-22)

Field finding: deep dive and bundle mode were two independent
checkboxes (both selectable at once). Now a radio pair
(name="rvmode", dive default) — the submit handler's
rvbundle.checked logic is unchanged. Also logged: the findings
dashboard carries dead review JS/CSS (rvload/rvrun/rvbase/rvkey/
rvdive handlers without HTML elements — the form lives on
review.html since the lanes split); cleanup candidate.

## State-machine semantics fix (2026-12-22, self-found)

_fixed_state fired "fixed" on new==0 alone — two consecutive scans
with IDENTICAL findings showed a fake "fixed" state while nothing was
resolved. Now: fixed requires new==0 AND fixed>0 (net progress).
Test-first, 629 green.

## Improvement backlog (prioritized, from the ionic-vue deep-scan field run)

1. Monorepo discovery for coverage/lighthouse/axe-core (TOP — the deep
   profile ran WITHOUT its four signature tools on ionic-vue: coverage
   looks for tests/ + tool.pytest at the repo root, lighthouse/axe via
   is_web_app at the root; ionic's test suite and web app live in
   client/. The discover_subpackages pattern from the eslint fix is
   the template; coverage must also RUN per subpackage.)
2. Runtime URL workflow (two field sources): lighthouse/axe need a
   served app; a static build has no URL — the runtime lane should
   take a per-project app URL (or serve the build dir).
3. Dashboard-side grouped dependency view (markdown has it; the
   findings table caps at 600 rows).
4. Dead review JS/CSS cleanup on the findings dashboard.
5. gitleaks .gitleaksignore hint (CRITICALs clustering in *.spec.ts).
