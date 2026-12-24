"""Polycheck CLI.

Subcommands
-----------

``polycheck run [PATH]``
    Detect languages, run all applicable tools, write reports.

``polycheck list-tools``
    Print every available tool and which languages it supports.

``polycheck explain RULE``
    Print a short explanation of a tool/rule identifier.

``polycheck init``
    Initialize `/polycheck` for Kilo Code, OpenCode, and Claude Code.

``polycheck mcp``
    Start the MCP server (stdio transport).
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path
from typing import NoReturn

import typer
from rich.console import Console
from rich.markup import escape
from rich.table import Table

from . import __version__
from .config import Config
from .dashboard import (
    generate_dashboard,
    generate_projects_index,
    refresh_parent_index,
)
from .detect import detect
from .finding import Finding
from .history import (
    _content_key,
    delta_content_keys,
    ingest_report_json,
    load_index,
    prune_history,
    snapshot_history,
)
from .initializer import (
    GIT_HOOKS,
    HOSTS,
    apply_plan,
    build_plan,
    format_action,
    normalize_hosts,
)
from .profiles import (
    ProfileError,
    ProfileSpec,
    changed_files,
    effective_fail_on,
    filter_by_scope,
    is_skipped,
    resolve_profile,
)
from .registry import default_registry
from .reporters import write_reports
from .runner import (
    Runner,
    apply_suppressions,
    dedupe,
    expired_suppressions,
    filter_by_baseline,
    filter_by_severity,
    load_baseline,
    load_baseline_profile,
    save_baseline,
)
from .tools.base import Tool
from .tools.runtime import web_app_packages
from .verify import HEAVY_TOOLS, verify_tools

_HELP_PARALLEL = "Run tools in parallel"
_HELP_TOOL = "Restrict to specific tool name(s) (repeatable)"
_HELP_CONFIG = "Path to a .polycheck.yml"
_SEVERITY_HELP = (
    "Minimum severity to keep (INFO, LOW, MEDIUM, HIGH, CRITICAL)"
)


# Auto-discover all bundled tools on import so the CLI is ready to go.
default_registry.discover()


app = typer.Typer(
    name="polycheck",
    no_args_is_help=True,
    help="Static-first, LLM-triage-ready code analysis. See `polycheck run --help`.",
)
console = Console()


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"polycheck {__version__}")
        raise typer.Exit()


@app.callback()
def main_callback(
    version: bool = typer.Option(
        False, "--version", callback=_version_callback, is_eager=True
    ),
) -> None:
    """polycheck — static-first, LLM-triage-ready code analysis."""


@app.command()
def run(
    path: Path = typer.Argument(
        Path("."), exists=True, file_okay=False, dir_okay=True, resolve_path=True
    ),
    parallel: bool = typer.Option(False, "--parallel", help=_HELP_PARALLEL),
    tool: list[str] = typer.Option(
        None, "--tool", "-t", help=_HELP_TOOL
    ),
    severity: str = typer.Option(
        None,
        "--severity",
        help=_SEVERITY_HELP,
    ),
    config: Path = typer.Option(
        None, "--config", "-c", help=_HELP_CONFIG
    ),
    output: list[str] = typer.Option(
        None, "--output", "-o", help="Report format(s): markdown, json, sarif"
    ),
    report_dir: Path = typer.Option(
        None, "--report-dir", help="Where to write reports (default: polycheck-reports)"
    ),
    no_dedupe: bool = typer.Option(False, "--no-dedupe"),
    diff: bool = typer.Option(
        False,
        "--diff",
        help="Only report findings that are new since the last "
        "`polycheck baseline` snapshot (reports everything when no "
        "baseline exists). Not the git-ref comparison — that is "
        "`polycheck diff --since <ref>`.",
    ),
    install: bool = typer.Option(
        False,
        "--install",
        help="Auto-install any missing analyzers before running",
    ),
    fail_on: str = typer.Option(
        None,
        "--fail-on",
        help="Exit non-zero if any finding is at or above this severity "
        "(INFO, LOW, MEDIUM, HIGH, CRITICAL). Default: MEDIUM — HIGH with "
        "--profile pr, no gate with --profile deep.",
    ),
    profile: str = typer.Option(
        None,
        "--profile",
        help="Scan preset: 'pr' (fast tools, changed-file scope, HIGH gate) "
        "or 'deep' (all tools incl. heavy ones, no gate). Default: full "
        "scan with the MEDIUM gate.",
    ),
    runtime_url: str = typer.Option(
        None,
        "--runtime-url",
        help="The served app URL the runtime tools (lighthouse, axe-core) "
        "audit — overrides the config's runtime.url (dashboard per-project "
        "setting travels here).",
    ),
) -> None:
    """Run all applicable tools and write reports."""
    cfg, repo, profile_spec = _prepare_scan(
        path, config, severity, report_dir, profile, output=output)
    if runtime_url:
        cfg.runtime["url"] = runtime_url

    _print_detected_languages(repo)

    if install:
        _auto_install_missing(only=tool or None, repo=repo)

    # runtime self-audits must see the CURRENT generator's pages, not
    # the artifact a past run left behind
    _refresh_runtime_audit_artifacts(repo)

    runner = Runner(repo=repo, config=cfg, registry=default_registry)

    import time
    scan_started = time.monotonic()
    findings, results, coverage = runner.run_with_coverage(
        parallel=parallel,
        tools=tool or None,
        profile=profile_spec,
        progress=_print_progress,
    )
    scan_elapsed = time.monotonic() - scan_started

    findings = _finalize_findings(
        cfg, repo, findings, profile_spec, no_dedupe=no_dedupe, diff=diff
    )

    if coverage and not coverage.get("candidates"):
        # the plan was empty (no applicable tools): writing reports or a
        # snapshot here would overwrite the previous scan's deliverables
        # with an empty one (field case: a runtime attempt blanked the
        # report files the LLM review then read)
        console.print(
            "[dim]nothing ran (no applicable tools) — reports and "
            "history untouched[/dim]"
        )
        _print_diagnostics(results, coverage, repo, tool, profile_spec,
                           findings=findings)
        return

    written = _write_reports(cfg, repo, findings, results, coverage=coverage)
    _snapshot_and_dashboard(cfg, repo, findings, results, coverage,
                            profile_spec, elapsed_sec=scan_elapsed,
                            planned_tools=tool)
    _print_summary(results, findings, written)
    _print_diagnostics(results, coverage, repo, tool, profile_spec, findings=findings)

    gate = effective_fail_on(profile_spec, fail_on)
    raise typer.Exit(code=_exit_code(findings, gate))


def _print_progress(event: dict) -> None:
    """Per-tool live lines — plain print (no rich wrapping) so the
    job log stays machine-parseable for the GUI's live view."""
    if event["event"] == "plan":
        print("planned: " + ", ".join(event["tools"]))
        return
    r = event["result"]
    if r.status in ("error", "timeout"):
        print(f"✗ {r.tool} — {r.status}")
    elif r.status == "not-applicable":
        print(f"– {r.tool} — not applicable")
    else:
        print(f"✓ {r.tool} — {len(r.findings)} findings ({r.duration_sec:.1f}s)")


