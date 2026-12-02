"""Milvus 集合与 Neo4j 标签的显式迁移，孤儿对象只报告。"""

import hashlib
import json

from yuxi.storage.names import document_collection_name
from yuxi.storage.names import milvus_database
from yuxi.storage.neo4j import safe_neo4j_label

from .state import fingerprint


class MilvusMigration:
    """按 PG 归属跨库改名，或保留源集合复制到目标库。"""

    def __init__(self, state, client_factory, knowledge_ids: list[str], source_db: str):
        self.state = state
        self.factory = client_factory
        self.ids = knowledge_ids
        self.source_db = source_db
        self.target_db = milvus_database()
        self.source = client_factory(source_db)
        self.target = client_factory(self.target_db) if self.target_db in self.source.list_databases() else None

    def scan(self):
        """只读列出当前 PG 拥有的集合，以及未归属源集合。"""
        source_names = set(self.source.list_collections())
        target_names = set(self.target.list_collections()) if self.target else set()
        owned = {kb + suffix for kb in self.ids for suffix in ("", "_entity", "_triple")}
        objects = []
        absent = []
        for old in sorted(owned):
            new = document_collection_name(old)
            if old not in source_names and new not in target_names:
                absent.append(old)
                continue
            objects.append(
                {
                    "old": old,
                    "new": new,
                    "sourceExists": old in source_names,
                    "targetExists": new in target_names,
                    "baseline": self._snapshot(self.source, old) if old in source_names else None,
                }
            )
        return self.state.scan(
            {
                "scope": fingerprint(self.ids),
                "objects": objects,
                "absent": absent,
                "orphans": sorted(source_names - owned),
            }
        )

    def apply(self, *, copy=False):
        """逐集合持久化意图和结果；过期计划与未知目标拒绝执行。"""
        plan = self.state.plan()
        if plan["scope"] != fingerprint(self.ids):
            raise RuntimeError("PG 知识库清单已变化，请重新 scan")
        self._check_unplanned({item["old"] for item in plan["objects"]})
        if self.target is None:
            self.source.create_database(self.target_db)
            self.target = self.factory(self.target_db)
        owned = {kb + suffix for kb in self.ids for suffix in ("", "_entity", "_triple")}
        for item in plan["objects"]:
            if item["old"] not in owned or item["new"] != document_collection_name(item["old"]):
                raise RuntimeError("计划包含非本系统知识库集合")
            key = item["old"]
            existing = next((o for o in self.state.applied["operations"] if o["key"] == key), None)
            if existing:
                if existing["status"] != "applied":
                    raise RuntimeError(f"集合 {key} 存在未确认结果，请核对现场后回滚")
                self._verify_operation(existing)
                continue
            if not item["sourceExists"] or item["targetExists"]:
                raise RuntimeError(f"集合 {key} 源缺失或目标冲突，不能接管未记录对象")
            if not self.source.has_collection(key) or self.target.has_collection(item["new"]):
                raise RuntimeError(f"集合 {key} 现场与扫描计划不一致")
            if self._snapshot(self.source, key) != item["baseline"]:
                raise RuntimeError(f"集合 {key} 基线已变化，请停写并重新 scan")
            operation = self.state.begin({"key": key, **item, "mode": "copy" if copy else "rename"})
            if copy:
                operation["content"] = self._copy(item["old"], item["new"])
                self.state.save()
            else:
                self.source.rename_collection(item["old"], item["new"], target_db=self.target_db)
            self._verify_operation(operation)
            self.state.complete(operation)
        self.state.finish()

    def verify(self):
        """以执行记录检查真实源、目标、结构、索引和行数。"""
        operations = self.state.require_completed()
        self._check_unplanned({operation["old"] for operation in operations})
        for operation in operations:
            self._verify_operation(operation)

    def rollback(self):
        """仅反向处理已记录对象；拷贝回滚保留源集合。"""
        for operation in self.state.applied["operations"]:
            self._validate_operation(operation)
        for operation in list(reversed(self.state.applied["operations"])):
            old, new = operation["old"], operation["new"]
            source_exists = self.source.has_collection(old)
            target_exists = bool(self.target and self.target.has_collection(new))
            if operation["mode"] == "copy":
                if operation["status"] != "applied":
                    raise RuntimeError(f"{old} 复制结果未确认，请人工核对目标后恢复")
                self._verify_operation(operation)
                self.target.drop_collection(new)
            elif not source_exists and target_exists:
                if self._snapshot(self.target, new) != operation["baseline"]:
                    raise RuntimeError(f"{new} 已变化，拒绝覆盖回滚")
                self.target.rename_collection(new, old, target_db=self.source_db)
            elif not source_exists or target_exists:
                raise RuntimeError(f"{old} 回滚存在冲突，请核对执行记录")
            self.state.applied["operations"].remove(operation)
            self.state.applied["completed"] = False
            self.state.save()
        self.state.applied["completed"] = False
        self.state.save()

    def close(self):
        """释放一次性迁移连接。"""
        self.source.close()
        if self.target:
            self.target.close()

    def _check_unplanned(self, recorded):
        """扫描后新增的归属集合必须重新纳入计划，不能漏过验收。"""
        source_names = set(self.source.list_collections())
        target_names = set(self.target.list_collections()) if self.target else set()
        for old in (kb + suffix for kb in self.ids for suffix in ("", "_entity", "_triple")):
            if old not in recorded and (old in source_names or document_collection_name(old) in target_names):
                raise RuntimeError(f"出现计划或记录外的归属集合: {old}，请重新 scan")

    def _validate_operation(self, operation):
        """执行记录也是文件输入，反向操作前重新核对当前 PG 归属。"""
        owned = {kb + suffix for kb in self.ids for suffix in ("", "_entity", "_triple")}
        if (
            operation["old"] not in owned
            or operation["key"] != operation["old"]
            or operation["new"] != document_collection_name(operation["old"])
            or operation["mode"] not in ("copy", "rename")
        ):
            raise RuntimeError("执行记录包含非本系统知识库集合或非法模式")

    def _snapshot(self, client, name):
        """规范化 SDK 元数据，忽略集合和字段的服务器生成 ID。"""
        from pymilvus import CollectionSchema

        schema = CollectionSchema.construct_from_dict(client.describe_collection(name)).to_dict()
        indexes = []
        for index_name in sorted(client.list_indexes(name)):
            index = client.describe_index(name, index_name)
            indexes.append(
                {k: index[k] for k in ("field_name", "index_name", "index_type", "metric_type", "params") if k in index}
            )
        client.load_collection(name)
        rows = client.query(name, filter="", output_fields=["count(*)"], consistency_level="Strong")[0]["count(*)"]
        return {"rows": int(rows), "schema": schema, "indexes": indexes}

    def _copy(self, old, new):
        """保留业务 ID、分区和索引；BM25 输出由目标函数重建。"""
        from pymilvus import CollectionSchema

        description = self.source.describe_collection(old)
        schema = CollectionSchema.construct_from_dict(description)
        if schema.auto_id or any(f.is_partition_key for f in schema.fields):
            raise RuntimeError("复制模式只支持 JingWork 显式主键、非分区键的业务集合")
        self.target.create_collection(new, schema=schema, consistency_level="Strong")
        for partition in self.source.list_partitions(old):
            if partition != "_default":
                self.target.create_partition(new, partition)
        for index_name in self.source.list_indexes(old):
            index = self.source.describe_index(old, index_name)
            params = self.target.prepare_index_params()
            params.add_index(
                field_name=index["field_name"],
                index_name=index_name,
                index_type=index["index_type"],
                metric_type=index.get("metric_type"),
                params=index.get("params", {}),
            )
            self.target.create_index(new, params)
        self.source.load_collection(old)
        for partition in self.source.list_partitions(old):
            iterator = self.source.query_iterator(
                old, output_fields=self._fields(description), partition_names=[partition], consistency_level="Strong"
            )
            try:
                while rows := iterator.next():
                    outputs = self._outputs(description)
                    rows = [{k: v for k, v in row.items() if k not in outputs} for row in rows]
                    self.target.insert(new, rows, partition_name=partition)
            finally:
                iterator.close()
        self.target.flush(new)
        self.target.load_collection(new)
        content = self._content_digest(self.source, old)
        if self._content_digest(self.target, new) != content:
            raise RuntimeError(f"{new} 复制内容不一致")
        return content

    def _fields(self, description):
        """显式包含向量字段，并排除函数生成字段。"""
        outputs = self._outputs(description)
        return ["*"] + [
            f["name"] for f in description["fields"] if not f.get("is_function_output") and f["name"] not in outputs
        ]

    def _outputs(self, description):
        """识别不能由复制进程直接写入的函数输出字段。"""
        return {f["name"] for f in description["fields"] if f.get("is_function_output")} | {
            name for function in description.get("functions", []) for name in function.get("output_field_names", [])
        }

    def _content_digest(self, client, name):
        """顺序无关的全量业务字段摘要，内存占用限制为一个批次。"""
        description = client.describe_collection(name)
        fields = self._fields(description)
        outputs = self._outputs(description)
        iterator = client.query_iterator(name, output_fields=fields, consistency_level="Strong")
        count, total, xor = 0, 0, 0
        try:
            while rows := iterator.next():
                for row in rows:
                    row = {k: v for k, v in row.items() if k not in outputs}
                    digest = int(hashlib.sha256(json.dumps(row, sort_keys=True, default=str).encode()).hexdigest(), 16)
                    count += 1
                    total = (total + digest) % (1 << 256)
                    xor ^= digest
        finally:
            iterator.close()
        return {"rows": count, "sum": hex(total), "xor": hex(xor)}

    def _verify_operation(self, operation):
        """拒绝源/目标状态与已执行模式不符的假成功。"""
        self._validate_operation(operation)
        old, new = operation["old"], operation["new"]
        if not self.target or not self.target.has_collection(new):
            raise RuntimeError(f"目标集合不存在: {new}")
        if self.source.has_collection(old) != (operation["mode"] == "copy"):
            raise RuntimeError(f"源集合状态与迁移模式不符: {old}")
        if self._snapshot(self.target, new) != operation["baseline"]:
            raise RuntimeError(f"目标集合结构、索引或行数不一致: {new}")
        if operation["mode"] == "copy":
            if not operation.get("content") or self._content_digest(self.target, new) != operation["content"]:
                raise RuntimeError(f"目标集合内容摘要不一致: {new}")
            if self._content_digest(self.source, old) != operation["content"]:
                raise RuntimeError(f"源集合在复制后发生变化: {old}")


