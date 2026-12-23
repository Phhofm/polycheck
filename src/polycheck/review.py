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
import os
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


def _tree_parent_pruned(rel) -> bool:
    """True when any parent directory is hidden or a pruned tree."""
    return any(part in _PRUNED_DIRS or part.startswith(".")
               for part in rel.parts[:-1])


def _tree_top_pruned(rel) -> bool:
    """True when the top-level entry itself is hidden or a pruned tree."""
    return bool(rel.parts) and (
        rel.parts[0].startswith(".") or rel.parts[0] in _PRUNED_DIRS)


def _tree_entry_kept(rel) -> bool:
    """True when a path escapes the pruned trees and the depth cap."""
    if _tree_parent_pruned(rel) or _tree_top_pruned(rel):
        return False
    return len(rel.parts) <= _TREE_MAX_DEPTH


def _tree(repo: Path) -> list[str]:
    """Pruned file tree: hidden/vendor/build dirs skipped, depth-capped."""
    entries: list[str] = []
    for path in sorted(repo.rglob("*")):
        rel = path.relative_to(repo)
        if not _tree_entry_kept(rel):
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


def _collect_source_candidates(repo: Path) -> list[tuple[int, Path]]:
    """Size/path pairs for every source file outside hidden/pruned trees,
    biggest first — truncation must hit the tail, not the substance."""
    candidates: list[tuple[int, Path]] = []
    for path in repo.rglob("*"):
        rel = path.relative_to(repo)
        if not path.is_file() or path.suffix not in _SOURCE_SUFFIXES \
                or _candidate_pruned(rel):
            continue
        try:
            candidates.append((path.stat().st_size, path))
        except OSError:
            continue
    return candidates


def _source_files(repo: Path, budget: int, max_files: int) -> list[dict]:
    """The largest central source files under the budget — candidates
    for the review's judgment, biggest first (truncation hits the tail,
    not the substance)."""
    candidates = _collect_source_candidates(repo)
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


def _file_meta(repo: Path, limit: int = 200) -> list[dict]:
    """Per-file size, line count and modification age — the map's hard
    evidence layer (a doc months older than the newest source is stale,
    and the model can see that instead of guessing)."""
    import time as _time

    metas: list[dict] = []
    newest_source = 0.0
    for path in iter_source_candidates(repo):
        try:
            st = path.stat()
        except OSError:
            continue
        rel = path.relative_to(repo).as_posix()
        try:
            lines = len(path.read_text(encoding="utf-8", errors="replace").splitlines())
        except OSError:
            lines = 0
        metas.append({"path": rel, "size": st.st_size, "lines": lines,
                      "mtime_days_ago": round(
                          max(0.0, _time.time() - st.st_mtime) / 86400, 1)})
        newest_source = max(newest_source, st.st_mtime)
    metas.sort(key=lambda m: m["path"])
    return metas[:limit]


def _docs_stale(repo: Path) -> list[dict]:
    """For each documentation file: how many days OLDER than the newest
    source file — the direct staleness signal for the docs dimension."""
    import time as _time

    newest_source = 0.0
    for path in iter_source_candidates(repo):
        try:
            newest_source = max(newest_source, path.stat().st_mtime)
        except OSError:
            continue
    out: list[dict] = []
    now = _time.time()
    for name, _text in _doc_files(repo):
        p = repo / name
        try:
            age_days = round((now - p.stat().st_mtime) / 86400, 1)
        except OSError:
            continue
        stale_days = round((newest_source - p.stat().st_mtime) / 86400, 1) \
            if newest_source else 0.0
        out.append({"doc": name, "age_days": age_days,
                    "days_older_than_newest_source": stale_days})
    return out


def _candidate_pruned(rel) -> bool:
    """True when any path component is hidden or a pruned tree."""
    return any(part in _PRUNED_DIRS or part.startswith(".")
               for part in rel.parts)


def _is_source_or_doc(path: Path) -> bool:
    """A source suffix, or one of the four project doc files."""
    return (path.suffix in _SOURCE_SUFFIXES
            or path.name in ("README.md", "DOCS.md", "CONTRIBUTING.md",
                             "AGENTS.md"))


