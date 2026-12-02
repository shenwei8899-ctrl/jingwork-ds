"""登录桌面的企业资源读取与调用接口。"""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from yuxi.services.enterprise_resources import (
    enterprise_mcp_catalog,
    enterprise_mcp_request,
    enterprise_skill_catalog,
    enterprise_skill_download,
)
from yuxi.storage.postgres.models_business import User
from server.utils.auth_middleware import get_db, get_required_user

enterprise_resources = APIRouter(prefix="/enterprise", tags=["enterprise"])


class McpCall(BaseModel):
    """只接收工具名和参数，客户端不能覆盖服务连接配置。"""

    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=256)
    arguments: dict = Field(default_factory=dict)


@enterprise_resources.get("/mcp")
async def mcp_catalog(_user: User = Depends(get_required_user), db: AsyncSession = Depends(get_db)):
    """返回当前启用的企业 MCP 元数据。"""
    return {"data": await enterprise_mcp_catalog(db)}


@enterprise_resources.get("/mcp/{slug}/tools")
async def mcp_tools(slug: str, _user: User = Depends(get_required_user), db: AsyncSession = Depends(get_db)):
    """按需发现后台 MCP 工具。"""
    return await _mcp_request(db, slug, None, {}, _user)


@enterprise_resources.post("/mcp/{slug}/call")
async def mcp_call(
    slug: str, payload: McpCall, _user: User = Depends(get_required_user), db: AsyncSession = Depends(get_db)
):
    """通过后台受控连接执行工具。"""
    return await _mcp_request(db, slug, payload.name, payload.arguments, _user)


async def _mcp_request(db: AsyncSession, slug: str, name: str | None, arguments: dict, user: User):
    """将上游失败转为不含连接凭据的错误。"""
    try:
        return await enterprise_mcp_request(db, slug, name, arguments, user)
    except HTTPException:
        raise
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except Exception:
        raise HTTPException(
            502, "企业 MCP 请求失败，请检查后台连接配置；调用结果可能未知，请勿自动重试写入操作"
        ) from None


@enterprise_resources.get("/skills")
async def skill_catalog(user: User = Depends(get_required_user), db: AsyncSession = Depends(get_db)):
    """返回账号可用的企业技能目录。"""
    return {"data": await enterprise_skill_catalog(db, user)}


@enterprise_resources.get("/skills/{identifier}")
async def skill_download(identifier: str, user: User = Depends(get_required_user), db: AsyncSession = Depends(get_db)):
    """每次加载检查当前发布和共享权限。"""
    try:
        return {"data": await enterprise_skill_download(db, user, identifier)}
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except (ValueError, OSError):
        raise HTTPException(422, "企业技能包不可用，请管理员检查文件和资源限制") from None
