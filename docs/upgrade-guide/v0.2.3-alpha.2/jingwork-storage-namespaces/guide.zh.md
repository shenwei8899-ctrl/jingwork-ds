---
kind: upgrade-guide
description: JingWork 部署需要显式存储命名空间，并手动迁移已有对象和引用。
---
# JingWork 存储命名空间

[English](guide.md) | 中文

## 变更

JingWork API 和 Worker 启动需要 `MINIO_BUCKET_PREFIX`、`MILVUS_DB`、`MILVUS_COLLECTION_PREFIX`、`NEO4J_LABEL_PREFIX`。缺失或非法配置阻止启动。Milvus 连接通过自己的别名选择配置的专属库，切库失败向上传播。

MinIO 桶、Milvus 集合和 Neo4j 知识库标签使用配置的命名空间。知识库图片保持私有。已有部署需要先执行显式数据迁移，再让新代码接收写入。

## 迁移

1. 在部署环境中显式设置四个键；`admin/jingwork/` 下的 `.env.template` 使用 `jingwork` 作为示例。与共享实例的其他系统、环境使用不同名称。
2. 备份 PostgreSQL 和外部存储，准备新镜像并停止写入。移动集合或标签前，与其他维护人员核对 PG 归属范围和重叠知识库 ID。
3. 在新后端镜像中运行 `python -m yuxi.storage.namespace_migration`，通过 `--state-dir` 挂载私有持久目录。Milvus、Neo4j 使用 `scan/apply/verify`，MinIO 使用 `scan/copy/rewrite/verify`。命令、复制模式、冲突与回滚见 `admin/jingwork/docs/advanced/storage-namespaces.md`。保留扫描和执行记录；启动不执行这些迁移。
4. 使用配置好的环境重建 API、Worker、Web 容器。自定义公开对象代理须放行选定的公开桶并拒绝私有桶。恢复写入前确认存量预览与图片、新入库和检索、立即删除文件，以及知识库完整删除。
