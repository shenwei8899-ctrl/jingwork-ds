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
    { id: 'company:first', name: '企业通用模型', provider: 'company' },
    { id: 'company:recommended', name: '企业推荐模型', provider: 'company' },
  ], defaultModel: 'company:recommended' }
  const connection = { baseURL: 'http://127.0.0.1:1234/v1', token: 'fixture-relay-token' }
  expect(await native.syncModels(catalog, connection)).toBe('company:recommended')
  await connectFreshWorkspaceZh(page, scaffold.workspaceCwd)
  const trigger = page.getByRole('button', { name: '选择模型，当前 企业推荐模型', exact: true })
  await trigger.waitFor()
  expect(scaffold.ctx.agentDefaultModel.currentSelection()).toEqual({ provider: 'jingwork-enterprise', model: 'company:recommended' })
  await trigger.click()
  const menu = page.getByRole('menu', { name: '模型与推理等级', exact: true })
  await menu.getByRole('menuitem').first().click()
  const choices = page.getByRole('menu', { name: '模型', exact: true })
  await choices.getByRole('menuitemradio', { name: '企业推荐模型', exact: true }).waitFor()
  expect(await choices.getByRole('menuitemradio', { name: '企业推荐模型', exact: true }).getAttribute('aria-checked')).toBe('true')
  await compareOrRefreshGolden(fileURLToPath(new URL('./expected/jingwork-default-model/selected.expected.md', import.meta.url)),
    await choices.ariaSnapshot(), webSnapshotMode())
  const evidence = process.env.DSH_UI_EVIDENCE_DIR
  if (evidence) {
    await mkdir(evidence, { recursive: true })
    await page.screenshot({ path: join(evidence, 'jingwork-default-model.png') })
  }
  await choices.getByRole('menuitemradio', { name: '企业通用模型', exact: true }).click()
  await page.getByRole('button', { name: '选择模型，当前 企业通用模型', exact: true }).waitFor()
  await expect.poll(() => scaffold.ctx.agentDefaultModel.currentSelection()).toEqual({ provider: 'jingwork-enterprise', model: 'company:first' })
  expect(await native.syncModels(catalog, connection)).toBe('company:first')
  expect(scaffold.ctx.agentDefaultModel.currentSelection()).toEqual({ provider: 'jingwork-enterprise', model: 'company:first' })
  await page.reload({ waitUntil: 'load' })
  await page.getByRole('button', { name: '选择模型，当前 企业通用模型', exact: true }).waitFor()
})