def _finalize_findings(cfg, repo, findings, profile_spec, *, no_dedupe, diff):
    """Dedupe, severity filter, suppressions, then profile scope and
    baseline diff — the pipeline every scan result runs through."""
    if not no_dedupe:
        findings = dedupe(findings)
    findings = filter_by_severity(findings, cfg.severity_threshold)
    findings = apply_suppressions(findings, cfg.suppress)
    _note_expired(cfg.suppress)

    if profile_spec and profile_spec.scoped_to_changes:
        findings = _apply_change_scope(profile_spec, repo, findings)

    if diff:
        findings = _apply_diff_baseline(cfg, repo, findings,
                                        profile_spec=profile_spec)
    return findings


def _print_concentration_hints(findings, repo) -> None:
    """Grouped hints about finding hotspots — only printed when findings exist."""
    if not findings:
        return
    from .diagnostics import concentration_hints

    hints = concentration_hints(findings, repo)
    if not hints:
        return
    console.print("[bold]Concentration hints[/bold]")
    for h in hints:
        console.print(f"  [yellow]•[/yellow] {h}")


def _load_latest_snapshot(report_path: Path):
    """The newest scan snapshot a review bundle can build on, or None."""
    index_path = report_path / "scan-index.json"
    if not index_path.exists():
        return None
    try:
        index = json.loads(index_path.read_text(encoding="utf-8"))
        snap_file = report_path / (index[-1].get("file") or "")
        if snap_file.exists():
            return json.loads(snap_file.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        pass
    return None


def _print_diagnostics(results, coverage, repo, tool, profile_spec,
                       findings=None) -> None:
    """Failed tools, incomplete coverage, missing analyzers — printed
    after the summary, never affecting the exit code."""
    _print_concentration_hints(findings, repo)
    failed = [r for r in results if r.status in ("error", "timeout")]
    if failed:
        _print_failures(failed)

    if not coverage["complete"]:
        _print_incomplete(coverage)

    not_run = _missing_tools(repo, only=tool or None, exclude={r.tool for r in results})
    not_run = [cls for cls in not_run if not is_skipped(cls, profile_spec)]
    if not_run:
        _print_missing(not_run)


def _snapshot_and_dashboard(cfg, repo, findings, results, coverage,
                            profile_spec, elapsed_sec=None,
                            planned_tools=None):
    """History snapshot + static dashboard after every run — never breaks
    the scan over cosmetics (a dashboard failure prints a dim note)."""
    try:
        report_dir = repo / cfg.output.report_dir
        entry = snapshot_history(
            report_dir,
            findings,
            results,
            coverage,
            profile=profile_spec.name if profile_spec else None,
            repo=repo.name,
            repo_path=str(repo),
            elapsed_sec=elapsed_sec,
            planned_tools=planned_tools,
        )
        if entry is None:
            console.print(
                "[dim]nothing ran (no applicable tools) — no snapshot "
                "written[/dim]")
            return
        pruned = prune_history(report_dir, cfg.history_keep)
        if pruned:
            console.print(f"[dim]history retention: pruned {pruned} old "
                          f"snapshot(s) (keep {cfg.history_keep})[/dim]")
        generate_dashboard(report_dir, project=repo.name)
        if entry.get("lane") == "runtime":
            from .dashboard import generate_runtime_page

            generate_runtime_page(report_dir, project=repo.name)
        refresh_parent_index(report_dir)
    except Exception as exc:  # noqa: BLE001 — cosmetics must not kill the scan
        console.print(f"[dim]history/dashboard: {exc}[/dim]")



def _note_expired(patterns: list[str]) -> None:
    """Surface the suppression deferments whose date passed — the
    re-triage must be visible, never silent."""
    for entry in expired_suppressions(patterns):
        console.print(f"[dim]suppression expired: {entry} — "
                      "re-triage or renew[/dim]")


def _refresh_runtime_audit_artifacts(repo: Path) -> None:
    """The runtime lane audits the BUILT app — for a self-scan that is
    the repo-root index.html a past run generated. Refresh an EXISTING
    artifact with the current generator before the runtime phase (a
    stale artifact would audit last month's UI code); never create one
    where none exists, and only when a web-app surface exists at all
    (the refresh costs a page generation)."""
    from .dashboard import generate_projects_index

    if not web_app_packages(repo):
        return
    if (repo / "index.html").is_file():
        generate_projects_index(repo)


def _fail(msg: str, code: int) -> NoReturn:
    """The shared red-error exit: print and stop the command."""
    console.print(f"[red]{msg}[/red]")
    raise typer.Exit(code=code)


def _apply_change_scope(profile_spec, repo: Path, findings: list) -> list:
    """pr profile: findings in files that did not change are out of scope."""
    changed = changed_files(repo)
    if changed is None:
        _fail(f"--profile {profile_spec.name} requires a git repository.", 2)
    console.print(
        f"[cyan]--profile {profile_spec.name}:[/cyan] "
        f"{len(changed)} changed tracked file(s) in scope"
    )
    return filter_by_scope(findings, changed)


def _apply_diff_baseline(cfg: Config, repo: Path, findings: list,
                         profile_spec=None) -> list:
    """Filter findings to those newer than the baseline, with an
    honest console note when no baseline exists yet."""
    baseline = load_baseline(repo / cfg.output.report_dir)
    if baseline is None:
        console.print(
            "[yellow]--diff:[/yellow] no baseline yet — run "
            "[bold]polycheck baseline[/bold] first; reporting all findings"
        )
        return findings
    recorded = load_baseline_profile(repo / cfg.output.report_dir)
    current = profile_spec.name if profile_spec else None
    if recorded != current:
        console.print(
            f"[yellow]--diff:[/yellow] baseline was created with profile "
            f"'{recorded or 'default'}'; this run uses "
            f"'{current or 'default'}' — the tool plans differ, so the "
            f"diff may mask or miss findings. Re-run "
            f"[bold]polycheck baseline --profile {current or 'default'}[/bold] "
            "if that is what you want."
        )
    new = filter_by_baseline(findings, baseline)
    known = len(findings) - len(new)
    console.print(
        f"[cyan]--diff:[/cyan] baseline has {len(baseline)} finding(s) — "
        f"{known} known, [bold]{len(new)} new[/bold]"
    )
    return new


@app.command()
def baseline(
    path: Path = typer.Argument(
        Path("."), exists=True, file_okay=False, dir_okay=True, resolve_path=True
    ),
    parallel: bool = typer.Option(False, "--parallel", help=_HELP_PARALLEL),
    tool: list[str] = typer.Option(
        None, "--tool", "-t", help=_HELP_TOOL
    ),
    severity: str = typer.Option(
        None,
        "--severity",
        help=_SEVERITY_HELP,
    ),
    config: Path = typer.Option(
        None, "--config", "-c", help=_HELP_CONFIG
    ),
    report_dir: Path = typer.Option(
        None, "--report-dir", help="Where to write the baseline (default: polycheck-reports)"
    ),
    install: bool = typer.Option(
        False,
        "--install",
        help="Auto-install any missing analyzers before running",
    ),
    profile: str = typer.Option(
        None,
        "--profile",
        help="Scan preset whose tool plan the baseline should match "
        "('pr', 'deep', or none for the default scan). The baseline "
        "always spans the whole repo — no change scoping, no gate.",
    ),
) -> None:
    """Snapshot today's findings as the baseline for `run --diff`.

    Run this once on a repo whose current findings are accepted; later
    `polycheck run --diff` then reports only NEW findings. Re-run it
    after fixing or triaging to move the needle forward. Pass the same
    --profile your diff runs will use so the tool plans match.
    """
    cfg, repo, profile_spec = _prepare_scan(
        path, config, severity, report_dir, profile)

    if install:
        _auto_install_missing(only=tool or None, repo=repo)

    runner = Runner(repo=repo, config=cfg, registry=default_registry)
    findings, _results, _coverage = runner.run_with_coverage(
        parallel=parallel,
        tools=tool or None,
        profile=profile_spec,
    )
    findings = dedupe(findings)
    findings = filter_by_severity(findings, cfg.severity_threshold)
    findings = apply_suppressions(findings, cfg.suppress)
    _note_expired(cfg.suppress)

    baseline_path = save_baseline(
        repo / cfg.output.report_dir, findings,
        profile=profile_spec.name if profile_spec else None,
    )
    console.print(
        f"[green]Baseline saved:[/green] {len(findings)} findings "
        f"→ {baseline_path}"
    )


def _git(repo: Path, argv: list[str]) -> tuple[bool, str]:
    """Run a git command in ``repo``; (ok, stdout or error output)."""
    try:
        out = subprocess.run(
            ["git", *argv], cwd=repo, capture_output=True, text=True,
            timeout=120,
        )
    except (subprocess.TimeoutExpired, OSError) as exc:
        return False, str(exc)
    if out.returncode != 0:
        return False, (out.stderr or out.stdout).strip()
    return True, out.stdout


def _diff_rows(findings: list) -> list[dict]:
    """Content-key rows for the location-tolerant delta identity."""
    return [{"tool": f.tool, "rule": f.rule, "file": f.file or "",
             "message": f.message} for f in findings]


def _select_new(current_rows: list[dict], ref_rows: list[dict],
                findings: list) -> list:
    """The findings behind the 'new' side of the delta — rows and
    findings are index-aligned; a content key's remaining multiplicity
    after the multiset difference marks which copies are new."""
    new_keys = (Counter(_content_key(r) for r in current_rows)
                - Counter(_content_key(r) for r in ref_rows))
    out = []
    for f, row in zip(findings, current_rows, strict=True):
        key = _content_key(row)
        if new_keys.get(key, 0) > 0:
            out.append(f)
            new_keys[key] -= 1
    return out


@app.command(name="diff")
def diff_against(
    path: Path = typer.Argument(
        Path("."), exists=True, file_okay=False, dir_okay=True, resolve_path=True
    ),
    since: str = typer.Option(
        ..., "--since",
        help="Git tag, branch, or commit to compare against — polycheck "
        "scans that state from a temporary worktree and reports the delta.",
    ),
    parallel: bool = typer.Option(False, "--parallel", help=_HELP_PARALLEL),
    tool: list[str] = typer.Option(
        None, "--tool", "-t", help=_HELP_TOOL
    ),
    severity: str = typer.Option(
        None,
        "--severity",
        help=_SEVERITY_HELP,
    ),
    config: Path = typer.Option(
        None, "--config", "-c", help=_HELP_CONFIG
    ),
    report_dir: Path = typer.Option(
        None, "--report-dir", help="Where to write reports (default: polycheck-reports)"
    ),
    fail_on: str = typer.Option(
        None,
        "--fail-on",
        help="Exit non-zero if any NEW finding is at or above this severity "
        "(INFO, LOW, MEDIUM, HIGH, CRITICAL). Default: the profile's gate.",
    ),
    profile: str = typer.Option(
        None,
        "--profile",
        help="Scan preset for both scans: 'pr' or 'deep'. Default: full "
        "scan with the MEDIUM gate.",
    ),
) -> None:
    """Diff the current findings against a git ref — no baseline needed.

    Not the same word as `run --diff`: that flag filters a scan against
    a saved `polycheck baseline` snapshot; this command re-scans two git
    refs and diffs them.

    Both scans run with the same tool plan (same config, same profile),
    the ref's code from a temporary worktree. The delta uses the
    location-tolerant content identity, so a refactor between the tag
    and now does not masquerade as new findings. Exit code follows the
    gate over the NEW findings only — CI-ready.
    """
    cfg, repo, profile_spec = _prepare_scan(
        path, config, severity, report_dir, profile)

    ok, _ = _git(repo, ["rev-parse", "--git-dir"])
    if not ok:
        _fail("polycheck diff needs a git repository "
             "(it scans the --since ref from a worktree).", 2)

    runner = Runner(repo=repo, config=cfg, registry=default_registry)
    findings, _results, _coverage = runner.run_with_coverage(
        parallel=parallel, tools=tool or None, profile=profile_spec,
    )
    finalized = _finalize_findings(cfg, repo, findings, profile_spec,
                                   no_dedupe=False, diff=False)
    current_rows = _diff_rows(finalized)

    with tempfile.TemporaryDirectory(prefix="polycheck-diff-") as tmp:
        worktree = Path(tmp) / "ref"
        ok, err = _git(repo, ["worktree", "add", "--detach",
                              str(worktree), since])
        if not ok:
            _fail(f"cannot resolve --since '{escape(since)}': {err}", 2)
        try:
            ref_runner = Runner(repo=worktree, config=cfg,
                                registry=default_registry)
            ref_findings, _, _ = ref_runner.run_with_coverage(
                parallel=parallel, tools=tool or None, profile=profile_spec,
            )
            ref_final = _finalize_findings(cfg, worktree, ref_findings,
                                           profile_spec,
                                           no_dedupe=False, diff=False)
        finally:
            _git(repo, ["worktree", "remove", "--force", str(worktree)])
            _git(repo, ["worktree", "prune"])

    ref_rows = _diff_rows(ref_final)
    new_n, fixed_n = delta_content_keys(current_rows, ref_rows)
    console.print(
        f"[cyan]--since {escape(since)}:[/cyan] "
        f"[bold]{new_n} new[/bold], {fixed_n} fixed"
    )
    new_findings = _select_new(current_rows, ref_rows, finalized)
    for f in new_findings[:20]:
        console.print(
            f"  [red]{f.severity.name}[/red] {f.tool} · {f.rule} — "
            f"{f.file or ''}:{f.line or ''} {f.message}"
        )
    if len(new_findings) > 20:
        console.print(f"  [dim]… and {len(new_findings) - 20} more[/dim]")

    gate = effective_fail_on(profile_spec, fail_on)
    raise typer.Exit(code=_exit_code(new_findings, gate))


def _prepare_scan(
    path: Path, config: Path | None, severity: str | None,
    report_dir: Path | None, profile: str | None,
    output: list[str] | None = None,
) -> tuple[Config, Path, ProfileSpec | None]:
    """The preamble every scan command shares: resolve the profile
    (unknown name → exit 2), load the config with CLI overrides,
    resolve the repo, print the version header. Keeps run/baseline/diff
    from drifting apart in their initialization logic."""
    try:
        profile_spec = resolve_profile(profile)
    except ProfileError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=2) from exc
    cfg = _load_config(config, path, severity, output, report_dir)
    repo = path.resolve()
    console.print(f"[bold]polycheck[/bold] {__version__} — {repo}")
    return cfg, repo, profile_spec


