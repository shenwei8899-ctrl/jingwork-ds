"""存储前缀迁移的显式运维入口；应用启动不执行迁移。"""

import argparse
import os
from pathlib import Path

from sqlalchemy.engine import make_url
from yuxi.storage.names import (
    milvus_collection_prefix,
    milvus_database,
    minio_bucket_prefix,
    neo4j_label_prefix,
    validate_storage_namespace_config,
)

from .postgres import database_engine, knowledge_ids
from .state import MigrationState, fingerprint, migration_lock


def main(argv=None):
    """读取明确环境和私有持久目录，运行指定存储的单个迁移阶段。"""
    import json

    parser = argparse.ArgumentParser(description="JingWork 存储隔离迁移；执行前停写并备份")
    parser.add_argument("store", choices=["minio", "milvus", "neo4j"])
    parser.add_argument("action", choices=["scan", "copy", "rewrite", "apply", "verify", "rollback"])
    parser.add_argument("--state-dir", type=Path, required=True, help="独立挂载的私有持久目录，不能放在临时容器层")
    parser.add_argument("--env-file", type=Path)
    parser.add_argument("--source-db", default="default")
    parser.add_argument("--copy", action="store_true", help="Milvus apply 保留源集合，复制到目标库")
    args = parser.parse_args(argv)
    if args.store == "minio" and args.action == "apply" or args.store != "minio" and args.action in ("copy", "rewrite"):
        parser.error("MinIO 使用 scan/copy/rewrite/verify/rollback；向量与图使用 scan/apply/verify/rollback")
    if args.copy and (args.store != "milvus" or args.action != "apply"):
        parser.error("--copy 仅适用于 milvus apply")
    if args.env_file:
        from dotenv import load_dotenv

        if not args.env_file.is_file():
            parser.error("指定的环境文件不存在")
        load_dotenv(args.env_file, override=False)
    validate_storage_namespace_config()
    engine = database_engine()
    try:
        ids = knowledge_ids(engine, vectors_only=args.store != "minio")
        url = make_url(os.environ["POSTGRES_URL"])
        context = {
            "store": args.store,
            "postgres": fingerprint([url.host, url.port, url.database]),
            "minioPrefix": minio_bucket_prefix(),
            "milvusDb": milvus_database(),
            "milvusPrefix": milvus_collection_prefix(),
            "neo4jPrefix": neo4j_label_prefix(),
            "sourceDb": args.source_db,
            "endpoint": fingerprint(
                os.environ.get({"minio": "MINIO_URI", "milvus": "MILVUS_URI", "neo4j": "NEO4J_URI"}[args.store], "")
            ),
        }
        with migration_lock(args.state_dir):
            state = MigrationState(args.state_dir, args.store, context)
            migration = create_migration(args, state, engine, ids)
            try:
                if args.action == "apply":
                    result = migration.apply(copy=args.copy)
                else:
                    result = getattr(migration, args.action)()
                print(
                    json.dumps(
                        result
                        if result is not None
                        else {"store": args.store, "action": args.action, "status": "passed"},
                        ensure_ascii=False,
                        indent=2,
                    )
                )
            finally:
                migration.close()
    finally:
        engine.dispose()


def create_migration(args, state, engine, ids):
    """按一次性命令装配实际存储客户端。"""
    if args.store == "minio":
        from yuxi.storage.minio import MinIOClient
        from .buckets import BucketMigration

        return BucketMigration(state, engine, MinIOClient(), ids)
    if args.store == "milvus":
        from pymilvus import MilvusClient

        from .prefixes import MilvusMigration

        uri = os.environ["MILVUS_URI"]
        token = os.environ.get("MILVUS_TOKEN", "")
        return MilvusMigration(
            state, lambda database: MilvusClient(uri=uri, token=token, db_name=database), ids, args.source_db
        )
    from neo4j import GraphDatabase

    from .prefixes import Neo4jMigration

    driver = GraphDatabase.driver(
        os.environ["NEO4J_URI"], auth=(os.environ["NEO4J_USERNAME"], os.environ["NEO4J_PASSWORD"])
    )
    return Neo4jMigration(state, driver, ids)
