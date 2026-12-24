"""Runner — orchestrates the execution of every applicable tool.

Given a repo, a config, and a registry, the runner:

  1. Detects languages in the repo.
  2. Filters tools by language + applicability + config (enable/disable).
  3. Runs each tool in a subprocess with a per-tool timeout.
  4. Collects the parsed ``Finding`` objects.
  5. Optionally deduplicates across tools.
  6. Returns the final list.

The runner is the only module that touches subprocess. Tool adapters
are pure: they take a Path, return list[Finding].
"""
from __future__ import annotations

import concurrent.futures
import json
import subprocess
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path

from .config import Config
from .detect import detect
from .finding import Category, Finding, Severity
from .profiles import ProfileSpec, is_skipped
from .registry import ToolRegistry, default_registry
from .tools.base import Tool, annotate_track_status


@dataclass
class ToolResult:
    """Outcome of running one tool. Used for reporting in the markdown
    summary, so the LLM (or user) can see which tools failed vs. which
    tools reported zero findings."""

    tool: str
    status: str               # "ok" | "no-findings" | "not-applicable" | "error" | "timeout"
    findings: list[Finding] = field(default_factory=list)
    duration_sec: float = 0.0
    error: str | None = None
    message: str = ""         # e.g. why a tool was not applicable
    metrics: dict = field(default_factory=dict)  # scan-level metrics (e.g. SlopCodeBench composites)


def normalize_finding_paths(findings: list[Finding], repo: Path) -> None:
    """Tools that print absolute paths under the scanned repo (observed
    live: ruff when the repo sits outside the invoking cwd) get
    normalized repo-relative; paths outside the repo are left alone.
    Windows tool output (clippy on CI, 2026-12-18) reports backslash
    separators — the report schema's file field is POSIX-style."""
    base = repo.resolve()
    for f in findings:
        if not f.file:
            continue
        f.file = f.file.replace("\\", "/")
        p = Path(f.file)
        if not p.is_absolute():
            continue
        try:
            f.file = p.resolve().relative_to(base).as_posix()
        except ValueError:
            pass


