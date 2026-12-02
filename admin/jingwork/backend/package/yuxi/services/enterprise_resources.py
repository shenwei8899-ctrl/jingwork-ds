"""桌面企业资源目录与调用；连接配置和凭据仅在服务端使用。"""

import base64
import asyncio

import yaml
from langchain_mcp_adapters.client import MultiServerMCPClient
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from yuxi.agents.mcp.service import get_all_mcp_servers, get_enabled_mcp_server_config
from yuxi.services.mcp_auth import mcp_config_for_user
from yuxi.repositories.skill_repository import MissingSkillCatalogMetadataError, SkillRepository
from yuxi.repositories.skill_submission_repository import SkillSubmissionRepository
from yuxi.services.skills.package import split_skill_frontmatter, skill_tree_contains_symlink
from yuxi.services.skills.desktop_metadata import read_shared_desktop_metadata
from yuxi.services.skills.shared import resolved_shared_skill
from yuxi.services.skills.resolved import ResolvedSkill
from yuxi.services.skills.submissions import download_skill
from yuxi.services.skills.submission_package import validate_submission_package
from yuxi.storage.postgres.models_business import User


async def enterprise_mcp_catalog(db: AsyncSession) -> list[dict]:
    """列出管理员启用的远程 MCP，不返回地址或凭据。"""
    return [
        {"slug": item.slug, "name": item.name, "description": item.description or ""}
        for item in await get_all_mcp_servers(db)
        if item.enabled and item.transport in {"sse", "streamable_http"}
    ]


async def enterprise_mcp_request(db: AsyncSession, slug: str, name: str | None, arguments: dict, user: User) -> dict:
    """每次发现或调用重新检查启停和工具禁用状态，不重试有副作用的调用。"""
    config = await get_enabled_mcp_server_config(slug, db=db)
    if config is None:
        raise LookupError("MCP 不存在或已停用")
    disabled = set(config.get("disabled_tools", []))
    config = {key: value for key, value in config.items() if key != "disabled_tools"}
    if name in disabled:
        raise LookupError("MCP 工具不存在或已停用")
    config = await mcp_config_for_user(config, user)
    client = MultiServerMCPClient({slug: config})
    async with client.session(slug) as session:
        tools = []
        cursor = None
        while True:
            page = await session.list_tools(cursor=cursor)
            tools.extend(tool for tool in page.tools if tool.name not in disabled)
            cursor = page.nextCursor
            if not cursor:
                break
        if name is None:
            return {"tools": [tool.model_dump(mode="json", exclude_none=True) for tool in tools]}
        result = await session.call_tool(name, arguments) if any(tool.name == name for tool in tools) else None
    if result is None:
        raise LookupError("MCP 工具不存在或已停用")
    if result.isError:
        raise RuntimeError("MCP 工具执行失败")
    return result.model_dump(mode="json", exclude_none=True)


async def enterprise_skill_catalog(db: AsyncSession, user: User) -> list[dict]:
    """读取当前授权与已发布投影，释放连接后返回；不读取文件或解析 YAML。"""
    try:
        managed_slugs, shared = await SkillRepository(db).get_desktop_catalog(user)
        approved = await SkillSubmissionRepository(db).published_metadata()
    except MissingSkillCatalogMetadataError as error:
        raise HTTPException(503, "技能目录尚未就绪，请联系管理员完成存储迁移") from error
    rows = {}
    for item in approved:
        if item["slug"] in managed_slugs:
            continue
        metadata = item["desktop_metadata"]
        rows.setdefault(item["slug"], {**metadata, **{key: item[key] for key in ("id", "slug", "name", "description")}})
    for item in shared:
        rows[item["slug"]] = item
    await db.commit()
    return list(rows.values())


async def enterprise_skill_download(db: AsyncSession, user: User, identifier: str) -> dict:
    """下载时再次执行共享权限和启停检查，并完整保留普通资源文件。"""
    if not identifier.startswith("shared:"):
        snapshot = await download_skill(db, identifier, include_packages=True)
        if await SkillRepository(db).get_by_slug(snapshot["slug"]) is not None:
            raise LookupError("Skill 已由共享目录管理，请刷新后重新选择")
        return snapshot
    slug = identifier.removeprefix("shared:")
    item = next((item for item in await SkillRepository(db).list_enabled_readable(user) if item.slug == slug), None)
    if item is None:
        raise LookupError("Skill 不存在或无权访问")
    if item.source_type == "builtin":
        raise ValueError("该技能需要后台运行环境，请发布桌面兼容版本")
    return await asyncio.to_thread(_shared_skill_package, resolved_shared_skill(item))


def _shared_skill_metadata(skill: ResolvedSkill) -> dict:
    """实际下载前重新检查来源，不依赖已发布目录中的可用性标记。"""
    return {
        "id": f"shared:{skill.slug}",
        "slug": skill.slug,
        "name": skill.name,
        "description": skill.description,
        **read_shared_desktop_metadata(skill),
    }


def _shared_skill_package(skill: ResolvedSkill) -> dict:
    """将后台共享目录转换为桌面完整包，拒绝符号链接及超限资源。"""
    if not _shared_skill_metadata(skill)["available"]:
        raise ValueError("Skill 不符合桌面格式，请检查名称、元数据和正文限制")
    root = skill.source_dir
    if root.is_symlink() or skill_tree_contains_symlink(root):
        raise ValueError("Skill 包不能包含符号链接")
    frontmatter, content = split_skill_frontmatter((root / "SKILL.md").read_text(encoding="utf-8"))
    metadata = yaml.safe_load(frontmatter)
    metadata["name"] = skill.slug
    files = []
    size = len(content.encode())
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path == root / "SKILL.md":
            continue
        size += path.stat().st_size
        if size > 20 * 1024 * 1024 or len(files) >= 255:
            raise ValueError("Skill 包超过桌面资源限制")
        files.append(
            {
                "path": path.relative_to(root).as_posix(),
                "data": base64.b64encode(path.read_bytes()).decode(),
                **({"executable": True} if path.stat().st_mode & 0o100 else {}),
            }
        )
    result = {
        "slug": skill.slug,
        "name": skill.name,
        "description": skill.description,
        "content": content,
        "package": {"frontmatter": yaml.safe_dump(metadata, allow_unicode=True), "files": files},
    }
    result["package"] = validate_submission_package(result)
    return result
