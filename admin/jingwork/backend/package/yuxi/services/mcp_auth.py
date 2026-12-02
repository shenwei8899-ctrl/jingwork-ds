"""企业 MCP 请求头的用户凭据与管理员凭据归属。"""

from typing import Any

from yuxi.services.iam_service import get_iam_config, read_user_default_api_key
from yuxi.storage.postgres.models_business import User


async def mcp_config_for_user(config: dict[str, Any], user: User) -> dict[str, Any]:
    """保留管理员请求头，覆盖历史静态用户 Key；只返回本次请求的配置副本。"""
    key = await read_user_default_api_key(user, get_iam_config())
    headers = {
        name: value for name, value in (config.get("headers") or {}).items() if name.lower() != "x-linker-api-key"
    }
    headers["X-Linker-Api-Key"] = key
    return {**config, "headers": headers}


def administrator_mcp_headers(headers: dict | None) -> dict:
    """管理配置不保存调用者 Key，避免旧客户端或手动输入固化用户身份。"""
    return {name: value for name, value in (headers or {}).items() if name.lower() != "x-linker-api-key"}
