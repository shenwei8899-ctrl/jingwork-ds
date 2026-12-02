/** Host-side MCP handshake tests with transient keys and deterministic connection cleanup. */
import { Context } from '@deepseek-ai/cordis'
import { Client, StreamableHTTPClientTransport } from '@modelcontextprotocol/client'
import { Remote, TypertRemoteService } from '@deepseek-ai/dsh-typert-protocol'
import { z } from 'zod'
import { credentialRef } from '@deepseek-ai/dsh-credentials'
import { connectorCredentialRef, RETIRED_ENTERPRISE_CONNECTOR } from './connector-catalog.ts'
import { withKnowledgeClient, parseKnowledgeCatalog, discoverKnowledgeTools, resolveKnowledgeTools } from './mcp-knowledge.ts'
import { bearerHeaders, customConnectorHeaders, savedConnectorAuthorization } from './custom-connector.ts'
import { enterpriseRequest, enterpriseMcpCatalog } from './enterprise-resources.ts'

/** Deployment-owned time limit for a connection test. */
export interface ConnectorTestPolicy {
  /** Maximum elapsed request time in milliseconds. */
  timeoutMs: number
  /** Maximum complete enterprise directory response bytes. */
  maxBytes: number
}

/** Tests negotiate MCP and verify Know catalog access without saving settings or credentials. */
export class ConnectorController extends TypertRemoteService {
  static inject = ['typert', 'credentials']
  private readonly lifetime = new AbortController()

  /**
   * @param ctx Host context carrying credentials and Remote registration.
   * @param config Deployment test limits.
   */
  constructor(ctx: Context, private readonly config: ConnectorTestPolicy) {
    super(ctx, 'workbenchConnectors', { namespace: 'workbenchConnectors' })
    ctx.effect(() => () => { this.lifetime.abort() }, 'workbench: connector test lifetime')
  }

  /** Read published MCP metadata without connection settings.
   * @param signal Request cancellation.
   * @returns Current enterprise server directory.
   */
  @Remote
  async enterpriseCatalog(signal?: AbortSignal): Promise<{ slug: string; name: string; description: string }[]> {
    const value = await enterpriseRequest('/mcp', { signal: AbortSignal.any([this.lifetime.signal, ...(signal ? [signal] : [])]) }, this.config.maxBytes)
    return enterpriseMcpCatalog.parse(value).data
  }

  /** Discover enabled tools through the backend without receiving its connection settings.
   * @param slug Published server identifier.
   * @param signal Request cancellation.
   * @returns Current tool names and descriptions.
   */
  @Remote
  async enterpriseTools(slug: string, signal?: AbortSignal): Promise<{ status: 'connected'; tools: { name: string; description: string }[] }> {
    z.string().min(1).max(256).parse(slug)
    const value = await enterpriseRequest(`/mcp/tools?slug=${encodeURIComponent(slug)}`, {
      signal: AbortSignal.any([this.lifetime.signal, ...(signal ? [signal] : [])]),
    }, this.config.maxBytes)
    const result = z.object({ tools: z.array(z.object({ name: z.string(), description: z.string().optional() })) }).parse(value)
    return { status: 'connected', tools: result.tools.map(tool => ({ name: tool.name, description: tool.description ?? '' })) }
  }

  /** Read the authorized knowledge directory from the backend.
   * @param signal Request cancellation.
   * @returns Current account knowledge bases.
   */
  @Remote
  async enterpriseKnowledge(signal?: AbortSignal): Promise<{ status: 'ready'; bases: { id: string; name: string; description: string }[] }> {
    const value = await enterpriseRequest('/knowledge-bases', { signal: AbortSignal.any([this.lifetime.signal, ...(signal ? [signal] : [])]) }, this.config.maxBytes)
    return { status: 'ready', bases: z.array(z.object({ id: z.string(), name: z.string(), description: z.string() })).parse(value) }
  }

  /** Save Authorization without persisting the current user default Key.
   * @param slug Existing or newly allocated connector namespace.
   * @param authorization Draft Authorization value, empty to retain the saved value.
   * @param linkerApiKey Legacy argument; ignored because the current user default Key is resolved at connection time.
   * @returns Whether credentials were stored successfully.
   */
  @Remote
  async saveCredentials(slug: string, authorization: string, linkerApiKey: string): Promise<boolean> {
    if (slug === RETIRED_ENTERPRISE_CONNECTOR) return false
    const request = z.object({
      slug: z.string().regex(/^[a-z0-9][a-z0-9_-]{0,31}$/),
      authorization: z.string().max(65536),
      linkerApiKey: z.string().max(65536),
    }).safeParse({ slug, authorization, linkerApiKey })
    if (!request.success) return false
    try {
      const headers = await savedConnectorAuthorization(this.ctx, slug)
      if (authorization.trim()) Object.assign(headers, bearerHeaders(authorization))
      if (!headers.Authorization?.trim()) return false
      await this.ctx.credentials.set(credentialRef(connectorCredentialRef(slug)), JSON.stringify({
        authorization: headers.Authorization,
      }))
      return true
    } catch (_error: unknown) {
      // Credential failures return a status without including secret values.
      return false
    }
  }

