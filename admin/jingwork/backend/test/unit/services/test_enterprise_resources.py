"""企业资源按后台实时配置分发，停用后拒绝读取和执行。"""

from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from yuxi.services import enterprise_resources as service
from yuxi.services import mcp_auth
from yuxi.repositories.skill_repository import MissingSkillCatalogMetadataError


@pytest.fixture(autouse=True)
def user_key(monkeypatch):
    monkeypatch.setattr(mcp_auth, "read_user_default_api_key", AsyncMock(return_value="user-fixture"))


@pytest.mark.asyncio
async def test_mcp_uses_current_config_and_filters_disabled_tools(monkeypatch):
    configs = []
    tools = [SimpleNamespace(name=name, model_dump=lambda **_: {"name": "search"}) for name in ["search", "disabled"]]
    call = AsyncMock(
        return_value=SimpleNamespace(
            isError=False, model_dump=lambda **_: {"content": [{"type": "text", "text": "answer"}]}
        )
    )
    get_config = AsyncMock(
        return_value={
            "transport": "streamable_http",
            "url": "https://fixture.example/mcp",
            "headers": {"secret": "fixture"},
            "disabled_tools": ["disabled"],
        }
    )
    monkeypatch.setattr(service, "get_enabled_mcp_server_config", get_config)

    class Client:
        """仅替换外部 MCP 对端，保留服务端配置和执行筛选。"""

        def __init__(self, config):
            configs.append(config)

        @asynccontextmanager
        async def session(self, _slug):
            yield SimpleNamespace(
                list_tools=AsyncMock(return_value=SimpleNamespace(tools=tools, nextCursor=None)), call_tool=call
            )

    monkeypatch.setattr(service, "MultiServerMCPClient", Client)
    assert await service.enterprise_mcp_request(None, "knowledge", None, {}, SimpleNamespace(uid="fixture")) == {
        "tools": [{"name": "search"}]
    }
    assert configs[0]["knowledge"]["headers"] == {"secret": "fixture", "X-Linker-Api-Key": "user-fixture"}
    assert "disabled_tools" not in configs[0]["knowledge"]
    get_config.return_value = {
        "transport": "streamable_http",
        "url": "https://changed.example/mcp",
        "disabled_tools": ["disabled"],
    }
    assert await service.enterprise_mcp_request(
        None, "knowledge", "search", {"query": "fixture"}, SimpleNamespace(uid="fixture")
    ) == {"content": [{"type": "text", "text": "answer"}]}
    assert configs[-1]["knowledge"]["url"] == "https://changed.example/mcp"
    call.assert_awaited_once_with("search", {"query": "fixture"})
    with pytest.raises(LookupError):
        await service.enterprise_mcp_request(None, "knowledge", "disabled", {}, SimpleNamespace(uid="fixture"))
    with pytest.raises(LookupError):
        await service.enterprise_mcp_request(None, "knowledge", "missing", {}, SimpleNamespace(uid="fixture"))
    get_config.return_value = None
    with pytest.raises(LookupError):
        await service.enterprise_mcp_request(None, "knowledge", "search", {}, SimpleNamespace(uid="fixture"))
    assert call.await_count == 1


@pytest.mark.asyncio
async def test_catalog_omits_disabled_servers_and_connection_secrets(monkeypatch):
    items = [
        SimpleNamespace(
            slug="knowledge",
            name="Knowledge",
            description=None,
            enabled=1,
            transport="sse",
            headers={"secret": "fixture"},
        ),
        SimpleNamespace(slug="disabled", enabled=0),
        SimpleNamespace(slug="legacy", enabled=1, transport="stdio"),
    ]
    monkeypatch.setattr(service, "get_all_mcp_servers", AsyncMock(return_value=items))
    assert await service.enterprise_mcp_catalog(None) == [{"slug": "knowledge", "name": "Knowledge", "description": ""}]


