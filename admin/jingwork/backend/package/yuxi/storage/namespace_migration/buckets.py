"""只复制本系统知识库或 PostgreSQL 引用的对象，引用改写可逐行回滚。"""

import hashlib
import json
import re
from urllib.parse import parse_qs, quote, unquote, urlsplit

from minio.commonconfig import CopySource
from minio.error import S3Error
from sqlalchemy import text
from yuxi.storage.minio import MinIOClient

from .postgres import quoted_column, readonly, reference_columns
from .state import fingerprint


def rewrite_references(value, mapping: dict[str, str]):
    """处理文本和 JSON 的 URL 引用，保留键、空值与非引用文本。"""
    if isinstance(value, list):
        return [rewrite_references(item, mapping) for item in value]
    if isinstance(value, dict):
        rewritten = {rewrite_references(key, mapping): rewrite_references(item, mapping) for key, item in value.items()}
        if len(rewritten) != len(value):
            raise RuntimeError("JSON 引用改写产生重复键")
        return rewritten
    if not isinstance(value, str):
        return value
    for old, new in mapping.items():
        for prefix in ("minio://", "/minio/", ":9000/", "boyun/"):
            value = value.replace(prefix + old + "/", prefix + new + "/")
            encoded_old = quote(prefix + old + "/", safe="")
            encoded_new = quote(prefix + new + "/", safe="")
            value = re.sub(re.escape(encoded_old), lambda _m: encoded_new, value, flags=re.IGNORECASE)
        value = re.sub(r"(?<=[?&])bucket=" + re.escape(old) + r'(?=[&#\s"\']|$)', "bucket=" + new, value)
        value = re.sub(
            r"(?i)(%3f|%26)bucket%3d" + re.escape(old) + r"(?=%26|%23|$)", lambda m: m[1] + "bucket%3D" + new, value
        )
    return value


def referenced_objects(value, old_buckets: set[str]) -> set[tuple[str, str]]:
    """提取可定位的旧对象键；路径解码只作用于对象引用。"""
    if isinstance(value, (list, dict)):
        items = value if isinstance(value, list) else [*value.keys(), *value.values()]
        return set().union(*(referenced_objects(item, old_buckets) for item in items)) if items else set()
    if not isinstance(value, str):
        return set()
    names = "|".join(re.escape(bucket) for bucket in sorted(old_buckets))
    pattern = r"(?:minio://|/minio/|:9000/|boyun/)(" + names + r')/([^\s<>"\'()?#]+)'
    result = set()
    for candidate in _reference_texts(value):
        result.update((m[1], unquote(m[2])) for m in re.finditer(pattern, candidate))
        for token in re.findall(r"[^\s<>\"']*\?[^\s<>\"']+", candidate):
            query = parse_qs(urlsplit(token).query)
            bucket = query.get("bucket", [None])[0]
            key = next((query[name][0] for name in ("object_name", "object", "key", "path") if query.get(name)), None)
            if bucket in old_buckets and key:
                result.add((bucket, key))
    return result


def _reference_texts(value):
    """仅额外解码整段 URL 编码的引用，普通对象键只解码一次。"""
    encoded = r"(?:minio%3a%2f%2f|%2fminio%2f|%3a9000%2f|boyun%2f)[^\s<>\"\']+"
    return [value, *(unquote(m[0]) for m in re.finditer(encoded, value, flags=re.IGNORECASE))]


def unresolved_bucket_queries(value, buckets):
    """没有对象键的旧 bucket 查询参数必须由运维明确处理。"""
    if isinstance(value, (dict, list)):
        items = [*value.keys(), *value.values()] if isinstance(value, dict) else value
        return any(unresolved_bucket_queries(item, buckets) for item in items)
    if not isinstance(value, str):
        return False
    for candidate in _reference_texts(value):
        for token in re.findall(r"[^\s<>\"']*\?[^\s<>\"']+", candidate):
            query = parse_qs(urlsplit(token).query)
            if query.get("bucket", [None])[0] in buckets and not any(
                query.get(k) for k in ("object_name", "object", "key", "path")
            ):
                return True
    return False


