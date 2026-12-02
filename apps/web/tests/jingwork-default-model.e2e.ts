/** Native enterprise synchronization supplies the composer's model without a selection gesture. */
import { mkdir } from 'node:fs/promises'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { chromium } from 'playwright'
import { expect, it, onTestFinished } from 'vitest'
import { connectDesktopWelcome } from '../../desktop/src/welcome-backend.ts'
import { launchWebScaffold, compareOrRefreshGolden, webSnapshotMode } from './scaffold.ts'
import { connectFreshWorkspaceZh } from './support.ts'

it('automatically selects an authorized model and retains a later manual choice', async () => {
  const scaffold = await launchWebScaffold()
  onTestFinished(() => scaffold.close())
  const browser = await chromium.launch()
  onTestFinished(() => browser.close())
  const context = await browser.newContext({ viewport: { width: 1440, height: 960 }, locale: 'zh-CN' })
  const page = await context.newPage()
  await page.goto(scaffold.authenticatedUrl, { waitUntil: 'load' })
  const cookie = (await context.cookies()).map(item => `${item.name}=${item.value}`).join('; ')
  const native = connectDesktopWelcome(scaffold.baseUrl, cookie)
  await scaffold.ctx.settings.update('agent-default-model', { provider: 'removed-provider', model: 'removed-model' })
  const catalog = { models: [
    { id: 'company:first', name: '企业通用模型', provider: 'company', reasoningEfforts: { high: 'high', low: 'low' } },
    { id: 'company:recommended', name: 'Qwen3.6(JING)', provider: 'company', reasoningEfforts: { max: 'ultra', high: 'high' } },
  ], defaultModel: 'company:recommended' }
  const connection = { baseURL: 'http://127.0.0.1:1234/v1', token: 'fixture-relay-token' }
  expect(await native.syncModels(catalog, connection)).toBe('company:recommended')
  await connectFreshWorkspaceZh(page, scaffold.workspaceCwd)
  const trigger = page.getByRole('button', { name: /^选择模型，当前/ })
  await trigger.waitFor()
  expect(await trigger.textContent()).toBe('Qwen3.6(JING)(max)')
  expect(await trigger.getAttribute('title')).toBe('Qwen3.6(JING)(max)')
  const evidence = process.env.DSH_UI_EVIDENCE_DIR
  if (evidence) await mkdir(evidence, { recursive: true })
  const originalName = catalog.models[1]!.name
  for (const { width, colorScheme, longName } of [
    { width: 1440, colorScheme: 'light', longName: false },
    { width: 390, colorScheme: 'light', longName: false },
    { width: 390, colorScheme: 'light', longName: true },
    { width: 1440, colorScheme: 'dark', longName: true },
  ] as const) {
    await page.setViewportSize({ width, height: 960 })
    await page.emulateMedia({ colorScheme })
    await expect.poll(() => page.locator('body').evaluate(element => element.hasAttribute('data-ds-dark-theme'))).toBe(colorScheme === 'dark')
    const name = longName ? `${originalName} Enterprise research and reasoning model with extended context` : originalName
    await native.syncModels({ ...catalog, models: catalog.models.map(model => model.id === 'company:recommended' ? { ...model, name } : model) }, connection)
    await expect.poll(() => trigger.textContent()).toBe(`${name}(max)`)
    const layout = await trigger.evaluate((button) => {
      const name = button.querySelector('[data-model-id]')!
      const effort = [...button.querySelectorAll('span')].find(element => element.textContent === '(max)')!
      const rect = button.getBoundingClientRect()
      const effortRect = effort.getBoundingClientRect()
      return { visible: getComputedStyle(name).display !== 'none' && name.getBoundingClientRect().width > 0,
        effortFits: effortRect.left >= rect.left && effortRect.right <= rect.right,
        inside: rect.left >= 0 && rect.right <= innerWidth,
        overflow: document.documentElement.scrollWidth > innerWidth }
    })
    expect(layout).toEqual({ visible: true, effortFits: true, inside: true, overflow: false })
    if (evidence) await page.screenshot({ path: join(evidence, `model-${width}-${colorScheme}${longName ? '-long' : ''}.png`) })
  }
  await page.emulateMedia({ colorScheme: 'light' })
  await native.syncModels(catalog, connection)
  await page.setViewportSize({ width: 1440, height: 960 })
  await expect.poll(() => trigger.textContent()).toBe('Qwen3.6(JING)(max)')
  await compareOrRefreshGolden(fileURLToPath(new URL('./expected/jingwork-default-model/trigger.expected.md', import.meta.url)),
    await trigger.ariaSnapshot(), webSnapshotMode())
  expect(scaffold.ctx.agentDefaultModel.currentSelection()).toEqual({ provider: 'jingwork-enterprise', model: 'company:recommended' })
  await trigger.click()
  const menu = page.getByRole('menu', { name: '模型与推理等级', exact: true })
  expect(await menu.getByRole('menuitem', { name: /推理等级/ }).textContent()).toContain('Max')
  await menu.getByRole('menuitem', { name: /推理等级/ }).click()
  expect(await page.getByRole('menuitemradio', { name: 'Max', exact: true }).getAttribute('aria-checked')).toBe('true')
  await compareOrRefreshGolden(fileURLToPath(new URL('./expected/jingwork-default-model/effort.expected.md', import.meta.url)),
    await menu.ariaSnapshot(), webSnapshotMode())
  const prepared = await scaffold.ctx.llm.prepareCall({ provider: 'jingwork-enterprise', model: 'company:recommended' })
  expect(prepared.config.reasoningEffort).toBe('max')
  expect(prepared.adapterDefaults.reasoningEffort).toBe(true)
  if (evidence) {
    await mkdir(evidence, { recursive: true })
    await page.screenshot({ path: join(evidence, 'jingwork-default-effort.png') })
  }
  await page.keyboard.press('Escape')
  await menu.getByRole('menuitem').first().click()
  const choices = page.getByRole('menu', { name: '模型', exact: true })
  await choices.getByRole('menuitemradio', { name: 'Qwen3.6(JING)', exact: true }).waitFor()
  expect(await choices.getByRole('menuitemradio', { name: 'Qwen3.6(JING)', exact: true }).getAttribute('aria-checked')).toBe('true')
  await compareOrRefreshGolden(fileURLToPath(new URL('./expected/jingwork-default-model/selected.expected.md', import.meta.url)),
    await choices.ariaSnapshot(), webSnapshotMode())

  await choices.getByRole('menuitemradio', { name: '企业通用模型', exact: true }).click()
  await page.getByRole('button', { name: '选择模型，当前 企业通用模型，推理等级 High', exact: true }).waitFor()
  await expect.poll(() => scaffold.ctx.agentDefaultModel.currentSelection()).toEqual({ provider: 'jingwork-enterprise', model: 'company:first' })
  await page.getByRole('button', { name: '选择模型，当前 企业通用模型，推理等级 High', exact: true }).click()
  await menu.getByRole('menuitem', { name: /推理等级/ }).click()
  await page.getByRole('menuitemradio', { name: 'Low', exact: true }).click()
  await expect.poll(() => scaffold.ctx.agentDefaultModel.currentSelection().reasoningEffort).toBe('low')
  expect(await native.syncModels(catalog, connection)).toBe('company:first')
  expect(scaffold.ctx.agentDefaultModel.currentSelection()).toEqual({ provider: 'jingwork-enterprise', model: 'company:first', reasoningEffort: 'low' })
  await page.reload({ waitUntil: 'load' })
  await page.getByRole('button', { name: '选择模型，当前 企业通用模型，推理等级 Low', exact: true }).waitFor()
})
