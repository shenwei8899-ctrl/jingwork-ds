"""技能包中的技能库与业务分类。"""

from pathlib import Path
import os

from yuxi.services.skills.package import load_skill_frontmatter, split_skill_frontmatter
from yuxi.utils.paths import open_regular_file_fd


def skill_labels(metadata: dict) -> dict[str, str]:
    """提取有效的技能库和分类，忽略其他扩展元数据。"""
    labels = metadata.get("metadata") if isinstance(metadata, dict) else None
    if not isinstance(labels, dict):
        return {}
    return {
        key: value.strip()
        for key in ("library", "category")
        if isinstance(value := labels.get(key), str) and 0 < len(value.strip()) <= 120
    }


def skill_labels_from_content(content: str) -> dict[str, str]:
    """损坏的根文件仍可在编辑器中打开，分类展示保持空值。"""
    try:
        frontmatter, _body = split_skill_frontmatter(content)
        return skill_labels(load_skill_frontmatter(frontmatter))
    except ValueError:
        return {}


def read_skill_labels(source_dir: Path) -> dict[str, str]:
    """读取根文件分类；不可读取或无分类的包保持未分类。"""
    try:
        with open_regular_file_fd(source_dir, ("SKILL.md",)) as (fd, _stat):
            with os.fdopen(os.dup(fd), encoding="utf-8") as stream:
                content = stream.read()
        return skill_labels_from_content(content)
    except (OSError, UnicodeError):
        return {}
