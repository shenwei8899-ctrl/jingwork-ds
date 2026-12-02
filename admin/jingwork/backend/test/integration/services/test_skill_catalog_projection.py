"""真实 PostgreSQL 验证发布投影、权限与目录短事务。"""

import hashlib
from datetime import datetime
from types import SimpleNamespace

import pytest
import pytest_asyncio
import yaml
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from test.integration.services.test_schema_migration_version import _create_isolated_manager, _drop_isolated_schema
from yuxi.services.enterprise_resources import enterprise_skill_catalog
from yuxi.services.skills import desktop_metadata as projection
from yuxi.services.skills.edit import edit_shared_skill_labels
from yuxi.storage.postgres.models_business import Base, Department, Skill, SkillSubmission, User

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


@pytest.fixture(scope="session", autouse=True)
def ensure_live_api_schema():
    """本文件只使用隔离 Schema。"""


@pytest.fixture(scope="session", autouse=True)
def cleanup_test_knowledge_resources():
    """本文件没有知识库副作用。"""
    yield


@pytest.fixture(scope="session", autouse=True)
def cleanup_test_sandboxes():
    """本文件没有沙盒副作用。"""
    yield


@pytest_asyncio.fixture
async def catalog(tmp_path, monkeypatch):
    """为每个测试分配数据库 Schema 与受控共享根。"""
    schema, control, engine, _ = await _create_isolated_manager("pytest_catalog_projection")
    monkeypatch.setenv("YUXI_SKILL_DATA_DIR", str(tmp_path))
    document = tmp_path / "shared" / "portable" / "SKILL.md"
    document.parent.mkdir(parents=True)
    content = "---\nname: portable\ndescription: Example\nmetadata:\n  category: Original\n---\nInstructions.\n"
    document.write_text(content)
    metadata = projection.shared_desktop_metadata_from_content(
        slug="portable", name="Portable", description="Example", source_type="upload", content=content
    )
    try:
        async with engine.begin() as connection:
            await connection.run_sync(
                lambda conn: Base.metadata.create_all(
                    conn, tables=[Department.__table__, User.__table__, Skill.__table__, SkillSubmission.__table__]
                )
            )
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        async with sessions() as db:
            department = Department(name="Catalog fixture")
            db.add(department)
            await db.flush()
            users = []
            for index, role in enumerate(("superadmin", "user", "user")):
                item = User(
                    uid=f"9900000000{index}",
                    username=f"Catalog {index}",
                    password_hash="fixture",
                    role=role,
                    department_id=department.id,
                )
                db.add(item)
                await db.flush()
                users.append(item.id)
            item = Skill(
                slug="portable",
                name="Portable",
                description="Example",
                source_type="upload",
                dir_path="shared/portable",
                desktop_metadata=metadata,
                enabled=True,
                share_config={
                    "version": 2,
                    "read_scope": {"access_level": "global", "department_ids": [], "user_uids": []},
                    "manage_scope": None,
                },
            )
            db.add(item)
            db.add(
                SkillSubmission(
                    id="approved",
                    slug="reviewed",
                    name="Reviewed",
                    description="Reviewed example",
                    content="Instructions.",
                    package_payload=None,
                    desktop_metadata={},
                    content_hash="a" * 64,
                    created_by="fixture",
                    submitted_by="Fixture",
                    status="approved",
                    scan_report={},
                )
            )
            await db.commit()
        yield SimpleNamespace(sessions=sessions, engine=engine, users=users, document=document, metadata=metadata)
    finally:
        await _drop_isolated_schema(schema, control, engine)


async def read_catalog(catalog, index=1):
    """每次读取使用独立请求会话，保持真实身份查询事务。"""
    async with catalog.sessions() as db:
        user = await db.get(User, catalog.users[index])
        result = await enterprise_skill_catalog(db, user)
        assert not db.in_transaction()
        assert catalog.engine.pool.checkedout() == 0
        return result


async def test_catalog_releases_connection_and_never_parses_files(catalog, monkeypatch):
    """热路径只读已发布数据，不依赖共享目录或 YAML 处理。"""

    def forbidden(*_args, **_kwargs):
        raise AssertionError("request parsed published skill content")

    with monkeypatch.context() as patch:
        patch.setattr(yaml, "safe_load", forbidden)
        patch.setattr(projection, "read_shared_desktop_metadata", forbidden)
        rows = await read_catalog(catalog)
    assert {item["id"] for item in rows} == {"approved", "shared:portable"}
    assert next(item for item in rows if item["slug"] == "portable")["category"] == "Original"
    assert all("desktop_metadata" not in item and "content" not in item for item in rows)


