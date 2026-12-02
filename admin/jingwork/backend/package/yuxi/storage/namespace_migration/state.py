"""迁移计划与执行记录分别持久化，记录不包含连接凭据。"""

import fcntl
import hashlib
import json
import os
import tempfile
from contextlib import contextmanager
from pathlib import Path


def fingerprint(value) -> str:
    """计算配置与清单摘要，不在报告中保存凭据。"""
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def write_json(path: Path, value) -> None:
    """原子替换私有记录并同步文件和父目录。"""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=".migration-")
    try:
        with os.fdopen(fd, "w") as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2, default=str)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        directory = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


@contextmanager
def migration_lock(directory: Path):
    """同一状态目录只允许一个迁移进程，退出后释放锁。"""
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (directory / ".lock").open("a") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


class MigrationState:
    """扫描可重建；执行记录在回滚前保留。"""

    def __init__(self, directory: Path, store: str, context: dict):
        self.plan_path = directory / f"{store}-latest.json"
        self.applied_path = directory / f"{store}-applied.json"
        self.context = context
        self.applied = (
            self._read(self.applied_path)
            if self.applied_path.exists()
            else {
                "context": context,
                "operations": [],
                "completed": False,
            }
        )

    def scan(self, plan: dict) -> dict:
        """保存独立扫描报告，不覆盖执行记录。"""
        result = {"context": self.context, **plan}
        write_json(self.plan_path, result)
        return result

    def plan(self) -> dict:
        """读取与当前连接及配置一致的执行计划。"""
        if not self.plan_path.exists():
            raise RuntimeError("请先执行 scan 并核对迁移清单")
        return self._read(self.plan_path)

    def save(self) -> None:
        """持久化每个对象的执行状态。"""
        write_json(self.applied_path, self.applied)

    def begin(self, operation: dict) -> dict:
        """外部变更前先写入意图，异常中断不会丢失待核对对象。"""
        existing = next((o for o in self.applied["operations"] if o["key"] == operation["key"]), None)
        if existing:
            return existing
        operation = {**operation, "status": "pending"}
        self.applied["operations"].append(operation)
        self.applied["completed"] = False
        self.save()
        return operation

    def complete(self, operation: dict) -> None:
        """现场确认成功后记录该对象完成。"""
        operation["status"] = "applied"
        self.save()

    def finish(self) -> None:
        """全部对象完成后标记可对账状态。"""
        self.applied["completed"] = True
        self.save()

    def require_completed(self) -> list[dict]:
        """未执行或存在未确认结果时，verify 不得成功。"""
        if not self.applied_path.exists() or not self.applied["completed"]:
            raise RuntimeError("迁移尚未完成，不能通过 verify")
        if any(o["status"] != "applied" for o in self.applied["operations"]):
            raise RuntimeError("存在未确认的迁移结果，请核对执行记录与现场")
        return self.applied["operations"]

    def _read(self, path: Path) -> dict:
        """拒绝将其他配置或其他数据库的记录用于当前环境。"""
        result = json.loads(path.read_text())
        if result.get("context") != self.context:
            raise RuntimeError(f"迁移记录环境不匹配: {path.name}")
        return result
