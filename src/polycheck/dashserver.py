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

import functools
import json
import os
import re
import subprocess
import threading
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from http.server import SimpleHTTPRequestHandler
from pathlib import Path

from .history import RUNTIME_TOOLS, generate_dashboard, generate_projects_index

_INDEX_HTML = "/index.html"
_DASHBOARD_HTML = "dashboard.html"

NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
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


def validate_runtime_request(root: Path, payload: dict) -> tuple[Path, str, str]:
    """Validate a Run-runtime request → (repo_path, project_name, tool).

    The tool is allowlisted (no arbitrary CLI args reach the child), the
    project must already exist under the projects root, and the repo
    path comes from that project's own scan history — never from the
    request.
    """
    root = Path(root).resolve()
    name = str(payload.get("project") or "")
    if not NAME_RE.match(name):
        raise ValueError(f"invalid project name: {name!r}")
    tool = str(payload.get("tool") or "")
    if tool not in RUNTIME_TOOLS:
        raise ValueError(f"unknown runtime tool: {tool!r}")
    project_dir = root / name
    if not project_dir.is_dir():
        raise ValueError(f"unknown project: {name}")
    index_path = project_dir / "scan-index.json"
    if not index_path.exists():
        raise ValueError(f"project has no scan history: {name}")
    try:
        index = json.loads(index_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        raise ValueError(f"unreadable scan history: {name}") from None
    repo_path = (index[-1].get("repo_path") or "").strip() if index else ""
    repo = Path(repo_path).expanduser().resolve() if repo_path else None
    if repo is None or not repo.is_dir():
        raise ValueError(
            f"project has no rescan-able repo path recorded: {name}")
    if root == repo:
        raise ValueError(
            "that is the projects root itself — scanning it would recurse"
        )
    return repo, name, tool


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

        import polycheck

        pkg_parent = str(Path(polycheck.__file__).parent.parent)
        self.child_env["PYTHONPATH"] = (
            pkg_parent + os.pathsep + os.environ.get("PYTHONPATH", "")
        )
        argv = [sys.executable, "-m", "polycheck", "run", str(repo),
                "--report-dir", str(self.root / name)]
        if profile and profile != "default":
            argv += ["--profile", profile]
        if tool:
            argv += ["--tool", tool]
        return argv

    def start(self, repo: Path, name: str, profile: str,
              tool: str | None = None) -> Job:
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
            argv = self._command_builder(repo, name, profile, tool=tool)
            proc = subprocess.Popen(
                argv, cwd=str(repo),
                stdout=open(log_file, "w"), stderr=subprocess.STDOUT,
                env=self.child_env,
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

    def _watch(self, job_id: str) -> None:
        proc = self._procs[job_id]
        proc.wait()
        job = self.jobs[job_id]
        if job.status == "running":  # a stopped job keeps its status
            job.exit_code = proc.returncode
            job.status = "done" if proc.returncode == 0 else "failed"

    def poll(self) -> None:
        """Let tests drive the watcher without real threads."""
        for job_id, proc in self._procs.items():
            rc = proc.poll()
            if rc is not None:
                job = self.jobs[job_id]
                if job.status == "running":
                    job.exit_code = rc
                    job.status = "done" if rc == 0 else "failed"

    def stop(self, job: Job) -> bool:
        """Terminate a running scan. The partial run wrote no reports —
        the previous dashboard stays as it was (honest stop)."""
        proc = self._procs.get(job.id)
        if proc is None or job.status != "running":
            return False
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
    """Build the GUI server (tests pass port=0 and their own runner)."""
    from http.server import ThreadingHTTPServer

    root = Path(root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    the_runner: JobRunner = runner if runner is not None else JobRunner(root, binary=binary)
    return ThreadingHTTPServer(
        ("127.0.0.1", port), functools.partial(DashboardHandler, root, the_runner)
    )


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

    def _json(self, body: dict, code: int = 200) -> None:
        raw = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):  # noqa: N802 — http.server dispatch requires this exact name
        if self.path in ("/", _INDEX_HTML):
            generate_projects_index(self.root)  # fresh cards on every view
        if self.path.endswith((_DASHBOARD_HTML, _INDEX_HTML)):
            self._refresh_dashboard()
        if self.path.startswith("/api/browse"):
            return self._api_browse()
        if self.path.startswith("/api/jobs/") and self.path.endswith("/progress"):
            return self._api_progress()
        if self.path == "/api/jobs":
            return self._api_jobs()
        # /<project>/ → the dashboard (a bare directory would otherwise
        # render a file listing or a 404 — neither is what a user means).
        parts = self.path.split("?")[0].strip("/").split("/")
        if len(parts) == 1 and parts[0] and (self.root / parts[0] / _DASHBOARD_HTML).exists():
            self.send_response(301)
            self.send_header("Location", f"/{parts[0]}/{_DASHBOARD_HTML}")
            self.end_headers()
            return
        super().do_GET()

    def _refresh_dashboard(self):
        """Regenerate a dashboard before serving it — the project's
        current dashboard.html or a per-scan page under history/. The
        static HTML embeds the generator's JavaScript, so a stale file
        (written by an older polycheck) silently breaks GUI features —
        same policy as the projects index: fresh on every view."""
        parts = self.path.split("?")[0].strip("/").split("/")
        if len(parts) == 2 and parts[1] in (_DASHBOARD_HTML, _INDEX_HTML):
            # /<project>/index.html is the intuitive alias a user types
            # after seeing the projects index at / — serve the dashboard.
            name, ts = parts[0], None
            self.path = self.path.replace("/index.html", "/dashboard.html")
        elif len(parts) == 4 and parts[1] == "history" and parts[3] == _DASHBOARD_HTML:
            name, ts = parts[0], parts[2]
        else:
            return
        report_dir = self.root / name
        if not (report_dir / "scan-index.json").exists():
            return
        try:
            generate_dashboard(report_dir, project=name, ts=ts)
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

    def do_POST(self):  # noqa: N802 — http.server dispatch requires this exact name
        if self.path == "/api/stop":
            return self._api_stop()
        if self.path == "/api/run-runtime":
            return self._api_run_runtime()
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


def serve(root: Path, port: int = 8137, binary: str | None = None) -> None:
    """Blocking: run the GUI server until Ctrl+C."""
    httpd = make_server(root, port=port, binary=binary)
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
