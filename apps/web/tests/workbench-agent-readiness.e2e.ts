/** New personal agents become usable when Host registration completes, without a manual refresh. */
import { fileURLToPath } from 'node:url'
import { chromium } from 'playwright'
import { expect, it, onTestFinished, vi } from 'vitest'
import { launchWebScaffold, captureStableAria, compareOrRefreshGolden, webSnapshotMode } from './scaffold.ts'
import { newEnglishPage, connectFreshWorkspace } from './support.ts'

it('enables Start chat after delayed registration and opens the selected agent', async () => {
  const resumed = Promise.withResolvers<undefined>()
  const scaffold = await launchWebScaffold()
  onTestFinished(async () => { resumed.resolve(undefined); await scaffold.close() })
  const browser = await chromium.launch()
  onTestFinished(() => browser.close())
  const register = scaffold.ctx.agentPresets.register.bind(scaffold.ctx.agentPresets)
  const reached = Promise.withResolvers<undefined>()
  const pause = vi.spyOn(scaffold.ctx.agentPresets, 'register').mockImplementation(async (definition) => {
    if (definition.name === 'Readiness agent') { reached.resolve(undefined); await resumed.promise }
    return register(definition)
  })
  onTestFinished(() => { resumed.resolve(undefined); pause.mockRestore() })
  const page = await newEnglishPage(browser)
  await page.goto(scaffold.authenticatedUrl, { waitUntil: 'load' })
  await connectFreshWorkspace(page, scaffold.workspaceCwd)
  await page.getByRole('button', { name: 'Assistants', exact: true }).click()
  await page.getByRole('tab', { name: 'My agents', exact: true }).click()
  await page.getByRole('button', { name: 'New agent', exact: true }).click()
  const editor = page.getByRole('region', { name: 'New agent', exact: true })
  await editor.getByLabel('Name', { exact: true }).fill('Readiness agent')
  const agentId = await editor.getByLabel('Agent ID', { exact: true }).inputValue()
  await editor.getByRole('button', { name: 'Review', exact: true }).click()
  await editor.getByRole('button', { name: 'Create agent', exact: true }).click()
  await reached.promise
  await editor.waitFor({ state: 'hidden' })
  const card = page.locator('article').filter({ has: page.getByRole('heading', { name: 'Readiness agent', exact: true }) })
  const start = card.getByRole('button', { name: 'Start chat', exact: true })
  expect(await start.isDisabled()).toBe(true)
  resumed.resolve(undefined)
  await expect.poll(() => start.isEnabled()).toBe(true)
  expect(await card.getByText('Configuring', { exact: true }).count()).toBe(0)
  await compareOrRefreshGolden(
    fileURLToPath(new URL('./expected/workbench/agent-ready.expected.md', import.meta.url)),
    await captureStableAria(page, 'article:has(h2:text-is("Readiness agent"))', scaffold.workspaceCwd, {
      replacements: [[agentId, '{{agentId}}']],
    }), webSnapshotMode(),
  )
  await start.click()
  await page.locator('[data-composer-input][contenteditable="true"]').waitFor()
  expect(await page.getByRole('button', { name: 'Readiness agent', exact: true }).isVisible()).toBe(true)
})
