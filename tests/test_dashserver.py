"""Tests for the GUI server core: request validation, job lifecycle,
serialization. The HTTP layer is thin glue over these."""
from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from polycheck.dashserver import JobRunner, make_server, validate_scan_request


def test_validate_request_happy_path(tmp_path: Path):
    repo = tmp_path / "myrepo"
    repo.mkdir()
    root = tmp_path / "projects"
    root.mkdir()
    repo_path, name, profile = validate_scan_request(root, {"repo_path": str(repo)})
    assert repo_path == repo.resolve() or repo_path == repo
    assert name == "myrepo"
    assert profile == "default"


def test_validate_request_explicit_profile_and_name(tmp_path: Path):
    repo = tmp_path / "myrepo"
    repo.mkdir()
    root = tmp_path / "projects"
    root.mkdir()
    _, name, profile = validate_scan_request(
        root, {"repo_path": str(repo), "profile": "deep", "name": "my-fork"}
    )
    assert name == "my-fork"
    assert profile == "deep"




def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "r"
    repo.mkdir()
    return repo


def _wait_settled(runner, job, status: str, timeout: float = 5.0) -> None:
    """Poll until the job reaches status (or the deadline trips)."""
    deadline = time.time() + timeout
    while time.time() < deadline and job.status == "running":
        runner.poll()
        time.sleep(0.05)
    assert job.status == status

def test_validate_request_rejects_missing_dir(tmp_path: Path):
    with pytest.raises(ValueError, match="not a directory"):
        validate_scan_request(tmp_path, {"repo_path": str(tmp_path / "nope")})


def test_validate_request_rejects_file_path(tmp_path: Path):
    f = tmp_path / "file.txt"
    f.write_text("x", encoding="utf-8")
    with pytest.raises(ValueError, match="not a directory"):
        validate_scan_request(tmp_path, {"repo_path": str(f)})


@pytest.mark.parametrize(
    ("extra", "match"),
    [
        ({"profile": "ultra"}, "unknown profile"),
        ({"name": "../escape"}, "invalid project name"),
    ],
)
def test_validate_request_rejects_bad_options(tmp_path: Path, extra: dict, match: str):
    payload = {"repo_path": str(_repo(tmp_path)), **extra}
    with pytest.raises(ValueError, match=match):
        validate_scan_request(tmp_path, payload)


def test_validate_request_allows_repo_inside_projects_root(tmp_path: Path):
    """Repos cloned into the projects root are the normal case — only
    scanning the root itself would recurse."""
    root = tmp_path / "projects"
    inner = root / "someproject"
    inner.mkdir(parents=True)
    _, name, _ = validate_scan_request(root, {"repo_path": str(inner)})
    assert name == "someproject"


def test_validate_request_rejects_scanning_the_root_itself(tmp_path: Path):
    root = tmp_path / "projects"
    root.mkdir()
    with pytest.raises(ValueError, match="would recurse"):
        validate_scan_request(root, {"repo_path": str(root)})


def _fake_builder(script: str):
    """A command builder that runs a tiny python script as the 'scan'."""
    def build(repo: Path, name: str, profile: str, tool: str | None = None) -> list[str]:
        return [sys.executable, "-c", script]
    return build


def test_job_lifecycle_running_to_done(tmp_path: Path):
    runner = JobRunner(tmp_path, command_builder=_fake_builder(
        "import time; time.sleep(0.3); print('DONE-LINE')"))
    job = runner.start(_repo(tmp_path), "proj", "default")
    assert job.status == "running"
    _wait_settled(runner, job, "done")
    assert job.exit_code == 0
    assert "DONE-LINE" in runner.log_tail(job)


def test_scan_child_gets_utf8_io_encoding():
    """The scan child prints the progress lines with ✓ and — (0.3.40);
    on Windows a redirected pipe defaults to cp1252, so without
    PYTHONIOENCODING=utf-8 the child dies with UnicodeEncodeError at the
    first progress line (CI, live 2026-12-18)."""
    runner = JobRunner(Path("."), command_builder=_fake_builder("print('x')"))
    assert runner.child_env["PYTHONIOENCODING"] == "utf-8"
    assert runner.child_env["PYTHONUNBUFFERED"] == "1"


