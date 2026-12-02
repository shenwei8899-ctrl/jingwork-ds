"""API startup/readiness 组件与补偿清理测试。"""

from __future__ import annotations

import pytest
import httpx
from fastapi import FastAPI
from yuxi.services import iam_service as iam

from server.utils import lifespan as lifespan_module

pytestmark = [pytest.mark.asyncio, pytest.mark.unit]


async def test_optional_startup_component_failure_is_structured_without_raw_message() -> None:
    app = FastAPI()
    app.state.startup_components = {}

    async def fail() -> None:
        raise RuntimeError("database-password-must-not-leak")

    await lifespan_module._initialize_startup_component(
        app,
        name="builtin_mcp_servers",
        required=False,
        operation=fail,
    )

    assert app.state.startup_components == {
        "builtin_mcp_servers": {"status": "error", "required": False, "code": "RuntimeError"}
    }
    assert "password" not in str(app.state.startup_components)


async def test_invalid_security_secrets_fail_before_database_startup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("API_KEY_DERIVATION_SECRET", raising=False)

    def forbidden_initialize() -> None:
        raise AssertionError("database startup must not begin")

    monkeypatch.setattr(lifespan_module.pg_manager, "initialize", forbidden_initialize)
    app = FastAPI()

    with pytest.raises(
        lifespan_module.RequiredStartupComponentError,
        match="component=security_secrets, type=ValueError",
    ):
        await lifespan_module._startup(app)

    assert app.state.startup_components == {
        "iam_configuration": {"status": "ok", "required": True},
        "iam_http_client": {"status": "ok", "required": True},
        "security_secrets": {"status": "error", "required": True, "code": "ValueError"},
    }


async def test_api_startup_validates_full_schema_without_running_ddl(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[object] = []
    monkeypatch.setenv("API_KEY_DERIVATION_SECRET", "schema-test-api-secret-at-least-thirty-two-characters")
    monkeypatch.setenv("JWT_SECRET_KEY", "schema-test-jwt-secret-at-least-thirty-two-characters")
    monkeypatch.setenv("SANDBOX_PROVISIONER_TOKEN", "schema-test-sandbox-token-at-least-thirty-two-characters")
    monkeypatch.setattr(lifespan_module.pg_manager, "initialize", lambda: calls.append("initialize"))

    async def require_current_schema() -> None:
        calls.append("require_current_schema")
        raise RuntimeError("stop after schema assertion")

    monkeypatch.setattr(lifespan_module.pg_manager, "require_current_schema", require_current_schema)

    with pytest.raises(RuntimeError, match="stop after schema assertion"):
        await lifespan_module._startup(FastAPI())

    assert calls == ["initialize", "require_current_schema"]


async def test_required_startup_component_failure_still_releases_every_runtime_component(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    released: list[str] = []

    async def fail_startup(app: FastAPI) -> None:
        async def fail() -> None:
            raise RuntimeError("database-password-must-not-leak")

        await lifespan_module._initialize_startup_component(
            app,
            name="default_agents",
            required=True,
            operation=fail,
        )

    async def record_shutdown(name: str, operation) -> None:
        del operation
        released.append(name)

    monkeypatch.setattr(lifespan_module, "_startup", fail_startup)
    monkeypatch.setattr(lifespan_module, "_shutdown_component", record_shutdown)

    app = FastAPI()
    with pytest.raises(
        lifespan_module.RequiredStartupComponentError,
        match="component=default_agents, type=RuntimeError",
    ) as exc_info:
        async with lifespan_module.lifespan(app):
            raise AssertionError("startup failure must prevent yield")

    assert app.state.startup_components == {
        "default_agents": {"status": "error", "required": True, "code": "RuntimeError"}
    }
    assert "password" not in str(exc_info.value)
    assert released == ["sandbox_provider", "iam_http_client", "queue_clients", "neo4j", "postgres"]


@pytest.mark.parametrize("startup_fails", [False, True])
async def test_api_lifespan_closes_iam_pool_and_allows_next_lifespan(
    monkeypatch: pytest.MonkeyPatch, startup_fails: bool
) -> None:
    clients = []
    client_type = httpx.AsyncClient

    def create_client(**kwargs):
        client = client_type(transport=httpx.MockTransport(lambda _: httpx.Response(200)), **kwargs)
        clients.append(client)
        return client

    async def fail_startup(app: FastAPI) -> None:
        app.state.iam_http_client = iam.initialize_iam_http_client(iam.IAMConfig(enabled=True))
        if startup_fails:
            raise RuntimeError("startup failed after IAM allocation")

    async def no_operation() -> None:
        pass

    monkeypatch.setattr(iam.httpx, "AsyncClient", create_client)
    monkeypatch.setattr(lifespan_module, "_startup", fail_startup)
    monkeypatch.setattr(lifespan_module, "shutdown_sandbox_provider", no_operation)
    monkeypatch.setattr(lifespan_module, "close_queue_clients", no_operation)
    monkeypatch.setattr(lifespan_module, "_close_neo4j_connection", no_operation)
    monkeypatch.setattr(lifespan_module.pg_manager, "close", no_operation)
    for _ in range(2):
        if startup_fails:
            with pytest.raises(RuntimeError, match="startup failed after IAM allocation"):
                async with lifespan_module.lifespan(FastAPI()):
                    raise AssertionError("startup failure must prevent yield")
        else:
            async with lifespan_module.lifespan(FastAPI()):
                assert not clients[-1].is_closed
        assert clients[-1].is_closed
    assert len(clients) == 2


async def test_rejected_duplicate_lifespan_does_not_close_existing_iam_pool(monkeypatch: pytest.MonkeyPatch) -> None:
    client_type = httpx.AsyncClient

    def create_client(**kwargs):
        return client_type(transport=httpx.MockTransport(lambda _: httpx.Response(200)), **kwargs)

    async def initialize(app: FastAPI) -> None:
        app.state.iam_http_client = iam.initialize_iam_http_client(iam.IAMConfig(enabled=True))

    async def no_operation() -> None:
        pass

    monkeypatch.setattr(iam.httpx, "AsyncClient", create_client)
    monkeypatch.setattr(lifespan_module, "_startup", initialize)
    monkeypatch.setattr(lifespan_module, "shutdown_sandbox_provider", no_operation)
    monkeypatch.setattr(lifespan_module, "close_queue_clients", no_operation)
    monkeypatch.setattr(lifespan_module, "_close_neo4j_connection", no_operation)
    monkeypatch.setattr(lifespan_module.pg_manager, "close", no_operation)
    app = FastAPI()
    async with lifespan_module.lifespan(app):
        with pytest.raises(RuntimeError, match="already initialized"):
            async with lifespan_module.lifespan(FastAPI()):
                raise AssertionError("duplicate initialization must prevent yield")
        assert not app.state.iam_http_client.is_closed
    assert app.state.iam_http_client.is_closed
