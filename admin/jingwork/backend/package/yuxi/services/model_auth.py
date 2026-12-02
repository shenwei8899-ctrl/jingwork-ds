"""聊天供应商的凭据来源与当前用户默认 Key 读取。"""

from fastapi import HTTPException
from pydantic import SecretStr

from yuxi.repositories.user_repository import UserRepository
from yuxi.services.iam_service import get_iam_config, read_user_default_api_key


async def user_chat_api_key(extra: dict, uid: str | None) -> SecretStr | None:
    """按供应商配置为本次调用读取本人 Key；失败不回退共享凭据，也不缓存 Key。"""
    source = extra.get("chat_api_key_source", "provider")
    if source == "provider":
        return None
    if source != "user_default":
        raise HTTPException(503, "聊天模型凭据来源配置无效，请联系管理员")
    if uid is None:
        raise HTTPException(403, "请通过已认证账号调用当前模型")
    user = await UserRepository().get_by_uid(uid)
    if user is None or user.is_deleted or user.is_login_locked():
        raise HTTPException(403, "当前账号不可用，请重新登录")
    return SecretStr(await read_user_default_api_key(user, get_iam_config()))
