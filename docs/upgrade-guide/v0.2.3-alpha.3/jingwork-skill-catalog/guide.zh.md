---
kind: upgrade-guide
description: "JingWork 要求 API 与 worker 启动前完成业务 Schema 17 和技能目录发布投影。"
---

# JingWork 要求技能目录发布投影

[English](guide.md) | 中文

## 变更

JingWork 管理员必须先将业务 Schema 16 迁移至 17，再启动更新后的 API 与 worker。企业技能目录读取 PostgreSQL 中的已发布元数据；投影不完整时返回 HTTP 503。目录请求此前逐项解析共享技能文件。通过管理 API 保存会发布元数据，直接编辑文件系统不会更新目录字段。

## 迁移

1. 备份 PostgreSQL 与技能来源，停止业务写入，使用部署现有配置运行目标版本的 `storage-migrator`。步骤见 [JingWork 部署指南](../../../../admin/jingwork/docs/advanced/deployment.md#技能目录投影升级)。
2. 迁移退出码为 0 后，用同版本启动 API 与 worker。确认就绪，再以普通用户读取 `/api/enterprise/skills` 核对分类和权限。迁移失败时修复所报原因后重新执行，不要手工降低 Schema 版本。
