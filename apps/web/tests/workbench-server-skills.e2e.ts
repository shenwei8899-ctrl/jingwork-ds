/** The shipped workbench installs approved skills through its native enterprise commands. */
import { mkdir, readFile } from 'node:fs/promises'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { chromium } from 'playwright'
import { expect, it, onTestFinished } from 'vitest'
import { captureStableAria, compareOrRefreshGolden, launchWebScaffold, webSnapshotMode } from './scaffold.ts'
import { ZH_BROWSER_LOCALE, newEnglishPage } from './support.ts'
import type { WorkbenchSkill } from '../../../packages/client/ui-workbench/src/types.ts'

it('separates approved server skills from saved local skills and retries submission', async () => {
  const scaffold = await launchWebScaffold({})
  onTestFinished(() => scaffold.close())
  const browser = await chromium.launch()
  onTestFinished(() => browser.close())
  const page = await browser.newPage({ viewport: { width: 1440, height: 1000 }, locale: ZH_BROWSER_LOCALE })
  const skill = { slug: 'meeting-summary', name: '会议纪要与行动项整理', description: '整理会议记录，提取责任人和待办事项。', content: 'Summarize supplied notes and extract action items.' }
  const submissions: typeof skill[] = []
  let submitAvailable = false
  await page.exposeFunction('testSkillCatalog', () => [{ id: 'approved-version', ...skill }])
  await page.exposeFunction('testSkillDownload', (id: string) => {
    if (id !== 'approved-version') throw new Error('Skill is unavailable')
    return skill
  })
  await page.exposeFunction('testSkillSubmit', (value: typeof skill) => {
    if (!submitAvailable) throw new Error('Submission service unavailable')
    submissions.push(value)
    return 'pending'
  })
  await page.addInitScript(() => {
    const port = window as typeof window & {
      testSkillCatalog: () => Promise<{ id: string; slug: string; name: string; description: string }[]>
      testSkillDownload: (id: string) => Promise<{ slug: string; name: string; description: string; content: string }>
      testSkillSubmit: (value: { slug: string; name: string; description: string; content: string }) => Promise<string>
    }
    Object.defineProperty(window, 'dshJingwork', { value: {
      agents: async () => [], knowledgeBases: async () => [],
      skills: () => port.testSkillCatalog(),
      downloadSkill: (id: string) => port.testSkillDownload(id),
      submitSkill: (value: { slug: string; name: string; description: string; content: string }) => port.testSkillSubmit(value),
    } })
  })
  await page.goto(scaffold.authenticatedUrl, { waitUntil: 'load' })
  await page.getByRole('button', { name: '专家·技能·连接器', exact: true }).click()
  await page.getByRole('button', { name: '技能', exact: true }).click()
  const server = page.getByRole('region', { name: '服务器技能', exact: true })
  const local = page.getByRole('region', { name: '本地技能', exact: true })
  await server.getByRole('heading', { name: skill.name, exact: true }).waitFor()
  await compareOrRefreshGolden(
    fileURLToPath(new URL('./expected/workbench-skills/server-list.expected.md', import.meta.url)),
    await captureStableAria(page, 'section[aria-label="服务器技能"]', scaffold.workspaceCwd),
    webSnapshotMode(),
  )
  await server.getByRole('button', { name: '安装到本地', exact: true }).click()
  await local.getByRole('heading', { name: skill.name, exact: true }).waitFor()
  expect(await server.getByRole('button', { name: '本地已有同名技能', exact: true }).isDisabled()).toBe(true)
  await local.getByRole('button', { name: '提交审核', exact: true }).click()
  await page.getByText('提交审核失败，本地内容已保存，可在本地技能列表重试', { exact: true }).first().waitFor()
  await local.getByRole('heading', { name: skill.name, exact: true }).waitFor()
  submitAvailable = true
  await local.getByRole('button', { name: '提交审核', exact: true }).click()
  await page.getByText('已提交后台审核，审核通过后可在服务器列表中安装', { exact: true }).waitFor()
  expect(submissions).toEqual([skill])
  const evidence = process.env.DSH_UI_EVIDENCE_DIR
  if (evidence) {
    await mkdir(evidence, { recursive: true })
    await page.getByRole('textbox', { name: '搜索名称、描述或文件', exact: true }).fill('会议纪要')
    await page.screenshot({ path: join(evidence, 'client-skills-light.png'), fullPage: true })
    await page.emulateMedia({ colorScheme: 'dark' })
    await page.screenshot({ path: join(evidence, 'client-skills-dark.png'), fullPage: true })
    await page.getByRole('button', { name: '收起侧边栏', exact: true }).click()
    await page.setViewportSize({ width: 390, height: 844 })
    await page.screenshot({ path: join(evidence, 'client-skills-narrow.png'), fullPage: true })
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
  }
})

