"""Tool plugin abstract base class.

A tool is a wrapper around an external analyzer (ruff, eslint, gitleaks,
etc.). To add a new tool, subclass ``Tool`` and implement:

  * ``name``           — short slug, e.g. "ruff"
  * ``category``       — Finding.Category value
  * ``languages``      — list of language slugs this tool applies to, or
                          ``["*"]`` if it applies to any repo
  * ``is_applicable()`` — does this tool make sense for the repo? E.g.
                          "is there a package.json?"
  * ``run()``          — execute the tool, return ``list[Finding]``

Optionally override:

  * ``install_hint()``  — one-line shell command to install the tool
  * ``version()``       — installed version string, or None
  * ``fix_command()``   — exact shell command to apply auto-fixes
"""
from __future__ import annotations

import abc
import json
import os
import re
import shutil
import subprocess
from collections.abc import Iterable, Iterator
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

from ..finding import Category, Finding, Severity


def npx_command() -> list[str]:
    """argv prefix that runs ``npx`` portably.

    On Windows, npm's shims are ``.cmd`` files that CreateProcess
    cannot execute directly (the smoke test caught WinError 2 there);
    route them through ``cmd /c``. Elsewhere the PATH shim is enough.
    """
    return _npm_shim("npx")


def npm_command() -> list[str]:
    """argv prefix that runs ``npm`` portably — see :func:`npx_command`."""
    return _npm_shim("npm")


def _npm_shim(binary: str) -> list[str]:
    if os.name == "nt":
        return ["cmd", "/c", binary]
    return [binary]


def binary_command(
    binary: str, *args: str, cwd: str | Path | None = None,
) -> list[str]:
    """argv for ``binary`` with the npx fallback baked in: prefer the
    subpackage-local node_modules binary when a ``cwd`` is given (a
    monorepo pins its own toolchain — a repo with eslint 8 must not be
    scanned with npx's latest eslint 10), then the local PATH, else
    ``npx <binary>`` (which needs the module name as its first
    argument)."""
    if cwd is not None:
        local = Path(cwd) / "node_modules" / ".bin" / binary
        if local.is_file():
            return [str(local), *args]
    if shutil.which(binary):
        return [binary, *args]
    return [*npx_command(), binary, *args]


def all_on_path(*binaries: str) -> bool:
    """True when every binary is on PATH (multi-binary adapters)."""
    return all(shutil.which(b) is not None for b in binaries)


def guard_exit(
    tool: str,
    result: subprocess.CompletedProcess,
    ok_codes: tuple[int, ...],
    findings: list | None = None,
) -> None:
    """The adapter exit contract: an unexpected exit surfaces the output
    tail as the failure reason, never parses as silence. When findings
    were already parsed, the exit code is tolerated (cargo/rustc emit
    summary noise after the diagnostics)."""
    if result.returncode in ok_codes or (findings is not None and bool(findings)):
        return
    detail = (result.stderr or result.stdout).strip()[:200]
    raise RuntimeError(f"{tool} exited {result.returncode}: {detail}")


def npm_bin_available(binary: str) -> bool:
    """True when ``binary`` is on PATH or npx can fetch it — the
    availability contract of every npm-backed adapter (run() falls back
    to ``npx <binary>`` when the global binary is absent)."""
    return shutil.which(binary) is not None or shutil.which("npx") is not None


def json_output(text: str, tool: str):
    """``json.loads`` with the strict adapter contract: invalid JSON
    raises RuntimeError naming the tool — never a silent empty parse."""
    try:
        return json.loads(text)
    except json.JSONDecodeError as e:
        raise RuntimeError(f"{tool}: invalid JSON output: {e}") from e


def parse_json_report(
    out: subprocess.CompletedProcess, label: str,
) -> dict | list | None:
    """The no-JSON-is-failure contract shared by JSON-report adapters:
    empty stdout → None (clean), unparseable stdout → RuntimeError with
    the output tail as the reason."""
    if not out.stdout.strip():
        return None
    try:
        return json.loads(out.stdout)
    except json.JSONDecodeError:
        detail = out.stdout.strip()[:200] or (out.stderr or "").strip()[:200]
        raise RuntimeError(f"{label} produced no JSON report: {detail}") from None


