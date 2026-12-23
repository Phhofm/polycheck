"""Review lane tests: bundle builder, secret guard, suggestion parsing,
review history, and the CLI against a fake OpenAI-shaped endpoint."""

from __future__ import annotations

import http.server
import json
import threading
from pathlib import Path

import pytest
from typer.testing import CliRunner

from polycheck.cli import app
from polycheck.review import (
    build_bundle,
    build_messages,
    load_review,
    load_reviews,
    parse_suggestions,
    save_review,
    secret_scan,
)

runner = CliRunner()


def _repo(tmp_path: Path) -> Path:
    (tmp_path / "app.py").write_text("x = 1\n" * 40, encoding="utf-8")
    (tmp_path / "big.py").write_text("y = 2\n" * 400, encoding="utf-8")
    (tmp_path / "README.md").write_text("# Demo\n\nIt works.\n", encoding="utf-8")
    (tmp_path / ".git").mkdir()
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "junk.js").write_text("var x", encoding="utf-8")
    (tmp_path / ".env").write_text("SECRET=nope\n", encoding="utf-8")
    return tmp_path


def test_bundle_covers_tree_docs_files_and_prunes(tmp_path: Path):
    bundle = build_bundle(_repo(tmp_path), None, None)
    assert any("app.py" in e for e in bundle["tree"])
    assert all("node_modules" not in e for e in bundle["tree"])
    assert ".env" not in " ".join(bundle["tree"]), "hidden files stay out"
    assert bundle["docs"]["README.md"].startswith("# Demo")
    paths = [f["path"] for f in bundle["files"]]
    assert paths[0] == "big.py", "biggest first — truncation hits the tail"


def test_bundle_budget_is_respected(tmp_path: Path):
    bundle = build_bundle(_repo(tmp_path), {"max_chars": 5000, "max_files": 1},
                          None)
    assert bundle["stats"]["chars"] <= 5000 + 2000  # tree/docs overhead
    assert len(bundle["files"]) == 1


def test_bundle_carries_the_scan_context(tmp_path: Path):
    snapshot = {"total": 12, "by_severity": {"LOW": 12},
                "score": {"score": 99, "grade": "A"},
                "tools": [{"name": "ruff", "status": "ok", "findings": 0}]}
    ctx = build_bundle(_repo(tmp_path), None, snapshot)["polycheck"]
    assert ctx["score"] == 99 and ctx["grade"] == "A"
    assert ctx["tools"][0]["name"] == "ruff"


@pytest.mark.parametrize("sample,pattern", [
    ("key = 'AKIAIOSFODNN7EXAMPLE'", "aws-access-key"),
    ("token: ghp_" + "a" * 36, "github-token"),
    ("-----BEGIN RSA PRIVATE KEY-----", "private-key-block"),
])
def test_secret_guard_refuses_the_review(tmp_path: Path, sample: str, pattern: str):
    (tmp_path / "app.py").write_text(sample, encoding="utf-8")
    with pytest.raises(RuntimeError, match=pattern):
        build_bundle(tmp_path, None, None)


def test_secret_scan_is_pattern_precise():
    assert secret_scan("just regular code with sk- mention") is None
    assert secret_scan("x = 1") is None


def test_parse_suggestions_handles_fences_and_prose():
    arr = [{"category": "docs", "title": "Update README",
            "detail": "claims 34 tools", "priority": "high"}]
    for raw in (json.dumps(arr),
                f"```json\n{json.dumps(arr)}\n```",
                f"Here are my findings:\n{json.dumps(arr)}\nDone."):
        suggestions, ok = parse_suggestions(raw)
        assert ok and suggestions == arr


def test_parse_failure_keeps_parse_ok_false():
    suggestions, ok = parse_suggestions("The repo looks great, no JSON for you.")
    assert suggestions == [] and ok is False


def test_messages_embed_notes_and_bundle():
    system, user = build_messages({"tree": ["a.py"]}, "Focus on the CLI UX.")
    assert "Additional focus" in system and "CLI UX" in system
    assert '"tree"' in user


def test_review_history_roundtrip(tmp_path: Path):
    first = save_review(tmp_path, {"model": "m", "suggestions": [1, 2],
                                   "parse_ok": True, "status": "ok"})
    second = save_review(tmp_path, {"model": "m", "suggestions": [],
                                    "parse_ok": False, "status": "ok"})
    index = load_reviews(tmp_path)
    assert len(index) == 2 and index[0]["suggestions"] == 2
    assert index[1]["ts"] != index[0]["ts"], "second-level ts collision is suffixed"
    doc = load_review(tmp_path, first.name.removesuffix(".json"))
    assert doc is not None
    assert doc["ts"] == first.name.removesuffix(".json")
    assert second.exists()