def iter_source_candidates(repo: Path) -> list[Path]:
    """Source + doc files under the same pruning rules as the tree."""
    out: list[Path] = []
    for path in sorted(repo.rglob("*")):
        if not path.is_file():
            continue
        if _candidate_pruned(path.relative_to(repo)):
            continue
        if _is_source_or_doc(path):
            out.append(path)
    return out


_SIG_RULES = """---
id: sig-py-fn
language: python
rule:
  any:
    - {kind: function_definition}
    - {kind: class_definition}
---
id: sig-ts
language: ts
rule:
  any:
    - {kind: function_declaration}
    - {kind: class_declaration}
    - {kind: method_definition}
---
id: sig-js
language: js
rule:
  any:
    - {kind: function_declaration}
    - {kind: class_declaration}
---
id: sig-go
language: go
rule:
  any:
    - {kind: function_declaration}
    - {kind: method_declaration}
---
id: sig-rust
language: rust
rule:
  any:
    - {kind: function_item}
    - {kind: struct_item}
---
id: sig-java
language: java
rule:
  any:
    - {kind: method_declaration}
    - {kind: class_declaration}
"""


def _run_signature_scan(repo: Path) -> list | None:
    """ast-grep scan hits for the signature rules, or None when the scan
    itself fails — the bundle then ships without signatures."""
    import subprocess
    import tempfile

    from .tools.base import npm_bin_available, npx_command

    if not npm_bin_available("ast-grep"):
        return None
    fd, rules_name = tempfile.mkstemp(suffix=".yaml")
    os.close(fd)
    rules = Path(rules_name)
    rules.write_text(_SIG_RULES, encoding="utf-8")
    try:
        proc = subprocess.run(
            [*npx_command(), "--yes", "-p", "@ast-grep/cli", "ast-grep",
             "scan", "--rule", str(rules), "--json", "."],
            cwd=repo, capture_output=True, text=True, timeout=300)
        if proc.returncode not in (0, 1):
            return None
        try:
            return json.loads(proc.stdout)
        except json.JSONDecodeError:
            return None
    finally:
        rules.unlink(missing_ok=True)


def _aggregate_signatures(hits: list, per_file_cap: int) -> dict[
        str, list[str]]:
    """Each hit's first line grouped per file, deduped and capped."""
    sigs: dict[str, list[str]] = {}
    for hit in hits:
        file = hit.get("file") or ""
        text = (hit.get("text") or "").strip()
        if not file or not text:
            continue
        first = text.splitlines()[0].strip()[:160]
        bucket = sigs.setdefault(file, [])
        if first not in bucket and len(bucket) < per_file_cap:
            bucket.append(first)
    return sigs


def _signatures(repo: Path, per_file_cap: int = 15,
                max_files: int = 40) -> dict[str, list[str]]:
    """Top-level signatures per file via our own ast-grep harness —
    the shape of every file, cheap: the model sees what a file
    contains before deciding to read it."""
    hits = _run_signature_scan(repo)
    if hits is None:
        return {}
    sigs = _aggregate_signatures(hits, per_file_cap)
    out: dict[str, list[str]] = {}
    for file in sorted(sigs, key=lambda f: -len(sigs[f])):
        if len(out) >= max_files:
            break
        out[file] = sigs[file]
    return out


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
        "file_meta": _file_meta(repo),
        "docs_stale": _docs_stale(repo),
        "signatures": _signatures(repo),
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


_CITATION_RE = re.compile(
    r"[\w./-]+\.(?:py|ts|tsx|js|mjs|cjs|jsx|rs|go|java|md|toml|ya?ml|json)")


def check_citations(suggestions: list[dict],
                    known_paths: set[str]) -> list[dict]:
    """Deterministic hallucination filter, stage 1: every suggestion's
    evidence/detail must cite at least one file that exists in the
    scanned repo. Adds ``citation_ok`` (True/False/None — None when no
    citation was expected, e.g. a product idea)."""
    for s in suggestions:
        hay = " ".join([str(s.get("evidence") or ""),
                        str(s.get("detail") or ""),
                        str(s.get("title") or "")])
        cited = {m.group(0).lstrip("./") for m in _CITATION_RE.finditer(hay)}
        if not cited:
            s["citation_ok"] = None  # no file claim — e.g. a product idea
            continue
        hit = any(c in known_paths or any(p.endswith("/" + c) for p in known_paths)
                  for c in cited)
        s["citation_ok"] = hit
    return suggestions


