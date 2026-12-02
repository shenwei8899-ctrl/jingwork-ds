"""用户默认模型 Key 逐请求读取，隔离身份且拒绝共享凭据回退。"""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import HTTPException
from langchain_core.messages import HumanMessage

from yuxi.models import chat, managed
from yuxi.models.providers.cache import ModelInfo
from yuxi.models.providers.service import _normalize_payload, check_credential_status
from yuxi.services import model_auth


def model_info(**values):
    """配置供应商共享 Key 与动态来源，便于发现错误的回退。"""
    return ModelInfo(
        provider_id="company",
        model_id="chat",
        model_type="chat",
        display_name="Company",
        api_key="shared-provider-fixture",
        base_url="https://models.example/v1",
        provider_type="openai",
        extra={"chat_api_key_source": "user_default"},
        headers={"aUtHoRiZaTiOn": "Bearer stale-fixture"},
        **values,
    )


@pytest.mark.asyncio
async def test_two_users_send_their_own_bearer_key_and_rotation_is_read_again(monkeypatch):
    info = model_info()
    monkeypatch.setattr(chat.model_cache, "get_model_info", lambda _: info)
    monkeypatch.setattr(managed, "reserve_call", AsyncMock(return_value=("call", info.spec, 64)))
    monkeypatch.setattr(managed, "settle_call", AsyncMock())
    users = {}
    for uid in ("user-a", "user-b"):
        users[uid] = SimpleNamespace(uid=uid, is_deleted=0, is_login_locked=lambda: False)
    monkeypatch.setattr(model_auth.UserRepository, "get_by_uid", AsyncMock(side_effect=lambda uid: users[uid]))
    keys = {"user-a": "default-user-a-fixture", "user-b": "default-user-b-fixture"}
    read_key = AsyncMock(side_effect=lambda user, config: keys[user.uid])
    monkeypatch.setattr(model_auth, "read_user_default_api_key", read_key)
    monkeypatch.setattr(model_auth, "get_iam_config", lambda: SimpleNamespace())
    headers = []

    def respond(request):
        headers.append(request.headers["Authorization"])
        return httpx.Response(
            200,
            json={
                "id": "chat-test",
                "object": "chat.completion",
                "created": 0,
                "model": "chat",
                "choices": [{"index": 0, "message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
            },
        )

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        for uid in ("user-a", "user-b", "user-a"):
            if len(headers) == 2:
                keys["user-a"] = "rotated-user-a-fixture"
            owner = managed.ManagedChatModel(model_spec=info.spec, uid=uid, model_kwargs={"http_client": client})
            _, model = await owner._prepare([HumanMessage(content="hi")], {})
            assert model.invoke("hi").text == "ok"
    assert headers == [
        "Bearer default-user-a-fixture",
        "Bearer default-user-b-fixture",
        "Bearer rotated-user-a-fixture",
    ]
    assert read_key.await_count == 3
    assert info.api_key == "shared-provider-fixture"


@pytest.mark.asyncio
async def test_default_key_denial_releases_reservation_without_provider_fallback(monkeypatch):
    info = model_info()
    monkeypatch.setattr(chat.model_cache, "get_model_info", lambda _: info)
    monkeypatch.setattr(managed, "reserve_call", AsyncMock(return_value=("call", info.spec, 64)))
    settle = AsyncMock()
    monkeypatch.setattr(managed, "settle_call", settle)
    monkeypatch.setattr(
        model_auth.UserRepository,
        "get_by_uid",
        AsyncMock(return_value=SimpleNamespace(uid="user", is_deleted=0, is_login_locked=lambda: False)),
    )
    monkeypatch.setattr(
        model_auth, "read_user_default_api_key", AsyncMock(side_effect=HTTPException(403, "默认 Key 不可用"))
    )
    owner = managed.ManagedChatModel(model_spec=info.spec, uid="user")
    with pytest.raises(HTTPException) as caught:
        await owner._prepare([HumanMessage(content="hi")], {})
    assert caught.value.status_code == 403
    settle.assert_awaited_once_with("call", {"input_tokens": 0, "output_tokens": 0})
    with pytest.raises(ValueError, match="已认证账号"):
        chat.load_chat_model(info.spec, managed=False)


@pytest.mark.asyncio
async def test_provider_source_does_not_read_user_default_key(monkeypatch):
    read = AsyncMock()
    monkeypatch.setattr(model_auth.UserRepository, "get_by_uid", read)
    assert await model_auth.user_chat_api_key({}, "user") is None
    read.assert_not_awaited()


@pytest.mark.parametrize(
    "source,protocol", [("other", "openai"), ("user_default", "anthropic"), ("user_default", "gemini")]
)
def test_invalid_source_or_protocol_is_rejected(source, protocol):
    with pytest.raises(ValueError, match="Key"):
        _normalize_payload(
            {
                "provider_id": "company",
                "display_name": "Company",
                "base_url": "https://models.example/v1",
                "provider_type": protocol,
                "extra_json": {"chat_api_key_source": source},
            }
        )


def test_default_user_source_does_not_require_shared_chat_key():
    assert (
        check_credential_status(SimpleNamespace(is_enabled=True, extra_json={"chat_api_key_source": "user_default"}))
        == "ok"
    )


@pytest.mark.asyncio
async def test_models_directory_uses_admin_default_key_without_changing_provider(monkeypatch):
    from pydantic import SecretStr
    from yuxi.models.providers import service

    provider = SimpleNamespace(
        provider_id="company",
        api_key="shared-fixture",
        api_key_env=None,
        base_url="https://models.example/v1",
        models_endpoint="/models",
        capabilities=["chat"],
        headers_json={"AUTHORIZATION": "Bearer stale-fixture"},
        extra_json={"chat_api_key_source": "user_default"},
    )
    read = AsyncMock(return_value=SecretStr("admin-default-fixture"))
    monkeypatch.setattr(model_auth, "user_chat_api_key", read)
    observed = []

    def respond(request):
        observed.append(request.headers["Authorization"])
        return httpx.Response(200, json={"data": [{"id": "chat"}]})

    factory = httpx.AsyncClient
    monkeypatch.setattr(
        service.httpx, "AsyncClient", lambda **kwargs: factory(transport=httpx.MockTransport(respond), **kwargs)
    )
    models = await service.fetch_remote_models(provider, uid="current-admin")
    assert models[0]["id"] == "chat"
    assert observed == ["Bearer admin-default-fixture"]
    read.assert_awaited_once_with(provider.extra_json, "current-admin")
    assert provider.api_key == "shared-fixture"


def test_shared_chat_key_is_omitted_from_user_default_model_cache(monkeypatch):
    from yuxi.models.providers.cache import ModelCache
    from yuxi.storage.postgres.models_business import ModelProvider

    cache = ModelCache()
    stored = {}
    monkeypatch.setattr(cache, "_save_cache", lambda value: stored.update(value))
    provider = ModelProvider(
        provider_id="company",
        display_name="Company",
        provider_type="openai",
        is_enabled=True,
        api_key="shared-fixture",
        base_url="https://models.example/v1",
        headers_json={},
        extra_json={"chat_api_key_source": "user_default"},
        enabled_models=[{"id": "chat", "type": "chat"}],
    )
    cache.rebuild([provider])
    assert stored["company:chat"].api_key == ""
    assert "default-user" not in str(stored["company:chat"].to_dict())


@pytest.mark.asyncio
async def test_cancelling_default_key_read_releases_pre_dispatch_reservation(monkeypatch):
    from asyncio import CancelledError

    info = model_info()
    monkeypatch.setattr(managed.model_cache, "get_model_info", lambda _: info)
    monkeypatch.setattr(managed, "reserve_call", AsyncMock(return_value=("cancelled-call", info.spec, 64)))
    settle = AsyncMock()
    monkeypatch.setattr(managed, "settle_call", settle)
    monkeypatch.setattr(managed, "user_chat_api_key", AsyncMock(side_effect=CancelledError()))
    owner = managed.ManagedChatModel(model_spec=info.spec, uid="user")
    with pytest.raises(CancelledError):
        await owner._prepare([HumanMessage(content="hi")], {})
    settle.assert_awaited_once_with("cancelled-call", {"input_tokens": 0, "output_tokens": 0})
