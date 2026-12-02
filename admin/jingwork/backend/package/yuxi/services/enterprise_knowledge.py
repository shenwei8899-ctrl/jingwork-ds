"""将后台知识类 MCP 投影到桌面知识库选择与受控检索接口。"""

import json
from urllib.parse import quote, unquote

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from yuxi.agents.mcp.service import get_all_mcp_servers
from yuxi.services.enterprise_resources import enterprise_mcp_request
from yuxi.storage.postgres.models_business import User


async def enterprise_knowledge_catalog(db: AsyncSession, user: User) -> list[dict]:
    """按调用者身份读取已启用知识类 MCP 的可见目录，不缓存用户结果。"""
    items = []
    for server in await get_all_mcp_servers(db):
        if server.enabled and server.transport in {"sse", "streamable_http"} and "knowledge" in (server.tags or []):
            rows, _query = await _catalog(db, user, server.slug)
            items.extend(
                {
                    "kb_id": f"mcp:{quote(server.slug, safe='')}:{row['kb_id']}",
                    "name": row["name"],
                    "description": row.get("description") or "",
                    "kb_type": "enterprise_mcp",
                    "supports_documents": False,
                }
                for row in rows
            )
    return items


async def retrieve_enterprise_knowledge(db: AsyncSession, user: User, identifier: str, query: str) -> dict:
    """重新核对来源与当前可见性后检索，撤权或停用后的已保存选择不能继续使用。"""
    parts = identifier.split(":", 2)
    if len(parts) != 3 or parts[0] != "mcp" or not all(parts[1:]):
        raise HTTPException(404, "知识库不存在或无权访问")
    _, slug, kb_id = parts
    slug = unquote(slug)
    servers = await get_all_mcp_servers(db)
    if not any(
        server.slug == slug
        and server.enabled
        and server.transport in {"sse", "streamable_http"}
        and "knowledge" in (server.tags or [])
        for server in servers
    ):
        raise HTTPException(404, "知识库不存在或无权访问")
    rows, tool = await _catalog(db, user, slug)
    if not any(row["kb_id"] == kb_id for row in rows):
        raise HTTPException(404, "知识库不存在或无权访问")
    arguments = {"kb_id": kb_id, "query": query}
    if tool == "know_read_create_databases_query":
        arguments["meta"] = {}
    return await _request(db, user, slug, tool, arguments)


async def _catalog(db: AsyncSession, user: User, slug: str) -> tuple[list[dict], str]:
    """发现当前可用协议，严格解析外部目录；不请求管理员范围。"""
    tools = await _request(db, user, slug, None, {})
    names = {tool["name"] for tool in tools["tools"]}
    query = next((name for name in ("know_query_kb", "know_read_create_databases_query") if name in names), None)
    catalog = next(
        (
            name
            for name in ("know_read_get_databases_accessible", "know_list_kb", "know_read_list_databases")
            if name in names
        ),
        None,
    )
    if catalog is None or query is None:
        raise HTTPException(502, "企业知识库未提供可用的目录和检索工具，请管理员检查 MCP 配置")
    arguments = (
        {"include_stats": False}
        if catalog == "know_list_kb"
        else {"scope": "user"}
        if catalog == "know_read_list_databases"
        else {}
    )
    result = await _request(db, user, slug, catalog, arguments)
    try:
        value = result.get("structuredContent")
        if value is None:
            text = "\n".join(
                part.get("text", "") for part in result.get("content", []) if part["type"] == "text"
            ).strip()
            title, separator, body = text.partition("\n")
            value = json.loads(body if separator and title.endswith("（原始 JSON）：") else text)
        for _ in range(3):
            if isinstance(value, list):
                break
            value = next(value[key] for key in ("databases", "knowledge_bases", "data", "items") if key in value)
        if not isinstance(value, list):
            raise ValueError("目录须为列表")
        rows = []
        for row in value:
            kb_id = row.get("kb_id", row.get("id"))
            if (
                not isinstance(kb_id, str)
                or not kb_id
                or len(f"mcp:{quote(slug, safe='')}:{kb_id}") > 256
                or not isinstance(row.get("name"), str)
                or not row["name"]
                or (row.get("description") is not None and not isinstance(row["description"], str))
            ):
                raise ValueError("知识库字段无效")
            rows.append({**row, "kb_id": kb_id})
        return rows, query
    except (ValueError, TypeError, KeyError, AttributeError, StopIteration):
        raise HTTPException(502, "企业知识库目录格式无效，请管理员检查 MCP 配置") from None


async def _request(db: AsyncSession, user: User, slug: str, name: str | None, arguments: dict) -> dict:
    """保留身份失败状态，其余上游错误只返回脱敏且可操作的说明。"""
    try:
        return await enterprise_mcp_request(db, slug, name, arguments, user)
    except HTTPException:
        raise
    except LookupError:
        raise HTTPException(404, "企业知识库服务或工具已停用，请刷新目录") from None
    except Exception:
        raise HTTPException(502, "企业知识库请求失败，请检查知识库启停、访问权限和后台 MCP 配置") from None
