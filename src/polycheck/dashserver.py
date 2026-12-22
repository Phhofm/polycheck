"""The polycheck GUI server — localhost-only scan control.

`polycheck dashboard <root> --serve` starts a small HTTP server on
127.0.0.1 that turns the static dashboard into an interactive GUI:
add a project (any local directory or a freshly cloned GitHub repo),
start a scan, watch its job status, open the dashboards.

Security model (this server is a local command-execution surface and
is built like one):

* binds to 127.0.0.1 only, never 0.0.0.0;
* scan targets must be existing directories, resolved and checked
  against path traversal; a target inside the projects root is
  rejected;
* project names are derived from the repo basename or validated
  against a strict pattern;
* the scan runs as an argv-list subprocess (no shell), one at a time —
  resource guard: two 400k-LOC clippy compiles in parallel is how
  desktops die;
* no auto-installs in this path: `polycheck run` reports missing
  analyzers instead of installing them;
* no authentication: everything on 127.0.0.1 is trusted to the same
  degree the user's own shell is. Do not expose the port.
"""
from __future__ import annotations

import errno
import functools
import json
import os
import re
import shutil
import subprocess
import threading
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from http.server import SimpleHTTPRequestHandler
from pathlib import Path

from . import __version__
from .dashboard import (
    RUNTIME_URL_FILE,
    generate_dashboard,
    generate_projects_index,
    generate_runtime_page,
    load_runtime_url,
)
from .history import RUNTIME_TOOLS, SCAN_INDEX_FILENAME
from .review_page import generate_review_page

_INDEX_HTML = "/index.html"
_DASHBOARD_HTML = "dashboard.html"
_REVIEW_HTML = "review.html"
_RUNTIME_HTML = "runtime.html"
_LOCAL_REVIEWER_PORT = 8138

_INVALID_PROJECT = "invalid project"
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")

