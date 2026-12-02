"""配置缺失、命名隔离与生产代码消费的回归验证。"""

import pytest

from yuxi.storage.names import (
    StorageNamespaceConfigError,
    minio_bucket_prefix,
    validate_storage_namespace_config,
)


@pytest.mark.parametrize("key", ["MINIO_BUCKET_PREFIX", "MILVUS_DB", "MILVUS_COLLECTION_PREFIX", "NEO4J_LABEL_PREFIX"])
@pytest.mark.parametrize("value", [None, "", " ", "UPPER", "has.dot", "prefix/"])
def test_missing_or_invalid_configuration_fails(monkeypatch, key, value):
    if value is None:
        monkeypatch.delenv(key)
    else:
        monkeypatch.setenv(key, value)
    with pytest.raises(StorageNamespaceConfigError, match=key):
        validate_storage_namespace_config()


def test_default_database_is_rejected(monkeypatch):
    monkeypatch.setenv("MILVUS_DB", "default")
    with pytest.raises(StorageNamespaceConfigError, match="专属"):
        validate_storage_namespace_config()


@pytest.mark.parametrize("prefix", ["a", "a-1", "a" * 40])
def test_minio_valid_prefixes(monkeypatch, prefix):
    monkeypatch.setenv("MINIO_BUCKET_PREFIX", prefix)
    assert minio_bucket_prefix() == prefix


@pytest.mark.parametrize("prefix", ["-a", "a-", "a_b", "a" * 41])
def test_minio_invalid_prefixes(monkeypatch, prefix):
    monkeypatch.setenv("MINIO_BUCKET_PREFIX", prefix)
    with pytest.raises(StorageNamespaceConfigError):
        minio_bucket_prefix()


def test_names_are_isolated_for_identical_knowledge_ids(monkeypatch):
    from yuxi.storage.names import (
        document_collection_name,
        graph_entity_collection_name,
        graph_triple_collection_name,
    )
    from yuxi.storage.minio import MinIOClient
    from yuxi.storage.neo4j import safe_neo4j_label

    results = []
    for prefix in ["jingwork", "other"]:
        for key in ["MINIO_BUCKET_PREFIX", "MILVUS_COLLECTION_PREFIX", "NEO4J_LABEL_PREFIX"]:
            monkeypatch.setenv(key, prefix)
        names = (
            MinIOClient.get_kb_bucket("documents"),
            MinIOClient.get_image_bucket(),
            MinIOClient.get_public_bucket(),
            document_collection_name("kb_same"),
            graph_entity_collection_name("kb_same"),
            graph_triple_collection_name("kb_same"),
            safe_neo4j_label("kb_same"),
        )
        assert all(name.startswith(prefix) for name in names)
        results.append(set(names))
    assert results[0].isdisjoint(results[1])


@pytest.mark.parametrize("key", ["MILVUS_COLLECTION_PREFIX", "NEO4J_LABEL_PREFIX"])
@pytest.mark.parametrize("prefix", ["0start", "has-dash", "x" * 33])
def test_vector_and_graph_prefixes_are_stricter(monkeypatch, key, prefix):
    monkeypatch.setenv(key, prefix)
    with pytest.raises(StorageNamespaceConfigError, match=key):
        validate_storage_namespace_config()


@pytest.mark.asyncio
@pytest.mark.parametrize("key", ["MINIO_BUCKET_PREFIX", "MILVUS_DB", "MILVUS_COLLECTION_PREFIX", "NEO4J_LABEL_PREFIX"])
@pytest.mark.parametrize("process", ["api", "worker"])
async def test_process_startup_fails_before_database_resources(monkeypatch, key, process):
    from unittest.mock import Mock

    from fastapi import FastAPI
    from server.utils.lifespan import _startup
    from yuxi.services.run_worker import _worker_startup
    from yuxi.storage.postgres.manager import pg_manager

    initialize = Mock(side_effect=AssertionError("不得在命名配置失败后启动数据库"))
    monkeypatch.setattr(pg_manager, "initialize", initialize)
    monkeypatch.delenv(key)
    with pytest.raises(StorageNamespaceConfigError, match=key):
        if process == "api":
            await _startup(FastAPI())
        else:
            await _worker_startup({})
    initialize.assert_not_called()


def test_milvus_connections_use_their_own_alias_and_propagate_switch_failure(monkeypatch):
    from unittest.mock import Mock

    from yuxi.knowledge.implementations import milvus as documents
    from yuxi.knowledge.graphs import milvus_graph_vector_store as graphs

    for module, cls in [(documents, documents.MilvusKB), (graphs, graphs.MilvusGraphVectorStore)]:
        instance = cls.__new__(cls)
        instance.milvus_uri = "http://milvus.example.test:19530"
        instance.milvus_token = ""
        instance.connection_alias = "test_own_alias"
        instance.milvus_db = "jingwork"
        monkeypatch.setattr(module.connections, "connect", Mock())
        monkeypatch.setattr(module.connections, "has_connection", lambda _alias: False)
        listing = Mock(return_value=[])
        create = Mock()
        switch = Mock()
        monkeypatch.setattr(module.db, "list_database", listing)
        monkeypatch.setattr(module.db, "create_database", create)
        monkeypatch.setattr(module.db, "using_database", switch)
        instance._init_connection()
        listing.assert_called_once_with(using="test_own_alias")
        create.assert_called_once_with("jingwork", using="test_own_alias")
        switch.assert_called_once_with("jingwork", using="test_own_alias")
        switch.side_effect = RuntimeError("switch rejected")
        with pytest.raises(RuntimeError, match="switch rejected"):
            instance._init_connection()