def test_cli_review_needs_base_url_and_model(tmp_path: Path):
    result = runner.invoke(app, ["review", str(tmp_path)])
    assert result.exit_code == 2
    assert "base URL and a model" in result.output


def test_cli_dry_run_never_calls_the_endpoint(tmp_path: Path, monkeypatch):
    called = []
    def fake_chat(*a, **k):
        called.append(a)
        return "x"
    monkeypatch.setattr("polycheck.llm.chat", fake_chat)
    result = runner.invoke(app, ["review", str(tmp_path), "--dry-run",
                                 "--base-url", "http://127.0.0.1:9/v1",
                                 "--model", "m"])
    assert result.exit_code == 0
    assert "secret scan clean" in result.output
    assert called == []


def test_cli_review_requires_env_key_not_argv(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("POLYCHECK_REVIEW_API_KEY", raising=False)
    result = runner.invoke(app, ["review", str(tmp_path),
                                 "--base-url", "http://127.0.0.1:9/v1",
                                 "--model", "m"])
    assert result.exit_code == 2
    assert "POLYCHECK_REVIEW_API_KEY" in result.output


def test_cli_review_end_to_end(tmp_path: Path, monkeypatch):
    suggestions = [{"category": "docs", "title": "Update README",
                    "detail": "stale", "priority": "high"}]
    monkeypatch.setenv("POLYCHECK_REVIEW_API_KEY", "test-key-123")
    monkeypatch.setattr("polycheck.llm.chat",
                        lambda *a, **k: json.dumps(suggestions))
    result = runner.invoke(app, ["review", str(tmp_path),
                                 "--base-url", "http://127.0.0.1:9/v1",
                                 "--model", "test-model"])
    assert result.exit_code == 0, result.output
    assert "1 suggestions (parsed)" in result.output
    index = load_reviews(tmp_path / "polycheck-reports")
    assert index[-1]["model"] == "test-model"
    doc = load_review(tmp_path / "polycheck-reports", index[-1]["ts"])
    assert doc is not None
    assert [s["title"] for s in doc["suggestions"]] == ["Update README"]
    # the validation endpoint was unreachable — the review degrades
    # honestly (verified None), never losing findings
    assert doc["validation"]["validated"] is False


def test_cli_review_reports_endpoint_failure(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("POLYCHECK_REVIEW_API_KEY", "test-key-123")

    def boom(*a, **k):
        raise RuntimeError("LLM endpoint returned HTTP 401")

    monkeypatch.setattr("polycheck.llm.chat", boom)
    result = runner.invoke(app, ["review", str(tmp_path),
                                 "--base-url", "http://127.0.0.1:9/v1",
                                 "--model", "m"])
    assert result.exit_code == 2
    assert "HTTP 401" in result.output
    assert load_reviews(tmp_path / "polycheck-reports") == []


def test_cli_review_keyless_local_endpoint(tmp_path: Path, monkeypatch):
    """POLYCHECK_REVIEW_API_KEY set to an EMPTY string is an intentional
    keyless run (Ollama/llama.cpp need no key) — the client sends no
    Authorization header at all."""
    monkeypatch.setenv("POLYCHECK_REVIEW_API_KEY", "")
    seen = {}

    def fake_chat(base_url, model, api_key, system, user, **k):
        seen["api_key"] = api_key
        return json.dumps([{"category": "docs", "title": "t",
                            "detail": "d", "priority": "low"}])

    monkeypatch.setattr("polycheck.llm.chat", fake_chat)
    result = runner.invoke(app, ["review", str(tmp_path),
                                 "--base-url", "http://127.0.0.1:9/v1",
                                 "--model", "local"])
    assert result.exit_code == 0, result.output
    assert seen["api_key"] == ""


def test_parse_suggestions_survives_think_blocks():
    """qwen3-style reasoning spans carry brackets of their own — they
    must be stripped before the JSON extraction (live 2026-12-18)."""
    arr = [{"category": "docs", "title": "t", "detail": "d", "priority": "high"}]
    raw = "<think>the repo has [many] files; plan: scan</think>" + json.dumps(arr)
    suggestions, ok = parse_suggestions(raw)
    assert ok and suggestions == arr


def test_bundle_file_meta_carries_size_lines_and_age(tmp_path: Path):

    bundle = build_bundle(_repo(tmp_path), None, None)
    meta = {m["path"]: m for m in bundle["file_meta"]}
    assert "big.py" in meta and meta["big.py"]["lines"] == 400
    assert "size" in meta["big.py"] and "mtime_days_ago" in meta["big.py"]
    assert all(m["mtime_days_ago"] >= 0 for m in bundle["file_meta"])


def test_bundle_docs_stale_flags_old_docs(tmp_path: Path):
    import os
    import time

    repo = _repo(tmp_path)
    # touch a source file to NOW, age the README artificially
    os.utime(repo / "big.py", (time.time(), time.time()))
    old = time.time() - 90 * 86400
    os.utime(repo / "README.md", (old, old))
    bundle = build_bundle(repo, None, None)
    stale = {d["doc"]: d for d in bundle["docs_stale"]}
    assert stale["README.md"]["days_older_than_newest_source"] > 89


def test_bundle_signatures_map(tmp_path: Path):
    repo = tmp_path
    (repo / "sig.py").write_text(
        "def process(items):\n    return items\n\n\nclass Handler:\n"
        "    def handle(self):\n        pass\n", encoding="utf-8")
    bundle = build_bundle(repo, None, None)
    sigs = bundle["signatures"]
    assert any("def process" in line for line in sigs.get("sig.py", [])), sigs


def test_bundle_signatures_empty_without_npx(tmp_path: Path, monkeypatch):
    from polycheck.tools import base

    monkeypatch.setattr(base, "npm_bin_available", lambda name="": False)
    bundle = build_bundle(_repo(tmp_path), None, None)
    assert bundle["signatures"] == {}


def test_check_citations_filters_hallucinated_paths(tmp_path: Path):
    from polycheck.review import check_citations

    known = {"src/polycheck/history.py", "README.md"}
    suggestions = [
        {"title": "Split history", "detail": "src/polycheck/history.py is huge",
         "evidence": "src/polycheck/history.py"},
        {"title": "Fix parser", "detail": "src/polycheck/nonexistent.py has a bug",
         "evidence": ""},
        {"title": "Add reporter", "detail": "a GitHub annotation reporter",
         "evidence": ""},
    ]
    out = check_citations(suggestions, known)
    assert out[0]["citation_ok"] is True
    assert out[1]["citation_ok"] is False   # cited file does not exist
    assert out[2]["citation_ok"] is None    # no file claim (product idea)


def test_validate_with_llm_drops_rejected(tmp_path: Path):
    import http.server
    import threading

    verdicts = json.dumps([
        {"index": 0, "verdict": "confirmed", "reason": "file is huge"},
        {"index": 1, "verdict": "rejected", "reason": "file does not exist"},
        {"index": 2, "verdict": "uncertain", "reason": "can't tell"},
    ])

    class FakeJudge(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            # BaseHTTPRequestHandler stub: no request log noise in tests.
            pass

        def do_POST(self):  # noqa: N802
            body = json.dumps({"choices": [
                {"message": {"role": "assistant", "content": verdicts}}]})
            raw = body.encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeJudge)
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()

    from polycheck.review import validate_with_llm

    suggestions = [
        {"title": "a", "detail": "d", "evidence": "app.py"},
        {"title": "b", "detail": "d", "evidence": "ghost.py"},
        {"title": "c", "detail": "d", "evidence": ""},
    ]
    kept, stats = validate_with_llm(
        f"http://127.0.0.1:{port}/v1", "m", "k", suggestions, tmp_path)
    assert stats["validated"] is True and stats["rejected"] == 1
    assert [s["title"] for s in kept] == ["a", "c"]
    assert kept[0]["verified"] is True and kept[1]["verified"] is None


def test_validate_with_llm_degrades_honestly(tmp_path: Path, monkeypatch):
    import polycheck.llm as llm_mod
    from polycheck import review as review_mod

    monkeypatch.setattr(llm_mod, "chat_messages",
                        lambda *a, **k: (_ for _ in ()).throw(
                            RuntimeError("HTTP 503")))
    suggestions = [{"title": "a", "detail": "d", "evidence": "app.py"}]
    kept, stats = review_mod.validate_with_llm(
        "http://127.0.0.1:9/v1", "m", "k", suggestions, tmp_path)
    assert stats["validated"] is False
    assert kept == suggestions and kept[0]["verified"] is None


def test_review_score_deterministic():
    from polycheck.review import review_score

    suggestions = [
        {"category": "architecture", "citation_ok": True, "verified": True},
        {"category": "ux", "citation_ok": True, "verified": True},
        {"category": "docs", "citation_ok": False, "verified": None},
    ]
    score = review_score(suggestions)
    assert score["n"] == 3
    # evidence 2/3 = 0.67, verified 2/2 = 1.0, coverage 3/9 = 0.33
    assert score["evidence_ratio"] == pytest.approx(0.67)
    assert score["verified_ratio"] == pytest.approx(1.0)
    expected = round(100 * (0.5 * 1.0 + 0.3 * 0.67 + 0.2 * 0.33))
    assert score["score"] == expected


def test_finalize_review_wires_all_layers(tmp_path: Path, monkeypatch):
    """The full post-process: citation check → LLM validation → score,
    all wired by finalize_review."""
    from polycheck.review import finalize_review

    repo = tmp_path
    (repo / "app.py").write_text("x = 1\n", encoding="utf-8")
    bundle = {"file_meta": [{"path": "app.py"}], "tree": ["app.py"]}
    verdicts = json.dumps([
        {"index": 0, "verdict": "confirmed", "reason": "real"},
        {"index": 1, "verdict": "rejected", "reason": "ghost file"},
    ])

    class FakeJudge(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            # BaseHTTPRequestHandler stub: no request log noise in tests.
            pass

        def do_POST(self):  # noqa: N802
            body = json.dumps({"choices": [
                {"message": {"role": "assistant", "content": verdicts}}]})
            raw = body.encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeJudge)
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()

    doc = {"suggestions": [
        {"category": "architecture", "title": "a", "detail": "d",
         "evidence": "app.py", "priority": "high"},
        {"category": "ux", "title": "b", "detail": "d",
         "evidence": "ghost.py", "priority": "low"}]}
    out = finalize_review(doc, repo, bundle,
                          f"http://127.0.0.1:{port}/v1", "m", "k")
    assert [s["title"] for s in out["suggestions"]] == ["a"]
    assert out["review_score"]["score"] > 0
    assert out["validation"]["confirmed"] == 1


def test_chat_forwards_extra_body_to_the_payload(monkeypatch):
    """chat_template_kwargs passthrough — thinking models on local
    llama.cpp answer with empty content unless thinking is disabled
    (Mellum2.1, live 2026-12-21)."""
    import polycheck.llm as llm_mod

    captured = {}

    def fake_chat_messages(base_url, model, api_key, messages,
                           timeout=300.0, temperature=0.2, extra_body=None):
        captured["payload_extra"] = extra_body
        return {"content": "{}"}

    monkeypatch.setattr(llm_mod, "chat_messages", fake_chat_messages)
    llm_mod.chat("http://127.0.0.1:8139/v1", "m", "", "s", "u",
                 extra_body={"chat_template_kwargs": {"enable_thinking": False}})
    assert captured["payload_extra"] == {"chat_template_kwargs":
                                         {"enable_thinking": False}}


def test_load_reviews_discovers_orphaned_review_files(tmp_path: Path):
    """review/ is the source of truth: a review JSON the index does not
    list (hand-copied artifacts, a crashed save) must surface, never
    silently vanish (D1). The next save registers it for good."""
    from polycheck.review import load_reviews, save_review

    save_review(tmp_path, {"model": "m", "suggestions": [], "status": "ok",
                           "parse_ok": True})
    # an orphan: the index knows only the first review
    orphan = tmp_path / "review" / "20261223-120000.json"
    orphan.write_text(json.dumps({
        "ts": "20261223-120000", "ts_display": "Dec 23, 2026 · 12:00",
        "model": "orphan-model", "suggestions": [{"title": "t"}],
        "status": "ok", "parse_ok": True}), encoding="utf-8")
    reviews = load_reviews(tmp_path)
    assert [r.get("model") for r in reviews] == ["orphan-model", "m"], (
        "the orphaned review must surface, oldest first (its ts is older)")
    # and the next save registers the orphan in the index for good
    save_review(tmp_path, {"model": "m2", "suggestions": [], "status": "ok",
                           "parse_ok": True})
    assert any(r.get("model") == "orphan-model"
               for r in load_reviews(tmp_path))
