/** Enterprise tools follow live backend publication and own their request lifetime. */
import { createServer } from 'node:http'
import { once } from 'node:events'
import { boot } from '@deepseek-ai/dsh-app-boot'
import { mkdtemp, writeFile, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { z } from 'zod'
import { ToolCallId } from '@deepseek-ai/dsh-llm'
import { expect, it, onTestFinished, vi } from 'vitest'
import { ConnectorController } from '../src/connector-controller.ts'
import { enterpriseRequest } from '../src/enterprise-resources.ts'

it('discovers changed tools, calls their current schema and refuses withdrawn resources', async () => {
  let enabled = true
  let toolName = 'search'
  const calls: unknown[] = []
  const server = createServer((request, response) => {
    void respond(request, response).catch(() => { response.writeHead(500).end() })
  })
  async function respond(request: import('node:http').IncomingMessage, response: import('node:http').ServerResponse): Promise<void> {
    if (request.headers.authorization !== 'Bearer fixture') { response.writeHead(401).end(); return }
    response.setHeader('Content-Type', 'application/json')
    if (request.url === '/mcp') {
      response.end(JSON.stringify({ data: enabled ? [{ slug: 'knowledge', name: 'Knowledge', description: 'Account knowledge' }] : [] }))
    } else if (!enabled) {
      response.writeHead(404).end()
    } else if (request.url === '/mcp/tools?slug=knowledge') {
      response.end(JSON.stringify({ tools: [{ name: toolName, inputSchema: { type: 'object', properties: { query: { type: 'string' } }, required: ['query'] } }] }))
    } else {
      const chunks: Buffer[] = []
      for await (const chunk of request as AsyncIterable<Uint8Array>) chunks.push(Buffer.from(chunk))
      const call = z.object({ name: z.string(), arguments: z.object({ query: z.string() }) }).parse(JSON.parse(Buffer.concat(chunks).toString('utf8')))
      calls.push(call)
      response.end(JSON.stringify({ content: [{ type: 'text', text: `Result for ${call.arguments.query}` }] }))
    }
  }
  onTestFinished(async () => { server.closeAllConnections(); await new Promise<void>((resolve) => { server.close(() => { resolve() }) }) })
  server.listen(0, '127.0.0.1')
  await once(server, 'listening')
  const address = server.address()
  if (address === null || typeof address === 'string') throw new Error('Missing fixture address')
  onTestFinished(() => { vi.unstubAllEnvs() })
  vi.stubEnv('DSH_KNOWLEDGE_URL', `http://127.0.0.1:${address.port}`)
  vi.stubEnv('DSH_KNOWLEDGE_TOKEN', 'fixture')
  vi.stubEnv('DSH_KNOWLEDGE_TIMEOUT_MS', '5000')
  const root = await mkdtemp(join(tmpdir(), 'dsh-enterprise-resources-'))
  onTestFinished(() => rm(root, { recursive: true, force: true }))
  const artifact = (path: string) => fileURLToPath(new URL(path, import.meta.url))
  await writeFile(join(root, 'cordis.yml'), JSON.stringify([
    { id: 'projections', name: artifact('../../../session/session-projection/lib/index.js') },
    { id: 'prompt', name: artifact('../../../core/system-prompt/lib/index.js') },
    { id: 'tools', name: artifact('../../../core/tools/lib/index.js') },
    { id: 'executor', name: artifact('../../../core/tool-executor-native/lib/index.js') },
    { id: 'resources', name: artifact('./fixtures/enterprise-resources.host.ts') },
  ]))
  const ctx = await boot('enterprise-resource-test', join(root, 'cordis.yml'))
  onTestFinished(() => ctx.fiber.dispose())
  const execute = (args: object) => ctx.tools.execute({ calls: [{ type: 'tool-call', id: ToolCallId('enterprise-fixture'), name: 'enterprise_mcp', arguments: JSON.stringify(args) }], signal: new AbortController().signal })
  const controller = new ConnectorController(ctx, { timeoutMs: 5000, maxBytes: 4096 })
  expect(await controller.enterpriseCatalog()).toEqual([{ slug: 'knowledge', name: 'Knowledge', description: 'Account knowledge' }])
  expect(await controller.enterpriseTools('knowledge')).toEqual({ status: 'connected', tools: [{ name: 'search', description: '' }] })
  expect(JSON.stringify(await execute({ action: 'servers' }))).toContain('Account knowledge')
  expect(JSON.stringify(await execute({ action: 'tools', server: 'knowledge' }))).toContain('search')
  toolName = 'updated_search'
  expect(JSON.stringify(await execute({ action: 'tools', server: 'knowledge' }))).toContain('updated_search')
  expect(JSON.stringify(await execute({ action: 'call', server: 'knowledge', tool: toolName, arguments: { query: 'fixture' } }))).toContain('Result for fixture')
  expect(calls).toEqual([{ name: 'updated_search', arguments: { query: 'fixture' } }])
  enabled = false
  const rejected = JSON.stringify(await execute({ action: 'call', server: 'knowledge', tool: toolName, arguments: { query: 'fixture' } }))
  expect(rejected).toContain('ENTERPRISE_RESOURCE_UNAVAILABLE')
  expect(calls).toHaveLength(1)
  await expect(enterpriseRequest('/mcp', {}, 1)).rejects.toMatchObject({ code: 'ENTERPRISE_RESOURCE_TOO_LARGE' })
  const cancel = new AbortController(); cancel.abort(new Error('fixture cancelled'))
  await expect(enterpriseRequest('/mcp', { signal: cancel.signal }, 4096)).rejects.toThrow('fixture cancelled')
  const entry = [...ctx.loader.entries()].find(row => row.options.id === 'resources')
  if (!entry?.fiber) throw new Error('Missing resources plugin')
  await entry.fiber.dispose()
  expect(ctx.tools.schemas().map(tool => tool.name)).not.toContain('enterprise_mcp')
})
