"""后台模型能力的保存、权限投影和标准生成参数校验。"""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from yuxi.models.providers.service import _normalize_payload
from yuxi.models.openai_compat import normalize_openai_parameters
from yuxi.services import desktop_model_service


def payload(model):
    """提供只含测试连接信息的供应商。"""
    return {
        "provider_id": "company",
        "display_name": "Company",
        "base_url": "https://model.example/v1",
        "enabled_models": [{"id": "chat", "type": "chat", **model}],
    }


@pytest.mark.asyncio
async def test_persisted_capabilities_are_projected_only_for_authorized_models(monkeypatch):
    configured = {
        "context_length": 262144,
        "max_completion_tokens": 131072,
        "input_modalities": ["text", "image"],
        "reasoning_efforts": {"off": "none", "low": "provider-low", "high": "provider-high"},
    }
    model = _normalize_payload(payload(configured))["enabled_models"][0]
    provider = SimpleNamespace(
        provider_id="company", is_enabled=True, enabled_models=[model, {"id": "denied", "type": "chat"}]
    )
    monkeypatch.setattr(desktop_model_service, "get_all_model_providers", AsyncMock(return_value=[provider]))
    policy = AsyncMock(
        return_value={"managed": True, "allowed_models": ["company:chat"], "default_model": "company:chat"}
    )
    monkeypatch.setattr(desktop_model_service, "effective_policy", policy)
    catalog = await desktop_model_service.desktop_model_catalog(None, "member")
    assert catalog["models"] == [
        {
            "id": "company:chat",
            "name": "chat",
            "provider": "company",
            "contextWindow": 262144,
            "maxTokens": 131072,
            "input": ["text", "image"],
            "reasoningEfforts": configured["reasoning_efforts"],
        }
    ]
    provider.enabled_models[0]["reasoning_efforts"] = False
    assert (await desktop_model_service.desktop_model_catalog(None, "member"))["models"][0]["reasoningEfforts"] is False
    provider.enabled_models[0]["input_modalities"] = ["text", "audio", "image", "video"]
    assert (await desktop_model_service.desktop_model_catalog(None, "member"))["models"][0]["input"] == [
        "text",
        "image",
    ]


@pytest.mark.parametrize(
    "model",
    [
        {"context_length": 0},
        {"context_length": True},
        {"max_completion_tokens": -1},
        {"context_length": 100, "max_completion_tokens": 101},
        {"input_modalities": []},
        {"input_modalities": [{}]},
        {"reasoning_efforts": {}},
        {"reasoning_efforts": True},
        {"reasoning_efforts": {"unknown": "low"}},
        {"reasoning_efforts": {"high": ""}},
        {"reasoning_efforts": {"off": None}},
    ],
)
def test_invalid_model_capabilities_are_rejected_before_persistence(model):
    with pytest.raises(ValueError):
        _normalize_payload(payload(model))


def test_standard_and_vendor_parameters_are_distinct_and_validated():
    configured = {
        "request_parameters": {"temperature": 0.7, "max_completion_tokens": 4096},
        "request_body_overrides": {"thinking_token_budget": 2048, "chat_template_kwargs": {"enable_thinking": True}},
    }
    assert (
        _normalize_payload(payload(configured))["enabled_models"][0]["request_body_overrides"]
        == configured["request_body_overrides"]
    )
    for invalid in (
        {"max_tokens": 10, "max_completion_tokens": 10},
        {"temperature": 3},
        {"messages": []},
        {"max_tokens": True},
    ):
        with pytest.raises(ValueError):
            normalize_openai_parameters(invalid)
    for budget in (-2, True, "512"):
        with pytest.raises(ValueError):
            _normalize_payload(payload({"request_body_overrides": {"thinking_token_budget": budget}}))
    for field in ("request_parameters", "request_body_overrides"):
        with pytest.raises(ValueError, match="固定 reasoning_effort"):
            _normalize_payload(
                payload({"reasoning_efforts": {"off": None, "low": "low"}, field: {"reasoning_effort": "high"}})
            )
        with pytest.raises(ValueError, match="固定 reasoning_effort"):
            _normalize_payload(payload({"reasoning_efforts": False, field: {"reasoning_effort": "high"}}))
