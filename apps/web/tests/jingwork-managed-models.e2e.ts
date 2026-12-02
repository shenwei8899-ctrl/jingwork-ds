/** Administrator-supplied model configuration stays view-only in assembled settings. */
import { mkdir, readFile } from 'node:fs/promises'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { chromium } from 'playwright'
import { expect, it, onTestFinished } from 'vitest'
import { connectDesktopWelcome } from '../../desktop/src/welcome-backend.ts'
import { captureStableAria, compareOrRefreshGolden, launchWebScaffold, webSnapshotMode } from './scaffold.ts'
import { openSettings } from './support.ts'

it('shows managed models without exposing provider or model writes', async () => {
  const scaffold = await launchWebScaffold()
  onTestFinished(() => scaffold.close())
  const browser = await chromium.launch()
  onTestFinished(() => browser.close())
  const catalog = { models: [{ id: 'company:chat', name: '企业模型', provider: 'company',
    contextWindow: 262144, maxTokens: 131072, reasoningEfforts: { max: 'max' } }], defaultModel: 'company:chat' }
  const context = await browser.newContext({ viewport: { width: 1440, height: 1000 }, locale: 'zh-CN' })
  await context.addInitScript((catalog) => {
    Object.defineProperty(window, 'dshJingwork', { value: {
      name: async () => '测试用户', subscribe: () => () => {}, signOut: async () => {}, openUserKeys: async () => {},
      agents: async () => [], knowledgeBases: async () => [], skills: async () => [],
      models: async () => ({ ...catalog, selectedModel: catalog.defaultModel }),
      setModel: async () => {},
    } })
  }, catalog)
  const page = await context.newPage()
  await page.goto(scaffold.authenticatedUrl, { waitUntil: 'load' })
  const cookie = (await context.cookies()).map(item => `${item.name}=${item.value}`).join('; ')
  const native = connectDesktopWelcome(scaffold.baseUrl, cookie)
  await native.syncModels(catalog, { baseURL: 'http://127.0.0.1:1234/v1', token: 'fixture-token' })
  await openSettings(page, 'zh')
  const dialog = page.getByRole('dialog', { name: '设置', exact: true })
  await dialog.getByRole('button', { name: '模型', exact: true }).click()
  const view = dialog.getByRole('button', { name: /^查看 小竞同学/ })
  await view.waitFor()
  const settingsPath = join(scaffold.harnessHome, 'profiles', 'scaffold', 'cordis.patch.yml')
  const before = await readFile(settingsPath, 'utf8')
  expect(await dialog.getByRole('button', { name: /^编辑 小竞同学/ }).count()).toBe(0)
  expect(await dialog.getByRole('button', { name: /^删除 小竞同学/ }).count()).toBe(0)
  await dialog.getByText('后台下发', { exact: true }).waitFor()
  await view.click()
  await dialog.getByText('后台统一配置，仅供查看；如需调整，请在企业后台修改', { exact: true }).waitFor()
  await dialog.getByText('配置详情', { exact: true }).click()
  const id = dialog.getByLabel('模型 ID 1', { exact: true })
  expect(await id.isDisabled()).toBe(true)
  expect(await id.inputValue()).toBe('company:chat')
  expect(await dialog.getByRole('button', { name: '保存', exact: true }).count()).toBe(0)
  await dialog.getByRole('button', { name: '模型选项 1', exact: true }).click()
  expect(await dialog.getByLabel('上下文窗口 1', { exact: true }).isDisabled()).toBe(true)
  await compareOrRefreshGolden(fileURLToPath(new URL('./expected/jingwork-managed-models/view.expected.md', import.meta.url)),
    await captureStableAria(page, '[role="dialog"]', scaffold.workspaceCwd), webSnapshotMode())
  const evidence = process.env.DSH_UI_EVIDENCE_DIR
  if (evidence) {
    await mkdir(evidence, { recursive: true })
    await page.screenshot({ path: join(evidence, 'managed-models.png') })
  }
  await dialog.getByRole('listitem').filter({ hasText: '后台下发' }).getByRole('button', { name: '关闭', exact: true }).click()
  expect(await readFile(settingsPath, 'utf8')).toBe(before)
})
