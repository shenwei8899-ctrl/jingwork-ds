"""在显式提供的空 PostgreSQL 与临时存储对象上演练迁移，不操作既有知识库。"""

import os
import uuid
from contextlib import ExitStack

import pytest
from neo4j import GraphDatabase
from pymilvus import DataType, Function, FunctionType, MilvusClient
from sqlalchemy import text

from yuxi.storage.minio import MinIOClient
from yuxi.storage.namespace_migration.buckets import BucketMigration
from yuxi.storage.namespace_migration.postgres import database_engine
from yuxi.storage.namespace_migration.prefixes import MilvusMigration, Neo4jMigration
from yuxi.storage.namespace_migration.state import MigrationState

pytestmark = pytest.mark.integration


@pytest.fixture(scope="session")
def ensure_live_api_schema():
    """本模块使用专用空数据库，不启动或迁移运行中的 API。"""


@pytest.fixture(scope="session")
def cleanup_test_knowledge_resources():
    """演练自行分配并清理存储对象，不清理在线 API 测试数据。"""


@pytest.fixture(scope="session")
def cleanup_test_sandboxes():
    """存储演练不分配沙盒，不访问全局沙盒清理接口。"""


def test_real_storage_namespace_migrations(tmp_path, monkeypatch, request):
    """真实复制、改写、跨库改名、复制回滚及图标签回滚均保留非归属对象。"""
    if os.environ.get("JINGWORK_STORAGE_DRILL") != "1":
        pytest.skip("未提供专用空 PostgreSQL 和存储演练环境")
    required = [
        "POSTGRES_URL",
        "MINIO_URI",
        "MINIO_ACCESS_KEY",
        "MINIO_SECRET_KEY",
        "MILVUS_URI",
        "NEO4J_URI",
        "NEO4J_USERNAME",
        "NEO4J_PASSWORD",
    ]
    assert all(os.environ.get(k) for k in required), "存储演练配置不完整"
    suffix = uuid.uuid4().hex[:12]
    prefix = "jwtest_" + suffix
    bucket_prefix = "jwtest-" + suffix
    kb_id = "kb_ns_" + suffix
    orphan = "kb_orphan_" + suffix
    for key, value in [
        ("MINIO_BUCKET_PREFIX", bucket_prefix),
        ("MILVUS_DB", prefix),
        ("MILVUS_COLLECTION_PREFIX", prefix),
        ("NEO4J_LABEL_PREFIX", prefix),
    ]:
        monkeypatch.setenv(key, value)
    cleanup = ExitStack()
    request.addfinalizer(cleanup.close)
    engine = database_engine()
    cleanup.callback(engine.dispose)
    with engine.begin() as connection:
        count = connection.execute(
            text(
                "SELECT count(*) FROM information_schema.tables WHERE table_schema='public' AND table_type='BASE TABLE'"
            )
        ).scalar_one()
        assert count == 0, "演练必须使用独立空数据库，禁止对应用数据库执行"
        connection.execute(text("CREATE TABLE knowledge_bases (kb_id text PRIMARY KEY, kb_type text)"))
        connection.execute(text("CREATE TABLE references_test (id integer PRIMARY KEY, body text, payload jsonb)"))
        connection.execute(text("INSERT INTO knowledge_bases VALUES (:kb, :type)"), {"kb": kb_id, "type": "milvus"})
    cleanup.callback(_remove_tables, engine)
    minio = MinIOClient()
    old_buckets = [bucket_prefix + "-old-docs", bucket_prefix + "-old-images", bucket_prefix + "-old-public"]
    new_buckets = list(minio.all_bucket_names())
    source_db = prefix + "_src"
    source = MilvusClient(uri=os.environ["MILVUS_URI"], token=os.environ.get("MILVUS_TOKEN", ""))
    graph = GraphDatabase.driver(
        os.environ["NEO4J_URI"], auth=(os.environ["NEO4J_USERNAME"], os.environ["NEO4J_PASSWORD"])
    )
    cleanup.callback(source.close)
    cleanup.callback(graph.close)
    for bucket in old_buckets:
        assert not minio.client.bucket_exists(bucket)
        minio.client.make_bucket(bucket)
        cleanup.callback(_remove_bucket, minio, bucket, bucket_prefix)
    from io import BytesIO

    docs_key, image_key, public_key = kb_id + "/upload/file.pdf", kb_id + "/kb-images/image.png", "avatar/test.png"
    for bucket, key, data in [
        (old_buckets[0], docs_key, b"pdf"),
        (old_buckets[1], image_key, b"image"),
        (old_buckets[2], public_key, b"avatar"),
    ]:
        minio.client.put_object(bucket, key, BytesIO(data), len(data))
    minio.client.put_object(old_buckets[0], orphan + "/keep", BytesIO(b"keep"), 4)
    body = "minio://" + old_buckets[0] + "/" + docs_key
    payload = {
        "image": "/minio/" + old_buckets[1] + "/" + image_key,
        "avatar": "http://minio:9000/" + old_buckets[2] + "/" + public_key,
    }
    with engine.begin() as connection:
        import json

        connection.execute(
            text("INSERT INTO references_test VALUES (1, :body, CAST(:payload AS jsonb))"),
            {"body": body, "payload": json.dumps(payload)},
        )
    bucket_state = MigrationState(tmp_path, "minio", {"drill": suffix})
    buckets = BucketMigration(bucket_state, engine, minio, [kb_id])
    buckets.mapping = dict(
        zip(
            old_buckets,
            [minio.get_kb_bucket("documents"), minio.get_image_bucket(), minio.get_public_bucket()],
            strict=True,
        )
    )
    scan = buckets.scan()
    assert len(scan["objects"]) == 3 and not scan["missingObjects"]
    with pytest.raises(RuntimeError):
        buckets.verify()
    for bucket in new_buckets:
        assert not minio.client.bucket_exists(bucket)
        cleanup.callback(_remove_bucket, minio, bucket, bucket_prefix)
    buckets.copy()
    buckets.copy()
    buckets.rewrite()
    buckets.verify()
    buckets.scan()
    buckets.verify()
    with engine.connect() as connection:
        row = connection.execute(text("SELECT body,payload FROM references_test")).one()
        assert row.body == "minio://" + minio.get_kb_bucket("documents") + "/" + docs_key
        assert row.payload["image"] == "/minio/" + minio.get_image_bucket() + "/" + image_key
    # 执行记录来自持久文件，不能借回滚入口改写记录外的值或列。
    import copy

    reference_operation = next(o for o in bucket_state.applied["operations"] if o.get("kind") == "rewrite")
    for mutation in [
        {"after": "unrelated replacement"},
        {"key": "pg:unrelated"},
        {"column": {**reference_operation["column"], "table": "not_owned_by_test"}},
    ]:
        with pytest.raises(RuntimeError, match="执行记录"):
            buckets._write_reference({**copy.deepcopy(reference_operation), **mutation}, rollback=True)
    buckets.verify()
    response = minio.client.get_object(old_buckets[0], orphan + "/keep")
    try:
        assert response.read() == b"keep"
    finally:
        response.close()
        response.release_conn()
    buckets.rollback()
    with engine.connect() as connection:
        row = connection.execute(text("SELECT body,payload FROM references_test")).one()
        assert row.body == body and row.payload == payload
    with pytest.raises(RuntimeError):
        buckets.verify()

    assert source_db not in source.list_databases() and prefix not in source.list_databases()
    cleanup.callback(_remove_database, source_db)
    cleanup.callback(_remove_database, prefix)
    source.create_database(source_db)
    source.use_database(source_db)
    schema = MilvusClient.create_schema(auto_id=False, enable_dynamic_field=True)
    schema.add_field("id", DataType.VARCHAR, is_primary=True, max_length=64)
    schema.add_field("content", DataType.VARCHAR, max_length=2048, enable_analyzer=True)
    schema.add_field("embedding", DataType.FLOAT_VECTOR, dim=2)
    schema.add_field("content_sparse", DataType.SPARSE_FLOAT_VECTOR)
    schema.add_function(
        Function(
            name="bm25",
            input_field_names=["content"],
            output_field_names=["content_sparse"],
            function_type=FunctionType.BM25,
        )
    )
    indexes = source.prepare_index_params()
    indexes.add_index("embedding", index_type="IVF_FLAT", metric_type="COSINE", params={"nlist": 1})
    indexes.add_index("content_sparse", index_type="SPARSE_INVERTED_INDEX", metric_type="BM25")
    for name in [kb_id, kb_id + "_entity", kb_id + "_triple", orphan]:
        source.create_collection(name, schema=schema, index_params=indexes, consistency_level="Strong")
        source.insert(
            name,
            [{"id": "one", "content": "hello namespace", "embedding": [0.1, 0.2], "extra": "dynamic field preserved"}],
        )
        source.flush(name)
        source.load_collection(name)
    vectors = MilvusMigration(
        MigrationState(tmp_path, "milvus", {"drill": suffix}),
        lambda database: MilvusClient(
            uri=os.environ["MILVUS_URI"], token=os.environ.get("MILVUS_TOKEN", ""), db_name=database
        ),
        [kb_id],
        source_db,
    )
    cleanup.callback(vectors.close)
    assert vectors.scan()["orphans"] == [orphan]
    vectors.apply()
    vectors.scan()
    vectors.verify()
    vectors.apply()
    assert source.has_collection(orphan) and not source.has_collection(kb_id)
    vectors.rollback()
    with pytest.raises(RuntimeError):
        vectors.verify()
    # 统计计数不能把历史版本或已删行当成待复制的业务行。
    source.upsert(kb_id, [{"id": "one", "content": "updated", "embedding": [0.3, 0.4], "extra": "latest"}])
    source.insert(kb_id, [{"id": "deleted", "content": "remove", "embedding": [0.5, 0.6]}])
    source.flush(kb_id)
    source.delete(kb_id, ids=["deleted"])
    assert vectors.scan()["objects"][0]["baseline"]["rows"] == 1
    vectors.apply(copy=True)
    vectors.scan()
    vectors.verify()
    assert source.has_collection(kb_id) and vectors.target.has_collection(prefix + "_" + kb_id)
    vectors.rollback()
    assert source.has_collection(kb_id) and not vectors.target.has_collection(prefix + "_" + kb_id)

    # 应用自己的连接、建集合、检索、立即删除及删库访问相同物理命名空间。
    import asyncio
    from types import SimpleNamespace
    from yuxi.knowledge.base import KnowledgeBase
    from yuxi.knowledge.implementations.milvus import MilvusKB
    from yuxi.knowledge.graphs.milvus_graph_vector_store import MilvusGraphVectorStore
    from yuxi.models.providers.cache import model_cache

    app_store = MilvusKB.__new__(MilvusKB)
    app_store.connection_alias = "jwapp_" + suffix
    app_store.milvus_uri = os.environ["MILVUS_URI"]
    app_store.milvus_token = os.environ.get("MILVUS_TOKEN", "")
    app_store.milvus_db = prefix
    app_store.collections = {}
    cleanup.callback(_disconnect, app_store.connection_alias)
    app_store._init_connection()
    graph_store = MilvusGraphVectorStore()
    cleanup.callback(_disconnect, graph_store.connection_alias)
    monkeypatch.setattr(
        model_cache,
        "get_model_info",
        lambda _spec: SimpleNamespace(model_type="embedding", model_id="drill_embedding", dimension=2),
    )
    collection = app_store._create_kb_instance_sync(kb_id, "drill/embedding")
    assert collection.name == prefix + "_" + kb_id
    collection.insert([["one"], ["hello namespace"], ["chunk_one"], ["file_one"], [0], [[0.1, 0.2]]])
    collection.load()
    assert (
        collection.search(
            [[0.1, 0.2]],
            anns_field="embedding",
            param={"metric_type": "COSINE", "params": {"nprobe": 1}},
            limit=1,
            consistency_level="Strong",
        )[0][0].id
        == "one"
    )
    asyncio.run(app_store._delete_file_chunks_from_milvus(collection, "file_one"))
    assert (
        collection.query(expr='file_id == "file_one"', output_fields=["count(*)"], consistency_level="Strong")[0][
            "count(*)"
        ]
        == 0
    )
    for ending in ["_entity", "_triple"]:
        vectors.target.create_collection(prefix + "_" + kb_id + ending, schema=schema, index_params=indexes)

    async def no_pg_cleanup(self, _kb):
        return {"message": "storage cleanup only"}

    monkeypatch.setattr(KnowledgeBase, "cleanup_database_resources", no_pg_cleanup)
    asyncio.run(app_store.cleanup_database_resources(kb_id))
    assert vectors.target.list_collections() == []

    with graph.session() as session:
        assert (
            session.run(
                "MATCH (n:MilvusKB) WHERE n.kb_id IN $ids RETURN count(n) AS count", ids=[kb_id, orphan]
            ).single()["count"]
            == 0
        )
    cleanup.callback(_remove_nodes, graph, [kb_id, orphan])
    with graph.session() as session:
        session.run(
            f'CREATE (a:MilvusKB:Entity:`{kb_id}` {{kb_id: $kb, name: "one"}})-[:RELATION]->'
            f'(b:MilvusKB:Entity:`{kb_id}` {{kb_id: $kb, name: "two"}}), '
            f"(:MilvusKB:`{orphan}` {{kb_id: $orphan}})",
            kb=kb_id,
            orphan=orphan,
        ).consume()
    labels = Neo4jMigration(MigrationState(tmp_path, "neo4j", {"drill": suffix}), graph, [kb_id])
    assert orphan in labels.scan()["orphans"]
    labels.apply()
    labels.scan()
    labels.verify()
    labels.apply()
    with graph.session() as session:
        assert (
            session.run(
                f"MATCH (a:`{prefix}_{kb_id}`)-[r:RELATION]->(b:`{prefix}_{kb_id}`) RETURN count(r) AS count"
            ).single()["count"]
            == 1
        )
    labels.rollback()
    with graph.session() as session:
        assert session.run(f"MATCH (n:`{kb_id}`) RETURN count(n) AS count").single()["count"] == 2
        assert session.run(f"MATCH (n:`{orphan}`) RETURN count(n) AS count").single()["count"] == 1


