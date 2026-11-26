/** ZIP skill imports work without a manifest and survive the assistant save transaction. */
import { fileURLToPath } from 'node:url'
import { zipSync, strToU8 } from 'fflate'
import { chromium } from 'playwright'
import { expect, it, onTestFinished } from 'vitest'
import { captureStableAria, compareOrRefreshGolden, launchWebScaffold, webSnapshotMode } from './scaffold.ts'
import { newEnglishPage } from './support.ts'

it('uploads a ZIP without SKILL.md and keeps its selection after saving', async () => {
  const scaffold = await launchWebScaffold({})
  onTestFinished(() => scaffold.close())
  const browser = await chromium.launch()
  onTestFinished(() => browser.close())
  const page = await newEnglishPage(browser)
  await page.goto(scaffold.authenticatedUrl, { waitUntil: 'load' })
  await page.getByRole('button', { name: 'Assistants', exact: true }).click()
  await page.getByRole('tab', { name: 'My agents', exact: true }).click()
  await page.getByRole('button', { name: 'New agent', exact: true }).click()
  let editor = page.getByRole('region', { name: 'New agent', exact: true })
  await editor.getByLabel('Name', { exact: true }).fill('ZIP import agent')
  await editor.getByRole('button', { name: 'Model configuration', exact: true }).click()
  await editor.getByLabel('Role and instructions', { exact: true }).fill('Use the uploaded package when requested.')
  await editor.getByRole('button', { name: 'Skills', exact: true }).click()
  const upload = editor.getByLabel('Upload skill package (ZIP)', { exact: true })
  await upload.setInputFiles({ name: 'broken.zip', mimeType: 'application/zip', buffer: Buffer.from('not a ZIP') })
  await editor.getByRole('alert').waitFor()
  expect(await editor.getByRole('alert').innerText()).toContain('Cannot read the archive')
  await upload.setInputFiles({
    name: 'loose-package.zip', mimeType: 'application/zip',
    buffer: Buffer.from(zipSync({ 'documents/README.md': strToU8('# Package instructions\nSummarize supplied notes.'), 'assets/sample.bin': new Uint8Array([0, 255, 42]) })),
  })
  const imported = editor.getByRole('checkbox', { name: /loose-package/ })
  await imported.waitFor()
  expect(await imported.isChecked()).toBe(true)
  expect(await editor.getByRole('alert').count()).toBe(0)
  await compareOrRefreshGolden(
    fileURLToPath(new URL('./expected/workbench/assistant-zip-upload.expected.md', import.meta.url)),
    await captureStableAria(page, '[data-agent-editor]', scaffold.workspaceCwd), webSnapshotMode(),
  )
  await page.setViewportSize({ width: 390, height: 844 })
  await page.locator('[data-sidebar-drawer][data-sidebar-collapsed]').waitFor({ state: 'attached' })
  await page.locator('[data-shortcut-modal="sidebar"]').waitFor({ state: 'hidden' })
  await page.emulateMedia({ colorScheme: 'dark' })
  expect(await editor.evaluate(element => element.scrollWidth <= element.clientWidth)).toBe(true)
  await page.setViewportSize({ width: 1440, height: 1000 })
  await page.emulateMedia({ colorScheme: 'light' })
  await editor.getByRole('button', { name: 'Review', exact: true }).click()
  await editor.getByRole('button', { name: 'Create agent', exact: true }).click()
  await editor.waitFor({ state: 'hidden' })
  await page.reload({ waitUntil: 'load' })
  await page.getByRole('button', { name: 'Assistants', exact: true }).click()
  await page.getByRole('tab', { name: 'My agents', exact: true }).click()
  const card = page.locator('article').filter({ has: page.getByRole('heading', { name: 'ZIP import agent', exact: true }) })
  await card.getByRole('button', { name: 'Edit', exact: true }).click()
  editor = page.getByRole('region', { name: 'Edit agent', exact: true })
  await editor.getByRole('button', { name: 'Skills', exact: true }).click()
  expect(await editor.getByRole('checkbox', { name: /loose-package/ }).isChecked()).toBe(true)
})
