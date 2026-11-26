---
kind: upgrade-guide
description: JingWork IAM API processes must be upgraded together to prevent refresh replay after interrupted rotation.
---

# JingWork IAM refresh coordination

English | [中文](guide.zh.md)

## Change

JingWork's enterprise backend records `refresh_pending` in its Redis IAM sessions before submitting a refresh token. A completed rotation must be saved before business requests continue. Unknown outcomes require SSO again. An explicit IAM `503 / server_error / code=50001` or rate limit permits a later retry; an unclassified 503 requires SSO. OAuth client configuration failures return a service error and preserve the session.

Older backend processes ignore the submission marker and can replay a consumed refresh token when sharing Redis with upgraded processes. Existing sessions without the field remain readable.

## Migration

1. Stop traffic to every JingWork API process that uses the shared IAM Redis sessions, replace them with the upgraded backend, and restart them together. Keep the existing IAM configuration and callback registration.
2. If Redis session data has been rolled back or restored from an older backup, invalidate the affected IAM sessions and sign in again. Keep submission markers intact while using current data.
3. Confirm concurrent requests rotate once and business requests continue, then inspect IAM `oauth2.refresh_reuse_detected` audit records by `detail.submitter` and `detail.token_client_id`. See the [enterprise IAM reference](../../../../admin/jingwork/docs/advanced/iam-integration.md#验证) for the verification owners.
