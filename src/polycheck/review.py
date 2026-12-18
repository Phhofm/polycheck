"""The LLM review lane: a curated repo bundle, a secret guard, and the
review history.

The review card answers the question static analyzers cannot: judgment.
File/folder structure, docs freshness, consolidation opportunities,
architecture and API shape, UX feedback (loading states, responsiveness),
workflow simplification. The LLM output is NOT a Finding — it is
non-deterministic, so it must never enter the baseline/diff/fingerprint
system or the codebase score. Reviews live in their own history under
``<report-dir>/review/``.

The bundle, not the whole repo, goes to the model: a pruned file tree,
the docs, declared entry points, the largest central source files under
a character budget, and the latest scan's own summary. Before anything
is assembled, a high-precision secret guard runs over the bundle — a hit
refuses the review loudly (a review that leaks credentials would be the
worst finding the dashboard could produce).
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REVIEW_DIRNAME = "review"
REVIEW_INDEX_FILENAME = "review-index.json"

# High-precision credential shapes only — a hit refuses the review, so
# false positives here cost the user their review run.
SECRET_PATTERNS: tuple[tuple[str, re.Pattern], ...] = (
    ("aws-access-key", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("github-token", re.compile(r"gh[pousr]_[A-Za-z0-9]{36}")),
    ("gitlab-token", re.compile(r"glpat-[A-Za-z0-9_-]{20,}")),
    ("openai-style-key", re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b")),
    ("slack-token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b")),
    ("google-api-key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("private-key-block", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("anthropic-key", re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}\b")),
)

_DEFAULT_MAX_CHARS = 80_000
_DEFAULT_MAX_FILES = 25
_FILE_CAP = 12_000
_DOC_CAP = 8_000
_TREE_MAX_ENTRIES = 200
_TREE_MAX_DEPTH = 3
_PRUNED_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__",
                "dist", "build", ".polycheck", "polycheck-reports",
                ".pytest_cache", ".mypy_cache", ".ruff_cache", "target"}


def secret_scan(text: str) -> str | None:
    """The first matching pattern's name, or None."""
    for name, pattern in SECRET_PATTERNS:
        if pattern.search(text):
            return name
    return None


def _tree(repo: Path) -> list[str]:
    """Pruned file tree: hidden/vendor/build dirs skipped, depth-capped."""
    entries: list[str] = []
    for path in sorted(repo.rglob("*")):
        rel = path.relative_to(repo)
        if any(part in _PRUNED_DIRS or part.startswith(".") for part in rel.parts[:-1]):
            continue
        if rel.parts and (rel.parts[0].startswith(".") or rel.parts[0] in _PRUNED_DIRS):
            continue
        if len(rel.parts) > _TREE_MAX_DEPTH:
            continue
        entries.append("/".join(rel.parts) + ("/" if path.is_dir() else ""))
        if len(entries) >= _TREE_MAX_ENTRIES:
            entries.append("… (tree truncated)")
            break
    return entries


def _doc_files(repo: Path) -> list[tuple[str, str]]:
    docs: list[tuple[str, str]] = []
    for name in ("README.md", "DOCS.md", "CONTRIBUTING.md", "AGENTS.md"):
        p = repo / name
        if p.exists():
            text = p.read_text(encoding="utf-8", errors="replace")
            docs.append((name, text[:_DOC_CAP]))
    return docs


def _entry_points(repo: Path) -> dict[str, Any]:
    points: dict[str, Any] = {}
    pyproject = repo / "pyproject.toml"
    if pyproject.exists():
        text = pyproject.read_text(encoding="utf-8", errors="replace")
        scripts = re.findall(r"\[project\.scripts\]([^\[]*)", text)
        if scripts:
            points["pyproject.scripts"] = scripts[0].strip()[:400]
    package = repo / "package.json"
    if package.exists():
        try:
            pkg = json.loads(package.read_text(encoding="utf-8"))
            points["package.main"] = pkg.get("main")
            points["package.bin"] = pkg.get("bin")
            points["package.scripts"] = pkg.get("scripts")
        except (json.JSONDecodeError, OSError):
            pass
    return {k: v for k, v in points.items() if v}


_SOURCE_SUFFIXES = (".py", ".ts", ".tsx", ".js", ".mjs", ".cjs", ".jsx",
                    ".rs", ".go", ".java", ".vue", ".rb", ".php", ".kt",
                    ".swift", ".scala", ".c", ".h", ".cpp", ".hpp")


def _source_files(repo: Path, budget: int, max_files: int) -> list[dict]:
    """The largest central source files under the budget — candidates
    for the review's judgment, biggest first (truncation hits the tail,
    not the substance)."""
    candidates: list[tuple[int, Path]] = []
    for path in repo.rglob("*"):
        if not path.is_file() or path.suffix not in _SOURCE_SUFFIXES:
            continue
        rel = path.relative_to(repo)
        if any(part in _PRUNED_DIRS or part.startswith(".") for part in rel.parts):
            continue
        try:
            candidates.append((path.stat().st_size, path))
        except OSError:
            continue
    candidates.sort(reverse=True)
    files: list[dict] = []
    used = 0
    for _size, path in candidates[:max_files]:
        if used >= budget:
            break
        rel_posix = path.relative_to(repo).as_posix()
        text = path.read_text(encoding="utf-8", errors="replace")
        cap = min(_FILE_CAP, budget - used)
        if len(text) > cap:
            text = text[:cap] + f"\n… (truncated at {cap} chars)"
        files.append({"path": rel_posix, "content": text})
        used += len(text)
    return files


