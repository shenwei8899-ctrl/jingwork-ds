/** Application-wide Jingwork libraries with lazy, validated resource loading. */
import { readFile } from 'node:fs/promises'
import type { Context } from '@deepseek-ai/cordis'
import z from '@deepseek-ai/schemastery'
import { z as json } from 'zod'
import type {} from '@deepseek-ai/dsh-agent'
import { BUNDLED_SKILL_RANK, type SkillProvider } from '@deepseek-ai/dsh-skill'
import { HarnessError } from '@deepseek-ai/dsh-error'
import { parseBundledSkill } from './skill-archive.ts'
import { parseSkillManifest, validateSkillPackage, workbenchSkillSchema } from './skill-package.ts'
import { materializeSkillPackage } from './skill-resources.ts'
import type { WorkbenchSkill } from './types.ts'

/** Metadata compiled from the same archives the application Skill library displays. */
export interface JingworkSkillEntry {
  /** Exact invocation name. */
  name: string
  /** Routing description without instruction bodies. */
  description: string
  /** Published archive path relative to the package asset directory. */
  asset: string
  /** Manifest-owned invocation permissions. */
  invocation: { modelInvocable: boolean; userInvocable: boolean }
}

declare const __DSH_JINGWORK_SKILLS__: readonly JingworkSkillEntry[]

/** Create an application library whose resources are unpacked only when invoked.
 * @param catalog Validated application metadata.
 * @param assets Root of the packaged archives.
 * @param cacheRoot Account-owned resource cache.
 * @param lifetime Provider registration cancellation.
 * @returns A scope-registerable Skill provider.
 */
export function bundledJingworkSkills(
  catalog: readonly JingworkSkillEntry[], assets: URL, cacheRoot: string, lifetime: AbortSignal,
): SkillProvider {
  const summaries = catalog.map(entry => ({ name: entry.name, description: entry.description, invocation: entry.invocation,
    provider: 'jingwork', source: 'bundled', rank: BUNDLED_SKILL_RANK, locator: entry.asset }))
  return {
    name: 'jingwork',
    list: () => Promise.resolve(summaries),
    get: async (candidate, options) => {
      const entry = catalog.find(item => item.name === candidate.name)
      if (entry === undefined) return undefined
      const signal = AbortSignal.any([lifetime, ...(options.signal === undefined ? [] : [options.signal])])
      signal.throwIfAborted()
      const skill = await parseBundledSkill(new Uint8Array(await readFile(new URL(entry.asset, assets), { signal })))
      if (skill.slug !== entry.name) throw new HarnessError('Jingwork Skill archive identity does not match its catalog.', 'JINGWORK_SKILL_INVALID')
      signal.throwIfAborted()
      const path = await materializeSkillPackage(skill, cacheRoot)
      signal.throwIfAborted()
      return { name: entry.name, description: skill.description, invocation: entry.invocation,
        provider: 'jingwork', source: 'bundled', content: skill.content,
        ...(path === undefined ? {} : { resourceBase: { kind: 'directory', path } }) }
    },
  }
}

/** Private native relay settings for approved enterprise Skill discovery. */
export interface SharedSkillRelay {
  /** Private loopback address supplied by Desktop. */
  url: string
  /** Process-owned authorization token. */
  token: string
  /** Request timeout owned by the deployment. */
  timeoutMs: number
}

/** Create a provider that rechecks publication whenever a Skill is loaded.
 * @param relay Account-bound private relay.
 * @param cacheRoot Account-owned resource cache.
 * @param lifetime Provider registration cancellation.
 * @returns Published server metadata and lazy complete-package loading.
 */