def _cited_paths(suggestions: list[dict]) -> list[str]:
    """File paths cited by evidence/detail text, in first-come order."""
    cited_paths: list[str] = []
    for s in suggestions:
        hay = " ".join([str(s.get("evidence") or ""),
                        str(s.get("detail") or "")])
        for m in _CITATION_RE.finditer(hay):
            rel = m.group(0).lstrip("./")
            if rel not in cited_paths:
                cited_paths.append(rel)
    return cited_paths


def _cited_file_parts(repo: Path, cited_paths: list[str]) -> list[str]:
    """Readable cited files' content blocks — first 8 files, first
    4000 chars each."""
    context_parts: list[str] = []
    for rel in cited_paths[:8]:
        path = repo / rel
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        context_parts.append(f"--- {rel} ---\n{text[:4000]}")
    return context_parts


def _cited_context(repo: Path, suggestions: list[dict]) -> str:
    """The cited files' real content for the verification judge: paths
    harvested from each suggestion's evidence/detail text, first 8
    files, first 4000 chars each."""
    context_parts = _cited_file_parts(repo, _cited_paths(suggestions))
    return "\n\n".join(context_parts) or "(cited files not readable)"


def _apply_one_verdict(s: dict, v: dict | None) -> str:
    """Stamp one suggestion with its verdict and return the verdict
    label — a silent judge entry must read as uncertain."""
    verdict = (v or {}).get("verdict", "uncertain")
    s["verified"] = {"confirmed": True, "rejected": False}.get(verdict)
    if v and v.get("reason"):
        s["verification_reason"] = str(v["reason"])[:300]
    return verdict


def _apply_verdicts(suggestions: list[dict],
                    by_index: dict) -> tuple[list[dict], dict]:
    """Merge the judge's verdicts into the suggestions: rejected ones
    are DROPPED, confirmed carry verified True, uncertain stay None."""
    kept: list[dict] = []
    confirmed = rejected = uncertain = 0
    for i, s in enumerate(suggestions):
        verdict = _apply_one_verdict(s, by_index.get(i))
        if verdict == "rejected":
            rejected += 1
            continue
        if verdict == "confirmed":
            confirmed += 1
        else:
            uncertain += 1
        kept.append(s)
    return kept, {"validated": True, "confirmed": confirmed,
                  "rejected": rejected, "uncertain": uncertain}


def validate_with_llm(base_url: str, model: str, api_key: str,
                      suggestions: list[dict], repo: Path,
                      timeout: float = 300.0) -> tuple[list[dict], dict]:
    """Stage 2 (RepoAudit-style): a second, short LLM pass checks each
    suggestion against the cited file's real content. Returns
    (suggestions, stats); verified suggestions carry ``verified: True``
    and a one-line reason, rejected ones are DROPPED, uncertain ones
    stay with ``verified: None``. If the validation call itself fails,
    every suggestion stays with verified None — the review degrades
    honestly instead of losing its findings."""
    from .llm import chat_messages

    system = (
        "You are a verification judge. For each suggestion below, check "
        "whether the cited file's actual content supports the claim. "
        "Reply ONLY with JSON: "
        '[{"index": 0, "verdict": "confirmed|rejected|uncertain", '
        '"reason": "one line"}]. Reject suggestions whose cited file does '
        "not exist, whose claim contradicts the code, or that report "
        "something a linter already covers.")
    user = ("SUGGESTIONS:\n"
            + json.dumps(suggestions, ensure_ascii=False, indent=1)
            + "\n\nCITED FILE CONTENT:\n" + _cited_context(repo, suggestions))
    try:
        result = chat_messages(base_url, model, api_key,
                               [{"role": "system", "content": system},
                                {"role": "user", "content": user}],
                               timeout=timeout, temperature=0.0)
        verdicts = json.loads(result["content"].strip()
                              .removeprefix("```json").removesuffix("```")
                              .strip())
        by_index = {int(v.get("index", -1)): v for v in verdicts
                    if isinstance(v, dict)}
    except (RuntimeError, json.JSONDecodeError, ValueError, TypeError):
        for s in suggestions:
            s["verified"] = None
        return suggestions, {"validated": False, "confirmed": 0,
                             "rejected": 0, "uncertain": len(suggestions)}
    return _apply_verdicts(suggestions, by_index)


