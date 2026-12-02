"""将现有技能包一次性发布到后台共享目录，保留已有后台版本。"""

import shutil

import yaml
from sqlalchemy.ext.asyncio import AsyncSession

from yuxi.repositories.skill_repository import SkillRepository
from yuxi.repositories.skill_submission_repository import SkillSubmissionRepository
from yuxi.services.skills.desktop_metadata import shared_desktop_metadata_from_content
from yuxi.services.skills.package import parse_skill_dir_metadata, split_skill_frontmatter
from yuxi.services.skills.shared import get_skills_root_dir, normalize_skill_share_config
from yuxi.services.skills.submission_package import validate_submission_package, write_submission_package
from yuxi.services.skills.submissions import download_skill
from yuxi.storage.postgres.models_business import User


async def import_skill_library(db: AsyncSession, *, library: str, items: list[dict], operator: User) -> list[dict]:
    """由管理员发布完整包；同名共享技能不覆盖，已审核版本优先保留正文和资源。"""
    if operator.role not in {"admin", "superadmin"}:
        raise PermissionError("只有管理员可以迁移企业技能库")
    if not library.strip() or len(library) > 120:
        raise ValueError("技能库名称须为 1–120 字符")
    if len({item["slug"] for item in items}) != len(items):
        raise ValueError("技能库包含重复标识")
    for item in items:
        if not isinstance(item.get("category"), str) or not item["category"].strip() or len(item["category"]) > 120:
            raise ValueError("技能分类须为 1–120 字符")
        if validate_submission_package(item) is None:
            raise ValueError("技能库迁移需要完整包")
    share_config = normalize_skill_share_config(
        {
            "version": 2,
            "read_scope": {"access_level": "global", "department_ids": [], "user_uids": []},
            "manage_scope": None,
        },
        operator_uid=operator.uid,
        allowed_access_levels={"global"},
    )
    approved = {}
    for row in await SkillSubmissionRepository(db).published_metadata():
        approved.setdefault(row["slug"], row["id"])
    repo = SkillRepository(db)
    results = []
    # 后台按更新时间倒序返回，保持原目录的分类与技能顺序。
    for entry in reversed(items):
        slug = entry["slug"]
        if await repo.get_by_slug(slug) is not None:
            results.append({"slug": slug, "status": "preserved"})
            continue
        skill = await download_skill(db, approved[slug], include_packages=True) if slug in approved else entry
        package = validate_submission_package(skill)
        if package is None:
            raise ValueError(f"已发布技能 {slug} 缺少完整包，未覆盖该版本")
        target = get_skills_root_dir() / slug
        target.mkdir(parents=True, exist_ok=False)
        committing = False
        try:
            write_submission_package(skill, target)
            for file in package["files"]:
                if file.get("executable"):
                    (target / file["path"]).chmod(0o755)
            document = target / "SKILL.md"
            frontmatter, body = split_skill_frontmatter(document.read_text(encoding="utf-8"))
            metadata = yaml.safe_load(frontmatter)
            display_name = entry["name"] if skill["name"] == slug else skill["name"]
            metadata.update(name=display_name, slug=slug)
            metadata["metadata"] = {**metadata.get("metadata", {}), "library": library, "category": entry["category"]}
            document_content = "---\n" + yaml.safe_dump(metadata, allow_unicode=True, sort_keys=False) + "---\n" + body
            document.write_text(document_content, encoding="utf-8")
            parsed = parse_skill_dir_metadata(target)
            item = await repo.create(
                slug=slug,
                name=display_name,
                description=skill["description"],
                source_type="upload",
                tool_dependencies=parsed["tool_dependencies"],
                mcp_dependencies=parsed["mcp_dependencies"],
                skill_dependencies=parsed["skill_dependencies"],
                dir_path=f"shared/{slug}",
                share_config=share_config,
                enabled=True,
                created_by=operator.uid,
            )
            await repo.set_desktop_metadata(
                item,
                shared_desktop_metadata_from_content(
                    slug=item.slug,
                    name=item.name,
                    description=item.description,
                    source_type=item.source_type,
                    content=document_content,
                ),
            )
            committing = True
            await db.commit()
        except Exception as error:
            await db.rollback()
            if committing:
                raise RuntimeError(f"技能 {slug} 的提交结果未知，源目录已保留；请核对后台记录后再继续迁移") from error
            shutil.rmtree(target)
            raise
        results.append({"slug": slug, "status": "imported", "preserved_approved": slug in approved})
    return results
