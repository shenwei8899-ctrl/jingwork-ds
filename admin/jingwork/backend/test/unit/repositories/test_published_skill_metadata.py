"""技能目录使用 JSON 通用比较器，仅投影审核通过的元数据。"""

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from yuxi.repositories.skill_submission_repository import SkillSubmissionRepository
from yuxi.storage.postgres.models_business import SkillSubmission


@pytest.mark.asyncio
async def test_published_metadata_reads_frontmatter_without_loading_content_or_resources():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    try:
        async with engine.begin() as connection:
            await connection.run_sync(SkillSubmission.__table__.create)
        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            for identifier, status, package in [
                ("ready", "approved", {"frontmatter": "name: portable", "files": [{"data": "binary-resource"}]}),
                ("legacy", "approved", None),
                ("pending", "pending", {"frontmatter": "name: hidden"}),
            ]:
                db.add(
                    SkillSubmission(
                        id=identifier,
                        slug=identifier,
                        name=identifier,
                        description="Example",
                        content="private body",
                        package_payload=package,
                        desktop_metadata={"package": {"frontmatter": package["frontmatter"]}} if package else {},
                        content_hash=identifier,
                        created_by="fixture",
                        submitted_by="Fixture",
                        status=status,
                        scan_report={},
                    )
                )
            await db.commit()
            metadata = {row["id"]: row for row in await SkillSubmissionRepository(db).published_metadata()}
            assert set(metadata) == {"ready", "legacy"}
            assert metadata["ready"] == {
                "id": "ready",
                "slug": "ready",
                "name": "ready",
                "description": "Example",
                "desktop_metadata": {"package": {"frontmatter": "name: portable"}},
            }
            assert metadata["legacy"]["desktop_metadata"] == {}
    finally:
        await engine.dispose()
