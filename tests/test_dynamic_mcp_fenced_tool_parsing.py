"""Regression tests for dynamic MCP fenced tool calls."""

import sys
from unittest.mock import MagicMock


for mod in ["src.agent_tools", "src.tool_parsing", "src.tool_schemas", "src.tool_execution"]:
    sys.modules.pop(mod, None)
for mod in [
    "sqlalchemy",
    "sqlalchemy.orm",
    "sqlalchemy.ext",
    "sqlalchemy.ext.declarative",
    "sqlalchemy.ext.hybrid",
    "sqlalchemy.sql",
    "sqlalchemy.sql.expression",
    "src.database",
    "core.models",
    "core.database",
    "core.auth",
]:
    if mod not in sys.modules:
        sys.modules[mod] = MagicMock()

import src.agent_tools  # noqa: E402, F401
from src.tool_parsing import parse_tool_blocks  # noqa: E402


def test_dynamic_mcp_fence_preserves_case_sensitive_hyphenated_tool_name():
    blocks = parse_tool_blocks(
        '```mcp__390a2cf6__API-post-search\n'
        '{"query":"Projetos e Tarefas","page_size":10}\n'
        '```'
    )

    assert [(block.tool_type, block.content) for block in blocks] == [
        (
            "mcp__390a2cf6__API-post-search",
            '{"query":"Projetos e Tarefas","page_size":10}',
        )
    ]


def test_dynamic_mcp_empty_fence_is_a_no_argument_call():
    blocks = parse_tool_blocks('```mcp__server-1__list-things\n```')

    assert [(block.tool_type, block.content) for block in blocks] == [
        ("mcp__server-1__list-things", "")
    ]


def test_dynamic_mcp_fence_rejects_malformed_json_body():
    assert parse_tool_blocks('```mcp__server-1__list-things\n{bad json}\n```') == []


def test_dynamic_mcp_fence_rejects_non_object_json_body():
    assert parse_tool_blocks('```mcp__server-1__list-things\n[1, 2]\n```') == []
