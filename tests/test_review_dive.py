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
