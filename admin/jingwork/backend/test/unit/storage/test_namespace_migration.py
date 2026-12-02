"""迁移的独立记录、冲突、幂等、过期计划及 URL 引用回归。"""

import copy
import json
import re
from types import SimpleNamespace
from urllib.parse import quote

import pytest
from pymilvus import DataType

from yuxi.storage.namespace_migration.buckets import referenced_objects, rewrite_references, unresolved_bucket_queries
from yuxi.storage.namespace_migration.prefixes import MilvusMigration, Neo4jMigration
from yuxi.storage.namespace_migration.state import MigrationState


@pytest.mark.parametrize(
    "reference",
    [
        "minio://public/a.png",
        "/minio/public/a.png",
        "http://example.test:9000/public/a.png",
        "boyun/public/a.png",
        quote("minio://public/a.png", safe=""),
        "/preview?object=a.png&bucket=public",
        "/preview?bucket=public&object=a.png",
    ],
)
def test_rewrites_reference_forms_and_extracts_the_same_object(reference):
    rewritten = rewrite_references(reference, {"public": "jingwork-public"})
    assert "jingwork-public" in rewritten
    assert referenced_objects(reference, {"public"}) == {("public", "a.png")}


def test_rewrites_json_without_changing_non_references():
    before = {"items": ["/minio/public/a.png", None, 4], "other": "https://cdn.example.test/public/a.png"}
    assert rewrite_references(before, {"public": "jingwork-public"}) == {
        "items": ["/minio/jingwork-public/a.png", None, 4],
        "other": before["other"],
    }
    assert rewrite_references("/minio/public-other/a.png", {"public": "new-public"}) == "/minio/public-other/a.png"
    assert rewrite_references("?bucket=public-other", {"public": "new-public"}) == "?bucket=public-other"
    assert unresolved_bucket_queries("/preview?bucket=public", {"public"})
    assert not unresolved_bucket_queries("/preview?bucket=public&object=a", {"public"})
    assert referenced_objects("minio://public/a%252Fb.png", {"public"}) == {("public", "a%2Fb.png")}


def test_scan_preserves_applied_record_and_unapplied_verify_fails(tmp_path):
    state = MigrationState(tmp_path, "milvus", {"environment": "one"})
    state.scan({"objects": []})
    with pytest.raises(RuntimeError, match="尚未完成"):
        state.require_completed()
    operation = state.begin({"key": "kb_a"})
    state.complete(operation)
    state.finish()
    original = state.applied_path.read_bytes()
    state.scan({"objects": [{"alreadyPresent": True}]})
    assert state.applied_path.read_bytes() == original
    assert state.require_completed()[0]["key"] == "kb_a"
    assert state.applied_path.stat().st_mode & 0o777 == 0o600
    with pytest.raises(RuntimeError, match="环境不匹配"):
        MigrationState(tmp_path, "milvus", {"environment": "two"})


class FakeMilvus:
    def __init__(self, databases, database):
        self.databases, self.database = databases, database

    def list_databases(self):
        return list(self.databases)

    def create_database(self, name):
        self.databases[name] = {}

    def list_collections(self):
        return list(self.databases[self.database])

    def has_collection(self, name):
        return name in self.databases[self.database]

    def describe_collection(self, name):
        assert self.has_collection(name)
        return {
            "fields": [
                {"name": "id", "type": DataType.VARCHAR, "is_primary": True, "params": {"max_length": 64}},
                {"name": "embedding", "type": DataType.FLOAT_VECTOR, "params": {"dim": 2}},
            ]
        }

    def list_indexes(self, name):
        return []

    def load_collection(self, name):
        assert self.has_collection(name)

    def query(self, name, **kwargs):
        assert kwargs == {"filter": "", "output_fields": ["count(*)"], "consistency_level": "Strong"}
        return [{"count(*)": len(self.databases[self.database][name])}]

    def rename_collection(self, old, new, target_db):
        self.databases[target_db][new] = self.databases[self.database].pop(old)

    def close(self):
        pass


def milvus_migration(tmp_path):
    databases = {"default": {"kb_owned": [{"id": "one"}], "kb_other": [{"id": "other"}]}}
    state = MigrationState(tmp_path, "milvus", {"test": "milvus"})
    migration = MilvusMigration(state, lambda database: FakeMilvus(databases, database), ["kb_owned"], "default")
    return migration, databases


def test_milvus_rename_rescan_verify_and_rollback_leave_orphans_untouched(tmp_path):
    migration, databases = milvus_migration(tmp_path)
    assert migration.scan()["orphans"] == ["kb_other"]
    migration.apply()
    assert "kb_owned" not in databases["default"]
    assert databases["jingwork"]["jingwork_kb_owned"] == [{"id": "one"}]
    migration.scan()
    migration.verify()
    migration.apply()
    migration.rollback()
    assert databases["default"]["kb_owned"] == [{"id": "one"}]
    assert databases["default"]["kb_other"] == [{"id": "other"}]
    assert not databases["jingwork"]
    with pytest.raises(RuntimeError, match="尚未完成"):
        migration.verify()


def test_milvus_stale_plan_and_unrecorded_target_are_rejected(tmp_path):
    migration, databases = milvus_migration(tmp_path)
    migration.scan()
    databases["default"]["kb_owned"].append({"id": "new"})
    with pytest.raises(RuntimeError, match="基线已变化"):
        migration.apply()
    migration.scan()
    databases["jingwork"]["jingwork_kb_owned"] = []
    with pytest.raises(RuntimeError, match="现场"):
        migration.apply()
    assert "kb_owned" in databases["default"]


