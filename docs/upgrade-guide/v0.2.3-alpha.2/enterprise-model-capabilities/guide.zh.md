---
kind: upgrade-guide
description: 企业模型请求校验生成字段，流式用量仅在显式请求时返回。
---
# 企业模型能力

[English](guide.md) | 中文

## 变更

企业 Chat Completions 接口拒绝不支持的请求字段，不再静默丢弃。接口支持 `store: false`，不提供响应存储。流式用量遵循 `stream_options.include_usage`；正文、推理、工具调用和终止原因使用独立字段。

管理员在模型管理页面维护上下文窗口、输出上限、输入类型和推理映射。桌面在登录、刷新模型、应用获得焦点和每 30 秒的账号检查后同步这些字段。已停用的推理等级会从已保存的企业默认模型设置中移除。

## 迁移

1. 调用 `/api/model-credits/v1/chat/completions` 时，将受支持的生成参数放在请求体顶层。供应商扩展在管理后台配置，客户端不发送连接设置或 `extra_body`。
2. 需要流式用量时设置 `stream_options: {"include_usage": true}`。接收 `choices` 为空数组的最终用量事件，以及后续 `[DONE]`。
3. 启用推理映射前，移除模型标准参数和扩展参数中的固定 `reasoning_effort`。在模型编辑器配置能力，刷新桌面，确认模型设置展示相应容量与推理档位。