class Runner:

    """Run a set of tools against a repo and collect findings."""

    def __init__(
        self,
        repo: Path,
        config: Config,
        registry: ToolRegistry | None = None,
    ) -> None:
        self.repo = Path(repo).resolve()
        self.config = config
        self.registry = registry or default_registry

    def run(
        self,
        parallel: bool = False,
        tools: Iterable[str] | None = None,
        profile: ProfileSpec | None = None,
        progress: Callable[[dict], None] | None = None,
    ) -> tuple[list[Finding], list[ToolResult]]:
        """Run all applicable tools and return ``(findings, results)``.

        If ``tools`` is given, restrict to those tool names (after the
        enable/disable filter). Otherwise all applicable tools run.

        If ``profile`` is given, it presets tool selection (``pr`` skips
        heavy and structural adapters; ``deep`` keeps everything).

        If ``parallel`` is True, tools are run in a thread pool (one per
        tool). Tool subprocesses are independent; running in parallel is
        safe and roughly halves total wall time on a 4+ core machine.
        """
        findings, results, _coverage = self.run_with_coverage(
            parallel=parallel, tools=tools, profile=profile, progress=progress
        )
        return findings, results

    def run_with_coverage(
        self,
        parallel: bool = False,
        tools: Iterable[str] | None = None,
        profile: ProfileSpec | None = None,
        progress: Callable[[dict], None] | None = None,
    ) -> tuple[list[Finding], list[ToolResult], dict]:
        """Run all applicable tools and return ``(findings, results, coverage)``.

        ``coverage`` records, per candidate tool, whether it ran, failed,
        was not applicable, was skipped by the profile, or is missing
        (not installed) — so a report can state honestly whether this
        was a COMPLETE scan of its profile. 0.3.14: a deep run without
        an installed heavy tool used to be indistinguishable from a
        complete one, which is exactly how a SonarQube-less deep report
        presented itself as full coverage.

        ``progress`` receives one event per finished tool plus the plan
        up front (``{"event": "plan", "tools": [...]}`` then
        ``{"event": "tool", "result": ToolResult}``) — the GUI's live
        view feeds on these. Callback errors are swallowed: a broken
        progress sink must never kill the scan.
        """
        candidates = candidate_tools(self.registry, self.repo, self.config)
        if tools is not None:
            wanted = set(tools)
            candidates = [c for c in candidates if c.name in wanted]

        applicable, not_applicable = self._split_candidates(candidates, profile)
        _report = self._progress_sink(progress, {"event": "plan", "tools": [c.name for c in applicable]})

        # Not-applicable rows come first so the report answers "why did
        # tool X not run?" without a doctor cross-check (external live
        # test, 0.3.7).
        results: list[ToolResult] = [
            ToolResult(
                tool=cls.name,
                status="not-applicable",
                message=reason,
            )
            for cls, reason in not_applicable
        ]
        for row in results:
            _report(row)
        results.extend(self._run_applicable(applicable, parallel, _report))

        # Stable order for the report: by tool name.
        results.sort(key=lambda r: r.tool)
        findings = [f for r in results for f in r.findings]
        annotate_track_status(self.repo, findings)
        coverage = self._coverage(candidates, results, profile)
        return findings, results, coverage

    @staticmethod
    def _progress_sink(
        progress: Callable[[dict], None] | None, plan_event: dict
    ) -> Callable[[ToolResult], None]:
        """Build the per-result progress sink; the plan event goes out
        first, and one failure on it disables the sink permanently —
        a broken callback must never kill the scan."""
        if progress is None:
            return lambda _result: None
        try:
            progress(plan_event)
        except Exception:  # noqa: BLE001 — a broken sink must not kill the scan
            return lambda _result: None

        def sink(result: ToolResult) -> None:
            try:
                progress({"event": "tool", "result": result})
            except Exception:  # noqa: BLE001
                pass

        return sink

    def _run_applicable(
        self,
        applicable: list[type[Tool]],
        parallel: bool,
        report: Callable[[ToolResult], None],
    ) -> list[ToolResult]:
        """Run the applicable tools (thread pool or sequential), reporting
        every finished result."""
        results: list[ToolResult] = []
        if parallel:
            with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
                futures = {pool.submit(self._run_one, c): c for c in applicable}
                for fut in concurrent.futures.as_completed(futures):
                    result = fut.result()
                    results.append(result)
                    report(result)
        else:
            for cls in applicable:
                result = self._run_one(cls)
                results.append(result)
                report(result)
        return results

    def _applicable_tools(self, profile: ProfileSpec | None = None) -> list[type[Tool]]:
        """Filter registry → language-applicable → user enable/disable → profile → installed."""
        return self._eligibility_split(profile)[0]

    def _eligibility_split(
        self, profile: ProfileSpec | None = None
    ) -> tuple[list[type[Tool]], list[tuple[type[Tool], str]]]:
        """Split installed, enabled candidates into applicable tools and
        installed-but-not-applicable tools (with the adapter's reason,
        when it can state one)."""
        candidates = candidate_tools(self.registry, self.repo, self.config)
        return self._split_candidates(candidates, profile)

    def _split_candidates(
        self,
        candidates: list[type[Tool]],
        profile: ProfileSpec | None,
    ) -> tuple[list[type[Tool]], list[tuple[type[Tool], str]]]:
        applicable: list[type[Tool]] = []
        not_applicable: list[tuple[type[Tool], str]] = []
        for cls in candidates:
            verdict = self._candidate_verdict(cls, profile)
            if verdict is None:
                continue
            kind, payload = verdict
            if kind == "applicable":
                applicable.append(cls)
            else:
                not_applicable.append((cls, payload))
        return applicable, not_applicable

    def _candidate_verdict(
        self, cls: type[Tool], profile: ProfileSpec | None,
    ) -> tuple[str, str] | None:
        """('applicable', '') / ('not-applicable', reason) / None when the
        candidate is profile-skipped or not installed."""
        if is_skipped(cls, profile):
            return None
        inst = cls(config=self.config)
        if not inst.is_installed():
            return None
        if inst.is_applicable(self.repo):
            return "applicable", ""
        return "not-applicable", inst.not_applicable_reason(self.repo) or ""


    def _ran_row(self, result: ToolResult) -> tuple[dict, int]:
        """(row, ran-delta) for one tool that produced a result."""
        status, ran_delta = self._ran_row_status(result)
        row: dict = {"name": result.tool, "status": status}
        reason = result.error or result.message
        if reason:
            row["reason"] = reason
        return row, ran_delta

    @staticmethod
    def _ran_row_status(result: ToolResult) -> tuple[str, int]:
        """(status, ran-delta) for one tool that produced a result."""
        if result.status in ("ok", "no-findings"):
            return "ran", 1
        if result.status in ("error", "timeout"):
            return "failed", 0
        return "not-applicable", 0

    def _not_ran_row(self, cls: type[Tool], profile: ProfileSpec | None) -> dict:
        """The coverage row for a candidate that produced no result."""
        if is_skipped(cls, profile):
            return {
                "name": cls.name,
                "status": "skipped:profile",
                "reason": (
                    f"outside the "
                    f"'{profile.name if profile else 'default'}' "
                    "tool selection"
                ),
            }
        inst = cls(config=self.config)
        if not inst.is_installed():
            return {
                "name": cls.name,
                "status": "missing",
                "reason": "not installed",
                "executor": "agent" if inst.can_auto_install() else "human",
                "install_hint": inst.install_hint(),
            }
        return {
            "name": cls.name,
            "status": "skipped",
            "reason": "did not produce a result",
        }

    def _coverage(
        self,
        candidates: list[type[Tool]],
        results: list[ToolResult],
        profile: ProfileSpec | None,
    ) -> dict:
        """Merge the candidate set with the run results into a coverage
        record — the per-tool truth about what ran and what did not."""
        by_tool = {r.tool: r for r in results}
        rows: list[dict] = []
        ran = 0
        complete = True
        for cls in candidates:
            result = by_tool.get(cls.name)
            if result is not None:
                row, ran_delta = self._ran_row(result)
                ran += ran_delta
            else:
                row = self._not_ran_row(cls, profile)
            if row["status"] in ("missing", "failed"):
                complete = False
            rows.append(row)
        return {
            "profile": profile.name if profile else "default",
            "complete": complete,
            # "candidates" ≠ profile_plan's "applicable": candidates are
            # every universal/language-matched tool in scope, including
            # installed-but-not-applicable ones (reported as such); the
            # readiness plan's "applicable" counts only tools that would
            # actually scan. Both truths, no shared name (0.3.14).
            "candidates": len(candidates),
            "ran": ran,
            "tools": rows,
        }

    def _run_one(self, tool_cls: type[Tool]) -> ToolResult:
        name = tool_cls.name
        inst = tool_cls(config=self.config)
        start = time.monotonic()
        try:
            findings = inst.run(self.repo)
            normalize_finding_paths(findings, self.repo)
            duration = time.monotonic() - start
            status = "ok" if findings else "no-findings"
            metrics = getattr(inst, "scan_metrics", None)
            metrics_dict = (dict(metrics)
                            if isinstance(metrics, dict) else {})
            # scan_metrics["message"] is the adapter→report hint channel
            # (e.g. cspell's missing-config note) — ToolResult.message
            # renders in the dashboard's tool table.
            hint = metrics_dict.pop("message", "")
            return ToolResult(tool=name, status=status, findings=findings,
                              duration_sec=duration, message=hint,
                              metrics=metrics_dict)
        except subprocess.TimeoutExpired:
            duration = time.monotonic() - start
            return ToolResult(tool=name, status="timeout", duration_sec=duration,
                              error=f"exceeded {self.config.timeout}s")
        except Exception as e:  # noqa: BLE001 — we want to capture *any* tool failure
            duration = time.monotonic() - start
            return ToolResult(tool=name, status="error", duration_sec=duration,
                              error=f"{type(e).__name__}: {e}")