def test_failed_scan_marks_failed(tmp_path: Path):
    runner = JobRunner(tmp_path, command_builder=_fake_builder(
        "import sys; print('boom-line'); sys.exit(1)"))
    job = runner.start(_repo(tmp_path), "proj", "deep")
    _wait_settled(runner, job, "failed")
    assert job.exit_code == 1
    assert "boom-line" in runner.log_tail(job)


def test_one_scan_at_a_time(tmp_path: Path):
    runner = JobRunner(tmp_path, command_builder=_fake_builder(
        "import time; time.sleep(1)"))
    (tmp_path / "r1").mkdir()
    runner.start(tmp_path / "r1", "a", "default")
    with pytest.raises(ValueError, match="already running"):
        runner.start(tmp_path / "r2", "b", "default")


def test_job_serialization_for_the_gui(tmp_path: Path):
    runner = JobRunner(tmp_path, command_builder=_fake_builder("print('x')"))
    (tmp_path / "r").mkdir()
    job = runner.start(tmp_path / "r", "proj", "deep")
    data = runner.job_dict(job)
    assert data["project"] == "proj"
    assert data["profile"] == "deep"
    assert data["status"] == "running"
    assert "log_tail" in data




def _get_json(url: str, timeout: float = 5.0):
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        return json.loads(resp.read())


def _wait_progress(port: int, job_id: str, timeout: float = 5.0) -> dict:
    """Poll the job's progress until the plan line lands (the child needs
    a moment to print)."""
    deadline = time.time() + timeout
    prog: dict = {"planned": []}
    while time.time() < deadline and not prog["planned"]:
        prog = _get_json(f"http://127.0.0.1:{port}/api/jobs/{job_id}/progress")
        if prog["planned"]:
            break
        time.sleep(0.1)
    return prog


def _wait_http_job_done(port: int, job_id: str, timeout: float = 5.0) -> str:
    """Poll /api/jobs until the job leaves 'running'; returns its status."""
    deadline = time.time() + timeout
    status = "running"
    while time.time() < deadline and status == "running":
        jobs = _get_json(f"http://127.0.0.1:{port}/api/jobs")["jobs"]
        status = jobs[0]["status"]
        time.sleep(0.05)
    return status

def test_http_gui_end_to_end(tmp_path: Path):
    """The real HTTP server on an ephemeral port: POST a scan, poll the
    job, watch it complete — with a fake runner command."""
    import threading

    from polycheck.dashserver import make_server

    runner = JobRunner(tmp_path, command_builder=_fake_builder(
        "print('planned: alpha, beta')\n"
        "print('✓ alpha — 3 findings (0.1s)')\n"
        "import time; time.sleep(0.6); print('scan finished')"))
    (tmp_path / "therepo").mkdir()
    httpd = make_server(tmp_path, port=0, runner=runner)
    port = httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/new-scan",
            data=json.dumps({"repo_path": str(tmp_path / "therepo"),
                             "profile": "deep"}).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            body = json.loads(resp.read())
        assert body["ok"] is True
        assert body["job"]["project"] == "therepo"

        # live progress while the job runs: planned = pending + done
        prog = _wait_progress(port, body["job"]["id"])
        assert prog["planned"] == ["alpha", "beta"]
        assert any(d["tool"] == "alpha" for d in prog["done"])
        assert "beta" in prog["pending"]

        assert _wait_http_job_done(port, body["job"]["id"]) == "done"

        # a bad request gets a 400 with the reason
        bad = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/new-scan",
            data=json.dumps({"repo_path": "/does/not/exist"}).encode(),
            headers={"Content-Type": "application/json"},
        )
        with pytest.raises(urllib.error.HTTPError) as exc_info:
            urllib.request.urlopen(bad, timeout=5)
        assert exc_info.value.code == 400
        assert "not a directory" in json.loads(exc_info.value.read())["error"]
    finally:
        httpd.shutdown()


