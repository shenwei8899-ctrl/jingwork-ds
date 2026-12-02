"""目录投影的真实 PostgreSQL 迁移、读取事务和即时授权验证。"""

from unittest.mock import patch

import pytest
from sqlalchemy import text, update
from sqlalchemy.ext.asyncio import async_sessionmaker

from test.integration.services.test_schema_migration_version import (
    _create_isolated_manager,
    _drop_isolated_schema,
    cleanup_test_knowledge_resources as cleanup_test_knowledge_resources,
    cleanup_test_sandboxes as cleanup_test_sandboxes,
    ensure_live_api_schema as ensure_live_api_schema,
)
from yuxi.services.enterprise_resources import enterprise_skill_catalog
from yuxi.services.skills import shared
from yuxi.services.skills.desktop_metadata import backfill_desktop_metadata
from yuxi.storage.postgres.models_business import Skill, SkillSubmission, User

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


async def test_v16_backfill_replay_and_catalog_without_file_reads(tmp_path, monkeypatch):
    """缺投影拒绝升级，回填可重放且热路径不接触文件、及时结束事务。"""
    schema, control, engine, manager = await _create_isolated_manager("pytest_catalog")
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Skill.__table__.create)
            await connection.run_sync(SkillSubmission.__table__.create)
            for table in ("skills", "skill_submissions"):
                await connection.execute(text(f"ALTER TABLE {table} DROP COLUMN desktop_metadata"))
        await manager.create_schema_version_table()
        await manager.record_schema_version("business", 16)
        await manager.prepare_skill_desktop_metadata()
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        root = tmp_path / "shared" / "portable"
        root.mkdir(parents=True)
        (root / "SKILL.md").write_text(
            "---\nname: portable\ndescription: Example\nmetadata:\n  category: Office\n---\nInstructions."
        )
        monkeypatch.setattr(shared, "get_skill_data_dir", lambda: tmp_path)
        scope = {
            "version": 2,
            "read_scope": {"access_level": "user", "user_uids": ["viewer"], "department_ids": []},
            "manage_scope": None,
        }
        async with sessions() as db:
            db.add(
                Skill(
                    slug="portable",
                    name="Portable",
                    description="Example",
                    source_type="upload",
                    dir_path="shared/portable",
                    share_config=scope,
                    enabled=True,
                )
            )
            for identifier, slug in (("shadow", "portable"), ("standalone", "standalone")):
                db.add(
                    SkillSubmission(
                        id=identifier,
                        slug=slug,
                        name=slug,
                        description="Example",
                        content="body",
                        package_payload={"frontmatter": f"name: {slug}\n", "files": []},
                        content_hash=identifier,
                        created_by="fixture",
                        submitted_by="fixture",
                        status="approved",
                        scan_report={},
                    )
                )
            await db.commit()
        with pytest.raises(RuntimeError, match="incomplete"):
            await manager.complete_skill_desktop_metadata()
        assert (await manager.get_schema_versions())["business"] == 16
        timestamps = {}
        async with engine.connect() as connection:
            for table in ("skills", "skill_submissions"):
                timestamps[table] = list(
                    await connection.execute(text(f"SELECT slug, updated_at FROM {table} ORDER BY id"))
                )
        await backfill_desktop_metadata(manager)
        await manager.complete_skill_desktop_metadata()
        assert (await manager.get_schema_versions())["business"] == 17
        async with engine.connect() as connection:
            for table in timestamps:
                assert (
                    list(await connection.execute(text(f"SELECT slug, updated_at FROM {table} ORDER BY id")))
                    == timestamps[table]
                )
        with patch(
            "yuxi.services.skills.desktop_metadata.read_shared_desktop_metadata", side_effect=AssertionError("scan")
        ):
            await manager.prepare_skill_desktop_metadata()
            await backfill_desktop_metadata(manager)
            await manager.complete_skill_desktop_metadata()
        async with engine.connect() as connection:
            for table in timestamps:
                assert (
                    list(await connection.execute(text(f"SELECT slug, updated_at FROM {table} ORDER BY id")))
                    == timestamps[table]
                )
        user = User(uid="viewer", role="user")
        with (
            patch("pathlib.Path.read_text", side_effect=AssertionError("file")),
            patch("yaml.safe_load", side_effect=AssertionError("yaml")),
        ):
            async with sessions() as db:
                rows = {item["slug"]: item for item in await enterprise_skill_catalog(db, user)}
                assert not db.in_transaction()
                assert set(rows) == {"portable", "standalone"}
                assert rows["portable"]["id"] == "shared:portable"
                assert rows["portable"]["category"] == "Office"
            async with sessions() as db:
                await db.execute(update(Skill).values(enabled=False))
                await db.commit()
                rows = await enterprise_skill_catalog(db, user)
                assert [item["slug"] for item in rows] == ["standalone"]
                await db.execute(update(SkillSubmission).values(status="withdrawn"))
                await db.commit()
                assert await enterprise_skill_catalog(db, user) == []
                await db.execute(update(Skill).values(enabled=True, share_config={**scope, "read_scope": None}))
                await db.commit()
                assert await enterprise_skill_catalog(db, user) == []
    finally:
        await _drop_isolated_schema(schema, control, engine)


@pytest.mark.parametrize("table", ["skills", "skill_submissions"])
@pytest.mark.parametrize("value", ["NULL", "'null'::jsonb", "'[]'::jsonb", "'1'::jsonb"])
async def test_metadata_migration_refuses_future_schema_and_invalid_json(table, value):
    """未知版本、空投影及非对象 JSON 不能被标记为当前业务 Schema。"""
    schema, control, engine, manager = await _create_isolated_manager("pytest_catalog_guard")
    try:
        async with engine.begin() as connection:
            for source in ("skills", "skill_submissions"):
                await connection.execute(text(f"CREATE TABLE {source} (desktop_metadata JSONB)"))
            await connection.execute(text(f"INSERT INTO {table} VALUES ({value})"))
        await manager.create_schema_version_table()
        await manager.record_schema_version("business", 16)
        with pytest.raises(RuntimeError, match="incomplete"):
            await manager.complete_skill_desktop_metadata()
        assert (await manager.get_schema_versions())["business"] == 16
        await manager.record_schema_version("business", 18)
        with pytest.raises(RuntimeError, match="Unsupported"):
            await manager.prepare_skill_desktop_metadata()
        with pytest.raises(RuntimeError, match="Unsupported"):
            await manager.complete_skill_desktop_metadata()
        assert (await manager.get_schema_versions())["business"] == 18
    finally:
        await _drop_isolated_schema(schema, control, engine)


async def test_fresh_schema_metadata_migration_and_replay():
    """新库经实际建表和历史包迁移后发布 17，重复执行保持完整。"""
    schema, control, engine, manager = await _create_isolated_manager("pytest_catalog_fresh")
    try:
        await manager.create_business_tables()
        await manager.create_schema_version_table()
        await manager.record_schema_version("business", 15)
        await manager.upgrade_skill_packages()
        for _ in range(2):
            await manager.prepare_skill_desktop_metadata()
            await backfill_desktop_metadata(manager)
            await manager.complete_skill_desktop_metadata()
            assert (await manager.get_schema_versions())["business"] == 17
    finally:
        await _drop_isolated_schema(schema, control, engine)
