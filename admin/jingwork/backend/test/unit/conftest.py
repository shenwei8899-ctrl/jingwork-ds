"""单元测试显式使用独立的存储命名空间，不连接外部实例。"""

import pytest


@pytest.fixture(autouse=True)
def storage_namespaces(monkeypatch):
    """每个测试独立设置命名配置，缺失配置用例可显式删除。"""
    for name in ("MINIO_BUCKET_PREFIX", "MILVUS_DB", "MILVUS_COLLECTION_PREFIX", "NEO4J_LABEL_PREFIX"):
        monkeypatch.setenv(name, "jingwork")
