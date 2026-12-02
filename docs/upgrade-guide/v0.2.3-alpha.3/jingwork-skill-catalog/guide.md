---
kind: upgrade-guide
description: "JingWork requires business schema 17 and published skill catalog metadata before API and worker startup."
---

# JingWork requires skill catalog metadata

English | [中文](guide.zh.md)

## Change

JingWork administrators must migrate business schema 16 to 17 before starting the updated API and worker. Enterprise skill catalogs read published metadata from PostgreSQL; an incomplete projection returns HTTP 503. Catalog requests previously parsed shared skill files. Saving through the management APIs publishes metadata; direct filesystem edits do not update catalog fields.

## Migration

1. Back up PostgreSQL and skill sources, stop business writers, and run the target version's `storage-migrator` using the deployment's existing configuration. Follow [the JingWork deployment guide](../../../../admin/jingwork/docs/advanced/deployment.md#技能目录投影升级).
2. After migration exits with code 0, start the API and worker from the same version. Confirm readiness and read `/api/enterprise/skills` as an ordinary user to verify categories and access. Retry a failed migration after correcting its reported cause; do not lower the schema version manually.
