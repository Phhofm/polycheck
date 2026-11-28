"""Protocol-level MCP roundtrip test — the conformance proof.

The handler tests call ``_handle_*`` functions directly; this module
drives the REAL ``build_server()`` through an in-memory client session,
exercising the same wire path a host uses: initialize → list_tools →
call_tool. A handler bug is a unit failure; only this test catches a
protocol-layer regression (wrong schema, unserializable result, broken
dispatch).
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from polycheck import mcp_server

pytest.importorskip("mcp")

from mcp.shared.memory import (  # noqa: E402
    create_connected_server_and_client_session,
)


@pytest.mark.anyio
async def test_roundtrip_lists_three_tools(tmp_path: Path):
    server = mcp_server.build_server()
    async with create_connected_server_and_client_session(server) as client:
        result = await client.list_tools()

    names = [t.name for t in result.tools]
    assert names == ["polycheck.run", "polycheck.audit_run", "polycheck.doctor"]
    for t in result.tools:
        assert t.inputSchema.get("type") == "object"


@pytest.mark.anyio
async def test_roundtrip_doctor_returns_payload(tmp_path: Path, monkeypatch):
    from polycheck.finding import Category
    from polycheck.registry import ToolRegistry
    from polycheck.tools.base import Tool

    class _Installed(Tool):
        name = "stub-ok"
        category = Category.LINT
        languages: list[str] = []
        universal = True

        def is_applicable(self, repo):
            return True

        def is_installed(self):
            return True

        def run(self, repo):
            return []

    reg = ToolRegistry()
    reg.register(_Installed)
    monkeypatch.setattr(mcp_server, "default_registry", reg)

    server = mcp_server.build_server()
    async with create_connected_server_and_client_session(server) as client:
        result = await client.call_tool(
            "polycheck.doctor", {"repo": str(tmp_path)}
        )

    payload = json.loads(result.content[0].text)
    assert payload["summary"]["installed"] == 1
    assert payload["profile_plan"]["deep"]["applicable"] == 1
