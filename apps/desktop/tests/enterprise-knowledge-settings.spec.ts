/** Default connector installation preserves personal settings and never stores keys. */
import { expect, it, vi } from 'vitest'
import { connectDesktopWelcome } from '../src/welcome-backend.ts'

it('creates the fixed knowledge connector once and preserves the disabled preference', async () => {
  const connectors: unknown[] = [{ slug: 'personal', name: 'Personal' }]
  const experts: unknown[] = [{ slug: 'personal-agent', name: 'Personal agent' }]
  const writes: unknown[] = []
  const send = vi.fn(async (_url: string, init?: RequestInit) => {
    if (typeof init?.body !== 'string') throw new Error('Expected JSON settings request')
    const request = JSON.parse(init.body) as {
      rpcId: string
      method: string
      payload: { args: { patch: { connectors: unknown[]; experts: unknown[] } } }
    }
    let value: unknown
    if (request.method === 'settings/describe') value = { namespaces: [{ ns: 'ui-workbench', revision: 7, value: { connectors, experts } }] }
    else {
      expect(request.method).toBe('settings/update')
      writes.push(request.payload.args)
      connectors.splice(0, connectors.length, ...request.payload.args.patch.connectors)
      experts.splice(0, experts.length, ...request.payload.args.patch.experts)
    }
    return Response.json({ type: 'server-response', rpcId: request.rpcId, result: { ok: true, value } })
  })
  const backend = connectDesktopWelcome('http://127.0.0.1:19387', 'fixture-cookie', send)
  await backend.syncKnowledgeConnector()
  expect(connectors).toEqual([{ slug: 'personal', name: 'Personal' }, {
    slug: 'jingwork-knowledge', name: '竞网知识库', transport: 'streamable-http',
    url: 'https://aim.hnjing.com/linker/mcp-servers/know-kb-read', command: '', args: [], enabled: true,
  }])
  expect(experts).toEqual([expect.objectContaining({ slug: 'personal-agent' }), expect.objectContaining({
    slug: 'jingwork-general', name: '竞网通用智能体', category: 'builtin', enabled: true,
    connectors: ['jingwork-knowledge'], skills: [],
  })])
  await backend.syncKnowledgeConnector()
  expect(writes).toHaveLength(1)
  Object.assign(connectors[1] as object, { enabled: false })
  Object.assign(experts[1] as object, { enabled: false })
  await backend.syncKnowledgeConnector()
  expect(writes).toHaveLength(1)
  expect(JSON.stringify(writes)).not.toContain('aimkey_')
})
