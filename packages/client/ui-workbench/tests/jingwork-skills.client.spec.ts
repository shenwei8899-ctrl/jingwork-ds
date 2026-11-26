/** Packaged Jingwork skills retain complete resources and remain separate from uploads. */
import { readFile } from 'node:fs/promises'
import { readdirSync } from 'node:fs'
import { join } from 'node:path'
import { strToU8, zipSync } from 'fflate'
import { describe, expect, it } from 'vitest'
import { parseBundledSkill, parseUploadedSkill } from '../src/client/skill-upload.ts'
import { jingworkSkillZh, jingworkSkillEn } from '../src/client/jingwork-skill-copy.ts'

const directory = join(import.meta.dirname, '../src/client/assets/jingwork-skills')
const archives = readdirSync(directory).filter(name => name.endsWith('.zip')).sort()
describe('Jingwork skill packages', () => {
  it.each(archives)('loads complete bundled resources from %s', async (archive) => {
    const skill = await parseBundledSkill(new Uint8Array(await readFile(join(directory, archive))))
    expect(archive).toBe(`${skill.slug}.zip`)
    expect(skill.content.length).toBeGreaterThan(0)
    expect(skill.package).toBeDefined()
    if (skill.slug === 'sales-pro') expect(skill.package?.files.some(file => file.path.endsWith('/SKILL.md'))).toBe(true)
    if (skill.slug === 'dental-custom-proposal-skill') expect(skill.package?.files.some(file => file.path.endsWith('.pptx'))).toBe(true)
  }, 90000)
  it('provides 84 uniquely named archives and Chinese display titles', () => {
    expect(archives).toHaveLength(84)
    expect(new Set(archives).size).toBe(84)
    expect(Object.keys(jingworkSkillZh)).toEqual(Object.keys(jingworkSkillEn))
    for (const [key, value] of Object.entries(jingworkSkillZh)) {
      if (key.endsWith('Name')) expect(value).toMatch(/[\u3400-\u9fff]/u)
    }
  })
  it('keeps the upload size limit while allowing bundled templates', async () => {
    const bytes = new Uint8Array(await readFile(join(directory, 'dental-custom-proposal-skill.zip')))
    await expect(parseUploadedSkill(bytes, 'dental.zip')).rejects.toMatchObject({ code: 'SKILL_UPLOAD_LIMIT' })
    await expect(parseBundledSkill(new Uint8Array([1, 2, 3]))).rejects.toMatchObject({ code: 'SKILL_UPLOAD_ARCHIVE' })
  })
  it('requires a valid UTF-8 root manifest for application-bundled packages', async () => {
    for (const [files, code] of [
      [{ 'nested/SKILL.md': strToU8('---\nname: nested\ndescription: Nested\n---\nInstructions') }, 'SKILL_UPLOAD_LAYOUT'],
      [{ 'SKILL.md': strToU8('---\nname: InvalidName\ndescription: Invalid\n---\nInstructions') }, 'SKILL_UPLOAD_METADATA'],
      [{ 'SKILL.md': new Uint8Array([255, 254]) }, 'SKILL_UPLOAD_CONTENT'],
    ] as const) {
      await expect(parseBundledSkill(zipSync(files))).rejects.toMatchObject({ code })
    }
  })
})
