"""桌面 Skill 提交、人工审核与分发用例。"""

import hashlib
import json
import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from yuxi.repositories.skill_submission_repository import SkillSubmissionRepository
from yuxi.services.skills.desktop_metadata import submission_desktop_metadata
from yuxi.services.skills.security_scan import scan_markdown_skill
from yuxi.services.skills.submission_package import validate_submission_package
from yuxi.storage.postgres.models_business import SkillSubmission, User
from yuxi.utils.datetime_utils import format_utc_datetime, utc_now_naive


async def submit_skill(db: AsyncSession, user: User, skill: dict) -> SkillSubmission:
    """保存不可变内容版本，重复上传复用原审核结果。"""
    package = validate_submission_package(skill)
    snapshot = {key: skill[key] for key in ("slug", "name", "description", "content")}
    if package is not None:
        snapshot["package"] = package
    digest = hashlib.sha256(json.dumps(snapshot, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    repo = SkillSubmissionRepository(db)
    now = utc_now_naive()
    item = await repo.create(
        {
            "id": str(uuid.uuid4()),
            **{key: skill[key] for key in ("slug", "name", "description", "content")},
            "package_payload": package,
            "desktop_metadata": submission_desktop_metadata(package),
            "created_by": str(user.uid),
            "submitted_by": user.username,
            "content_hash": digest,
            "status": "pending",
            "scan_report": {"status": "skipped", "reason": "disabled"},
            "created_at": now,
            "updated_at": now,
        }
    )
    await db.commit()
    return item


async def review_skill(
    db: AsyncSession, user: User, submission_id: str, *, status: str, comment: str
) -> SkillSubmission:
    """管理员审核指定内容版本，历史扫描状态不影响发布。"""
    if user.role not in {"admin", "superadmin"}:
        raise PermissionError("需要管理员权限")
    item = await SkillSubmissionRepository(db).get(submission_id, for_update=True)
    if item is None:
        raise LookupError("Skill 提交不存在")
    if status not in {"approved", "rejected", "withdrawn"}:
        raise ValueError("审核状态无效")
    if status in {"rejected", "withdrawn"} and not comment.strip():
        raise ValueError("请填写审核意见")
    item.status = status
    item.review_comment = comment.strip()
    item.reviewed_by = str(user.uid)
    item.reviewed_at = utc_now_naive()
    item.updated_at = item.reviewed_at
    await db.commit()
    return item


async def rescan_skill(db: AsyncSession, user: User, submission_id: str) -> SkillSubmission:
    """兼容旧扫描请求，记录停用状态并保留人工审核状态。"""
    if user.role not in {"admin", "superadmin"}:
        raise PermissionError("需要管理员权限")
    repo = SkillSubmissionRepository(db)
    item = await repo.get(submission_id, for_update=True)
    if item is None:
        raise LookupError("Skill 提交不存在")
    item.scan_report = await scan_markdown_skill({})
    item.updated_at = utc_now_naive()
    await db.commit()
    return item


async def download_skill(db: AsyncSession, submission_id: str, *, include_packages: bool = False) -> dict:
    """每次下载都检查批准状态，直接 ID 请求同样受限。"""
    item = await SkillSubmissionRepository(db).get(submission_id)
    if item is None or item.status != "approved" or (item.package_payload is not None and not include_packages):
        raise LookupError("Skill 未发布或已下架")
    result = {key: getattr(item, key) for key in ("slug", "name", "description", "content")}
    if item.package_payload is not None:
        result["package"] = item.package_payload
    return result


def serialize_submission(
    item: SkillSubmission, *, include_content: bool = False, include_package: bool = True, metadata_only: bool = False
) -> dict:
    """目录仅返回元数据，管理员详情附带审核正文。"""
    result = {
        key: getattr(item, key)
        for key in (
            "id",
            "slug",
            "name",
            "description",
            "content_hash",
            "status",
            "scan_report",
            "submitted_by",
            "review_comment",
            "reviewed_by",
        )
    }
    result["created_at"] = format_utc_datetime(item.created_at)
    result["reviewed_at"] = format_utc_datetime(item.reviewed_at)
    package = None if metadata_only else item.package_payload
    files = (
        item.package_files
        if metadata_only
        else (
            [
                {
                    "path": file["path"],
                    "bytes": len(file["data"]) * 3 // 4 - len(file["data"]) + len(file["data"].rstrip("=")),
                    "executable": file.get("executable", False),
                }
                for file in package["files"]
            ]
            if package is not None
            else None
        )
    )
    result["format"] = "package" if files is not None else "markdown"
    if files is not None:
        result["package_files"] = files
    if include_content:
        result["content"] = item.content
        if include_package and package is not None:
            result["package"] = package
    return result