def build_bundle(repo: Path, config_review: dict | None,
                 snapshot: dict | None) -> dict[str, Any]:
    """Assemble the review bundle; raises RuntimeError on a secret hit."""
    cfg = config_review or {}
    budget = int(cfg.get("max_chars", _DEFAULT_MAX_CHARS))
    max_files = int(cfg.get("max_files", _DEFAULT_MAX_FILES))
    files = _source_files(repo, budget, max_files)
    bundle: dict[str, Any] = {
        "tree": _tree(repo),
        "docs": dict(_doc_files(repo)),
        "entry_points": _entry_points(repo),
        "files": files,
        "polycheck": _scan_context(snapshot),
    }
    rendered = json.dumps(bundle, ensure_ascii=False)
    hit = secret_scan(rendered)
    if hit:
        raise RuntimeError(
            f"review refused: the assembled bundle matches the "
            f"'{hit}' credential pattern — remove the secret from the "
            f"scanned files first (the review never ships secrets)")
    bundle["stats"] = {
        "chars": len(rendered),
        "files_included": len(files),
        "budget": budget,
    }
    return bundle


def _scan_context(snapshot: dict | None) -> dict | None:
    if not snapshot:
        return None
    score = snapshot.get("score") or {}
    tools = [
        {"name": t.get("name"), "status": t.get("status"),
         "findings": t.get("findings")}
        for t in snapshot.get("tools", [])
    ]
    return {
        "total_findings": snapshot.get("total"),
        "by_severity": snapshot.get("by_severity"),
        "score": score.get("score") if isinstance(score, dict) else score,
        "grade": score.get("grade") if isinstance(score, dict) else None,
        "tools": tools,
    }


def _bundle_user_text(bundle: dict) -> str:
    """The user message: the bundle as compact JSON (the prompt's
    structure tells the model what to do with each part)."""
    return json.dumps(bundle, ensure_ascii=False, indent=1)


def parse_suggestions(raw: str) -> tuple[list[dict], bool]:
    """(suggestions, parse_ok) — the prompt demands a JSON array; real
    models still wrap it in fences, prose, or reasoning blocks, so
    strip thinking spans first (qwen3-style ``<think>`` blocks can
    contain brackets of their own), then extract the first top-level
    array. A parse failure keeps the raw text visible in the dashboard
    instead of vanishing."""
    text = re.sub(r"<think[\s\S]*?</think>", "", raw.strip())
    if text.startswith("```"):
        text = re.sub(r"^```[a-z]*\n", "", text)
        text = re.sub(r"\n```$", "", text)
    start, end = text.find("["), text.rfind("]")
    if start != -1 and end > start:
        try:
            parsed = json.loads(text[start:end + 1])
            if isinstance(parsed, list):
                cleaned = [
                    item for item in parsed
                    if isinstance(item, dict) and item.get("title")
                ]
                return cleaned, True
        except json.JSONDecodeError:
            pass
    return [], False


def _prompt_template() -> str:
    from importlib import resources

    return (resources.files("polycheck")
            .joinpath("resources/review_prompt.md").read_text(encoding="utf-8"))


def build_messages(bundle: dict, extra_notes: str = "") -> tuple[str, str]:
    """(system, user) for the review call."""
    system = _prompt_template()
    if extra_notes:
        system += "\n\nAdditional focus requested by the user:\n" + extra_notes
    return system, _bundle_user_text(bundle)


# --- review history ---------------------------------------------------------

def save_review(report_dir: Path, doc: dict) -> Path:
    """Append a review run to ``review/`` + the review index."""
    report_dir = Path(report_dir)
    out = report_dir / REVIEW_DIRNAME
    out.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    base = ts
    n = 1
    while (out / f"{ts}.json").exists():
        n += 1
        ts = f"{base}-{n}"
    doc = {**doc, "ts": ts,
           "ts_display": datetime.now().strftime("%b %d, %Y · %H:%M")}
    (out / f"{ts}.json").write_text(
        json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    index = load_reviews(report_dir)
    index.append({
        "ts": ts,
        "ts_display": doc["ts_display"],
        "model": doc.get("model"),
        "base_url": doc.get("base_url"),
        "suggestions": len(doc.get("suggestions") or []),
        "parse_ok": doc.get("parse_ok", False),
        "status": doc.get("status", "ok"),
    })
    (report_dir / REVIEW_INDEX_FILENAME).write_text(
        json.dumps(index, ensure_ascii=False, indent=1), encoding="utf-8")
    return out / f"{ts}.json"


def load_reviews(report_dir: Path, limit: int = 20) -> list[dict]:
    """The review index (oldest first), tolerant of a missing file."""
    path = Path(report_dir) / REVIEW_INDEX_FILENAME
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (json.JSONDecodeError, OSError):
        return []


def load_review(report_dir: Path, ts: str) -> dict | None:
    path = Path(report_dir) / REVIEW_DIRNAME / f"{ts}.json"
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()
