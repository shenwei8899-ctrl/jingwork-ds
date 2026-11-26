---
kind: upgrade-guide
description: JingWork IAM API 进程须统一升级，防止续期中断后重放 refresh。
---

# JingWork IAM 刷新协调

[English](guide.md) | 中文

## 变更

JingWork 企业后端在提交 refresh 前将 `refresh_pending` 写入 Redis IAM 会话。轮换成功须保存后才继续业务请求。结果未知时需要重新 SSO。明确的 IAM `503 / server_error / code=50001` 或限流允许稍后重试；未分类的 503 需要重新 SSO。OAuth 客户端配置错误返回服务错误并保留会话。

旧后端进程忽略提交标记，与新进程共享 Redis 时会重放已消费的 refresh。没有该字段的既有会话仍可读取。

## 迁移

1. 停止向所有共享 IAM Redis 会话的 JingWork API 进程分发流量，统一替换为新后端并重启。保留现有 IAM 配置与回调登记。
2. 若 Redis 会话数据回滚或从旧备份恢复，废弃受影响的 IAM 会话并重新登录。使用当前数据时保留提交标记。
3. 确认并发请求仅轮换一次且业务请求继续，再按 `detail.submitter` 与 `detail.token_client_id` 核对 IAM `oauth2.refresh_reuse_detected` 审计。验证 Owner 见[企业 IAM 参考](../../../../admin/jingwork/docs/advanced/iam-integration.md#验证)。
