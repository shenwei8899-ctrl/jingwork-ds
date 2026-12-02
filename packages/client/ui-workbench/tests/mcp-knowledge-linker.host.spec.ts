/** Know and Linker MCP catalog and retrieval over authenticated, privately allocated HTTP fixtures. */
import { createServer, type IncomingMessage, type ServerResponse } from 'node:http'
import { once } from 'node:events'
import { Context } from '@deepseek-ai/cordis'
import type {} from '@deepseek-ai/dsh-tools'
import { expect, it, onTestFinished, vi } from 'vitest'
import { z } from 'zod'
import { ConnectorController } from '../src/connector-controller.ts'
import { apply, parseKnowledgeCatalog } from '../src/mcp-knowledge.ts'

vi.mock('../src/enterprise-resources.ts', async importOriginal => ({
  ...await importOriginal<typeof import('../src/enterprise-resources.ts')>(),
  enterpriseRequest: vi.fn(async () => ({ key: `aimkey_${'a'.repeat(64)}` })),
}))

const rpcSchema = z.object({
  id: z.union([z.string(), z.number()]).optional(), method: z.string(),
  params: z.object({
    cursor: z.string().optional(), name: z.string().optional(), arguments: z.record(z.string(), z.unknown()).optional(),
  }).optional(),
})

async function fixture(protocol: 'legacy' | 'linker', denied = false, supportsQuery = true) {
  const catalogName = protocol === 'legacy' ? 'know_list_kb' : 'know_read_list_databases'
  const queryName = protocol === 'legacy' ? 'know_query_kb' : 'know_read_create_databases_query'
  const calls: { name: string | undefined; arguments: Record<string, unknown> | undefined }[] = []
  const failures: unknown[] = []
  const respond = async (request: IncomingMessage, response: ServerResponse): Promise<void> => {
    if (request.method !== 'POST') { response.writeHead(405).end(); return }
    if (request.headers.authorization !== 'Bearer fixture-gateway' || request.headers['x-linker-api-key'] !== `aimkey_${'a'.repeat(64)}`) {
      response.writeHead(401).end()
      return
    }
    let body = ''
    for await (const chunk of request) body += String(chunk)
    const rpc = rpcSchema.parse(JSON.parse(body))
    if (rpc.id === undefined) { response.writeHead(202).end(); return }
    let result: object
    if (rpc.method === 'initialize') {
      result = { protocolVersion: '2025-11-25', capabilities: { tools: {} }, serverInfo: { name: 'Know fixture', version: '1' } }
    } else if (rpc.method === 'tools/list') {
      result = {
        tools: [{ name: rpc.params?.cursor === 'query' ? queryName : catalogName, inputSchema: { type: 'object' } }],
        ...(rpc.params?.cursor === undefined && supportsQuery ? { nextCursor: 'query' } : {}),
      }
    } else {
      calls.push({ name: rpc.params?.name, arguments: rpc.params?.arguments })
      const catalog = JSON.stringify({ databases: [{ kb_id: 'products', name: 'Products', description: null }] })
      result = {
        isError: denied,
        content: [{ type: 'text', text: denied ? 'Denied' : rpc.params?.name === catalogName
          ? `${protocol === 'linker' ? 'Get Databases（原始 JSON）：\n' : ''}${catalog}` : 'Fixture knowledge answer' }],
      }
    }
    response.writeHead(200, { 'Content-Type': 'application/json' })
      .end(JSON.stringify({ jsonrpc: '2.0', id: rpc.id, result }))
  }
  const server = createServer((request, response) => {
    void respond(request, response).catch((error: unknown) => { failures.push(error); response.writeHead(500).end() })
  })
  onTestFinished(async () => {
    server.closeAllConnections()
    await new Promise<void>((resolve, reject) => {
      server.close((error) => { if (error) reject(error); else resolve() })
    })
    expect(failures).toEqual([])
  })
  server.listen(0, '127.0.0.1')
  await once(server, 'listening')
  const address = server.address()
  if (address === null || typeof address === 'string') throw new Error('Missing fixture address')
  const ctx = new Context()
  onTestFinished(() => ctx.fiber.dispose())
  ctx.provide('credentials', { resolve: async () => ({
    value: JSON.stringify({ authorization: 'fixture-gateway', linker_api_key: 'aimkey_fixture' }),
  }) } as never)
  const register = vi.fn<Context['tools']['register']>()
  ctx.provide('tools', { register } as never)
  const url = `http://127.0.0.1:${address.port}/mcp`
  return { ctx, url, calls, register, catalogName, queryName,
    controller: new ConnectorController(ctx, { timeoutMs: 2000, maxBytes: 262144 }),
  }
}

