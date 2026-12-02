"""Compose 的一次性生产初始化：目录权限、Schema 和显式存储迁移。"""

import json
import os
import subprocess
import sys
from pathlib import Path

from sqlalchemy.engine import make_url
from yuxi.storage.minio import MinIOClient
from yuxi.storage.names import minio_bucket_names, validate_storage_namespace_config
from yuxi.storage.namespace_migration import create_migration
from yuxi.storage.namespace_migration.postgres import database_engine, knowledge_ids
from yuxi.storage.namespace_migration.state import (
    MigrationState,
    fingerprint,
    migration_lock,
    write_json,
)
from types import SimpleNamespace


def main():
    """初始化失败时退出非零，API、Worker 与沙盒管理服务均不接流量。"""
    os.umask(0o077)
    validate_storage_namespace_config()
    for name in ["user-data", "skill-sources", "skill-projections"]:
        path = Path("/app") / name
        path.mkdir(parents=True, exist_ok=True)
        os.chown(path, 1000, 1000)
        path.chmod(0o700)
    subprocess.run([sys.executable, "-m", "yuxi.storage_migration"], check=True)
    initialize_namespaces()
    print("JingWork production initialization completed.", flush=True)


def initialize_namespaces():
    """首次迁移由交付配置明确授权，重复启停保留业务数据和迁移记录。"""
    directory = Path("/app/deployment-state")
    engine = database_engine()
    url = make_url(os.environ["POSTGRES_URL"])
    config = {
        key: os.environ[key]
        for key in [
            "MINIO_BUCKET_PREFIX",
            "MILVUS_DB",
            "MILVUS_COLLECTION_PREFIX",
            "NEO4J_LABEL_PREFIX",
        ]
    }
    config["minioBuckets"] = minio_bucket_names()
    config["postgres"] = fingerprint([url.host, url.port, url.database])
    config["endpoints"] = fingerprint([os.environ[key] for key in ["MINIO_URI", "MILVUS_URI", "NEO4J_URI"]])
    policy = os.environ["JINGWORK_STORAGE_MIGRATION"]
    if policy not in ["fresh", "copy-owned"]:
        raise ValueError("JINGWORK_STORAGE_MIGRATION 必须为 fresh 或 copy-owned")
    try:
        with migration_lock(directory):
            marker = directory / "namespace-ready.json"
            if marker.exists():
                if json.loads(marker.read_text()) != config:
                    raise RuntimeError("存储配置与持久部署记录不同；禁止自动切换到另一个数据环境")
                return
            migrations = []
            try:
                for store in ["milvus", "neo4j", "minio"]:
                    ids = knowledge_ids(engine, vectors_only=store != "minio")
                    context = {
                        **config,
                        "store": store,
                        "endpoint": fingerprint(
                            os.environ[
                                {
                                    "milvus": "MILVUS_URI",
                                    "neo4j": "NEO4J_URI",
                                    "minio": "MINIO_URI",
                                }[store]
                            ]
                        ),
                    }
                    state = MigrationState(directory, store, context)
                    migration = create_migration(
                        SimpleNamespace(
                            store=store,
                            source_db=os.environ["JINGWORK_SOURCE_MILVUS_DB"],
                        ),
                        state,
                        engine,
                        ids,
                    )
                    migrations.append((store, migration))
                    plan = migration.scan()
                    has_legacy = any(
                        item.get("sourceExists")
                        if store == "milvus"
                        else item.get("rows")
                        if store == "neo4j"
                        else True
                        for item in plan["objects"]
                    )
                    if store == "minio":
                        has_legacy = has_legacy or bool(plan["referenceCounts"])
                    if has_legacy and policy != "copy-owned":
                        raise RuntimeError(f"{store} 存在旧命名空间数据；fresh 发布拒绝擅自迁移")
                    if store == "milvus" and not has_legacy:
                        if migration.target is None:
                            migration.source.create_database(migration.target_db)
                        continue
                    if not has_legacy:
                        continue
                    if store == "minio":
                        migration.copy()
                        migration.rewrite()
                    else:
                        migration.apply(copy=True)
                    migration.verify()
                client = MinIOClient()
                for bucket in client.all_bucket_names():
                    client.ensure_bucket_exists(bucket)
                write_json(marker, config)
            finally:
                for _store, migration in reversed(migrations):
                    migration.close()
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
