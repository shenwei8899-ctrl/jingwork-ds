---
kind: upgrade-guide
description: JingWork deployments require explicit storage namespaces and manual migration of existing objects and references.
---
# JingWork storage namespaces

English | [中文](guide.zh.md)

## Change

JingWork API and Worker startup requires `MINIO_BUCKET_PREFIX`, `MILVUS_DB`, `MILVUS_COLLECTION_PREFIX` and `NEO4J_LABEL_PREFIX`. Missing or invalid values stop startup. Milvus connections select the configured dedicated database through their own aliases; database selection failures propagate.

MinIO buckets, Milvus collections and Neo4j knowledge labels use configured namespaces. Knowledge images remain private. Existing deployments need an explicit data migration before serving writes with the new code.

## Migration

1. Set the four keys explicitly in the deployment environment; `.env.template` under `admin/jingwork/` uses `jingwork` as the example. Use names distinct from other systems and environments sharing the same instances.
2. Back up PostgreSQL and external stores, prepare the new images, and stop writers. Review the PG-owned migration scope and shared knowledge IDs with other operators before moving collections or labels.
3. Run `python -m yuxi.storage.namespace_migration` from the new backend image with a private, persistently mounted `--state-dir`. Use `scan/apply/verify` for Milvus and Neo4j, and `scan/copy/rewrite/verify` for MinIO. Follow `admin/jingwork/docs/advanced/storage-namespaces.md` for commands, copy mode, conflicts and rollback. Keep both scan and applied records; startup does not execute these migrations.
4. Recreate API, Worker and Web with the configured environment. Update custom public-object proxy rules to allow the selected public bucket while denying private buckets. Confirm existing previews and images, new ingestion and retrieval, immediate file deletion, and complete knowledge-base deletion before reopening writes.
