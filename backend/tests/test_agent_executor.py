"""Agent tool dispatch facade invariants."""

from __future__ import annotations

import pytest

from app.agents import agent_executor, tool_specs


def test_registry_matches_static_tool_specs() -> None:
    assert agent_executor.verify_tool_registry() == {
        "declared_not_implemented": [],
        "implemented_not_declared": [],
    }


def test_tool_specs_reexport_keeps_mutable_identity() -> None:
    assert agent_executor.TOOL_SPECS is tool_specs.TOOL_SPECS


@pytest.mark.asyncio
async def test_unknown_tool_still_returns_structured_failure() -> None:
    result = await agent_executor.execute_tool(None, "not_a_real_tool", {})  # type: ignore[arg-type]

    assert result.ok is False
    assert result.data == {"error": "unknown_tool"}
