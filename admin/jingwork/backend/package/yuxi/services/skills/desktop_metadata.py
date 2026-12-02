"""发布时生成桌面技能目录投影；目录读取不访问技能文件。"""

import asyncio
import os

import yaml

from yuxi.services.skills.labels import skill_labels
from yuxi.services.skills.package import split_skill_frontmatter
from yuxi.services.skills.resolved import ResolvedSkill
from yuxi.services.skills.submission_package import validate_submission_package
from yuxi.utils.paths import open_regular_file_fd

_MAX_DESKTOP_DOCUMENT_CHARS = 16384 + 65536 + 16


def shared_desktop_metadata_from_content(
    *, slug: str, name: str, description: str, source_type: str, content: str
) -> dict:
    """从即将发布的根文件生成可用性、分类与桌面 frontmatter，不包含权限。"""
    if source_type == "builtin":
        return {"available": False, "unavailableReason": "backend-runtime"}
    try:
        frontmatter, body = split_skill_frontmatter(content)
        metadata = yaml.safe_load(frontmatter)
        if not isinstance(metadata, dict) or not name.strip() or len(name) > 120:
            raise ValueError("Skill 名称或元数据不符合桌面格式")
        metadata["name"] = slug
        package = {"frontmatter": yaml.safe_dump(metadata, allow_unicode=True), "files": []}
        validate_submission_package(
            {"slug": slug, "name": name, "description": description, "content": body, "package": package}
        )
    except (ValueError, yaml.YAMLError):
        return {"available": False, "unavailableReason": "desktop-format"}
    return {**skill_labels(metadata), "available": True, "package": {"frontmatter": package["frontmatter"]}}


def read_shared_desktop_metadata(skill: ResolvedSkill) -> dict:
    """仅发布与迁移读取普通根文件，损坏或不兼容的来源保留为不可用。"""
    if skill.source_type == "builtin":
        return {"available": False, "unavailableReason": "backend-runtime"}
    try:
        with open_regular_file_fd(skill.source_dir, ("SKILL.md",)) as (fd, _stat):
            with os.fdopen(os.dup(fd), encoding="utf-8") as stream:
                content = stream.read(_MAX_DESKTOP_DOCUMENT_CHARS + 1)
        if len(content) > _MAX_DESKTOP_DOCUMENT_CHARS:
            raise ValueError("Skill 根文件超过桌面大小限制")
    except (OSError, ValueError):
        return {"available": False, "unavailableReason": "desktop-format"}
    return shared_desktop_metadata_from_content(
        slug=skill.slug,
        name=skill.name,
        description=skill.description,
        source_type=skill.source_type,
        content=content,
    )


def submission_desktop_metadata(package: dict | None) -> dict:
    """从已校验的不可变审核包提取分类，保留原始 frontmatter。"""
    if package is None:
        return {}
    frontmatter = package["frontmatter"]
    return {**skill_labels(yaml.safe_load(frontmatter)), "package": {"frontmatter": frontmatter}}


async def backfill_desktop_metadata(manager) -> None:
    """在迁移完成前回填缺失投影，文件处理期间释放读取会话。"""
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from yuxi.repositories.skill_repository import SkillRepository
    from yuxi.repositories.skill_submission_repository import SkillSubmissionRepository
    from yuxi.services.skills.shared import resolved_shared_skill

    sessions = async_sessionmaker(manager.async_engine, expire_on_commit=False)
    async with sessions() as db:
        shared = [resolved_shared_skill(item) for item in await SkillRepository(db).list_missing_desktop_metadata()]
        submitted = await SkillSubmissionRepository(db).list_missing_desktop_metadata()

    def compute():
        """从稳定来源描述生成投影，不持有 ORM 对象或数据库会话。"""
        shared_metadata = [(item.slug, read_shared_desktop_metadata(item)) for item in shared]
        submission_metadata = [
            (
                item["id"],
                submission_desktop_metadata({"frontmatter": item["frontmatter"]} if item["has_package"] else None),
            )
            for item in submitted
        ]
        return shared_metadata, submission_metadata

    shared_metadata, submission_metadata = await asyncio.to_thread(compute)
    async with sessions() as db:
        repository = SkillRepository(db)
        for slug, metadata in shared_metadata:
            item = await repository.get_by_slug(slug, for_update=True)
            if item is not None and item.desktop_metadata is None:
                await repository.set_desktop_metadata(item, metadata)
        submissions = SkillSubmissionRepository(db)
        for identifier, metadata in submission_metadata:
            await submissions.set_desktop_metadata(identifier, metadata)
        await db.commit()
