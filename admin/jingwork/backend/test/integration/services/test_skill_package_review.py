"""真实 PostgreSQL 校验完整包审核与旧客户端分发隔离。"""

import base64
import uuid

import pytest
from sqlalchemy import inspect, text
from sqlalchemy.ext.asyncio import async_sessionmaker

from test.integration.services.test_schema_migration_version import (
    _create_isolated_manager,
    _drop_isolated_schema,
    cleanup_test_knowledge_resources as cleanup_test_knowledge_resources,
    cleanup_test_sandboxes as cleanup_test_sandboxes,
    ensure_live_api_schema as ensure_live_api_schema,
)
from yuxi.repositories.skill_submission_repository import SkillSubmissionRepository
from yuxi.services.skills.submissions import submit_skill, review_skill, download_skill, serialize_submission
from yuxi.storage.postgres.models_business import SkillSubmission, User


@pytest.mark.integration
async def test_skill_package_migration_preserves_legacy_and_full_review_snapshot():
    """独立 schema 重放旧表迁移并回读完整资源、版本、审批和下载结果。"""
    schema, control, engine, manager = await _create_isolated_manager("pytest_skill_packages")
    try:
        await manager.create_schema_version_table()
        async with engine.begin() as conn:
            await conn.run_sync(lambda sync: SkillSubmission.__table__.create(sync))
            await conn.execute(text("ALTER TABLE skill_submissions DROP COLUMN package_payload"))
            await conn.execute(text("ALTER TABLE skill_submissions ALTER COLUMN slug TYPE VARCHAR(32)"))
            await conn.execute(
                text("""INSERT INTO skill_submissions
                (id,slug,name,description,content,content_hash,created_by,submitted_by,status,scan_report,review_comment,created_at,updated_at)
                VALUES ('legacy','legacy','Legacy','Description','Body','legacy-hash',
                    'user','User','approved','{"status":"completed"}', '', CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)""")
            )
        await manager.record_schema_version("business", 14)
        with pytest.raises(RuntimeError, match="Unsupported business schema"):
            await manager.upgrade_skill_packages()
        await manager.record_schema_version("business", 15)
        await manager.upgrade_skill_packages()
        await manager.upgrade_skill_packages()
        assert (await manager.get_schema_versions())["business"] == 16
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        user = User(uid="package-user", username="Package user", role="user")
        admin = User(uid="package-admin", username="Package admin", role="admin")
        skill = {
            "slug": "skill-" + uuid.uuid4().hex,
            "name": "完整包",
            "description": "Summarize notes",
            "content": "Read references/example.md.",
        }
        skill["package"] = {
            "frontmatter": f"name: {skill['slug']}\ndescription: Summarize notes",
            "files": [
                {"path": "references/example.md", "data": base64.b64encode(b"Example reference").decode()},
                {"path": "assets/data.bin", "data": "AP8qAQ=="},
            ],
        }
        async with sessions() as db:
            item = await submit_skill(db, user, skill)
            assert item.status == "pending"
            assert item.scan_report["status"] == "skipped", item.scan_report
            stored = await db.get(SkillSubmission, item.id)
            assert {file["path"]: file["data"] for file in stored.package_payload["files"]} == {
                file["path"]: file["data"] for file in skill["package"]["files"]
            }
            duplicate = await submit_skill(db, user, skill)
            assert duplicate.id == item.id
            with pytest.raises(PermissionError):
                await review_skill(db, user, item.id, status="approved", comment="")
            with pytest.raises(LookupError):
                await download_skill(db, item.id, include_packages=True)
            metadata = serialize_submission(item, include_content=True, include_package=False)
            assert metadata["format"] == "package" and "package" not in metadata
            assert len(metadata["package_files"]) == 2
            await review_skill(db, admin, item.id, status="approved", comment="Reviewed complete package")
            assert all(
                row.package_files is None
                for row in await SkillSubmissionRepository(db).list(approved_only=True, include_packages=False)
            )
            with pytest.raises(LookupError):
                await download_skill(db, item.id)
            downloaded = await download_skill(db, item.id, include_packages=True)
            assert downloaded["package"] == stored.package_payload
            assert (await download_skill(db, "legacy"))["content"] == "Body"
            modified = {
                **skill,
                "package": {**skill["package"], "files": [{"path": "references/example.md", "data": "Y2hhbmdlZA=="}]},
            }
            next_item = await submit_skill(db, user, modified)
            assert next_item.id != item.id and next_item.status == "pending"
            await review_skill(db, admin, item.id, status="withdrawn", comment="Withdraw test version")
            with pytest.raises(LookupError):
                await download_skill(db, item.id, include_packages=True)
        async with sessions() as catalog_db:
            rows = await SkillSubmissionRepository(catalog_db).list()
            packaged = next(row for row in rows if row.id == next_item.id)
            assert "package_payload" in inspect(packaged).unloaded
            summary = serialize_submission(packaged, metadata_only=True)
            assert summary["format"] == "package"
            assert summary["package_files"] == [{"path": "references/example.md", "bytes": 7, "executable": False}]
            assert "package_payload" in inspect(packaged).unloaded
    finally:
        await _drop_isolated_schema(schema, control, engine)
