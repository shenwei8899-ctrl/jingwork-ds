/** Enterprise providers advertise metadata and load complete resources only on invocation. */
import { createServer } from 'node:http'
import { once } from 'node:events'
import { mkdtemp, readdir, readFile, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { fileURLToPath } from 'node:url'
import { join } from 'node:path'
import { expect, it, onTestFinished, vi } from 'vitest'
import { Context } from '@deepseek-ai/cordis'
import SkillRegistry from '@deepseek-ai/dsh-skill'
import * as library from '../src/jingwork-skills.ts'
import { bundledJingworkSkills, sharedJingworkSkills } from '../src/jingwork-skills.ts'
import { readJingworkSkillCatalog } from '../build/jingwork-skills.ts'

const archives = new URL('../src/client/assets/jingwork-skills/', import.meta.url)

// The real 84-archive corpus includes a large Office template; decoding uses the package-import budget.
it('advertises every bundled Skill without unpacking bodies and loads a complete package on demand', async () => {
  const root = await mkdtemp(join(tmpdir(), 'dsh-jingwork-library-'))
  onTestFinished(() => rm(root, { recursive: true, force: true }))
  const catalog = await readJingworkSkillCatalog(fileURLToPath(archives))
  expect(catalog).toHaveLength(84)
  expect(new Set(catalog.map(item => item.name)).size).toBe(84)
  expect(catalog.every(item => item.asset.startsWith('jingwork-skills/'))).toBe(true)
  expect(JSON.stringify(catalog)).not.toContain('"content"')
  const provider = bundledJingworkSkills(catalog.map(item => ({ ...item, asset: `${item.name}.zip` })), archives, root, new AbortController().signal)
  const rows = await provider.list({})
  if ('candidates' in rows) throw new Error('Expected a complete bundled catalog')
  expect(rows).toHaveLength(84)
  expect(await readdir(root)).toEqual([])
  const candidate = rows.find(item => item.name === 'meeting-note-summarizer')
  if (candidate === undefined) throw new Error('Missing bundled Skill')
  const loaded = await provider.get(candidate, {})
  expect(loaded?.content.length).toBeGreaterThan(0)
  if (loaded?.resourceBase?.kind !== 'directory') throw new Error('Missing resource directory')
  expect(await readFile(join(loaded.resourceBase.path, 'SKILL.md'), 'utf8')).toContain('meeting-note-summarizer')
  const abort = new AbortController(); abort.abort(new Error('Cancelled Skill load'))
  await expect(provider.get(candidate, { signal: abort.signal })).rejects.toThrow('Cancelled Skill load')
}, 30000)

it('loads only published shared versions, keeps resource bytes, honors flags and rejects withdrawal', async () => {
  const root = await mkdtemp(join(tmpdir(), 'dsh-jingwork-shared-'))
  onTestFinished(() => rm(root, { recursive: true, force: true }))
  let published = true
  let downloads = 0
  const frontmatter = 'name: shared-example\ndescription: Shared example\ndisable-model-invocation: true'
  const server = createServer((request, response) => {
    if (request.headers.authorization !== 'Bearer private-fixture-token') { response.writeHead(401).end(); return }
    response.setHeader('Content-Type', 'application/json')
    if (request.url === '/skills') {
      response.end(JSON.stringify([{ id: 'approved-version', slug: 'shared-example', name: 'Shared example', description: 'Shared example', frontmatter },
        { id: 'legacy', slug: 'report_writer', name: 'Legacy text skill', description: 'Legacy text skill' },
        { id: `shared:${'a'.repeat(74)}`, slug: 'a'.repeat(74), name: 'Backend format', description: 'Backend format', available: false }]))
      return
    }
    if (request.url !== '/skills/download?id=approved-version') { response.writeHead(400).end(); return }
    downloads++
    if (!published) { response.writeHead(404).end(); return }
    response.end(JSON.stringify({ slug: 'shared-example', name: 'Shared example', description: 'Shared example', content: 'Read assets/example.bin.',
      package: { frontmatter, files: [{ path: 'assets/example.bin', data: 'AP8qAQ==' }] } }))
  })
  server.listen(0, '127.0.0.1')
  onTestFinished(async () => { server.closeAllConnections(); await new Promise<void>((resolve) => { server.close(() => { resolve() }) }) })
  await once(server, 'listening')
  const address = server.address()
  if (address === null || typeof address === 'string') throw new Error('Missing test address')
  const provider = sharedJingworkSkills({ url: `http://127.0.0.1:${address.port}`, token: 'private-fixture-token', timeoutMs: 5000 }, root, new AbortController().signal)
  const rows = await provider.list({})
  if ('candidates' in rows || rows[0] === undefined) throw new Error('Missing approved Skill')
  expect(rows.map(row => row.name)).toEqual(['shared-example', 'report_writer'])
  expect(downloads).toBe(0)
  expect(rows[0].invocation.modelInvocable).toBe(false)
  const loaded = await provider.get(rows[0], {})
  expect(loaded?.invocation.modelInvocable).toBe(false)
  if (loaded?.resourceBase?.kind !== 'directory') throw new Error('Missing shared resources')
  expect(await readFile(join(loaded.resourceBase.path, 'assets/example.bin'))).toEqual(Buffer.from([0, 255, 42, 1]))
  published = false
  await expect(provider.get(rows[0], {})).rejects.toMatchObject({ code: 'JINGWORK_SKILL_UNAVAILABLE' })
  expect(downloads).toBe(2)
  expect(() => sharedJingworkSkills({ url: 'https://other.example', token: 'fixture', timeoutMs: 1000 }, root, new AbortController().signal))
    .toThrow('loopback HTTP')
})

it('does not advertise a compiled enterprise catalog without sign-in', async () => {
  const ctx = new Context()
  onTestFinished(() => ctx.fiber.dispose())
  onTestFinished(() => { vi.unstubAllEnvs(); vi.unstubAllGlobals() })
  for (const key of ['DSH_KNOWLEDGE_URL', 'DSH_KNOWLEDGE_TOKEN', 'DSH_KNOWLEDGE_TIMEOUT_MS']) vi.stubEnv(key, undefined)
  vi.stubGlobal('__DSH_JINGWORK_SKILLS__', [{ name: 'global-demo', description: 'Shared across Agents',
    asset: 'global-demo.zip', invocation: { modelInvocable: true, userInvocable: true } }])
  ctx.provide('dshHomePath', (...parts) => parts.join('/'))
  await ctx.plugin(SkillRegistry)
  const mounted = ctx.plugin(library)
  await mounted.await()
  expect(await ctx.skills.list()).toEqual([])
  await mounted.dispose()
  expect(await ctx.skills.list()).toEqual([])
})
