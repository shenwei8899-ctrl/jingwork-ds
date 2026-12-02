"""真实 HTTP 验证发布投影更新与目录授权失效。"""

import uuid

import pytest
import yaml
from sqlalchemy import delete, select

from test.integration.api.test_octop_experts import accounts  # noqa: F401
from yuxi.storage.postgres.models_business import Skill, SkillSubmission

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


@pytest.fixture(scope="session", autouse=True)
def cleanup_test_knowledge_resources():
    """本文件没有知识库副作用。"""
    yield


@pytest.fixture(scope="session", autouse=True)
def cleanup_test_sandboxes():
    """本文件没有沙盒副作用。"""
    yield


async def test_catalog_publication_edit_revocation_disable_and_withdrawal(test_client, accounts):  # noqa: F811
    """发布和编辑更新投影，撤权、停用及撤回在下一次 HTTP 读取生效。"""
    sessions, users, headers = accounts
    slug = "cproj-" + uuid.uuid4().hex[:10]
    content = f"---\nname: {slug}\ndescription: Catalog fixture\nmetadata:\n  category: Initial\n---\nInstructions.\n"
    shared_id = "shared:" + slug
    submission_id = None
    installed = False

    async def catalog(index):
        response = await test_client.get("/api/enterprise/skills", headers=headers[index])
        assert response.status_code == 200, response.text
        return {item["id"]: item for item in response.json()["data"] if item["slug"] == slug}

    async def review(status):
        response = await test_client.post(
            f"/api/system/skill-submissions/{submission_id}/review",
            headers=headers[0],
            json={"status": status, "comment": "Catalog fixture review"},
        )
        assert response.status_code == 200, response.text

    try:
        prepared = await test_client.post(
            "/api/skills/import/prepare",
            headers=headers[0],
            files={"file": ("SKILL.md", content.encode(), "text/markdown")},
        )
        assert prepared.status_code == 200, prepared.text
        confirmed = await test_client.post(
            f"/api/skills/install-drafts/{prepared.json()['data']['draft_id']}/confirm",
            headers=headers[0],
            json={"slugs": [slug], "share_config": {"version": 2, "read_scope": {"access_level": "global"}}},
        )
        assert confirmed.status_code == 200, confirmed.text
        installed = True
        assert (await catalog(1))[shared_id]["category"] == "Initial"

        submitted = await test_client.post(
            "/api/skills/package-submissions",
            headers=headers[1],
            json={
                "slug": slug,
                "name": slug,
                "description": "Catalog fixture",
                "content": "Reviewed instructions.",
                "package": {
                    "frontmatter": f"name: {slug}\ndescription: Catalog fixture\nmetadata:\n  category: Reviewed\n",
                    "files": [],
                },
            },
        )
        assert submitted.status_code == 200, submitted.text
        submission_id = submitted.json()["data"]["id"]
        await review("approved")
        assert set(await catalog(1)) == {shared_id}

        snapshot = await test_client.get(
            f"/api/system/skills/{slug}/file", params={"path": "SKILL.md"}, headers=headers[0]
        )
        assert snapshot.status_code == 200, snapshot.text
        labeled = await test_client.put(
            f"/api/system/skills/{slug}/labels",
            headers=headers[0],
            json={
                "library": "Fixture",
                "category": "Updated",
                "expected_revision": snapshot.json()["data"]["revision"],
            },
        )
        assert labeled.status_code == 200, labeled.text
        row = (await catalog(1))[shared_id]
        assert row["library"] == "Fixture" and row["category"] == "Updated"

        edited = await test_client.put(
            f"/api/system/skills/{slug}/dependencies",
            headers=headers[0],
            json={
                "tool_dependencies": [],
                "mcp_dependencies": [],
                "skill_dependencies": [],
                "expected_revision": labeled.json()["data"]["revision"],
            },
        )
        assert edited.status_code == 200, edited.text
        frontmatter = yaml.safe_load((await catalog(1))[shared_id]["package"]["frontmatter"])
        assert frontmatter["tool_dependencies"] == []
        async with sessions() as db:
            stored = await db.scalar(select(Skill).where(Skill.slug == slug))
            assert stored.desktop_metadata["category"] == "Updated"
            assert (
                stored.desktop_metadata["package"]["frontmatter"]
                == (await catalog(1))[shared_id]["package"]["frontmatter"]
            )

        restricted = await test_client.put(
            f"/api/system/skills/{slug}/share-config",
            headers=headers[0],
            json={"share_config": {"version": 2, "read_scope": {"access_level": "user", "user_uids": [users[2].uid]}}},
        )
        assert restricted.status_code == 200, restricted.text
        assert await catalog(1) == {}, "同名审核副本不能绕过共享目录撤权"
        assert set(await catalog(2)) == {shared_id}
        denied = await test_client.get(f"/api/enterprise/skills/{shared_id}", headers=headers[1])
        assert denied.status_code == 404, denied.text
        shadowed = await test_client.get(f"/api/enterprise/skills/{submission_id}", headers=headers[1])
        assert shadowed.status_code == 404, shadowed.text

        disabled = await test_client.put(
            f"/api/system/skills/{slug}/enabled", headers=headers[0], json={"enabled": False}
        )
        assert disabled.status_code == 200, disabled.text
        assert await catalog(2) == {}
        deleted = await test_client.delete(f"/api/system/skills/{slug}", headers=headers[0])
        assert deleted.status_code == 200, deleted.text
        installed = False
        assert (await catalog(1))[submission_id]["category"] == "Reviewed"
        await review("withdrawn")
        assert await catalog(1) == {}
        withdrawn = await test_client.get(f"/api/enterprise/skills/{submission_id}", headers=headers[1])
        assert withdrawn.status_code == 404, withdrawn.text
    finally:
        if installed:
            deleted = await test_client.delete(f"/api/system/skills/{slug}", headers=headers[0])
            assert deleted.status_code == 200, deleted.text
        async with sessions() as db:
            await db.execute(delete(SkillSubmission).where(SkillSubmission.slug == slug))
            await db.commit()