def candidate_tools(
    registry: ToolRegistry,
    repo: Path,
    config: Config | None = None,
) -> list[type[Tool]]:
    """Registry tools that are universal or match the repo's detected
    languages, after the config's enable/disable filters.

    The shared eligibility front half: the runner, the CLI's
    missing-tool check, and the readiness profile plan all derive from
    this one function so ``doctor`` and ``run`` can never disagree
    about what *would* apply to a repo.
    """
    langs = detect(repo)
    lang_slugs = {lang.slug for lang in langs}

    # Build candidate set: anything universal, or that applies to a
    # detected language. A tool that declares a specific language is
    # NOT eligible when no language is detected (e.g. a fresh empty
    # repo where no analyzer is relevant).
    candidates = [
        cls for cls in registry.all() if _matches_languages(cls, lang_slugs)
    ]
    return _apply_enable_disable(candidates, config)


def _matches_languages(cls: type[Tool], lang_slugs: set[str]) -> bool:
    """Universal tools always match; a tool declaring specific languages
    is NOT eligible when no language is detected (e.g. a fresh empty
    repo where no analyzer is relevant)."""
    return cls.universal or (
        bool(lang_slugs) and any(slug in lang_slugs for slug in cls.languages)
    )


def _apply_enable_disable(
    candidates: list[type[Tool]], config: Config | None,
) -> list[type[Tool]]:
    """The config's enable/disable filters over the candidate set."""
    if config is None:
        return candidates
    if config.enable:
        wanted = set(config.enable)
        candidates = [c for c in candidates if c.name in wanted]
    if config.disable:
        excluded = set(config.disable)
        candidates = [c for c in candidates if c.name not in excluded]
    return candidates


