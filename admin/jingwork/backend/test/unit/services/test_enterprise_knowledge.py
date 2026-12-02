"""企业知识库选择与检索复用当前用户权限，不依赖客户端固定连接。"""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from yuxi.services import enterprise_knowledge as service


@pytest.fixture
def peer(monkeypatch):
    """按用户返回不同的协议目录，保存调用以断言来源和权限。"""
    servers = [SimpleNamespace(slug="managed", enabled=1, transport="streamable_http", tags=["knowledge"])]
    monkeypatch.setattr(service, "get_all_mcp_servers", AsyncMock(return_value=servers))
    visible = {"alice": [{"kb_id": "shared", "name": "共享知识", "description": None}], "bob": []}
    names = ["know_read_get_databases_accessible", "know_read_create_databases_query"]

    async def request(_db, slug, tool, arguments, user):
        assert slug == "managed"
        if tool is None:
            return {"tools": [{"name": name} for name in names]}
        if tool == "know_read_get_databases_accessible":
            return {
                "content": [
                    {
                        "type": "text",
                        "text": "Get Accessible Databases（原始 JSON）：\n"
                        + json.dumps({"databases": visible[user.uid]}),
                    }
                ]
            }
        return {"content": [{"type": "text", "text": "retrieved reference"}]}

    calls = AsyncMock(side_effect=request)
    monkeypatch.setattr(service, "enterprise_mcp_request", calls)
    return SimpleNamespace(servers=servers, visible=visible, names=names, calls=calls)


@pytest.mark.asyncio
async def test_directory_and_retrieval_follow_current_identity_and_revocation(peer):
    alice, bob = SimpleNamespace(uid="alice"), SimpleNamespace(uid="bob")
    assert await service.enterprise_knowledge_catalog(None, alice) == [
        {
            "kb_id": "mcp:managed:shared",
            "name": "共享知识",
            "description": "",
            "kb_type": "enterprise_mcp",
            "supports_documents": False,
        }
    ]
    assert await service.enterprise_knowledge_catalog(None, bob) == []
    result = await service.retrieve_enterprise_knowledge(None, alice, "mcp:managed:shared", "question")
    assert result["content"][0]["text"] == "retrieved reference"
    peer.calls.assert_awaited_with(
        None, "managed", "know_read_create_databases_query", {"kb_id": "shared", "query": "question", "meta": {}}, alice
    )
    peer.visible["alice"] = []
    before = sum(call.args[2] == "know_read_create_databases_query" for call in peer.calls.await_args_list)
    for user in (alice, bob):
        with pytest.raises(HTTPException) as error:
            await service.retrieve_enterprise_knowledge(None, user, "mcp:managed:shared", "question")
        assert error.value.status_code == 404
    assert sum(call.args[2] == "know_read_create_databases_query" for call in peer.calls.await_args_list) == before


@pytest.mark.asyncio
@pytest.mark.parametrize("change", [{"enabled": 0}, {"tags": []}, {"transport": "stdio"}])
async def test_removed_or_unpublished_source_rejects_saved_selection_before_connection(peer, change):
    for key, value in change.items():
        setattr(peer.servers[0], key, value)
    user = SimpleNamespace(uid="alice")
    assert await service.enterprise_knowledge_catalog(None, user) == []
    with pytest.raises(HTTPException) as error:
        await service.retrieve_enterprise_knowledge(None, user, "mcp:managed:shared", "question")
    assert error.value.status_code == 404
    peer.calls.assert_not_awaited()


@pytest.mark.asyncio
async def test_disabled_required_tool_is_an_error_not_an_empty_directory(peer):
    peer.names.remove("know_read_create_databases_query")
    with pytest.raises(HTTPException) as error:
        await service.enterprise_knowledge_catalog(None, SimpleNamespace(uid="alice"))
    assert error.value.status_code == 502


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "result",
    [
        {"structuredContent": {"databases": [{"kb_id": 1, "name": "invalid"}]}},
        {"content": [{"type": "text", "text": "not JSON"}]},
        {"structuredContent": {"databases": [None]}},
    ],
)
async def test_invalid_upstream_directory_fails_without_leaking_payload(peer, result):
    peer.calls.side_effect = [{"tools": [{"name": name} for name in peer.names]}, result]
    with pytest.raises(HTTPException) as error:
        await service.enterprise_knowledge_catalog(None, SimpleNamespace(uid="alice"))
    assert error.value.status_code == 502
    assert "not JSON" not in error.value.detail


@pytest.mark.asyncio
async def test_upstream_error_is_visible_and_preserves_identity_failure(peer):
    peer.calls.side_effect = RuntimeError("private credentials")
    with pytest.raises(HTTPException) as error:
        await service.enterprise_knowledge_catalog(None, SimpleNamespace(uid="alice"))
    assert error.value.status_code == 502 and "private" not in error.value.detail
    failure = HTTPException(503, {"code": "iam_default_key_unavailable"})
    peer.calls.side_effect = failure
    with pytest.raises(HTTPException) as error:
        await service.enterprise_knowledge_catalog(None, SimpleNamespace(uid="alice"))
    assert error.value is failure


@pytest.mark.asyncio
async def test_legacy_protocol_uses_user_scope_and_namespaces_duplicate_base_ids(peer):
    peer.names[:] = ["know_list_kb", "know_query_kb"]
    peer.calls.side_effect = [
        {"tools": [{"name": name} for name in peer.names]},
        {"structuredContent": {"knowledge_bases": [{"id": "shared", "name": "Legacy"}]}},
    ]
    assert (await service.enterprise_knowledge_catalog(None, SimpleNamespace(uid="alice")))[0][
        "kb_id"
    ] == "mcp:managed:shared"
    assert peer.calls.await_args_list[-1].args[3] == {"include_stats": False}


@pytest.mark.asyncio
async def test_service_identifiers_with_colons_are_encoded_and_resolved_without_ambiguity(peer):
    peer.servers[0].slug = "team:knowledge/one"
    user = SimpleNamespace(uid="alice")
    tools = {"tools": [{"name": name} for name in peer.names]}
    catalog = {"structuredContent": {"databases": [{"kb_id": "kb:one", "name": "Shared"}]}}
    peer.calls.side_effect = [tools, catalog, tools, catalog, {"content": []}]
    identifier = (await service.enterprise_knowledge_catalog(None, user))[0]["kb_id"]
    assert identifier == "mcp:team%3Aknowledge%2Fone:kb:one"
    await service.retrieve_enterprise_knowledge(None, user, identifier, "question")
    assert peer.calls.await_args_list[-1].args[1:4] == (
        "team:knowledge/one",
        "know_read_create_databases_query",
        {"kb_id": "kb:one", "query": "question", "meta": {}},
    )
