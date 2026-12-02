---
kind: upgrade-guide
description: "JingWork account data isolation requires assigning legacy shared automations and history to one account."
---

# JingWork account automations

English | [中文](guide.zh.md)

## Change

JingWork stores signed-in account data under `userData/accounts/<account-hash>/harness`, independently of the legacy shared `~/.jingwork` directory. On macOS, startup offers to recover legacy tasks together with conversation history into the signed-in account. Imported tasks are paused; completed tasks remain ended. Recovery retains originals and existing account data and runs once for one confirmed account.

## Migration

1. Quit other JingWork instances and sign in to the account that owns the legacy data.
2. Confirm the account and deployment in the recovery dialog. Cancel if the data belongs elsewhere; startup will ask again later.
3. Open automations and check the restored tasks and conversations. Resume only the tasks you want to run.
4. If recovery stops, keep `~/.jingwork` and `userData/legacy-automation-recovery` intact. Close other instances and retry; contact support if a file conflict or invalid data remains. A pending recovery resumes only for its confirmed account.
