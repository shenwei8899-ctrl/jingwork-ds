/** Native provisioning and the shipped profile provide a ready-to-start enterprise agent. */
import { createServer } from 'node:http'
import { once } from 'node:events'
import { mkdir, readFile } from 'node:fs/promises'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { chromium } from 'playwright'
import { expect, it, onTestFinished, vi } from 'vitest'
import { brandString } from '@deepseek-ai/dsh-brand'
import type { ToolCallId } from '@deepseek-ai/dsh-llm'
import { executeToolFixture } from '@deepseek-ai/dsh-tool-testkit'
import { initialShortcutConfig } from '@deepseek-ai/dsh-client-shortcuts/protocol'
import { parseSessionLog } from '@deepseek-ai/dsh-llm-replay'
import { connectDesktopWelcome } from '../../desktop/src/welcome-backend.ts'
import { captureStableAria, compareOrRefreshGolden, fixtureUserPrompts, launchWebScaffold, rawSessionLog, recordFixture, webSnapshotMode } from './scaffold.ts'
import { connectFreshWorkspaceZh } from './support.ts'

const scenario = fileURLToPath(new URL('../../../snapshots/web/jingwork-general-agent/', import.meta.url))

it('starts the provisioned general agent with all bundled and published shared Skills plus full knowledge MCP access', async () => {
  const relay = createServer((request, response) => {
    if (request.headers.authorization !== 'Bearer private-relay-fixture') { response.writeHead(401).end(); return }
    response.setHeader('Content-Type', 'application/json')
    if (request.url === '/connector-headers') {
      response.end(JSON.stringify({ Authorization: 'Bearer gateway-fixture', 'X-Linker-Api-Key': `aimkey_${'a'.repeat(64)}` }))
    } else if (request.url === '/skills') {
      response.end(JSON.stringify([{ id: 'published-fixture', slug: 'published-demo', name: 'Published demo', description: 'Use the published enterprise reference.' }]))
    } else if (request.url === '/skills/download?id=published-fixture') {
      response.end(JSON.stringify({ slug: 'published-demo', name: 'Published demo', description: 'Use the published enterprise reference.',
        content: 'Read references/example.txt before completing the task.',
        package: { frontmatter: 'name: published-demo\ndescription: Use the published enterprise reference.',
          files: [{ path: 'references/example.txt', data: btoa('Published enterprise reference') }] } }))
    } else response.writeHead(404).end()
  })
  relay.listen(0, '127.0.0.1')
  onTestFinished(async () => { relay.closeAllConnections(); await new Promise<void>((resolve) => { relay.close(() => { resolve() }) }) })
  await once(relay, 'listening')
  const address = relay.address()
  if (address === null || typeof address === 'string') throw new Error('Missing relay fixture')
  vi.stubEnv('DSH_KNOWLEDGE_URL', `http://127.0.0.1:${address.port}`)
  vi.stubEnv('DSH_KNOWLEDGE_TOKEN', 'private-relay-fixture')
  vi.stubEnv('DSH_KNOWLEDGE_TIMEOUT_MS', '10000')
  onTestFinished(() => { vi.unstubAllEnvs(); vi.unstubAllGlobals() })
  let knowledgeFailures = 0
  let knowledgeEmpty = false
  const send = globalThis.fetch
  vi.stubGlobal('fetch', async (input: Parameters<typeof fetch>[0], init?: RequestInit): Promise<Response> => {
    const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url
    if (url !== 'https://aim.hnjing.com/linker/mcp-servers/know-kb-read') return send(input, init)
    const source = input instanceof Request ? input : undefined
    if ((init?.method ?? source?.method) !== 'POST') return new Response(null, { status: 405 })
    const body = typeof init?.body === 'string' ? init.body : source === undefined ? undefined : await source.text()
    if (body === undefined) throw new Error('Expected JSON MCP request bytes')
    const request = JSON.parse(body) as { id?: string | number; method: string; params?: { protocolVersion: string; name?: string } }
    if (request.id === undefined) return new Response(null, { status: 202 })
    const result = request.method === 'initialize'
      ? { protocolVersion: request.params?.protocolVersion, capabilities: { tools: {} }, serverInfo: { name: 'Knowledge fixture', version: '1' } }
      : request.method === 'tools/call' ? {
        isError: knowledgeFailures-- > 0,
        content: [{ type: 'text', text: JSON.stringify({ databases: knowledgeEmpty ? [] : [
          { kb_id: 'company-products', name: '竞网产品知识库', description: '竞网产品资料与常见问题' },
        ] }) }],
      } : { tools: [
        { name: 'know_read_list_databases', description: 'List all knowledge bases accessible to the signed-in user.', inputSchema: { type: 'object' } },
        { name: 'know_read_create_databases_query', description: 'Query an accessible knowledge base.', inputSchema: { type: 'object' } },
      ] }
    return Response.json({ jsonrpc: '2.0', id: request.id, result })
  })
  const scaffold = await launchWebScaffold({ replayFixture: join(scenario, 'session.v4.jsonl'),
    replayOverride: join(scenario, 'replay.override.json'), compareReplaySession: true })
  onTestFinished(() => scaffold.close())
  const browser = await chromium.launch()
  onTestFinished(() => browser.close())
  const context = await browser.newContext({ viewport: { width: 1280, height: 900 }, locale: 'zh-CN' })
  await context.addInitScript((snapshot) => {
    Object.defineProperty(globalThis, 'dshDesktop', { value: { product: 'jingwork', protocolVersion: 1,
      keyboard: { subscribe: () => () => {}, closeWindow: async () => {} },
      shortcuts: { get: async () => ({ ...snapshot, status: 'ready' }),
        subscribe: () => () => {}, recording: async () => {},
        edit: async () => ({ status: 'not-ready', snapshot }) },
    } })
    const mark = () => { document.documentElement.setAttribute('data-platform', 'darwin') }
    if (document.documentElement === null) document.addEventListener('DOMContentLoaded', mark, { once: true })
    else mark()
  }, initialShortcutConfig())
  const page = await context.newPage()
  await page.goto(scaffold.authenticatedUrl, { waitUntil: 'load' })
  await connectFreshWorkspaceZh(page, scaffold.workspaceCwd)
  const cookie = (await context.cookies()).map(item => `${item.name}=${item.value}`).join('; ')
  const native = connectDesktopWelcome(scaffold.baseUrl, cookie)
  await native.syncKnowledgeConnector()
  await native.syncKnowledgeConnector()
  await expect.poll(async () => (await scaffold.ctx.agentPresets.list()).some(item => item.id === 'workbench-jingwork-general' && !item.broken)).toBe(true)
  await page.getByRole('button', { name: '助理', exact: true }).click()
  const card = page.locator('article').filter({ has: page.getByRole('heading', { name: '竞网通用智能体', exact: true }) })
  const evidence = process.env.DSH_UI_EVIDENCE_DIR
  await page.getByRole('tab', { name: '我的智能体', exact: true }).click()
  await card.waitFor()
  expect(await card.count()).toBe(1)
  expect(await page.locator('article').first().getByRole('heading').textContent()).toBe('竞网通用智能体')
  expect(await card.getByRole('button', { name: '编辑', exact: true }).count()).toBe(0)
  if (evidence) {
    await mkdir(evidence, { recursive: true })
    await page.screenshot({ path: join(evidence, 'jingwork-general-personal.png') })
  }
  await card.getByRole('button', { name: '开始对话', exact: true }).click()
  await page.getByRole('button', { name: '竞网通用智能体', exact: true }).waitFor()
  await page.getByRole('button', { name: '助理', exact: true }).click()
  await page.getByRole('tab', { name: '内置智能体', exact: true }).click()
  await card.waitFor()
  expect(await card.count()).toBe(1)
  expect(await card.getByRole('button', { name: '从模板创建', exact: true }).count()).toBe(0)
  expect(await page.locator('article').first().getByRole('heading').textContent()).toBe('竞网通用智能体')
  await mkdir(fileURLToPath(new URL('./expected/jingwork-general-agent/', import.meta.url)), { recursive: true })
  await compareOrRefreshGolden(fileURLToPath(new URL('./expected/jingwork-general-agent/card.expected.md', import.meta.url)),
    await captureStableAria(page, 'article:has(h2:text-is("竞网通用智能体"))', scaffold.workspaceCwd), webSnapshotMode())
  if (evidence) { await mkdir(evidence, { recursive: true }); await page.screenshot({ path: join(evidence, 'jingwork-general-agent.png') }) }
  await page.setViewportSize({ width: 760, height: 900 })
  const bounds = await card.boundingBox()
  if (bounds === null) throw new Error('General agent card is hidden')
  expect(bounds.x + bounds.width).toBeLessThanOrEqual(760)
  expect(await card.getByRole('button', { name: '开始对话', exact: true }).isVisible()).toBe(true)
  if (evidence) await page.screenshot({ path: join(evidence, 'jingwork-general-agent-narrow.png') })
  await page.setViewportSize({ width: 1280, height: 900 })
  await card.getByRole('button', { name: '开始对话', exact: true }).click()
  await page.getByRole('button', { name: '竞网通用智能体', exact: true }).waitFor()
  await expect.poll(() => scaffold.ctx.agents.list().some(item =>
    scaffold.ctx.agentPresets.composedPreset(item.ctx) === 'workbench-jingwork-general')).toBe(true)
  const agent = scaffold.ctx.agents.list().find(item => scaffold.ctx.agentPresets.composedPreset(item.ctx) === 'workbench-jingwork-general')
  if (agent === undefined) throw new Error('General agent did not activate')
  expect(scaffold.ctx.agentPresets.presetForSession(agent.session)).toBe('workbench-jingwork-general')
  const skills = await scaffold.ctx.skills.list({ scope: agent })
  expect(skills.filter(skill => skill.provider === 'jingwork')).toHaveLength(84)
  expect(skills.some(skill => skill.name === 'published-demo' && skill.provider === 'jingwork-shared')).toBe(true)
  expect((await scaffold.ctx.skills.list()).filter(skill => skill.provider === 'jingwork')).toHaveLength(84)
  const tools = scaffold.ctx.tools.schemas(agent).map(tool => tool.name)
  expect(tools).toContain('mcp__jingwork-knowledge__know_read_list_databases')
  expect(tools).toContain('mcp__jingwork-knowledge__know_read_create_databases_query')
  const logo = page.locator('[data-jingwork-sidebar-logo]')
  await expect.poll(() => logo.evaluate((image: HTMLImageElement) => image.complete && image.naturalWidth > 0)).toBe(true)
  const logoBox = await logo.boundingBox()
  const sidebarBox = await page.getByRole('navigation', { name: '全局面板', exact: true }).boundingBox()
  if (logoBox === null || sidebarBox === null) throw new Error('Sidebar identity is hidden')
  expect(logoBox.x).toBeGreaterThanOrEqual(0)
  expect(logoBox.x + logoBox.width).toBeLessThanOrEqual(sidebarBox.x + sidebarBox.width)
  expect(logoBox.y).toBeLessThan(sidebarBox.y)
  expect(await logo.evaluate((image) => {
    const artwork = image.getBoundingClientRect()
    for (let parent = image.parentElement; parent !== null; parent = parent.parentElement) {
      const style = getComputedStyle(parent)
      if (style.overflowY !== 'hidden' && style.overflowY !== 'clip') continue
      const container = parent.getBoundingClientRect()
      if (artwork.top < container.top || artwork.bottom > container.bottom) return false
    }
    return true
  })).toBe(true)
  expect(await page.locator('[data-jingwork-desktop-logo]').count()).toBe(0)
  if (evidence) await page.screenshot({ path: join(evidence, 'jingwork-sidebar-logo-light.png') })
  await page.emulateMedia({ colorScheme: 'dark' })
  if (evidence) await page.screenshot({ path: join(evidence, 'jingwork-sidebar-logo-dark.png') })
  await page.emulateMedia({ colorScheme: 'light' })
  const input = page.locator('[data-composer-input]').first()
  const plus = page.getByRole('button', { name: '添加文件或调用指令', exact: true })
  await input.fill('请整理今天的会议记录')
  await plus.click()
  await page.getByText('技能', { exact: true }).click()
  const skillSearch = page.getByPlaceholder('搜索技能名称、标识或说明')
  await page.getByRole('option').filter({ hasText: 'published-demo' }).waitFor()
  if (evidence) await page.screenshot({ path: join(evidence, 'jingwork-general-skills-menu.png') })
  await page.emulateMedia({ colorScheme: 'dark' })
  await page.setViewportSize({ width: 760, height: 900 })
  await expect.poll(async () => {
    const menu = await page.getByRole('listbox', { name: '/skills 匹配项', exact: true }).boundingBox()
    const navigation = page.getByRole('navigation', { name: '全局面板', exact: true })
    const sidebar = await navigation.count() === 0 ? null : await navigation.boundingBox()
    return menu !== null && (sidebar === null || menu.x >= sidebar.x + sidebar.width)
      && menu.x + menu.width <= 760 && menu.y >= 0
  }).toBe(true)
  if (evidence) await page.screenshot({ path: join(evidence, 'jingwork-general-skills-menu-dark-narrow.png') })
  await page.emulateMedia({ colorScheme: 'light' })
  await page.setViewportSize({ width: 1280, height: 900 })
  await skillSearch.fill('会议')
  const meetingSkill = page.getByRole('option').filter({ hasText: 'meeting-note-summarizer' })
  await meetingSkill.waitFor()
  await compareOrRefreshGolden(fileURLToPath(new URL('./expected/jingwork-general-agent/skills.expected.md', import.meta.url)),
    await captureStableAria(page, '[data-composer-overlay]', scaffold.workspaceCwd), webSnapshotMode())
  await meetingSkill.click()
  await expect.poll(() => input.innerText()).toBe('/meeting-note-summarizer 请整理今天的会议记录')
  await input.fill('请介绍产品')
  await plus.click()
  await page.getByText('知识库', { exact: true }).click()
  const knowledgeSearch = page.getByPlaceholder('搜索知识库名称或说明')
  const base = page.getByRole('option').filter({ hasText: '竞网产品知识库' })
  await base.waitFor()
  if (evidence) await page.screenshot({ path: join(evidence, 'jingwork-general-knowledge-menu.png') })
  await compareOrRefreshGolden(fileURLToPath(new URL('./expected/jingwork-general-agent/knowledge.expected.md', import.meta.url)),
    await captureStableAria(page, '[data-composer-overlay]', scaffold.workspaceCwd), webSnapshotMode())
  await knowledgeSearch.fill('无权访问的知识库')
  await page.getByText('没有匹配的结果', { exact: true }).waitFor()
  await knowledgeSearch.fill('产品')
  await base.click()
  await expect.poll(() => input.innerText()).toBe('请检索知识库「竞网产品知识库」（ID：company-products）：请介绍产品')
  knowledgeFailures = 1
  await plus.click()
  await page.getByText('知识库', { exact: true }).click()
  await page.getByText('知识库列表读取失败，请检查登录状态、网络和访问权限后重试', { exact: true }).waitFor()
  await page.getByRole('button', { name: '重试', exact: true }).click()
  await base.waitFor()
  await knowledgeSearch.press('Escape')
  knowledgeEmpty = true
  await plus.click()
  await page.getByText('知识库', { exact: true }).click()
  await page.getByText('当前账号暂无可访问的知识库', { exact: true }).waitFor()
  await page.getByPlaceholder('搜索知识库名称或说明').press('Escape')
  const settled = scaffold.whenTurnSettled()
  const [prompt] = fixtureUserPrompts(await readFile(join(scenario, 'session.v4.jsonl'), 'utf8'))
  if (prompt === undefined) throw new Error('General agent fixture has no user task')
  await input.fill(prompt)
  expect(await input.innerText()).toBe(prompt)
  await input.press('Enter')
  expect(await settled).toBe(agent.id)
  await page.getByText('共享技能已加载，可按任务需要读取配套参考资料。', { exact: true }).waitFor()
  const log = rawSessionLog(agent.session)
  const results = parseSessionLog(log).filter(event => event.type === 'tool/result')
  expect(results).toHaveLength(2)
  expect(results.every(event => !event.data.message.isError)).toBe(true)
  expect(log).toContain('Read references/example.txt before completing the task.')
  expect(log).toContain('"kind":"skill-catalog"')
  expect(log).toContain('meeting-note-summarizer')
  if (webSnapshotMode() === 'refresh') await recordFixture(scaffold, agent.id, join(scenario, 'session.v4.jsonl'))
  await page.getByRole('button', { name: '助理', exact: true }).click()
  await page.getByRole('tab', { name: '内置智能体', exact: true }).click()
  const assistant = page.locator('article').filter({ has: page.getByRole('heading', { name: '通用助理', exact: true }) })
  await assistant.getByRole('button', { name: '开始对话', exact: true }).click()
  await page.getByRole('button', { name: '通用助理', exact: true }).waitFor()
  await input.fill('保留我的草稿')
  await plus.click()
  await page.getByText('技能', { exact: true }).click()
  await page.getByRole('option').filter({ hasText: 'published-demo' }).waitFor()
  await skillSearch.fill('会议')
  await meetingSkill.click()
  await expect.poll(() => input.innerText()).toBe('/meeting-note-summarizer 保留我的草稿')
  const personal = scaffold.ctx.agents.list().find(item => scaffold.ctx.agentPresets.composedPreset(item.ctx) === 'workbench-assistant')
  if (personal === undefined) throw new Error('Personal Agent did not activate')
  expect((await scaffold.ctx.skills.list({ scope: personal })).filter(skill => skill.provider === 'jingwork')).toHaveLength(84)
  expect((await scaffold.ctx.skills.get('published-demo', { scope: personal }))?.content).toContain('Read references/example.txt')
  expect(scaffold.ctx.tools.schemas(personal).some(tool => tool.name === 'skill')).toBe(true)
  const invoked = await executeToolFixture(scaffold.ctx, {
    signal: new AbortController().signal, callId: brandString<ToolCallId>('personal-shared-skill'),
    name: 'skill', arguments: { name: 'published-demo' }, agent: personal,
  })
  expect(invoked.isError).toBe(false)
  expect(JSON.stringify(invoked.content)).toContain('Read references/example.txt')
  await input.fill('/skills')
  await input.press('Enter')
  await skillSearch.fill('会议')
  await meetingSkill.waitFor()
  if (evidence) await page.screenshot({ path: join(evidence, 'all-agent-skills-slash.png') })
  await input.press('Escape')
})
