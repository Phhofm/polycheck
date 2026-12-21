"""Map-then-dive review tests — the agent loop against a fake
tool-calling endpoint, plus the read_file sandbox and budget guards."""

from __future__ import annotations

import http.server
import json
import threading
from pathlib import Path

import pytest

from polycheck.review_dive import DiveReview, execute_read, load_progress


def _tool_call(name: str, path: str, call_id: str) -> dict:
    return {"id": call_id, "type": "function",
            "function": {"name": name,
                         "arguments": json.dumps({"path": path})}}


class _FakeAgent(http.server.BaseHTTPRequestHandler):
    """Scripted loop: two read_file calls, then the final JSON."""

    script: list = []
    hits = 0

    def log_message(self, *a):
        # BaseHTTPRequestHandler stub: no request log noise in tests.
        pass

    def do_GET(self):  # noqa: N802 — /models is the "server up" probe
        self._reply({"data": [{"id": "fake-model"}]})

    def _reply(self, body: dict):
        raw = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length", 0))
        self.rfile.read(length)
        step = _FakeAgent.script[min(_FakeAgent.hits, len(_FakeAgent.script) - 1)]
        _FakeAgent.hits += 1
        if step == "tool1":
            self._reply({"choices": [{"message": {
                "content": "",
                "tool_calls": [_tool_call("read_file", "src/core.py", "c1")]}}],
                "usage": {}})
        elif step == "tool2":
            self._reply({"choices": [{"message": {
                "content": "",
                "tool_calls": [_tool_call("read_file", "../etc/passwd", "c2")]}}],
                "usage": {}})
        else:
            self._reply({"choices": [{"message": {
                "content": json.dumps([
                    {"category": "architecture", "title": "Split core",
                     "detail": "core.py does too much", "priority": "high"}]),
                "tool_calls": []}}], "usage": {}})


@pytest.fixture()
def endpoint():
    _FakeAgent.script = ["tool1", "tool2", "final"]
    _FakeAgent.hits = 0
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _FakeAgent)
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{port}/v1"
    httpd.shutdown()


def _repo(tmp_path: Path) -> Path:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "core.py").write_text("x = 1\n" * 50, encoding="utf-8")
    (tmp_path / "README.md").write_text("# demo\n", encoding="utf-8")
    return tmp_path


def test_dive_loop_reads_then_answers(endpoint, tmp_path: Path):
    review = DiveReview(_repo(tmp_path), tmp_path,
                        endpoint, "test-model", temperature=0.2)
    doc = review.run({"tree": ["src/core.py"], "docs": {}, "entry_points": {}})
    assert doc["parse_ok"] is True
    assert doc["files_read"] == ["src/core.py"], \
        "the traversal attempt must not count as a read"
    assert doc["mode"] == "dive" and doc["turns"] >= 2
    progress = load_progress(tmp_path)
    assert progress is not None and progress["phase"] == "writing"


def test_read_file_sandbox(tmp_path: Path):
    repo = _repo(tmp_path)
    content, ok = execute_read(repo, "src/core.py", 10_000)
    assert ok and "x = 1" in content
    for bad in ("../etc/passwd", "/etc/passwd", ".git/config",
                "node_modules/x.js", ""):
        content, ok = execute_read(repo, bad, 10_000)
        assert not ok and content.startswith("REFUSED") or \
            content.startswith("NOT FOUND"), bad


def test_read_file_budget_and_cap(tmp_path: Path):
    repo = _repo(tmp_path)
    big = repo / "src" / "big.py"
    big.write_text("y = 2\n" * 4000, encoding="utf-8")  # 24k chars
    content, ok = execute_read(repo, "src/big.py", 10_000)
    assert ok and len(content) <= 10_000 and "truncated" in content
    content, ok = execute_read(repo, "src/big.py", 0)
    assert not ok and "BUDGET EXHAUSTED" in content


def test_dive_progress_file_written(endpoint, tmp_path: Path):
    DiveReview(_repo(tmp_path), tmp_path, endpoint, "m").run({})
    assert load_progress(tmp_path) is not None


def test_dive_final_forced_when_budget_exhausted(endpoint, tmp_path: Path):
    """max_turns=1: the loop must force the final JSON answer instead of
    silently returning nothing."""
    _FakeAgent.script = ["tool1", "final"]
    _FakeAgent.hits = 0
    review = DiveReview(_repo(tmp_path), tmp_path, endpoint, "m", max_turns=1)
    doc = review.run({})
    assert doc["parse_ok"] is True and doc["suggestions"]


def test_ensure_local_server_respects_base_url_override(endpoint):
    """--base-url wins over review.local.base_url: a live server at the
    CLI-provided endpoint is left alone (bug found 2026-12-21 — the CLI
    checked the config's stale endpoint and spawned a second server)."""
    from polycheck.review_dive import ensure_local_server

    base_url, stop_fn, pid = ensure_local_server(
        {"base_url": "http://127.0.0.1:9", "port": 9},
        base_url_override=endpoint)
    assert base_url == endpoint
    assert stop_fn is None and pid is None


def test_cuda_lib_path_detects_the_cuda13_runtime(tmp_path, monkeypatch):
    """The llama.cpp CUDA backend needs libcudart.so.13 on the loader
    path — without it the review lane silently ran CPU-only for days
    (found live 2026-12-21). The auto-start must detect and inject a
    working lib dir; config can pin one via review.local.ld_library_path."""
    import polycheck.review_dive as rd

    fake = tmp_path / "cuda_v13"
    fake.mkdir()
    (fake / "libcudart.so.13").write_text("", encoding="utf-8")
    monkeypatch.setattr(rd, "_CUDA_LIB_DIRS", (str(fake),))
    assert rd._cuda_lib_path({}) == str(fake)
    assert rd._cuda_lib_path({"ld_library_path": "/nonexistent"}) == str(fake)
    monkeypatch.setattr(rd, "_CUDA_LIB_DIRS", ())
    assert rd._cuda_lib_path({}) is None