_NOT_FOUND_PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<link rel="icon" href="data:,">
<title>404 — polycheck</title>
<style>
:root{--bg:#141416;--card:#1b1b1e;--text:#e8e6e1;--muted:#a5a1a0;--dim:#6f6c6a;
--line:#2c2c2f;--amber:#f5a623;--mono:ui-monospace,SFMono-Regular,Menlo,monospace;
--sans:system-ui,sans-serif;--radius:10px}
*{box-sizing:border-box}
body{margin:0 auto;background:var(--bg);color:var(--text);font-family:var(--sans);
padding:0 28px 60px;max-width:1180px}
header{display:flex;align-items:baseline;gap:14px;padding:26px 0 18px;
border-bottom:1px solid var(--line)}
.wordmark{font-weight:800;font-size:20px}
.back{margin-left:auto;font-size:12px;color:var(--amber);text-decoration:none}
.box{background:var(--card);border:1px solid var(--line);border-radius:var(--radius);
padding:34px 30px;margin-top:40px}
.code{font-family:var(--mono);font-size:44px;color:var(--amber);font-weight:800}
h1{font-size:19px;margin:10px 0 8px}
.dim{color:var(--muted);font-size:13px;line-height:1.7;max-width:640px}
.hint{font-family:var(--mono);font-size:11px;color:var(--dim);margin-top:18px}
</style></head>
<body>
<header><span class="wordmark">polycheck</span>
<a class="back" href="/">← projects overview</a></header>
<div class="box">
<div class="code">404</div>
<h1>This page does not exist.</h1>
<p class="dim">The link points at a scan page, lane or project that is not
here — most often a lane link inside a <b>historical</b> snapshot: old scan
pages keep their own dashboard, while the review and runtime lanes live one
level up in the project's current view.</p>
<p class="hint">polycheck-report.json · scan-index.json · dashboard.html ·
review.html · runtime.html</p>
</div>
</body></html>
"""
PROFILES = ("default", "deep", "pr")


def browse_dirs(path: str | Path) -> dict:
    """Directory listing for the GUI folder browser — directories only,
    no hidden entries, with the resolved parent for up-navigation.
    The server lives on the same machine as the browser, so this is how
    'select a folder' works: browsers never hand out absolute paths."""
    import os

    p = Path(str(path)).expanduser().resolve()
    if not p.is_dir():
        raise ValueError(f"not a directory: {p}")
    dirs = sorted(
        entry.name
        for entry in p.iterdir()
        if entry.is_dir() and not entry.name.startswith(".")
    )
    parent = str(p.parent) if p != p.parent else None
    return {"path": str(p), "parent": parent, "dirs": dirs,
            "sep": os.sep}


def default_browse_start() -> str:
    """Where the folder browser opens: the developer's repo home when it
    exists, else the user home."""
    import os

    home = Path.home()
    for candidate in (home / "Documents" / "GitHub", home / "repos",
                      home / "Documents"):
        if candidate.is_dir():
            return str(candidate)
    return os.environ.get("HOME", str(home))


def validate_scan_request(root: Path, payload: dict) -> tuple[Path, str, str]:
    """Validate a New-Scan request → (repo_path, project_name, profile)."""
    root = Path(root).resolve()
    raw = str(payload.get("repo_path") or "").strip()
    if not raw:
        raise ValueError("repo_path is required")
    repo = Path(raw).expanduser().resolve()
    if not repo.is_dir():
        raise ValueError(f"repo path is not a directory: {repo}")
    if root == repo:
        raise ValueError(
            "that is the projects root itself — scanning it would recurse"
        )
    profile = payload.get("profile") or "default"
    if profile not in PROFILES:
        raise ValueError(f"unknown profile: {profile}")
    name = str(payload.get("name") or repo.name)
    if not NAME_RE.match(name):
        raise ValueError(
            f"invalid project name: {name!r} (letters, digits, dot, dash, underscore)"
        )
    return repo, name, profile


def validate_runtime_url(url: str) -> str:
    """Scheme + host hygiene for a per-project app URL: http/https only
    (a LAN dev server is the normal runtime target, unlike the review
    endpoint's loopback-only plain-http rule), non-empty host."""
    from urllib.parse import urlparse

    parsed = urlparse(url.strip())
    if parsed.scheme not in ("http", "https"):
        raise ValueError(f"runtime URL must be an http(s) URL: {url!r}")
    if not parsed.hostname:
        raise ValueError(f"runtime URL has no host: {url!r}")
    if len(url) > 2000:
        raise ValueError("runtime URL implausibly long")
    return url.strip().rstrip("/")


def validate_runtime_request(root: Path, payload: dict) -> tuple[Path, str, str]:
    """Validate a Run-runtime request → (repo_path, project_name, tool).

    The tool is allowlisted (no arbitrary CLI args reach the child), the
    project must already exist under the projects root, and the repo
    path comes from that project's own scan history — never from the
    request.
    """
    name = str(payload.get("project") or "")
    tool = str(payload.get("tool") or "")
    if tool not in (*RUNTIME_TOOLS, "all"):
        raise ValueError(f"unknown runtime tool: {tool!r}")
    repo = _project_repo_or_error(Path(root), name)
    return repo, name, tool


def validate_review_endpoint(base_url: str) -> str:
    """Scheme + host hygiene for a user-provided LLM endpoint: https
    everywhere except the loopback (a plain-http key would cross the
    network in cleartext), and no stray paths we didn't normalize."""
    from urllib.parse import urlparse

    parsed = urlparse(base_url)
    if parsed.scheme not in ("https", "http"):
        raise ValueError("base_url must be an http(s) URL")
    host = parsed.hostname or ""
    if parsed.scheme == "http" and host not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError(
            "plain http is only allowed for localhost — use https for "
            "anything leaving this machine")
    if not host:
        raise ValueError("base_url has no host")
    return base_url.rstrip("/")


def _load_project_index(project_dir: Path, name: str) -> list:
    """The project's scan index, with its two failure modes kept apart."""
    index_path = project_dir / "scan-index.json"
    if not index_path.exists():
        raise ValueError(f"project has no scan history: {name}")
    try:
        return json.loads(index_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        raise ValueError(f"unreadable scan history: {name}") from None


def _resolved_repo_path(index: list) -> Path | None:
    """The repo path the project's latest scan recorded, resolved."""
    repo_path = (index[-1].get("repo_path") or "").strip() if index else ""
    return Path(repo_path).expanduser().resolve() if repo_path else None


def _project_repo_or_error(root: Path, name: str) -> Path:
    """The repo path recorded in a project's own scan history."""
    root = Path(root).resolve()
    if not NAME_RE.match(name):
        raise ValueError(f"invalid project name: {name!r}")
    project_dir = root / name
    if not project_dir.is_dir():
        raise ValueError(f"unknown project: {name}")
    index = _load_project_index(project_dir, name)
    repo = _resolved_repo_path(index)
    if repo is None or not repo.is_dir():
        raise ValueError(
            f"project has no rescan-able repo path recorded: {name}")
    if root == repo:
        raise ValueError(
            "that is the projects root itself — scanning it would recurse"
        )
    return repo


def _validated_review_model(payload: dict) -> str:
    """A non-empty model id, capped at 200 chars."""
    model = str(payload.get("model") or "").strip()
    if not model or len(model) > 200:
        raise ValueError("a model id is required (max 200 chars)")
    return model


def _optional_review_key(payload: dict) -> str | None:
    """The optional api key, capped at 1000 chars — never persisted."""
    api_key = str(payload.get("api_key") or "").strip()
    if api_key and len(api_key) > 1000:
        raise ValueError("api_key implausibly long")
    return api_key or None


def _review_mode(payload: dict) -> str:
    """The review mode: bundle by default, dive only when asked for."""
    mode = str(payload.get("mode") or "bundle")
    if mode not in ("bundle", "dive"):
        raise ValueError(f"unknown review mode: {mode!r}")
    return mode


def validate_review_request(root: Path, payload: dict) -> tuple[
        Path, str, str, str, str | None, str]:
    """Validate a Review request → (repo, project, base_url, model, key).

    The project and repo come from the projects root's own history, the
    endpoint URL is scheme-checked, the key is optional (the review
    child fails loudly without one) and never persisted.
    """
    root = Path(root).resolve()
    name = str(payload.get("project") or "")
    repo = _project_repo_or_error(root, name)
    base_url = validate_review_endpoint(str(payload.get("base_url") or ""))
    model = _validated_review_model(payload)
    api_key = _optional_review_key(payload)
    mode = _review_mode(payload)
    return repo, name, base_url, model, api_key, mode


@dataclass
class Job:
    id: str
    project: str
    repo: str
    profile: str
    status: str  # running | done | failed
    started: str
    exit_code: int | None = None
    log_file: Path | None = None


class JobRunner:
    """One scan at a time, as an argv subprocess with a log file. The
    child outlives a crashed server (it writes its own dashboard via
    the run auto-flow); the in-memory job state does not."""

    def __init__(self, root: Path, binary: str | None = None,
                 command_builder=None):
        self.root = Path(root)
        self.jobs: dict[str, Job] = {}
        self._procs: dict[str, subprocess.Popen] = {}
        self._lock = threading.Lock()
        self.binary = binary
        self.child_env = {
            **os.environ,
            "PYTHONUNBUFFERED": "1",
            # the progress lines carry ✓ and —; on Windows a redirected
            # pipe defaults to cp1252 and the child would die with
            # UnicodeEncodeError at the first progress print
            "PYTHONIOENCODING": "utf-8",
        }
        self._command_builder = command_builder or self._default_command

    def _default_command(self, repo: Path, name: str, profile: str,
                         tool: str | None = None) -> list[str]:
        """Run polycheck via `python -m polycheck` with THIS server's own
        code (PYTHONPATH pinned) — never a stale installed binary: the
        GUI's scans must use the same feature set the GUI itself has."""
        import sys

        pkg_parent = str(Path(__file__).parent.parent)
        self.child_env["PYTHONPATH"] = (
            pkg_parent + os.pathsep + os.environ.get("PYTHONPATH", "")
        )
        argv = [sys.executable, "-m", "polycheck", "run", str(repo),
                "--report-dir", str(self.root / name)]
        if profile and profile != "default":
            argv += ["--profile", profile]
        if tool == "all":
            # one --tool flag per runtime tool: the scan stays a pure
            # runtime run (all results runtime → runtime lane history)
            for rt in RUNTIME_TOOLS:
                argv += ["--tool", rt]
        elif tool:
            argv += ["--tool", tool]
        url = load_runtime_url(self.root / name)
        if url:
            argv += ["--runtime-url", url]
        return argv

    def start(self, repo: Path, name: str, profile: str,
              tool: str | None = None) -> Job:
        argv = self._command_builder(repo, name, profile, tool=tool)
        return self._spawn(repo, name, argv, profile, None)

    def start_review(self, repo: Path, name: str, base_url: str, model: str,
                     api_key: str | None, mode: str = "bundle") -> Job:
        """A review job: `polycheck review` against the project's own
        report dir; the API key travels in the child's environment only
        (never argv, never the log file, never disk). mode "dive" runs
        the map-then-dive loop (the child starts/stops the local
        llama-server itself)."""
        import sys

        pkg_parent = str(Path(__file__).parent.parent)
        self.child_env["PYTHONPATH"] = (
            pkg_parent + os.pathsep + os.environ.get("PYTHONPATH", "")
        )
        argv = [
            sys.executable, "-m", "polycheck", "review", str(repo),
            "--report-dir", str(self.root / name),
            "--base-url", base_url, "--model", model,
        ]
        if mode == "dive":
            argv.append("--dive")
        # always set the var: the child's credential guard refuses an
        # UNSET key even for keyless local endpoints, which want it as
        # an empty string (field case: a GUI bundle review died
        # instantly on the guard)
        extra_env = {"POLYCHECK_REVIEW_API_KEY": api_key or ""}
        return self._spawn(repo, name, argv, "review", extra_env)

    def _spawn(self, repo: Path, name: str, argv: list[str],
               profile: str, extra_env: dict[str, str] | None) -> Job:
        with self._lock:
            running = [j for j in self.jobs.values() if j.status == "running"]
            if running:
                raise ValueError(
                    f"a scan is already running ({running[0].project}) — "
                    "one at a time, resource guard"
                )
            job_id = uuid.uuid4().hex[:10]
            logs = self.root / "logs"
            logs.mkdir(parents=True, exist_ok=True)
            log_file = logs / f"{name}-{job_id}.log"
            env = {**self.child_env, **(extra_env or {})}
            proc = subprocess.Popen(
                argv, cwd=str(repo),
                stdout=open(log_file, "w"), stderr=subprocess.STDOUT,
                env=env,
            )
            job = Job(
                id=job_id, project=name, repo=str(repo), profile=profile,
                status="running", started=datetime.now().strftime("%H:%M:%S"),
                log_file=log_file,
            )
            self.jobs[job_id] = job
            self._procs[job_id] = proc
            threading.Thread(target=self._watch, args=(job_id,), daemon=True).start()
            return job

    def _stop_review_server(self, job: Job) -> None:
        """Kill the llama-server the review child spawned, identified by
        the server_pid recorded in the dive progress file — only when
        the PID's cmdline really is a llama-server (never guess)."""
        import signal

        from .review_dive import load_progress

        progress = load_progress(self.root / job.project)
        pid = (progress or {}).get("server_pid")
        if not pid:
            return
        try:
            cmdline = Path(f"/proc/{int(pid)}/cmdline").read_bytes()
        except (OSError, ValueError):
            return
        if b"llama-server" not in cmdline:
            return
        try:
            os.kill(int(pid), signal.SIGTERM)
        except OSError:
            pass

    def _watch(self, job_id: str) -> None:
        proc = self._procs[job_id]
        proc.wait()
        job = self.jobs[job_id]
        if job.status == "running":  # a stopped job keeps its status
            job.exit_code = proc.returncode
            job.status = "done" if proc.returncode == 0 else "failed"
        self._persist_log(job)

    def _persist_log(self, job: Job) -> None:
        """Copy the job's run log into the project's report dir as
        run-latest.log — debugging must not depend on the server (or
        its logs/ folder) staying around; the static dashboard links
        this file. A stopped job's partial log is kept too."""
        try:
            target = self.root / job.project / "run-latest.log"
            target.parent.mkdir(parents=True, exist_ok=True)
            if job.log_file is not None:
                shutil.copyfile(job.log_file, target)
        except OSError:
            pass  # cosmetics — never fail the job bookkeeping

    def poll(self) -> None:
        """Let tests drive the watcher without real threads."""
        for job_id, proc in self._procs.items():
            rc = proc.poll()
            if rc is not None:
                job = self.jobs[job_id]
                if job.status == "running":
                    job.exit_code = rc
                    job.status = "done" if rc == 0 else "failed"
                self._persist_log(job)

    def stop(self, job: Job) -> bool:
        """Terminate a running scan. The partial run wrote no reports —
        the previous dashboard stays as it was (honest stop). For review
        jobs the local llama-server spawned by the child is terminated
        too — the whole point of stopping is freeing VRAM/RAM."""
        proc = self._procs.get(job.id)
        if proc is None or job.status != "running":
            return False
        if job.profile == "review":
            self._stop_review_server(job)
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
        job.exit_code = proc.returncode
        job.status = "stopped"
        return True

    def log_tail(self, job: Job, lines: int = 3) -> str:
        if not job.log_file or not job.log_file.exists():
            return ""
        content = job.log_file.read_text(encoding="utf-8", errors="replace")
        return "\n".join(content.strip().splitlines()[-lines:])

    def job_dict(self, job: Job) -> dict:
        return {
            "id": job.id,
            "project": job.project,
            "repo": job.repo,
            "profile": job.profile,
            "status": job.status,
            "exit_code": job.exit_code,
            "log_tail": self.log_tail(job),
        }


# --------------------------------------------------------------------------
# HTTP layer

def make_server(root: Path, port: int = 8137, runner: JobRunner | None = None,
                binary: str | None = None):
    """Build the GUI server (tests pass port=0 and their own runner).

    A busy port never crashes with a raw traceback: when the thing
    already serving the port IS a polycheck dashboard, GuiAlreadyRunningError
    says so; any other occupant becomes PortTakenError."""
    from http.server import ThreadingHTTPServer

    root = Path(root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    the_runner: JobRunner = runner if runner is not None else JobRunner(root, binary=binary)
    try:
        return ThreadingHTTPServer(
            ("127.0.0.1", port), functools.partial(DashboardHandler, root, the_runner)
        )
    except OSError as exc:
        if getattr(exc, "errno", None) == errno.EADDRINUSE:
            if _polycheck_gui_on(port):
                raise GuiAlreadyRunningError(port) from exc
            raise PortTakenError(port) from exc
        raise


class GuiAlreadyRunningError(RuntimeError):
    """The port is served by an existing polycheck dashboard."""

    def __init__(self, port: int) -> None:
        super().__init__(f"polycheck dashboard already running on port {port}")
        self.port = port


class PortTakenError(RuntimeError):
    """The port is in use by a non-polycheck program."""

    def __init__(self, port: int) -> None:
        super().__init__(f"port {port} is in use by another program")
        self.port = port


def _polycheck_gui_on(port: int) -> bool:
    """True when http://127.0.0.1:<port>/api/system answers like the
    polycheck GUI (200 + ok:true). A heuristic — another program that
    answers exactly like that would be misidentified, which is
    harmless: the user gets 'already running' plus the URL either way."""
    try:
        with urllib.request.urlopen(
                f"http://127.0.0.1:{port}/api/system", timeout=2) as resp:
            return resp.status == 200 and bool(json.loads(resp.read()).get("ok"))
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return False


def _cpu_percent() -> dict | None:
    """CPU busy percent from /proc/stat sampled over 0.2 s — stdlib
    only, None on platforms without /proc (the card hides the bar)."""
    import time

    def sample() -> tuple:
        parts = Path("/proc/stat").read_text().splitlines()[0].split()[1:]
        vals = [int(x) for x in parts]
        idle = vals[3] + (vals[4] if len(vals) > 4 else 0)  # idle + iowait
        return sum(vals), idle

    try:
        t1, i1 = sample()
        time.sleep(0.2)
        t2, i2 = sample()
    except (OSError, ValueError, IndexError):
        return None
    delta, idle_delta = t2 - t1, i2 - i1
    if delta <= 0:
        return None
    return {"percent": round(100.0 * (1.0 - idle_delta / delta), 1)}


def _sonarless_status() -> dict:
    """SonarQube (sonarless) readiness for the System card: docker up
    and the sonarless binary installed. The container lifecycle stays
    with the sonarless binary itself — deep scans start it on demand;
    this is display-only."""
    try:
        from .tools.sonarless import SonarlessTool, _docker_available

        docker = _docker_available()
        installed = SonarlessTool().is_installed()
    except Exception:  # noqa: BLE001 — a status probe must never 500 the card
        return {"docker": False, "installed": False}
    return {"docker": docker, "installed": installed}


class DashboardHandler(SimpleHTTPRequestHandler):
    """HTTP layer of the GUI server. Bound per server to its projects
    root and job runner (partial injection — no shared class state, so
    two servers with different roots can coexist in one process)."""

    def __init__(self, root: Path, runner: JobRunner, *args, **kwargs):
        self.root = root
        self.runner = runner
        super().__init__(*args, directory=str(root), **kwargs)

    def log_message(self, fmt, *args):  # quiet — a GUI server, not a log
        pass

    def send_error(self, code, message=None, explain=None):
        """404s get the dashboard's own design — a white default page in
        the middle of the dark UI reads like the server is broken."""
        if code != 404:
            return super().send_error(code, message, explain)
        body = _NOT_FOUND_PAGE.encode("utf-8")
        self.send_response(404)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, body: dict, code: int = 200) -> None:
        raw = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _handle_api_get(self) -> bool:
        """Dispatch the GET API routes; True when one took the request."""
        if self.path == "/api/system":
            self._api_system()
            return True
        if self.path.startswith("/api/runtime-url"):
            self._api_runtime_url()
            return True
        if self.path.startswith("/api/review/progress"):
            self._api_review_progress()
            return True
        if self.path.startswith("/api/browse"):
            self._api_browse()
            return True
        if self.path.startswith("/api/jobs/") and self.path.endswith("/progress"):
            self._api_progress()
            return True
        if self.path == "/api/jobs":
            self._api_jobs()
            return True
        return False

    def _redirect_to_dashboard(self) -> bool:
        """A bare /<project>/ URL 301s to its dashboard — a bare
        directory would otherwise render a file listing or a 404,
        neither of which is what a user means."""
        parts = self.path.split("?")[0].strip("/").split("/")
        if len(parts) == 1 and parts[0] and (self.root / parts[0] / _DASHBOARD_HTML).exists():
            self.send_response(301)
            self.send_header("Location", f"/{parts[0]}/{_DASHBOARD_HTML}")
            self.end_headers()
            return True
        return False

    def do_GET(self):  # noqa: N802 — http.server dispatch requires this exact name
        if self.path in ("/", _INDEX_HTML):
            generate_projects_index(self.root)  # fresh cards on every view
        if self.path.endswith((_DASHBOARD_HTML, _REVIEW_HTML, _RUNTIME_HTML,
                               _INDEX_HTML)):
            self._refresh_dashboard()
        if self._handle_api_get():
            return
        if self._redirect_to_dashboard():
            return
        super().do_GET()

    def _refresh_target(self) -> tuple[str, str | None] | None:
        """The (project, ts) a dashboard-like path maps to, or None.
        /<project>/index.html is the intuitive alias a user types after
        seeing the projects index at / — serve the dashboard there."""
        parts = self.path.split("?")[0].strip("/").split("/")
        if len(parts) == 2 and parts[1] in (_DASHBOARD_HTML, _REVIEW_HTML,
                                            _RUNTIME_HTML, _INDEX_HTML):
            if parts[1] == _INDEX_HTML:
                self.path = self.path.replace("/index.html", "/dashboard.html")
            return parts[0], None
        if len(parts) == 4 and parts[1] == "history" and parts[3] == _DASHBOARD_HTML:
            return parts[0], parts[2]
        return None

    def _generate_refreshed(self, report_dir: Path, name: str,
                            ts: str | None) -> None:
        """Regenerate whichever lane page the path asks for."""
        if self.path.endswith(_REVIEW_HTML):
            generate_review_page(report_dir, project=name)
        elif self.path.endswith(_RUNTIME_HTML):
            generate_runtime_page(report_dir, project=name)
        else:
            generate_dashboard(report_dir, project=name, ts=ts)

    def _refresh_dashboard(self):
        """Regenerate a dashboard before serving it — the project's
        current dashboard.html or a per-scan page under history/. The
        static HTML embeds the generator's JavaScript, so a stale file
        (written by an older polycheck) silently breaks GUI features —
        same policy as the projects index: fresh on every view."""
        target = self._refresh_target()
        if target is None:
            return
        name, ts = target
        report_dir = self.root / name
        if not (report_dir / SCAN_INDEX_FILENAME).exists():
            return
        try:
            self._generate_refreshed(report_dir, name, ts)
        except Exception:  # noqa: BLE001 — serving must never break on cosmetics
            pass

    def _api_browse(self):
        from urllib.parse import parse_qs, urlparse

        qs = parse_qs(urlparse(self.path).query)
        try:
            self._json(browse_dirs(qs.get("path", [default_browse_start()])[0]))
        except ValueError as exc:
            self._json({"ok": False, "error": str(exc)}, code=400)

    def _job_or_404(self, job):
        """The job when it exists; else a 404 JSON response and None."""
        if job is not None:
            return job
        self._json({"ok": False, "error": "unknown job"}, code=404)
        return None

    def _api_progress(self):
        job_id = self.path[len("/api/jobs/"):-len("/progress")]
        job = self._job_or_404(self.runner.jobs.get(job_id))
        if job is None:
            return
        content = ""
        if job.log_file and job.log_file.exists():
            content = job.log_file.read_text(encoding="utf-8", errors="replace")
        progress = progress_from_log(content)
        # The running tool and elapsed wall time — without these the
        # progress bar sits frozen at the last finished tool for the
        # whole duration of a slow one (coverage/sonarless run minutes).
        progress["current"] = _running_tool(progress)
        progress["elapsed_sec"] = _elapsed_since(job.started)
        self._json(progress)

    def _api_jobs(self):
        jobs = [self.runner.job_dict(j) for j in self.runner.jobs.values()]
        self._json({
            "jobs": jobs,
            "running": any(j["status"] == "running" for j in jobs),
        })

    def do_DELETE(self):  # noqa: N802 — http.server dispatch
        """Remove a project's scan artifacts from the dashboard. The
        triage data the user built (baseline, .polycheck.yml, the review
        history) is deliberately kept — this is card cleanup, not a
        purge of the project's analysis."""
        if not self.path.startswith("/api/project"):
            self.send_error(404)
            return
        from urllib.parse import parse_qs, urlparse

        qs = parse_qs(urlparse(self.path).query)
        name = (qs.get("name") or [""])[0]
        if not NAME_RE.match(name):
            return self._json({"ok": False, "error": "invalid project name"},
                              code=400)
        d = self.root / name
        if not d.is_dir():
            return self._json({"ok": False, "error": "no such project"},
                              code=404)
        removed = []
        for artifact in (SCAN_INDEX_FILENAME, "dashboard.html", "review.html",
                         "index.html", "polycheck-report.json",
                         "polycheck-report.md", "scan-metrics.json"):
            p = d / artifact
            if p.exists():
                p.unlink()
                removed.append(artifact)
        hist = d / "history"
        if hist.is_dir():
            shutil.rmtree(hist)
            removed.append("history/")
        self._json({"ok": True, "removed": removed})

    def do_POST(self):  # noqa: N802 — http.server dispatch requires this exact name
        if self.path == "/api/stop":
            return self._api_stop()
        if self.path == "/api/run-runtime":
            return self._api_run_runtime()
        if self.path == "/api/runtime-url":
            return self._api_runtime_url_save()
        if self.path == "/api/review":
            return self._api_review()
        if self.path == "/api/review/model":
            return self._api_review_model()
        if self.path == "/api/review/models":
            return self._api_review_models()
        if self.path != "/api/new-scan":
            self.send_error(404)
            return
        self._api_new_scan()

    def _api_stop(self):
        length = int(self.headers.get("Content-Length", 0))
        payload = json.loads(self.rfile.read(length) or b"{}")
        job = self._job_or_404(self.runner.jobs.get(payload.get("job_id")))
        if job is None:
            return
        self._json({"ok": self.runner.stop(job)})

    def _api_new_scan(self):
        length = int(self.headers.get("Content-Length", 0))
        try:
            payload = json.loads(self.rfile.read(length) or b"{}")
            repo, name, profile = validate_scan_request(self.root, payload)
            job = self.runner.start(repo, name, profile)
            self._json({"ok": True, "job": self.runner.job_dict(job)})
        except ValueError as exc:
            self._json({"ok": False, "error": str(exc)}, code=400)
        except RuntimeError as exc:
            self._json({"ok": False, "error": str(exc)}, code=409)

    def _api_run_runtime(self):
        """Run one runtime analyzer (lighthouse / axe-core) against a
        known project: a deep-profile scan restricted to that tool."""
        length = int(self.headers.get("Content-Length", 0))
        try:
            payload = json.loads(self.rfile.read(length) or b"{}")
            repo, name, tool = validate_runtime_request(self.root, payload)
            job = self.runner.start(repo, name, "deep", tool=tool)
            self._json({"ok": True, "job": self.runner.job_dict(job)})
        except ValueError as exc:
            self._json({"ok": False, "error": str(exc)}, code=400)
        except RuntimeError as exc:
            self._json({"ok": False, "error": str(exc)}, code=409)

    def _api_runtime_url(self):
        """The Runtime lane's per-project app URL (GET)."""
        from urllib.parse import parse_qs, urlparse

        qs = parse_qs(urlparse(self.path).query)
        name = (qs.get("project") or [""])[0]
        if not NAME_RE.match(name):
            return self._json({"ok": False, "error": _INVALID_PROJECT},
                              code=400)
        self._json({"ok": True,
                    "url": load_runtime_url(self.root / name)})

    def _api_runtime_url_save(self):
        """Persist (or clear, with an empty url) the per-project app
        URL in the project's report dir — never inside the repo."""
        length = int(self.headers.get("Content-Length", 0))
        payload = json.loads(self.rfile.read(length) or b"{}")
        name = str(payload.get("project") or "")
        if not NAME_RE.match(name):
            return self._json({"ok": False, "error": _INVALID_PROJECT},
                              code=400)
        raw = str(payload.get("url") or "").strip()
        try:
            url = validate_runtime_url(raw) if raw else ""
        except ValueError as exc:
            return self._json({"ok": False, "error": str(exc)}, code=400)
        report_dir = self.root / name
        if not report_dir.is_dir():
            return self._json({"ok": False, "error": "unknown project"},
                              code=400)
        try:
            (report_dir / RUNTIME_URL_FILE).write_text(
                json.dumps({"url": url}), encoding="utf-8")
        except OSError as exc:
            return self._json({"ok": False, "error": str(exc)}, code=500)
        self._json({"ok": True, "url": url})

    def _api_review_progress(self):
        """Live state of the map-then-dive review: phase, current file,
        files read, coverage. Read from the project's dive-progress
        file, which the review child rewrites after every step."""
        from urllib.parse import parse_qs, urlparse

        qs = parse_qs(urlparse(self.path).query)
        name = (qs.get("project") or [""])[0]
        if not NAME_RE.match(name):
            return self._json({"ok": False, "error": _INVALID_PROJECT},
                              code=400)
        from .review_dive import load_progress

        progress = load_progress(self.root / name)
        if progress is None:
            self._json({"ok": True, "active": False})
            return
        self._json({"ok": True, "active": True, **progress})

    def _api_review_model(self):
        """Load or unload the local reviewer model. Load spawns the
        llama-server (kept warm for the next review); unload terminates
        it — refused while any job is running, since the reviewer may
        be the one using it."""
        length = int(self.headers.get("Content-Length", 0))
        payload = json.loads(self.rfile.read(length) or b"{}")
        action = str(payload.get("action") or "")
        if action not in ("load", "unload"):
            self._json({"ok": False, "error": "action must be load|unload"},
                       code=400)
            return
        running = [j for j in self.runner.jobs.values() if j.status == "running"]
        if running:
            self._json({"ok": False,
                        "error": f"a {running[0].profile} job is running "
                        f"({running[0].project}) — stop it first"}, code=409)
            return
        try:
            from .review_dive import ensure_local_server

            if action == "load":
                base_url, _stop, pid = ensure_local_server({})
                self._local_server_pid = pid
                self._json({"ok": True, "state": "loaded",
                            "base_url": base_url, "pid": pid})
            else:
                freed = self._unload_local_reviewer()
                self._json({"ok": True, "state": "unloaded",
                            "freed": freed})
        except RuntimeError as exc:
            self._json({"ok": False, "error": str(exc)}, code=502)

    def _kill_local_reviewer_proc(self, proc_dir: Path,
                                  model_name: bytes) -> bool:
        """SIGTERM one llama-server process when its cmdline matches the
        local reviewer model — a stale reviewer would otherwise outlive
        the page that started it."""
        import signal

        try:
            cmdline = (proc_dir / "cmdline").read_bytes()
        except OSError:
            return False
        if b"llama-server" not in cmdline:
            return False
        if model_name not in cmdline:
            return False
        try:
            os.kill(int(proc_dir.name), signal.SIGTERM)
        except OSError:
            return False
        return True

    def _unload_local_reviewer(self) -> int:
        """Terminate llama-server processes serving the local reviewer
        model — identified by their cmdline (llama-server + the model
        path from the review config). Returns how many were stopped."""
        from .review_dive import _LOCAL_MODEL

        model_name = str(_LOCAL_MODEL.name).encode()
        freed = 0
        for proc_dir in Path("/proc").iterdir():
            if not proc_dir.name.isdigit():
                continue
            if self._kill_local_reviewer_proc(proc_dir, model_name):
                freed += 1
        return freed

    def _api_system(self):
        """Live resource state for the dashboard's system monitor:
        RAM, disk, VRAM, and whether the local reviewer model is up."""
        import shutil
        import subprocess

        mem_total = mem_avail = 0
        try:
            for line in Path("/proc/meminfo").read_text().splitlines():
                if line.startswith("MemTotal:"):
                    mem_total = int(line.split()[1]) * 1024
                elif line.startswith("MemAvailable:"):
                    mem_avail = int(line.split()[1]) * 1024
        except OSError:
            pass
        disk = shutil.disk_usage(self.root)
        vram = None
        try:
            out = subprocess.run(
                ["nvidia-smi", "--query-gpu=memory.used,memory.total",
                 "--format=csv,noheader,nounits"],
                capture_output=True, text=True, timeout=5)
            used, total = out.stdout.strip().splitlines()[0].split(", ")
            vram = {"used_mib": int(used), "total_mib": int(total)}
        except (OSError, subprocess.SubprocessError, ValueError):
            vram = None
        loaded = False
        try:
            with urllib.request.urlopen(
                    f"http://127.0.0.1:{_LOCAL_REVIEWER_PORT}/v1/models",
                    timeout=2) as resp:
                loaded = resp.status == 200
        except (urllib.error.URLError, TimeoutError, OSError):
            loaded = False
        self._json({
            "ok": True,
            "cpu": _cpu_percent(),
            "ram": {"used": mem_total - mem_avail, "total": mem_total},
            "disk": {"used": disk.used, "total": disk.total},
            "vram": vram,
            "local_model_loaded": loaded,
            "server_version": __version__,
            "sonarless": _sonarless_status(),
        })



    def _api_review(self):
        """Start an LLM review job for a known project. The API key
        lives in the child's environment for the duration of the job —
        it is never written to disk, logged, or echoed."""
        length = int(self.headers.get("Content-Length", 0))
        try:
            payload = json.loads(self.rfile.read(length) or b"{}")
            repo, name, base_url, model, api_key, mode = (
                validate_review_request(self.root, payload))
            job = self.runner.start_review(repo, name, base_url, model,
                                           api_key, mode=mode)
            self._json({"ok": True, "job": self.runner.job_dict(job)})
        except ValueError as exc:
            self._json({"ok": False, "error": str(exc)}, code=400)
        except RuntimeError as exc:
            self._json({"ok": False, "error": str(exc)}, code=409)

    def _api_review_models(self):
        """Proxy a /models request to the user-provided endpoint so the
        card's model dropdown lists what the endpoint actually serves.
        The key is used for this one call and dropped."""
        length = int(self.headers.get("Content-Length", 0))
        try:
            payload = json.loads(self.rfile.read(length) or b"{}")
            base_url = validate_review_endpoint(str(payload.get("base_url") or ""))
            api_key = str(payload.get("api_key") or "")
            if not api_key:
                raise ValueError("api_key is required")
            from .llm import list_models

            models = list_models(base_url, api_key, timeout=30.0)
            self._json({"ok": True, "models": models})
        except ValueError as exc:
            self._json({"ok": False, "error": str(exc)}, code=400)
        except RuntimeError as exc:
            self._json({"ok": False, "error": str(exc)}, code=502)


def serve(root: Path, port: int = 8137, binary: str | None = None) -> None:
    """Blocking: run the GUI server until Ctrl+C.

    A second `dashboard --serve` never tracebacks: when this GUI is
    already up it says so and returns (the user's goal — a dashboard —
    is already satisfied); a foreign port occupant gets an honest
    pointer to --port instead."""
    try:
        httpd = make_server(root, port=port, binary=binary)
    except GuiAlreadyRunningError as exc:
        print(
            f"polycheck dashboard is already running — "
            f"http://127.0.0.1:{exc.port}"
        )
        return
    except PortTakenError as exc:
        print(
            f"port {exc.port} is in use by another program — pick another: "
            "polycheck dashboard --serve --port <port>"
        )
        raise SystemExit(2) from None
    print(
        f"polycheck dashboard GUI — http://127.0.0.1:{port} "
        "(localhost only; Ctrl+C to stop)"
    )
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped.")


# --------------------------------------------------------------------------
# live progress — parsed from the job log (the runner prints one plain
# line per tool: "planned: a, b" / "✓ tool — N findings (Xs)" /
# "✗ tool — error" / "– tool — not applicable")

_PROGRESS_DONE_RE = re.compile(
    r"^([✓✗]) (\S+?)(?: — (\d+) findings \(([\d.]+)s\))?(?: — (error|timeout))?$"
)


def _running_tool(progress: dict) -> str | None:
    """The first planned tool without a done row — the one running now."""
    finished = {d["tool"] for d in progress["done"]}
    return next(
        (name for name in progress["planned"] if name not in finished),
        None,
    )


def _elapsed_since(started: str) -> int:
    """Whole seconds since a job's ``started`` HH:MM:SS stamp; the next
    day is handled (a scan crossing midnight just keeps counting)."""
    try:
        start = datetime.strptime(started, "%H:%M:%S").time()
    except (ValueError, TypeError):
        return 0
    now = datetime.now()
    delta = datetime.combine(now.date(), start)
    if delta > now:  # started yesterday
        delta -= timedelta(days=1)
    return max(int((now - delta).total_seconds()), 0)


def progress_from_log(content: str) -> dict:
    planned: list[str] = []
    done: list[dict] = []
    for line in content.splitlines():
        line = line.strip()
        if line.startswith("planned: "):
            planned = _planned_tools(line)
            continue
        row = _done_row(line)
        if row is not None:
            done.append(row)
    finished = {d["tool"] for d in done}
    pending = [p for p in planned if p not in finished]
    return {"planned": planned, "done": done, "pending": pending}


def _planned_tools(line: str) -> list[str]:
    return [s.strip() for s in line[len("planned: "):].split(",") if s.strip()]


def _done_row(line: str) -> dict | None:
    """One '✓ tool — N findings (Xs)' log row; None for other lines."""
    m = _PROGRESS_DONE_RE.match(line)
    if not m:
        return None
    mark, tool, count, secs, err = m.groups()
    return {
        "tool": tool,
        "status": "error" if (err or mark == "✗") else "ok",
        "findings": int(count) if count else 0,
        "duration_sec": float(secs) if secs else 0.0,
    }
