/** Enterprise catalog synchronization uses the existing settings and credential APIs. */
import { expect, it, vi } from 'vitest'
import { connectDesktopWelcome } from '../src/welcome-backend.ts'

type Rpc = { rpcId: string; method: string; payload: { args: unknown } }

it('updates only the enterprise route and saves the new-session default', async () => {
  const send = vi.fn(async (_input: string, init?: RequestInit) => {
    if (init?.method !== 'POST') return new Response('index')
    const request = JSON.parse(init.body as string) as Rpc
    const value = request.method === 'settings/describe' ? { namespaces: [
      { ns: 'llm-pi-ai', revision: 4, value: { providers: { personal: { api: 'openai-completions' }, 'jingwork-enterprise': { models: [{ id: 'company:disabled', name: 'Disabled' }] } } } },
      { ns: 'agent-default-model', revision: 8, value: { provider: 'jingwork-enterprise', model: 'company:chat' } },
    ] } : undefined
    return Response.json({ type: 'server-response', rpcId: request.rpcId, result: { ok: true, value } })
  })
  const backend = connectDesktopWelcome('http://127.0.0.1:19387/?token=fixture', 'fixture-cookie', send)
  expect(await backend.syncModels({ models: [{ id: 'company:chat', name: 'Chat', provider: 'company', input: ['text', 'image'], contextWindow: 262144, maxTokens: 131072, reasoningEfforts: { low: 'provider-low', high: 'provider-high' } }], defaultModel: 'company:chat' }, { baseURL: 'http://127.0.0.1:1234/v1', token: 'private-process-token' })).toBe('company:chat')
  const calls = send.mock.calls.filter(([, init]) => init?.method === 'POST').map(([, init]) => JSON.parse(init?.body as string) as Rpc)
  expect(calls.find(call => call.method === 'credentials/set')?.payload.args).toEqual({ ref: 'JINGWORK_ENTERPRISE_MODEL_TOKEN', value: 'private-process-token' })
  expect(calls.find(call => call.method === 'settings/mutate')?.payload.args).toMatchObject({ ns: 'llm-pi-ai', expectedRevision: 4, ops: [{ op: 'set', path: ['providers', 'jingwork-enterprise'], value: { models: [{ id: 'company:chat', name: 'Chat', input: ['text', 'image'], contextWindow: 262144, maxTokens: 131072, reasoningEfforts: { low: 'provider-low', high: 'provider-high' }, reasoning: 'low' }] } }] })
  await backend.setEnterpriseModel('company:chat')
  expect((JSON.parse(send.mock.calls.at(-1)?.[1]?.body as string) as Rpc).payload.args).toEqual({ ns: 'agent-default-model', ops: [
    { op: 'set', path: ['provider'], value: 'jingwork-enterprise' }, { op: 'set', path: ['model'], value: 'company:chat' }, { op: 'unset', path: ['reasoningEffort'] },
  ] })
})

it.each([
  { name: 'the administrator recommendation on first use', provider: 'deepseek-official', model: 'unconfigured', recommended: 'company:recommended', expected: 'company:recommended' },
  { name: 'the first model when no recommendation is configured', provider: 'deepseek-official', model: 'unconfigured', recommended: null, expected: 'company:first' },
  { name: 'the first model when the recommendation is unavailable', provider: 'jingwork-enterprise', model: 'removed', recommended: 'removed', expected: 'company:first' },
  { name: 'a saved enterprise choice over a changed recommendation', provider: 'jingwork-enterprise', model: 'company:first', recommended: 'company:recommended', expected: 'company:first' },
  { name: 'a usable personal choice', provider: 'personal', model: 'personal-chat', recommended: 'company:recommended', expected: null },
])('automatically resolves $name', async ({ provider, model, recommended, expected }) => {
  const requests: Rpc[] = []
  const backend = connectDesktopWelcome('http://127.0.0.1:19387', 'fixture-cookie', async (_input, init) => {
    const request = JSON.parse(init!.body as string) as Rpc
    requests.push(request)
    const value = request.method === 'settings/describe' ? { namespaces: [
      { ns: 'llm-pi-ai', revision: 4, value: { providers: {} } },
      { ns: 'agent-default-model', revision: 8, value: { provider, model, reasoningEffort: 'old-effort' } },
    ] } : request.method === 'session/modelCatalog' ? {
      groups: [{ id: 'personal', models: [{ id: 'personal-chat' }] }],
    } : undefined
    return Response.json({ type: 'server-response', rpcId: request.rpcId, result: { ok: true, value } })
  })
  const selected = await backend.syncModels({ models: [
    { id: 'company:first', name: 'First', provider: 'company' },
    { id: 'company:recommended', name: 'Recommended', provider: 'company' },
  ], defaultModel: recommended }, { baseURL: 'http://127.0.0.1:1234/v1', token: 'fixture-token' })
  expect(selected).toBe(expected)
  const writes = requests.filter(request => request.method === 'settings/mutate'
    && (request.payload.args as { ns: string }).ns === 'agent-default-model')
  if (provider === 'personal' || (provider === 'jingwork-enterprise' && model === expected)) {
    expect(writes).toEqual([])
  } else {
    expect(writes.map(request => request.payload.args)).toEqual([{ ns: 'agent-default-model', expectedRevision: 8, ops: [
      { op: 'set', path: ['provider'], value: 'jingwork-enterprise' },
      { op: 'set', path: ['model'], value: expected },
      { op: 'unset', path: ['reasoningEffort'] },
    ] }])
  }
})