def _load_config(
    config: Path | None,
    path: Path,
    severity: str | None,
    output: list[str] | None,
    report_dir: Path | None,
) -> Config:
    """Load and apply CLI overrides to the config."""
    cfg = Config.load(config) if config else Config.load(path)
    if severity:
        cfg.severity_threshold = severity.upper()
    if output:
        cfg.output.formats = list(output)
    if report_dir:
        cfg.output.report_dir = str(report_dir)
    return cfg


def _print_detected_languages(repo: Path) -> None:
    """Print detected languages to the console."""
    langs = detect(repo)
    if langs:
        console.print(
            "Detected: " + ", ".join(f"[cyan]{lang.slug}[/cyan]" for lang in langs)
        )
    else:
        console.print("[yellow]No supported languages detected.[/yellow]")


def _write_reports(
    cfg: Config, repo: Path, findings: list, results: list,
    coverage: dict | None = None,
) -> list[Path]:
    """Write reports in all configured formats."""
    out_dir = repo / cfg.output.report_dir
    return write_reports(cfg.output.formats, repo, findings, results,
                         out_dir, coverage=coverage)


def _print_incomplete(coverage: dict) -> None:
    """Console warning for a profile that did not run completely.

    Mirrors the report banner: an agent reading stdout must hit the
    same truth the report carries (0.3.14)."""
    profile = coverage.get("profile", "default")
    ran = coverage.get("ran", 0)
    candidates = coverage.get("candidates", 0)
    rows = coverage.get("tools", [])
    missing = [t["name"] for t in rows if t.get("status") == "missing"]
    failed = [t["name"] for t in rows if t.get("status") == "failed"]
    not_applicable = sum(1 for t in rows if t.get("status") == "not-applicable")
    scope = (f" ({not_applicable} not applicable to this repo)"
             if not_applicable else "")
    console.print(
        f"[bold yellow]⚠ {profile.upper()} SCAN INCOMPLETE[/bold yellow] — "
        f"{ran} of {candidates} candidate tools ran{scope}."
    )
    if missing:
        console.print(f"  [yellow]Missing (not installed):[/yellow] {', '.join(missing)}")
    if failed:
        console.print(f"  [yellow]Failed:[/yellow] {', '.join(failed)}")
    console.print(
        "[yellow]Install the missing analyzers (see the report's Coverage "
        "section) and re-run for a complete scan.[/yellow]"
    )


