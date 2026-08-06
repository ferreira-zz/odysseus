"""Regression guard for live stripping of dynamic MCP tool fences."""

from pathlib import Path


_RENDERER = Path("static/js/chatRenderer.js")


def test_live_exec_fence_regex_includes_dynamic_mcp_tool_pattern():
    source = _RENDERER.read_text(encoding="utf-8")

    assert "DYNAMIC_MCP_TOOL_TAG_PATTERN" in source
    assert "tagPatterns.push(DYNAMIC_MCP_TOOL_TAG_PATTERN)" in source
    assert "DYNAMIC_MCP_TOOL_TAG_RE.test(tag)" in source
    assert "Array.isArray(parsed)" in source
