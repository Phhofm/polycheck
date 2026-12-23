"""Consistency guards for facts that live in two places.

The LLM review (2026-12-22, qwen4 via OpenRouter) flagged the
hard-coded "37 bundled analyzers" in README/DOCS: nothing stopped that
number from rotting as adapters come and go. The registry is the truth
(``ToolRegistry.discover()`` registers every bundled adapter class,
platform-independently); the docs must say the same number — and the
test fails loudly when a doc rewrite drops the claim entirely.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

_REPO = Path(__file__).parent.parent

# every documented spelling of the fleet size
_CLAIM_PATTERNS = (
    r"(\d+) bundled adapters",
    r"(\d+) bundled analyzers",
    r"Tool Matrix \((\d+) Analyzers\)",
    r"the (\d+) analyzers listed above",
    r"(\d+)-tool matrix",
)


def _registry_count() -> int:
    from polycheck.registry import ToolRegistry

    registry = ToolRegistry()
    registry.discover()
    return len(registry.all())


@pytest.mark.parametrize("doc", ["README.md", "DOCS.md"])
def test_documented_adapter_count_matches_the_registry(doc: str):
    text = (_REPO / doc).read_text(encoding="utf-8")
    claimed: list[int] = []
    for pattern in _CLAIM_PATTERNS:
        claimed.extend(int(m) for m in re.findall(pattern, text))
    assert claimed, (
        f"{doc} no longer states the bundled-analyzer count — the "
        "consistency guard lost its anchor; re-add the claim or teach "
        "this test the new spelling")
    assert claimed == [_registry_count()] * len(claimed), (
        f"{doc} says {claimed}, the registry carries "
        f"{_registry_count()} — update the docs with the behavior")