def test_browse_dirs_lists_subdirectories(tmp_path: Path):
    from polycheck.dashserver import browse_dirs

    root = tmp_path / "github"
    (root / "repo-a").mkdir(parents=True)
    (root / "repo-b").mkdir()
    (root / ".hidden").mkdir()
    (root / "file.txt").write_text("x", encoding="utf-8")

    result = browse_dirs(root)
    assert result["path"] == str(root.resolve())
    assert "repo-a" in result["dirs"] and "repo-b" in result["dirs"]
    assert ".hidden" not in result["dirs"]
    assert "file.txt" not in result["dirs"]
    # up-navigation works everywhere: the folder browser is trusted like
    # the user's own shell (localhost, no auth)
    assert result["parent"] == str(root.parent)


def test_browse_dirs_navigates_and_returns_parent(tmp_path: Path):
    from polycheck.dashserver import browse_dirs

    parent = tmp_path / "github"
    (parent / "repo-a").mkdir(parents=True)
    result = browse_dirs(parent / "repo-a")
    assert result["parent"] == str(parent.resolve())
    assert result["dirs"] == []


def test_browse_dirs_rejects_missing_and_files(tmp_path: Path):
    from polycheck.dashserver import browse_dirs

    with pytest.raises(ValueError, match="not a directory"):
        browse_dirs(tmp_path / "nope")
    f = tmp_path / "f.txt"
    f.write_text("x", encoding="utf-8")
    with pytest.raises(ValueError, match="not a directory"):
        browse_dirs(f)


def test_progress_from_log_parses_the_live_lines():
    from polycheck.dashserver import progress_from_log

    log = "\n".join([
        "polycheck 0.3.39 — /repo",
        "Detected: python, go",
        "planned: ruff, clippy, govulncheck",
        "✓ ruff — 12 findings (0.2s)",
        "✗ mypy — error",
        "✓ clippy — 76 findings (10.4s)",
        "– pip-audit — not applicable",
    ])
    p = progress_from_log(log)
    assert p["planned"] == ["ruff", "clippy", "govulncheck"]
    tools = {d["tool"]: d for d in p["done"]}
    assert tools["ruff"]["findings"] == 12 and tools["ruff"]["status"] == "ok"
    assert tools["mypy"]["status"] == "error"
    assert tools["clippy"]["duration_sec"] == pytest.approx(10.4)
    assert p["pending"] == ["govulncheck"]  # planned but not finished yet


def test_runner_stop_marks_job_stopped(tmp_path: Path):
    runner = JobRunner(tmp_path, command_builder=_fake_builder(
        "import time; print('planned: a'); print('✓ a — 1 findings (0.1s)'); time.sleep(30)"))
    (tmp_path / "r").mkdir()
    job = runner.start(tmp_path / "r", "slow", "default")
    time.sleep(0.4)
    assert runner.stop(job) is True
    runner.poll()
    assert job.status == "stopped"
    assert "planned: a" in runner.log_tail(job)


def test_dashboard_html_regenerated_on_get(tmp_path: Path):
    """A served dashboard embeds the generator's JS — a stale file (made
    by an older polycheck) silently breaks GUI features. Like the
    projects index, the server regenerates dashboard.html from the scan
    history before serving it."""
    import threading
    import urllib.request
    from types import SimpleNamespace

    from polycheck.dashserver import make_server
    from polycheck.finding import Category, Finding, Severity
    from polycheck.history import snapshot_history

    proj = tmp_path / "demo"
    proj.mkdir()
    finding = Finding(
        tool="ruff", rule="F401", severity=Severity.LOW, category=Category.DEAD_CODE,
        message="unused import", file="a.py", line=1, column=0, fixable=False,
    )
    result = SimpleNamespace(tool="ruff", status="ok", finding_count=1,
                             duration_sec=1.0)
    snapshot_history(proj, [finding], [result], None, "default",
                     repo_path=str(tmp_path))
    stale = proj / "dashboard.html"
    stale.write_text("<html>STALE-MARKER</html>", encoding="utf-8")

    httpd = make_server(tmp_path, port=0, runner=JobRunner(tmp_path))
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        with urllib.request.urlopen(
            f"http://127.0.0.1:{port}/demo/dashboard.html", timeout=5
        ) as resp:
            served = resp.read().decode()
        assert "STALE-MARKER" not in served
        assert "window.__PC_DATA__" in served
    finally:
        httpd.shutdown()


