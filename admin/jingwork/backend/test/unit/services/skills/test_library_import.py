"""旧技能库完整迁移、现有发布版本保留与幂等行为。"""

from types import SimpleNamespace

import pytest
import yaml
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from yuxi.services.skills import library_import
from yuxi.permissions import ResourcePermission, normalize_permission_config, resolve_skill_permission
from yuxi.services.skills.desktop_metadata import submission_desktop_metadata
from yuxi.services.skills.package import split_skill_frontmatter
from yuxi.storage.postgres.models_business import Skill, SkillSubmission


def entry():
    """返回包含二进制资源的迁移输入。"""
    return {
        "slug": "portable",
        "name": "技能中文名称",
        "description": "Example",
        "content": "Archived instructions.",
        "category": "业务分类",
        "package": {
            "frontmatter": "name: portable\ndescription: Example",
            "files": [{"path": "asset.bin", "data": "AP8="}],
        },
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("approved", [False, True])
async def test_import_preserves_complete_published_versions_and_skips_managed_rows(monkeypatch, tmp_path, approved):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    monkeypatch.setattr(library_import, "get_skills_root_dir", lambda: tmp_path)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Skill.__table__.create)
            await connection.run_sync(SkillSubmission.__table__.create)
        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            if approved:
                skill = entry()
                db.add(
                    SkillSubmission(
                        id="approved",
                        slug=skill["slug"],
                        name="用户更新的名称",
                        description=skill["description"],
                        content="Latest published instructions.",
                        package_payload={
                            **skill["package"],
                            "files": [{"path": "current.bin", "data": "Y3VycmVudA==", "executable": True}],
                        },
                        content_hash="current",
                        desktop_metadata=submission_desktop_metadata(skill["package"]),
                        created_by="fixture",
                        submitted_by="Fixture",
                        status="approved",
                        scan_report={},
                    )
                )
                await db.commit()
            operator = SimpleNamespace(uid="fixture", role="admin")
            result = await library_import.import_skill_library(
                db, library="竞网技能库", items=[entry()], operator=operator
            )
            assert result == [{"slug": "portable", "status": "imported", "preserved_approved": approved}]
            document = (tmp_path / "portable" / "SKILL.md").read_text()
            header, body = split_skill_frontmatter(document)
            assert yaml.safe_load(header)["metadata"] == {"library": "竞网技能库", "category": "业务分类"}
            assert ("Latest published instructions." if approved else "Archived instructions.") in body
            asset = tmp_path / "portable" / ("current.bin" if approved else "asset.bin")
            assert asset.read_bytes() == (b"current" if approved else b"\x00\xff")
            if approved:
                assert asset.stat().st_mode & 0o111
            (tmp_path / "portable" / "SKILL.md").write_text(document + "Administrator edits.")
            result = await library_import.import_skill_library(
                db, library="竞网技能库", items=[entry()], operator=operator
            )
            assert result == [{"slug": "portable", "status": "preserved"}]
            assert (tmp_path / "portable" / "SKILL.md").read_text().endswith("Administrator edits.")
            rows = (await db.execute(select(Skill))).scalars().all()
            assert len(rows) == 1
            assert rows[0].desktop_metadata["available"] is True
            assert rows[0].desktop_metadata["library"] == "竞网技能库"
            assert rows[0].desktop_metadata["category"] == "业务分类"
            assert yaml.safe_load(rows[0].desktop_metadata["package"]["frontmatter"])["name"] == "portable"
            assert normalize_permission_config(rows[0].share_config, strict=True)["version"] == 2
            assert (
                resolve_skill_permission(SimpleNamespace(uid="another-user", role="user", department_id=None), rows[0])
                == ResourcePermission.READ
            )
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_import_rejects_non_administrator_before_creating_files(tmp_path, monkeypatch):
    monkeypatch.setattr(library_import, "get_skills_root_dir", lambda: tmp_path)
    with pytest.raises(PermissionError):
        await library_import.import_skill_library(
            None, library="竞网技能库", items=[entry()], operator=SimpleNamespace(role="user")
        )
    assert list(tmp_path.iterdir()) == []


@pytest.mark.asyncio
async def test_lost_commit_acknowledgement_preserves_files_and_committed_row(monkeypatch, tmp_path):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    monkeypatch.setattr(library_import, "get_skills_root_dir", lambda: tmp_path)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Skill.__table__.create)
            await connection.run_sync(SkillSubmission.__table__.create)
        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            commit = db.commit

            async def commit_then_disconnect():
                await commit()
                raise ConnectionError("commit acknowledgement lost")

            monkeypatch.setattr(db, "commit", commit_then_disconnect)
            operator = SimpleNamespace(uid="fixture", role="admin")
            with pytest.raises(RuntimeError, match="提交结果未知"):
                await library_import.import_skill_library(db, library="竞网技能库", items=[entry()], operator=operator)
            assert (tmp_path / "portable" / "asset.bin").read_bytes() == b"\x00\xff"
            assert (await db.execute(select(Skill))).scalar_one().slug == "portable"
            assert (await db.execute(select(Skill))).scalar_one().desktop_metadata["library"] == "竞网技能库"
            result = await library_import.import_skill_library(
                db, library="竞网技能库", items=[entry()], operator=operator
            )
            assert result == [{"slug": "portable", "status": "preserved"}]
    finally:
        await engine.dispose()
