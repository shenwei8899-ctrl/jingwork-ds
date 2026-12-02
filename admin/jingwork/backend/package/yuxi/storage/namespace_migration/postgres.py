"""只从当前 PostgreSQL 读取知识库归属和可迁移的文本、JSON 引用。"""

import os
from contextlib import contextmanager

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url


def database_engine():
    """独立进程使用显式 POSTGRES_URL，不启动应用或执行 Schema 迁移。"""
    value = os.environ.get("POSTGRES_URL")
    if not value:
        raise ValueError("POSTGRES_URL 必须显式配置")
    return create_engine(make_url(value).set(drivername="postgresql+psycopg"), pool_pre_ping=True)


def knowledge_ids(engine, *, vectors_only=False) -> list[str]:
    """读取含停用知识库的本系统归属集合。"""
    with engine.connect() as connection:
        query = "SELECT kb_id, kb_type FROM knowledge_bases ORDER BY kb_id"
        return [
            r.kb_id for r in connection.execute(text(query)) if not vectors_only or (r.kb_type or "milvus") == "milvus"
        ]


@contextmanager
def readonly(engine):
    """扫描事务由 PostgreSQL 强制只读。"""
    with engine.connect() as connection, connection.begin():
        connection.execute(text("SET TRANSACTION READ ONLY"))
        yield connection


def reference_columns(connection) -> list[dict]:
    """动态发现业务 schema 的文本、JSON 列与主键，不按表名穷举。"""
    query = """
      SELECT c.table_schema AS "schema", c.table_name AS "table", c.column_name AS "column",
             c.data_type AS "type",
             ARRAY(SELECT k.column_name::text FROM information_schema.table_constraints t
                   JOIN information_schema.key_column_usage k ON t.constraint_name=k.constraint_name
                    AND t.table_schema=k.table_schema AND t.table_name=k.table_name
                   WHERE t.constraint_type='PRIMARY KEY' AND t.table_schema=c.table_schema
                    AND t.table_name=c.table_name ORDER BY k.ordinal_position) AS pk
      FROM information_schema.columns c
      JOIN information_schema.tables t ON t.table_schema=c.table_schema AND t.table_name=c.table_name
      WHERE c.table_schema NOT IN ('pg_catalog','information_schema')
        AND c.table_schema NOT LIKE 'pg_%' AND t.table_type='BASE TABLE'
        AND c.is_generated='NEVER'
        AND c.data_type IN ('text','character varying','character','json','jsonb')
      ORDER BY c.table_schema,c.table_name,c.ordinal_position
    """
    return [dict(row) for row in connection.execute(text(query)).mappings()]


def quoted_column(engine, column: dict) -> tuple[str, str]:
    """SQL 标识符来自数据库目录并由 dialect 引用，值使用参数绑定。"""
    quote = engine.dialect.identifier_preparer.quote
    return f"{quote(column['schema'])}.{quote(column['table'])}", quote(column["column"])
