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

_WEB_SCRIPT_KEYS = ("serve", "build", "start", "dev")


def is_web_app(repo: Path) -> bool:
    """A served web app: index.html at the root, or a package.json with
    a serve/build/start/dev script. Single source for detect's ``web``
    language and the runtime adapters' applicability."""
    repo = Path(repo)
    if (repo / "index.html").exists():
        return True
    pkg = repo / "package.json"
    if not pkg.exists():
        return False
    try:
        scripts = (json.loads(pkg.read_text(encoding="utf-8"))
                   .get("scripts") or {})
    except (json.JSONDecodeError, OSError, AttributeError):
        return False
    return any(k in scripts for k in _WEB_SCRIPT_KEYS)


def web_app_packages(repo: Path) -> list[Path]:
    """Subpackages with a served web surface (the root reported as ``.``),
    for the runtime adapters in a monorepo: lighthouse/axe-core audit
    each package's own surface, not only the repo root's. Uses the same
    pruned walk as the manifest-anchored adapters (node_modules/dist
    never count)."""
    from .base import discover_subpackages

    return [
        sub for sub in discover_subpackages(repo, ("package.json",
                                                   "index.html"))
        if is_web_app(repo / sub)
    ]


def resolve_runtime_target(
    repo: Path, runtime: dict[str, Any] | None,
) -> tuple[str, Callable[[], None] | None]:
    """Return ``(url, shutdown)``. ``shutdown`` is None when the URL was
    user-configured (polycheck then owns nothing); otherwise it stops
    the temporary static server — call it in a ``finally``."""
    cfg = runtime or {}
    if cfg.get("url"):
        return str(cfg["url"]).rstrip("/"), None
    serve_dir = repo / str(cfg.get("serve_dir", "."))
    serve_dir = serve_dir.resolve()
    if not serve_dir.is_dir():
        serve_dir = repo.resolve()
    port = int(cfg.get("port", 0)) or _free_port()
    page = str(cfg.get("page", "index.html")).lstrip("/")
    return _serve(serve_dir, port, page)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _serve(directory: Path, port: int, page: str) -> tuple[str, Callable[[], None]]:
    handler = partial(SimpleHTTPRequestHandler, directory=str(directory))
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
