"""兼容既有扫描调用，返回明确的停用状态。"""


async def scan_markdown_skill(skill: dict) -> dict:
    """返回停用状态，不读取 Skill 文件或启动扫描进程。"""
    return {"status": "skipped", "reason": "disabled"}