class FakeNeo4j:
    def __init__(self):
        self.nodes = [
            {"labels": {"MilvusKB", "kb_owned", "Entity"}, "id": "one", "name": "unchanged"},
            {"labels": {"MilvusKB", "kb_other", "Chunk"}, "id": "two"},
        ]
        self.relationships = [("one", "one", "RELATION")]

    def session(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return None

    def run(self, query):
        if query.startswith("CALL db.labels"):
            return [{"label": label} for node in self.nodes for label in node["labels"]]
        labels = re.findall(r"`([^`]+)`", query)
        if "SET n:" in query:
            old, new = labels[:2]
            for node in self.nodes:
                if old in node["labels"]:
                    node["labels"].add(new)
                    node["labels"].discard(old)
            return SimpleNamespace(consume=lambda: None)
        count = sum(labels[0] in node["labels"] for node in self.nodes)
        return SimpleNamespace(single=lambda: {"count": count})

    def close(self):
        pass


def test_neo4j_labels_preserve_nodes_relations_and_rollback_after_rescan(tmp_path):
    driver = FakeNeo4j()
    original = copy.deepcopy(driver.nodes)
    migration = Neo4jMigration(MigrationState(tmp_path, "neo4j", {}), driver, ["kb_owned"])
    assert migration.scan()["orphans"] == ["kb_other"]
    migration.apply()
    assert driver.nodes[0]["labels"] == {"MilvusKB", "jingwork_kb_owned", "Entity"}
    assert driver.nodes[0]["name"] == "unchanged"
    assert driver.nodes[1] == original[1]
    migration.scan()
    migration.apply()
    migration.verify()
    migration.rollback()
    assert driver.nodes == original
    assert driver.relationships == [("one", "one", "RELATION")]


def test_neo4j_pending_intent_can_rollback_partial_batches(tmp_path):
    driver = FakeNeo4j()
    state = MigrationState(tmp_path, "neo4j", {})
    migration = Neo4jMigration(state, driver, ["kb_owned"])
    item = migration.scan()["objects"][0]
    state.begin({"key": "kb_owned", **item})
    driver.nodes[0]["labels"] = {"MilvusKB", "jingwork_kb_owned", "Entity"}
    recovered = Neo4jMigration(MigrationState(tmp_path, "neo4j", {}), driver, ["kb_owned"])
    with pytest.raises(RuntimeError, match="尚未完成"):
        recovered.verify()
    recovered.rollback()
    assert driver.nodes[0]["labels"] == {"MilvusKB", "kb_owned", "Entity"}
    assert json.loads(state.applied_path.read_text())["operations"] == []


@pytest.mark.parametrize("stage", ["apply", "verify"])
@pytest.mark.parametrize("target", [False, True])
def test_milvus_rejects_owned_collection_appearing_after_scan(tmp_path, stage, target):
    migration, databases = milvus_migration(tmp_path)
    plan = migration.scan()
    assert plan["absent"] == ["kb_owned_entity", "kb_owned_triple"]
    if stage == "verify":
        migration.apply()
    if "jingwork" not in databases:
        databases["jingwork"] = {}
        migration.target = migration.factory("jingwork")
    database, name = ("jingwork", "jingwork_kb_owned_entity") if target else ("default", "kb_owned_entity")
    databases[database][name] = []
    with pytest.raises(RuntimeError, match="记录外"):
        getattr(migration, stage)()
    assert name in databases[database]


@pytest.mark.parametrize("stage", ["apply", "verify"])
@pytest.mark.parametrize("target", [False, True])
def test_neo4j_rejects_owned_label_appearing_after_scan(tmp_path, stage, target):
    driver = FakeNeo4j()
    migration = Neo4jMigration(MigrationState(tmp_path, "neo4j", {}), driver, ["kb_owned", "kb_empty"])
    assert migration.scan()["absent"] == ["kb_empty"]
    if stage == "verify":
        migration.apply()
    label = "jingwork_kb_empty" if target else "kb_empty"
    driver.nodes.append({"labels": {label}, "id": "new"})
    with pytest.raises(RuntimeError, match="记录外"):
        getattr(migration, stage)()
    assert driver.nodes[-1]["labels"] == {label}


@pytest.mark.parametrize("store", ["milvus", "neo4j"])
@pytest.mark.parametrize("stage", ["verify", "rollback"])
def test_changed_pg_ownership_prevents_recorded_storage_operations(tmp_path, store, stage):
    if store == "milvus":
        migration, _databases = milvus_migration(tmp_path)
    else:
        migration = Neo4jMigration(MigrationState(tmp_path, "neo4j", {}), FakeNeo4j(), ["kb_owned"])
    migration.scan()
    migration.apply()
    migration.ids = []
    with pytest.raises(RuntimeError, match="非本系统"):
        getattr(migration, stage)()


def test_bucket_copy_record_cannot_redirect_to_another_namespace():
    from unittest.mock import Mock
    from yuxi.storage.minio import MinIOClient
    from yuxi.storage.namespace_migration.buckets import BucketMigration

    migration = BucketMigration(Mock(), Mock(), MinIOClient(), ["kb_owned"])
    valid = {"old": "knowledgebases", "new": "jingwork-knowledgebases", "object": "kb_owned/one"}
    migration._validate_copy(valid)
    for mutation in [
        {"old": "openknow-knowledgebases"},
        {"new": "openknow-knowledgebases"},
        {"key": "knowledgebases/other"},
    ]:
        with pytest.raises(RuntimeError, match="映射以外"):
            migration._validate_copy({**valid, **mutation})
