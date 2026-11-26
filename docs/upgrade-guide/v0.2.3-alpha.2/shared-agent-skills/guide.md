---
kind: upgrade-guide
description: "Jingwork Skills become available across Agents independently of managed knowledge connectors."
---

# Shared Agent Skills

English | [中文](guide.zh.md)

## Change

The workbench registers bundled Jingwork Skills and the signed-in account’s approved shared Skills for every Agent. The custom connector option `enterpriseSkills` is removed. Skill availability no longer depends on the managed general agent or its knowledge connector. Workbench agents retain Skill discovery and invocation when their file tool group is disabled. Skill metadata still controls manual and model invocation; account publication and authorization checks still apply.

## Migration

1. Remove `enterpriseSkills` from custom connector plugin configuration in `cordis.yml` or overlays. No assistant skill assignments need to be changed.
2. Restart the application. In any Agent chat, open **+ → Skills** or type `/skills` and search for a bundled Skill.
3. Sign in to Jingwork to include the account’s published shared Skills. Knowledge connector assignments remain independent.