it('removes an empty enterprise route without saving an unavailable model', async () => {
  const requests: Rpc[] = []
  const backend = connectDesktopWelcome('http://127.0.0.1:19387', 'fixture-cookie', async (_input, init) => {
    const request = JSON.parse(init!.body as string) as Rpc
    requests.push(request)
    const value = request.method === 'settings/describe' ? { namespaces: [
      { ns: 'llm-pi-ai', revision: 4, value: { providers: { 'jingwork-enterprise': {} } } },
      { ns: 'agent-default-model', revision: 8, value: { provider: 'jingwork-enterprise', model: 'removed' } },
    ] } : undefined
    return Response.json({ type: 'server-response', rpcId: request.rpcId, result: { ok: true, value } })
  })
  expect(await backend.syncModels({ models: [], defaultModel: 'removed' }, { baseURL: 'http://127.0.0.1:1234/v1', token: 'fixture-token' })).toBe(null)
  expect(requests.filter(request => request.method === 'settings/mutate').map(request => request.payload.args)).toEqual([
    { ns: 'llm-pi-ai', expectedRevision: 4, ops: [{ op: 'unset', path: ['providers', 'jingwork-enterprise'] }] },
  ])
})


it.each([false as const, { low: 'low' }])('clears a saved reasoning level removed by enterprise configuration %j', async (reasoningEfforts) => {
  const requests: Rpc[] = []
  const backend = connectDesktopWelcome('http://127.0.0.1:19387', 'fixture-cookie', async (_input, init) => {
    const request = JSON.parse(init!.body as string) as Rpc
    requests.push(request)
    const value = request.method === 'settings/describe' ? { namespaces: [
      { ns: 'llm-pi-ai', revision: 4, value: { providers: {} } },
      { ns: 'agent-default-model', revision: 8, value: { provider: 'jingwork-enterprise', model: 'company:chat', reasoningEffort: 'high' } },
    ] } : undefined
    return Response.json({ type: 'server-response', rpcId: request.rpcId, result: { ok: true, value } })
  })
  await backend.syncModels({ models: [{ id: 'company:chat', name: 'Chat', provider: 'company', reasoningEfforts }], defaultModel: null }, { baseURL: 'http://127.0.0.1:1234/v1', token: 'fixture-token' })
  expect(requests.filter(request => request.method === 'settings/mutate' && (request.payload.args as { ns: string }).ns === 'agent-default-model').map(request => request.payload.args)).toEqual([
    { ns: 'agent-default-model', expectedRevision: 8, ops: [{ op: 'unset', path: ['reasoningEffort'] }] },
  ])
})

it.each([
  { efforts: { max: 'provider-max', low: 'provider-low' }, expected: 'max' },
  { efforts: { high: 'provider-high', off: null }, expected: 'high' },
  { efforts: { off: null, high: 'provider-high' }, expected: 'off' },
])('uses the first configured effort $expected while retaining a manual choice', async ({ efforts, expected }) => {
  const requests: Rpc[] = []
  const backend = connectDesktopWelcome('http://127.0.0.1:19387', 'fixture-cookie', async (_input, init) => {
    const request = JSON.parse(init!.body as string) as Rpc
    requests.push(request)
    const value = request.method === 'settings/describe' ? { namespaces: [
      { ns: 'llm-pi-ai', revision: 4, value: { providers: {} } },
      { ns: 'agent-default-model', revision: 8, value: { provider: 'jingwork-enterprise', model: 'company:chat', reasoningEffort: 'high' } },
    ] } : undefined
    return Response.json({ type: 'server-response', rpcId: request.rpcId, result: { ok: true, value } })
  })
  await backend.syncModels({ models: [{ id: 'company:chat', name: 'Chat', provider: 'company', reasoningEfforts: efforts }], defaultModel: null },
    { baseURL: 'http://127.0.0.1:1234/v1', token: 'fixture-token' })
  const writes = requests.filter(request => request.method === 'settings/mutate')
  expect(writes[0]?.payload.args).toMatchObject({ ns: 'llm-pi-ai', ops: [{ value: { models: [{ reasoning: expected }] } }] })
  if (Object.hasOwn(efforts, 'high')) expect(writes).toHaveLength(1)
})