it('selects an approved shared package in the agent draft and saves resources only on confirmation', async () => {
  const scaffold = await launchWebScaffold({})
  onTestFinished(() => scaffold.close())
  const browser = await chromium.launch()
  onTestFinished(() => browser.close())
  const page = await newEnglishPage(browser)
  const skill: WorkbenchSkill = {
    slug: 'team-notes', name: 'Shared meeting notes', description: 'Summarize conclusions, owners and due dates for the whole team.',
    content: 'Read references/example.md before writing the summary.',
    package: { frontmatter: 'name: team-notes\ndescription: Summarize meeting notes', files: [
      { path: 'references/example.md', data: Buffer.from('Preserve action items and owners.').toString('base64') },
      { path: 'assets/data.bin', data: 'AP8qAQ==' },
    ] },
  }
  let catalogAvailable = false
  let downloadable = false
  let mismatchedSlug = false
  const submissions: WorkbenchSkill[] = []
  await page.exposeFunction('sharedCatalog', () => {
    if (!catalogAvailable) throw new Error('Catalog unavailable')
    return [{ id: 'approved-package', slug: skill.slug, name: skill.name, description: skill.description }]
  })
  await page.exposeFunction('sharedDownload', (id: string) => {
    if (!downloadable || id !== 'approved-package') throw new Error('Version is no longer approved')
    return mismatchedSlug ? { ...skill, slug: 'unexpected-package' } : skill
  })
  await page.exposeFunction('sharedSubmit', (value: WorkbenchSkill) => { submissions.push(value); return 'pending' })
  await page.addInitScript(() => {
    const port = window as typeof window & {
      sharedCatalog: () => Promise<{ id: string; slug: string; name: string; description: string }[]>
      sharedDownload: (id: string) => Promise<WorkbenchSkill>
      sharedSubmit: (skill: WorkbenchSkill) => Promise<string>
    }
    Object.defineProperty(window, 'dshJingwork', { value: {
      agents: async () => [], knowledgeBases: async () => [],
      skills: () => port.sharedCatalog(), downloadSkill: (id: string) => port.sharedDownload(id),
      submitSkill: (value: WorkbenchSkill) => port.sharedSubmit(value),
    } })
  })
  await page.goto(scaffold.authenticatedUrl, { waitUntil: 'load' })
  await page.getByRole('button', { name: 'Assistants', exact: true }).click()
  const openDraft = async () => {
    await page.getByRole('button', { name: 'New agent', exact: true }).click()
    const editor = page.getByRole('region', { name: 'New agent', exact: true })
    await editor.getByLabel('Name', { exact: true }).fill('Shared skill consumer')
    await editor.getByRole('button', { name: 'Next', exact: true }).click()
    await editor.getByLabel('Role and instructions', { exact: true }).fill('Use the selected team skill.')
    await editor.getByRole('button', { name: 'Skills', exact: true }).click()
    return editor
  }
  let editor = await openDraft()
  let shared = editor.getByRole('region', { name: 'User-shared skills', exact: true })
  await shared.getByRole('alert').waitFor()
  expect(await editor.getByRole('region', { name: 'Built-in and local skills', exact: true }).isVisible()).toBe(true)
  catalogAvailable = true
  await shared.getByRole('button', { name: 'Refresh', exact: true }).click()
  let choice = shared.getByRole('checkbox', { name: `${skill.name} ${skill.description}`, exact: true })
  await choice.waitFor()
  expect(await choice.isChecked()).toBe(false)
  await choice.click()
  await editor.getByRole('alert').filter({ hasText: 'Could not select this skill' }).waitFor()
  expect(await choice.isChecked()).toBe(false)
  expect(await scaffold.ctx.skills.get(skill.slug)).toBeUndefined()
  downloadable = true
  mismatchedSlug = true
  await choice.click()
  await editor.getByRole('alert').filter({ hasText: 'Could not select this skill' }).waitFor()
  await expect.poll(() => choice.isEnabled()).toBe(true)
  expect(await choice.isChecked()).toBe(false)
  expect(await scaffold.ctx.skills.get('unexpected-package')).toBeUndefined()
  mismatchedSlug = false
  await choice.click()
  await expect.poll(() => choice.isChecked()).toBe(true)
  expect(await scaffold.ctx.skills.get(skill.slug)).toBeUndefined()
  await editor.getByRole('button', { name: 'Cancel', exact: true }).click()
  expect(await scaffold.ctx.skills.get(skill.slug)).toBeUndefined()

  editor = await openDraft()
  shared = editor.getByRole('region', { name: 'User-shared skills', exact: true })
  choice = shared.getByRole('checkbox', { name: `${skill.name} ${skill.description}`, exact: true })
  await choice.click()
  await expect.poll(() => choice.isChecked()).toBe(true)
  await compareOrRefreshGolden(
    fileURLToPath(new URL('./expected/workbench-skills/assistant-shared.expected.md', import.meta.url)),
    await captureStableAria(page, 'section[aria-label="User-shared skills"]', scaffold.workspaceCwd), webSnapshotMode(),
  )
  const evidence = process.env.DSH_UI_EVIDENCE_DIR
  if (evidence) {
    await mkdir(evidence, { recursive: true })
    await page.screenshot({ path: join(evidence, 'assistant-shared-light.png'), fullPage: true })
    await page.emulateMedia({ colorScheme: 'dark' })
    await page.screenshot({ path: join(evidence, 'assistant-shared-dark.png'), fullPage: true })
    await page.getByRole('button', { name: 'Collapse sidebar', exact: true }).click()
    await page.setViewportSize({ width: 390, height: 844 })
    await page.screenshot({ path: join(evidence, 'assistant-shared-narrow.png'), fullPage: true })
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
    await page.setViewportSize({ width: 1440, height: 1000 })
    await page.emulateMedia({ colorScheme: 'light' })
  }
  await editor.getByRole('button', { name: 'Review', exact: true }).click()
  await editor.getByRole('button', { name: 'Create agent', exact: true }).click()
  await editor.waitFor({ state: 'hidden' })
  const loaded = await scaffold.ctx.skills.get(skill.slug)
  if (loaded?.resourceBase?.kind !== 'directory') throw new Error('Shared package resources were not saved')
  expect(await readFile(join(loaded.resourceBase.path, 'references/example.md'), 'utf8')).toBe('Preserve action items and owners.')
  expect(await readFile(join(loaded.resourceBase.path, 'assets/data.bin'))).toEqual(Buffer.from([0, 255, 42, 1]))
  expect(submissions).toEqual([])
  await page.reload()
  await page.getByRole('button', { name: 'Assistants', exact: true }).click()
  await page.getByRole('tab', { name: 'My agents', exact: true }).click()
  const card = page.locator('article').filter({ has: page.getByRole('heading', { name: 'Shared skill consumer', exact: true }) })
  await card.getByRole('button', { name: 'Edit', exact: true }).click()
  editor = page.getByRole('region', { name: 'Edit agent', exact: true })
  await editor.getByRole('button', { name: 'Skills', exact: true }).click()
  shared = editor.getByRole('region', { name: 'User-shared skills', exact: true })
  expect(await shared.getByRole('checkbox').isDisabled()).toBe(true)
  const local = editor.getByRole('region', { name: 'Built-in and local skills', exact: true })
  expect(await local.getByRole('checkbox', { name: `${skill.name} ${skill.description}`, exact: true }).isChecked()).toBe(true)
})
