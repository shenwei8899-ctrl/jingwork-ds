"""共享存储的显式命名配置；缺失配置不得退回共享命名空间。"""

import os
import re


class StorageNamespaceConfigError(ValueError):
    """存储隔离配置缺失或非法。"""


def validate_storage_namespace_config() -> None:
    """在 API 与 Worker 获取运行资源前校验四个必填配置。"""
    minio_bucket_names()
    milvus_database()
    milvus_collection_prefix()
    neo4j_label_prefix()


def minio_bucket_prefix() -> str:
    """读取最多 40 字符的小写字母、数字或连字符桶前缀。"""
    return _required_name("MINIO_BUCKET_PREFIX", r"[a-z0-9](?:[a-z0-9-]{0,38}[a-z0-9])?")


def minio_bucket_names() -> dict[str, str]:
    """允许配置现有物理桶；公开桶必须与两个私有用途分开。"""
    prefix = minio_bucket_prefix()
    names = {
        "documents": os.environ.get("MINIO_DOCUMENT_BUCKET", f"{prefix}-knowledgebases"),
        "images": os.environ.get("MINIO_IMAGE_BUCKET", f"{prefix}-kb-images"),
        "public": os.environ.get("MINIO_PUBLIC_BUCKET", f"{prefix}-public"),
    }
    for kind, name in names.items():
        if (
            name in {"knowledgebases", "kb-images", "knowledge", "public"}
            or re.fullmatch(r"[a-z0-9][a-z0-9-]{1,61}[a-z0-9]", name) is None
        ):
            raise StorageNamespaceConfigError(f"MinIO {kind} 桶名非法")
    if names["public"] in {names["documents"], names["images"]}:
        raise StorageNamespaceConfigError("公开桶不能与文档或图片私有桶相同")
    return names


def milvus_database() -> str:
    """读取系统专属 Milvus 库名，禁止使用实例共享的 default 库。"""
    value = _required_name("MILVUS_DB", r"[a-z][a-z0-9_]{0,31}")
    if value == "default":
        raise StorageNamespaceConfigError("MILVUS_DB 必须为本系统专属库，不能使用 default")
    return value


def milvus_collection_prefix() -> str:
    """读取最多 32 字符、以小写字母开头的集合前缀。"""
    return _required_name("MILVUS_COLLECTION_PREFIX", r"[a-z][a-z0-9_]{0,31}")


def neo4j_label_prefix() -> str:
    """读取最多 32 字符、以小写字母开头的知识库标签前缀。"""
    return _required_name("NEO4J_LABEL_PREFIX", r"[a-z][a-z0-9_]{0,31}")


def document_collection_name(kb_id: str) -> str:
    """返回文档集合物理名称。"""
    return f"{milvus_collection_prefix()}_{kb_id}"


def graph_entity_collection_name(kb_id: str) -> str:
    """返回图实体集合物理名称。"""
    return f"{document_collection_name(kb_id)}_entity"


def graph_triple_collection_name(kb_id: str) -> str:
    """返回图三元组集合物理名称。"""
    return f"{document_collection_name(kb_id)}_triple"


def _required_name(key: str, pattern: str) -> str:
    """仅在环境配置入口校验名称，不把空白自动改写为合法配置。"""
    value = os.environ.get(key, "")
    if re.fullmatch(pattern, value) is None:
        raise StorageNamespaceConfigError(f"{key} 缺失或非法，请显式配置本系统的存储命名空间")
    return value