def test_http_stop_endpoint(tmp_path: Path):
    import json as _json
    import threading
    import urllib.request

    from polycheck.dashserver import make_server

    (tmp_path / "therepo").mkdir()
    runner = JobRunner(tmp_path, command_builder=_fake_builder(
        "import time; time.sleep(30)"))
    httpd = make_server(tmp_path, port=0, runner=runner)
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/new-scan",
            data=_json.dumps({"repo_path": str(tmp_path / "therepo")}).encode(),
            headers={"Content-Type": "application/json"})
        job = _json.loads(urllib.request.urlopen(req, timeout=5).read())["job"]
        stop = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/stop",
            data=_json.dumps({"job_id": job["id"]}).encode(),
            headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(stop, timeout=5) as resp:
            body = _json.loads(resp.read())
        assert body["ok"] is True
        deadline = time.time() + 5
        while time.time() < deadline:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/jobs", timeout=5) as r:
                jobs = _json.loads(r.read())["jobs"]
            if jobs[0]["status"] == "stopped":
                break
            time.sleep(0.05)
        assert jobs[0]["status"] == "stopped"
    finally:
        httpd.shutdown()


def test_running_tool_is_first_unfinished_planned():
    from polycheck.dashserver import _running_tool

    progress = {"planned": ["a", "b", "c"], "done": [{"tool": "a"}]}
    assert _running_tool(progress) == "b"


def test_running_tool_none_when_all_done():
    from polycheck.dashserver import _running_tool

    progress = {"planned": ["a"], "done": [{"tool": "a"}]}
    assert _running_tool(progress) is None


def test_elapsed_since_handles_midnight_rollover():
    from datetime import datetime, timedelta

    from polycheck.dashserver import _elapsed_since

    stamp = (datetime.now() - timedelta(hours=2)).strftime("%H:%M:%S")
    assert 7100 <= _elapsed_since(stamp) <= 7300
    assert _elapsed_since("not-a-time") == 0


def test_run_runtime_endpoint_runs_single_tool(tmp_path: Path):
    """The Runtime card's Run button: POST /api/run-runtime starts a
    deep scan restricted to the allowlisted tool, with the repo path
    coming from the project's own scan history."""
    (tmp_path / "webproj").mkdir()
    (tmp_path / "webproj" / "scan-index.json").write_text(json.dumps([
        {"ts": "1", "repo_path": str(tmp_path / "therepo"),
         "total": 0, "by_severity": {}, "tools": [], "new": [], "fixed": [],
         "prev_total": 0, "loc": None, "score": None, "grade": None,
         "profile": "default", "repo": "therepo",
         "file": "history/1.json", "ts_display": "x"}]), encoding="utf-8")
    (tmp_path / "therepo").mkdir()
    calls: list[list[str]] = []

    def build(repo, name, profile, tool=None):
        calls.append([str(repo), name, profile, tool])
        return [sys.executable, "-c", "print('ok')"]

    httpd = make_server(tmp_path, port=0, runner=JobRunner(tmp_path, command_builder=build))
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/api/run-runtime",
        data=json.dumps({"project": "webproj", "tool": "lighthouse"}).encode(),
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=5) as resp:
        body = json.loads(resp.read())
    assert body["ok"] is True
    assert calls == [[str(tmp_path / "therepo"), "webproj", "deep", "lighthouse"]]
    assert _wait_http_job_done(port, body["job"]["id"]) == "done"


def test_run_runtime_rejects_unknown_tool_and_project(tmp_path: Path):
    (tmp_path / "webproj").mkdir()
    httpd = make_server(tmp_path, port=0, runner=JobRunner(tmp_path))
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    for payload, expect in (
        ({"project": "webproj", "tool": "curl"}, "unknown runtime tool"),
        ({"project": "nope", "tool": "lighthouse"}, "unknown project"),
    ):
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/run-runtime",
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"})
        try:
            urllib.request.urlopen(req, timeout=5)
            raised = None
        except urllib.error.HTTPError as exc:
            raised = json.loads(exc.read())["error"]
        assert raised is not None and expect in raised, (payload, raised)


