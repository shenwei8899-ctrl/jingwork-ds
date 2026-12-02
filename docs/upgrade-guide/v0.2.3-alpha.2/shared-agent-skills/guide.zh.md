---
kind: upgrade-guide
description: "企业 MCP 连接和技能改为依赖管理后台，不再使用固定桌面目录。"
---

# 后台统一管理企业资源

[English](guide.md) | 中文

## 变更

企业 MCP 连接和技能在竞网后台维护。桌面端登录时移除保留的 `jingwork-knowledge` 连接器及绑定，并停止注册随包内置的企业技能目录。每个 Agent 都能通过 `enterprise_mcp` 发现和调用已启用的企业 MCP 工具，通过 `skill` 加载当前账号有权使用的已发布技能。自定义连接器选项 `enterpriseSkills` 已移除。个人 HTTP 连接器使用桌面当前登录账号的默认 Key 作为 `X-Linker-Api-Key`，不再使用手动保存的值；Authorization 仍可编辑。本地技能继续可用；已有的个人副本独立于后续企业发布变更。

## 迁移

1. 同步升级后台和桌面端。在企业 MCP 管理中配置并启用服务，包括传输类型和地址。在 Authorization 中填写管理员的 Bearer Token。后台自动将当前用户的 IAM 默认 Key 注入 `X-Linker-Api-Key`，请移除该请求头的静态值。这些配置保留在后台。
2. 在后台共享技能管理中发布企业技能并设置访问权限，或审核批准桌面投稿。将企业需要继续维护的原内置技能上传到后台；客户端不会自动发布旧的随包目录。
3. 从 `cordis.yml` 或 overlay 中的自定义连接器插件配置删除 `enterpriseSkills`。重新登录以移除设置中的旧固定连接器；其他连接器绑定保留。
4. 测试个人 HTTP 连接器前先登录桌面账号，保留服务的 Authorization 配置；缺少用户默认 Key 时连接停止。手动保存的 Linker Key 不再使用。
5. 刷新企业资源页面，确认后台启用的 MCP 和已发布技能出现。在任意 Agent 会话打开 **＋ → 技能** 或输入 `/skills`；通过 `enterprise_mcp` 读取当前工具列表后再调用。停用服务或工具会拒绝后续调用，撤回技能会拒绝后续加载。已经加载的指令保留在会话历史中。