def json_or_none(text: str):
    """``json.loads`` for adapters that tolerate per-subpackage garbage
    (audit tools skip a broken manifest, they do not fail the scan)."""
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return None


if TYPE_CHECKING:
    from ..config import Config

# Directories that hold generated, vendored, or dependency code. Scanning
# them produces false positives from other people's code — the exact
# failure mode polycheck exists to prevent — so file-collecting adapters
# route their discovery through iter_source_files().
EXCLUDED_DIRS = frozenset({
    ".git", ".hg", ".svn", ".tox", ".nox", ".eggs",
    ".venv", "venv", "env", "__pycache__",
    ".mypy_cache", ".pytest_cache", ".ruff_cache",
    "node_modules", "bower_components",
    "dist", "build", "target", "out", "vendor",
    "coverage", "htmlcov", ".next", ".nuxt",
    "site-packages", "polycheck-reports", ".polycheck",
})



_GCC_LIKE = re.compile(
    r"^(?P<file>[^:]+):(?P<line>\d+)(?::(?P<col>\d+))?:?\s*"
    r"(?:(?P<severity>error|warning|note|info|style):\s*)?"
    r"(?P<message>.*?)\s*(?:\[(?P<code>[^\]]+)\])?\s*$"
)


def parse_gcc_like(
    text: str,
    *,
    tool: str,
    category: Category,
    severity_map: dict[str, Severity] | None = None,
    default_severity: Severity = Severity.MEDIUM,
    default_rule: str | None = None,
) -> list[Finding]:
    """Parse gcc-style diagnostics: ``file[:line[:col]]: [sev:] msg [code]``.

    One parser for the shellcheck / hadolint / actionlint output family —
    the formats share the shape and differ only in the optional column,
    the optional severity word, and the fallback rule name.
    """
    severities = severity_map or {}
    findings: list[Finding] = []
    for raw in text.splitlines():
        m = _GCC_LIKE.match(raw.strip())
        if not m:
            continue
        findings.append(_gcc_finding(m, raw, tool, category, severities, default_severity, default_rule))
    return findings


def _gcc_finding(
    m: re.Match,
    raw: str,
    tool: str,
    category: Category,
    severities: dict[str, Severity],
    default_severity: Severity,
    default_rule: str | None,
) -> Finding:
    """One gcc-style diagnostic line as a Finding."""
    severity_word = m.group("severity") or ""
    column_text = m.group("col")
    return Finding(
        tool=tool,
        rule=m.group("code") or severity_word or default_rule or severity_word,
        severity=severities.get(severity_word, default_severity),
        category=category,
        message=(m.group("message") or "").strip(),
        file=m.group("file"),
        line=int(m.group("line")),
        column=int(column_text) if column_text else None,
        raw={"line": raw},
    )

# Markers for the manifest-anchored adapters (monorepo discovery).
PKG_MARKERS = ("package.json",)
PY_MARKERS = ("pyproject.toml", "requirements.txt", "Pipfile", "poetry.lock",
              "uv.lock")
ESLINT_MARKERS = (
    "package.json", "eslint.config.js", "eslint.config.mjs",
    "eslint.config.cjs", ".eslintrc", ".eslintrc.js", ".eslintrc.json",
    ".eslintrc.cjs", ".eslintrc.yml", ".eslintrc.yaml",
)

def run_tool(
    cmd: list[str],
    cwd: Path,
    *,
    tool: str,
    ok_codes: tuple[int, ...] = (0,),
    timeout: int = 300,
) -> subprocess.CompletedProcess:
    """Run one analyzer subprocess and enforce its exit-code contract.

    The shape every adapter had hand-rolled: capture both streams,
    raise on unexpected exit codes with a short detail — never parse
    failure as silence. ok_codes lists the codes that mean "ran as
    expected" (lint tools commonly 0 = clean, 1 = findings). Timeout
    expiry propagates so the runner reports it as its own status.
    """
    out = subprocess.run(
        cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout
    )
    if out.returncode not in ok_codes:
        detail = (out.stderr or out.stdout).strip()[:300]
        raise RuntimeError(f"{tool} exited {out.returncode}: {detail}")
    return out