def _print_summary(results: list, findings: list, written: list[Path]) -> None:
    """Print the tool summary table and findings count."""
    by_tool = Table(title="Tools")
    by_tool.add_column("Tool", style="cyan")
    by_tool.add_column("Status")
    by_tool.add_column("Findings", justify="right")
    by_tool.add_column("Time (s)", justify="right")
    by_tool.add_column("Message")
    for r in sorted(results, key=lambda r: r.tool):
        # Escape cell content: adapter reasons may contain bracket
        # tokens like [tool.tach], which rich would otherwise swallow
        # as style markup (Loop-2 finding).
        by_tool.add_row(
            escape(r.tool), escape(r.status), escape(str(len(r.findings))),
            escape(f"{r.duration_sec:.1f}"), escape(r.message),
        )
    console.print(by_tool)
    console.print(f"\n[bold]{len(findings)}[/bold] findings after filtering")
    tracks = [f.track for f in findings]
    if any(tracks):
        tracked_n = tracks.count("tracked")
        untracked_n = tracks.count("untracked")
        ignored_n = tracks.count("ignored")
        console.print(
            f"[cyan]Git buckets:[/cyan] tracked {tracked_n}, untracked "
            f"{untracked_n}, gitignored {ignored_n} — the fail-on gate "
            "counts tracked + untracked (gitignored files cannot reach the repo)."
        )
    if written:
        console.print("\nReports written:")
        for p in written:
            console.print(f"  [green]{p}[/green]")


def _print_failures(failed: list) -> None:
    """Print failed tool information."""
    console.print(
        f"[yellow]{len(failed)} tool(s) failed:[/yellow] "
        + ", ".join(r.tool for r in failed)
    )
    for r in failed:
        if r.error:
            console.print(f"  [red]{r.tool}[/red]: {r.error}")


def _print_missing(not_run: list) -> None:
    """Print missing tool information."""
    console.print(f"\n[yellow]{len(not_run)} tool(s) not installed:[/yellow]")
    for cls in not_run:
        inst = cls()
        console.print(f"  [cyan]{inst.name}[/cyan]: {inst.install_hint()}")


@app.command(name="list-tools")
def list_tools() -> None:
    """Print every available tool and which languages it supports."""
    table = Table(title="Available tools")
    table.add_column("Tool", style="cyan")
    table.add_column("Category")
    table.add_column("Languages")
    table.add_column("Universal?", justify="center")
    table.add_column("Installer")
    for cls in default_registry.all():
        langs = ", ".join(cls.languages) if not cls.universal else "—"
        installer = cls.installer or "—"
        table.add_row(
            cls.name, cls.category.value, langs, "yes" if cls.universal else "",
            installer,
        )
    console.print(table)


@app.command(name="verify-tools")
def verify_tools_cmd(
    tool: list[str] | None = typer.Option(
        None,
        "--tool",
        "-t",
        help="Restrict verification to specific tool name(s) (repeatable)",
    ),
    install_missing: bool = typer.Option(
        False,
        "--install",
        help="Attempt automatic installation for missing installable tools before running them.",
    ),
    yes: bool = typer.Option(
        False,
        "-y",
        "--yes",
        help="Skip confirmation when --install is used.",
    ),
    include_heavy: bool = typer.Option(
        False,
        "--include-heavy",
        help="Run Docker/network-heavy tools such as sonarless, semgrep, pip-audit, and npm-audit.",
    ),
) -> None:
    """Verify every supported analyzer can install and run.

    By default this checks installed tools against synthetic repositories and
    skips missing tools. Use --install to attempt automatic installs, and
    --include-heavy only when Docker/network access are acceptable.
    """
    selected = _known_tool_names(list(tool or []))
    if install_missing and not yes:
        _confirm_missing_installs(selected)

    results = verify_tools(
        default_registry,
        install=install_missing,
        include_heavy=include_heavy,
        tools=selected,
    )
    _print_verify_table(results)
    _fail_on_verify_failures(results)


def _known_tool_names(selected: list[str]) -> list[str]:
    """The selected names after the unknown-name check."""
    known = {cls.name for cls in default_registry.all()}
    unknown = [name for name in selected if name not in known]
    if unknown:
        _fail(f"Unknown tool(s): {', '.join(unknown)}", 2)
    return selected


def _fail_on_verify_failures(results) -> None:
    failed = [r for r in results if r.status in {"error", "timeout", "install-failed"}]
    if failed:
        console.print(
            "[red]Verification failed:[/red] "
            + ", ".join(f"{r.tool} ({r.status})" for r in failed)
        )
        raise typer.Exit(1)

    heavy = ", ".join(sorted(HEAVY_TOOLS))
    console.print(
        "[green]Verification complete.[/green] "
        f"Heavy tools skipped by default: {heavy}. Use --include-heavy to run them."
    )


def _confirm_missing_installs(selected: list[str]) -> None:
    """Show what --install would install and require explicit consent."""
    missing = [
        cls for cls in default_registry.all()
        if (not selected or cls.name in selected)
        and not cls().is_installed()
        and cls().can_auto_install()
    ]
    if missing:
        console.print("Will attempt to install missing tools:")
        for cls in missing:
            console.print(f"  [cyan]{cls.name}[/cyan]: {cls().install_hint()}")
        if not typer.confirm("Proceed?"):
            raise typer.Abort()


def _print_verify_table(results) -> None:
    table = Table(title="polycheck verify-tools")
    table.add_column("Tool", style="cyan")
    table.add_column("Status")
    table.add_column("Installed")
    table.add_column("Applicable")
    table.add_column("Findings", justify="right")
    table.add_column("Time (s)", justify="right")
    table.add_column("Message")
    for result in results:
        table.add_row(
            result.tool,
            result.status,
            "yes" if result.installed else "no",
            "yes" if result.applicable else "no",
            str(result.findings),
            f"{result.duration_sec:.1f}",
            result.message,
        )
    console.print(table)