async def test_permission_disable_and_withdrawal_change_next_request(catalog):
    """授权与发布状态不进入投影，相同 slug 的审核副本不能旁路共享权限。"""
    async with catalog.sessions() as db:
        item = await db.scalar(select(Skill).where(Skill.slug == "portable"))
        item.share_config = {
            "version": 2,
            "read_scope": {"access_level": "user", "department_ids": [], "user_uids": ["99000000002"]},
            "manage_scope": None,
        }
        approved = await db.get(SkillSubmission, "approved")
        approved.slug = "portable"
        await db.commit()
    assert await read_catalog(catalog, 1) == []
    assert [row["id"] for row in await read_catalog(catalog, 2)] == ["shared:portable"]
    async with catalog.sessions() as db:
        item = await db.scalar(select(Skill).where(Skill.slug == "portable"))
        item.enabled = False
        await db.commit()
    assert await read_catalog(catalog, 2) == []
    async with catalog.sessions() as db:
        approved = await db.get(SkillSubmission, "approved")
        approved.slug = "reviewed"
        approved.status = "withdrawn"
        await db.commit()
    assert await read_catalog(catalog, 2) == []


async def test_edit_commit_failure_restores_file_and_published_metadata(catalog, monkeypatch):
    """事务失败恢复文件，owning rollback 保留旧投影，重试后发布新分类。"""
    previous = catalog.document.read_bytes()
    revision = hashlib.sha256(previous).hexdigest()
    async with catalog.sessions() as db:
        operator = await db.get(User, catalog.users[0])

        async def fail_commit():
            raise RuntimeError("injected catalog commit failure")

        with monkeypatch.context() as patch:
            patch.setattr(db, "commit", fail_commit)
            with pytest.raises(RuntimeError, match="injected catalog commit failure"):
                await edit_shared_skill_labels(
                    db,
                    slug="portable",
                    library="Updated",
                    category="Updated",
                    expected_revision=revision,
                    operator=operator,
                )
        await db.rollback()
    assert catalog.document.read_bytes() == previous
    async with catalog.sessions() as db:
        item = await db.scalar(select(Skill).where(Skill.slug == "portable"))
        assert item.desktop_metadata == catalog.metadata
        operator = await db.get(User, catalog.users[0])
        await edit_shared_skill_labels(
            db, slug="portable", library="Updated", category="Updated", expected_revision=revision, operator=operator
        )
    row = next(item for item in await read_catalog(catalog) if item["slug"] == "portable")
    assert row["category"] == row["library"] == "Updated"
    assert "category: Updated" in catalog.document.read_text()


async def test_backfill_closes_read_session_preserves_order_and_replays(catalog, monkeypatch):
    """回填不持读取连接处理文件，审核只提取 frontmatter，重复执行不重建。"""
    stamp = datetime(2026, 11, 1)
    async with catalog.sessions() as db:
        item = await db.scalar(select(Skill).where(Skill.slug == "portable"))
        item.desktop_metadata = None
        item.updated_at = stamp
        submitted = await db.get(SkillSubmission, "approved")
        submitted.desktop_metadata = None
        submitted.package_payload = {
            "frontmatter": "name: reviewed\ndescription: Example\nmetadata:\n  category: Reviewed\n",
            "files": [{"path": "large.bin", "data": "unneeded resource bytes"}],
        }
        submitted.updated_at = stamp
        await db.commit()
    original = projection.read_shared_desktop_metadata
    reads = []

    def observe(skill):
        assert catalog.engine.pool.checkedout() == 0
        reads.append(skill.slug)
        return original(skill)

    monkeypatch.setattr(projection, "read_shared_desktop_metadata", observe)
    manager = SimpleNamespace(async_engine=catalog.engine)
    await projection.backfill_desktop_metadata(manager)
    await projection.backfill_desktop_metadata(manager)
    assert reads == ["portable"]
    async with catalog.sessions() as db:
        item = await db.scalar(select(Skill).where(Skill.slug == "portable"))
        submitted = await db.get(SkillSubmission, "approved")
        assert item.desktop_metadata == catalog.metadata
        assert item.updated_at == submitted.updated_at == stamp
        assert submitted.desktop_metadata["category"] == "Reviewed"
        assert "files" not in submitted.desktop_metadata["package"]


async def test_missing_projection_reports_503_without_request_fallback(catalog):
    """缺少迁移数据不会触发请求期重建。"""
    async with catalog.sessions() as db:
        item = await db.scalar(select(Skill).where(Skill.slug == "portable"))
        item.desktop_metadata = None
        await db.commit()
    with pytest.raises(HTTPException) as error:
        await read_catalog(catalog)
    assert error.value.status_code == 503