def test_new_public_url_is_normalized_but_private_images_are_not():
    from yuxi.storage.minio.client import normalize_public_minio_url

    assert (
        normalize_public_minio_url("http://minio.example.test:9000/jingwork-public/a.png")
        == "/minio/jingwork-public/a.png"
    )
    private = "http://minio.example.test:9000/jingwork-kb-images/a.png"
    assert normalize_public_minio_url(private) == private


def test_graph_node_projection_hides_prefixed_internal_label():
    from yuxi.knowledge.graphs.milvus_graph_service import MilvusGraphService

    service = MilvusGraphService.__new__(MilvusGraphService)
    service.kb_id = "kb_test"
    node = service._normalize_node(
        {
            "id": "one",
            "labels": ["MilvusKB", "jingwork_kb_test", "Entity"],
            "properties": {"kb_id": "kb_test", "name": "one"},
        },
        "kb_test",
    )
    assert node["labels"] == ["Entity"]


@pytest.mark.parametrize("scheme", ["minio://", "http://minio.example.test:9000/"])
@pytest.mark.parametrize("bucket", ["openknow-knowledgebases", "knowledgebases", "kb-images", "public"])
def test_other_and_legacy_bucket_urls_are_rejected(scheme, bucket):
    from yuxi.knowledge.utils.kb_utils import is_minio_url, parse_minio_url

    url = scheme + bucket + "/file.pdf"
    assert not is_minio_url(url)
    with pytest.raises(ValueError):
        parse_minio_url(url)


@pytest.mark.parametrize("scheme", ["minio://", "http://minio.example.test:9000/"])
def test_current_bucket_url_retains_object_decoding(scheme):
    from yuxi.knowledge.utils.kb_utils import is_minio_url, parse_minio_url

    url = scheme + "jingwork-knowledgebases/file%20one.pdf"
    assert is_minio_url(url)
    assert parse_minio_url(url) == ("jingwork-knowledgebases", "file one.pdf")


@pytest.mark.parametrize("bucket", ["other-public", "knowledgebases"])
def test_minio_sync_operations_reject_unowned_buckets_before_connecting(bucket):
    from yuxi.storage.minio.client import MinIOClient, StorageError

    client = MinIOClient()
    for method, args in [
        (client.ensure_bucket_exists, ()),
        (client.upload_file, ("one", b"data")),
        (client.download_file, ("one",)),
        (client.get_presigned_url, ("one",)),
        (client.delete_file, ("one",)),
        (client.file_exists, ("one",)),
        (client.stat_file, ("one",)),
    ]:
        with pytest.raises(StorageError, match="命名空间"):
            method(bucket, *args)
    assert client._client is None


@pytest.mark.asyncio
@pytest.mark.parametrize("bucket", ["other-public", "kb-images"])
async def test_minio_async_operations_reject_unowned_buckets_before_connecting(bucket):
    from yuxi.storage.minio.client import MinIOClient, StorageError

    client = MinIOClient()
    for method, args in [
        (client.adownload_response, ("one",)),
        (client.adownload_file, ("one",)),
        (client.adelete_file, ("one",)),
        (client.adelete_objects_by_prefix, ("one/",)),
        (client.alist_object_metadata, ("one/",)),
        (client.adelete_bucket, ()),
    ]:
        with pytest.raises(StorageError, match="命名空间"):
            await method(bucket, *args)
    assert client._client is None


def test_explicit_private_buckets_allow_shared_private_storage(monkeypatch):
    from yuxi.storage.minio import MinIOClient

    monkeypatch.setenv("MINIO_DOCUMENT_BUCKET", "work-prod")
    monkeypatch.setenv("MINIO_IMAGE_BUCKET", "work-prod")
    monkeypatch.setenv("MINIO_PUBLIC_BUCKET", "work-prod-public")
    validate_storage_namespace_config()
    assert MinIOClient.get_kb_bucket("documents") == "work-prod"
    assert MinIOClient.get_image_bucket() == "work-prod"
    assert MinIOClient.get_public_bucket() == "work-prod-public"
    assert MinIOClient.all_bucket_names() == {"work-prod", "work-prod-public"}


@pytest.mark.parametrize(
    "name", ["UPPER", "bad/one", "ab", "x" * 64, "", "public", "knowledgebases", "kb-images", "knowledge"]
)
def test_explicit_bucket_names_are_validated(monkeypatch, name):
    monkeypatch.setenv("MINIO_DOCUMENT_BUCKET", name)
    with pytest.raises(StorageNamespaceConfigError, match="桶名"):
        validate_storage_namespace_config()


def test_public_bucket_cannot_reuse_private_bucket(monkeypatch):
    monkeypatch.setenv("MINIO_DOCUMENT_BUCKET", "work-prod")
    monkeypatch.setenv("MINIO_PUBLIC_BUCKET", "work-prod")
    with pytest.raises(StorageNamespaceConfigError, match="公开桶"):
        validate_storage_namespace_config()