@app.command()
def trend(
    path: Path = typer.Argument(
        Path("."), exists=True, file_okay=False, dir_okay=True, resolve_path=True
    ),
    report_dir: Path = typer.Option(
        None, "--report-dir", help="Where the scan history lives "
        "(default: the configured report dir)"
    ),
) -> None:
    """Print the score/findings trend across the scan history.

    One row per scan, oldest first — the same scan-index.json the
    dashboard's history table renders, on the CLI for scripts and
    quick checks."""
    cfg = Config.load(path)
    rd = (report_dir if report_dir
          else path.resolve() / cfg.output.report_dir)
    index = load_index(rd)
    if not index:
        console.print(
            f"[yellow]no scan history under {rd} — run "
            "[bold]polycheck run[/bold] first[/yellow]"
        )
        raise typer.Exit(code=1)
    table = Table(title=f"polycheck trend — {len(index)} scan(s)")
    for col in ("#", "when", "profile", "score", "total", "new", "fixed"):
        table.add_column(col)
    for i, e in enumerate(index, 1):
        table.add_row(
            str(i),
            e.get("ts_display", e.get("ts", "?")),
            e.get("profile", "?"),
            str(e["score"]) if e.get("score") is not None else "—",
            f"{e.get('total', 0):,}",
            str(e.get("new", 0)),
            str(e.get("fixed", 0)),
        )
    console.print(table)
    latest = index[-1]
    console.print(
        f"[bold]latest:[/bold] {latest.get('total', 0):,} findings, "
        f"score {latest.get('score') if latest.get('score') is not None else '—'}"
        f" ({latest.get('grade') or '—'} grade)"
        f" — {latest.get('new', 0)} new / {latest.get('fixed', 0)} fixed"
    )


@app.command()
def explain(
    tool: str = typer.Argument(..., help="Tool name (e.g. ruff)"),
    rule: str = typer.Argument(None, help="Optional rule id (e.g. I001)"),
) -> None:
    """Explain a tool or a specific rule. Prints a doc URL when known."""
    cls = default_registry.get(tool)
    if cls is None:
        console.print(f"[red]Unknown tool:[/red] {tool}")
        raise typer.Exit(1)
    inst = cls()
    console.print(f"[bold]{tool}[/bold] — {inst.category.value}")
    console.print(f"Languages: {', '.join(cls.languages) or '*'}")
    console.print(f"Install hint: {inst.install_hint}")
    if rule:
        # Most tool adapters expose a per-rule doc_url; this is a
        # best-effort guess based on common conventions.
        candidates = [
            f"https://docs.astral.sh/ruff/rules/{rule.lower()}",
            f"https://eslint.org/docs/rules/{rule.lower()}",
            f"https://mypy.readthedocs.io/en/stable/_refs.html#code-{rule}",
        ]
        for url in candidates:
            console.print(f"  [blue]{url}[/blue]")


@app.command()
def mcp() -> None:
    """Start the polycheck MCP server (stdio transport)."""
    from .mcp_server import run_server
    run_server()


def _reject_conflicting(a: bool, b: bool, option_a: str, option_b: str) -> None:
    """Mutually-exclusive init flags share one rejection message."""
    if a and b:
        console.print(f"[red]Use either {option_a} or {option_b}, not both.[/red]")
        raise typer.Exit(2)


@app.command(name="init")
def init_cmd(
    host: list[str] | None = typer.Option(
        None,
        "--host",
        "-H",
        help=f"Host(s) to configure: {', '.join((*HOSTS, 'all'))}. Repeatable; default: all.",
    ),
    scope: str = typer.Option(
        "global",
        "--scope",
        help="Write project-local or global workflow/config files.",
    ),
    dry_run: bool = typer.Option(
        False,
        "--dry-run",
        help="Print what would be written without modifying files.",
    ),
    yes: bool = typer.Option(
        False,
        "-y",
        "--yes",
        help="Write files without an interactive confirmation prompt.",
    ),
    force: bool = typer.Option(
        False,
        "--force",
        help="Overwrite existing workflow files. MCP config is merged when valid JSON.",
    ),
    no_mcp: bool = typer.Option(
        False,
        "--no-mcp",
        help="Write slash-command workflow files only.",
    ),
    mcp_only: bool = typer.Option(
        False,
        "--mcp-only",
        help="Write MCP config only; do not write slash-command workflow files.",
    ),
    no_agents: bool = typer.Option(
        False,
        "--no-agents",
        help="Do not write the polycheck-reviewer subagent definitions.",
    ),
    agents_only: bool = typer.Option(
        False,
        "--agents-only",
        help="Write only the polycheck-reviewer subagent definitions.",
    ),
    git_hook: str = typer.Option(
        None,
        "--git-hook",
        help="Install a git hook as a dev-cycle trigger. Supported: pre-push.",
    ),
) -> None:
    """Initialize /polycheck for Kilo Code, OpenCode, and Claude Code."""
    selected_scope = _init_scope(scope)
    _reject_conflicting(no_mcp, mcp_only, "--no-mcp", "--mcp-only")
    _reject_conflicting(no_agents, agents_only, "--no-agents", "--agents-only")
    _init_git_hook_guard(git_hook, selected_scope)
    selected_hosts = _init_hosts(host)

    plan = build_plan(
        hosts=selected_hosts,
        scope=selected_scope,
        project_root=Path.cwd().resolve(),
        home=Path.home().resolve(),
        include_workflows=not mcp_only and not agents_only,
        include_mcp=not no_mcp and not agents_only,
        include_agents=not no_agents and not mcp_only,
        git_hook=git_hook,
    )
    _print_plan(plan, selected_hosts, selected_scope, dry_run, yes, force)


def _init_scope(scope: str) -> str:
    selected_scope = scope.lower()
    if selected_scope not in {"global", "project"}:
        _fail("Invalid scope. Use --scope global or --scope project.", 2)
    return selected_scope


def _init_git_hook_guard(git_hook: str | None, selected_scope: str) -> None:
    if not git_hook:
        return
    if git_hook not in GIT_HOOKS:
        _fail(
            f"Unknown git hook '{git_hook}'. Supported: {', '.join(GIT_HOOKS)}.", 2
        )
    if selected_scope != "project":
        _fail("--git-hook writes into .git/hooks and requires --scope project.", 2)


def _init_hosts(host: list[str] | None) -> list[str]:
    try:
        return normalize_hosts(host)
    except ValueError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(2) from exc


def _print_plan(
    plan, selected_hosts: list[str], selected_scope: str,
    dry_run: bool, yes: bool, force: bool,
) -> None:
    console.print(f"[bold]polycheck init[/bold] — {selected_scope} scope")
    for action in plan:
        console.print(format_action(action))
    if dry_run:
        console.print("\nDry run complete; no files were changed.")
        return
    if not yes and not typer.confirm("Write these files?"):
        raise typer.Abort()
    for action in apply_plan(plan, force=force, dry_run=False):
        console.print(format_action(action))
    _print_init_next_steps(selected_hosts, selected_scope)


def _print_init_next_steps(hosts: list[str], scope: str) -> None:
    """Print concise next steps after initialization."""
    console.print("\nNext steps:")
    console.print("  1. Restart your LLM coding assistant so it reloads commands and MCP servers.")
    console.print("  2. Run `/polycheck` in any project.")


