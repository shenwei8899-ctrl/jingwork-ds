"""默认 Key 的身份隔离、协议和错误处理。"""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import HTTPException
from yuxi.services import iam_service as iam

pytestmark = [pytest.mark.asyncio, pytest.mark.unit]
USER_ID = "22222222-2222-4222-8222-222222222222"
TENANT_ID = "11111111-1111-4111-8111-111111111111"
KEY = "aimkey_" + "a" * 64


@pytest.fixture
def config():
    return iam.IAMConfig(
        enabled=True,
        base_url="https://identity.example/iam/v1",
        tenant_id=TENANT_ID,
        service_key="service-fixture",
        knowledge_authorization="mcp-fixture",
    )


async def test_reads_only_authenticated_user_and_validates_response(config, monkeypatch):
    request = AsyncMock(return_value={"user_id": USER_ID, "tenant_id": TENANT_ID, "key": KEY, "is_default": True})
    monkeypatch.setattr(iam, "iam_request", request)
    result = await iam.read_user_default_key(SimpleNamespace(uid="iam_" + USER_ID.replace("-", "")), config)
    assert result == {"key": KEY, "authorization": "mcp-fixture"}
    request.assert_awaited_once_with(config, "POST", "/user-keys/default/read", json_body={"user_id": USER_ID})
    for fields in ({"user_id": TENANT_ID}, {"tenant_id": USER_ID}, {"key": "yxkey_wrong"}, {"is_default": False}):
        request.return_value = {"user_id": USER_ID, "tenant_id": TENANT_ID, "key": KEY, "is_default": True, **fields}
        with pytest.raises(HTTPException) as error:
            await iam.read_user_default_key(SimpleNamespace(uid="iam_" + USER_ID.replace("-", "")), config)
        assert error.value.detail["code"] == "iam_invalid_response"
        assert KEY not in str(error.value.detail)


@pytest.mark.parametrize("uid", ["personal-user", "iam_invalid"])
async def test_rejects_non_iam_identity_before_read(config, monkeypatch, uid):
    request = AsyncMock()
    monkeypatch.setattr(iam, "iam_request", request)
    with pytest.raises(HTTPException) as error:
        await iam.read_user_default_key(SimpleNamespace(uid=uid), config)
    assert error.value.status_code == 403
    request.assert_not_awaited()


async def test_reports_missing_mcp_deployment_configuration_without_reading_key(config, monkeypatch):
    config.knowledge_authorization = iam.SecretStr("")
    request = AsyncMock()
    monkeypatch.setattr(iam, "iam_request", request)
    with pytest.raises(HTTPException) as error:
        await iam.read_user_default_key(SimpleNamespace(uid="iam_" + USER_ID.replace("-", "")), config)
    assert error.value.status_code == 503
    assert error.value.detail["code"] == "iam_knowledge_unconfigured"
    request.assert_not_awaited()


@pytest.mark.parametrize("status", [200, 403, 429, 500])
async def test_default_read_uses_json_and_service_auth_without_leaking_failures(config, monkeypatch, status):
    def respond(request):
        assert request.url.path == "/iam/v1/user-keys/default/read"
        assert request.headers["X-Service-Key"] == "service-fixture"
        assert request.headers["Content-Type"] == "application/json"
        assert request.content == b'{"user_id":"' + USER_ID.encode() + b'"}'
        return httpx.Response(status, json={"code": 0, "data": {"key": KEY}})

    factory = httpx.AsyncClient
    monkeypatch.setattr(
        iam.httpx, "AsyncClient", lambda **kwargs: factory(transport=httpx.MockTransport(respond), **kwargs)
    )
    if status == 200:
        assert await iam.iam_request(config, "POST", "/user-keys/default/read", json_body={"user_id": USER_ID}) == {
            "key": KEY
        }
    else:
        with pytest.raises(HTTPException) as error:
            await iam.iam_request(config, "POST", "/user-keys/default/read", json_body={"user_id": USER_ID})
        assert error.value.status_code == {403: 403, 429: 429, 500: 503}[status]
        assert KEY not in str(error.value.detail)
