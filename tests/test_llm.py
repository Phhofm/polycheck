"""LLM client tests — against a real local HTTP server speaking the
OpenAI shape (no mocks of the transport: the retry/backoff and header
handling run against actual sockets)."""

from __future__ import annotations

import http.server
import json
import threading

import pytest

from polycheck.llm import api_url, chat, list_models


class _FakeOpenAI(http.server.BaseHTTPRequestHandler):
    """Canned /v1/models and /v1/chat/completions with a failure counter:
    the first N chat calls answer 500, then succeed — exercises the
    retry path over real HTTP."""

    server_version = "FakeOpenAI/1"
    fail_first: int = 0
    hits: int = 0
    chat_status: int = 0       # when nonzero, chat POSTs answer with this status
    chat_content: str | None = None  # when set, overrides the canned content

    def log_message(self, *args):  # silence the request log
        pass

    def _send(self, code: int, body: dict) -> None:
        raw = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):  # noqa: N802
        if self.path.endswith("/models"):
            self._send(200, {"data": [{"id": "model-b"}, {"id": "model-a"}]})
        else:
            self._send(404, {"error": "nope"})

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length", 0))
        json.loads(self.rfile.read(length) or b"{}")
        assert self.headers.get("Authorization") == "Bearer test-key-123"
        if self.path.endswith("/chat/completions"):
            type(self).hits += 1
            if _FakeOpenAI.chat_status:
                self._send(_FakeOpenAI.chat_status, {"error": "boom"})
                return
            if type(self).hits <= type(self).fail_first:
                self._send(500, {"error": "boom"})
                return
            content = "REVIEW-OK"
            if _FakeOpenAI.chat_content is not None:
                content = _FakeOpenAI.chat_content
            self._send(200, {"choices": [
                {"message": {"role": "assistant", "content": content}}]})
        else:
            self._send(404, {})


@pytest.fixture()
def endpoint():
    _FakeOpenAI.fail_first = 0
    _FakeOpenAI.hits = 0
    _FakeOpenAI.chat_status = 0
    _FakeOpenAI.chat_content = None
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _FakeOpenAI)
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{port}/v1"
    httpd.shutdown()


def test_api_url_normalizes_v1():
    assert api_url("https://x.example/api/v1", "/models").endswith("/api/v1/models")
    assert api_url("https://x.example/api/v1/", "/models").endswith("/api/v1/models")
    assert api_url("https://x.example/api", "/chat/completions").endswith("/api/v1/chat/completions")


def test_list_models_sorted_ids(endpoint):
    assert list_models(endpoint, "test-key-123") == ["model-a", "model-b"]


def test_chat_returns_content(endpoint):
    out = chat(endpoint, "model-a", "test-key-123", "sys", "user text")
    assert out == "REVIEW-OK"


def test_chat_retries_retriable_then_succeeds(endpoint):
    _FakeOpenAI.fail_first = 1
    out = chat(endpoint, "model-a", "test-key-123", "sys", "user text")
    assert out == "REVIEW-OK"
    assert _FakeOpenAI.hits == 2


def test_chat_4xx_is_not_retried(endpoint):
    # a 401 is terminal: the same broken request retried would just
    # burn tokens — surface it immediately
    _FakeOpenAI.chat_status = 401
    with pytest.raises(RuntimeError, match="HTTP 401"):
        chat(endpoint, "model-a", "test-key-123", "sys", "user text")
    assert _FakeOpenAI.hits == 1  # exactly one attempt


def test_empty_content_is_a_loud_failure(endpoint):
    _FakeOpenAI.chat_content = "   "
    with pytest.raises(RuntimeError, match="empty"):
        chat(endpoint, "model-a", "test-key-123", "sys", "user text")
