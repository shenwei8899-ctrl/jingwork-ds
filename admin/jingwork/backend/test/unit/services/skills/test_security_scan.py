"""Skill 上传与审批不依赖安全扫描。"""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from yuxi.services.skills import security_scan, submissions


async def test_legacy_scan_returns_disabled_without_launching_process(monkeypatch):
    launch = AsyncMock(side_effect=AssertionError("scanner must not run"))
    monkeypatch.setattr(asyncio, "create_subprocess_exec", launch)
    assert await security_scan.scan_markdown_skill({}) == {"status": "skipped", "reason": "disabled"}
    launch.assert_not_called()


async def test_submission_does_not_invoke_scanner(monkeypatch):
    launch = AsyncMock(side_effect=AssertionError("scanner must not run"))
    monkeypatch.setattr(submissions, "scan_markdown_skill", launch)
    repo = SimpleNamespace(create=AsyncMock(side_effect=lambda values: SimpleNamespace(**values)))
    monkeypatch.setattr(submissions, "SkillSubmissionRepository", lambda db: repo)
    db = SimpleNamespace(commit=AsyncMock())
    item = await submissions.submit_skill(
        db,
        SimpleNamespace(uid="author", username="Author"),
        {"slug": "sample", "name": "Sample", "description": "", "content": "Body"},
    )
    assert item.status == "pending"
    assert item.scan_report == {"status": "skipped", "reason": "disabled"}
    assert item.desktop_metadata == {}
    db.commit.assert_awaited_once()
    launch.assert_not_called()


async def test_complete_submission_retains_catalog_metadata_across_review_states(monkeypatch):
    """不可变版本保存分类与前置元数据，目录投影不包含正文和资源字节。"""
    repo = SimpleNamespace(create=AsyncMock(side_effect=lambda values: SimpleNamespace(**values)))
    monkeypatch.setattr(submissions, "SkillSubmissionRepository", lambda db: repo)
    db = SimpleNamespace(commit=AsyncMock())
    frontmatter = "name: sample\ndescription: Example\nmetadata:\n  library: Work\n  category: Documents\n"
    item = await submissions.submit_skill(
        db,
        SimpleNamespace(uid="author", username="Author"),
        {
            "slug": "sample",
            "name": "Sample",
            "description": "Example",
            "content": "Private instructions.",
            "package": {"frontmatter": frontmatter, "files": [{"path": "asset.bin", "data": "AP8="}]},
        },
    )
    expected = {"library": "Work", "category": "Documents", "package": {"frontmatter": frontmatter}}
    assert item.desktop_metadata == expected
    assert item.package_payload["files"] == [{"path": "asset.bin", "data": "AP8="}]
    repo.get = AsyncMock(return_value=item)
    for status, comment in (("approved", ""), ("withdrawn", "Remove publication")):
        await submissions.review_skill(
            db, SimpleNamespace(uid="admin", role="admin"), item.id, status=status, comment=comment
        )
        assert item.status == status and item.desktop_metadata == expected


@pytest.mark.parametrize("scan_status", ["pending", "failed", "skipped"])
async def test_approval_is_independent_of_legacy_scan_status(monkeypatch, scan_status):
    item = SimpleNamespace(scan_report={"status": scan_status})
    repo = SimpleNamespace(get=AsyncMock(return_value=item))
    monkeypatch.setattr(submissions, "SkillSubmissionRepository", lambda db: repo)
    result = await submissions.review_skill(
        SimpleNamespace(commit=AsyncMock()),
        SimpleNamespace(uid="admin", role="admin"),
        "submission",
        status="approved",
        comment="",
    )
    assert result.status == "approved" and result.reviewed_by == "admin"
