---
kind: upgrade-guide
description: "Desktop defaults an omitted update channel to Stable instead of the installed package channel."
---

# Desktop defaults to Stable updates

English | [中文](guide.zh.md)

## Change

Desktop selects Stable (`stable`) when `updates.channel` is absent from `settings.json`, including when the file is missing. Previously it used the installed package channel. Users of development packages without a saved channel now receive Stable updates. An explicitly saved channel remains unchanged.

## Migration

1. To keep Development updates, select **Development** in **Settings → General → Update channel**. To use Stable, no action is required.
2. Confirm that the setting displays the intended channel after restarting Desktop. See [local desktop settings](../../../../apps/desktop/README.md#local-desktop-settings) for the file location.
