---
kind: upgrade-guide
description: "桌面版在省略更新渠道时默认选择正式版，而非安装包渠道。"
---

# 桌面版默认接收正式版更新

[English](guide.md) | 中文

## 变更

当 `settings.json` 中没有 `updates.channel` 时，桌面版选择正式版（`stable`），文件不存在时也一样。此前使用安装包渠道。未保存渠道的开发版安装包用户现在会接收正式版更新。已明确保存的渠道保持不变。

## 迁移

1. 如需继续接收开发版更新，在**设置 → 通用设置 → 更新渠道**中选择**开发版**。使用正式版无需操作。
2. 重启桌面版，确认设置显示预期渠道。文件位置见[本地桌面设置](../../../../apps/desktop/README.zh.md#local-desktop-settings)。
