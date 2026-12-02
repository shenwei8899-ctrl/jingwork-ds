/** Custom HTTP MCP connections using saved Authorization and the current account’s default Key. */
import type { Context } from '@deepseek-ai/cordis'
import z from '@deepseek-ai/schemastery'
import { credentialRef } from '@deepseek-ai/dsh-credentials'
import { z as json } from 'zod'
import { apply as applyMcp, Config as McpConfig, inject as mcpInject, name as mcpName } from '@deepseek-ai/dsh-mcp-client'
import { enterpriseRequest } from './enterprise-resources.ts'
import { connectorCredentialRef, RETIRED_ENTERPRISE_CONNECTOR } from './connector-catalog.ts'

/** Saved HTTP endpoint and stable credential namespace. */
export interface Config {
  /** Credential and MCP tool namespace. */
  serverName: string
  /** HTTP MCP endpoint. */
  url: string
}
/** Validate endpoint settings before activation. */
export const Config = z.object({
  serverName: z.string().pattern(/^[a-z0-9][a-z0-9_-]{0,31}$/).required(),
  url: z.string().required(),
})
/** Session-owned custom connector plugin. */
export const name = 'workbench-custom-connector'
/** Credentials stay on the Host throughout activation. */
export const inject = ['credentials', 'tools']

/** Read saved Authorization without resolving or persisting a user default Key.
 * @param ctx Host credential context.
 * @param slug Connector namespace.
 * @returns Saved Authorization headers, empty when none are stored.
 * @throws When a stored credential cannot be parsed or the namespace is retired.
 */
export async function savedConnectorAuthorization(ctx: Context, slug: string): Promise<Record<string, string>> {
  if (slug === RETIRED_ENTERPRISE_CONNECTOR) {
    throw new Error('Reconnect the desktop account to use backend-managed enterprise MCP tools')
  }
  const hit = slug ? await ctx.credentials.resolve(credentialRef(connectorCredentialRef(slug))) : undefined
  if (!hit) return {}
  const value = json.object({ api_key: json.string().optional(), authorization: json.string().optional() }).parse(JSON.parse(hit.value))
  return bearerHeaders(value.authorization ?? value.api_key ?? '')
}

/** Resolve authentication on the Host; the current default Key replaces legacy stored Linker keys.
 * @param ctx Host credential context.
 * @param slug Connector namespace, empty for an unsaved connector.
 * @param _url MCP destination retained for existing callers.
 * @param signal Request cancellation; omitted uses the desktop relay timeout.
 * @returns Saved Authorization and transient X-Linker-Api-Key headers.
 * @throws When stored credentials or the current account default Key cannot be read.
 */
export async function customConnectorHeaders(
  ctx: Context, slug: string, _url: string, signal?: AbortSignal,
): Promise<Record<string, string>> {
  const headers = await savedConnectorAuthorization(ctx, slug)
  const value = await enterpriseRequest('/connector-default-key', { method: 'POST', ...(signal ? { signal } : {}) }, 65536)
  const { key } = json.object({ key: json.string().regex(/^aimkey_[0-9a-f]{64}$/) }).parse(value)
  return { ...headers, 'X-Linker-Api-Key': key }
}

/** Convert a user-entered key to the Authorization header.
 * @param key Optional raw key or bearer value.
 * @returns HTTP headers for the MCP service.
 */
export function bearerHeaders(key: string): Record<string, string> {
  const value = key.trim()
  return value ? { Authorization: /^Bearer\s/i.test(value) ? value : `Bearer ${value}` } : {}
}

/** Activate the standard MCP client using Host-resolved credentials.
 * @param ctx Session plugin context.
 * @param config Saved endpoint and namespace.
 * @returns Once initial MCP activation succeeds.
 * @throws When credentials or the server cannot be loaded.
 */
export async function apply(ctx: Context, config: Config): Promise<void> {
  const url = new URL(config.url)
  if (!['http:', 'https:'].includes(url.protocol)) throw new Error('Connector must use HTTP')
  const headers = await customConnectorHeaders(ctx, config.serverName, config.url)
  await ctx.plugin({ apply: applyMcp, Config: McpConfig, inject: mcpInject, name: mcpName }, {
    transport: 'streamable-http', serverName: config.serverName, url: config.url, headers, failOnStartupError: true,
  }).await()
}
