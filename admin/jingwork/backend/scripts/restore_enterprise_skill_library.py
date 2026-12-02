"""将经过桌面包解析器校验的迁移 JSON 发布到后台，禁止覆盖同名共享技能。"""

import argparse
import asyncio
import json
from pathlib import Path

from yuxi.repositories.user_repository import UserRepository
from yuxi.services.skills.library_import import import_skill_library
from yuxi.storage.postgres.manager import pg_manager


async def main(payload: Path, operator_uid: str) -> None:
    """使用指定管理员身份迁移，结果只输出技能标识与状态。"""
    data = json.loads(payload.read_text(encoding="utf-8"))
    try:
        async with pg_manager.get_async_session_context() as db:
            operator = await UserRepository(db).get_by_uid_with_db(db, operator_uid)
            if operator is None or operator.is_deleted:
                raise PermissionError("迁移管理员不存在或已删除")
            results = await import_skill_library(db, library=data["library"], items=data["items"], operator=operator)
            print(json.dumps(results, ensure_ascii=False))
    finally:
        await pg_manager.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("payload", type=Path)
    parser.add_argument("--operator-uid", required=True)
    args = parser.parse_args()
    asyncio.run(main(args.payload, args.operator_uid))