  /** List authorized knowledge bases from a compatible saved MCP connector.
   * @param url HTTP MCP endpoint.
   * @param slug Saved connector namespace.
   * @param signal Request cancellation signal.
   * @returns Validated bases, unsupported service status, or a safe failure status.
   */
  @Remote
  async listKnowledge(url: string, slug: string, signal?: AbortSignal): Promise<{
    status: 'ready' | 'unsupported' | 'upstream-error' | 'failed'
    bases: { id: string; name: string; description: string }[]
  }> {
    const input = { url, slug }
    const valid = z.object({
      url: z.url(), slug: z.string().regex(/^[a-z0-9][a-z0-9_-]{0,31}$/),
    }).safeParse(input).success
    if (!valid) return { status: 'failed', bases: [] }
    try {
      const combined = AbortSignal.any([this.lifetime.signal, ...(signal ? [signal] : [])])
      return await withKnowledgeClient(this.ctx, url, slug, this.config.timeoutMs, combined, async (client, abort) => {
        const tools = await discoverKnowledgeTools(client, this.config.timeoutMs, abort)
        if (tools.catalog === undefined || tools.query === undefined) return { status: 'unsupported', bases: [] }
        const result = await client.callTool(tools.catalog, { signal: abort, timeout: this.config.timeoutMs })
        if (result.isError) return { status: 'upstream-error', bases: [] }
        return { status: 'ready', bases: parseKnowledgeCatalog(result) }
      })
    } catch (_error: unknown) {
      // Server bodies may contain credentials and are excluded from Client error reports.
      return { status: 'failed', bases: [] }
    }
  }

  /** Read names and descriptions from the saved connector's current MCP tool catalog.
   * @param url HTTP MCP service address.
   * @param slug Saved credential namespace.
   * @param signal Request cancellation signal.
   * @returns Connection status and the complete tool catalog.
   */
  @Remote
  async listTools(url: string, slug: string, signal?: AbortSignal): Promise<{ status: 'connected' | 'invalid' | 'failed'; tools: { name: string; description: string }[] }> {
    return this.inspect(url, '', slug, undefined, signal)
  }

  /** Verify MCP discovery and, for Know servers, authorized catalog access.
   * @param url HTTP MCP service address.
   * @param key Draft Authorization value, empty to retain the saved value.
   * @param slug Existing connector namespace, empty for an unsaved connector.
   * @param linkerApiKey Legacy argument; ignored in favor of the current user default Key.
   * @param signal Request cancellation signal.
   * @returns A safe status without server response bodies or credential values.
   */
  @Remote
  async test(url: string, key: string, slug: string, linkerApiKey?: string, signal?: AbortSignal): Promise<'connected' | 'invalid' | 'failed'> {
    return (await this.inspect(url, key, slug, linkerApiKey, signal, true)).status
  }

  private async inspect(url: string, key: string, slug: string, linkerApiKey?: string, signal?: AbortSignal, verifyKnowledge = false): Promise<{ status: 'connected' | 'invalid' | 'failed'; tools: { name: string; description: string }[] }> {
    const request = z.object({
      url: z.url().refine(value => ['http:', 'https:'].includes(new URL(value).protocol)),
      key: z.string().max(65536),
      linkerApiKey: z.string().max(65536).optional(),
      slug: z.union([z.literal(''), z.string().regex(/^[a-z0-9][a-z0-9_-]{0,31}$/)]),
    }).safeParse({ url, key, slug, linkerApiKey })
    if (!request.success) return { status: 'invalid', tools: [] }
    const client = new Client({ name: 'jingwork-connector-test', version: '1.0.0' })
    const timeout = AbortSignal.timeout(this.config.timeoutMs)
    const combined = AbortSignal.any([this.lifetime.signal, timeout, ...(signal ? [signal] : [])])
    let connected = false
    const tools: { name: string; description: string }[] = []
    try {
      const headers = await customConnectorHeaders(this.ctx, slug, url, combined)
      if (key.trim()) Object.assign(headers, bearerHeaders(key))
      const transport = new StreamableHTTPClientTransport(new URL(url), {
        requestInit: { headers },
        fetch: (input, init) => fetch(input, { ...init, signal: init?.signal ? AbortSignal.any([init.signal, combined]) : combined }),
      })
      try {
        await client.connect(transport)
        let cursor: string | undefined
        do {
          const page = await client.listTools({ cursor }, { signal: combined, timeout: this.config.timeoutMs })
          tools.push(...page.tools.map(tool => ({ name: tool.name, description: tool.description ?? '' })))
          cursor = page.nextCursor
        } while (cursor)
        const knowledge = resolveKnowledgeTools(new Set(tools.map(tool => tool.name)))
        if (verifyKnowledge && knowledge.catalog !== undefined) {
          const result = await client.callTool(knowledge.catalog, {
            signal: combined, timeout: this.config.timeoutMs,
          })
          parseKnowledgeCatalog(result)
        }
        connected = true
      } finally {
        await transport.close()
      }
    } catch (_error: unknown) {
      // Remote failures expose only a localized status, never server text containing secrets.
      connected = false
    } finally {
      await client.close()
    }
    return { status: connected ? 'connected' : 'failed', tools: connected ? tools : [] }
  }
}