def _remove_tables(engine):
    """仅清理空库前置条件通过后由本测试事务创建的两张表。"""
    with engine.begin() as connection:
        connection.execute(text("DROP TABLE references_test, knowledge_bases"))


def _remove_bucket(client, bucket, prefix):
    """只清理本测试已分配的桶，不使用共享旧桶。"""
    assert bucket.startswith(prefix + "-")
    if client.client.bucket_exists(bucket):
        for obj in client.client.list_objects(bucket, recursive=True):
            client.client.remove_object(bucket, obj.object_name)
        client.client.remove_bucket(bucket)


def _remove_database(database):
    """删除本测试专属 Milvus 库并关闭连接。"""
    assert database.startswith("jwtest_")
    client = MilvusClient(uri=os.environ["MILVUS_URI"], token=os.environ.get("MILVUS_TOKEN", ""))
    try:
        if database not in client.list_databases():
            return
        client.use_database(database)
        for name in client.list_collections():
            client.drop_collection(name)
        client.use_database("default")
        client.drop_database(database)
    finally:
        client.close()


def _remove_nodes(driver, ids):
    """只按本测试分配的知识库 ID 删除临时节点，释放关系。"""
    assert all(kb.startswith(("kb_ns_", "kb_orphan_")) for kb in ids)
    with driver.session() as session:
        driver.verify_connectivity()
        session.run("MATCH (n:MilvusKB) WHERE n.kb_id IN $ids DETACH DELETE n", ids=ids).consume()


def _disconnect(alias):
    """释放应用存储工厂在演练进程内分配的连接别名。"""
    from pymilvus import connections

    if connections.has_connection(alias):
        connections.disconnect(alias)