def _mk_project(tmp_path: Path, name: str = "webproj",
                repo: str | None = None):
    (tmp_path / name).mkdir(exist_ok=True)
    (tmp_path / name / "scan-index.json").write_text(json.dumps([
        {"ts": "1", "repo_path": repo or str(tmp_path / "therepo"),
         "total": 0, "by_severity": {}, "tools": [], "new": [], "fixed": [],
         "prev_total": 0, "loc": None, "score": None, "grade": None,
         "profile": "default", "repo": name,
         "file": "history/1.json", "ts_display": "x"}]), encoding="utf-8")
    if repo is None:
        (tmp_path / "therepo").mkdir(exist_ok=True)


def test_review_endpoint_starts_review_job(tmp_path: Path):
    _mk_project(tmp_path)
    (tmp_path / "therepo" / ".polycheck.yml").write_text(
        "review:\n  base_url: placeholder\n", encoding="utf-8")
    httpd = make_server(tmp_path, port=0, runner=JobRunner(tmp_path))
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/api/review",
        data=json.dumps({"project": "webproj",
                         "base_url": "http://127.0.0.1:9/v1",
                         "model": "test-model",
                         "api_key": "k"}).encode(),
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=5) as resp:
        body = json.loads(resp.read())
    assert body["ok"] is True
    assert body["job"]["profile"] == "review"
    # the child exits nonzero fast (no reachable endpoint) — the job
    # lifecycle itself is what the endpoint guarantees
    assert _wait_http_job_done(port, body["job"]["id"], timeout=20) \
        in ("done", "failed")


def test_review_endpoint_validation(tmp_path: Path):
    _mk_project(tmp_path)
    httpd = make_server(tmp_path, port=0, runner=JobRunner(tmp_path))
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    cases = [
        ({"project": "nope", "base_url": "https://x.example/v1",
          "model": "m"}, "unknown project"),
        ({"project": "webproj", "base_url": "http://evil.example/v1",
          "model": "m"}, "plain http is only allowed for localhost"),
        ({"project": "webproj", "base_url": "https://x.example/v1",
          "model": ""}, "model id is required"),
    ]
    for payload, expect in cases:
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/review",
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"})
        try:
            urllib.request.urlopen(req, timeout=5)
            raised = None
        except urllib.error.HTTPError as exc:
            raised = json.loads(exc.read())["error"]
        assert raised is not None and expect in raised, (payload, raised)


