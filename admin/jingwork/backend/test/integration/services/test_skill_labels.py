"""真实 PostgreSQL、根文件和 HTTP 分类管理结果。"""

import asyncio
import hashlib
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import async_sessionmaker

from test.integration.services.test_schema_migration_version import (
    _create_isolated_manager,
    _drop_isolated_schema,
    cleanup_test_knowledge_resources as cleanup_test_knowledge_resources,
    cleanup_test_sandboxes as cleanup_test_sandboxes,
    ensure_live_api_schema as ensure_live_api_schema,
)
from yuxi.agents.toolkits import service as tool_service
from yuxi.services.skills import catalog, edit, shared
from yuxi.services.skills.package import parse_skill_markdown, split_skill_frontmatter
from yuxi.services.enterprise_resources import enterprise_skill_catalog
from yuxi.storage.postgres.models_business import Skill, SkillSubmission, User
from server.routers.skill_router import skills, user_skills
from server.utils.auth_middleware import get_db, get_required_user


@pytest.mark.integration
async def test_labels_http_concurrency_permissions_and_desktop_catalog(tmp_path, monkeypatch):
    """并发分类写入只接受同版本的一次保存，管理端与桌面读取一致。"""
    schema, control, engine, _manager = await _create_isolated_manager("pytest_skill_labels")
    try:
        async with engine.begin() as connection:
            await connection.run_sync(lambda sync: Skill.__table__.create(sync))
            await connection.run_sync(lambda sync: SkillSubmission.__table__.create(sync))
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        owner = User(uid="owner", role="user")
        viewer = User(uid="viewer", role="user")
        stranger = User(uid="stranger", role="user")
        current_user = owner
        monkeypatch.setattr(edit, "get_skill_data_dir", lambda: tmp_path)
        monkeypatch.setattr(shared, "get_skill_data_dir", lambda: tmp_path)
        monkeypatch.setattr(shared, "get_enabled_mcp_server_slugs", AsyncMock(return_value=[]))
        monkeypatch.setattr(tool_service, "get_tool_metadata", lambda: [])
        monkeypatch.setattr(catalog, "list_personal_skills", AsyncMock(return_value=[]))
        root = tmp_path / "shared" / "demo"
        root.mkdir(parents=True)
        before = (
            "---\nname: Package name\nslug: demo\ndescription: Package description\n"
            "metadata:\n  author: retained\n---\n# Keep body\n"
        )
        (root / "SKILL.md").write_text(before)
        (root / "data.bin").write_bytes(b"\x00\xff")
        async with sessions() as db:
            db.add(
                Skill(
                    slug="demo",
                    name="demo",
                    description="Demo",
                    source_type="upload",
                    dir_path="shared/demo",
                    enabled=True,
                    created_by="owner",
                    tool_dependencies=[],
                    mcp_dependencies=[],
                    skill_dependencies=[],
                    share_config={
                        "version": 2,
                        "read_scope": {"access_level": "user", "user_uids": ["owner", "viewer"], "department_ids": []},
                        "manage_scope": {"access_level": "user", "user_uids": ["owner"], "department_ids": []},
                    },
                )
            )
            await db.commit()

        async def request_db():
            """每个 HTTP 请求持有独立事务，退出时释放行锁。"""
            async with sessions() as db:
                yield db

        app = FastAPI()
        app.include_router(skills, prefix="/api")
        app.include_router(user_skills, prefix="/api")
        app.dependency_overrides[get_db] = request_db
        app.dependency_overrides[get_required_user] = lambda: current_user
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            read = await client.get("/api/system/skills/demo/file", params={"path": "SKILL.md"})
            assert read.status_code == 200, read.text
            revision = read.json()["data"]["revision"]
            assert revision == hashlib.sha256(before.encode()).hexdigest()
            payload = {"library": "竞网技能库", "category": "GEO 优化", "expected_revision": revision}
            current_user = viewer
            denied = await client.put("/api/system/skills/demo/labels", json=payload)
            assert denied.status_code == 404 and (root / "SKILL.md").read_text() == before
            current_user = stranger
            assert (await client.get("/api/skills")).json()["data"] == []
            assert (await client.put("/api/system/skills/demo/labels", json=payload)).status_code == 404
            current_user = owner
            assert (
                await client.put("/api/system/skills/demo/labels", json={**payload, "category": "x" * 121})
            ).status_code == 422
            outcomes = await asyncio.gather(
                client.put("/api/system/skills/demo/labels", json=payload),
                client.put("/api/system/skills/demo/labels", json={**payload, "category": "办公与数据工具"}),
            )
            assert sorted(response.status_code for response in outcomes) == [200, 409]
            winner = next(response.json()["data"]["skill"] for response in outcomes if response.status_code == 200)
            saved = (root / "SKILL.md").read_text()
            assert split_skill_frontmatter(saved)[1] == split_skill_frontmatter(before)[1]
            assert parse_skill_markdown(saved)[3]["metadata"]["author"] == "retained"
            assert (root / "data.bin").read_bytes() == b"\x00\xff"
            cards = (await client.get("/api/skills")).json()["data"]
            assert cards[0]["library"] == winner["library"] and cards[0]["category"] == winner["category"]
            current_user = viewer
            async with sessions() as db:
                desktop = await enterprise_skill_catalog(db, viewer)
            assert desktop[0]["library"] == winner["library"] and desktop[0]["category"] == winner["category"]
            assert desktop[0]["available"] is True
            current_user = owner
            read = await client.get("/api/system/skills/demo/file", params={"path": "SKILL.md"})
            cleared = await client.put(
                "/api/system/skills/demo/labels",
                json={"library": "", "category": "", "expected_revision": read.json()["data"]["revision"]},
            )
            assert cleared.status_code == 200
            assert "category" not in cleared.json()["data"]["skill"]
            async with sessions() as db:
                row = await shared.get_skill_or_raise(db, "demo")
                assert row.enabled and row.created_by == "owner" and row.description == "Demo"
    finally:
        await _drop_isolated_schema(schema, control, engine)
