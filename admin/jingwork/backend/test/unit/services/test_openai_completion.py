"""Chat Completions 传递选项、工具与推理，限制输出且保持标准响应字段。"""

from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage

from yuxi.models import chat, managed
from yuxi.models.providers.cache import ModelInfo
from yuxi.services.openai_completion import completion_message, completion_parameters, completion_usage


def test_response_projection_separates_text_reasoning_tools_and_usage():
    message = AIMessage(
        content=[{"type": "reasoning", "reasoning": "thinking"}, {"type": "text", "text": "answer"}],
        additional_kwargs={"reasoning": "thinking"},
    )
    assert completion_message(message) == {"role": "assistant", "content": "answer", "reasoning": "thinking"}
    fragment = AIMessageChunk(content="", tool_call_chunks=[{"name": None, "id": None, "args": '"city"', "index": 0}])
    assert completion_message(fragment, stream=True)["tool_calls"] == [
        {"index": 0, "type": "function", "function": {"arguments": '"city"'}}
    ]
    assert completion_usage(
        {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15, "output_token_details": {"reasoning": 3}}
    )["completion_tokens_details"] == {"reasoning_tokens": 3}
    assert completion_usage(None) is None


def test_request_parameters_are_not_dropped_or_allowed_to_override_configuration():
    body = {
        "messages": [{"role": "user", "content": "hello"}],
        "temperature": 0,
        "max_completion_tokens": 100,
        "reasoning_effort": "provider-high",
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    assert completion_parameters(body) == {
        "temperature": 0,
        "max_completion_tokens": 100,
        "reasoning_effort": "provider-high",
    }
    for extra in (
        {"base_url": "https://attacker.example"},
        {"messages": []},
        {"temperature": 3},
        {"n": 2},
        {"stream_options": {"include_usage": "true"}},
    ):
        with pytest.raises(HTTPException) as error:
            completion_parameters({**body, **extra})
        assert error.value.status_code == 422
    # Older Desktop pi-ai profiles send store=false even when persistence is not offered.
    assert (
        completion_parameters(
            {
                "model": "company:chat",
                "messages": [{"role": "user", "content": "hi"}],
                "stream": True,
                "stream_options": {"include_usage": True},
                "store": False,
            }
        )
        == {}
    )
    with pytest.raises(HTTPException):
        completion_parameters({**body, "store": True})


def test_custom_provider_preserves_reasoning_headers_defaults_and_model_limit(monkeypatch):
    info = ModelInfo(
        provider_id="custom",
        model_id="chat",
        model_type="chat",
        display_name="Chat",
        api_key="fixture",
        base_url="https://model.example/v1",
        provider_type="openai",
        headers={"x-company": "fixture"},
        request_parameters={"temperature": 0.5},
        max_output_tokens=100,
        reasoning_efforts={"high": "provider-high"},
    )
    monkeypatch.setattr(chat.model_cache, "get_model_info", lambda _: info)
    model = chat.load_chat_model("custom:chat", managed=False, max_tokens=200, reasoning_effort="provider-high")
    assert model.max_tokens == 100
    assert model.temperature == 0.5
    assert model.default_headers["x-company"] == "fixture"
    result = model._create_chat_result(
        {
            "model": "chat",
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": "answer", "reasoning": "trace"},
                    "finish_reason": "length",
                }
            ],
        }
    )
    message = result.generations[0].message
    assert completion_message(message)["reasoning"] == "trace"
    wire = model._get_request_payload([HumanMessage(content="hi"), message])["messages"][-1]
    assert wire["reasoning"] == "trace" and wire["content"] == "answer"
    with pytest.raises(ValueError, match="推理等级"):
        chat.load_chat_model("custom:chat", managed=False, reasoning_effort="removed-level")


@pytest.mark.asyncio
@pytest.mark.parametrize("requested,expected", [(100, 100), (10000, 4096)])
async def test_managed_output_respects_smaller_request_and_never_exceeds_policy(monkeypatch, requested, expected):
    monkeypatch.setattr(managed.model_cache, "get_model_info", lambda _: None)
    monkeypatch.setattr(managed, "reserve_call", AsyncMock(return_value=("fixture-call", "custom:chat", 4096)))
    constructed = []

    def load(*args, **kwargs):
        constructed.append(kwargs)
        return SimpleNamespace()

    monkeypatch.setattr(chat, "load_chat_model", load)
    model = managed.ManagedChatModel(
        model_spec="custom:chat", uid="user", model_kwargs={"max_completion_tokens": requested}
    )
    await model._prepare([HumanMessage(content="hi")], {})
    assert constructed[0]["max_tokens"] == expected
    assert "max_completion_tokens" not in constructed[0]


def test_selected_reasoning_wire_value_overrides_legacy_extension_defaults(monkeypatch):
    info = ModelInfo(
        provider_id="custom",
        model_id="chat",
        model_type="chat",
        display_name="Chat",
        api_key="fixture",
        base_url="https://model.example/v1",
        provider_type="openai",
        reasoning_efforts={"off": None, "low": "provider-low"},
        request_body_overrides={"reasoning_effort": "legacy-high"},
    )
    monkeypatch.setattr(chat.model_cache, "get_model_info", lambda _: info)
    model = chat.load_chat_model("custom:chat", managed=False, reasoning_effort="provider-low")
    wire = model._get_request_payload([HumanMessage(content="hi")])
    assert wire["reasoning_effort"] == "provider-low"
    assert "reasoning_effort" not in wire.get("extra_body", {})
    info = replace(info, request_body_overrides={})
    model = chat.load_chat_model("custom:chat", managed=False)
    wire = model._get_request_payload([HumanMessage(content="hi")])
    assert "reasoning_effort" not in wire
    assert "reasoning_effort" not in wire.get("extra_body", {})
