"""共享 Skill 在线编辑的文件与索引结果。"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

import pytest
from yuxi.agents.toolkits import service as tool_service
from yuxi.services import artifact_service
from yuxi.services.skills import edit as edit_service
from yuxi.services.skills import projection as projection_service
from yuxi.services.skills import shared as skill_service
from yuxi.storage.postgres.models_business import Skill, User


class _Session:
    def __init__(self, *, fail_commit: bool = False):
        self.fail_commit = fail_commit

    async def commit(self):
        if self.fail_commit:
            raise RuntimeError("database commit failed")


def _setup_shared_skill(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    skill_dir = tmp_path / "shared" / "demo"
    skill_dir.mkdir(parents=True)
    content = "---\nname: demo\nslug: demo\ndescription: old\n---\n# Old\n"
    (skill_dir / "SKILL.md").write_text(content, encoding="utf-8")
    item = Skill(
        slug="demo",
        name="demo",
        description="old",
        source_type="upload",
        dir_path="shared/demo",
        enabled=True,
        created_by="owner",
        share_config={
            "version": 2,
            "read_scope": {"access_level": "user", "user_uids": ["owner"], "department_ids": []},
            "manage_scope": {"access_level": "user", "user_uids": ["owner"], "department_ids": []},
        },
        tool_dependencies=[],
        mcp_dependencies=[],
        skill_dependencies=[],
    )

    class FakeRepo:
        def __init__(self, _db):
            pass

        async def get_by_slug(self, slug, *, for_update=False):
            assert slug == "demo" and for_update
            return item

        async def update_metadata(self, target, *, name, description, updated_by):
            target.name = name
            target.description = description
            target.updated_by = updated_by
            return target

        async def set_desktop_metadata(self, target, metadata):
            target.desktop_metadata = metadata
            return target

        async def update_dependencies(
            self, target, *, tool_dependencies, mcp_dependencies, skill_dependencies, updated_by
        ):
            target.tool_dependencies = tool_dependencies
            target.mcp_dependencies = mcp_dependencies
            target.skill_dependencies = skill_dependencies
            target.updated_by = updated_by
            return target

    async def accessible(_db, _user):
        return [item]

    async def mcps(db=None):
        return []

    monkeypatch.setattr(edit_service, "get_skill_data_dir", lambda: tmp_path)
    monkeypatch.setattr(edit_service, "SkillRepository", FakeRepo)
    monkeypatch.setattr(FakeRepo, "list_enabled_readable", accessible, raising=False)
    monkeypatch.setattr(tool_service, "get_tool_metadata", lambda: [])
    monkeypatch.setattr(skill_service, "get_enabled_mcp_server_slugs", mcps)
    return skill_dir, item, content


def _user(uid: str) -> User:
    return User(uid=uid, role="user")


def test_shared_artifact_source_ignores_personal_override_and_rejects_links(tmp_path, monkeypatch):
    """同名个人源不改变共享 artifact 来源，链接不能逃离共享目录。"""
    skill_dir, item, _old = _setup_shared_skill(tmp_path, monkeypatch)
    personal_dir = tmp_path / "personal" / "demo"
    personal_dir.mkdir(parents=True)
    (skill_dir / "notes.txt").write_text("shared", encoding="utf-8")
    (personal_dir / "notes.txt").write_text("personal", encoding="utf-8")
    target = tmp_path / "download.txt"
    target.write_bytes(b"")

    artifact_service._copy_skill_file_to_path(item, "notes.txt", str(target), 1024)
    assert target.read_text(encoding="utf-8") == "shared"
    (skill_dir / "link.txt").symlink_to(personal_dir / "notes.txt")
    with pytest.raises(PermissionError):
        artifact_service._copy_skill_file_to_path(item, "link.txt", str(target), 1024)
    assert target.read_text(encoding="utf-8") == "shared"


@pytest.mark.asyncio
async def test_shared_node_create_commit_failure_removes_new_file(tmp_path, monkeypatch):
    """数据库提交失败时，新文件不能留在正式共享来源。"""
    skill_dir, item, _old = _setup_shared_skill(tmp_path, monkeypatch)

    async def manageable(_db, _user, _slug, *, for_update=False):
        assert for_update
        return item

    monkeypatch.setattr(edit_service, "get_manageable_skill_or_raise", manageable)
    with pytest.raises(RuntimeError, match="database commit failed"):
        await edit_service.create_skill_node(
            _Session(fail_commit=True),
            slug="demo",
            relative_path="new.txt",
            is_dir=False,
            content="new",
            operator=_user("owner"),
        )
    assert not (skill_dir / "new.txt").exists()


@pytest.mark.asyncio
async def test_shared_node_delete_commit_failure_restores_file(tmp_path, monkeypatch):
    """删除提交失败时，原文件仍可从共享目录读取。"""
    skill_dir, item, _old = _setup_shared_skill(tmp_path, monkeypatch)
    (skill_dir / "notes.txt").write_text("before", encoding="utf-8")

    async def manageable(_db, _user, _slug, *, for_update=False):
        assert for_update
        return item

    monkeypatch.setattr(edit_service, "get_manageable_skill_or_raise", manageable)
    with pytest.raises(RuntimeError, match="database commit failed"):
        await edit_service.delete_skill_node(
            _Session(fail_commit=True), slug="demo", relative_path="notes.txt", operator=_user("owner")
        )
    assert (skill_dir / "notes.txt").read_text(encoding="utf-8") == "before"


@pytest.mark.asyncio
async def test_shared_tree_rejects_symlinked_entry(tmp_path, monkeypatch):
    """文件树不能把目录外的个人文件伪装成共享节点。"""
    skill_dir, item, _old = _setup_shared_skill(tmp_path, monkeypatch)
    outside = tmp_path / "outside.txt"
    outside.write_text("private", encoding="utf-8")
    (skill_dir / "linked.txt").symlink_to(outside)

    async def readable(_db, _user, _slug):
        return item

    monkeypatch.setattr(edit_service, "_lock_readable_skill", readable)
    with pytest.raises(ValueError, match="链接"):
        await edit_service.get_skill_tree(_Session(), slug="demo", operator=_user("owner"))


@pytest.mark.asyncio
async def test_edit_root_file_updates_bytes_and_database_dependencies(tmp_path, monkeypatch):
    skill_dir, item, old = _setup_shared_skill(tmp_path, monkeypatch)
    new = "---\nname: demo\nslug: demo\ndescription: updated\n---\n# New\n"

    result, revision = await edit_service.edit_shared_skill_file(
        _Session(),
        slug="demo",
        relative_path="SKILL.md",
        content=new,
        expected_revision=hashlib.sha256(old.encode()).hexdigest(),
        operator=_user("owner"),
    )

    assert result is item
    assert item.description == "updated"
    assert item.tool_dependencies == []
    assert (skill_dir / "SKILL.md").read_text(encoding="utf-8") == new
    assert revision == hashlib.sha256(new.encode()).hexdigest()
    assert item.desktop_metadata["available"] is True
    assert "description: updated" in item.desktop_metadata["package"]["frontmatter"]


@pytest.mark.asyncio
async def test_create_root_file_publishes_desktop_metadata_from_new_content(tmp_path, monkeypatch):
    """缺失根文件重建时，目录投影来自新内容而不是尚不存在的文件。"""
    skill_dir, item, old = _setup_shared_skill(tmp_path, monkeypatch)
    (skill_dir / "SKILL.md").unlink()
    content = old.replace("description: old", "description: rebuilt\nmetadata:\n  category: Rebuilt")

    async def manageable(_db, _user, _slug, *, for_update=False):
        assert for_update
        return item

    monkeypatch.setattr(edit_service, "get_manageable_skill_or_raise", manageable)
    await edit_service.create_skill_node(
        _Session(), slug="demo", relative_path="SKILL.md", is_dir=False, content=content, operator=_user("owner")
    )
    assert (skill_dir / "SKILL.md").read_text() == content
    assert item.description == "rebuilt"
    assert item.desktop_metadata["available"] is True
    assert item.desktop_metadata["category"] == "Rebuilt"
    assert "description: rebuilt" in item.desktop_metadata["package"]["frontmatter"]


@pytest.mark.asyncio
async def test_edit_rejects_stale_revision_without_overwriting(tmp_path, monkeypatch):
    skill_dir, item, old = _setup_shared_skill(tmp_path, monkeypatch)

    with pytest.raises(edit_service.SkillEditConflict, match="其他编辑"):
        await edit_service.edit_shared_skill_file(
            _Session(),
            slug="demo",
            relative_path="SKILL.md",
            content=old.replace("old", "new"),
            expected_revision="0" * 64,
            operator=_user("owner"),
        )

    assert (skill_dir / "SKILL.md").read_text(encoding="utf-8") == old
    assert item.description == "old"


@pytest.mark.asyncio
async def test_edit_rejects_unmanaged_and_builtin_skills(tmp_path, monkeypatch):
    skill_dir, item, old = _setup_shared_skill(tmp_path, monkeypatch)
    revision = hashlib.sha256(old.encode()).hexdigest()

    with pytest.raises(ValueError, match="无权管理"):
        await edit_service.edit_shared_skill_file(
            _Session(),
            slug="demo",
            relative_path="SKILL.md",
            content="changed",
            expected_revision=revision,
            operator=_user("other"),
        )
    item.source_type = "builtin"
    with pytest.raises(ValueError, match="内置 skill"):
        await edit_service.edit_shared_skill_file(
            _Session(),
            slug="demo",
            relative_path="SKILL.md",
            content="changed",
            expected_revision=revision,
            operator=User(uid="owner", role="admin"),
        )

    assert (skill_dir / "SKILL.md").read_text(encoding="utf-8") == old


@pytest.mark.asyncio
async def test_edit_rejects_symlink_and_path_traversal(tmp_path, monkeypatch):
    skill_dir, _item, old = _setup_shared_skill(tmp_path, monkeypatch)
    (skill_dir / "link.md").symlink_to(skill_dir / "SKILL.md")
    revision = hashlib.sha256(old.encode()).hexdigest()

    for path in ("../outside.md", "link.md"):
        with pytest.raises(ValueError, match="路径"):
            await edit_service.edit_shared_skill_file(
                _Session(),
                slug="demo",
                relative_path=path,
                content="changed",
                expected_revision=revision,
                operator=_user("owner"),
            )

    assert (skill_dir / "SKILL.md").read_text(encoding="utf-8") == old


@pytest.mark.asyncio
async def test_edit_restores_file_when_database_commit_fails(tmp_path, monkeypatch):
    skill_dir, _item, old = _setup_shared_skill(tmp_path, monkeypatch)

    with pytest.raises(RuntimeError, match="database commit failed"):
        await edit_service.edit_shared_skill_file(
            _Session(fail_commit=True),
            slug="demo",
            relative_path="SKILL.md",
            content=old.replace("old", "updated"),
            expected_revision=hashlib.sha256(old.encode()).hexdigest(),
            operator=_user("owner"),
        )

    assert (skill_dir / "SKILL.md").read_text(encoding="utf-8") == old


@pytest.mark.asyncio
async def test_edit_restores_file_when_directory_sync_fails(tmp_path, monkeypatch):
    skill_dir, _item, _old = _setup_shared_skill(tmp_path, monkeypatch)
    file = skill_dir / "notes.md"
    file.write_text("before", encoding="utf-8")
    original_fsync = os.fsync
    calls = 0

    def fail_first_directory_sync(fd):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError("directory sync failed")
        original_fsync(fd)

    monkeypatch.setattr(edit_service.os, "fsync", fail_first_directory_sync)
    with pytest.raises(OSError, match="directory sync failed"):
        await edit_service.edit_shared_skill_file(
            _Session(),
            slug="demo",
            relative_path="notes.md",
            content="after",
            expected_revision=hashlib.sha256(b"before").hexdigest(),
            operator=_user("owner"),
        )

    assert file.read_text(encoding="utf-8") == "before"


@pytest.mark.asyncio
async def test_projection_cannot_copy_edit_staging_file(tmp_path, monkeypatch):
    skill_dir, _item, old = _setup_shared_skill(tmp_path, monkeypatch)
    monkeypatch.setattr(projection_service, "get_skill_projection_dir", lambda: tmp_path / "projections")
    original_replace = os.replace
    observed = False

    def observe_publication(source, target, *, src_dir_fd, dst_dir_fd):
        nonlocal observed
        observed = True
        projection = projection_service.sync_user_accessible_skills("owner", {"demo": skill_dir}) / "demo"
        assert (projection / "SKILL.md").read_text(encoding="utf-8") == old
        assert not any(path.name.endswith(".tmp") for path in projection.rglob("*"))
        return original_replace(source, target, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)

    monkeypatch.setattr(edit_service.os, "replace", observe_publication)
    updated = old.replace("old", "new")
    await edit_service.edit_shared_skill_file(
        _Session(),
        slug="demo",
        relative_path="SKILL.md",
        content=updated,
        expected_revision=hashlib.sha256(old.encode()).hexdigest(),
        operator=_user("owner"),
    )

    assert observed
    assert (skill_dir / "SKILL.md").read_text(encoding="utf-8") == updated


@pytest.mark.asyncio
async def test_dependency_form_updates_root_file_and_index(tmp_path, monkeypatch):
    skill_dir, item, old = _setup_shared_skill(tmp_path, monkeypatch)
    monkeypatch.setattr(tool_service, "get_tool_metadata", lambda: [{"slug": "calculator"}])

    result, revision = await edit_service.edit_shared_skill_dependencies(
        _Session(),
        slug="demo",
        tool_dependencies=["calculator"],
        mcp_dependencies=[],
        skill_dependencies=[],
        expected_revision=hashlib.sha256(old.encode()).hexdigest(),
        operator=_user("owner"),
    )

    saved = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
    assert result is item
    assert item.tool_dependencies == ["calculator"]
    assert "tool_dependencies:\n- calculator" in saved
    assert "tool_dependencies:\n- calculator" in item.desktop_metadata["package"]["frontmatter"]
    assert revision == hashlib.sha256(saved.encode()).hexdigest()


@pytest.mark.asyncio
async def test_dependency_edit_accepts_unquoted_multiline_description(tmp_path, monkeypatch):
    """预览可识别的多行描述也必须能保存依赖。"""
    skill_dir, item, _old = _setup_shared_skill(tmp_path, monkeypatch)
    original = (
        "---\nname: demo\nslug: demo\ndescription:\n"
        '  Use this skill for PDFs.\n  CREATE (from scratch): "make a PDF".\n'
        "license: MIT\n---\n# Body\n"
    )
    (skill_dir / "SKILL.md").write_text(original, encoding="utf-8")

    result, revision = await edit_service.edit_shared_skill_dependencies(
        _Session(),
        slug="demo",
        tool_dependencies=[],
        mcp_dependencies=[],
        skill_dependencies=[],
        expected_revision=hashlib.sha256(original.encode()).hexdigest(),
        operator=_user("owner"),
    )

    saved = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
    assert result is item
    assert item.description == 'Use this skill for PDFs. CREATE (from scratch): "make a PDF".'
    assert skill_service.parse_skill_markdown(saved)[2] == item.description
    assert revision == hashlib.sha256(saved.encode()).hexdigest()


@pytest.mark.asyncio
async def test_edit_rejects_invalid_dependency_without_publishing_file(tmp_path, monkeypatch):
    skill_dir, item, old = _setup_shared_skill(tmp_path, monkeypatch)
    invalid = old.replace("description: old", "description: changed\ntool_dependencies:\n- missing-tool")

    with pytest.raises(ValueError, match="无效工具依赖"):
        await edit_service.edit_shared_skill_file(
            _Session(),
            slug="demo",
            relative_path="SKILL.md",
            content=invalid,
            expected_revision=hashlib.sha256(old.encode()).hexdigest(),
            operator=_user("owner"),
        )

    assert (skill_dir / "SKILL.md").read_text(encoding="utf-8") == old
    assert item.description == "old"
    assert item.tool_dependencies == []


@pytest.mark.asyncio
async def test_export_closes_source_directory_when_tempfile_creation_fails(tmp_path, monkeypatch):
    """导出临时文件创建失败时，已打开的来源目录描述符仍被释放。"""
    _directory, item, _content = _setup_shared_skill(tmp_path, monkeypatch)
    opened = []
    original_open = edit_service.open_shared_skill_dir

    async def readable(*_args):
        """使用已经授权的共享条目。"""
        return item

    def capture_open(skill):
        """记录真实目录描述符供失败后核对。"""
        fd = original_open(skill)
        opened.append(fd)
        return fd

    def fail_tempfile(**_kwargs):
        """模拟目标磁盘无法创建导出文件。"""
        raise OSError("cannot create export")

    monkeypatch.setattr(edit_service, "_lock_readable_skill", readable)
    monkeypatch.setattr(edit_service, "open_shared_skill_dir", capture_open)
    monkeypatch.setattr(edit_service.tempfile, "mkstemp", fail_tempfile)
    with pytest.raises(OSError, match="cannot create export"):
        await edit_service.export_skill_zip(_Session(), slug="demo", operator=_user("owner"))

    assert len(opened) == 1
    with pytest.raises(OSError) as error:
        os.fstat(opened[0])
    import errno

    assert error.value.errno == errno.EBADF


@pytest.mark.asyncio
async def test_labels_preserve_body_resources_and_other_metadata(tmp_path, monkeypatch):
    """分类合并保留正文、资源及无关扩展字段，空值可以清除。"""
    from yuxi.services.skills.labels import read_skill_labels
    from yuxi.services.skills.package import parse_skill_markdown, split_skill_frontmatter

    skill_dir, item, old = _setup_shared_skill(tmp_path, monkeypatch)
    old = old.replace("description: old", "description: old\nmetadata:\n  author: keep\nversion: 3")
    (skill_dir / "SKILL.md").write_text(old)
    (skill_dir / "resource.bin").write_bytes(b"\x00\xff")
    _, revision = await edit_service.edit_shared_skill_labels(
        _Session(),
        slug="demo",
        library=" 竞网技能库 ",
        category="GEO 优化",
        expected_revision=hashlib.sha256(old.encode()).hexdigest(),
        operator=_user("owner"),
    )
    content = (skill_dir / "SKILL.md").read_text()
    assert read_skill_labels(skill_dir) == {"library": "竞网技能库", "category": "GEO 优化"}
    assert item.desktop_metadata["library"] == "竞网技能库"
    assert item.desktop_metadata["category"] == "GEO 优化"
    meta = parse_skill_markdown(content)[3]
    assert meta["metadata"]["author"] == "keep" and meta["version"] == 3
    assert split_skill_frontmatter(content)[1] == split_skill_frontmatter(old)[1]
    assert (skill_dir / "resource.bin").read_bytes() == b"\x00\xff"
    await edit_service.edit_shared_skill_labels(
        _Session(),
        slug="demo",
        library="",
        category="",
        expected_revision=revision,
        operator=_user("owner"),
    )
    assert read_skill_labels(skill_dir) == {}
    assert "library" not in item.desktop_metadata and "category" not in item.desktop_metadata
    assert parse_skill_markdown((skill_dir / "SKILL.md").read_text())[3]["metadata"] == {"author": "keep"}


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["stale", "unmanaged", "builtin", "too-long", "invalid-metadata", "commit"])
async def test_labels_reject_without_replacing_file(tmp_path, monkeypatch, case):
    """分类错误、权限、版本冲突或提交失败均保留原文件。"""
    skill_dir, item, old = _setup_shared_skill(tmp_path, monkeypatch)
    if case == "builtin":
        item.source_type = "builtin"
    if case == "invalid-metadata":
        old = old.replace("description: old", "description: old\nmetadata: [existing]")
        (skill_dir / "SKILL.md").write_text(old)
    expected = RuntimeError if case == "commit" else ValueError
    with pytest.raises(expected):
        await edit_service.edit_shared_skill_labels(
            _Session(fail_commit=case == "commit"),
            slug="demo",
            library="竞网技能库",
            category="X" * 121 if case == "too-long" else "GEO 优化",
            expected_revision="0" * 64 if case == "stale" else hashlib.sha256(old.encode()).hexdigest(),
            operator=_user("other" if case == "unmanaged" else "owner"),
        )
    assert (skill_dir / "SKILL.md").read_text() == old


def test_labels_unreadable_and_symlink_sources_are_not_followed(tmp_path):
    """无法读取的分类保持空值，不读取链接指向的文件。"""
    from yuxi.services.skills.labels import read_skill_labels

    assert read_skill_labels(tmp_path) == {}
    outside = tmp_path / "private.md"
    outside.write_text("---\nname: demo\nmetadata:\n  category: hidden\n---\n")
    (tmp_path / "SKILL.md").symlink_to(outside)
    assert read_skill_labels(tmp_path) == {}


@pytest.mark.asyncio
async def test_read_malformed_root_remains_editable_without_labels(tmp_path, monkeypatch):
    """损坏 YAML 的根文件可打开修复，分类读取不阻断代码管理。"""
    skill_dir, item, _old = _setup_shared_skill(tmp_path, monkeypatch)
    malformed = "---\nmetadata: [broken\n---\nKeep body"
    (skill_dir / "SKILL.md").write_text(malformed)

    async def readable(_db, _user, _slug):
        return item

    monkeypatch.setattr(edit_service, "_lock_readable_skill", readable)
    result = await edit_service.read_skill_file(
        _Session(), slug="demo", relative_path="SKILL.md", operator=_user("owner")
    )
    assert result["content"] == malformed
    assert "category" not in result["skill"]


@pytest.mark.asyncio
async def test_labels_preserve_existing_index_when_root_display_metadata_differs(tmp_path, monkeypatch):
    """旧索引与包内名称描述不同，分类保存仅更新分类和操作者。"""
    skill_dir, item, old = _setup_shared_skill(tmp_path, monkeypatch)
    old = old.replace("name: demo", "name: Original package name").replace(
        "description: old", "description: Original package description"
    )
    (skill_dir / "SKILL.md").write_text(old)
    await edit_service.edit_shared_skill_labels(
        _Session(),
        slug="demo",
        library="竞网技能库",
        category="办公与数据工具",
        expected_revision=hashlib.sha256(old.encode()).hexdigest(),
        operator=_user("owner"),
    )
    assert item.name == "demo" and item.description == "old"
    assert "Original package name" in (skill_dir / "SKILL.md").read_text()
    assert "Original package description" in (skill_dir / "SKILL.md").read_text()
