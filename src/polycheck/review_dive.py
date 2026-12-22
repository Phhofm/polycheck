"""The map-then-dive review: the model explores the repo itself.

Stage 1's single-shot bundle only shows the largest files. The dive
inverts that: the model gets the repo MAP (tree, docs, entry points,
scan summary) plus a ``read_file`` tool, decides for itself which files
to inspect, and emits prioritized improvement suggestions as its final
answer. Progress is written to a JSON file after every step so the
dashboard can show the live state (current file, files read, coverage).

Guards make the loop safe and bounded: reads are sandboxed to the repo
(hidden/vendor dirs refused), per-file and total character budgets cap
context growth, and hard limits on turns and wall time end the dive —
the model is then asked to emit its best answer from what it has seen.
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

from .llm import chat_messages

READ_TOOL = {
    "type": "function",
    "function": {
        "name": "read_file",
        "description": (
            "Read a file from the repository. Returns the file content "
            "(truncated when very large). Use it to inspect code before "
            "judging it."),
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string",
                         "description": "repo-relative path from the tree"},
            },
            "required": ["path"],
        },
    },
}

_HIDDEN_PART = re.compile(r"(^|/)\.")
_PRUNED_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__",
                "dist", "build", ".polycheck", "polycheck-reports",
                ".pytest_cache", ".mypy_cache", ".ruff_cache", "target"}

# Local llama-server defaults (the Phase-B setup on this machine)
_LOCAL_SERVER_BIN = Path.home() / ".unsloth" / "llama.cpp" / "llama-server"
_LOCAL_MODEL = Path("/media/phhofm/SSD/models/Qwen4-35B-A3B-UD-Q4_K_XL/"
                    "Qwen4-35B-A3B-UD-Q4_K_XL-00001-of-00002.gguf")

_CUDA_LIB_DIRS = ("/usr/local/lib/ollama/cuda_v13", "/usr/local/cuda/lib64")


def _cuda_lib_path(local: dict) -> str | None:
    """A directory that makes llama.cpp's CUDA backend loadable.

    Without libcudart.so.13 on the loader path libggml-cuda fails to
    init, --list-devices reports none, and the whole review lane
    silently runs CPU-only (found live 2026-12-21: decode 6.2 tok/s
    CPU-only vs 25.7 tok/s once the path was set). Configurable via
    review.local.ld_library_path; the known locations are probed
    otherwise."""
    configured = str((local or {}).get("ld_library_path", "") or "").strip()
    candidates = ([configured] if configured else []) + list(_CUDA_LIB_DIRS)
    for d in candidates:
        if d and Path(d, "libcudart.so.13").exists():
            return d
    return None


def ensure_local_server(cfg: dict, base_url_override: str | None = None
                        ) -> tuple[str, Callable[[], None] | None, int | None]:
    """Return (base_url, stop_fn). If a server already answers on the
    configured port it is LEFT ALONE (stop_fn None — never kill what
    you didn't start); otherwise llama-server is spawned with the
    Phase-B recipe and polled until /health answers. The stop_fn
    terminates the spawned process: after the review the VRAM/RAM is
    free again. base_url_override (the CLI's --base-url) wins over the
    config: when it answers, that server is used as-is."""
    local = cfg or {}
    port = int(local.get("port", 8138))
    base_url = base_url_override or str(
        local.get("base_url", f"http://127.0.0.1:{port}/v1"))
    try:
        with urllib.request.urlopen(f"{base_url.rstrip('/')}/models",
                                    timeout=3):
            return base_url, None, None  # already up — leave it alone
    except (urllib.error.URLError, TimeoutError, OSError):
        pass
    return _spawn_and_wait(local, base_url, port)


def _spawn_and_wait(local: dict, base_url: str,
                    port: int) -> tuple[str, Callable[[], None], int]:
    """Spawn llama-server with the Phase-B recipe and poll /health until
    it answers; returns (base_url, stop_fn, pid) for the spawned one."""
    import subprocess

    model_path = Path(local.get("model_path", _LOCAL_MODEL))
    if not model_path.exists():
        raise RuntimeError(
            f"local review model not found: {model_path} — download it "
            f"first or set review.local.model_path")
    argv = [
        str(Path(local.get("server_bin", _LOCAL_SERVER_BIN))),
        "-m", str(model_path),
        "--host", "127.0.0.1", "--port", str(port),
        "-c", str(int(local.get("ctx_size", 131072))),
        "-ctk", "q8_0", "-ctv", "q8_0",
        "-ngl", "99", "--override-tensor", "exps=CPU",
        "--jinja", "--alias", "qwen4-local",
    ]
    lib_path = _cuda_lib_path(local)
    env = None
    if lib_path:
        env = {**os.environ,
               "LD_LIBRARY_PATH": (lib_path + ":"
                                   + os.environ["LD_LIBRARY_PATH"]
                                   if os.environ.get("LD_LIBRARY_PATH")
                                   else lib_path)}
    proc = subprocess.Popen(argv, env=env, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
    deadline = time.time() + float(local.get("load_timeout_s", 420))
    while time.time() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(
                f"llama-server exited during startup (rc {proc.returncode})")
        try:
            with urllib.request.urlopen(f"{base_url.rstrip('/')}/models",
                                        timeout=3):
                return base_url, proc.terminate, proc.pid
        except (urllib.error.URLError, TimeoutError, OSError):
            time.sleep(2.0)
    proc.terminate()
    raise RuntimeError("llama-server did not become ready in time")


MAX_TURNS = 40
MAX_TOTAL_CHARS = 150_000
FILE_CAP = 24_000
# generous for local servers: a cold 30k-token prefill at ~50 tok/s
# takes ~10 min, and unsloth pads responses to keep clients alive —
# a short timeout just cancels mid-prefill (live 2026-12-21)
TURN_TIMEOUT = 900.0


def _progress_path(report_dir: Path) -> Path:
    return Path(report_dir) / "review" / "dive-progress.json"


def write_progress(report_dir: Path, state: dict) -> None:
    out = _progress_path(report_dir)
    out.parent.mkdir(parents=True, exist_ok=True)
    state = {**state, "updated": datetime.now(timezone.utc).isoformat()}
    out.write_text(json.dumps(state, ensure_ascii=False, indent=1),
                   encoding="utf-8")


def load_progress(report_dir: Path) -> dict | None:
    path = _progress_path(report_dir)
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None


def _readable(repo: Path, rel: str) -> bool:
    """Sandbox: repo-relative, no traversal, no hidden/vendor parts."""
    if rel.startswith("/") or ".." in Path(rel).parts:
        return False
    parts = Path(rel).parts
    if not parts:
        return False
    for part in parts:
        if part.startswith(".") or part in _PRUNED_DIRS:
            return False
    return (repo / rel).resolve().is_relative_to(repo.resolve())


def execute_read(repo: Path, rel: str,
                 remaining: int) -> tuple[str, bool]:
    """(content, ok) for one read_file call — capped by the per-file
    cap and the dive's remaining character budget."""
    rel = rel.strip()
    if not _readable(repo, rel):
        return f"REFUSED: '{rel}' is outside the reviewable tree", False
    path = repo / rel
    if not path.is_file():
        return f"NOT FOUND: '{rel}' is not a file in this repo", False
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return f"ERROR reading '{rel}': {exc}", False
    cap = min(FILE_CAP, max(remaining, 0))
    if cap <= 0:
        return "BUDGET EXHAUSTED: no reading budget left — emit your final answer now", False
    if len(text) > cap:
        suffix = f"\n… (truncated at {cap} chars)"
        text = text[:max(cap - len(suffix), 0)] + suffix
    return text, True


def _final_json_forced(messages: list) -> list[dict]:
    """One no-tools follow-up demanding the strict JSON answer."""
    messages = [*messages, {"role": "user", "content":
                            "Exploration budget reached. Emit your final "
                            "answer NOW: ONLY the JSON array from the "
                            "schema, no prose, no tool calls."}]
    return messages


class DiveReview:
    """One map-then-dive review session."""

    # the conversation so far; assigned in run(), read by the helpers
    messages: list[dict]

    def __init__(self, repo: Path, report_dir: Path, base_url: str, model: str,
                 api_key: str = "", temperature: float = 1.0,
                 max_turns: int = MAX_TURNS,
                 max_total_chars: int = MAX_TOTAL_CHARS,
                 extra_notes: str = "", server_pid: int | None = None,
                 prompt_override: str | None = None,
                 max_prompt_chars: int = 140_000):
        self.repo = repo
        self.report_dir = report_dir
        self.base_url = base_url
        self.model = model
        self.api_key = api_key
        self.temperature = temperature
        self.max_turns = max_turns
        self.max_total_chars = max_total_chars
        self.extra_notes = extra_notes
        self.prompt_override = prompt_override
        self.server_pid = server_pid
        self.max_prompt_chars = max_prompt_chars
        self.read_budget = max_total_chars
        self.files_read: list[str] = []
        self.started_ts = time.time()

    def progress(self, phase: str, note: str = "",
                 files_estimate: int | None = None) -> None:
        state = {
            "phase": phase,
            "current": note,
            "started": self.started_ts,
            "files_read": len(self.files_read),
            "files_read_list": self.files_read[-12:],
            "chars_read": self.max_total_chars - self.read_budget,
            "turns": len(self.messages) // 2,
        }
        if self.server_pid:
            state["server_pid"] = self.server_pid
        if files_estimate is not None:
            state["files_estimate"] = files_estimate
        write_progress(self.report_dir, state)

    def system_prompt(self, bundle: dict) -> str:
        if self.prompt_override:
            base = self.prompt_override
        else:
            from .review import _prompt_template

            base = _prompt_template()
        dive = (
            "\n\n## Mode: map-then-dive\n"
            "You have the repository MAP below (tree, docs, entry points, "
            "scan summary) and a read_file tool. FIRST build an overview "
            "from the map, THEN read the files that matter for your "
            "judgment — prioritized: architectural core, entry points, "
            "config, docs cross-references. Budget your reads: you have a "
            "limited character budget; skim, don't exhaust. When you have "
            "seen enough, answer with ONLY the JSON array from the schema "
            "(no tool call, no prose). Judge the user's focus dimensions: "
            "architecture/design, file+folder structure, docs freshness "
            "and consolidation, inline comments, workflows, API shape, "
            "UX feedback — and anything else worth improving that static "
            "analyzers cannot express.\n\n"
            "## Repository map\n" + json.dumps(bundle, ensure_ascii=False))
        if self.extra_notes:
            dive += "\n\nAdditional focus requested by the user:\n" + self.extra_notes
        return base + dive

    def _chat_turn(self, turn: int, force_final: bool) -> dict | None:
        """One model turn with the 3-attempt transient-failure retry —
        a 503 while the local model loads must not kill the dive."""
        result = None
        for retry in range(3):
            try:
                return chat_messages(
                    self.base_url, self.model, self.api_key,
                    self.messages,
                    tools=None if force_final else [READ_TOOL],
                    timeout=TURN_TIMEOUT,
                    temperature=self.temperature,
                    extra_body={"chat_template_kwargs":
                                {"enable_thinking": False}})
            except RuntimeError as exc:
                # transient endpoint trouble (e.g. 503 while the
                # local model loads): wait and retry the SAME turn
                self.progress("recovering",
                              f"turn {turn + 1} failed (retry {retry + 1}/3): {exc}")
                if retry < 2:
                    time.sleep(10.0)
        return result

    def _serve_reads(self, tool_calls: list) -> None:
        """Answer every tool call: read_file serves the file content
        (budgeted), anything else gets the unknown-tool redirect."""
        for call in tool_calls:
            self._serve_one(call)

    def _serve_one(self, call: dict) -> None:
        """One tool call's answer: budgeted file content or the
        unknown-tool redirect."""
        fn = (call.get("function") or {})
        if fn.get("name") != "read_file":
            self.messages.append({"role": "tool",
                                  "tool_call_id": call.get("id", ""),
                                  "content": "UNKNOWN TOOL — use read_file"})
            return
        try:
            args = json.loads(fn.get("arguments") or "{}")
        except json.JSONDecodeError:
            args = {}
        rel = str(args.get("path", ""))
        content, was_read = execute_read(
            self.repo, rel, self.read_budget)
        if was_read:
            self.read_budget -= len(content)
            if rel not in self.files_read:
                self.files_read.append(rel)
        self.messages.append({"role": "tool",
                              "tool_call_id": call.get("id", ""),
                              "content": content})

    def _force_final_checks(self, deadline: float, force_final: bool) -> bool:
        """Force the final answer at the wall-clock deadline or the
        context ceiling (~4 chars/token: approaching it must degrade,
        not die on a 400 — live 2026-12-19)."""
        if time.time() > deadline:
            self.messages = _final_json_forced(self.messages)
            force_final = True
        prompt_chars = sum(len(str(m.get("content") or ""))
                           for m in self.messages)
        if prompt_chars > self.max_prompt_chars:
            self.messages = _final_json_forced(self.messages)
            force_final = True
        return force_final

    def _final_turn(self) -> str:
        """Turns exhausted: one last tool-less call for the final JSON."""
        self.messages = _final_json_forced(self.messages)
        result = chat_messages(
            self.base_url, self.model, self.api_key, self.messages,
            timeout=TURN_TIMEOUT, temperature=self.temperature,
            extra_body={"chat_template_kwargs": {"enable_thinking": False}})
        return result["content"]

    def run(self, bundle: dict, deadline_s: float = 2400.0) -> dict:
        """Run the loop; returns the review doc (suggestions, raw)."""
        started = time.time()
        deadline = started + deadline_s
        self.messages: list[dict] = [
            {"role": "system", "content": self.system_prompt(bundle)},
            {"role": "user", "content": "Begin the review. Explore, then answer."},
        ]
        self.files_estimate = sum(
            1 for entry in bundle.get("tree", []) if not entry.endswith("/"))
        self.progress("exploring", "map sent — model is planning reads",
                      files_estimate=self.files_estimate)
        raw = ""
        turn = 0
        force_final = False
        for turn in range(self.max_turns):
            force_final = self._force_final_checks(deadline, force_final)
            result = self._chat_turn(turn, force_final)
            if result is None:
                self.messages = _final_json_forced(self.messages)
                force_final = True
                continue
            self.messages.append({"role": "assistant",
                                  "content": result["content"],
                                  "tool_calls": result["tool_calls"]})
            if not result["tool_calls"]:
                raw = result["content"]
                break
            self._serve_reads(result["tool_calls"])
            self.progress("exploring", f"turn {turn + 1}: read "
                          f"{len(self.files_read)} files",
                          files_estimate=self.files_estimate)
        else:
            raw = self._final_turn()

        from .review import parse_suggestions
        suggestions, parse_ok = parse_suggestions(raw)
        self.progress("writing", f"{len(suggestions)} suggestions parsed",
                      files_estimate=self.files_estimate)
        return {
            "model": self.model,
            "status": "ok",
            "parse_ok": parse_ok,
            "suggestions": suggestions,
            "raw_chars": len(raw),
            "raw": raw if not parse_ok else None,
            "mode": "dive",
            "files_read": self.files_read,
            "chars_read": self.max_total_chars - self.read_budget,
            "turns": turn + 1,
            "duration_s": round(time.time() - started),
            "temperature": self.temperature,
        }
