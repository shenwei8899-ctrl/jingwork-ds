"""真实 HTTP 路由组合本地目录和企业权限目录，保留本地检索行为。"""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI, HTTPException

from server.routers import external_kb_router as router


@pytest.fixture
def application(monkeypatch):
    """依赖覆盖只替换身份和会话，HTTP 继续经过生产路由与请求校验。"""
    user = SimpleNamespace(uid="current-user")
    db = object()
    app = FastAPI()
    app.include_router(router.external_kb, prefix="/api")
    app.dependency_overrides[router.get_required_user] = lambda: user
    app.dependency_overrides[router.get_db] = lambda: db
    knowledge = SimpleNamespace(
        get_databases_by_uid=AsyncMock(
            return_value=[SimpleNamespace(kb_id="local", name="Local", description=None, kb_type="milvus")]
        ),
        database_type_supports_documents=lambda _: True,
        retrieve=AsyncMock(return_value={"results": []}),
    )
    monkeypatch.setattr(router, "knowledge_base", knowledge)
    return SimpleNamespace(app=app, user=user, db=db, knowledge=knowledge)


@pytest.mark.asyncio
async def test_nonempty_local_catalog_merges_enterprise_entries_using_the_database_session(application, monkeypatch):
    enterprise = [
        {
            "kb_id": "mcp:managed:allowed",
            "name": "Enterprise",
            "description": "",
            "supports_documents": False,
            "kb_type": "enterprise_mcp",
        }
    ]
    catalog = AsyncMock(return_value=enterprise)
    monkeypatch.setattr(router, "enterprise_knowledge_catalog", catalog)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=application.app), base_url="http://test") as client:
        response = await client.get("/api/knowledge/databases/external")
    assert response.status_code == 200
    assert [row["kb_id"] for row in response.json()["databases"]] == ["local", "mcp:managed:allowed"]
    catalog.assert_awaited_once_with(application.db, application.user)


@pytest.mark.asyncio
async def test_http_retrieval_dispatches_to_current_enterprise_identity(application, monkeypatch):
    retrieve = AsyncMock(return_value={"content": [{"type": "text", "text": "source reference"}]})
    monkeypatch.setattr(router, "retrieve_enterprise_knowledge", retrieve)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=application.app), base_url="http://test") as client:
        response = await client.post(
            "/api/knowledge/databases/external/mcp%3Amanaged%3Aallowed/retrieve", json={"query": "question"}
        )
        unsupported = await client.post(
            "/api/knowledge/databases/external/mcp%3Amanaged%3Aallowed/retrieve",
            json={"query": "question", "options": {"unknown": True}},
        )
    assert response.status_code == 200 and response.json()["content"][0]["text"] == "source reference"
    assert unsupported.status_code == 400
    retrieve.assert_awaited_once_with(application.db, application.user, "mcp:managed:allowed", "question")
    application.knowledge.retrieve.assert_not_awaited()


@pytest.mark.asyncio
async def test_enterprise_failure_remains_an_http_error(application, monkeypatch):
    monkeypatch.setattr(router, "enterprise_knowledge_catalog", AsyncMock(side_effect=HTTPException(502, "目录不可用")))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=application.app), base_url="http://test") as client:
        response = await client.get("/api/knowledge/databases/external")
    assert response.status_code == 502
    assert "databases" not in response.json()
