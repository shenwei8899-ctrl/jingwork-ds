---
kind: upgrade-guide
description: "Assistant Skill uploads require validated ZIP packages and retain supporting resources."
---

# Skill package uploads

English | [中文](guide.zh.md)

## Change

The assistant editor accepts ZIP packages instead of individual Markdown files. Each archive contains exactly one UTF-8 `SKILL.md`, at the root or in one directory matching its YAML `name`. The required name uses lowercase letters, digits and single hyphens, with a 64-character maximum; `description` contains 1–1024 characters and the instruction body contains 1–65536 characters. ZIP checksums, paths and supported optional metadata are validated before staging. Limits are 5 MiB compressed, 20 MiB expanded and 256 file or directory entries.

Existing saved text skills remain usable. Imported packages retain scripts, references and binary assets in Settings and configuration exports. Resources are published under `skillPackages.cacheRoot`, defaulting to `$DSH_HOME/cache/workbench-skills`. Model invocation controls also apply to selected skills included in assistant instructions. Saving an assistant submits its newly uploaded, selected packages with all supporting files to enterprise review. Failed submission keeps the local package and allows retry from Local skills. Existing local packages are never uploaded automatically at startup.

## Migration

1. Add YAML `name` and `description` fields to `SKILL.md`, followed by nonempty instructions.
2. Place supporting files beside it, using relative paths. Create a ZIP from those files, or from a single directory matching `name`.
3. Upload the ZIP in the assistant editor. Resolve the specific validation message before saving. Save and reopen the assistant to verify selection.
4. Update the enterprise server before using complete-package review. For an existing local package, choose Submit for review in Local skills, then inspect the pending entry in the admin review queue. Existing text-only submissions remain supported.
