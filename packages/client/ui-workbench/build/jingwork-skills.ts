/** Build the Host catalog from the same validated archives emitted by the browser bundle. */
import { readdir, readFile } from 'node:fs/promises'
import { join, posix } from 'node:path'
import { packageAssetRevision, packageAssetRevisionedPath } from '../../modules/src/assets.ts'
import { parseBundledSkill } from '../src/skill-archive.ts'
import { validateSkillPackage } from '../src/skill-package.ts'
import type { JingworkSkillEntry } from '../src/jingwork-skills.ts'

/** Read metadata without embedding Skill bodies or build-machine paths.
 * @param directory Source archive directory.
 * @returns Deterministic metadata and the content-addressed asset names the client emits.
 */
export async function readJingworkSkillCatalog(directory: string): Promise<readonly JingworkSkillEntry[]> {
  const entries: JingworkSkillEntry[] = []
  for (const filename of (await readdir(directory)).filter(name => name.endsWith('.zip')).sort()) {
    const bytes = new Uint8Array(await readFile(join(directory, filename)))
    const skill = await parseBundledSkill(bytes)
    if (filename !== `${skill.slug}.zip`) throw new Error(`Jingwork Skill archive name differs from its manifest: ${filename}`)
    entries.push({ name: skill.slug, description: skill.description,
      invocation: validateSkillPackage(skill)?.invocation ?? { modelInvocable: true, userInvocable: true },
      asset: packageAssetRevisionedPath(posix.join('jingwork-skills', filename), packageAssetRevision(bytes)) })
  }
  if (entries.length === 0) throw new Error('Jingwork Skill library must not be empty')
  return entries
}
