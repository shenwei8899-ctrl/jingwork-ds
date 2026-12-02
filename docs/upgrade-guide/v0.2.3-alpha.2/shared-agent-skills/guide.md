---
kind: upgrade-guide
description: "Enterprise MCP connections and Skills require the management backend instead of fixed desktop catalogs."
---

# Backend-managed enterprise resources

English | [中文](guide.zh.md)

## Change

Enterprise MCP connections and Skills are maintained in the Jingwork backend. The desktop removes the reserved `jingwork-knowledge` connector and its assignments at sign-in, and stops registering its bundled enterprise Skill catalog. Every Agent can discover and call enabled enterprise MCP tools through `enterprise_mcp` and load authorized published Skills through `skill`. The custom connector option `enterpriseSkills` is removed. Personal HTTP connectors use the signed-in desktop account’s current default Key for `X-Linker-Api-Key` instead of a manually saved value; Authorization remains editable. Local skills remain available; an existing personal copy is independent of subsequent enterprise publication changes.

## Migration

1. Upgrade the backend and desktop together. Configure and enable MCP servers under enterprise MCP management, including their transport and URL. Enter the administrator’s Bearer token in Authorization. The backend automatically injects the current user’s IAM default Key as `X-Linker-Api-Key`; remove static values of that header. These settings remain on the backend.
2. Publish enterprise Skills through backend shared-skill management with the required access permissions, or approve desktop submissions. Upload any previously bundled Skills that the organization needs to maintain; the client does not publish its old bundle automatically.
3. Remove `enterpriseSkills` from custom connector plugin configuration in `cordis.yml` or overlays. Sign in again to remove the retired fixed connector from Settings. Other connector assignments are preserved.
4. Sign in to the desktop before testing personal HTTP connectors. Keep the service Authorization configured; a missing default user Key stops the connection. Manually saved Linker keys are no longer used.
5. Refresh the enterprise resource page and confirm that backend-enabled MCP tools and published Skills appear. In any Agent chat, open **+ → Skills** or type `/skills`; invoke `enterprise_mcp` to discover a server’s current tools before calling one. Disabling a server or tool rejects subsequent calls; withdrawing a Skill rejects subsequent loads. Previously loaded instructions remain in conversation history.