it.each(['legacy', 'linker'] as const)('lists and searches assigned knowledge over the %s protocol', async (protocol) => {
  const f = await fixture(protocol)
  await expect(JSON.stringify(await f.controller.listKnowledge(f.url, 'know'), null, 2) + '\n')
    .toMatchFileSnapshot('expected/mcp-knowledge-catalog.json')
  expect(f.calls[0]).toEqual({ name: f.catalogName, arguments: protocol === 'linker' ? { scope: 'user' } : { include_stats: false } })
  expect(await f.controller.test(f.url, '', 'know')).toBe('connected')
  apply(f.ctx, { serverName: 'know', url: f.url, timeoutMs: 2000, maxBytes: 1024, bases: [{ id: 'products', name: 'Products' }] })
  const tool = f.register.mock.calls[0]?.[0]
  if (tool?.execute === undefined) throw new Error('Knowledge tool was not registered')
  expect(await tool.execute({ kb_id: 'products', query: 'Question' }, { signal: new AbortController().signal } as never))
    .toContain('Fixture knowledge answer')
  expect(f.calls.at(-1)).toEqual({
    name: f.queryName, arguments: { kb_id: 'products', query: 'Question', ...(protocol === 'linker' ? { meta: {} } : {}) },
  })
  const before = f.calls.length
  await expect(tool.execute({ kb_id: 'unassigned', query: 'Question' }, { signal: new AbortController().signal } as never))
    .rejects.toThrow()
  expect(f.calls).toHaveLength(before)
})

it('keeps Linker catalog rejection as a failure after successful tool discovery', async () => {
  const f = await fixture('linker', true)
  expect(await f.controller.listKnowledge(f.url, 'know')).toEqual({ status: 'upstream-error', bases: [] })
  expect(await f.controller.test(f.url, '', 'know')).toBe('failed')
})

it('accepts the Linker JSON label and rejects arbitrary prose or invalid JSON after the label', () => {
  const rows = [{ kb_id: 'products', name: 'Products' }]
  expect(parseKnowledgeCatalog({ content: [{ type: 'text', text: `Get Databases（原始 JSON）：\n${JSON.stringify({ databases: rows })}` }] }))
    .toEqual([{ id: 'products', name: 'Products', description: '' }])
  for (const text of ['Unknown prefix\n{"databases":[]}', 'Get Databases（原始 JSON）：\ninvalid']) {
    expect(() => parseKnowledgeCatalog({ content: [{ type: 'text', text }] })).toThrow()
  }
})

it('refuses missing retrieval capability without calling a catalog or an unassigned tool', async () => {
  const f = await fixture('linker', false, false)
  expect(await f.controller.listKnowledge(f.url, 'know')).toEqual({ status: 'unsupported', bases: [] })
  apply(f.ctx, { serverName: 'know', url: f.url, timeoutMs: 2000, maxBytes: 1024, bases: [{ id: 'products', name: 'Products' }] })
  const tool = f.register.mock.calls[0]?.[0]
  if (tool?.execute === undefined) throw new Error('Knowledge tool was not registered')
  await expect(tool.execute({ kb_id: 'products', query: 'Question' }, { signal: new AbortController().signal } as never))
    .rejects.toMatchObject({ name: 'HarnessError', code: 'WORKBENCH_KNOWLEDGE_UNSUPPORTED' })
  expect(f.calls).toEqual([])
})
