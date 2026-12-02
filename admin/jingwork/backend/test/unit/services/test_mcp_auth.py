"""MCP 用户 Key 隔离、轮换与管理员请求头所有权。"""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from yuxi.services import enterprise_resources, iam_service, mcp_auth


@pytest.mark.asyncio
async def test_user_keys_are_resolved_without_global_authorization_and_never_persisted(monkeypatch):
    config = iam_service.IAMConfig(
        enabled=True,
        base_url="https://identity.example/iam/v1",
        tenant_id="11111111-1111-4111-8111-111111111111",
        service_key="fixture",
        knowledge_authorization="",
    )
    users = [SimpleNamespace(uid="iam_" + digit * 32) for digit in ("2", "3")]
    key = "aimkey_" + "a" * 64

    async def read(_config, method, path, *, json_body):
        assert method == "POST" and path == "/user-keys/default/read"
        return {"user_id": json_body["user_id"], "tenant_id": config.tenant_id, "is_default": True, "key": key}

    monkeypatch.setattr(mcp_auth, "get_iam_config", lambda: config)
    monkeypatch.setattr(iam_service, "iam_request", read)
    stored = {"headers": {"authorization": "Bearer administrator", "x-LINKER-api-KEY": "old-static", "Other": "kept"}}
    first = await mcp_auth.mcp_config_for_user(stored, users[0])
    key = "aimkey_" + "b" * 64
    second = await mcp_auth.mcp_config_for_user(stored, users[1])
    rotated = await mcp_auth.mcp_config_for_user(stored, users[0])
    assert first["headers"] == {
        "authorization": "Bearer administrator",
        "Other": "kept",
        "X-Linker-Api-Key": "aimkey_" + "a" * 64,
    }
    assert second == rotated
    assert second["headers"]["X-Linker-Api-Key"] == key
    assert stored["headers"]["x-LINKER-api-KEY"] == "old-static"
    assert "X-Linker-Api-Key" not in stored["headers"]
    assert mcp_auth.administrator_mcp_headers(stored["headers"]) == {
        "authorization": "Bearer administrator",
        "Other": "kept",
    }


@pytest.mark.asyncio
async def test_missing_default_key_stops_before_outgoing_connection(monkeypatch):
    failure = HTTPException(503, {"code": "iam_default_key_unavailable"})
    monkeypatch.setattr(mcp_auth, "read_user_default_api_key", AsyncMock(side_effect=failure))
    monkeypatch.setattr(
        enterprise_resources, "get_enabled_mcp_server_config", AsyncMock(return_value={"transport": "sse"})
    )

    def forbidden(_):
        pytest.fail("missing key must prevent MCP network request")

    monkeypatch.setattr(enterprise_resources, "MultiServerMCPClient", forbidden)
    with pytest.raises(HTTPException) as error:
        await enterprise_resources.enterprise_mcp_request(None, "fixture", None, {}, SimpleNamespace(uid="fixture"))
    assert error.value is failure
