"""桌面 Skill 不可变提交与审核状态的 PostgreSQL 访问。"""

from sqlalchemy import literal_column, select, update
from sqlalchemy.dialects.postgresql import JSONB, insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer, with_expression

from yuxi.repositories.skill_repository import MissingSkillCatalogMetadataError
from yuxi.storage.postgres.models_business import SkillSubmission


class SkillSubmissionRepository:
    """以提交者和内容哈希去重，审核时锁定版本。"""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def list_missing_desktop_metadata(self) -> list[dict]:
        """迁移只读取包存在标记和 frontmatter，正文与资源字节留在数据库。"""
        statement = (
            select(
                SkillSubmission.id,
                SkillSubmission.package_payload["frontmatter"].as_string().label("frontmatter"),
                SkillSubmission.package_payload.is_not(None).label("has_package"),
            )
            .where(SkillSubmission.desktop_metadata.is_(None))
            .order_by(SkillSubmission.id)
        )
        return [dict(row) for row in (await self.db.execute(statement)).mappings()]

    async def set_desktop_metadata(self, submission_id: str, metadata: dict) -> None:
        """在迁移事务中填充空投影，保留审核排序与已存在的新投影。"""
        await self.db.execute(
            update(SkillSubmission)
            .where(SkillSubmission.id == submission_id, SkillSubmission.desktop_metadata.is_(None))
            .values(desktop_metadata=metadata, updated_at=SkillSubmission.updated_at)
        )

    async def create(self, values: dict) -> SkillSubmission:
        """重复投递读取同一提交，不改变已审核状态。"""
        await self.db.execute(
            insert(SkillSubmission)
            .values(**values)
            .on_conflict_do_nothing(index_elements=["created_by", "content_hash"])
        )
        result = await self.db.execute(
            select(SkillSubmission).where(
                SkillSubmission.created_by == values["created_by"],
                SkillSubmission.content_hash == values["content_hash"],
            )
        )
        return result.scalar_one()

    async def list(
        self, *, approved_only: bool = False, created_by: str | None = None, include_packages: bool = True
    ) -> list[SkillSubmission]:
        """按审核时间列出提交或可分发版本。"""
        # PostgreSQL 仅返回资源摘要，完整 base64 不进入列表请求的内存。
        summary = literal_column(
            """CASE WHEN skill_submissions.package_payload IS NULL THEN NULL ELSE (
            SELECT COALESCE(jsonb_agg(jsonb_build_object(
                'path', file->>'path',
                'bytes', length(file->>'data') * 3 / 4 -
                    (length(file->>'data') - length(rtrim(file->>'data', '='))),
                'executable', COALESCE((file->>'executable')::boolean, false)
            )), '[]'::jsonb)
            FROM jsonb_array_elements(skill_submissions.package_payload->'files') AS file
        ) END""",
            type_=JSONB,
        )
        statement = (
            select(SkillSubmission)
            .options(defer(SkillSubmission.package_payload), with_expression(SkillSubmission.package_files, summary))
            .order_by(SkillSubmission.updated_at.desc(), SkillSubmission.id.desc())
        )
        if approved_only:
            statement = statement.where(SkillSubmission.status == "approved")
        if created_by is not None:
            statement = statement.where(SkillSubmission.created_by == created_by)
        if not include_packages:
            statement = statement.where(SkillSubmission.package_payload.is_(None))
        return list((await self.db.execute(statement)).scalars())

    async def published_metadata(self) -> "list[dict]":
        """只读取已发布技能的目录字段和调用策略，不加载正文和资源。"""
        statement = (
            select(
                SkillSubmission.id,
                SkillSubmission.slug,
                SkillSubmission.name,
                SkillSubmission.description,
                SkillSubmission.desktop_metadata,
            )
            .where(SkillSubmission.status == "approved")
            .order_by(SkillSubmission.updated_at.desc(), SkillSubmission.id.desc())
        )
        rows = [dict(row) for row in (await self.db.execute(statement)).mappings()]
        for row in rows:
            if not isinstance(row["desktop_metadata"], dict):
                raise MissingSkillCatalogMetadataError(f"Desktop metadata missing for submitted Skill: {row['id']}")
        return rows

    async def get(self, submission_id: str, *, for_update: bool = False) -> SkillSubmission | None:
        """审核写入使用行锁，并刷新同会话缓存。"""
        statement = select(SkillSubmission).where(SkillSubmission.id == submission_id)
        if for_update:
            statement = statement.with_for_update().execution_options(populate_existing=True)
        return (await self.db.execute(statement)).scalar_one_or_none()
