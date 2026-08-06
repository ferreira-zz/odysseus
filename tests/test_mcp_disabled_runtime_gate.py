"""Regression tests for per-server MCP runtime denylisting."""

from pathlib import Path

from src.tool_security import qualified_mcp_disabled_tools


_AGENT_LOOP = Path("src/agent_loop.py")


def test_qualifies_per_server_disabled_mcp_tools_for_runtime_gate():
    disabled_map = {
        "slack-1": {"send-message", "list_channels"},
        "notion": {"API-post-page"},
    }

    assert qualified_mcp_disabled_tools(disabled_map) == {
        "mcp__slack-1__send-message",
        "mcp__slack-1__list_channels",
        "mcp__notion__API-post-page",
    }


def test_agent_loop_adds_qualified_mcp_names_to_runtime_disabled_tools():
    source = _AGENT_LOOP.read_text(encoding="utf-8")

    assert "disabled_tools.update(qualified_mcp_disabled_tools(_mcp_disabled_map))" in source
