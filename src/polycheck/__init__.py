"""polycheck — polyglot static analysis pipeline with LLM-ready output.

The package is structured as:

    polycheck/
    ├── cli.py             # Typer-based CLI entry point
    ├── config.py          # .polycheck.yml loader
    ├── detect.py          # language detection
    ├── finding.py         # unified Finding schema
    ├── registry.py        # tool/plugin registry
    ├── runner.py          # runs tools, collects findings
    ├── history.py         # scan history, snapshots, scan index
    ├── scoring.py         # the codebase rating formula
    ├── dashboard.py       # static dashboard / runtime / projects pages
    ├── review_page.py     # the LLM review lane page
    ├── reporters/         # JSON, markdown, SARIF output
    ├── tools/             # one module per analyzer
    └── languages/         # per-language tool defaults
"""
from __future__ import annotations

# Keep in sync with pyproject.toml and CHANGELOG.md —
# tests/test_meta.py enforces it.
__version__ = "0.3.48"
__all__ = ["__version__"]