def dedupe(findings: list[Finding]) -> list[Finding]:
    """Drop findings with the same fingerprint.

    In practice this rarely fires (different tools use different file
    paths / line numbers), but the hook is here for tools that wrap the
    same underlying analyzer under different names (e.g. an MCP server
    that proxies another tool).
    """
    seen: set[str] = set()
    out: list[Finding] = []
    for f in findings:
        if f.fingerprint() in seen:
            continue
        seen.add(f.fingerprint())
        out.append(f)
    return out


def _active_entries(
    patterns: list[str],
) -> tuple[set[str], set[tuple[str, str]]]:
    """(rule-only, rule@file) sets from the non-expired entries — the
    expiry check and the entry classification in one place."""
    rule_only: set[str] = set()
    rule_file: set[tuple[str, str]] = set()
    for pattern in patterns:
        rule, file, until = _split_suppression(pattern)
        if _is_expired(until) or not rule:
            continue
        if file:
            rule_file.add((rule, file))
        else:
            rule_only.add(rule)
    return rule_only, rule_file


def _split_suppression(pattern: str) -> tuple[str, str | None, str | None]:
    """(rule, file, until) from one suppress entry. An optional last
    ``@YYYY-MM-DD`` segment is an expiry date — a DEFERMENT, not a
    permanent verdict: when the date passes, the finding counts again
    and the entry shows up in expired_suppressions() for re-triage.
    Undated entries are permanent (the matcher-granularity and
    designed-fixture verdicts never expire)."""
    parts = pattern.strip().split("@")
    until: str | None = None
    if len(parts) >= 2 and parts[-1] and len(parts[-1]) == 10 \
            and parts[-1][4] == "-" and parts[-1][:4].isdigit():
        until = parts[-1]
        parts = parts[:-1]
    if len(parts) == 2:
        return parts[0].strip(), parts[1].strip(), until
    return parts[0].strip(), None, until


def _is_expired(until: str | None) -> bool:
    if not until:
        return False
    try:
        return date.fromisoformat(until) < date.today()
    except ValueError:
        return False


def expired_suppressions(patterns: list[str]) -> list[str]:
    """The suppress entries whose deferment date has passed — callers
    print these so the re-triage is visible, never silent."""
    return [p for p in patterns
            if _is_expired(_split_suppression(p)[2])]