@app.command()
def detected(
    path: Path = typer.Argument(Path("."), exists=True, resolve_path=True),
) -> None:
    """Show the languages polycheck detected in PATH."""
    for lang in detect(path):
        console.print(f"  [cyan]{lang.slug}[/cyan]")


def _review_dive(repo: Path, rcfg: dict, snapshot: dict | None,
                 report_path: Path, base_url_val: str | None,
                 model_val: str | None) -> None:
    """The map-then-dive review branch: the local server (review.local)
    starts on demand and stays warm after the review — unloading is an
    explicit dashboard action; review.local stop_after=true restores
    the auto-unload."""
    import os

    from .review import build_bundle, finalize_review, load_reviews, save_review
    from .review_dive import DiveReview, ensure_local_server

    if not base_url_val or not model_val:
        _fail("dive needs base_url and model too — "
             "review.base_url / review.model in .polycheck.yml "
             "or --flags.", 2)
    base_url_val, stop_server, server_pid = ensure_local_server(
        rcfg.get("local") or {}, base_url_override=base_url_val)
    stop_after = bool((rcfg.get("local") or {}).get("stop_after", False))
    try:
        bundle = build_bundle(repo, rcfg, snapshot)
        dive_review = DiveReview(
            repo, report_path, str(base_url_val), str(model_val),
            api_key=os.environ.get("POLYCHECK_REVIEW_API_KEY", ""),
            temperature=float(rcfg.get("temperature", 1.0)),
            extra_notes=str(rcfg.get("extra_notes", "")),
            server_pid=server_pid)
        doc = dive_review.run(bundle)
        doc["base_url"] = str(base_url_val)
        review_api_key = os.environ.get("POLYCHECK_REVIEW_API_KEY", "")
        doc = finalize_review(doc, repo, bundle, str(base_url_val),
                              str(model_val), review_api_key)
        save_review(report_path, doc)
        console.print(
            f"[green]dive review saved:[/green] {len(doc['suggestions'])} "
            f"suggestions · {doc['files_read']} files read · "
            f"{doc['chars_read']:,} chars · {doc['duration_s']}s "
            f"→ {len(load_reviews(report_path))} reviews in history")
    finally:
        if stop_server and stop_after:
            console.print("[dim]local server stopped — VRAM/RAM freed[/dim]")
            stop_server()


def _review_bundle(repo: Path, rcfg: dict, bundle: dict, report_path: Path,
                   base_url_val: str, model_val: str) -> None:
    """The bundle review branch: one fixed prompt, one completion, then
    finalize (validation pass) and save."""
    import os

    from .llm import chat
    from .review import (
        REVIEW_INDEX_FILENAME,
        build_messages,
        finalize_review,
        load_reviews,
        parse_suggestions,
        save_review,
    )

    api_key = os.environ.get("POLYCHECK_REVIEW_API_KEY")
    if api_key is None:
        _fail("POLYCHECK_REVIEW_API_KEY is not set — set it to the API "
             "key, or to an empty string for keyless local endpoints "
             "(Ollama, llama.cpp). It is read via environment only, never "
             "via argv or config.", 2)

    system, user = build_messages(bundle, str(rcfg.get("extra_notes", "")))
    temperature = float(rcfg.get("temperature", 0.2))
    with console.status(f"[bold]reviewing via {model_val}…", spinner="dots"):
        try:
            # thinking models on local llama.cpp burn the completion
            # budget inside reasoning tokens — the content comes back
            # empty (Mellum2.1, live 2026-12-21). Disable thinking on
            # local endpoints; remote providers keep their defaults.
            local_llm = str(base_url_val).startswith(
                ("http://127.0.0.1", "http://localhost"))
            raw = chat(str(base_url_val), str(model_val), api_key, system, user,
                       temperature=temperature,
                       extra_body=({"chat_template_kwargs":
                                    {"enable_thinking": False}}
                                   if local_llm else None))
        except RuntimeError as exc:
            console.print(f"[red]review failed: {exc}[/red]")
            raise typer.Exit(code=2) from exc
    suggestions, parse_ok = parse_suggestions(raw)
    doc = {
        "base_url": base_url_val,
        "model": model_val,
        "status": "ok",
        "parse_ok": parse_ok,
        "suggestions": suggestions,
        "raw_chars": len(raw),
        "bundle_chars": bundle["stats"]["chars"],
        "raw": raw if not parse_ok else None,
    }
    doc = finalize_review(doc, repo, bundle, base_url_val, model_val,
                          api_key)
    out = save_review(report_path, doc)
    console.print(f"[green]review saved:[/green] {len(suggestions)} suggestions "
                  f"({'parsed' if parse_ok else 'RAW — model ignored the JSON contract'})"
                  f" → {out}")
    console.print(f"[dim]history: {len(load_reviews(report_path))} reviews "
                  f"({REVIEW_INDEX_FILENAME})[/dim]")


@app.command()
def review(
    path: Path = typer.Argument(Path("."), exists=True, file_okay=False,
                                dir_okay=True, resolve_path=True),
    base_url: str = typer.Option(
        None, "--base-url",
        help="OpenAI-compatible endpoint base (e.g. https://openrouter.ai/api/v1). "
        "Falls back to .polycheck.yml `review.base_url`."),
    model: str = typer.Option(
        None, "--model", help="Model id. Falls back to `review.model`."),
    dry_run: bool = typer.Option(
        False, "--dry-run",
        help="Build and show the bundle, never call the endpoint."),
    dive: bool = typer.Option(
        False, "--dive",
        help="Map-then-dive: the model explores the repo itself via a "
        "read_file tool instead of judging a fixed bundle. With a local "
        "server (review.local) it is started on demand and stopped after."),
    report_dir: Path = typer.Option(
        None, "--report-dir", help="Report dir (default: <repo>/polycheck-reports)."),
) -> None:
    """Ask an LLM for judgment-based improvements static tools cannot see.

    The API key comes from the POLYCHECK_REVIEW_API_KEY environment
    variable (or the dashboard card) — it is never read from config,
    never written to disk, never logged.
    """

    from .review import build_bundle

    repo = path.resolve()
    cfg = Config.load(repo)
    rcfg = cfg.review or {}
    base_url_val = base_url or rcfg.get("base_url")
    model_val = model or rcfg.get("model")
    report_path = Path(report_dir) if report_dir else repo / "polycheck-reports"

    if not base_url_val or not model_val:
        console.print(
            "[red]review needs a base URL and a model — pass --base-url/--model "
            "or set review.base_url / review.model in .polycheck.yml.[/red]")
        raise typer.Exit(code=2)

    snapshot = _load_latest_snapshot(report_path)

    try:
        bundle = build_bundle(repo, rcfg, snapshot)
    except RuntimeError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=2) from exc

    if dry_run:
        console.print(f"[green]bundle:[/green] {bundle['stats']['chars']:,} chars, "
                      f"{bundle['stats']['files_included']} files, "
                      f"{len(bundle['tree'])} tree entries, "
                      f"{len(bundle['docs'])} docs, secret scan clean")
        return

    if dive:
        _review_dive(repo, rcfg, snapshot, report_path,
                     base_url_val, str(model_val))
        return

    _review_bundle(repo, rcfg, bundle, report_path,
                    str(base_url_val), str(model_val))



