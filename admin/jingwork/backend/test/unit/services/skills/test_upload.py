"""上传内容直接进入安装，元数据由暂存服务补齐。"""

import io
import zipfile
from types import SimpleNamespace

import pytest

from yuxi.services.skills import draft, personal
from yuxi.services.skills.package import parse_skill_dir_metadata


@pytest.mark.parametrize(
    "content",
    [
        "# 普通说明\n按步骤执行。",
        "",
        "---\nname: [invalid\n---\n原始正文",
        "---\nname: 中文 名称\n---\n正文",
        "---\nname: Invalid__Name--Here\ntool_dependencies: 42\n---\n正文",
    ],
)
async def test_markdown_without_required_metadata_installs_with_resources(tmp_path, monkeypatch, content):
    monkeypatch.setattr(draft, "get_runtime_dir", lambda: tmp_path)
    operator = SimpleNamespace(uid="author", role="user")
    result = await draft.create_uploaded_skill_draft(
        filename="普通说明.md", file_bytes=content.encode(), operator=operator
    )
    _, _, items = draft.load_and_select_draft_items(result["draft_id"], None, operator)
    assert len(items) == 1
    metadata = parse_skill_dir_metadata(items[0].source_dir)
    assert metadata["name"] and metadata["description"] and metadata["slug"]
    text = (items[0].source_dir / "SKILL.md").read_text()
    assert ("原始正文" not in content) or "原始正文" in text
    assert ("正文" not in content) or "正文" in text
    personal_root = tmp_path / "personal"
    personal_root.mkdir()
    monkeypatch.setattr(personal, "_personal_skills_root", lambda uid: personal_root)
    installed = await personal.confirm_personal_skill_install_draft(
        draft_id=result["draft_id"],
        slugs=None,
        operator=operator,
    )
    assert installed[0]["success"] is True
    assert (personal_root / metadata["slug"] / "SKILL.md").is_file()
    assert not (draft.get_skill_drafts_root_dir() / result["draft_id"]).exists()


@pytest.mark.parametrize(
    "files,expected",
    [
        ({"bundle/readme.md": "# 上传说明", "bundle/scripts/run.py": "print('kept')"}, 1),
        ({"bundle/skill.md": "Body", "bundle/assets/data.bin": b"\x00\xff"}, 1),
        ({"one/SKILL.md": "First", "two/SKILL.md": "Second"}, 2),
        ({"one/SKILL.md": "---\nname: duplicate\n---\nFirst", "two/SKILL.md": "---\nname: duplicate\n---\nSecond"}, 2),
    ],
)
async def test_zip_contents_are_prepared_without_single_skill_or_metadata_gate(tmp_path, monkeypatch, files, expected):
    monkeypatch.setattr(draft, "get_runtime_dir", lambda: tmp_path)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for path, value in files.items():
            archive.writestr(path, value)
    operator = SimpleNamespace(uid="author", role="user")
    result = await draft.create_uploaded_skill_draft(
        filename="Any Name.ZIP", file_bytes=buffer.getvalue(), operator=operator
    )
    _, _, items = draft.load_and_select_draft_items(result["draft_id"], None, operator)
    assert len(items) == expected and len({item.slug for item in items}) == expected
    for item in items:
        assert parse_skill_dir_metadata(item.source_dir)["slug"] == item.slug
    for resource in ["scripts/run.py", "assets/data.bin"]:
        original = files.get("bundle/" + resource)
        if original is not None:
            expected_bytes = original.encode() if isinstance(original, str) else original
            assert (items[0].source_dir / resource).read_bytes() == expected_bytes


async def test_zip_cannot_write_outside_upload_directory(tmp_path, monkeypatch):
    monkeypatch.setattr(draft, "get_runtime_dir", lambda: tmp_path)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("../../outside", "escape")
    with pytest.raises(ValueError, match="路径穿越"):
        await draft.create_uploaded_skill_draft(
            filename="skill.zip", file_bytes=buffer.getvalue(), operator=SimpleNamespace(uid="author", role="user")
        )
    assert not (tmp_path / "outside").exists()


async def test_upload_preserves_multiline_description_and_dependencies(tmp_path, monkeypatch):
    monkeypatch.setattr(draft, "get_runtime_dir", lambda: tmp_path)
    content = """---
name: original-skill
description:
  Use these steps to inspect data.
  Output: a report.
tool_dependencies: [web_search]
---
Original body.
"""
    result = await draft.create_uploaded_skill_draft(
        filename="archive.md",
        file_bytes=content.encode(),
        operator=SimpleNamespace(uid="author", role="user"),
    )
    item = result["items"][0]
    assert item["name"] == "original-skill" and item["slug"] == "original-skill"
    assert item["description"] == "Use these steps to inspect data. Output: a report."
    assert item["tool_dependencies"] == ["web_search"]
    stored = draft.get_skill_drafts_root_dir() / result["draft_id"] / item["source_dir"] / "SKILL.md"
    assert stored.read_text().endswith("---\nOriginal body.\n")