def apply_suppressions(
    findings: list[Finding], patterns: list[str]
) -> list[Finding]:
    """Drop findings matching a durable suppress entry.

    Entries are ``rule`` (suppress everywhere), ``rule@file``
    (suppress in one file, repo-relative), or either of those with an
    ``@YYYY-MM-DD`` expiry suffix (deferment). This is how triage
    verdicts persist: an LLM (or user) marks a finding FALSE POSITIVE
    once and the entry keeps it out of every later run — until its
    date passes, if it has one.
    """
    rule_only, rule_file = _active_entries(patterns)
    if not rule_only and not rule_file:
        return findings
    return [
        f for f in findings
        if f.rule not in rule_only
        and not (f.file and (f.rule, f.file) in rule_file)
    ]


def _suppress_entries(patterns: list[str]) -> tuple[set[str], set[tuple[str, str]]]:
    """Split suppress patterns into (rule-only, rule@file) sets."""
    rule_only: set[str] = set()
    rule_file: set[tuple[str, str]] = set()
    for pattern in patterns:
        entry = pattern.strip()
        if not entry:
            continue
        if "@" in entry:
            rule, file = entry.split("@", 1)
            rule_file.add((rule.strip(), file.strip()))
        else:
            rule_only.add(entry)
    return rule_only, rule_file


def filter_by_baseline(
    findings: list[Finding], baseline: set[str] | None
) -> list[Finding]:
    """Keep only findings whose fingerprint is not in the baseline.

    ``None`` (no baseline in play) is an identity function. Diff mode:
    a scan reports what is *new* since the baseline was taken.
    """
    if baseline is None:
        return findings
    return [f for f in findings if f.fingerprint() not in baseline]


# --- baseline ---------------------------------------------------------------

BASELINE_FILENAME = "polycheck-baseline.json"


def save_baseline(
    report_dir: Path, findings: list[Finding],
    profile: str | None = None,
) -> Path:
    """Write the fingerprint baseline for diff mode to ``report_dir``.

    The baseline holds only fingerprints — no messages or paths — so it
    stays small and stable across message wording changes. ``profile``
    records which scan profile created it, so ``run --diff`` can warn
    when the tool plans don't match (a deep baseline under a pr run
    masks findings the pr plan would never even produce — and vice
    versa a pr baseline under a full run lets old debt resurface as
    'new')."""
    report_dir.mkdir(parents=True, exist_ok=True)
    path = report_dir / BASELINE_FILENAME
    payload = {
        "schema_version": 1,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "profile": profile,
        "fingerprints": sorted({f.fingerprint() for f in findings}),
    }
    path.write_text(
        json.dumps(payload, indent=2) + "\n", encoding="utf-8"
    )
    return path


def load_baseline_profile(report_dir: Path) -> str | None:
    """The profile name recorded in the baseline, or ``None`` when
    absent or unrecorded (pre-parity baselines). Tolerant like
    load_baseline — a malformed baseline must never crash a scan."""
    path = Path(report_dir) / BASELINE_FILENAME
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        profile = data.get("profile")
        return str(profile) if profile else None
    except (json.JSONDecodeError, OSError, AttributeError):
        return None


def load_baseline(report_dir: Path) -> set[str] | None:
    """Load the baseline fingerprint set, or ``None`` when absent.

    A malformed baseline is treated as absent (diff mode then reports
    everything) — it must never crash a scan or silently hide findings.
    """
    path = report_dir / BASELINE_FILENAME
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        fps = data.get("fingerprints", [])
        if not isinstance(fps, list):
            return None
        return {str(x) for x in fps}
    except (json.JSONDecodeError, OSError, AttributeError):
        return None


def filter_by_severity(
    findings: list[Finding], threshold: str
) -> list[Finding]:
    """Drop findings below the given severity.

    ``threshold`` is one of: INFO, LOW, MEDIUM, HIGH, CRITICAL.
    """
    threshold = threshold.upper()
    if threshold not in Severity.__members__:
        return findings
    cutoff = Severity[threshold]
    return [f for f in findings if f.severity >= cutoff]


def group_by_category(
    findings: list[Finding],
) -> dict[Category, list[Finding]]:
    """Bucket findings by category. Useful for the markdown report."""
    out: dict[Category, list[Finding]] = {c: [] for c in Category}
    for f in findings:
        out.setdefault(f.category, []).append(f)
    return out