@app.command(name="dashboard")
def dashboard_cmd(
    path: Path = typer.Argument(
        Path("polycheck-reports"),
        help="Report directory of one project, or a projects root "
        "containing several report directories.",
    ),
    serve_gui: bool = typer.Option(
        False, "--serve",
        help="Run the interactive GUI server on 127.0.0.1: add projects, "
        "start scans, open dashboards. Blocks until Ctrl+C.",
    ),
    port: int = typer.Option(8137, "--port", help="Port for --serve."),
) -> None:
    """Generate the static dashboard (no server) from scan history.

    With --serve: the interactive GUI on http://127.0.0.1:<port> —
    add a project (any local directory or a cloned GitHub repo), start
    a scan, watch the job, open the dashboard. One scan at a time.
    """
    if serve_gui:
        from .dashserver import serve

        serve(path, port=port)
        return
    if (path / "scan-index.json").exists():
        out: Path | None = generate_dashboard(path, project=path.name)
        console.print(f"[green]dashboard written:[/green] {out}")
        return
    if (path / "polycheck-report.json").exists():
        ingest_report_json(path, repo=path.name)
        out = generate_dashboard(path, project=path.name)
        console.print(f"[green]dashboard written (report ingested):[/green] {out}")
        return
    out = generate_projects_index(path)
    if out is None:
        console.print(
            "[red]no scan history here — run polycheck first, or point "
            "dashboard at a directory containing polycheck-report.json "
            "or scan-index.json.[/red]"
        )
        raise typer.Exit(code=2)
    console.print(f"[green]projects index written:[/green] {out}")


@app.command(name="app")
def app_cmd(
    path: Path = typer.Argument(
        Path("."), exists=True, file_okay=False, dir_okay=True, resolve_path=True
    ),
    port: int = typer.Option(8137, "--port", help="Port for the dashboard server."),
) -> None:
    """Open polycheck like an app: ensure the dashboard server runs,
    then open the browser.

    Reuses an already-running instance (never spawns a second one);
    otherwise starts the GUI detached (log in /tmp) and opens the
    browser as soon as it answers. Also reports the SonarQube
    (sonarless) readiness the deep profile depends on."""
    import os
    import time
    import webbrowser

    from .dashserver import _polycheck_gui_on, _sonarless_status

    url = f"http://127.0.0.1:{port}"
    if _polycheck_gui_on(port):
        console.print(f"[green]Dashboard already running[/green] — {url}")
        webbrowser.open(url)
        _print_sonarless_line(_sonarless_status())
        return
    log = Path(tempfile.gettempdir()) / f"polycheck-gui-{port}.log"
    pkg_parent = str(Path(__file__).parent.parent)
    env = {**os.environ,
           "PYTHONPATH": pkg_parent + os.pathsep + os.environ.get("PYTHONPATH", ""),
           "PYTHONUNBUFFERED": "1"}
    with open(log, "ab") as fh:
        subprocess.Popen(
            [sys.executable, "-m", "polycheck", "dashboard", str(path),
             "--serve", "--port", str(port)],
            stdout=fh, stderr=subprocess.STDOUT,
            start_new_session=True, env=env)
    console.print(f"[dim]starting dashboard (log: {log})…[/dim]")
    for _ in range(20):
        if _polycheck_gui_on(port):
            console.print(f"[green]Dashboard running[/green] — {url}")
            webbrowser.open(url)
            _print_sonarless_line(_sonarless_status())
            return
        time.sleep(0.5)
    console.print(
        f"[red]the dashboard did not come up on port {port} — see "
        f"{log}[/red]"
    )
    raise typer.Exit(code=1)


def _print_sonarless_line(status: dict) -> None:
    if not status.get("docker"):
        console.print(
            "[yellow]SonarQube (sonarless):[/yellow] Docker is not running "
            "— deep scans will skip it."
        )
        return
    if not status.get("installed"):
        console.print(
            "[yellow]SonarQube (sonarless):[/yellow] the sonarless binary "
            "is not installed — deep scans will skip it (see polycheck "
            "verify-tools)."
        )
        return
    console.print(
        "[green]SonarQube (sonarless) ready[/green] — deep scans start "
        "the container on demand."
    )


@app.command(name="prompt")
def show_prompt(
    plain: bool = typer.Option(
        False,
        "--plain",
        help="Print the prompt without the surrounding explanation (for piping)",
    ),
) -> None:
    """Print the LLM triage prompt.

    Pipe the output to your LLM tool of choice, or copy it from the
    terminal. Use ``--plain`` to drop the surrounding explanation.
    """
    from .mcp_server import _TRIAGE_PROMPT
    if plain:
        typer.echo(_TRIAGE_PROMPT)
        return
    console.print("[bold]The LLM triage prompt[/bold]")
    console.print(
        "Pipe this to your LLM tool, or copy-paste it together with the "
        "markdown report into a chat. Use [cyan]--plain[/cyan] to drop "
        "this explanation."
    )
    console.print()
    console.print("─" * 60)
    console.print(_TRIAGE_PROMPT)
    console.print("─" * 60)


@app.command(name="doctor")
def doctor(
    path: Path = typer.Argument(
        Path("."), exists=True, file_okay=False, dir_okay=True, resolve_path=True,
        help="Repository to assess applicability against (default: current directory)",
    ),
    fail_on_missing: bool = typer.Option(
        False,
        "--fail-on-missing",
        help="Exit non-zero if any bundled analyzer is missing. Default: exit 0.",
    ),
    as_json: bool = typer.Option(
        False,
        "--json",
        help="Print a machine-readable readiness payload instead of the "
        "table — tools with profile participation and repo applicability, "
        "a per-profile plan (applicable/ready/missing with executor "
        "tags), system prerequisites (Docker for sonarless), profile "
        "guidance, and the install policy. Designed for LLM coding "
        "assistants.",
    ),
) -> None:
    """Check which bundled analyzers are installed and which are missing.

    For each missing tool, prints the install command. For each
    installed tool, prints its version. This is the recommended first
    step on a fresh machine. With a repo path (default ``.``), the JSON
    payload also plans per profile which applicable tools are ready and
    which are missing.
    """
    if as_json:
        _doctor_json(path, fail_on_missing)
        return

    _doctor_table(fail_on_missing)


def _doctor_json(path: Path, fail_on_missing: bool) -> None:
    """The readiness-payload variant of doctor."""
    from .readiness import readiness

    cfg = Config.load_tolerant(path)
    payload = readiness(default_registry, repo=path, config=cfg)
    console.print_json(json.dumps(payload))
    if payload["summary"]["missing"] and fail_on_missing:
        raise typer.Exit(code=1)


def _doctor_table(fail_on_missing: bool) -> None:
    """The human table variant of doctor."""
    table = Table(title="polycheck doctor")
    table.add_column("Tool", style="cyan")
    table.add_column("Status")
    table.add_column("Version")
    table.add_column("Install")
    missing = 0
    for cls in sorted(default_registry.all(), key=lambda c: c.name):
        inst = cls()
        if inst.is_installed():
            table.add_row(
                inst.name, "[green]installed[/green]", inst.version() or "?", ""
            )
        else:
            missing += 1
            table.add_row(
                inst.name, "[yellow]missing[/yellow]", "—", inst.install_hint()
            )
    console.print(table)
    if missing:
        console.print(
            f"\n[yellow]{missing} tool(s) missing.[/yellow] "
            f"Install them with: [cyan]polycheck install[/cyan]"
        )
        if fail_on_missing:
            raise typer.Exit(code=1)
    console.print("\n[green]Doctor complete.[/green]")


