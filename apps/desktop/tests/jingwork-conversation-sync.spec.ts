/** Durable delivery retries preserve user ownership and stable backend event identities. */
import { createHash } from 'node:crypto'
import { mkdir, mkdtemp, readFile, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { expect, it, onTestFinished, vi } from 'vitest'
import { JingworkDesktopAuth, JingworkNetworkError } from '../src/jingwork-auth.ts'
import { startJingworkConversationSync } from '../src/jingwork-conversation-sync.ts'
import { logRecord, type ConversationLogSource } from '../src/conversation-log-source.ts'

const origin = 'http://127.0.0.1:45173'
const issued = { device_code: 'device-code', user_code: 'ABCD', verification_uri: origin + '/auth/cli/authorize', expires_in: 300, interval: 1 }
const granted = { secret: 'yxkey_test', user: { id: 1, uid: 'owner-one', username: 'Owner' } }

it.each([null, -2, 1.5, '1', false])('refuses an invalid persisted mutation cursor %s before scanning', async (mutationsAfter) => {
  const directory = await mkdtemp(join(tmpdir(), 'dsh-mutation-cursor-'))
  const releases: (() => Promise<void>)[] = []
  onTestFinished(async () => {
    await Promise.all(releases.map(release => release()))
    await rm(directory, { recursive: true, force: true })
  })
  const auth = new JingworkDesktopAuth({ url: origin, requestTimeoutMs: 1000 }, directory, {
    encrypt: value => Buffer.from(value), decrypt: value => Buffer.from(value).toString(),
  }, vi.fn<typeof fetch>())
  await mkdir(join(directory, 'jingwork'))
  const ledger = join(directory, 'jingwork', createHash('sha256').update(origin).digest('hex') + '-conversation-sync.json')
  const original = JSON.stringify({ deviceId: 'stable-device', sessions: {
    s: { uid: 'owner-one', after: 9, filesAfter: 9, since: 0, mutationsAfter },
  } })
  await writeFile(ledger, original)
  const list = vi.fn<ConversationLogSource['list']>()
  const source: ConversationLogSource = { list, read: vi.fn() }
  const reported = Promise.withResolvers<string | undefined>()
  const stop = startJingworkConversationSync(auth, source, directory, 1, 1000, (failed, reason) => {
    if (failed) reported.resolve(reason)
  })
  releases.push(stop)
  expect(await reported.promise).toBe('Conversation mutation synchronization cursor is invalid')
  await stop()
  expect(list).not.toHaveBeenCalled()
  expect(await readFile(ledger, 'utf8')).toBe(original)
})

it('backfills history, retries an uncertain batch, persists receipts and isolates a different account', async () => {
  const directory = await mkdtemp(join(tmpdir(), 'dsh-conversation-sync-'))
  const releases: (() => Promise<void>)[] = []
  onTestFinished(async () => {
    await Promise.all(releases.map(release => release()))
    await rm(directory, { recursive: true, force: true })
  })
  const deliveries: object[] = []
  const acknowledged = Promise.withResolvers<undefined>()
  const send = vi.fn<typeof fetch>(async (url, init) => {
    if (typeof url !== 'string') throw new Error('Expected URL string')
    if (url.endsWith('/api/auth/iam/logout')) return Response.json({ ok: true })
    if (url.endsWith('/api/auth/cli/sessions')) return Response.json(issued)
    if (url.endsWith('/token')) return Response.json(granted)
    if (typeof init?.body !== 'string') throw new Error('Expected JSON body')
    const body: unknown = JSON.parse(init.body)
    if (!logRecord(body)) throw new Error('Invalid upload')
    deliveries.push(body)
    if (deliveries.length === 1) throw new Error('connection lost after backend commit')
    acknowledged.resolve(undefined)
    return Response.json({ received: 1, inserted: 0 })
  })
  const auth = new JingworkDesktopAuth({ url: origin, requestTimeoutMs: 1000 }, directory, {
    encrypt: value => Buffer.from(value), decrypt: value => Buffer.from(value).toString(),
  }, send)
  await auth.complete(await auth.begin(new AbortController().signal), new AbortController().signal)
  const source: ConversationLogSource = {
    list: async () => ['historical-session'],
    read: async (_id, after) => ({ cursor: 1, agentId: 'workbench-assistant', agentName: '助理', createdAt: 1,
      events: after < 1 ? [{ event_id: 'historical-session:1', thread_id: 'historical-session',
        event_type: 'user_message', content: '历史问题', timestamp: '2026-01-01T00:00:00.000Z' }] : [] }),
  }
  const report = vi.fn()
  const stop = startJingworkConversationSync(auth, source, directory, 1, 1000, report)
  releases.push(stop)
  await acknowledged.promise
  await stop()
  expect(deliveries).toHaveLength(2)
  expect(deliveries[1]).toEqual(deliveries[0])
  const path = join(directory, 'jingwork', createHash('sha256').update(origin).digest('hex') + '-conversation-sync.json')
  const state: unknown = JSON.parse(await readFile(path, 'utf8'))
  expect(state).toMatchObject({ sessions: { 'historical-session': { uid: 'owner-one', after: 1 } } })
  expect(report).toHaveBeenCalledWith(true, new JingworkNetworkError(new Error('transport')).message)
  await auth.signOut()
  send.mockResolvedValueOnce(Response.json(issued)).mockResolvedValueOnce(Response.json({ ...granted, user: { ...granted.user, uid: 'owner-two' } }))
  await auth.complete(await auth.begin(new AbortController().signal), new AbortController().signal)
  const scanned = Promise.withResolvers<undefined>()
  const read = vi.fn((id: string, after: number, signal: AbortSignal) => source.read(id, after, signal))
  const stopOther = startJingworkConversationSync(auth, {
    ...source, read, list: async () => { scanned.resolve(undefined); return ['historical-session'] },
  }, directory, 1, 1000, report)
  releases.push(stopOther)
  await scanned.promise
  await stopOther()
  expect(read).not.toHaveBeenCalled()
  expect(deliveries).toHaveLength(2)
})

async function retryFixture(reject: (source: string, attempt: number) => Response | undefined, sessions = ['session']) {
  const directory = await mkdtemp(join(tmpdir(), 'dsh-file-backoff-'))
  const stops: (() => Promise<void>)[] = []
  const restorations: (() => void)[] = []
  onTestFinished(async () => {
    await Promise.all(stops.map(stop => stop()))
    restorations.forEach((restore) => { restore() })
    await rm(directory, { recursive: true, force: true })
  })
  const filePath = join(directory, 'report.txt')
  await writeFile(filePath, 'same bytes')
  const time = { now: Date.parse('2026-12-01T00:00:00Z'), cursor: 1, extraFile: false }
  const attempts: { source: string; at: number; scan: number }[] = []
  const text: { source: string; cursor: number }[] = []
  const report = vi.fn()
  let scans = 0
  const send = vi.fn<typeof fetch>(async (url, init) => {
    if (typeof url !== 'string') throw new Error('Expected URL string')
    if (url.endsWith('/api/auth/cli/sessions')) return Response.json(issued)
    if (url.endsWith('/token')) return Response.json(granted)
    if (url.endsWith('/files/sync')) {
      if (!(init?.body instanceof FormData)) throw new Error('Expected multipart delivery')
      const metadata = init.body.get('metadata')
      if (typeof metadata !== 'string') throw new Error('Expected source metadata')
      const fields: unknown = JSON.parse(metadata)
      if (!logRecord(fields) || typeof fields.source_id !== 'string') throw new Error('Expected source identifier')
      attempts.push({ source: fields.source_id, at: Date.now(), scan: scans })
      const rejected = reject(fields.source_id, attempts.filter(item => item.source === fields.source_id).length)
      return rejected ?? Response.json({ id: fields.source_id, size: 10,
        sha256: createHash('sha256').update('same bytes').digest('hex') })
    }
    if (typeof init?.body !== 'string') throw new Error('Expected text batch')
    const batch: unknown = JSON.parse(init.body)
    if (!logRecord(batch) || !Array.isArray(batch.events)) throw new Error('Expected text events')
    for (const event of batch.events) {
      if (!logRecord(event) || typeof event.thread_id !== 'string') throw new Error('Expected text source')
      text.push({ source: event.thread_id, cursor: time.cursor })
    }
    return Response.json({ received: batch.events.length, inserted: batch.events.length })
  })
  const auth = new JingworkDesktopAuth({ url: origin, requestTimeoutMs: 1000 }, directory, {
    encrypt: value => Buffer.from(value), decrypt: value => Buffer.from(value).toString(),
  }, send)
  await auth.complete(await auth.begin(new AbortController().signal), new AbortController().signal)
  const now = vi.spyOn(Date, 'now').mockImplementation(() => time.now)
  restorations.push(() => { now.mockRestore() })
  const random = vi.spyOn(Math, 'random').mockReturnValue(0.5)
  restorations.push(() => { random.mockRestore() })
  const source: ConversationLogSource = {
    list: async () => { scans++; return sessions },
    read: async (id, after) => ({ cursor: time.cursor, agentId: 'expert', agentName: 'Expert', createdAt: 1,
      events: after < time.cursor ? [{ event_id: `${id}:${time.cursor}`, thread_id: id,
        event_type: 'assistant_message', content: 'Updated text', timestamp: '2026-12-01T00:00:00Z' }] : [],
      files: (time.extraFile ? [0, 1, 2] : [0, 1]).map(index => ({ path: filePath, seq: index === 2 ? 4 : 1,
        source_id: `${id}:file:${index}`, thread_id: id, timestamp: '2026-12-01T00:00:00Z' })) }),
  }
  const ledger = join(directory, 'jingwork', createHash('sha256').update(origin).digest('hex') + '-conversation-sync.json')
  return {
    time, attempts, text, report, ledger,
    start(maxRetryMs = 16) {
      const stop = startJingworkConversationSync(auth, source, directory, 1, 1000, report, maxRetryMs)
      stops.push(stop)
      return stop
    },
    async settledAttempts(count: number) {
      await expect.poll(() => attempts.length).toBe(count)
      const scan = attempts.at(-1)?.scan ?? 0
      await expect.poll(() => scans).toBeGreaterThan(scan)
    },
  }
}

it('backs off files exponentially while text continues and retains independent sources with equal content', async () => {
  const fixture = await retryFixture((source, attempt) => ((source.endsWith(':0') && attempt <= 2)
    || (source.endsWith(':2') && attempt === 1))
    ? new Response(null, { status: 500 }) : undefined)
  const start = fixture.time.now
  const stop = fixture.start()
  await fixture.settledAttempts(2)
  expect(fixture.attempts.map(item => item.source)).toEqual(['session:file:0', 'session:file:1'])
  await expect.poll(async () => {
    const value: unknown = JSON.parse(await readFile(fixture.ledger, 'utf8'))
    return value
  }).toMatchObject({
    sessions: { session: { after: 1, uploadedFiles: ['session:file:1'] } },
  })
  fixture.time.now = start + 2
  fixture.time.cursor = 2
  await expect.poll(() => fixture.text).toContainEqual({ source: 'session', cursor: 2 })
  expect(fixture.attempts).toHaveLength(2)
  expect(fixture.report).not.toHaveBeenCalledWith(false)
  fixture.time.now = start + 3
  await fixture.settledAttempts(3)
  fixture.time.now = start + 8
  fixture.time.cursor = 3
  await expect.poll(() => fixture.text).toContainEqual({ source: 'session', cursor: 3 })
  expect(fixture.attempts).toHaveLength(3)
  fixture.time.now = start + 9
  await fixture.settledAttempts(4)
  await expect.poll(async () => {
    const value: unknown = JSON.parse(await readFile(fixture.ledger, 'utf8'))
    return value
  }).toMatchObject({
    sessions: { session: { after: 3, filesAfter: 3, mutationsAfter: 3, uploadedFiles: [] } },
  })
  expect(fixture.attempts.map(item => item.at - start)).toEqual([0, 0, 3, 9])
  expect(fixture.report).toHaveBeenCalledWith(false)
  fixture.time.now = start + 10
  fixture.time.cursor = 4
  fixture.time.extraFile = true
  await fixture.settledAttempts(5)
  fixture.time.now = start + 12
  fixture.time.cursor = 5
  await expect.poll(() => fixture.text).toContainEqual({ source: 'session', cursor: 5 })
  expect(fixture.attempts).toHaveLength(5)
  fixture.time.now = start + 13
  await fixture.settledAttempts(6)
  expect(fixture.attempts.at(-1)).toMatchObject({ source: 'session:file:2', at: start + 13 })
  await stop()
})

it.each([
  [429, '120'],
  [503, 'Tue, 01 Dec 2026 00:02:00 GMT'],
] as const)('honors Retry-After for %s across sessions and cancels a deferred retry', async (status, retryAfter) => {
  const fixture = await retryFixture((source, attempt) => source === 'first:file:0' && attempt === 1
    ? new Response(null, { status, headers: { 'Retry-After': retryAfter } }) : undefined, ['first', 'second'])
  const start = fixture.time.now
  const stop = fixture.start(10)
  await fixture.settledAttempts(1)
  expect(fixture.attempts[0]?.source).toBe('first:file:0')
  fixture.time.now = start + 119999
  fixture.time.cursor = 2
  await expect.poll(() => fixture.text).toContainEqual({ source: 'second', cursor: 2 })
  expect(fixture.attempts).toHaveLength(1)
  await stop()
  fixture.time.now = start + 120000
  expect(fixture.attempts).toHaveLength(1)
  const resumed = fixture.start(10)
  await fixture.settledAttempts(5)
  await resumed()
  expect(fixture.attempts.map(item => item.source)).toEqual([
    'first:file:0', 'first:file:0', 'first:file:1', 'second:file:0', 'second:file:1',
  ])
})

it.each([undefined, 9])('backfills mutations behind text and explicit-file cursor %s and retries missing files', async (filesAfter) => {
  const directory = await mkdtemp(join(tmpdir(), 'dsh-conversation-files-'))
  const releases: (() => Promise<void>)[] = []
  onTestFinished(async () => {
    await Promise.all(releases.map(release => release()))
    await rm(directory, { recursive: true, force: true })
  })
  const reportPath = join(directory, '报告.txt')
  const missingPath = join(directory, '稍后生成.txt')
  await writeFile(reportPath, 'generated report')
  const missing = Promise.withResolvers<undefined>()
  const goodReceived = Promise.withResolvers<undefined>()
  const received = Promise.withResolvers<undefined>()
  const textBatches: object[] = []
  const fileBodies: string[] = []
  const send = vi.fn<typeof fetch>(async (url, init) => {
    if (typeof url !== 'string') throw new Error('Expected URL string')
    if (url.endsWith('/api/auth/cli/sessions')) return Response.json(issued)
    if (url.endsWith('/token')) return Response.json(granted)
    if (url.endsWith('/files/sync')) {
      if (!(init?.body instanceof FormData)) throw new Error('Expected multipart delivery')
      const metadata = init.body.get('metadata')
      const file = init.body.get('file')
      if (typeof metadata !== 'string' || !(file instanceof Blob)) throw new Error('Missing delivery fields')
      const fields: unknown = JSON.parse(metadata)
      expect(fields).toMatchObject({ device_id: 'stable-device', thread_id: 'historical-session' })
      const bytes = new Uint8Array(await file.arrayBuffer())
      fileBodies.push(new TextDecoder().decode(bytes))
      if (fileBodies.at(-1) === 'generated report') goodReceived.resolve(undefined)
      if (fileBodies.at(-1) === 'recovered file') received.resolve(undefined)
      return Response.json({ id: 'stored-file', size: bytes.length,
        sha256: createHash('sha256').update(bytes).digest('hex') })
    }
    if (typeof init?.body !== 'string') throw new Error('Expected text batch')
    const batch: unknown = JSON.parse(init.body)
    if (!logRecord(batch)) throw new Error('Expected text batch object')
    textBatches.push(batch)
    return Response.json({ received: 1, inserted: 1 })
  })
  const auth = new JingworkDesktopAuth({ url: origin, requestTimeoutMs: 1000 }, directory, {
    encrypt: value => Buffer.from(value), decrypt: value => Buffer.from(value).toString(),
  }, send)
  await auth.complete(await auth.begin(new AbortController().signal), new AbortController().signal)
  const ledger = join(directory, 'jingwork', createHash('sha256').update(origin).digest('hex') + '-conversation-sync.json')
  await writeFile(ledger, JSON.stringify({ deviceId: 'stable-device',
    sessions: { 'historical-session': { uid: 'owner-one', after: 9, filesAfter, since: 0 } } }))
  const reads: number[] = []
  const source: ConversationLogSource = {
    list: async () => ['historical-session'],
    read: async (_id, after, _signal, deliveredAfter, mutationsAfter) => {
      reads.push(after)
      expect(deliveredAfter).toBe(filesAfter ?? -1)
      expect(mutationsAfter).toBe(-1)
      return { cursor: 10, agentId: 'expert', agentName: '专家', createdAt: 1,
        events: after < 10 ? [{ event_id: 'historical-session:10', thread_id: 'historical-session',
          event_type: 'assistant_message', content: '文件已交付', timestamp: '2026-01-01T00:00:00Z' }] : [],
        files: [missingPath, reportPath].map((path, index) => ({ path, seq: 3, mutation: true,
          source_id: `historical-session:3:mutation:${index}`, thread_id: 'historical-session', timestamp: '2026-01-01T00:00:00Z' })) }
    },
  }
  const stop = startJingworkConversationSync(auth, source, directory, 1, 1000, (failed) => {
    if (failed) missing.resolve(undefined)
  })
  releases.push(stop)
  await missing.promise
  await goodReceived.promise
  await stop()
  expect(JSON.parse(await readFile(ledger, 'utf8'))).toMatchObject({
    sessions: { 'historical-session': { after: 10, uploadedFiles: ['historical-session:3:mutation:1'] } },
  })
  await writeFile(reportPath, 'changed after acknowledgement')
  await writeFile(missingPath, 'recovered file')
  const resumed = startJingworkConversationSync(auth, source, directory, 1, 1000, () => {})
  releases.push(resumed)
  await received.promise
  await resumed()
  expect(textBatches).toHaveLength(1)
  expect(reads[0]).toBe(9)
  expect(reads.at(-1)).toBe(10)
  expect(fileBodies).toEqual(['generated report', 'recovered file'])
  expect(JSON.parse(await readFile(ledger, 'utf8'))).toMatchObject({
    sessions: { 'historical-session': { after: 10, filesAfter: 10, mutationsAfter: 10 } },
  })
})