def discover_subpackages(
    repo: Path, markers: tuple[str, ...]
) -> list[Path]:
    """Directories holding any marker file, for the manifest-anchored
    adapters in a monorepo (client/, server/, apps/*, packages/* —
    folder names don't matter). The repo root is reported as ``.`` when
    it carries a marker, so single-package repos keep root-scoped
    behavior. Vendored/generated/hidden trees are never subpackages."""
    found: list[Path] = []
    for dirpath, dirnames, _filenames in os.walk(repo):
        dirnames[:] = [
            d for d in dirnames
            if d not in EXCLUDED_DIRS and not d.startswith(".")
        ]
        rel = Path(dirpath).relative_to(repo)
        if any((Path(dirpath) / m).is_file() for m in markers):
            found.append(Path(".") if str(rel) == "." else rel)
    return sorted(found, key=str)

def prefix_subpackage(findings: list, sub: Path) -> None:
    """Prefix finding file paths with the subpackage dir (no-op at the
    root). Adapters whose file field is not a path (depcheck reports the
    package name) skip this. Paths stay forward-slashed on every OS —
    the fleet-wide path convention."""
    if str(sub) == ".":
        return
    prefix = sub.as_posix().rstrip("/")
    for f in findings:
        if f.file and not Path(f.file).is_absolute():
            f.file = f"{prefix}/{f.file}"

def iter_source_files(
    repo: Path, patterns: Iterable[str]
) -> Iterator[Path]:
    """Yield repo-relative source files matching any pattern.

    Git repos: discovery comes from ``git ls-files -co --exclude-standard``,
    so ``.gitignore``d files (foreign harness code, logs, generated trees)
    are never scanned — the #1 source of false positives. Non-git repos
    fall back to a pruned os.walk. ``EXCLUDED_DIRS`` applies in both paths.

    Monorepo subtrees (client/, server/ — not the git root) keep the
    walk, but the check-ignore filter still applies: Capacitor-style
    repos COMMIT their build outputs while gitignoring them, and linting
    minified bundles blew a real scan's timeout."""
    repo = Path(repo)
    files = list(_discover(repo, patterns))
    if _git_toplevel(repo) is not None:
        ignored = _git_ignored(repo, [f.as_posix() for f in files])
        files = [f for f in files
                 if f.as_posix() not in ignored
                 and not _dir_ignored(f.as_posix(), ignored)]
    yield from files


def _git_toplevel(repo: Path) -> Path | None:
    """The enclosing git work-tree root, or None outside a repo.
    Cheap ancestor probe first — never spawn git outside a repo (the
    adapter contract promises zero subprocesses without source files)."""
    cur = repo.resolve()
    if not any((p / ".git").exists() for p in (cur, *cur.parents)):
        return None
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            cwd=repo, capture_output=True, text=True, timeout=30,
        )
    except (subprocess.TimeoutExpired, OSError):
        return None
    if out.returncode != 0:
        return None
    toplevel = out.stdout.strip()
    return Path(toplevel) if toplevel else None


def _discover(repo: Path, patterns: Iterable[str]) -> Iterator[Path]:
    if (repo / ".git").exists():
        from_git = _git_tracked_files(repo, patterns)
        if from_git is not None:
            yield from from_git
            return
    yield from _walk_source_files(repo, patterns)


def _git_tracked_files(
    repo: Path, patterns: Iterable[str],
) -> list[Path] | None:
    """Git-discovered source files; None when git is unusable (timeout,
    OSError, non-zero exit) and the walker must take over.

    Cached-but-ignored files (Capacitor-style repos COMMIT their build
    outputs while gitignoring them) are dropped via git check-ignore —
    gitignore only protects untracked files, so ls-files -c still lists
    them and linting minified bundles is wasted time and noise."""
    try:
        out = subprocess.run(
            ["git", "ls-files", "-co", "--exclude-standard"],
            cwd=repo, capture_output=True, text=True, timeout=60,
        )
        if out.returncode != 0:
            return None
        lines = [line for line in out.stdout.splitlines() if line]
        ignored = _git_ignored(repo, lines)
        lines = [line for line in lines
                 if line not in ignored and not _dir_ignored(line, ignored)]
        return list(_matching(repo, lines, patterns))
    except (subprocess.TimeoutExpired, OSError):
        return None


