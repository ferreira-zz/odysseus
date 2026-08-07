"""Regression tests for native tools on the ChatGPT Subscription provider."""

import json

import pytest

from src import llm_core
from src.chatgpt_subscription import build_responses_input


def _chat_completion_tool(name="manage_skills"):
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": "Load an installed skill.",
            "parameters": {
                "type": "object",
                "properties": {"action": {"type": "string"}},
                "required": ["action"],
            },
        },
    }


def test_chatgpt_subscription_payload_converts_function_tools_for_responses_api():
    payload = llm_core._build_chatgpt_responses_payload(
        "gpt-5.6-sol",
        [{"role": "user", "content": "Load task-intake-delegation"}],
        temperature=1.0,
        max_tokens=0,
        tools=[_chat_completion_tool()],
    )

    assert payload["tools"] == [
        {
            "type": "function",
            "name": "manage_skills",
            "description": "Load an installed skill.",
            "parameters": {
                "type": "object",
                "properties": {"action": {"type": "string"}},
                "required": ["action"],
            },
        }
    ]


def test_responses_input_preserves_function_call_and_function_output_items():
    items = build_responses_input([
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [{
                "id": "call_123",
                "type": "function",
                "function": {
                    "name": "manage_skills",
                    "arguments": '{"action":"view","name":"task-intake-delegation"}',
                },
            }],
        },
        {
            "role": "tool",
            "tool_call_id": "call_123",
            "content": '{"name":"task-intake-delegation","procedure":["triage"]}',
        },
    ])

    assert items == [
        {
            "type": "function_call",
            "call_id": "call_123",
            "name": "manage_skills",
            "arguments": '{"action":"view","name":"task-intake-delegation"}',
        },
        {
            "type": "function_call_output",
            "call_id": "call_123",
            "output": '{"name":"task-intake-delegation","procedure":["triage"]}',
        },
    ]


def test_chatgpt_responses_tool_accumulator_reconstructs_streamed_call():
    acc = llm_core._ChatGPTResponsesToolAccumulator()

    acc.consume({
        "type": "response.output_item.added",
        "output_index": 0,
        "item": {
            "type": "function_call",
            "id": "fc_123",
            "call_id": "call_123",
            "name": "manage_skills",
            "arguments": "",
        },
    })
    delta_event = acc.consume({
        "type": "response.function_call_arguments.delta",
        "output_index": 0,
        "item_id": "fc_123",
        "delta": '{"action":"view"}',
    })
    acc.consume({
        "type": "response.function_call_arguments.done",
        "output_index": 0,
        "item_id": "fc_123",
        "arguments": '{"action":"view"}',
    })

    assert delta_event == {
        "type": "tool_call_delta",
        "index": 0,
        "name": "manage_skills",
        "arg_delta": '{"action":"view"}',
    }
    assert acc.calls() == [{
        "id": "call_123",
        "name": "manage_skills",
        "arguments": '{"action":"view"}',
    }]


class _FakeStreamResponse:
    status_code = 200

    def __init__(self, events):
        self._events = events

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False

    async def aiter_lines(self):
        for event in self._events:
            yield "data: " + json.dumps(event)


class _FakeHttpClient:
    def __init__(self, events):
        self.events = events
        self.payload = None

    def stream(self, _method, _url, *, json=None, **_kwargs):
        self.payload = json
        return _FakeStreamResponse(self.events)


def test_chatgpt_subscription_provider_forces_native_tools_for_existing_endpoints():
    assert llm_core._provider_forces_native_tools(
        "https://chatgpt.com/backend-api/codex/responses"
    ) is True


@pytest.mark.asyncio
async def test_chatgpt_subscription_stream_emits_native_tool_calls(monkeypatch):
    events = [
        {
            "type": "response.output_item.added",
            "output_index": 0,
            "item": {
                "type": "function_call",
                "id": "fc_123",
                "call_id": "call_123",
                "name": "manage_skills",
                "arguments": "",
            },
        },
        {
            "type": "response.function_call_arguments.delta",
            "output_index": 0,
            "item_id": "fc_123",
            "delta": '{"action":"view"}',
        },
        {
            "type": "response.function_call_arguments.done",
            "output_index": 0,
            "item_id": "fc_123",
            "arguments": '{"action":"view"}',
        },
        {"type": "response.completed", "response": {"usage": {}}},
    ]
    client = _FakeHttpClient(events)
    monkeypatch.setattr(llm_core, "_get_http_client", lambda: client)

    chunks = [chunk async for chunk in llm_core._stream_llm_inner(
        "https://chatgpt.com/backend-api/codex/responses",
        "gpt-5.6-sol",
        [{"role": "user", "content": "Load the skill"}],
        tools=[_chat_completion_tool()],
    )]

    assert client.payload["tools"][0]["name"] == "manage_skills"
    decoded = [
        json.loads(chunk.split("data: ", 1)[1])
        for chunk in chunks
        if chunk.startswith("data: {")
    ]
    assert {
        "type": "tool_calls",
        "calls": [{
            "id": "call_123",
            "name": "manage_skills",
            "arguments": '{"action":"view"}',
        }],
    } in decoded
