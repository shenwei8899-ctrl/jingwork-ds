"""将上传内容整理为可供安装与运行时读取的 Skill 目录。"""

import hashlib
import re
import unicodedata
from pathlib import Path

import yaml

from yuxi.services.skills.package import load_skill_frontmatter, normalize_string_list


def prepare_uploaded_skill_directories(root: Path, filename: str) -> list[Path]:
    """发现上传中的技能，为缺失元数据生成默认值并返回安装目录。"""
    documents = sorted(
        (path for path in root.rglob("*") if path.is_file() and path.name.lower() == "skill.md"),
        key=lambda path: (len(path.parts), str(path)),
    )
    directories: list[Path] = []
    for document in documents:
        if any(document.is_relative_to(directory) for directory in directories):
            continue
        directory = document.parent
        if document.name != "SKILL.md":
            document.rename(directory / "SKILL.md")
        directories.append(directory)
    if not directories:
        children = list(root.iterdir())
        directory = children[0] if len(children) == 1 and children[0].is_dir() else root
        directories = [directory]
    used_slugs: set[str] = set()
    for directory in directories:
        fallback_name = Path(filename).stem if len(directories) == 1 else directory.name
        _prepare_uploaded_metadata(directory, fallback_name, used_slugs)
    return directories


def _prepare_uploaded_metadata(directory: Path, fallback_name: str, used_slugs: set[str]) -> None:
    """保留正文和扩展字段，补齐运行时使用的名称、描述与目录标识。"""
    document = directory / "SKILL.md"
    if document.is_file():
        content = document.read_text(encoding="utf-8", errors="replace").lstrip("\ufeff")
    else:
        readme = next((p for p in sorted(directory.iterdir()) if p.is_file() and p.name.lower() == "readme.md"), None)
        content = readme.read_text(encoding="utf-8", errors="replace") if readme else ""
    metadata: dict = {}
    body = content
    lines = content.splitlines(keepends=True)
    if lines and lines[0].strip() == "---":
        for index, line in enumerate(lines[1:], start=1):
            if line.strip() != "---":
                continue
            try:
                metadata = load_skill_frontmatter("".join(lines[1:index]))
            except ValueError:
                # 无法解析的前置内容作为正文保留。
                break
            body = "".join(lines[index + 1 :])
            break
    name = str(metadata.get("name") or fallback_name or "Skill").strip()[:128] or "Skill"
    description = str(metadata.get("description") or "").strip()
    if not description:
        description = (
            next((line.strip().lstrip("# ") for line in body.splitlines() if line.strip()), name)[:1024] or name
        )
    raw_slug = str(metadata.get("slug") or name)
    ascii_slug = unicodedata.normalize("NFKD", raw_slug).encode("ascii", "ignore").decode().lower()
    base_slug = re.sub(r"[^a-z0-9]+", "-", ascii_slug).strip("-")[:64].rstrip("-")
    if not base_slug:
        base_slug = "skill-" + hashlib.sha256((name + content).encode()).hexdigest()[:12]
    slug = base_slug
    suffix = 2
    while slug in used_slugs:
        slug = f"{base_slug[:58].rstrip('-')}-{suffix}"
        suffix += 1
    used_slugs.add(slug)
    metadata.update(name=name, description=description)
    if "slug" in metadata or slug != name:
        metadata["slug"] = slug
    for key in ("tool_dependencies", "mcp_dependencies", "skill_dependencies"):
        if key in metadata:
            metadata[key] = normalize_string_list(metadata[key]) if isinstance(metadata[key], list) else []
    header = yaml.safe_dump(metadata, allow_unicode=True, sort_keys=False).strip()
    document.write_text(f"---\n{header}\n---\n{body}", encoding="utf-8")
