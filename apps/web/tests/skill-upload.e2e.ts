/** Skill imports over the shipped profile, real Settings and browser file inputs. */
import { readFile } from 'node:fs/promises'
import { join } from 'node:path'
import { zipSync, strToU8 } from 'fflate'
import { fileURLToPath } from 'node:url'
import { chromium, type Browser } from 'playwright'
import { expect, it } from 'vitest'
import type { WorkbenchSkill } from '../../../packages/client/ui-workbench/src/types.ts'
import { captureStableAria, compareOrRefreshGolden, launchWebScaffold, webSnapshotMode } from './scaffold.ts'
import { newEnglishPage } from './support.ts'

it('validates Skill ZIPs and retains complete packages after saving and reloading', async () => {
  const scaffold = await launchWebScaffold()
  let browser: Browser | undefined
  try {
    browser = await chromium.launch()
    const page = await newEnglishPage(browser)
    const submissions: WorkbenchSkill[] = []
    await page.exposeFunction('testPackageSubmit', (skill: WorkbenchSkill) => {
      submissions.push(skill)
      return 'pending'
    })
    await page.addInitScript(() => {
      const port = window as typeof window & { testPackageSubmit: (skill: WorkbenchSkill) => Promise<string> }
      Object.defineProperty(window, 'dshJingwork', { value: {
        agents: async () => [], knowledgeBases: async () => [], skills: async () => [],
        submitSkill: (skill: WorkbenchSkill) => port.testPackageSubmit(skill),
      } })
    })
    await page.goto(scaffold.authenticatedUrl, { waitUntil: 'load' })
    await page.getByRole('button', { name: 'Assistants', exact: true }).click()
    await page.getByRole('button', { name: 'New agent', exact: true }).click()
    let editor = page.getByRole('region', { name: 'New agent', exact: true })
    await editor.getByLabel('Name', { exact: true }).fill('Skill import agent')
    await editor.getByRole('button', { name: 'Next', exact: true }).click()
    await editor.getByLabel('Role and instructions', { exact: true }).fill('Summarize the supplied reference documents.')
    await editor.getByRole('button', { name: 'Skills', exact: true }).click()
    const upload = editor.getByLabel('Upload skill package (ZIP)', { exact: true })
    expect(await upload.getAttribute('accept')).toContain('.zip')
    const requirements = editor.getByRole('region', { name: 'Upload requirements', exact: true })
    expect(await requirements.isVisible()).toBe(true)
    expect(await requirements.innerText()).toContain('1–64 lowercase letters')
    expect(await requirements.innerText()).toContain('5 MiB compressed, 20 MiB expanded')
    expect(await upload.getAttribute('aria-describedby')).toBe(await requirements.getAttribute('id'))
    await requirements.getByText('View directory and SKILL.md examples', { exact: true }).click()
    expect(await requirements.getByText('SKILL.md example', { exact: true }).isVisible()).toBe(true)
    await compareOrRefreshGolden(
      fileURLToPath(new URL('./expected/skill-upload/examples.expected.md', import.meta.url)),
      await captureStableAria(page, 'section[aria-label="Upload requirements"]', scaffold.workspaceCwd),
      webSnapshotMode(),
    )
    await requirements.getByText('View directory and SKILL.md examples', { exact: true }).click()
    await upload.setInputFiles({ name: 'notes.md', mimeType: 'text/markdown', buffer: Buffer.from('Instructions') })
    await editor.getByRole('alert').filter({ hasText: 'Upload a .zip skill package.' }).waitFor()
    await upload.setInputFiles({ name: 'missing.zip', mimeType: 'application/zip', buffer: Buffer.from(zipSync({ 'notes.md': strToU8('Instructions') })) })
    await editor.getByRole('alert').filter({ hasText: 'exactly one SKILL.md' }).waitFor()
    for (const slug of ['meeting-notes', 'customer-notes']) {
      const bytes = zipSync({
        [`${slug}/SKILL.md`]: strToU8(`---\nname: ${slug}\ndescription: Summarize notes\n---\nRead references/example.txt.`),
        [`${slug}/references/example.txt`]: strToU8('Preserve action items.'),
        [`${slug}/assets/example.bin`]: new Uint8Array([0, 255, 42]),
      })
      await upload.setInputFiles({ name: '中文技能包.zip', mimeType: 'application/zip', buffer: Buffer.from(bytes) })
      const selected = editor.getByRole('checkbox', { name: `${slug} Summarize notes`, exact: true })
      await selected.waitFor()
      expect(await selected.isChecked()).toBe(true)
    }
    await compareOrRefreshGolden(
      fileURLToPath(new URL('./expected/skill-upload/editor.expected.md', import.meta.url)),
      await captureStableAria(page, '[data-agent-editor]', scaffold.workspaceCwd),
      webSnapshotMode(),
    )
    await editor.getByRole('button', { name: 'Review', exact: true }).click()
    await editor.getByRole('button', { name: 'Create agent', exact: true }).click()
    await editor.waitFor({ state: 'hidden' })
    await expect.poll(() => submissions.length).toBe(2)
    expect(submissions.map(skill => skill.slug).sort()).toEqual(['customer-notes', 'meeting-notes'])
    for (const skill of submissions) {
      expect(skill.package?.files).toEqual(expect.arrayContaining([
        { path: 'references/example.txt', data: Buffer.from('Preserve action items.').toString('base64') },
        { path: 'assets/example.bin', data: Buffer.from([0, 255, 42]).toString('base64') },
      ]))
    }
    await page.reload()
    await page.getByRole('button', { name: 'Assistants', exact: true }).click()
    await page.getByRole('tab', { name: 'My agents', exact: true }).click()
    const card = page.locator('article').filter({ has: page.getByRole('heading', { name: 'Skill import agent', exact: true }) })
    await card.getByRole('button', { name: 'Edit', exact: true }).click()
    editor = page.getByRole('region', { name: 'Edit agent', exact: true })
    await editor.getByRole('button', { name: 'Skills', exact: true }).click()
    for (const title of ['meeting-notes Summarize notes', 'customer-notes Summarize notes']) {
      expect(await editor.getByRole('checkbox', { name: title, exact: true }).isChecked()).toBe(true)
    }
    expect(submissions).toHaveLength(2)
    const loaded = await scaffold.ctx.skills.get('meeting-notes')
    expect(loaded?.resourceBase?.kind).toBe('directory')
    if (loaded?.resourceBase?.kind !== 'directory') throw new Error('Missing imported resource directory')
    expect(await readFile(join(loaded.resourceBase.path, 'references/example.txt'), 'utf8')).toBe('Preserve action items.')
    expect(await readFile(join(loaded.resourceBase.path, 'assets/example.bin'))).toEqual(Buffer.from([0, 255, 42]))
  } finally {
    try {
      await browser?.close()
    } finally {
      await scaffold.close()
    }
  }
})
