/** Imported resources remain byte-exact and available across preset revisions. */
import { mkdtemp, readFile, readdir, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { expect, it, onTestFinished } from 'vitest'
import { materializeSkillPackage } from '../src/skill-resources.ts'
import { defaultWorkbench } from '../src/defaults.ts'
import { workbenchPresets } from '../src/presets.ts'
import type { WorkbenchSkill } from '../src/types.ts'

const skill: WorkbenchSkill = {
  slug: 'resource-skill', name: 'Resource skill', description: 'Use reference files', content: 'Read references/example.txt.',
  package: { frontmatter: 'name: resource-skill\ndescription: Use reference files\nlicense: MIT', files: [
    { path: 'references/example.txt', data: btoa('Reference text') }, { path: 'assets/sample.bin', data: 'AP8qAQ==' },
    { path: 'scripts/helper.py', data: btoa('raise RuntimeError("Import must not execute scripts")') },
  ] },
}
async function cacheRoot() {
  const root = await mkdtemp(join(tmpdir(), 'dsh-skill-resources-'))
  onTestFinished(() => rm(root, { recursive: true, force: true }))
  return root
}
it('publishes complete resources, reuses a generation and retains previous generations', async () => {
  const root = await cacheRoot()
  const paths = await Promise.all([materializeSkillPackage(skill, root), materializeSkillPackage(skill, root)])
  expect(paths[0]).toBe(paths[1])
  const path = paths[0]!
  expect(await readFile(join(path, 'references/example.txt'), 'utf8')).toBe('Reference text')
  expect(await readFile(join(path, 'assets/sample.bin'))).toEqual(Buffer.from([0, 255, 42, 1]))
  expect(await readFile(join(path, 'scripts/helper.py'), 'utf8')).toContain('Import must not execute scripts')
  expect(await readFile(join(path, 'SKILL.md'), 'utf8')).toContain('license: MIT')
  const next = await materializeSkillPackage({ ...skill, content: 'Revised instructions.' }, root)
  expect(next).not.toBe(path)
  expect(await readFile(join(path, 'SKILL.md'), 'utf8')).toContain(skill.content)
  expect((await readdir(root)).some(name => name.startsWith('.staging-'))).toBe(false)
})
it('provides a usable model-visible resource path and respects model invocation restrictions', async () => {
  const root = await cacheRoot()
  const path = (await materializeSkillPackage(skill, root))!
  const data = defaultWorkbench(); data.skills = [skill]; data.experts[0]!.skills = [skill.slug]
  const presets = workbenchPresets(data, undefined, new Map([[skill.slug, path]]))
  expect(JSON.stringify(presets[0])).toContain(path.split('\\').join('/'))
  expect(JSON.stringify(presets[0])).toContain('Read references/example.txt.')
  data.skills = [{ ...skill, package: { ...skill.package!, frontmatter: skill.package!.frontmatter + '\ndisable-model-invocation: true' } }]
  expect(JSON.stringify(workbenchPresets(data))).not.toContain(skill.content)
})
it('rejects a blocked cache and preserves existing files', async () => {
  const root = await cacheRoot()
  const file = join(root, 'blocked'); await writeFile(file, 'existing')
  await expect(materializeSkillPackage(skill, file)).rejects.toMatchObject({ code: 'SKILL_PACKAGE_IO' })
  expect(await readFile(file, 'utf8')).toBe('existing')
})
it('rejects unsafe persisted resources before publishing anything', async () => {
  const root = await cacheRoot()
  await expect(materializeSkillPackage({ ...skill, package: { ...skill.package!, files: [{ path: '../escape', data: 'YQ==' }] } }, root)).rejects.toMatchObject({ code: 'SKILL_UPLOAD_PATH' })
  expect(await readdir(root)).toEqual([])
})