@app.command(name="setup")
def setup(
    path: Path = typer.Argument(
        Path("."), exists=True, file_okay=False, dir_okay=True,
        resolve_path=True,
        help="Repository to set up (default: current directory)",
    ),
    yes: bool = typer.Option(
        False, "-y", "--yes",
        help="Write the init files without an interactive confirmation "
        "prompt.",
    ),
) -> None:
    """One command on a fresh machine: the doctor's readiness summary,
    the missing analyzers' install commands as next steps, then the
    project-scope init writes.

    The consent split holds: package-manager installs stay with the
    user (polycheck never pipes install scripts — the remote-script
    class is printed for the human to run), setup itself only writes
    the workflow/config files."""
    from .readiness import readiness

    cfg = Config.load_tolerant(path)
    payload = readiness(default_registry, repo=path, config=cfg)
    installed = payload["summary"]["installed"]
    missing = [t for t in payload["tools"] if not t["installed"]]
    total = installed + len(missing)
    console.print(f"[bold]polycheck setup[/bold] — {path}")
    console.print(f"readiness: {installed}/{total} bundled analyzers "
                  "installed")
    if missing:
        console.print(
            "[bold]Missing analyzers — their install commands (run them "
            "yourself; polycheck never pipes install scripts):[/bold]")
        for t in missing:
            hint = t.get("install_hint") or "see the tool's docs"
            console.print(f"  [cyan]{t['name']}[/cyan]: {hint}")
    plan = build_plan(
        hosts=_init_hosts(None), scope="project",
        project_root=path.resolve(), home=Path.home().resolve(),
        include_workflows=True, include_mcp=True, include_agents=True,
        git_hook=None)
    _print_plan(plan, _init_hosts(None), "project", False, yes, False)


@app.command(name="install")
def install_cmd(
    tool: list[str] = typer.Argument(
        None, help="Specific tool name(s) to install (default: all missing)"
    ),
    all_tools: bool = typer.Option(
        False, "--all", help="Install every bundled tool, not just the missing ones"
    ),
    yes: bool = typer.Option(
        False, "-y", "--yes", help="Skip confirmation prompt"
    ),
) -> None:
    """Install missing bundled analyzers.

    With no arguments, installs every tool whose ``is_installed()`` is
    currently False. Use ``--all`` to reinstall everything. Use
    ``polycheck install ruff mypy`` to install specific tools.

    Installation is delegated to the underlying package manager
    (``pipx``, ``npm``, ``brew``, ``apt``, …) as configured per-tool
    in the ``installer`` class attribute.
    """
    targets = _resolve_install_targets(tool, all_tools)
    if not targets:
        console.print("[green]Nothing to install — all selected tools are present.[/green]")
        return

    _confirm_install(targets, yes)
    failed = _execute_installs(targets)

    if failed:
        raise typer.Exit(code=1)


def _resolve_install_targets(tool: list[str] | None, all_tools: bool) -> list[type]:
    """Determine which tools to install based on CLI arguments."""
    if tool:
        return _resolve_named_tools(tool)
    if all_tools:
        return list(default_registry.all())
    return [cls for cls in default_registry.all() if not cls().is_installed()]


def _resolve_named_tools(names: list[str]) -> list[type[Tool]]:
    """Resolve tool names to tool classes, exiting on unknown names."""
    targets = []
    for name in names:
        cls = default_registry.get(name)
        if cls is None:
            _fail(f"Unknown tool: {name}", 1)
        targets.append(cls)
    return targets


def _confirm_install(targets: list[type[Tool]], yes: bool) -> None:
    """Show installation plan and confirm with user."""
    console.print(f"Will install {len(targets)} tool(s):")
    for cls in targets:
        console.print(f"  [cyan]{cls.name}[/cyan]: {cls().install_hint()}")
    if not yes and not typer.confirm("Proceed?"):
        raise typer.Abort()


def _execute_installs(targets: list[type[Tool]]) -> list[tuple[str, str]]:
    """Install each target tool, returning list of failures."""
    failed: list[tuple[str, str]] = []
    for cls in targets:
        inst = cls()
        ok, msg = inst.install()
        if ok:
            console.print(f"  [green]✓[/green] {msg}")
        else:
            console.print(f"  [red]✗[/red] {inst.name}: {msg}")
            failed.append((inst.name, msg))
    return failed


def _auto_install_missing(
    *,
    only: list[str] | None,
    repo: Path,
) -> None:
    """Used by ``polycheck run --install`` to install any missing tools
    that would otherwise be skipped."""
    missing = _missing_tools(repo, only=only, exclude=set())
    if not missing:
        return
    console.print(
        f"[cyan]--install:[/cyan] installing {len(missing)} missing tool(s)…"
    )
    for cls in missing:
        inst = cls()
        ok, msg = inst.install()
        if ok:
            console.print(f"  [green]✓[/green] {msg}")
        else:
            console.print(f"  [red]✗[/red] {inst.name}: {msg}")


def _missing_tools(
    repo: Path,
    *,
    only: list[str] | None,
    exclude: set[str],
    config: Config | None = None,
) -> list[type[Tool]]:
    """Tool classes that *would* be applicable to ``repo`` but whose
    binary is not on PATH. Excludes any name in ``exclude`` (typically
    the set of tools that already ran).
    """
    langs = detect(repo)
    lang_slugs = {lang.slug for lang in langs}
    return [
        cls for cls in default_registry.all()
        if _missing_candidate(cls, repo, lang_slugs, only, exclude, config)
    ]


def _missing_candidate(
    cls: type[Tool],
    repo: Path,
    lang_slugs: set[str],
    only: list[str] | None,
    exclude: set[str],
    config: Config | None,
) -> bool:
    """True for a tool that would apply to the repo but whose binary is
    missing: name-selected, config-enabled, language-matching,
    not-installed-but-applicable."""
    if cls.name in exclude or (only and cls.name not in only):
        return False
    if not _tool_enabled(cls, config) or not _language_matches(cls, lang_slugs):
        return False
    return not cls().is_installed() and _tool_applicable(cls, repo)


def _tool_enabled(cls: type[Tool], config: Config | None) -> bool:
    if config and config.enable and cls.name not in config.enable:
        return False
    if config and cls.name in config.disable:
        return False
    return True


def _language_matches(cls: type[Tool], lang_slugs: set[str]) -> bool:
    if cls.universal:
        return bool(lang_slugs)
    return bool(lang_slugs and any(slug in lang_slugs for slug in cls.languages))


def _tool_applicable(cls: type[Tool], repo: Path) -> bool:
    try:
        return cls().is_applicable(repo)
    except Exception:  # noqa: BLE001 — missing-tool checks should not crash
        return True


def _exit_code(findings: list[Finding], fail_on: str | None) -> int:
    """Return 0 if all findings are below ``fail_on``; 1 otherwise.

    ``None`` means "no gate" (--profile deep) — always exit 0. The
    default is MEDIUM, so LOW and INFO findings don't fail the build.
    Findings in gitignored files are excluded from the gate — they cannot
    reach the repo via push (0.3.3; the buckets stay visible in reports).
    """
    if fail_on is None:
        return 0
    gated = [f for f in findings if f.track != "ignored"]
    if not gated:
        return 0
    from .finding import Severity
    try:
        threshold = Severity[fail_on]
    except KeyError:
        return 0
    return 1 if any(f.severity >= threshold for f in gated) else 0


def main() -> None:
    """Entry point declared in pyproject.toml."""
    app()


if __name__ == "__main__":
    sys.exit(app())