class Neo4jMigration:
    """仅重标记当前 PG 知识库对应的标签，固定标签和关系保持不变。"""

    def __init__(self, state, driver, knowledge_ids: list[str]):
        self.state, self.driver, self.ids = state, driver, knowledge_ids

    def scan(self):
        """只读枚举知识库标签、节点数和孤儿标签。"""
        objects = []
        absent = []
        with self.driver.session() as session:
            labels = {r["label"] for r in session.run("CALL db.labels() YIELD label RETURN label")}
            for old in self.ids:
                safe_neo4j_label(old)
                new = safe_neo4j_label(old)
                count = self._count(session, old)
                target = self._count(session, new)
                if count or target:
                    objects.append({"old": old, "new": new, "rows": count, "targetRows": target})
                else:
                    absent.append(old)
        return self.state.scan(
            {
                "scope": fingerprint(self.ids),
                "objects": objects,
                "absent": absent,
                "orphans": sorted(label for label in labels if label.startswith("kb_") and label not in self.ids),
            }
        )

    def apply(self, **_kwargs):
        """在意图落盘后分批改标签，现场数量变化时拒绝执行。"""
        plan = self.state.plan()
        if plan["scope"] != fingerprint(self.ids):
            raise RuntimeError("PG 知识库清单已变化，请重新 scan")
        with self.driver.session() as session:
            self._check_unplanned(session, {item["old"] for item in plan["objects"]})
            for item in plan["objects"]:
                if item["old"] not in self.ids or item["new"] != safe_neo4j_label(item["old"]):
                    raise RuntimeError("计划包含非本系统知识库标签")
                existing = next((o for o in self.state.applied["operations"] if o["key"] == item["old"]), None)
                if existing:
                    if existing["status"] != "applied":
                        raise RuntimeError("存在分批迁移未确认结果，请执行 rollback 后重扫")
                    self._verify_operation(session, existing)
                    continue
                if item["targetRows"] or self._count(session, item["new"]):
                    raise RuntimeError(f"目标标签冲突: {item['new']}")
                if not item["rows"] or self._count(session, item["old"]) != item["rows"]:
                    raise RuntimeError(f"源标签数量变化: {item['old']}")
                operation = self.state.begin({"key": item["old"], **item})
                self._rename(session, item["old"], item["new"])
                self._verify_operation(session, operation)
                self.state.complete(operation)
        self.state.finish()

    def verify(self):
        """按已执行记录对账，不能由重扫报告推定成功。"""
        operations = self.state.require_completed()
        with self.driver.session() as session:
            self._check_unplanned(session, {operation["old"] for operation in operations})
            for operation in operations:
                self._verify_operation(session, operation)

    def rollback(self):
        """反向改回已记录标签，支持本工具中断后的部分批次回滚。"""
        for operation in self.state.applied["operations"]:
            self._validate_operation(operation)
        with self.driver.session() as session:
            for operation in list(reversed(self.state.applied["operations"])):
                old, new = operation["old"], operation["new"]
                if self._count(session, old) + self._count(session, new) != operation["rows"]:
                    raise RuntimeError(f"{new} 回滚基线不一致")
                self._rename(session, new, old)
                if self._count(session, old) != operation["rows"] or self._count(session, new):
                    raise RuntimeError(f"{new} 回滚未完成")
                self.state.applied["operations"].remove(operation)
                self.state.applied["completed"] = False
                self.state.save()
        self.state.applied["completed"] = False
        self.state.save()

    def close(self):
        """关闭独立驱动。"""
        self.driver.close()

    def _check_unplanned(self, session, recorded):
        """不存在的标签在扫描后出现时必须重新扫描并核对归属。"""
        for old in self.ids:
            if old not in recorded and (self._count(session, old) or self._count(session, safe_neo4j_label(old))):
                raise RuntimeError(f"出现计划或记录外的归属标签: {old}，请重新 scan")

    def _validate_operation(self, operation):
        """任何记录内标签都必须仍由当前 PG 知识库拥有。"""
        if (
            operation["old"] not in self.ids
            or operation["key"] != operation["old"]
            or operation["new"] != safe_neo4j_label(operation["old"])
        ):
            raise RuntimeError("执行记录包含非本系统知识库标签")

    def _count(self, session, label):
        """标签只来自已校验的 PG ID 或前缀命名函数。"""
        safe_neo4j_label(label)
        return session.run(f"MATCH (n:`{label}`) RETURN count(n) AS count").single()["count"]

    def _rename(self, session, old, new):
        """每批在 Neo4j 隐式事务中提交，节点属性和关系不改写。"""
        safe_neo4j_label(old)
        safe_neo4j_label(new)
        session.run(
            f"MATCH (n:`{old}`) CALL {{ WITH n SET n:`{new}` REMOVE n:`{old}` }} IN TRANSACTIONS OF 10000 ROWS"
        ).consume()

    def _verify_operation(self, session, operation):
        """旧标签必须清零，目标数量必须等于迁移前基线。"""
        self._validate_operation(operation)
        if self._count(session, operation["old"]) or self._count(session, operation["new"]) != operation["rows"]:
            raise RuntimeError(f"标签迁移对账失败: {operation['old']}")
