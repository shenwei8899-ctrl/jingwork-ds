"""桌面发布投影保留目录字段，损坏来源保持不可用。"""

from types import SimpleNamespace

import pytest

from yuxi.services.skills.desktop_metadata import (
    read_shared_desktop_metadata,
    shared_desktop_metadata_from_content,
    submission_desktop_metadata,
)


def test_published_metadata_preserves_labels_and_invocation_flags_without_body():
    """展示分类及调用声明保留，正文和资源不进入目录投影。"""
    content = (
        "---\nname: 展示名\ndescription: Example\nuser-invocable: false\n"
        "metadata:\n  library: 企业技能\n  category: 服务\n---\nPrivate instructions."
    )
    metadata = shared_desktop_metadata_from_content(
        slug="portable", name="展示名", description="Example", source_type="upload", content=content
    )
    assert metadata["available"] is True
    assert metadata["library"] == "企业技能" and metadata["category"] == "服务"
    assert "name: portable" in metadata["package"]["frontmatter"]
    assert "user-invocable: false" in metadata["package"]["frontmatter"]
    assert "Private instructions" not in str(metadata)
    assert "files" not in metadata["package"]
    assert not {"id", "name", "description", "share_config"}.intersection(metadata)


@pytest.mark.parametrize("content", ["invalid", "---\nname: [unterminated\n---\nBody", "---\n[]\n---\nBody"])
def test_incompatible_document_remains_unavailable(content):
    metadata = shared_desktop_metadata_from_content(
        slug="portable", name="Portable", description="Example", source_type="upload", content=content
    )
    assert metadata == {"available": False, "unavailableReason": "desktop-format"}


def test_builtin_projection_never_reads_source(tmp_path):
    skill = SimpleNamespace(source_type="builtin", source_dir=tmp_path / "does-not-exist")
    assert read_shared_desktop_metadata(skill) == {"available": False, "unavailableReason": "backend-runtime"}


def test_read_rejects_symlink_and_oversized_document(tmp_path):
    skill = SimpleNamespace(
        slug="portable", name="Portable", description="Example", source_type="upload", source_dir=tmp_path
    )
    external = tmp_path / "outside.md"
    external.write_text("---\nname: portable\ndescription: Example\n---\nBody")
    document = tmp_path / "SKILL.md"
    document.symlink_to(external)
    assert read_shared_desktop_metadata(skill)["available"] is False
    document.unlink()
    document.write_text(external.read_text() + "x" * 100000)
    assert read_shared_desktop_metadata(skill)["available"] is False
    document.write_text(external.read_text())
    assert read_shared_desktop_metadata(skill)["available"] is True


def test_submitted_projection_retains_original_frontmatter_and_plain_text_has_no_package():
    original = 'name: portable\ndescription: Example\nmetadata:\n  category: "服务"\n'
    assert submission_desktop_metadata({"frontmatter": original, "files": [{"data": "not-read"}]}) == {
        "category": "服务",
        "package": {"frontmatter": original},
    }
    assert submission_desktop_metadata(None) == {}
