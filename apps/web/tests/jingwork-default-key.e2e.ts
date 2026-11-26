/** The shipped account settings render the native IAM key reader without model credentials. */
import { mkdir } from 'node:fs/promises'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { chromium } from 'playwright'
import { expect, it, onTestFinished } from 'vitest'
import { captureStableAria, compareOrRefreshGolden, launchWebScaffold, webSnapshotMode } from './scaffold.ts'

it('shows the enterprise key with explicit reveal, copy and retry in assembled settings', async () => {
  const scaffold = await launchWebScaffold()
  onTestFinished(() => scaffold.close())
  const browser = await chromium.launch()
  onTestFinished(() => browser.close())
  const context = await browser.newContext({ viewport: { width: 1000, height: 800 }, locale: 'zh-CN' })
  const page = await context.newPage()
  const key = `aimkey_${'a'.repeat(64)}`
  let available = false
  await page.exposeFunction('readFixtureKey', () => {
    if (!available) throw new Error('Fixture service unavailable')
    return key
  })
  await page.addInitScript(() => {
    const port = window as typeof window & { readFixtureKey: () => Promise<string> }
    Object.defineProperty(window, 'dshJingwork', { value: {
      name: async () => '测试用户', subscribe: () => () => {}, signOut: async () => {},
      defaultKey: () => port.readFixtureKey(), agents: async () => [], knowledgeBases: async () => [], skills: async () => [],
    } })
    Object.defineProperty(navigator, 'clipboard', { value: { writeText: async (text: string) => {
      if (!text.startsWith('aimkey_')) throw new Error('Unexpected key')
    } } })
  })
  await page.goto(scaffold.authenticatedUrl, { waitUntil: 'load' })
  await page.getByRole('button', { name: '账号菜单', exact: true }).click()
  await page.getByRole('menuitem', { name: '设置', exact: true }).click()
  const dialog = page.getByRole('dialog', { name: '设置', exact: true })
  await dialog.getByText('获取 Key 失败，请检查登录状态及权限后重试', { exact: true }).waitFor()
  available = true
  await dialog.getByRole('button', { name: '重试', exact: true }).click()
  const input = dialog.getByLabel('用户默认 Key', { exact: true })
  await input.waitFor()
  expect(await input.getAttribute('type')).toBe('password')
  await compareOrRefreshGolden(fileURLToPath(new URL('./expected/jingwork-default-key/account.expected.md', import.meta.url)),
    await captureStableAria(page, '[role="dialog"]', scaffold.workspaceCwd), webSnapshotMode())
  await dialog.getByRole('button', { name: '查看 Key', exact: true }).click()
  expect(await input.inputValue()).toBe(key)
  expect(await input.getAttribute('type')).toBe('text')
  await dialog.getByRole('button', { name: '复制 Key', exact: true }).click()
  await dialog.getByText('Key 已复制', { exact: true }).waitFor()
  for (const theme of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: theme })
    await page.setViewportSize({ width: 620, height: 800 })
    const box = await input.boundingBox()
    expect(box !== null && box.x >= 0 && box.x + box.width <= 620).toBe(true)
    const evidence = process.env.DSH_UI_EVIDENCE_DIR
    if (evidence) {
      await mkdir(evidence, { recursive: true })
      await page.screenshot({ path: join(evidence, `jingwork-default-key-${theme}.png`) })
    }
  }
})
