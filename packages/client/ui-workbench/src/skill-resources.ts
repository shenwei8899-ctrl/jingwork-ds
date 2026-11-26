/** Immutable Host cache for imported Skills; published paths survive configuration revisions. */
import { createHash } from 'node:crypto'
import { mkdir, mkdtemp, readFile, rename, rm, writeFile } from 'node:fs/promises'
import { dirname, join } from 'node:path'
import { stringify } from 'yaml'
import { HarnessError } from '@deepseek-ai/dsh-error'
import { skillResourceBytes, validateSkillPackage } from './skill-package.ts'
import type { WorkbenchSkillView } from './types.ts'

/** Resolve the directory for one immutable resource generation.
 * @param skill Saved Skill definition.
 * @param cacheRoot Deployment-owned Skill cache root.
 * @returns Content-addressed resource directory.
 */
export function skillPackagePath(skill: WorkbenchSkillView, cacheRoot: string): string {
  return join(cacheRoot, createHash('sha256').update(JSON.stringify(skill)).digest('hex'))
}

/** Publish a complete Skill before its resource path reaches a model.
 * @param skill Saved Skill definition.
 * @param cacheRoot Cache root; successful generations remain available to active Sessions.
 * @returns Published resource directory, or undefined for a legacy text Skill.
 * @throws HarnessError on filesystem failure; incomplete staging is removed.
 */
export async function materializeSkillPackage(skill: WorkbenchSkillView, cacheRoot: string): Promise<string | undefined> {
  const manifest = validateSkillPackage(skill)
  if (skill.package === undefined || manifest === undefined) return undefined
  const directory = skillPackagePath(skill, cacheRoot)
  const files = [
    { path: 'SKILL.md', bytes: new TextEncoder().encode(`---\n${stringify({ ...manifest.metadata, name: skill.slug, description: skill.description }).trimEnd()}\n---\n${skill.content}\n`), mode: 0o600 },
    ...skill.package.files.map(file => ({ path: file.path, bytes: skillResourceBytes(file.data), mode: file.executable ? 0o700 : 0o600 })),
  ]
  const verifyPublished = async (): Promise<boolean> => {
    for (const file of files) {
      let saved: Buffer
      try { saved = await readFile(join(directory, file.path)) } catch (cause) {
        if (cause instanceof Error && 'code' in cause && cause.code === 'ENOENT') return false
        throw cause
      }
      if (!saved.equals(file.bytes)) throw new Error('Cached skill resource differs from saved settings')
    }
    return true
  }
  try {
    if (await verifyPublished()) return directory
    await mkdir(cacheRoot, { recursive: true })
    const staging = await mkdtemp(join(cacheRoot, '.staging-'))
    try {
      for (const file of files) {
        const path = join(staging, file.path)
        await mkdir(dirname(path), { recursive: true })
        await writeFile(path, file.bytes, { flag: 'wx', mode: file.mode })
      }
      try {
        await rename(staging, directory)
      } catch (cause) {
        if (!(cause instanceof Error) || !('code' in cause) || !['EEXIST', 'ENOTEMPTY'].includes(String(cause.code))) throw cause
        if (!await verifyPublished()) throw new Error('Cached skill generation is incomplete')
      }
    } finally {
      await rm(staging, { recursive: true, force: true })
    }
    return directory
  } catch (cause) {
    throw new HarnessError('Cannot prepare Skill resources; check the configured cache directory', 'SKILL_PACKAGE_IO', { cause })
  }
}
