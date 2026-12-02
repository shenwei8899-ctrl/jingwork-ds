"""完整技能提交在写入前校验资源。"""

import base64

import pytest
from pydantic import ValidationError

from server.routers.skill_submission_router import SkillPackageSubmissionInput, SkillSubmissionInput
from yuxi.services.skills.submission_package import validate_submission_package, write_submission_package


def snapshot():
    """构造带文本、脚本和二进制资源的有效完整包。"""
    return {
        "slug": "meeting-notes",
        "name": "会议纪要",
        "description": "整理会议结论",
        "content": "Read references/example.md.",
        "package": {
            "frontmatter": "name: meeting-notes\ndescription: 整理会议结论\nlicense: MIT",
            "files": [
                {"path": "references/example.md", "data": base64.b64encode(b"Example notes").decode()},
                {
                    "path": "scripts/run.py",
                    "data": base64.b64encode(b'raise RuntimeError("must not execute")').decode(),
                    "executable": True,
                },
                {"path": "assets/data.bin", "data": "AP8qAQ=="},
            ],
        },
    }


def test_package_input_preserves_all_resources_and_legacy_endpoint_refuses_packages():
    value = snapshot()
    parsed = SkillPackageSubmissionInput(**value)
    assert len(parsed.package.files) == 3
    assert validate_submission_package(parsed.model_dump())["files"][0]["path"] == "assets/data.bin"
    with pytest.raises(ValidationError):
        SkillSubmissionInput(**value)
    with pytest.raises(ValidationError):
        SkillPackageSubmissionInput(**{key: field for key, field in value.items() if key != "package"})


@pytest.mark.parametrize(
    "path", ["../escape", "/absolute", "C:/drive", "scripts/../escape", "scripts\\escape", "CON.txt", "x" * 256]
)
def test_invalid_path_is_rejected_before_any_file_is_written(tmp_path, path):
    value = snapshot()
    value["package"]["files"][0]["path"] = path
    with pytest.raises(ValueError, match="路径"):
        write_submission_package(value, tmp_path)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    "header",
    [
        "name: other\ndescription: okay",
        "name: meeting-notes",
        "name: meeting-notes\ndescription: []",
        "name: meeting-notes\nname: meeting-notes\ndescription: okay",
        "name: meeting-notes\ndescription: okay\nuser-invocable: nope",
        "name: meeting-notes\ndescription: okay\nmetadata: []",
        "name: meeting-notes\ndescription: okay\nallowed-tools: []",
    ],
)
def test_invalid_metadata_is_rejected(header):
    value = snapshot()
    value["package"]["frontmatter"] = header
    with pytest.raises(ValueError):
        SkillPackageSubmissionInput(**value)


def test_duplicate_and_conflicting_paths_and_invalid_base64_are_rejected():
    for file in [
        {"path": "SKILL.md", "data": ""},
        {"path": "REFERENCES/EXAMPLE.md", "data": ""},
        {"path": "references", "data": ""},
        {"path": "safe", "data": "not base64!"},
    ]:
        value = snapshot()
        value["package"]["files"].append(file)
        with pytest.raises(ValueError):
            SkillPackageSubmissionInput(**value)


def test_total_decoded_limit_and_extra_resource_attributes_are_rejected():
    value = snapshot()
    value["package"]["files"][0]["data"] = base64.b64encode(b"x" * (20 * 1024 * 1024)).decode()
    with pytest.raises(ValueError):
        SkillPackageSubmissionInput(**value)
    value = snapshot()
    value["package"]["files"][0]["symlink"] = "/outside"
    with pytest.raises(ValueError):
        SkillPackageSubmissionInput(**value)


@pytest.mark.parametrize("slug,description", [("on", "yes"), ("off", "No"), ("notes", "2026-11-22")])
def test_yaml12_strings_remain_strings_in_validation_and_scan(tmp_path, slug, description):
    """桌面接受的 YAML 1.2 字符串在后端和扫描目录中保持字符串。"""
    from ruamel.yaml import YAML

    value = snapshot()
    value.update(slug=slug, description=description)
    value["package"]["frontmatter"] = f"name: {slug}\ndescription: {description}\nmetadata:\n  enabled: on"
    SkillPackageSubmissionInput(**value)
    write_submission_package(value, tmp_path)
    header = (tmp_path / "SKILL.md").read_text().split("---\n")[1]
    metadata = YAML(typ="safe", pure=True).load(header)
    assert metadata["name"] == slug
    assert metadata["description"] == description
    assert metadata["metadata"] == {"enabled": "on"}
