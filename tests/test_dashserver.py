"""Tests for the GUI server core: request validation, job lifecycle,
serialization. The HTTP layer is thin glue over these."""
from __future__ import annotations

import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from polycheck.dashserver import JobRunner, validate_scan_request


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


def test_validate_request_rejects_missing_dir(tmp_path: Path):
    with pytest.raises(ValueError, match="not a directory"):
        validate_scan_request(tmp_path, {"repo_path": str(tmp_path / "nope")})


def test_validate_request_rejects_file_path(tmp_path: Path):
    f = tmp_path / "file.txt"
    f.write_text("x", encoding="utf-8")
    with pytest.raises(ValueError, match="not a directory"):
        validate_scan_request(tmp_path, {"repo_path": str(f)})


def test_validate_request_rejects_bad_profile(tmp_path: Path):
    repo = tmp_path / "r"
    repo.mkdir()
    with pytest.raises(ValueError, match="unknown profile"):
        validate_scan_request(tmp_path, {"repo_path": str(repo), "profile": "ultra"})


def test_validate_request_rejects_bad_name(tmp_path: Path):
    repo = tmp_path / "r"
    repo.mkdir()
    with pytest.raises(ValueError, match="invalid project name"):
        validate_scan_request(tmp_path, {"repo_path": str(repo), "name": "../escape"})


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
    def build(repo: Path, name: str, profile: str) -> list[str]:
        return [sys.executable, "-c", script]
    return build


def test_job_lifecycle_running_to_done(tmp_path: Path):
    runner = JobRunner(tmp_path, command_builder=_fake_builder(
        "import time; time.sleep(0.3); print('DONE-LINE')"))
    (tmp_path / "r").mkdir()
    job = runner.start(tmp_path / "r", "proj", "default")
    assert job.status == "running"
    deadline = time.time() + 5
    while time.time() < deadline and job.status == "running":
        runner.poll()
        time.sleep(0.05)
    assert job.status == "done"
    assert job.exit_code == 0
    assert "DONE-LINE" in runner.log_tail(job)


def test_failed_scan_marks_failed(tmp_path: Path):
    runner = JobRunner(tmp_path, command_builder=_fake_builder(
        "import sys; print('boom-line'); sys.exit(1)"))
    (tmp_path / "r").mkdir()
    job = runner.start(tmp_path / "r", "proj", "deep")
    deadline = time.time() + 5
    while time.time() < deadline and job.status == "running":
        runner.poll()
        time.sleep(0.05)
    assert job.status == "failed"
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
        # (poll with a deadline — the child needs a moment to print)
        prog: dict = {"planned": []}
        deadline = time.time() + 5
        while time.time() < deadline and not prog["planned"]:
            with urllib.request.urlopen(
                f"http://127.0.0.1:{port}/api/jobs/{body['job']['id']}/progress",
                timeout=5,
            ) as resp:
                prog = json.loads(resp.read())
            if prog["planned"]:
                break
            time.sleep(0.1)
        assert prog["planned"] == ["alpha", "beta"]
        assert any(d["tool"] == "alpha" for d in prog["done"])
        assert "beta" in prog["pending"]

        deadline = time.time() + 5
        status = "running"
        while time.time() < deadline and status == "running":
            with urllib.request.urlopen(
                f"http://127.0.0.1:{port}/api/jobs", timeout=5
            ) as resp:
                jobs = json.loads(resp.read())["jobs"]
            status = jobs[0]["status"]
            time.sleep(0.05)
        assert status == "done"

        # a bad request gets a 400 with the reason
        bad = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/new-scan",
            data=json.dumps({"repo_path": "/does/not/exist"}).encode(),
            headers={"Content-Type": "application/json"},
        )
        try:
            urllib.request.urlopen(bad, timeout=5)
            raised = False
        except urllib.error.HTTPError as exc:
            raised = True
            assert exc.code == 400
            assert "not a directory" in json.loads(exc.read())["error"]
        assert raised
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
    assert tools["clippy"]["duration_sec"] == 10.4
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