def test_review_models_endpoint_proxies_and_validates(tmp_path: Path):
    import http.server

    class FakeModels(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            # BaseHTTPRequestHandler stub: no request log noise in tests.
            pass

        def do_GET(self):  # noqa: N802
            raw = json.dumps({"data": [{"id": "m-2"}, {"id": "m-1"}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    httpd_models = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeModels)
    mport = httpd_models.server_address[1]
    threading.Thread(target=httpd_models.serve_forever, daemon=True).start()

    gui = make_server(tmp_path, port=0, runner=JobRunner(tmp_path))
    port = gui.server_address[1]
    threading.Thread(target=gui.serve_forever, daemon=True).start()

    def post(payload):
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/review/models",
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.loads(resp.read())

    body = post({"base_url": f"http://127.0.0.1:{mport}/v1",
                 "api_key": "test-key-123"})
    assert body["ok"] is True and body["models"] == ["m-1", "m-2"]

    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/api/review/models",
        data=json.dumps({"base_url": "http://evil.example/v1",
                         "api_key": "k"}).encode(),
        headers={"Content-Type": "application/json"})
    try:
        urllib.request.urlopen(req, timeout=10)
        raised = None
    except urllib.error.HTTPError as exc:
        raised = json.loads(exc.read())["error"]
    assert raised and "plain http" in raised


def test_delete_project_removes_scan_artifacts_keeps_triage_data(tmp_path: Path):
    """DELETE /api/project removes the card's scan artifacts (index,
    snapshots, generated pages, report files) but keeps the triage data
    (baseline, review history) — card cleanup, never a data purge."""
    import threading

    from polycheck.dashserver import make_server

    project = tmp_path / "myproj"
    project.mkdir()
    (project / "scan-index.json").write_text("[]", encoding="utf-8")
    (project / "history").mkdir()
    (project / "history" / "20260101-000000.json").write_text("{}", encoding="utf-8")
    (project / "dashboard.html").write_text("<html></html>", encoding="utf-8")
    (project / "polycheck-baseline.json").write_text("{}", encoding="utf-8")
    (project / "review").mkdir()
    (project / "review" / "x.json").write_text("{}", encoding="utf-8")
    httpd = make_server(tmp_path, port=0, runner=JobRunner(tmp_path))
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/project?name=myproj", method="DELETE")
        with urllib.request.urlopen(req, timeout=5) as resp:
            body = json.loads(resp.read())
        assert body["ok"] is True
        assert not (project / "scan-index.json").exists()
        assert not (project / "history").exists()
        assert not (project / "dashboard.html").exists()
        assert (project / "polycheck-baseline.json").exists()
        assert (project / "review" / "x.json").exists()

        bad = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/project?name=../escape", method="DELETE")
        try:
            urllib.request.urlopen(bad, timeout=5)
            raise AssertionError("expected 400")
        except urllib.error.HTTPError as e:
            assert e.code == 400
    finally:
        httpd.shutdown()


def test_api_system_reports_cpu(tmp_path: Path):
    """The System card shows CPU load alongside RAM/disk — a percent on
    Linux, None where it cannot be measured (no /proc), never a crash."""
    import threading

    from polycheck.dashserver import make_server

    httpd = make_server(tmp_path, port=0, runner=JobRunner(tmp_path))
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        with urllib.request.urlopen(
                f"http://127.0.0.1:{port}/api/system", timeout=5) as resp:
            body = json.loads(resp.read())
        assert body["ok"] is True
        assert "cpu" in body, "the System card needs a cpu reading"
        cpu = body["cpu"]
        assert cpu is None or (0.0 <= cpu["percent"] <= 100.0)
    finally:
        httpd.shutdown()


# --------------------------------------------------------------------------
# graceful port handling (2026-12-22): a second `dashboard --serve` must
# report the running instance instead of a traceback.


def test_make_server_raises_gui_already_running(tmp_path: Path):
    from polycheck.dashserver import GuiAlreadyRunningError

    httpd = make_server(tmp_path, port=0)
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        make_server(tmp_path, port=port)
        raised = None
    except GuiAlreadyRunningError as exc:
        raised = exc
    assert raised is not None and raised.port == port
    httpd.shutdown()


def test_make_server_raises_port_taken_for_foreign_port(tmp_path: Path):
    import socket

    from polycheck.dashserver import PortTakenError

    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen(1)
    port = s.getsockname()[1]
    try:
        with pytest.raises(PortTakenError):
            make_server(tmp_path, port=port)
    finally:
        s.close()


def test_serve_returns_gracefully_when_gui_running(tmp_path: Path, capsys):
    from polycheck.dashserver import serve

    httpd = make_server(tmp_path, port=0)
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        serve(tmp_path, port=port)  # must return, not block
    finally:
        httpd.shutdown()
    out = capsys.readouterr().out
    assert "already running" in out
    assert str(port) in out


def test_run_runtime_all_runs_every_runtime_tool(tmp_path: Path):
    """The Runtime lane's Scan button: tool 'all' expands to the whole
    runtime toolset in one job — one click, all applicable analyzers."""
    (tmp_path / "webproj").mkdir()
    (tmp_path / "webproj" / "scan-index.json").write_text(json.dumps([
        {"ts": "1", "repo_path": str(tmp_path / "therepo"),
         "total": 0, "by_severity": {}, "tools": [], "new": [], "fixed": [],
         "prev_total": 0, "loc": None, "score": None, "grade": None,
         "profile": "default", "repo": "therepo",
         "file": "history/1.json", "ts_display": "x"}]), encoding="utf-8")
    (tmp_path / "therepo").mkdir()
    argvs: list[list[str]] = []

    def build(repo, name, profile, tool=None):
        argv = [sys.executable, "-c", "print('ok')"]
        argvs.append(argv)
        return argv

    httpd = make_server(tmp_path, port=0,
                        runner=JobRunner(tmp_path, command_builder=build))
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/api/run-runtime",
        data=json.dumps({"project": "webproj", "tool": "all"}).encode(),
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=5) as resp:
        body = json.loads(resp.read())
    assert body["ok"] is True
    job = body["job"]["id"]
    deadline = time.time() + 5
    status = None
    while time.time() < deadline:
        with urllib.request.urlopen(
                f"http://127.0.0.1:{port}/api/jobs", timeout=5) as resp:
            jobs = json.loads(resp.read())["jobs"]
        status = next(j["status"] for j in jobs if j["id"] == job)
        if status == "done":
            break
        time.sleep(0.1)
    assert status == "done"
    httpd.shutdown()


def test_default_command_runtime_all_expands_tools(tmp_path: Path):
    """tool='all' → one --tool flag per runtime tool, so the scan stays
    a runtime-lane run (all results runtime → runtime history)."""
    from polycheck.dashserver import JobRunner
    from polycheck.history import RUNTIME_TOOLS

    argv = JobRunner(tmp_path)._default_command(
        tmp_path / "r", "proj", "deep", tool="all")
    pairs = [argv[i + 1] for i, a in enumerate(argv) if a == "--tool"]
    assert pairs == list(RUNTIME_TOOLS)


def test_default_command_carries_the_project_runtime_url(tmp_path: Path):
    """A per-project app URL (persisted in the project's report dir)
    travels to the child scan as --runtime-url — never by writing into
    the (possibly read-only) repo."""
    from pathlib import Path as _Path

    from polycheck.dashserver import JobRunner

    (tmp_path / "proj").mkdir()
    (tmp_path / "proj" / "runtime.json").write_text(
        json.dumps({"url": "http://127.0.0.1:8173"}), encoding="utf-8")
    argv = JobRunner(tmp_path)._default_command(
        _Path("/repo"), "proj", "deep", tool="lighthouse")
    assert argv[argv.index("--runtime-url") + 1] == "http://127.0.0.1:8173"


def test_default_command_omits_runtime_url_when_unset(tmp_path: Path):
    from pathlib import Path as _Path

    from polycheck.dashserver import JobRunner

    (tmp_path / "proj").mkdir()
    argv = JobRunner(tmp_path)._default_command(
        _Path("/repo"), "proj", "deep", tool="lighthouse")
    assert "--runtime-url" not in argv


def _runtime_url_get(port: int) -> dict:
    with urllib.request.urlopen(
            f"http://127.0.0.1:{port}/api/runtime-url"
            f"?project=webproj", timeout=5) as resp:
        return json.loads(resp.read())


def _runtime_url_post(port: int, payload: dict) -> tuple[dict, int]:
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/api/runtime-url",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return json.loads(resp.read()), resp.status
    except urllib.error.HTTPError as exc:
        return json.loads(exc.read()), exc.code


def test_runtime_url_roundtrip(tmp_path: Path):
    """GET/POST /api/runtime-url: the Runtime lane's per-project app
    URL, persisted in the project's report dir, validated (http/https
    only — a LAN dev server is the normal case, unlike the review
    endpoint's loopback-only plain-http rule)."""
    (tmp_path / "webproj").mkdir()
    httpd = make_server(tmp_path, port=0, runner=JobRunner(tmp_path))
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        body, code = _runtime_url_post(port, {"project": "webproj",
                                              "url": "http://127.0.0.1:8173"})
        assert code == 200 and body["ok"] is True
        assert _runtime_url_get(port) == {"ok": True, "url": "http://127.0.0.1:8173"}
        assert json.loads(
            (tmp_path / "webproj" / "runtime.json").read_text())
        body, code = _runtime_url_post(port, {"project": "webproj",
                                              "url": ""})
        assert code == 200 and body["ok"] is True   # empty clears it
        assert _runtime_url_get(port) == {"ok": True, "url": ""}
    finally:
        httpd.shutdown()


def test_runtime_url_rejects_non_http(tmp_path: Path):
    """Scheme hygiene: ftp (or anything non-http/https) is a 400 — a
    LAN dev server is the normal target, arbitrary schemes are not."""
    (tmp_path / "webproj").mkdir()
    httpd = make_server(tmp_path, port=0, runner=JobRunner(tmp_path))
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        body, code = _runtime_url_post(port, {"project": "webproj",
                                              "url": "ftp://nope"})
        assert code == 400 and body["ok"] is False
    finally:
        httpd.shutdown()


def test_runtime_page_carries_the_url_field(tmp_path: Path):
    from polycheck.dashboard import generate_runtime_page

    (tmp_path / "scan-index.json").write_text(json.dumps([
        {"ts": "1", "repo_path": "/tmp/somewhere", "tools": []}]),
        encoding="utf-8")
    html = generate_runtime_page(tmp_path, project="py").read_text(
        encoding="utf-8")
    assert 'id="rturl"' in html
    assert "/api/runtime-url" in html


def test_runtime_page_url_field_hidden_without_history(tmp_path: Path):
    """A static page (no scan history → no GUI jobs) has nothing to
    save into: the URL field stays off it."""
    from polycheck.dashboard import generate_runtime_page

    html = generate_runtime_page(tmp_path, project="py").read_text(
        encoding="utf-8")
    assert 'id="rturl"' not in html


def test_api_system_reports_sonarless_status(tmp_path: Path, monkeypatch):
    """The System card's SonarQube row reads /api/system's sonarless
    field — display-only, the container lifecycle stays with the
    sonarless binary."""
    from polycheck import dashserver

    monkeypatch.setattr(dashserver, "_sonarless_status",
                        lambda: {"docker": True, "installed": False})
    httpd = make_server(tmp_path, port=0)
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        with urllib.request.urlopen(
                f"http://127.0.0.1:{port}/api/system", timeout=5) as resp:
            body = json.loads(resp.read())
    finally:
        httpd.shutdown()
    assert body["ok"] is True
    assert body["sonarless"] == {"docker": True, "installed": False}


def test_api_system_reports_server_version(tmp_path: Path):
    """The System card shows the SERVING code's version — version drift
    between the server and the recorded scan snapshots becomes visible
    (the stale-pipx failure mode)."""
    import polycheck

    httpd = make_server(tmp_path, port=0)
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        with urllib.request.urlopen(
                f"http://127.0.0.1:{port}/api/system", timeout=5) as resp:
            body = json.loads(resp.read())
    finally:
        httpd.shutdown()
    assert body["server_version"] == polycheck.__version__


def test_job_log_persisted_into_report_dir(tmp_path: Path):
    """When a job ends, its full run log is copied into the project's
    report dir as run-latest.log — so the static dashboard can link it
    and debugging does not depend on the server staying alive."""
    (tmp_path / "webproj").mkdir()
    httpd = make_server(tmp_path, port=0, runner=JobRunner(
        tmp_path, command_builder=lambda repo, name, profile, tool=None: [
            sys.executable, "-c", "print('planned: ruff'); print('hello-log')"]))
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/api/new-scan",
        data=json.dumps({"repo_path": str(tmp_path / "webproj"),
                         "name": "webproj"}).encode(),
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=5) as resp:
        job_id = json.loads(resp.read())["job"]["id"]
    assert _wait_http_job_done(port, job_id) == "done"
    log = tmp_path / "webproj" / "run-latest.log"
    assert log.exists()
    assert "hello-log" in log.read_text(encoding="utf-8")
    httpd.shutdown()