def _git_ignored(repo: Path, files: list[str]) -> set[str]:
    """The subset of ``files`` git considers ignored (batch via
    check-ignore --stdin; None-safety like the ls-files call)."""
    try:
        out = subprocess.run(
            # --no-index: check-ignore only reports UNTRACKED files by
            # default — tracked-but-ignored builds would slip through
            ["git", "check-ignore", "--stdin", "-z", "--no-index"],
            cwd=repo, capture_output=True, text=True, timeout=60,
            input="\0".join(files) + "\0",
        )
    except (subprocess.TimeoutExpired, OSError):
        return set()
    if out.returncode not in (0, 1):
        return set()
    return {name for name in out.stdout.split("\0") if name}


def _dir_ignored(file: str, ignored: set[str]) -> bool:
    """True when any ancestor directory of ``file`` is itself in the
    ignored set — check-ignore reports the ignored ENTRY, and with -z
    no-directory output, an ignored dir (e.g. ``android/``) must cover
    its children manually."""
    parts = file.split("/")
    return any("/".join(parts[:i]) in ignored for i in range(1, len(parts)))


def _walk_source_files(
    repo: Path, patterns: Iterable[str],
) -> Iterator[Path]:
    """Pruned os.walk fallback for non-git repos."""
    for root, dirs, files in os.walk(repo):
        dirs[:] = sorted(d for d in dirs if d not in EXCLUDED_DIRS)
        base = Path(root).relative_to(repo)
        for name in sorted(files):
            rel = base / name if str(base) != "." else Path(name)
            rel_posix = PurePosixPath(rel.as_posix())
            if any(rel_posix.match(pattern) for pattern in patterns):
                yield rel


def _matching(
    repo: Path, rel_names: Iterable[str], patterns: Iterable[str]
) -> Iterator[Path]:
    for name in rel_names:
        rel = Path(name)
        if any(part in EXCLUDED_DIRS for part in rel.parts):
            continue
        rel_posix = PurePosixPath(rel.as_posix())
        if any(rel_posix.match(pattern) for pattern in patterns):
            yield rel


def guarded_applicable(tool: Tool, repo: Path, *, default: bool) -> bool:
    """``is_applicable`` with an exception guard — a broken adapter must
    not crash readiness/verify flows. ``default`` states the fail
    direction: readiness fails open (True), verify fails closed
    (False)."""
    try:
        return tool.is_applicable(repo)
    except Exception:  # noqa: BLE001 — a broken adapter must not crash the flow
        return default


def annotate_track_status(repo: Path, findings: list[Finding]) -> list[Finding]:
    """Annotate each finding with its git track status.

    ``tracked`` = in the index/history (reaches the repo via push),
    ``ignored`` = matched by ignore rules (never pushed),
    ``untracked`` = in the working tree, not yet committed (can be added),
    ``None`` = not applicable (no git repo, or the "file" is not a real
    path — e.g. a package name from depcheck).
    """
    repo = Path(repo)
    if not (repo / ".git").exists() or not findings:
        return findings
    sets = _track_sets(repo, findings)
    if sets is None:
        return findings
    _apply_tracks(findings, repo, *sets)
    return findings


def _track_sets(
    repo: Path, findings: list[Finding],
) -> tuple[set[str], set[str]] | None:
    """One git ls-files plus one batched git check-ignore — no
    per-finding process spawns. None when git fails or times out (the
    caller keeps the findings unannotated instead of guessing)."""
    try:
        out = subprocess.run(
            ["git", "ls-files"], cwd=repo, capture_output=True, text=True, timeout=60
        )
        if out.returncode != 0:
            return None
        tracked = {line for line in out.stdout.splitlines() if line}
        candidates = _untracked_candidates(repo, findings, tracked)
        if not candidates:
            return tracked, set()
        ignored = _check_ignore(repo, candidates)
        if ignored is None:
            return None
        return tracked, ignored
    except (subprocess.TimeoutExpired, OSError):
        return None


def _untracked_candidates(
    repo: Path, findings: list[Finding], tracked: set[str],
) -> list[str]:
    """Finding paths that exist on disk but are not git-tracked — the
    only files whose ignore status needs a check."""
    return [
        f.file for f in findings
        if f.file and f.file not in tracked and (repo / f.file).exists()
    ]