export function sharedJingworkSkills(relay: SharedSkillRelay, cacheRoot: string, lifetime: AbortSignal): SkillProvider {
  const endpoint = new URL(relay.url)
  if (endpoint.protocol !== 'http:' || endpoint.hostname !== '127.0.0.1' || endpoint.username || endpoint.password) {
    throw new HarnessError('Enterprise Skill relay requires loopback HTTP.', 'JINGWORK_SKILL_RELAY_INVALID')
  }
  const request = async (path: string, signal?: AbortSignal): Promise<unknown> => {
    const response = await fetch(new URL(path, endpoint), {
      headers: { Authorization: `Bearer ${relay.token}` }, redirect: 'error', cache: 'no-store',
      signal: AbortSignal.any([lifetime, AbortSignal.timeout(relay.timeoutMs), ...(signal === undefined ? [] : [signal])]),
    })
    if (!response.ok) throw new HarnessError('Enterprise Skills are unavailable. Check sign-in and publication, then retry.', 'JINGWORK_SKILL_UNAVAILABLE')
    return response.json()
  }
  return {
    name: 'jingwork-shared',
    list: async (options) => {
      const rows = json.array(json.object({ id: json.string().min(1).max(80), slug: json.string().regex(/^[a-z0-9]+(?:-[a-z0-9]+)*$/),
        description: json.string(), name: json.string(), frontmatter: json.string().max(16384).optional() })).parse(await request('/skills', options.signal))
      return rows.map((row) => {
        const manifest = row.frontmatter === undefined ? undefined : parseSkillManifest(`---\n${row.frontmatter}\n---\nCatalog metadata`)
        if (manifest !== undefined && manifest.name !== row.slug) throw new HarnessError('Enterprise Skill metadata identity changed.', 'JINGWORK_SKILL_INVALID')
        return { name: row.slug, description: row.description,
          invocation: manifest?.invocation ?? { modelInvocable: true, userInvocable: true },
          provider: 'jingwork-shared', source: 'custom', rank: BUNDLED_SKILL_RANK - 1, locator: row.id }
      })
    },
    get: async (candidate, options) => {
      const id = json.string().min(1).max(80).parse(candidate.locator)
      const value = await request(`/skills/download?id=${encodeURIComponent(id)}`, options.signal)
      const skill = z.resolve(value, workbenchSkillSchema, {})[0] as WorkbenchSkill
      const manifest = validateSkillPackage(skill)
      if (skill.slug !== candidate.name) throw new HarnessError('Enterprise Skill identity changed. Refresh the catalog and retry.', 'JINGWORK_SKILL_INVALID')
      lifetime.throwIfAborted()
      options.signal?.throwIfAborted()
      const path = await materializeSkillPackage(skill, cacheRoot)
      lifetime.throwIfAborted()
      options.signal?.throwIfAborted()
      return { name: skill.slug, description: skill.description, content: skill.content,
        invocation: manifest?.invocation ?? { modelInvocable: true, userInvocable: true },
        provider: 'jingwork-shared', source: 'custom', ...(path === undefined ? {} : { resourceBase: { kind: 'directory', path } }) }
    },
  }
}

/** Shared application Skill library plugin. */
export const name = 'jingwork-skills'
/** Libraries use the workbench application scope and account home. */
export const inject = ['skills', 'dshHomePath']

/** Register both complete catalogs while keeping instruction bodies out of the persona.
 * @param ctx Application-scoped Skill registry and account home.
 */
export function apply(ctx: Context): void {
  const home = ctx.dshHomePath
  if (home === undefined) throw new HarnessError('Enterprise Skills require an account home.', 'JINGWORK_SKILL_HOME_MISSING')
  const cache = home('cache', 'jingwork-skills')
  ctx.skills.registerProvider(control => bundledJingworkSkills(__DSH_JINGWORK_SKILLS__, new URL('./assets/', import.meta.url), cache, control.signal))
  const environment = { url: process.env.DSH_KNOWLEDGE_URL, token: process.env.DSH_KNOWLEDGE_TOKEN,
    timeoutMs: process.env.DSH_KNOWLEDGE_TIMEOUT_MS }
  if (Object.values(environment).every(value => value === undefined)) return
  const relay = json.object({ url: json.string().min(1), token: json.string().min(1),
    timeoutMs: json.coerce.number().int().positive().max(2147483647) })
    .parse(environment)
  ctx.skills.registerProvider((control) => {
    // Catalog consumers read after delegation, so each step observes the current published list.
    ctx.on('agent/pre-step', (_request, next) => { control.invalidate(); return next() })
    return sharedJingworkSkills(relay, cache, control.signal)
  })
}
