/** Jingwork library discovery and installation through the shipped Web profile and real Settings. */
import { readFile, readdir } from 'node:fs/promises'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { chromium } from 'playwright'
import { expect, it, onTestFinished } from 'vitest'
import type {} from '@deepseek-ai/dsh-skill'
import { captureStableAria, compareOrRefreshGolden, launchWebScaffold, webSnapshotMode, watchConsole } from './scaffold.ts'
import { ZH_BROWSER_LOCALE } from './support.ts'

it('classifies 84 Jingwork skills and installs complete local packages without overwriting them', async () => {
  const scaffold = await launchWebScaffold({
    extraOverlayPath: fileURLToPath(new URL('./pin-browse-picker.overlay.yml', import.meta.url)),
  })
  onTestFinished(() => scaffold.close())
  const browser = await chromium.launch()
  onTestFinished(() => browser.close())
  const page = await browser.newPage({ viewport: { width: 1440, height: 1000 }, locale: ZH_BROWSER_LOCALE, timezoneId: 'Asia/Shanghai' })
  const tripwire = watchConsole(page)
  await page.goto(scaffold.authenticatedUrl, { waitUntil: 'load' })
  await page.getByRole('button', { name: '专家·技能·连接器', exact: true }).click()
  await page.getByRole('button', { name: '技能', exact: true }).click()
  const libraries = page.getByRole('group', { name: '技能库', exact: true })
  await libraries.getByRole('button', { name: /^竞网技能库/ }).click()
  const library = page.getByRole('region', { name: '竞网技能库', exact: true })
  const categories = library.getByRole('group', { name: '技能类型', exact: true })
  expect(await library.locator('article').count()).toBe(84)
  expect(await categories.getByRole('button').count()).toBe(12)
  await categories.getByRole('button', { name: /^高德商户业务/ }).click()
  expect(await library.locator('article').count()).toBe(8)
  expect(await library.locator('article').first().evaluate(element => element.getBoundingClientRect().height)).toBeLessThan(320)
  await page.emulateMedia({ colorScheme: 'dark' })
  await page.emulateMedia({ colorScheme: 'light' })
  const search = page.getByRole('textbox', { name: '搜索名称、描述或文件', exact: true })
  await search.fill('dental-custom-proposal')
  const dental = library.locator('article[data-jingwork-skill="dental-custom-proposal-skill"]')
  await dental.getByRole('button', { name: '查看说明', exact: true }).click()
  const details = page.getByRole('dialog', { name: '技能说明', exact: true })
  expect(await details.innerText()).toContain('口腔')
  await details.press('Escape')
  await details.waitFor({ state: 'hidden' })
  await compareOrRefreshGolden(
    fileURLToPath(new URL('./expected/jingwork-skills/dental.expected.md', import.meta.url)),
    await captureStableAria(page, 'section[aria-label="竞网技能库"]', scaffold.workspaceCwd), webSnapshotMode(),
  )
  await dental.getByRole('button', { name: '安装到本地', exact: true }).click()
  await dental.getByRole('button', { name: '已安装', exact: true }).waitFor({ timeout: 90000 })
  expect(await dental.getByRole('button', { name: '已安装', exact: true }).isDisabled()).toBe(true)
  const loaded = await scaffold.ctx.skills.get('dental-custom-proposal-skill')
  if (loaded?.resourceBase?.kind !== 'directory') throw new Error('Missing complete installed resource directory')
  // A real bundled presentation verifies binary transport and Host materialization beyond upload limits.
  const files = await readdir(loaded.resourceBase.path, { recursive: true })
  const presentation = files.find(path => path.endsWith('.pptx'))
  expect(presentation).toBeDefined()
  if (presentation === undefined) throw new Error('Missing bundled presentation')
  expect((await readFile(join(loaded.resourceBase.path, presentation))).byteLength).toBeGreaterThan(1000000)
  await search.fill('')
  await categories.getByRole('button', { name: /^全部/ }).click()
  await search.fill('weather')
  const weather = library.locator('article[data-jingwork-skill="weather"]')
  await page.route('**/assets/jingwork-skills/weather-*.zip', route => route.abort())
  await weather.getByRole('button', { name: '安装到本地', exact: true }).click()
  await library.getByRole('alert').waitFor()
  expect(await weather.getByRole('button', { name: '安装到本地', exact: true }).isEnabled()).toBe(true)
  await page.unroute('**/assets/jingwork-skills/weather-*.zip')
  await weather.getByRole('button', { name: '安装到本地', exact: true }).click()
  await weather.getByRole('button', { name: '已安装', exact: true }).waitFor()
  await page.reload()
  await page.getByRole('button', { name: '专家·技能·连接器', exact: true }).click()
  await page.getByRole('button', { name: '技能', exact: true }).click()
  await libraries.getByRole('button', { name: /^竞网技能库/ }).click()
  expect(await library.locator('article[data-jingwork-skill="weather"]').getByRole('button', { name: '已安装', exact: true }).isDisabled()).toBe(true)
  await categories.getByRole('button', { name: /^GEO 优化/ }).click()
  await page.getByRole('button', { name: '收起侧边栏', exact: true }).click()
  await page.setViewportSize({ width: 390, height: 844 })
  await search.fill('geo-intent-training-word-expansion')
  await library.getByRole('heading', { name: 'GEO 搜索意图训练词拓展', exact: true }).scrollIntoViewIfNeeded()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
  await library.locator('article').first().getByRole('button', { name: '查看说明', exact: true }).click()
  await details.waitFor()
  const bounds = await details.boundingBox()
  expect(bounds?.x).toBeGreaterThanOrEqual(0)
  expect((bounds?.x ?? 0) + (bounds?.width ?? 0)).toBeLessThanOrEqual(390)
  expect(tripwire.pageErrors).toEqual([])
})