@pytest.mark.asyncio
async def test_shared_skill_preserves_resources_and_rechecks_access(monkeypatch, tmp_path):
    (tmp_path / "SKILL.md").write_text(
        "---\nname: 中文显示名\nslug: shared-example\ndescription: Example\nuser-invocable: false\n"
        "metadata:\n  library: 竞网技能库\n  category: 业务分类\n---\nRead data.bin.",
        encoding="utf-8",
    )
    (tmp_path / "data.bin").write_bytes(b"\x00\xff")
    skill = SimpleNamespace(
        slug="shared-example", name="共享技能", description="Example", source_dir=tmp_path, source_type="uploaded"
    )
    readable = AsyncMock(return_value=[skill])
    monkeypatch.setattr(
        service,
        "SkillRepository",
        lambda _: SimpleNamespace(
            list_enabled_readable=readable,
            get_desktop_catalog=AsyncMock(return_value=({skill.slug}, [service._shared_skill_metadata(skill)])),
        ),
    )
    monkeypatch.setattr(
        service, "SkillSubmissionRepository", lambda _: SimpleNamespace(published_metadata=AsyncMock(return_value=[]))
    )
    monkeypatch.setattr(service, "resolved_shared_skill", lambda item: item)
    catalog = await service.enterprise_skill_catalog(SimpleNamespace(commit=AsyncMock()), None)
    assert catalog[0]["id"] == "shared:shared-example"
    assert catalog[0]["library"] == "竞网技能库"
    assert catalog[0]["category"] == "业务分类"
    assert "content" not in catalog[0] and "files" not in catalog[0]["package"]
    package = await service.enterprise_skill_download(None, None, "shared:shared-example")
    assert package["package"]["files"] == [{"path": "data.bin", "data": "AP8="}]
    assert "user-invocable: false" in package["package"]["frontmatter"]
    assert "name: shared-example" in package["package"]["frontmatter"]
    readable.return_value = []
    with pytest.raises(LookupError):
        await service.enterprise_skill_download(None, None, "shared:shared-example")
    (tmp_path / "linked").symlink_to(tmp_path / "data.bin")
    readable.return_value = [skill]
    with pytest.raises(ValueError, match="符号链接"):
        await service.enterprise_skill_download(None, None, "shared:shared-example")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "field,value", [("slug", "a" * 74), ("name", "n" * 121), ("description", "d" * 1025), ("source_type", "builtin")]
)
async def test_backend_only_or_incompatible_skills_do_not_break_catalog(monkeypatch, tmp_path, field, value):
    """后台合法元数据逐项标记兼容性，下载同样拒绝，其他技能保留。"""
    (tmp_path / "SKILL.md").write_text(
        "---\nname: portable\ndescription: Example\n---\nInstructions.", encoding="utf-8"
    )
    portable = SimpleNamespace(
        slug="portable", name="Portable", description="Example", source_dir=tmp_path, source_type="uploaded"
    )
    incompatible = SimpleNamespace(**{**vars(portable), "slug": "incompatible", field: value})
    items = [portable, incompatible]
    monkeypatch.setattr(
        service,
        "SkillRepository",
        lambda _: SimpleNamespace(
            list_enabled_readable=AsyncMock(return_value=items),
            get_desktop_catalog=AsyncMock(
                return_value=({item.slug for item in items}, [service._shared_skill_metadata(item) for item in items])
            ),
        ),
    )
    monkeypatch.setattr(
        service, "SkillSubmissionRepository", lambda _: SimpleNamespace(published_metadata=AsyncMock(return_value=[]))
    )
    monkeypatch.setattr(service, "resolved_shared_skill", lambda item: item)
    rows = await service.enterprise_skill_catalog(SimpleNamespace(commit=AsyncMock()), None)
    assert rows[0]["available"] is True
    assert rows[1]["available"] is False
    assert rows[1]["unavailableReason"] == ("backend-runtime" if field == "source_type" else "desktop-format")
    assert "package" not in rows[1]
    with pytest.raises(ValueError):
        await service.enterprise_skill_download(None, None, f"shared:{incompatible.slug}")