class BucketMigration:
    """复制不删源桶，PG 改写使用比较后更新并记录独立回滚值。"""

    def __init__(self, state, engine, client: MinIOClient, knowledge_ids: list[str]):
        self.state, self.engine, self.client, self.ids = state, engine, client, knowledge_ids
        self.mapping = {
            "knowledgebases": client.get_kb_bucket("documents"),
            "kb-images": client.get_image_bucket(),
            "knowledge": client.get_image_bucket(),
            "public": client.get_public_bucket(),
        }

    def scan(self):
        """动态扫描 PostgreSQL，并只枚举归属明确的旧对象。"""
        rows = self._reference_rows()
        wanted = set()
        for row in rows:
            wanted.update(referenced_objects(row["before"], set(self.mapping)))
        objects = {}
        for old in self.mapping:
            if not self.client.client.bucket_exists(old):
                continue
            if old != "public":
                for kb_id in self.ids:
                    for obj in self.client.client.list_objects(old, prefix=kb_id + "/", recursive=True):
                        wanted.add((old, obj.object_name))
        missing = []
        for old, key in sorted(wanted):
            try:
                stat = self.client.client.stat_object(old, key)
            except S3Error as error:
                if error.code not in ("NoSuchKey", "NoSuchBucket", "NoSuchObject"):
                    raise
                missing.append({"bucket": old, "object": key})
                continue
            objects[old + "/" + key] = {
                "old": old,
                "new": self.mapping[old],
                "object": key,
                "bytes": stat.size,
                "etag": stat.etag,
            }
        columns = {}
        for row in rows:
            column = row["column"]
            name = ".".join(column[k] for k in ("schema", "table", "column"))
            columns[name] = columns.get(name, 0) + 1
        return self.state.scan(
            {
                "scope": fingerprint(self.ids),
                "objects": list(objects.values()),
                "referenceCounts": columns,
                "missingObjects": missing,
                "unrewritableColumns": [
                    r["column"] for r in rows if not r["column"]["pk"] or r["column"]["column"] in r["column"]["pk"]
                ],
                "unresolvedBucketQueries": [
                    r["column"] for r in rows if unresolved_bucket_queries(r["before"], self.mapping)
                ],
            }
        )

    def copy(self):
        """复制前校验扫描基线，已有目标必须逐字节摘要一致。"""
        plan = self.state.plan()
        if plan["scope"] != fingerprint(self.ids) or plan["missingObjects"] or plan["unresolvedBucketQueries"]:
            raise RuntimeError("知识库范围变化或旧对象缺失，请核对 scan 报告")
        self.state.applied["copyCompleted"] = False
        self.state.applied["completed"] = False
        self.state.save()
        for item in plan["objects"]:
            self._validate_copy(item)
        for item in plan["objects"]:
            key = item["old"] + "/" + item["object"]
            stat = self.client.client.stat_object(item["old"], item["object"])
            if stat.size != item["bytes"] or stat.etag != item["etag"]:
                raise RuntimeError(f"旧对象已变化: {key}")
            operation = self.state.begin({"key": key, "kind": "copy", **item})
            digest = self._digest(item["old"], item["object"])
            self.client.ensure_bucket_exists(item["new"])
            if self.client.file_exists(item["new"], item["object"]):
                if self._digest(item["new"], item["object"]) != digest:
                    raise RuntimeError(f"目标对象冲突: {item['new']}/{item['object']}")
            else:
                self.client.client.copy_object(item["new"], item["object"], CopySource(item["old"], item["object"]))
            if self._digest(item["new"], item["object"]) != digest:
                raise RuntimeError(f"复制对象摘要不一致: {key}")
            operation["sha256"] = digest
            self.state.complete(operation)
        self.state.applied["copyCompleted"] = True
        self.state.save()

    def rewrite(self):
        """确认对象复制后逐行事务改写，未知当前值不覆盖。"""
        if not self.state.applied.get("copyCompleted"):
            raise RuntimeError("必须先完成 copy")
        self._verify_objects()
        for existing in self.state.applied["operations"]:
            if existing.get("kind") == "rewrite" and existing["status"] == "pending":
                self._write_reference(existing, rollback=False)
                self.state.complete(existing)
        copied = {(o["old"], o["object"]) for o in self.state.applied["operations"] if o.get("kind") == "copy"}
        for row in self._reference_rows():
            if unresolved_bucket_queries(row["before"], self.mapping) or not referenced_objects(
                row["before"], set(self.mapping)
            ).issubset(copied):
                raise RuntimeError("出现未复制的新旧桶引用，请停写并重新 scan/copy")
            if not row["column"]["pk"] or row["column"]["column"] in row["column"]["pk"]:
                raise RuntimeError("包含旧引用的表缺少可回滚主键或需修改主键，请人工处理 scan 报告")
            key = "pg:" + fingerprint([row["column"], row["pk"]])
            operation = self.state.begin({"key": key, "kind": "rewrite", **row})
            if operation["status"] == "applied":
                raise RuntimeError("已改写行重新出现旧引用，请停止写入后核对")
            self._write_reference(operation, rollback=False)
            self.state.complete(operation)
        self.state.finish()

    def verify(self):
        """全量校验目标摘要，动态扫描确认 PostgreSQL 旧引用清零。"""
        self.state.require_completed()
        if not self.state.applied.get("copyCompleted"):
            raise RuntimeError("对象复制尚未完成")
        self._verify_objects()
        if self._reference_rows():
            raise RuntimeError("PostgreSQL 仍有旧桶引用")

    def rollback(self):
        """仅恢复本工具改写的 PG 值；源桶和复制目标均保留。"""
        for operation in list(reversed(self.state.applied["operations"])):
            if operation.get("kind") != "rewrite":
                continue
            self._write_reference(operation, rollback=True)
            self.state.applied["operations"].remove(operation)
            self.state.applied["completed"] = False
            self.state.save()
        self.state.applied["completed"] = False
        self.state.save()

    def close(self):
        """关闭一次性 PostgreSQL engine。"""
        self.engine.dispose()

    def _reference_rows(self):
        """数据只以受保护执行记录保存，扫描报告不输出正文与凭据。"""
        rows = []
        with readonly(self.engine) as connection:
            for column in reference_columns(connection):
                table, name = quoted_column(self.engine, column)
                quote_name = self.engine.dialect.identifier_preparer.quote
                keys = ",".join(f'{quote_name(k)} AS "_migration_key_{i}"' for i, k in enumerate(column["pk"]))
                select_keys = keys + "," if keys else ""
                filters = " OR ".join(f"CAST({name} AS TEXT) LIKE :p{i}" for i in range(len(self.mapping)))
                query = f"SELECT {select_keys}{name} AS value FROM {table} WHERE {name} IS NOT NULL AND ({filters})"
                params = {f"p{i}": "%" + old + "%" for i, old in enumerate(self.mapping)}
                for record in connection.execute(text(query), params).mappings():
                    before = record["value"]
                    after = rewrite_references(before, self.mapping)
                    if before != after:
                        rows.append(
                            {
                                "column": column,
                                "pk": {k: record[f"_migration_key_{i}"] for i, k in enumerate(column["pk"])},
                                "before": before,
                                "after": after,
                            }
                        )
        return rows

    def _write_reference(self, operation, *, rollback):
        """加锁重读并比较当前值，在单行事务中保存完整字段。"""
        column = operation["column"]
        with readonly(self.engine) as connection:
            columns = reference_columns(connection)
        if (
            column not in columns
            or not column["pk"]
            or column["column"] in column["pk"]
            or set(operation["pk"]) != set(column["pk"])
            or operation["key"] != "pg:" + fingerprint([column, operation["pk"]])
            or operation["after"] != rewrite_references(operation["before"], self.mapping)
            or operation["after"] == operation["before"]
        ):
            raise RuntimeError("引用执行记录与当前数据库列或桶映射不符")
        table, name = quoted_column(self.engine, column)
        quote_name = self.engine.dialect.identifier_preparer.quote
        expected = operation["after"] if rollback else operation["before"]
        desired = operation["before"] if rollback else operation["after"]
        where = " AND ".join(f"{quote_name(k)} = :k{i}" for i, k in enumerate(column["pk"]))
        if not where:
            raise RuntimeError("迁移引用缺少主键")
        params = {f"k{i}": operation["pk"][k] for i, k in enumerate(column["pk"])}
        with self.engine.begin() as connection:
            record = connection.execute(text(f"SELECT {name} FROM {table} WHERE {where} FOR UPDATE"), params).first()
            if record is None:
                raise RuntimeError("待迁移行已删除")
            if record[0] == desired:
                return
            if record[0] != expected:
                raise RuntimeError("引用在迁移后被修改，拒绝覆盖当前数据")
            value = desired
            cast = ":new"
            if column["type"] in ("json", "jsonb"):
                value = json.dumps(desired, ensure_ascii=False)
                cast = f"CAST(:new AS {column['type']})"
            connection.execute(text(f"UPDATE {table} SET {name} = {cast} WHERE {where}"), {**params, "new": value})

    def _verify_objects(self):
        """只对本次执行记录内的对象对账，不以共享桶总数判断归属。"""
        for operation in self.state.applied["operations"]:
            if operation.get("kind") == "copy":
                self._validate_copy(operation)
        recorded = {(o["old"], o["object"]) for o in self.state.applied["operations"] if o.get("kind") == "copy"}
        for old in self.mapping:
            if old == "public" or not self.client.client.bucket_exists(old):
                continue
            for kb_id in self.ids:
                for obj in self.client.client.list_objects(old, prefix=kb_id + "/", recursive=True):
                    if (old, obj.object_name) not in recorded:
                        raise RuntimeError("旧桶出现未复制的新对象，请停写并重新 scan/copy")
        for operation in self.state.applied["operations"]:
            if operation.get("kind") != "copy":
                continue
            source = self.client.client.stat_object(operation["old"], operation["object"])
            if source.etag != operation["etag"] or source.size != operation["bytes"]:
                raise RuntimeError("源对象在复制后发生变化")
            if operation["status"] != "applied" or self._digest(operation["new"], operation["object"]) != operation.get(
                "sha256"
            ):
                raise RuntimeError("存在未完成复制或目标摘要不一致")

    def _validate_copy(self, item):
        """文件中的复制对象仍须遵循本次迁移的源桶和目标桶映射。"""
        if (
            item["old"] not in self.mapping
            or item["new"] != self.mapping[item["old"]]
            or not item["object"]
            or ("key" in item and item["key"] != item["old"] + "/" + item["object"])
        ):
            raise RuntimeError("复制记录包含当前迁移映射以外的对象")

    def _digest(self, bucket, key):
        """流式计算对象摘要并释放 HTTP 连接。"""
        response = self.client.client.get_object(bucket, key)
        digest = hashlib.sha256()
        try:
            while chunk := response.read(1024 * 1024):
                digest.update(chunk)
        finally:
            response.close()
            response.release_conn()
        return digest.hexdigest()
