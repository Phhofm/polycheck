"""Runtime-lane helpers: resolve the URL the runtime analyzers audit.

Lighthouse and axe-core analyze the BUILT app, not the source tree. The
target comes from `.polycheck.yml`'s ``runtime.url`` when configured;
otherwise polycheck serves the repo root (or ``runtime.serve_dir``) on
a loopback port for the duration of the scan and shuts it down after.
"""

from __future__ import annotations

import json
import socket
from collections.abc import Callable
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .base import discover_subpackages

_WEB_SCRIPT_KEYS = ("serve", "build", "start", "dev")


def is_web_app(repo: Path) -> bool:
    """A served web app: index.html at the root, or a package.json with
    a serve/build/start/dev script. Single source for detect's ``web``
    language and the runtime adapters' applicability."""
    repo = Path(repo)
    if (repo / PAGE_FILE).exists():
        return True
    pkg = repo / PACKAGE_JSON
    if not pkg.exists():
        return False
    try:
        scripts = (json.loads(pkg.read_text(encoding="utf-8"))
                   .get("scripts") or {})
    except (json.JSONDecodeError, OSError, AttributeError):
        return False
    return any(k in scripts for k in _WEB_SCRIPT_KEYS)


def web_app_candidates(repo: Path) -> list[Path]:
    """Packages that LOOK like web apps (serve/build/start/dev script or
    an index.html) — the broad signal for detect's ``web`` language.
    The audit list (``web_app_packages``) is stricter: a page must
    exist, because lighthouse against an API backend is noise."""
    return [
        sub for sub in discover_subpackages(repo, _WEB_APP_MARKERS)
        if is_web_app(repo / sub)
    ]


def web_app_packages(repo: Path) -> list[Path]:
    """The runtime adapters' audit targets (repo-relative, root as
    ``.``): packages that actually HAVE a page — their own index.html
    or a built dist/build one. start/build scripts alone don't make an
    API backend a lighthouse target. Nested packages are dropped:
    Capacitor-style repos copy the built app into android/ and ios/
    and ship subpage dirs (public/privacy) — auditing each copy
    duplicates the top-most package's findings and multiplies a HEAVY
    run (the sonarless adapter excludes android/ios build outputs for
    the same reason)."""
    found = [
        sub for sub in discover_subpackages(repo, _WEB_APP_MARKERS)
        if _has_page(repo / sub)
    ]
    dropped = {
        sub for sub in found
        if any(other != sub
               and str(sub).startswith(str(other).rstrip("/") + "/")
               for other in found)
    }
    return [sub for sub in found if sub not in dropped]


PACKAGE_JSON = "package.json"
PAGE_FILE = "index.html"
_WEB_APP_MARKERS = (PACKAGE_JSON, PAGE_FILE)


class _AuditHandler(SimpleHTTPRequestHandler):
    """The temporary audit server understands one page contract: the
    generated dashboards' system card polls /api/system — a 404 lands
    in the browser console and lighthouse reports 'Browser errors were
    logged to the console'. A 200 ok:false lets the page degrade to its
    static state silently."""

    def do_GET(self) -> None:  # noqa: N802 — http.server contract
        if self.path.split("?")[0] == "/api/system":
            body = json.dumps({"ok": False}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        super().do_GET()

    def log_message(self, fmt: str, *args: object) -> None:
        """Silence the per-request stderr noise: the audit runs capture
        the server's output into the tool's error reporting, and one
        audit can fetch hundreds of asset URLs."""

    def log_error(self, fmt: str, *args: object) -> None:
        """Errors stay loud — they are the diagnosis for a failed audit
        (field case: the dist 404s were the whole story)."""
        import sys

        sys.stderr.write(
            f"{self.address_string()} - - "
            f"[{self.log_date_time_string()}] {fmt % args}\n")


def _has_page(pkg: Path) -> bool:
    """A package counts as auditable when it HAS a page: its own
    index.html or a built dist/build one. start/build scripts alone
    don't make an API backend a lighthouse target."""
    return (pkg / PAGE_FILE).is_file() or built_app_dir(pkg) is not None


def built_app_dir(pkg: Path) -> Path | None:
    """The package's BUILT app directory, when one exists: dist/ or
    build/ holding an index.html. Serving the built app beats serving
    the package root — a Vite dev index references /src/*.ts that no
    static server can execute (field case: ionic-vue-new's lighthouse
    run died on 'Runtime error' against client/ directly)."""
    for name in ("dist", "build"):
        candidate = pkg / name / PAGE_FILE
        if candidate.is_file():
            return (pkg / name).resolve()
    return None


def resolve_runtime_target(
    repo: Path, runtime: dict[str, Any] | None,
) -> tuple[str, Callable[[], None] | None]:
    """Return ``(url, shutdown)``. ``shutdown`` is None when the URL was
    user-configured (polycheck then owns nothing); otherwise it stops
    the temporary static server — call it in a ``finally``. Without a
    configured URL the built app (dist/, build/) is served when present,
    else the directory itself."""
    cfg = runtime or {}
    if cfg.get("url"):
        return str(cfg["url"]).rstrip("/"), None
    explicit = cfg.get("serve_dir")
    serve_dir = (
        (repo / str(explicit)).resolve() if explicit
        else built_app_dir(repo))
    if serve_dir is None or not serve_dir.is_dir():
        serve_dir = repo.resolve()
    port = int(cfg.get("port", 0)) or _free_port()
    page = str(cfg.get("page", PAGE_FILE)).lstrip("/")
    return _serve(serve_dir, port, page)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _serve(directory: Path, port: int, page: str) -> tuple[str, Callable[[], None]]:
    handler = partial(_AuditHandler, directory=str(directory))
    httpd = ThreadingHTTPServer(("127.0.0.1", port), handler)
    import threading

    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()

    def shutdown() -> None:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)

    return f"http://127.0.0.1:{port}/{page}", shutdown


def url_path(url: str) -> str:
    """The URL's path for a finding's ``file`` field (no scheme/host)."""
    from urllib.parse import urlparse

    return urlparse(url).path or "/"
