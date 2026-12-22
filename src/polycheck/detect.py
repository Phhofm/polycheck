"""Language detection.

A polyglot repo can contain many languages. We detect each language
by looking for a marker file at the repo root (or anywhere, for some
languages). The detection is conservative — a missing marker means
"don't run language-specific tools", not "this language is absent".
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .tools.base import iter_source_files
from .tools.runtime import web_app_candidates


@dataclass(frozen=True)
class Language:
    """A detected language in the repo."""

    slug: str           # e.g. "python", "javascript", "typescript"
    display: str        # e.g. "Python", "JavaScript", "TypeScript"
    markers: tuple[str, ...]  # files that indicate this language
    note: str = ""      # human note, e.g. "transpiled to JS"


# Marker-based detection. We deliberately use a *tuple* of file globs per
# language, because any one of them is sufficient. The matcher is
# conservative: missing markers → language not detected, not "absent".
LANGUAGES: tuple[Language, ...] = (
    Language("python", "Python",
             ("pyproject.toml", "setup.py", "setup.cfg", "requirements.txt",
              "Pipfile", "poetry.lock", "uv.lock")),
    Language("javascript", "JavaScript",
             ("package.json", ".eslintrc.js", ".eslintrc.json", ".eslintrc.yml",
              "jsconfig.json")),
    Language("typescript", "TypeScript",
             ("tsconfig.json",)),
    Language("go", "Go",
             ("go.mod", "go.sum")),
    Language("rust", "Rust",
             ("Cargo.toml", "Cargo.lock")),
    Language("java", "Java",
             ("pom.xml", "build.gradle", "build.gradle.kts")),
    Language("ruby", "Ruby",
             ("Gemfile", ".ruby-version")),
    Language("php", "PHP",
             ("composer.json",)),
    Language("csharp", "C# / .NET",
             ()),  # placeholder — no C#-specific tools yet; semgrep covers it
    Language("kotlin", "Kotlin",
             ()),  # placeholder — no Kotlin-specific tools yet; semgrep covers it
    Language("swift", "Swift",
             ("Package.swift",)),
    Language("scala", "Scala",
             ("build.sbt",)),
    Language("elixir", "Elixir",
             ("mix.exs",)),
    Language("haskell", "Haskell",
             ("stack.yaml", "cabal.project")),
    Language("docker", "Docker",
             ("Dockerfile",)),
    Language("github-actions", "GitHub Actions",
             (".github/workflows",)),
    Language("shell", "Shell",
             ()),  # matched by file extension elsewhere
    Language("markdown", "Markdown",
             ()),  # matched by file extension elsewhere
    Language("vue", "Vue",
             ()),  # matched by file extension elsewhere
    Language("web", "Web app",
             ()),  # matched by the web-app marker probe below
)


def detect(repo: Path) -> list[Language]:
    """Return the languages detected in ``repo``. The order is stable
    (LANGUAGES tuple order), so tests can rely on it.

    Detection is shallow: any marker at the repo root (or under the
    .github/workflows subtree for GitHub Actions) is enough. The
    function does NOT walk the whole tree — that would be slow on
    monorepos, and most tools work off the root anyway.

    Also detects by file extensions anywhere in the project (walker-based, pruned).
    """
    repo = Path(repo).resolve()
    if not repo.is_dir():
        raise NotADirectoryError(f"{repo} is not a directory")

    found = _detect_by_markers(repo)
    _detect_by_file_extension(repo, found)
    _detect_web_app(repo, found)

    return found


def _detect_web_app(repo: Path, found: list[Language]) -> None:
    """The runtime lane (lighthouse, axe-core) only makes sense on a
    deployable web surface — see tools/runtime.web_app_candidates.
    Monorepos carry the surface in a subpackage (ionic-style: client/),
    so any web-app package counts, not just the root's. The audit list
    itself is stricter (a page must exist — web_app_packages); a
    script-only backend then gets an honest not-applicable row instead
    of silence."""
    slug = "web"
    if any(lang.slug == slug for lang in found):
        return
    if not web_app_candidates(repo):
        return
    web = next((lang for lang in LANGUAGES if lang.slug == slug), None)
    if web is not None:
        found.append(web)


def _detect_by_markers(repo: Path) -> list[Language]:
    """Detect languages by checking for marker files/directories."""
    found: list[Language] = []
    for lang in LANGUAGES:
        if _has_marker(repo, lang):
            found.append(lang)
    return found


def _has_marker(repo: Path, lang: Language) -> bool:
    """Check if a language has any of its markers in the repo."""
    for marker in lang.markers:
        if marker.endswith("/"):
            if (repo / marker).is_dir():
                return True
        elif (repo / marker).exists():
            return True
    return False


# File extension to language slug mapping
_EXT_TO_LANG: dict[str, str] = {
    ".py": "python",
    ".js": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".jsx": "javascript",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".go": "go",
    ".rs": "rust",
    ".java": "java",
    ".rb": "ruby",
    ".php": "php",
    ".cs": "csharp",
    ".kt": "kotlin",
    ".swift": "swift",
    ".scala": "scala",
    ".ex": "elixir",
    ".hs": "haskell",
    ".sh": "shell",
    ".bash": "shell",
    ".md": "markdown",
    ".markdown": "markdown",
    ".vue": "vue",
}


def _detect_by_file_extension(repo: Path, found: list[Language]) -> None:
    """Detect languages by file extension anywhere in the project.

    Detection is walker-based (pruned: vendored/build dirs and
    .gitignored files are skipped), so a repo with only
    ``scripts/*.py`` detects Python just like one with a manifest —
    extensions seen once are enough per language.
    """
    found_slugs = {lang.slug for lang in found}
    seen_ext: set[str] = set()
    for p in iter_source_files(repo, ("*",)):
        if p.suffix in seen_ext:
            continue
        seen_ext.add(p.suffix)
        lang = _language_for_ext(p.suffix, found_slugs)
        if lang is not None:
            found.append(lang)
            found_slugs.add(lang.slug)


def _language_for_ext(suffix: str, known_slugs: set[str]) -> Language | None:
    """The Language object for a file extension, when it maps to a
    language not detected yet."""
    lang_slug = _EXT_TO_LANG.get(suffix)
    if not lang_slug or lang_slug in known_slugs:
        return None
    return next((lang for lang in LANGUAGES if lang.slug == lang_slug), None)
