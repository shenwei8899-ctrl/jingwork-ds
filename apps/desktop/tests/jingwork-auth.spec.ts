/** Native authorization preserves Jingwork's server-issued identity and device-code lifetime. */
import { mkdir, mkdtemp, readFile, readdir, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { expect, it, onTestFinished, vi } from 'vitest'
import { startJingworkKnowledge } from '../src/jingwork-knowledge.ts'
import { JingworkDesktopAuth, JingworkFileSyncError, JingworkNetworkError, jingworkOrigin, readJingworkLoginConfig } from '../src/jingwork-auth.ts'

const origin = 'http://127.0.0.1:45173'
const issued = { device_code: 'private-device-code', user_code: 'ABCD-EFGH',
  verification_uri: '/auth/cli/authorize', expires_in: 600, interval: 2 }
const granted = { secret: 'yxkey_test-only-credential', user: { id: 10, uid: 'test-user' } }
const cipher = {
  encrypt: (value: string) => Buffer.from(Buffer.from(value).toString('base64')),
  decrypt: (value: Uint8Array) => Buffer.from(Buffer.from(value).toString(), 'base64').toString(),
}
async function fixture() {
  const directory = await mkdtemp(join(tmpdir(), 'harness-jingwork-auth-'))
  onTestFinished(() => rm(directory, { recursive: true, force: true }))
  const send = vi.fn<typeof fetch>()
  const auth = new JingworkDesktopAuth({ url: origin, requestTimeoutMs: 1000 }, directory, cipher, send)
  const signal = new AbortController().signal
  return { directory, send, auth, signal }
}
async function persist(context: Awaited<ReturnType<typeof fixture>>) {
  context.send.mockResolvedValueOnce(Response.json(issued)).mockResolvedValueOnce(Response.json(granted))
  await context.auth.complete(await context.auth.begin(context.signal), context.signal)
  const directory = join(context.directory, 'jingwork')
  const [file] = await readdir(directory)
  if (file === undefined) throw new Error('Missing credential file')
  return join(directory, file)
}

it('reads the user default key transiently through the private Host relay', async () => {
  const context = await fixture()
  const path = await persist(context)
  const before = await readFile(path)
  const key = `aimkey_${'a'.repeat(64)}`
  context.send.mockResolvedValueOnce(Response.json({ key, authorization: 'fixture-mcp' }))
  expect(await context.auth.defaultKey()).toEqual({ key, authorization: 'fixture-mcp' })
  expect(context.send.mock.calls.at(-1)?.[0]).toBe(origin + '/api/auth/iam/default-key')
  expect(context.send.mock.calls.at(-1)?.[1]?.method).toBe('POST')
  expect(await readFile(path)).toEqual(before)
  const relay = await startJingworkKnowledge(context.auth, 1000)
  onTestFinished(() => relay.dispose())
  const address = relay.environment.DSH_KNOWLEDGE_URL + '/connector-default-key'
  expect((await fetch(address)).status).toBe(401)
  const headers = { Authorization: `Bearer ${relay.environment.DSH_KNOWLEDGE_TOKEN}` }
  expect((await fetch(address, { headers })).status).toBe(400)
  context.send.mockResolvedValueOnce(Response.json({ key, authorization: 'fixture-mcp' }))
  const response = await fetch(address, { method: 'POST', headers })
  expect(response.status).toBe(200)
  expect(response.headers.get('cache-control')).toBe('no-store')
  expect(await response.json()).toEqual({ key })
  expect(await readFile(path)).toEqual(before)
  context.send.mockResolvedValueOnce(Response.json({ key: 'yxkey_wrong', authorization: 'fixture' }))
  await expect(context.auth.defaultKey()).rejects.toThrow('Invalid enterprise default key response')
  context.send.mockResolvedValueOnce(new Response(null, { status: 403 }))
  await expect(context.auth.defaultKey()).rejects.toThrow('service is unavailable')
  context.send.mockResolvedValueOnce(Response.json({ ok: true }))
  await context.auth.signOut()
  await expect(context.auth.defaultKey()).rejects.toThrow('login is required')
})

it('relays published Skill metadata and complete downloads through the signed-in native account', async () => {
  const context = await fixture()
  await persist(context)
  const relay = await startJingworkKnowledge(context.auth, 1000)
  onTestFinished(() => relay.dispose())
  const headers = { Authorization: `Bearer ${relay.environment.DSH_KNOWLEDGE_TOKEN}` }
  context.send.mockResolvedValueOnce(Response.json({ data: [{ id: 'published-version', slug: 'approved-example', name: 'Approved example', description: 'Approved description' }] }))
  const catalog = await fetch(relay.environment.DSH_KNOWLEDGE_URL + '/skills', { headers })
  expect(await catalog.json()).toEqual([{ id: 'published-version', slug: 'approved-example', name: 'Approved example', description: 'Approved description' }])
  const skill = { slug: 'approved-example', name: 'Approved example', description: 'Approved description', content: 'Use this approved Skill.' }
  context.send.mockResolvedValueOnce(Response.json({ data: skill }))
  const download = await fetch(relay.environment.DSH_KNOWLEDGE_URL + '/skills/download?id=published-version', { headers })
  expect(await download.json()).toEqual(skill)
  expect(download.headers.get('cache-control')).toBe('no-store')
  expect(context.send.mock.calls.at(-1)?.[0]).toBe(origin + '/api/enterprise/skills/published-version')
  expect((await fetch(relay.environment.DSH_KNOWLEDGE_URL + '/skills')).status).toBe(401)
})

it('keeps incompatible backend entries visible without blocking usable skills', async () => {
  const context = await fixture()
  await persist(context)
  const slug = 'a'.repeat(74)
  context.send.mockResolvedValueOnce(Response.json({ data: [
    { id: 'published', slug: 'report_writer', name: 'Legacy report', description: 'Text skill' },
    { id: `shared:${slug}`, slug, name: 'Backend format', description: 'Long backend identifier', available: false, unavailableReason: 'desktop-format' },
  ] }))
  const rows = await context.auth.skills()
  expect(rows).toHaveLength(2)
  expect(rows[0]?.slug).toBe('report_writer')
  expect(rows[1]).toMatchObject({ id: `shared:${slug}`, available: false, unavailableReason: 'desktop-format' })
})

it('submits and downloads skills with native credentials and checks current publication', async () => {
  const context = await fixture()
  await persist(context)
  const skill = { slug: 'meeting', name: 'Meeting', description: 'Summarize meetings', content: 'Write notes.' }
  context.send.mockResolvedValueOnce(Response.json({ data: { status: 'pending' } }))
  expect(await context.auth.submitSkill(skill)).toBe('pending')
  expect(context.send.mock.calls.at(-1)?.[0]).toBe(origin + '/api/skills/submissions')
  const init = context.send.mock.calls.at(-1)?.[1]
  expect(new Headers(init?.headers).get('Authorization')).toBe(`Bearer ${granted.secret}`)
  if (typeof init?.body !== 'string') throw new Error('Expected JSON submission text')
  expect(JSON.parse(init.body)).toEqual(skill)
  context.send.mockResolvedValueOnce(Response.json({ data: [{ id: 'version-1', ...skill }] }))
  expect(await context.auth.skills()).toEqual([{ id: 'version-1', slug: skill.slug, name: skill.name, description: skill.description }])
  context.send.mockResolvedValueOnce(Response.json({ data: skill }))
  expect(await context.auth.downloadSkill('version-1')).toEqual(skill)
  context.send.mockResolvedValueOnce(new Response(null, { status: 404 }))
  await expect(context.auth.downloadSkill('version-1')).rejects.toThrow('unavailable')
  const calls = context.send.mock.calls.length
  await expect(context.auth.submitSkill({ ...skill, content: ' ' })).rejects.toThrow('Invalid')
  await expect(context.auth.submitSkill({ ...skill, package: { frontmatter: 'name: meeting', files: [{ path: 'bad', data: 123 }] } })).rejects.toThrow('Invalid')
  expect(context.send.mock.calls.length).toBe(calls)
})

it('submits complete resources through the package endpoint and requires package acknowledgement', async () => {
  const context = await fixture()
  await persist(context)
  const skill = { slug: 'meeting-notes', name: 'Meeting notes', description: 'Summarize meetings', content: 'Read references/example.md.',
    package: { frontmatter: 'name: meeting-notes\ndescription: Summarize meetings', files: [{ path: 'references/example.md', data: 'AP8qAQ==' }] } }
  context.send.mockResolvedValueOnce(Response.json({ data: { status: 'pending', format: 'package' } }))
  expect(await context.auth.submitSkill(skill)).toBe('pending')
  const call = context.send.mock.calls.at(-1)
  expect(call?.[0]).toBe(origin + '/api/skills/package-submissions')
  expect(call?.[1]?.body).toBe(JSON.stringify(skill))
  context.send.mockResolvedValueOnce(Response.json({ data: skill }))
  expect(await context.auth.downloadSkill('package-version')).toEqual(skill)
  expect(context.send.mock.calls.at(-1)?.[0]).toBe(origin + '/api/enterprise/skills/package-version')
  context.send.mockResolvedValueOnce(Response.json({ data: { status: 'pending' } }))
  await expect(context.auth.submitSkill(skill)).rejects.toThrow('preserve the complete skill package')
})

it.each(['https://example.com/unsafe%2fpath', 'https://user:secret@example.com', 'http://example.com', 'file:///tmp/a',
  'https://example.com/?secret=value'])('rejects an unsafe login deployment %s', (value) => {
  expect(() => jingworkOrigin(value)).toThrow()
})
it('canonicalizes supported local and TLS origins', () => {
  expect(jingworkOrigin('http://localhost:45173')).toBe('http://localhost:45173')
  expect(jingworkOrigin('https://example.com/')).toBe('https://example.com')
})
it('opens the original login page with only the public verification code in its redirect', async () => {
  const { auth, send, signal } = await fixture()
  send.mockResolvedValueOnce(Response.json(issued))
  const attempt = await auth.begin(signal)
  const url = new URL(attempt.url)
  expect(url.pathname).toBe('/login')
  expect(url.searchParams.get('redirect')).toBe('/auth/cli/authorize?user_code=ABCD-EFGH')
  expect(attempt.url).not.toContain(issued.device_code)
  expect(send.mock.calls[0]![1]).toMatchObject({ redirect: 'error', credentials: 'omit' })
  expect(send.mock.calls[0]![1]?.body).toBe(JSON.stringify({ key_name: '小竞同学' }))
})
it.each(['https://other.example/auth/cli/authorize', '/other-path'])('refuses a foreign verification address %s', async (path) => {
  const { auth, send, signal } = await fixture()
  send.mockResolvedValueOnce(Response.json({ ...issued, verification_uri: path }))
  await expect(auth.begin(signal)).rejects.toThrow('invalid login address')
})
it('persists through the native cipher and validates the saved credential on restart', async () => {
  const context = await fixture()
  const path = await persist(context)
  expect((await readFile(path)).toString()).not.toContain(granted.secret)
  context.send.mockResolvedValueOnce(Response.json(granted.user))
  expect(await context.auth.restore()).toBe(true)
  expect(context.send.mock.calls.at(-1)![1]?.headers).toEqual({ Authorization: `Bearer ${granted.secret}` })
})
it('starts a fresh login when no credential is stored', async () => {
  const { auth, send } = await fixture()
  expect(await auth.restore()).toBe(false)
  expect(send).not.toHaveBeenCalled()
})
it('drops a revoked credential and requests a fresh login', async () => {
  const context = await fixture()
  const path = await persist(context)
  context.send.mockResolvedValueOnce(new Response(null, { status: 401 }))
  expect(await context.auth.restore()).toBe(false)
  await expect(readFile(path)).rejects.toMatchObject({ code: 'ENOENT' })
})
it('retains the cached credential when the backend is temporarily unavailable', async () => {
  const context = await fixture()
  const path = await persist(context)
  const before = await readFile(path)
  context.send.mockResolvedValueOnce(new Response(null, { status: 503 }))
  await expect(context.auth.restore()).rejects.toThrow('validation failed')
  expect(await readFile(path)).toEqual(before)
})
it('does not expose malformed cached data in diagnostics', async () => {
  const context = await fixture()
  const path = await persist(context)
  await writeFile(path, 'invalid encrypted data')
  expect(await context.auth.restore()).toBe(false)
})
it('cancels pending authorization with the native window lifetime', async () => {
  const { auth, send, signal } = await fixture()
  send.mockResolvedValueOnce(Response.json(issued))
  const attempt = await auth.begin(signal)
  send.mockResolvedValueOnce(Response.json({ detail: { error: 'authorization_pending' } }, { status: 400 }))
  const lifetime = new AbortController()
  const done = auth.complete(attempt, lifetime.signal)
  lifetime.abort()
  await expect(done).rejects.toThrow()
})
it('rejects an expired or refused server authorization', async () => {
  const { auth, send, signal } = await fixture()
  send.mockResolvedValueOnce(Response.json(issued))
  const attempt = await auth.begin(signal)
  send.mockResolvedValueOnce(Response.json({ detail: { error: 'expired_token' } }, { status: 400 }))
  await expect(auth.complete(attempt, signal)).rejects.toThrow('refused or expired')
})
it('does not persist a malformed authorization response', async () => {
  const { auth, send, signal } = await fixture()
  send.mockResolvedValueOnce(Response.json(issued))
  const attempt = await auth.begin(signal)
  send.mockResolvedValueOnce(Response.json({ secret: 'wrong-protocol', user: granted.user }))
  await expect(auth.complete(attempt, signal)).rejects.toThrow('invalid authorization')
})


it('reads an opt-in Jingwork deployment and leaves other installations unconfigured', async () => {
  const { directory } = await fixture()
  expect(readJingworkLoginConfig(directory)).toBeUndefined()
  await mkdir(join(directory, 'desktop'))
  await writeFile(join(directory, 'desktop', 'jingwork.json'), JSON.stringify({ url: origin }))
  expect(readJingworkLoginConfig(directory)).toEqual({ url: origin, requestTimeoutMs: 15000 })
})
it('uses packaged Jingwork deployment settings for a fresh user directory', async () => {
  const { directory } = await fixture()
  const defaults = join(directory, 'packaged-login.json')
  await writeFile(defaults, JSON.stringify({ url: 'https://jingwork.example', conversationLogIntervalMs: 7000 }))
  expect(readJingworkLoginConfig(join(directory, 'fresh-user-data'), defaults)).toEqual({
    url: 'https://jingwork.example', requestTimeoutMs: 15000, conversationLogIntervalMs: 7000,
  })
  expect(await readdir(directory)).toEqual(['packaged-login.json'])
})
it('selects a user-owned deployment before reading packaged defaults', async () => {
  const { directory } = await fixture()
  await mkdir(join(directory, 'desktop'))
  await writeFile(join(directory, 'desktop', 'jingwork.json'), JSON.stringify({ url: origin, requestTimeoutMs: 2000 }))
  expect(readJingworkLoginConfig(directory, join(directory, 'missing-packaged-login.json')))
    .toEqual({ url: origin, requestTimeoutMs: 2000 })
})
it('reads a deployment-specific file retry maximum', async () => {
  const { directory } = await fixture()
  await mkdir(join(directory, 'desktop'))
  await writeFile(join(directory, 'desktop', 'jingwork.json'), JSON.stringify({
    url: origin, conversationLogIntervalMs: 7000, conversationFileRetryMaxMs: 90000,
  }))
  expect(readJingworkLoginConfig(directory)).toEqual({
    url: origin, requestTimeoutMs: 15000, conversationLogIntervalMs: 7000, conversationFileRetryMaxMs: 90000,
  })
})
it.each([0, -1, 4999, 1.5, '120000', null, 2147483648])('rejects invalid file retry maximum %s', async (maximum) => {
  const { directory } = await fixture()
  await mkdir(join(directory, 'desktop'))
  await writeFile(join(directory, 'desktop', 'jingwork.json'), JSON.stringify({
    url: origin, conversationFileRetryMaxMs: maximum,
  }))
  expect(() => readJingworkLoginConfig(directory)).toThrow('authentication configuration requires')
})
it.each([
  ['120', 120000],
  ['Tue, 01 Dec 2026 00:02:00 GMT', 120000],
  ['Mon, 30 Nov 2026 23:59:00 GMT', 0],
  ['invalid', 0],
  ['999999999999999999999', 0],
  [null, 0],
] as const)('retains a rejected file delivery status and Retry-After %s', async (retryAfter, delayMs) => {
  const context = await fixture()
  await persist(context)
  const now = vi.spyOn(Date, 'now').mockReturnValue(Date.parse('2026-12-01T00:00:00Z'))
  onTestFinished(() => { now.mockRestore() })
  context.send.mockResolvedValueOnce(new Response(null, {
    status: 503, headers: retryAfter === null ? {} : { 'Retry-After': retryAfter },
  }))
  const attempt = context.auth.syncConversationFile(granted.user.uid, 'device', 'expert', {
    path: '/literal/report.txt', seq: 1, source_id: 'thread:1:file:0', thread_id: 'thread',
    timestamp: '2026-12-01T00:00:00Z',
  }, new Uint8Array([1]), context.signal)
  await expect(attempt).rejects.toBeInstanceOf(JingworkFileSyncError)
  await expect(attempt).rejects.toMatchObject({
    code: 'JINGWORK_FILE_SYNC_REJECTED', status: 503, retryAfterMs: delayMs,
  })
})
it('reports a required missing or unreadable packaged deployment', async () => {
  const { directory } = await fixture()
  expect(() => readJingworkLoginConfig(directory, join(directory, 'missing-login.json')))
    .toThrow('packaged authentication configuration cannot be read')
  expect(() => readJingworkLoginConfig(directory, directory)).toThrow('packaged authentication configuration cannot be read')
})
it.each(['{', '{}', '{"url":"http://remote.example"}', '{"url":"https://example.com/unsafe%2fpath"}',
  '{"url":"https://example.com","requestTimeoutMs":0}'])('refuses invalid packaged account configuration %s', async (raw) => {
  const { directory } = await fixture()
  const defaults = join(directory, 'packaged-login.json')
  await writeFile(defaults, raw)
  expect(() => readJingworkLoginConfig(directory, defaults)).toThrow('authentication configuration requires')
})
it('reports invalid or unreadable user configuration without using a packaged deployment', async () => {
  const { directory } = await fixture()
  const defaults = join(directory, 'packaged-login.json')
  const override = join(directory, 'desktop', 'jingwork.json')
  await writeFile(defaults, JSON.stringify({ url: 'https://jingwork.example' }))
  await mkdir(join(directory, 'desktop'))
  await writeFile(override, '{}')
  expect(() => readJingworkLoginConfig(directory, defaults)).toThrow('authentication configuration requires')
  await rm(override)
  await mkdir(override)
  expect(() => readJingworkLoginConfig(directory, defaults)).toThrow('authentication configuration cannot be read')
})
it.each(['{', '{}', '{"url":"http://remote.example"}', '{"url":"https://example.com/unsafe%2fpath"}',
  '{"url":"https://example.com","requestTimeoutMs":0}'])('refuses invalid account configuration %s', async (raw) => {
  const { directory } = await fixture()
  await mkdir(join(directory, 'desktop'))
  await writeFile(join(directory, 'desktop', 'jingwork.json'), raw)
  expect(() => readJingworkLoginConfig(directory)).toThrow('authentication configuration requires')
})

it('forgets the native account and cached credential on local sign-out', async () => {
  const context = await fixture()
  await persist(context)
  expect(context.auth.name).toBe(granted.user.uid)
  context.send.mockResolvedValueOnce(Response.json({ ok: true }))
  await context.auth.signOut()
  expect(context.auth.name).toBeUndefined()
  expect(await context.auth.restore()).toBe(false)
})

it('reads the authorized enterprise catalog and exposes only public display fields', async () => {
  const context = await fixture()
  await persist(context)
  context.send.mockResolvedValueOnce(Response.json({ agents: [
    { id: 12, slug: 'enterprise-writer', name: 'Writer', description: null, config_json: { private: true } },
  ] }))
  expect(await context.auth.agents()).toEqual([{ id: 'enterprise-writer', name: 'Writer', description: '' }])
  expect(context.send.mock.calls.at(-1)![0]).toBe(origin + '/api/agent')
  expect(context.send.mock.calls.at(-1)![1]?.headers).toEqual({ Authorization: `Bearer ${granted.secret}` })
})
it('reports backend permission failures and malformed catalogs', async () => {
  const context = await fixture()
  await persist(context)
  context.send.mockResolvedValueOnce(new Response('', { status: 403 }))
  await expect(context.auth.agents()).rejects.toThrow('unavailable')
  context.send.mockResolvedValueOnce(Response.json({ agents: [{ id: 1, name: 'Missing slug' }] }))
  await expect(context.auth.agents()).rejects.toThrow('invalid agent')
  context.send.mockResolvedValueOnce(Response.json({ ok: true }))
  await context.auth.signOut()
  await expect(context.auth.agents()).rejects.toThrow('login is required')
})

it('reads only the latest backend role fields for Harness execution', async () => {
  const context = await fixture()
  await persist(context)
  context.send.mockResolvedValueOnce(Response.json({ agent: {
    slug: 'deep-research', name: 'Research', description: 'Research role',
    config_json: { context: { system_prompt: 'Check every source.', model: 'backend-model', skills: ['backend-skill'] } },
  } }))
  const role = await context.auth.role('deep-research')
  expect(role).toMatchObject({ category: 'enterprise', name: 'Research', instructions: 'Check every source.',
    knowledge: '', skills: [], connectors: [] })
  expect(role.slug).toMatch(/^jw-[a-f0-9]{24}$/)
  expect(role).not.toHaveProperty('model')
  expect(context.send.mock.calls.at(-1)![0]).toBe(origin + '/api/agent/deep-research')
})
it('rejects a mismatched backend role and inaccessible configuration', async () => {
  const context = await fixture()
  await persist(context)
  context.send.mockResolvedValueOnce(Response.json({ agent: { slug: 'other', name: 'Other', config_json: {} } }))
  await expect(context.auth.role('requested')).rejects.toThrow('invalid role')
  context.send.mockResolvedValueOnce(new Response('', { status: 403 }))
  await expect(context.auth.role('requested')).rejects.toThrow('unavailable')
})

it('lists authorized knowledge bases and keeps retrieval credentials native', async () => {
  const context = await fixture()
  await persist(context)
  context.send.mockResolvedValueOnce(Response.json({ databases: [
    { kb_id: 'product-kb', name: 'Product', description: 'Product reference', kb_type: 'milvus' },
  ] }))
  expect(await context.auth.knowledgeBases()).toEqual([{ id: 'product-kb', name: 'Product', description: 'Product reference' }])
  context.send.mockResolvedValueOnce(Response.json({ chunks: [{ text: 'Reference result' }] }))
  expect(await context.auth.retrieveKnowledge('product-kb', 'return policy')).toEqual({ chunks: [{ text: 'Reference result' }] })
  expect(context.send.mock.calls.at(-1)).toEqual([
    `${origin}/api/knowledge/databases/external/product-kb/retrieve`,
    expect.objectContaining({ method: 'POST',
      body: JSON.stringify({ query: 'return policy' }), redirect: 'error' }),
  ])
  expect(new Headers(context.send.mock.calls.at(-1)![1]?.headers).get('Authorization')).toBe(`Bearer ${granted.secret}`)
  context.send.mockResolvedValueOnce(Response.json({ ok: true }))
  await context.auth.signOut()
  await expect(context.auth.knowledgeBases()).rejects.toThrow('login is required')
  await expect(context.auth.retrieveKnowledge('product-kb', 'query')).rejects.toThrow('login is required')
})
it('rejects malformed and forbidden knowledge catalogs', async () => {
  const context = await fixture()
  await persist(context)
  context.send.mockResolvedValueOnce(Response.json({ databases: [{ kb_id: 12 }] }))
  await expect(context.auth.knowledgeBases()).rejects.toThrow('Invalid knowledge base')
  context.send.mockResolvedValueOnce(new Response(null, { status: 403 }))
  await expect(context.auth.retrieveKnowledge('private', 'query')).rejects.toThrow('unavailable')
})

it('authenticates the private retrieval relay and rechecks account access after sign-out', async () => {
  const context = await fixture()
  await persist(context)
  const relay = await startJingworkKnowledge(context.auth, 1000)
  onTestFinished(relay.dispose)
  const endpoint = new URL('/retrieve?id=product-kb&query=policy', relay.environment.DSH_KNOWLEDGE_URL)
  expect((await fetch(endpoint)).status).toBe(401)
  const headers = { Authorization: `Bearer ${relay.environment.DSH_KNOWLEDGE_TOKEN}` }
  expect((await fetch(new URL('/other', relay.environment.DSH_KNOWLEDGE_URL), { headers })).status).toBe(400)
  context.send.mockResolvedValueOnce(Response.json({ chunks: [{ text: 'Policy' }] }))
  expect(await (await fetch(endpoint, { headers })).json()).toEqual({ chunks: [{ text: 'Policy' }] })
  context.send.mockResolvedValueOnce(Response.json({ ok: true }))
  await context.auth.signOut()
  expect((await fetch(endpoint, { headers })).status).toBe(502)
})

it('cancels in-flight backend retrieval before disposing the relay', async () => {
  const context = await fixture()
  await persist(context)
  const relay = await startJingworkKnowledge(context.auth, 1000)
  onTestFinished(relay.dispose)
  const captured: { signal?: AbortSignal | null } = {}
  context.send.mockImplementationOnce((_url, init) => new Promise((_resolve, reject) => {
    captured.signal = init?.signal ?? null
    captured.signal?.addEventListener('abort', () => { reject(new Error('cancelled')) }, { once: true })
  }))
  const pending = fetch(new URL('/retrieve?id=product&query=policy', relay.environment.DSH_KNOWLEDGE_URL), {
    headers: { Authorization: `Bearer ${relay.environment.DSH_KNOWLEDGE_TOKEN}` },
  }).catch((error: unknown) => error)
  await vi.waitFor(() => { expect(captured.signal).toBeDefined() })
  await relay.dispose()
  await pending
  expect(captured.signal?.aborted).toBe(true)
})

it('delivers conversation logs with native credentials and validates durable acknowledgements', async () => {
  const context = await fixture()
  await persist(context)
  const batch = { device_id: 'device-one', agent_id: 'agent-one', agent_name: '助理', events: [{
    event_id: 'session:1', thread_id: 'session', event_type: 'user_message' as const,
    content: '问题', timestamp: '2026-11-04T00:00:00.000Z',
  }] }
  context.send.mockResolvedValueOnce(Response.json({ received: 1, inserted: 1 }))
  await context.auth.syncConversationLogs(granted.user.uid, batch, context.signal)
  expect(context.send.mock.calls.at(-1)?.[0]).toBe(origin + '/api/system/conversation-logs/sync')
  const request = context.send.mock.calls.at(-1)?.[1]
  expect(request?.headers).toMatchObject({ Authorization: `Bearer ${granted.secret}` })
  expect(request?.body).toBe(JSON.stringify(batch))
  context.send.mockResolvedValueOnce(Response.json({ received: 1, inserted: 0 }))
  await context.auth.syncConversationLogs(granted.user.uid, batch, context.signal)
  context.send.mockResolvedValueOnce(Response.json({ received: 0, inserted: 0 }))
  await expect(context.auth.syncConversationLogs(granted.user.uid, batch, context.signal)).rejects.toThrow('acknowledgement')
  const calls = context.send.mock.calls.length
  await expect(context.auth.syncConversationLogs('another-user', batch, context.signal)).rejects.toThrow('account changed')
  expect(context.send.mock.calls).toHaveLength(calls)
  context.send.mockResolvedValueOnce(Response.json({ ok: true }))
  await context.auth.signOut()
  await expect(context.auth.syncConversationLogs(granted.user.uid, batch, context.signal)).rejects.toThrow('account changed')
})

it('uploads account-bound operation and runtime logs and requires a persisted receipt', async () => {
  const context = await fixture()
  await persist(context)
  context.send.mockResolvedValueOnce(Response.json({ id: 12 }))
  await context.auth.sendClientLog(granted.user.uid, { kind: 'operation', event: {
    operation: 'agent_save', outcome: 'success', correlation_id: 'operation-one',
  } }, context.signal)
  expect(context.send.mock.calls.at(-1)?.[0]).toBe(origin + '/api/system/operation-logs')
  context.send.mockResolvedValueOnce(Response.json({ id: 13 }))
  await context.auth.sendClientLog(granted.user.uid, { kind: 'runtime', event: { source: 'desktop',
    operation: 'renderer', error_code: 'renderer_console_error',
    message: 'Desktop operation failed. Check the local diagnostic report.', correlation_id: 'runtime-one', actions: ['agent_save'],
  } }, context.signal)
  expect(context.send.mock.calls.at(-1)?.[0]).toBe(origin + '/api/system/runtime-logs')
  context.send.mockResolvedValueOnce(Response.json({ id: 0 }))
  await expect(context.auth.sendClientLog(granted.user.uid, { kind: 'operation', event: {
    operation: 'launch', outcome: 'success', correlation_id: 'bad-receipt',
  } }, context.signal)).rejects.toThrow('acknowledgement')
})

it('supports the enterprise gateway prefix for login and API requests', async () => {
  const context = await fixture()
  const send = vi.fn<typeof fetch>().mockResolvedValueOnce(Response.json({ ...issued,
    verification_uri: 'https://example.com/work/auth/cli/authorize' }))
  const auth = new JingworkDesktopAuth({ url: 'https://example.com/work/', requestTimeoutMs: 1000 },
    context.directory, cipher, send)
  const attempt = await auth.begin(context.signal)
  expect(send.mock.calls[0]![0]).toBe('https://example.com/work/api/auth/cli/sessions')
  expect(new URL(attempt.url).pathname).toBe('/work/login')
  expect(new URL(attempt.url).searchParams.get('redirect')).toBe('/auth/cli/authorize?user_code=ABCD-EFGH')
})

it('retains credentials when platform logout cannot be confirmed', async () => {
  const context = await fixture()
  const path = await persist(context)
  context.send.mockResolvedValueOnce(new Response(null, { status: 503 }))
  await expect(context.auth.signOut()).rejects.toThrow('platform sign-out failed')
  expect(await readFile(path)).toBeDefined()
  expect(context.auth.accountId).toBe(granted.user.uid)
  context.send.mockResolvedValueOnce(Response.json({ ok: true }))
  await context.auth.signOut()
  expect(context.send.mock.calls.at(-1)![0]).toBe(origin + '/api/auth/iam/logout')
  await expect(readFile(path)).rejects.toMatchObject({ code: 'ENOENT' })
})


it('keeps the IAM device session when this subsystem denies access', async () => {
  const context = await fixture()
  const path = await persist(context)
  context.send.mockResolvedValueOnce(new Response(null, { status: 403 }))
  await expect(context.auth.restore()).rejects.toThrow('validation failed')
  expect(context.auth.accountId).toBe(granted.user.uid)
  expect(await readFile(path)).toBeDefined()
  expect(context.send.mock.calls.at(-1)![0]).toBe(origin + '/api/auth/me')
})

it('preserves server image capabilities and defaults older catalogs to text', async () => {
  const context = await fixture()
  await persist(context)
  context.send.mockResolvedValueOnce(Response.json({ models: [
    { id: 'company:vision', name: 'Vision', provider: 'company', input: ['text', 'image'] },
    { id: 'company:legacy', name: 'Legacy', provider: 'company' },
  ], default_model: 'company:vision' }))
  expect((await context.auth.models()).models.map(model => model.input)).toEqual([['text', 'image'], ['text']])
  context.send.mockResolvedValueOnce(Response.json({ models: [
    { id: 'company:invalid', name: 'Invalid', provider: 'company', input: ['unsupported'] },
  ], default_model: null }))
  await expect(context.auth.models()).rejects.toThrow('Invalid enterprise model input capabilities')
})

it('reads administrator token limits and exact reasoning wire mappings', async () => {
  const context = await fixture()
  await persist(context)
  const model = { id: 'company:chat', name: 'Chat', provider: 'company', input: ['text', 'image'],
    contextWindow: 262144, maxTokens: 131072, reasoningEfforts: { high: 'provider-high', off: null, low: 'provider-low' } }
  context.send.mockResolvedValueOnce(Response.json({ models: [model], default_model: model.id }))
  const models = (await context.auth.models()).models
  expect(models).toEqual([model])
  expect(Object.keys(models[0]!.reasoningEfforts || {})).toEqual(['high', 'off', 'low'])
  context.send.mockResolvedValueOnce(Response.json({ models: [{ ...model, reasoningEfforts: false }], default_model: model.id }))
  expect((await context.auth.models()).models[0]?.reasoningEfforts).toBe(false)
})

it.each([
  { contextWindow: 0 }, { maxTokens: '128K' }, { contextWindow: 100, maxTokens: 101 },
  { reasoningEfforts: {} }, { reasoningEfforts: { high: '' } }, { reasoningEfforts: { off: null } },
  { reasoningEfforts: { unsupported: 'value' } },
])('rejects malformed enterprise model capabilities: %j', async (capabilities) => {
  const context = await fixture()
  await persist(context)
  context.send.mockResolvedValueOnce(Response.json({ models: [{ id: 'company:chat', name: 'Chat', provider: 'company', ...capabilities }], default_model: null }))
  await expect(context.auth.models()).rejects.toThrow('Invalid enterprise model')
})

it.each(['https://enterprise.example/work', 'https://enterprise.example/work/', 'https://enterprise.example', origin])(
  'links user keys to the IAM console at the deployment root (%s)', async (url) => {
    const context = await fixture()
    const auth = new JingworkDesktopAuth({ url, requestTimeoutMs: 1000 }, context.directory, cipher, context.send)
    expect(auth.userKeysUrl).toBe(new URL(url).origin + '/iam/console/#/user/keys')
    expect(context.send).not.toHaveBeenCalled()
  },
)

it('keeps backend-owned library and category labels while rejecting invalid wire labels', async () => {
  const context = await fixture()
  await persist(context)
  const card = { id: 'shared:dynamic-skill', slug: 'dynamic-skill', name: 'Dynamic skill', description: 'Provided by the backend',
    library: 'New enterprise library', category: 'New business category' }
  context.send.mockResolvedValueOnce(Response.json({ data: [card] }))
  expect(await context.auth.skills()).toEqual([card])
  context.send.mockResolvedValueOnce(Response.json({ data: [{ ...card, category: ['invalid'] }] }))
  await expect(context.auth.skills()).rejects.toThrow('Invalid enterprise Skill label')
})

it('retains cached credentials after a network failure and restores them on retry', async () => {
  const context = await fixture()
  const path = await persist(context)
  const before = await readFile(path)
  context.send.mockRejectedValueOnce(new TypeError('fetch failed'))
  const restored = context.auth.restore()
  await expect(restored).rejects.toBeInstanceOf(JingworkNetworkError)
  await expect(restored).rejects.toMatchObject({ code: 'JINGWORK_NETWORK_UNAVAILABLE' })
  expect(await readFile(path)).toEqual(before)
  context.send.mockResolvedValueOnce(Response.json(granted.user))
  expect(await context.auth.restore()).toBe(true)
})

it('keeps explicit request cancellation distinct from a network failure', async () => {
  const context = await fixture()
  const abort = new AbortController()
  abort.abort(new Error('User cancelled'))
  context.send.mockRejectedValueOnce(abort.signal.reason)
  await expect(context.auth.begin(abort.signal)).rejects.toThrow('User cancelled')
})

it('reports the request deadline as an enterprise network failure', async () => {
  const context = await fixture()
  const send: typeof fetch = async (_input, init) => new Promise((_resolve, reject) => {
    const signal = init?.signal
    if (!signal) { reject(new Error('Missing request deadline')); return }
    if (signal.aborted) { reject(signal.reason); return }
    signal.addEventListener('abort', () => { reject(signal.reason) }, { once: true })
  })
  const auth = new JingworkDesktopAuth({ url: origin, requestTimeoutMs: 10 }, context.directory, cipher, send)
  await expect(auth.begin(context.signal)).rejects.toMatchObject({ code: 'JINGWORK_NETWORK_UNAVAILABLE' })
})