def _check_ignore(repo: Path, candidates: list[str]) -> set[str] | None:
    """The ignore-matched subset via ``git check-ignore``; None when git
    itself fails (caller must bail out rather than guess)."""
    ci = subprocess.run(
        ["git", "check-ignore", "--stdin", "-z"],
        cwd=repo, input="\0".join(candidates) + "\0",
        capture_output=True, text=True, timeout=60,
    )
    if ci.returncode not in (0, 1):
        return None
    return {line for line in ci.stdout.split("\0") if line}


def _apply_tracks(
    findings: list[Finding], repo: Path, tracked: set[str], ignored: set[str],
) -> None:
    for f in findings:
        f.track = _track_for(f, repo, tracked, ignored)


def _track_for(
    f: Finding, repo: Path, tracked: set[str], ignored: set[str],
) -> str | None:
    """The track status for one finding; None for pseudo-paths (package
    names etc.) that are not real files."""
    if not f.file:
        return None
    if f.file in tracked:
        return "tracked"
    if f.file in ignored:
        return "ignored"
    if (repo / f.file).exists():
        return "untracked"
    return None


class Tool(abc.ABC):
    """Base class for all polycheck tool adapters."""

    def __init__(self, config: Config | None = None):
        # Optional config injection: adapters that support per-tool CLI
        # customization read `.polycheck.yml` `extra_args` through
        # self.extra_args(). Everything keeps working when config is
        # absent (constructed as `cls()`).
        self.config = config

    def extra_args(self) -> list[str]:
        """Per-tool extra CLI args from `.polycheck.yml` ``extra_args``."""
        if self.config is None:
            return []
        return [str(a) for a in self.config.extra_args.get(self.name, [])]
    """Base class for analyzer wrappers."""

    #: Short identifier. Used in Finding.tool, in CLI output, in the
    #: ``.polycheck.yml`` enable/disable config.
    name: str = ""

    #: Top-level category. Tools producing different findings should
    #: declare multiple subclasses.
    category: Category = Category.OTHER

    #: Languages this tool applies to. ``["python"]`` or
    #: ``["javascript", "typescript"]`` or ``["*"]`` for any.
    languages: list[str] = []

    #: Whether the tool is multi-language (e.g. semgrep, gitleaks).
    #: When True, the tool runs on every repo regardless of language.
    universal: bool = False

    #: Scan-level metrics a tool can publish alongside its findings
    #: (e.g. scb-check's SlopCodeBench composites: verbosity, erosion,
    #: cog_erosion). Set as an instance attribute during run(); the
    #: runner copies it into the ToolResult and the JSON report embeds
    #: it under ``metrics``. None = no metrics.
    scan_metrics: dict | None = None

    #: Structural adapters (architecture contracts, module boundaries)
    #: are deep-profile tools: fast, but only meaningful when the user
    #: opted in via their config file, and out of the pr fast path.
    structural: bool = False

    #: How to install the tool. One of:
    #:   * ``"pipx:<package>"`` — ``pipx install <package>``
    #:   * ``"pip:<package>"``   — ``pip install --user <package>``
    #:   * ``"npm:<package>"``   — ``npm install -g <package>``
    #:   * ``"brew:<formula>"``  — ``brew install <formula>``
    #:   * ``"apt:<package>"``   — ``apt install <package>``
    #:   * ``"github:<owner>/<repo>"`` — download from GitHub releases
    #:   * ``None``              — no automatic install available
    installer: str | None = None

    @abc.abstractmethod
    def is_applicable(self, repo: Path) -> bool:
        """Return True if the tool makes sense to run on ``repo``.

        Examples:
          * ruff returns True iff ``pyproject.toml`` or ``*.py`` exists.
          * eslint returns True iff ``package.json`` exists.
          * gitleaks always returns True (universal).
        """
        ...

    @abc.abstractmethod
    def run(self, repo: Path) -> list[Finding]:
        """Execute the tool and return normalized findings.

        Implementations should:
          * Locate the binary via ``shutil.which(self.binary)``; if absent
            return an empty list (runner will report it as not installed).
          * Set a sane timeout (default 300s in Runner).
          * Parse the tool's native output (JSON where possible) and
            convert each entry to a ``Finding`` with consistent severity.
        """
        ...

    # ----- Optional hooks -----

    @property
    def binary(self) -> str:
        """The on-disk binary name to look up via shutil.which. Default
        is the tool's ``name`` attribute. Override if the executable
        differs (e.g. ``node_modules/.bin/eslint``)."""
        return self.name

    def is_installed(self) -> bool:
        """True if the underlying binary exists in PATH."""
        return shutil.which(self.binary) is not None

    def _not_applicable(self, repo: Path, reason: str) -> str | None:
        """The not_applicable_reason body for adapters whose whole check
        is applicability itself: None when applicable, the reason when
        not."""
        return None if self.is_applicable(repo) else reason

    def not_applicable_reason(self, repo: Path) -> str | None:
        """Why this installed tool does not apply to ``repo``.

        Shown in the run table for tools that are installed and eligible
        but skipped (external live test, 0.3.7: a deep run silently
        dropped tach/pip-audit/dependency-cruiser because their config
        or dependency manifest was absent — understanding that required
        a doctor cross-check). Return None when there is nothing
        meaningful to say; the run table then shows the bare
        ``not-applicable`` status.
        """
        return None

    def install_hint(self) -> str:
        """One-line shell command to install the tool. Shown to the user
        via ``polycheck list-tools`` / ``polycheck doctor`` when the
        tool is missing."""
        cmd = build_install_command(self.installer, self.name)
        if cmd is not None:
            return cmd
        if self.installer and self.installer.startswith(GITHUB_RELEASE_KIND):
            repo_path = self.installer.removeprefix(GITHUB_RELEASE_KIND)
            return (
                f"install {self.name} via your package manager "
                "(Debian/Ubuntu: sudo apt install "
                f"{self.name}; Fedora: sudo dnf install {self.name}; "
                "macOS: brew install "
                f"{self.name}) or grab a binary from "
                f"https://github.com/{repo_path}/releases"
            )
        if self.installer and self.installer.startswith(GITHUB_KIND):
            repo_path = self.installer[len(GITHUB_KIND):]
            return f"download from https://github.com/{repo_path}/releases"
        return f"install {self.name} manually (no automatic installer available)"

    def can_auto_install(self) -> bool:
        """Return True if the base installer can install this tool.

        GitHub-release downloads were removed on purpose: polycheck
        would fetch arbitrary binaries without checksum verification.
        Package-manager-mediated installs (pipx/pip/npm/brew/apt) stay.
        """
        return build_install_command(self.installer, self.name) is not None

    def install(self) -> tuple[bool, str]:
        """Attempt to install the tool. Returns ``(success, message)``.

        Uses the ``installer`` class attribute. Falls back to printing
        the install hint if no installer is registered. We avoid
        ``shell=True`` and split the command ourselves with
        :func:`shlex.split` so we don't introduce a shell-injection
        surface (and so semgrep's ``subprocess-shell-true`` doesn't
        fire on this very file).
        """
        if self.is_installed():
            return True, f"{self.name} is already installed"
        if not self.can_auto_install():
            return False, self._no_installer_message()
        cmd = build_install_command(self.installer, self.name)
        if cmd is None:
            return False, self._no_installer_message()
        # Check if required package manager is available
        if not self._check_package_manager(cmd):
            return False, f"required package manager not found for {self.name}"
        return self._run_installer(cmd)

    def _no_installer_message(self) -> str:
        """The refusal message when no auto-install exists — github
        installers get a concrete releases-page pointer instead of a
        generic line."""
        if self.installer and self.installer.startswith(GITHUB_RELEASE_KIND):
            repo_path = self.installer.removeprefix(GITHUB_RELEASE_KIND)
            return (
                f"no automatic installer for {self.name}; install via "
                f"your package manager or from https://github.com/{repo_path}/releases"
            )
        if self.installer and self.installer.startswith(GITHUB_KIND):
            repo_path = self.installer[len(GITHUB_KIND):]
            return (
                f"no automatic installer for {self.name}; "
                f"download from https://github.com/{repo_path}/releases"
            )
        return f"no automatic installer for {self.name}; see {self.install_hint()}"

    def _run_installer(self, cmd: str) -> tuple[bool, str]:
        """shlex.split honours quotes, so "brew install hadolint" stays
        as two argv entries and a quoted install is preserved (no
        shell=True — no injection surface, and semgrep's
        subprocess-shell-true stays quiet on this file)."""
        import shlex
        argv = shlex.split(cmd)
        try:
            out = subprocess.run(
                argv, capture_output=True, text=True, timeout=300
            )
            if out.returncode != 0:
                detail = (out.stderr or out.stdout).strip()[:200]
                return False, _install_failure_hint(cmd, detail)
        except subprocess.TimeoutExpired:
            return False, f"`{cmd}` timed out after 300s"
        except OSError as e:
            return False, f"`{cmd}` could not run: {e}"
        # Verify it actually got installed.
        if self.is_installed():
            return True, f"installed {self.name}"
        return False, f"`{cmd}` returned 0 but `{self.binary}` is still not on PATH"

    def _check_package_manager(self, cmd: str) -> bool:
        """Check if the required package manager is available."""
        if "brew " in cmd:
            return shutil.which("brew") is not None
        if "npm " in cmd:
            return shutil.which("npm") is not None
        if "pipx " in cmd:
            return shutil.which("pipx") is not None
        if "apt " in cmd:
            return shutil.which("apt") is not None
        if "cargo install " in cmd:
            return shutil.which("cargo") is not None
        if "go install " in cmd:
            return shutil.which("go") is not None
        return True

    def version(self) -> str | None:
        """Return the installed tool's version string, or None if it
        can't be determined without running a heavyweight command.

        We try ``--version`` first; on failure we try ``version``.
        Anything else (Go tools that print usage, etc.) returns None
        silently — the doctor command just shows ``?``.
        """
        if not self.is_installed():
            return None
        for flag in ("--version", "version"):
            try:
                out = subprocess.run(
                    [self.binary, flag],
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
            except (subprocess.TimeoutExpired, OSError):
                continue
            if out.returncode == 0 and (out.stdout or out.stderr).strip():
                return (out.stdout or out.stderr).strip().split("\n")[0]
        return None

    def fix_command(self, repo: Path) -> str | None:
        """The exact shell command to run to apply auto-fixes for this
        tool, or None if the tool has no auto-fix mode."""
        return None

    def __repr__(self) -> str:
        return f"<{type(self).__name__} name={self.name!r} langs={self.languages}>"



_INSTALLERS = {
    "pipx":  "pipx install {pkg}",
    "pip":   "pip install --user {pkg}",
    "npm":   "npm install -g {pkg}",
    "brew":  "brew install {pkg}",
    "apt":   "sudo apt install {pkg}",
    "cargo": "cargo install {pkg} --locked",
    "go":    "go install {pkg}",
}


def _install_failure_hint(cmd: str, detail: str) -> str:
    """Turn a raw package-manager failure into actionable remediation.

    The known case (live test 2026-11-27): npm-global installs on
    system-node layouts die with a bare EACCES — every agent then
    rediscovers npm prefix semantics by trial. Name the fix instead.
    """
    if "EACCES" in detail and cmd.startswith("npm "):
        return (
            f"`{cmd}` failed: {detail} — npm lacks write permission for "
            "its global prefix (system-managed node). Fix without sudo: "
            "`mkdir -p ~/.npm-global && npm config set prefix "
            "~/.npm-global`, add ~/.npm-global/bin to PATH, then retry; "
            "or run the install with sudo."
        )
    return f"`{cmd}` failed: {detail}"


GITHUB_RELEASE_KIND = "github-release:"
GITHUB_KIND = "github:"


def build_install_command(installer: str | None, name: str) -> str | None:
    """Render an installer string into a concrete shell command.

    Returns None if the installer kind is unknown or no installer is
    set. ``github:<owner>/<repo>`` returns None because the right
    tarball URL depends on the OS + arch; the user is shown the
    project page instead.
    """
    if not installer:
        return None
    if installer.startswith(GITHUB_KIND):
        # Can't auto-install from GitHub releases — show manual instructions
        return None
    kind, _, pkg = installer.partition(":")
    template = _INSTALLERS.get(kind)
    if template is None:
        return None
    return template.format(pkg=pkg or name)
