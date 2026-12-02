"""桌面完整 Skill 快照的线级校验与静态扫描目录写入。"""

import base64
import io
import binascii
import re
import unicodedata
from pathlib import Path

from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError


def validate_submission_package(skill: dict) -> dict | None:
    """在持久化或写入扫描目录前校验完整包，返回规范化资源。"""
    package = skill.get("package")
    if package is None:
        return None
    frontmatter = package["frontmatter"]
    if len(frontmatter) > 16384:
        raise ValueError("Skill YAML 元数据过大")
    metadata = _load_metadata(frontmatter)
    name, description = metadata.get("name"), metadata.get("description")
    if not isinstance(name, str) or len(name) > 64 or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", name):
        raise ValueError("Skill name 须为最多 64 字符的小写字母、数字和单短横线组合")
    if name != skill["slug"]:
        raise ValueError("Skill name 与提交标识不一致")
    for value in (description, skill["description"]):
        if not isinstance(value, str) or not value.strip() or len(value) > 1024:
            raise ValueError("Skill description 须为 1–1024 字符")
    for key in ("license", "compatibility", "allowed-tools"):
        if key in metadata and not isinstance(metadata[key], str):
            raise ValueError(f"Skill {key} 须为字符串")
    if len(metadata.get("compatibility", "")) > 500:
        raise ValueError("Skill compatibility 不能超过 500 字符")
    if "metadata" in metadata and (
        not isinstance(metadata["metadata"], dict)
        or any(not isinstance(key, str) or not isinstance(value, str) for key, value in metadata["metadata"].items())
    ):
        raise ValueError("Skill metadata 须为字符串字典")
    for key in ("disable-model-invocation", "user-invocable"):
        if key in metadata and not isinstance(metadata[key], bool):
            raise ValueError(f"Skill {key} 须为布尔值")
    if not skill["content"].strip() or len(skill["content"]) > 65536 or "\0" in skill["content"]:
        raise ValueError("Skill 正文须为 1–65536 字符的文本")
    files = package["files"]
    if len(files) > 255:
        raise ValueError("Skill 文件条目过多")
    size = len(_skill_document(skill, metadata).encode())
    seen = {"skill.md"}
    normalized = []
    for file in files:
        path = file["path"]
        parts = path.split("/")
        if (
            not path
            or len(path) > 1024
            or any(
                not part
                or part in {".", ".."}
                or len(part.encode()) > 255
                or re.search(r'[\\\x00-\x1f<>:"|?*]', part)
                or part.endswith((".", " "))
                or re.match(r"^(con|prn|aux|nul|com[0-9]|lpt[0-9])(\.|$)", part, re.IGNORECASE)
                for part in parts
            )
        ):
            raise ValueError("Skill 资源路径非法")
        key = unicodedata.normalize("NFC", path).lower()
        if key in seen or any(key.startswith(other + "/") or other.startswith(key + "/") for other in seen):
            raise ValueError("Skill 资源路径重复或冲突")
        seen.add(key)
        try:
            raw = base64.b64decode(file["data"], validate=True)
        except (ValueError, binascii.Error) as error:
            raise ValueError("Skill 资源 base64 无效") from error
        size += len(raw)
        if size > 20 * 1024 * 1024:
            raise ValueError("Skill 解码后不能超过 20 MiB")
        normalized.append(
            {"path": path, "data": file["data"], **({"executable": True} if file.get("executable") else {})}
        )
    return {"frontmatter": frontmatter, "files": sorted(normalized, key=lambda item: item["path"])}


def write_submission_package(skill: dict, root: Path) -> None:
    """仅写入已校验的普通文件，不执行脚本，也不创建符号链接。"""
    package = validate_submission_package(skill)
    metadata = _load_metadata(package["frontmatter"]) if package else {}
    (root / "SKILL.md").write_text(_skill_document(skill, metadata), encoding="utf-8")
    for file in package["files"] if package else []:
        path = root / file["path"]
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as stream:
            stream.write(base64.b64decode(file["data"], validate=True))


def _load_metadata(frontmatter: str) -> dict:
    """使用与桌面端相同的 YAML 1.2 语义并拒绝重复键。"""
    parser = YAML(typ="safe", pure=True)
    parser.allow_duplicate_keys = False
    # YAML 1.2 core 将日期和 << 当作普通文本；各解析器的扩展默认值不同。
    resolvers = parser.resolver.versioned_resolver
    for initial, entries in tuple(resolvers.items()):
        resolvers[initial] = [
            entry for entry in entries if entry[0] not in {"tag:yaml.org,2002:timestamp", "tag:yaml.org,2002:merge"}
        ]
    try:
        metadata = parser.load(frontmatter)
    except (YAMLError, TypeError, ValueError) as error:
        raise ValueError("SKILL.md YAML 无效或字段重复") from error
    if not isinstance(metadata, dict):
        raise ValueError("SKILL.md 元数据须为对象")
    return metadata


def _skill_document(skill: dict, metadata: dict) -> str:
    """扫描内容与桌面资源物化一致，保留可选元数据并覆盖当前描述。"""
    writer = YAML(typ="safe", pure=True)
    writer.default_flow_style = False
    writer.default_style = '"'
    header = io.StringIO()
    writer.dump({**metadata, "name": skill["slug"], "description": skill["description"]}, header)
    if len(header.getvalue()) > 16384:
        raise ValueError("Skill 展开后的 YAML 元数据过大")
    return f"---\n{header.getvalue()}---\n{skill['content']}\n"