@pytest.mark.asyncio
async def test_managed_skill_cannot_fall_back_to_an_approved_copy_after_revocation(monkeypatch):
    """共享目录的权限和停用状态不能被历史投稿旁路。"""
    managed = SimpleNamespace(slug="managed")
    repository = SimpleNamespace(
        get_desktop_catalog=AsyncMock(return_value=({managed.slug}, [])),
        list_enabled_readable=AsyncMock(return_value=[]),
        get_by_slug=AsyncMock(return_value=managed),
    )
    monkeypatch.setattr(service, "SkillRepository", lambda _: repository)
    monkeypatch.setattr(
        service,
        "SkillSubmissionRepository",
        lambda _: SimpleNamespace(
            published_metadata=AsyncMock(
                return_value=[
                    {"id": "old", "slug": "managed", "name": "Managed", "description": "Old", "desktop_metadata": {}}
                ]
            )
        ),
    )
    monkeypatch.setattr(service, "download_skill", AsyncMock(return_value={"slug": "managed"}))
    assert await service.enterprise_skill_catalog(SimpleNamespace(commit=AsyncMock()), None) == []
    with pytest.raises(LookupError):
        await service.enterprise_skill_download(None, None, "old")


@pytest.mark.asyncio
async def test_catalog_reads_published_projection_without_file_or_yaml_work(monkeypatch):
    """当前授权结果与审核顺序合并，不在请求中重新生成元数据。"""
    shared = {
        "id": "shared:current",
        "slug": "current",
        "name": "Current",
        "description": "Shared",
        "available": True,
        "category": "Current",
        "package": {"frontmatter": "name: current"},
    }
    monkeypatch.setattr(
        service,
        "SkillRepository",
        lambda _: SimpleNamespace(get_desktop_catalog=AsyncMock(return_value=({"current"}, [shared]))),
    )
    monkeypatch.setattr(
        service,
        "SkillSubmissionRepository",
        lambda _: SimpleNamespace(
            published_metadata=AsyncMock(
                return_value=[
                    {"id": "shadowed", "slug": "current", "name": "Old", "description": "Old", "desktop_metadata": {}},
                    {
                        "id": "approved",
                        "slug": "approved",
                        "name": "Approved",
                        "description": "Reviewed",
                        "desktop_metadata": {"category": "Published", "package": {"frontmatter": "name: approved"}},
                    },
                ]
            )
        ),
    )

    def forbidden(*_args, **_kwargs):
        raise AssertionError("catalog performed publication work")

    monkeypatch.setattr(service, "read_shared_desktop_metadata", forbidden)
    monkeypatch.setattr(service.yaml, "safe_load", forbidden)
    db = SimpleNamespace(commit=AsyncMock())
    result = await service.enterprise_skill_catalog(db, None)
    assert result == [
        {
            "id": "approved",
            "slug": "approved",
            "name": "Approved",
            "description": "Reviewed",
            "category": "Published",
            "package": {"frontmatter": "name: approved"},
        },
        shared,
    ]
    db.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_catalog_reports_missing_projection_without_scanning_files(monkeypatch):
    """缺少迁移产物返回明确未就绪，不退回昂贵读取路径。"""
    from fastapi import HTTPException

    monkeypatch.setattr(
        service,
        "SkillRepository",
        lambda _: SimpleNamespace(
            get_desktop_catalog=AsyncMock(side_effect=MissingSkillCatalogMetadataError("shared:missing"))
        ),
    )
    db = SimpleNamespace(commit=AsyncMock())
    with pytest.raises(HTTPException) as error:
        await service.enterprise_skill_catalog(db, None)
    assert error.value.status_code == 503
    db.commit.assert_not_awaited()