def _evidence_ratio(suggestions: list[dict]) -> float:
    """Share of suggestions with a passing citation check or real
    free-text evidence."""
    n = len(suggestions)
    with_evidence = sum(
        1 for s in suggestions
        if s.get("citation_ok") is True
        or (s.get("evidence") and str(s["evidence"]).strip()))
    return with_evidence / n


def _verified_ratio(suggestions: list[dict]) -> float:
    """Share of judged suggestions the judge confirmed — unjudged ones
    must not count either way."""
    verified = [s.get("verified") for s in suggestions
                if s.get("verified") is not None]
    if not verified:
        return 0.0
    return sum(1 for v in verified if v is True) / len(verified)


def review_score(suggestions: list[dict]) -> dict:
    """Scripted quality score for an LLM review (smart-review pattern):
    deterministic, documented, no model involved.
    score = 100 × (0.5 × verified_ratio + 0.3 × evidence_ratio
                   + 0.2 × category_coverage)"""
    if not suggestions:
        return {"score": 0, "evidence_ratio": 0.0, "verified_ratio": 0.0,
                "category_coverage": 0.0, "n": 0}
    n = len(suggestions)
    evidence_ratio = _evidence_ratio(suggestions)
    verified_ratio = _verified_ratio(suggestions)
    cats = {s.get("category") for s in suggestions}
    category_coverage = len(cats) / 9.0
    score = round(100 * (0.5 * verified_ratio + 0.3 * evidence_ratio
                         + 0.2 * min(category_coverage, 1.0)))
    return {"score": score, "evidence_ratio": round(evidence_ratio, 2),
            "verified_ratio": round(verified_ratio, 2),
            "category_coverage": round(min(category_coverage, 1.0), 2),
            "n": n}


def finalize_review(doc: dict, repo: Path, bundle: dict,
                    base_url: str, model: str, api_key: str,
                    validate: bool = True) -> dict:
    """Post-process a fresh review: citation check, optional LLM
    validation pass, scripted score. Mutates and returns the doc."""
    known = {m["path"] for m in bundle.get("file_meta", [])}
    known |= {t.rstrip("/") for t in bundle.get("tree", []) if t.endswith("/")}
    suggestions = doc.get("suggestions") or []
    check_citations(suggestions, known)
    validation = None
    if validate and suggestions:
        kept, validation = validate_with_llm(
            base_url, model, api_key, suggestions, repo)
        doc["suggestions"] = kept
        suggestions = kept
    doc["validation"] = validation or {"validated": False}
    doc["review_score"] = review_score(suggestions)
    return doc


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
    index = _load_index_raw(report_dir)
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


def _load_index_raw(report_dir: Path) -> list[dict]:
    """The index as written — no orphan merge (``save_review`` uses it:
    the just-written review file would otherwise merge back as an
    orphan and double the entry)."""
    path = Path(report_dir) / REVIEW_INDEX_FILENAME
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (json.JSONDecodeError, OSError):
        return []


def load_reviews(report_dir: Path) -> list[dict]:
    """The review index (oldest first), tolerant of a missing file.

    The ``review/`` directory is the source of truth: review JSONs the
    index does not list (hand-copied artifacts, a crashed save) merge
    into the view, so a saved review can never silently vanish (D1).
    The next ``save_review`` persists the merged view, which registers
    the orphans for good."""
    indexed = _load_index_raw(report_dir)
    known = {str(e.get("ts")) for e in indexed}
    merged = list(indexed)
    for f in sorted((Path(report_dir) / REVIEW_DIRNAME).glob("*.json")):
        if f.stem in known:
            continue
        doc = load_review(report_dir, f.stem)
        if doc is None:
            continue
        merged.append({
            "ts": f.stem,
            "ts_display": doc.get("ts_display") or f.stem,
            "model": doc.get("model"),
            "base_url": doc.get("base_url"),
            "suggestions": len(doc.get("suggestions") or []),
            "parse_ok": doc.get("parse_ok", False),
            "status": doc.get("status", "ok"),
        })
    merged.sort(key=lambda e: str(e.get("ts", "")))
    return merged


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
