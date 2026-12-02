/** Connector credentials remain masked through the shipped Web composition. */
import { fileURLToPath } from 'node:url'
import { chromium } from 'playwright'
import { expect, it, onTestFinished } from 'vitest'
import { launchWebScaffold, captureStableAria, compareOrRefreshGolden, webSnapshotMode } from './scaffold.ts'
import { newEnglishPage } from './support.ts'

it('shows automatic masked Linker authentication and requires service Authorization', async () => {
  const scaffold = await launchWebScaffold()
  onTestFinished(() => scaffold.close())
  const browser = await chromium.launch()
  onTestFinished(() => browser.close())
  const page = await newEnglishPage(browser)
  await page.goto(scaffold.authenticatedUrl, { waitUntil: 'load' })
  await page.getByRole('button', { name: 'Experts · skills · connectors', exact: true }).click()
  await page.getByRole('button', { name: 'Connectors', exact: true }).click()
  await page.getByRole('button', { name: 'Configure connector', exact: true }).click()
  const dialog = page.getByRole('dialog', { name: 'Configure connector', exact: true })
  const authorization = dialog.getByLabel('Authorization (required)', { exact: true })
  const linker = dialog.getByLabel('X-Linker-Api-Key (user default key)', { exact: true })
  expect(await authorization.getAttribute('placeholder')).toBeNull()
  expect(await authorization.inputValue()).toBe('')
  expect(await linker.getAttribute('type')).toBe('password')
  expect(await linker.isEditable()).toBe(false)
  expect(await linker.inputValue()).toBe('••••••••')
  await compareOrRefreshGolden(
    fileURLToPath(new URL('./expected/workbench/connector-auth.expected.md', import.meta.url)),
    await captureStableAria(page, '[role="dialog"]', scaffold.workspaceCwd), webSnapshotMode(),
  )
  await dialog.getByLabel('Connector name', { exact: true }).fill('Fixture')
  await dialog.getByLabel('Connector service URL', { exact: true }).fill('https://example.com/mcp')
  await dialog.getByRole('button', { name: 'Test connection', exact: true }).click()
  await dialog.getByRole('status').getByText('Enter the Authorization key', { exact: true }).waitFor()
  await authorization.fill('fixture-authorization')
  await dialog.getByRole('button', { name: 'Test connection', exact: true }).click()
  const failure = dialog.getByRole('status')
  await failure.getByText('Connection failed. Connect to the Jingwang JW-Group intranet, check the service URL and key, then retry.', { exact: true }).waitFor()
  await compareOrRefreshGolden(
    fileURLToPath(new URL('./expected/workbench/connector-network-failure.expected.md', import.meta.url)),
    await failure.innerText(), webSnapshotMode(),
  )
  await page.setViewportSize({ width: 390, height: 844 })
  expect(await dialog.getByRole('button', { name: 'Save', exact: true }).isVisible()).toBe(true)
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
  await dialog.getByRole('button', { name: 'Cancel', exact: true }).click()
  await dialog.waitFor({ state: 'hidden' })
})