def test_validate_scan_request_accepts_default_profile(tmp_path: Path):
    from polycheck.dashserver import validate_scan_request

    (tmp_path / "repo").mkdir()
    repo, name, profile = validate_scan_request(
        tmp_path, {"repo_path": str(tmp_path / "repo"),
                   "name": "repo", "profile": "default"})
    assert profile == "default"


def test_start_review_sets_empty_api_key_for_keyless(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Local keyless endpoints (llama.cpp) need the var set to an EMPTY
    string — the credential guard refuses an UNSET var. Field case: a
    GUI bundle review in local mode died instantly on the guard."""

    captured: dict = {}

    def fake_popen(argv, **kwargs):
        captured["argv"] = argv
        captured["env"] = kwargs.get("env")
        return type("P", (), {"pid": 0, "wait": lambda s: 0})()

    # monkeypatch instead of a bare assignment: mypy flags re-binding a
    # class attribute with a function, and cleanup stays automatic
    monkeypatch.setattr(subprocess, "Popen", fake_popen)
    JobRunner(tmp_path).start_review(
        tmp_path / "repo", "proj", "http://127.0.0.1:8138/v1",
        "qwen4-local", api_key=None)

    env = captured["env"]
    assert env["POLYCHECK_REVIEW_API_KEY"] == ""
    assert any("review" in a for a in captured["argv"])
