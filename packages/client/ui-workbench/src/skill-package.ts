/** Portable Skill manifests and resources shared by imports and persisted settings. */
import { parse } from 'yaml'
import { HarnessError } from '@deepseek-ai/dsh-error'
import z from '@deepseek-ai/schemastery'
import type { WorkbenchSkillView } from './types.ts'
import type { SkillInvocationPolicy } from '@deepseek-ai/dsh-skill'

/** Security limits for compressed uploads, expanded resources and entry counts. */
export const SKILL_PACKAGE_LIMITS = { compressedBytes: 5 * 1024 * 1024, expandedBytes: 20 * 1024 * 1024, entries: 256 } as const
/** Import failure classes used by localized editor feedback. */
export type SkillPackageCode = 'SKILL_UPLOAD_FORMAT' | 'SKILL_UPLOAD_ARCHIVE' | 'SKILL_UPLOAD_LAYOUT' | 'SKILL_UPLOAD_METADATA' | 'SKILL_UPLOAD_CONTENT' | 'SKILL_UPLOAD_PATH' | 'SKILL_UPLOAD_LIMIT'
/** A rejected Skill import leaves the editor and saved settings unchanged. */
export class SkillPackageError extends HarnessError {
  declare readonly code: SkillPackageCode
  constructor(code: SkillPackageCode, message: string, options?: ErrorOptions) { super(message, code, options) }
}
/** Validated instruction manifest retained by a complete Skill package. */
export interface SkillManifest {
  /** Standard lowercase kebab-case identifier. */
  name: string
  /** Routing description from YAML. */
  description: string
  /** Nonempty Markdown instruction body. */
  content: string
  /** Original YAML text, excluding delimiters. */
  frontmatter: string
  /** Parsed frontmatter, including optional provider metadata. */
  metadata: Record<string, unknown>
  /** Human and model invocation controls. */
  invocation: SkillInvocationPolicy
}

/** Validate required metadata, optional invocation controls and instruction text.
 * @param raw UTF-8 SKILL.md text.
 * @returns Parsed manifest and invocation policy.
 * @throws SkillPackageError for unusable metadata or instructions.
 */
export function parseSkillManifest(raw: string): SkillManifest {
  const source = raw.replace(/^\uFEFF/u, '')
  const match = /^---\r?\n([\s\S]*?)\r?\n---(?:\r?\n|$)/u.exec(source)
  const frontmatter = match?.[1]
  if (!match || frontmatter === undefined || frontmatter.length > 16384) throw new SkillPackageError('SKILL_UPLOAD_METADATA', 'SKILL.md requires bounded YAML frontmatter')
  let parsed: unknown
  try { parsed = parse(frontmatter) } catch (cause) { throw new SkillPackageError('SKILL_UPLOAD_METADATA', 'Invalid SKILL.md YAML', { cause }) }
  if (typeof parsed !== 'object' || parsed === null || Array.isArray(parsed)) throw new SkillPackageError('SKILL_UPLOAD_METADATA', 'SKILL.md metadata must be an object')
  const data = parsed as Record<string, unknown>
  const name = 'name' in data ? data.name : undefined
  const description = 'description' in data ? data.description : undefined
  if (typeof name !== 'string' || name.length > 64 || !/^[a-z0-9]+(?:-[a-z0-9]+)*$/u.test(name) ||
      typeof description !== 'string' || !description.trim() || description.length > 1024) throw new SkillPackageError('SKILL_UPLOAD_METADATA', 'SKILL.md requires a kebab-case name of up to 64 characters and a description of 1–1024 characters')
  for (const key of ['license', 'compatibility', 'allowed-tools'] as const) {
    if (key in data && typeof data[key] !== 'string') throw new SkillPackageError('SKILL_UPLOAD_METADATA', `SKILL.md ${key} must be text`)
  }
  if ('compatibility' in data && typeof data.compatibility === 'string' && data.compatibility.length > 500) throw new SkillPackageError('SKILL_UPLOAD_METADATA', 'SKILL.md compatibility exceeds 500 characters')
  if ('metadata' in data && (typeof data.metadata !== 'object' || data.metadata === null || Array.isArray(data.metadata) || Object.values(data.metadata).some(value => typeof value !== 'string'))) throw new SkillPackageError('SKILL_UPLOAD_METADATA', 'SKILL.md metadata values must be strings')
  for (const key of ['disable-model-invocation', 'user-invocable'] as const) {
    if (key in data && typeof data[key] !== 'boolean') throw new SkillPackageError('SKILL_UPLOAD_METADATA', `SKILL.md ${key} must be a boolean`)
  }
  const content = source.slice(match[0].length).trim()
  if (!content || content.length > 65536 || content.includes('\0')) throw new SkillPackageError('SKILL_UPLOAD_CONTENT', 'SKILL.md instructions must contain 1–65536 text characters')
  return { name, description, content, frontmatter, metadata: data, invocation: {
    modelInvocable: !('disable-model-invocation' in data && data['disable-model-invocation'] === true),
    userInvocable: !('user-invocable' in data && data['user-invocable'] === false),
  } }
}

/** Reject paths that cannot be safely materialized on supported platforms.
 * @param path Archive-relative path, without a trailing slash.
 * @throws SkillPackageError for absolute, traversing or platform-ambiguous names.
 */
export function validateSkillPath(path: string): void {
  if (!path || path.length > 1024 || path.split('/').some(part => !part || new TextEncoder().encode(part).byteLength > 255 || part === '.' || part === '..' || /[\\\x00-\x1f<>:"|?*]/u.test(part) || /[. ]$/u.test(part) || /^(?:con|prn|aux|nul|com[0-9]|lpt[0-9])(?:\.|$)/iu.test(part))) throw new SkillPackageError('SKILL_UPLOAD_PATH', 'Skill resources require portable relative paths')
}

/** Decode base64 resource bytes after checking their encoding and size.
 * @param data Base64 text from settings.
 * @returns Original resource bytes.
 * @throws SkillPackageError for invalid encoding or an oversized resource.
 */
export function skillResourceBytes(data: string): Uint8Array {
  if (data.length > Math.ceil(SKILL_PACKAGE_LIMITS.expandedBytes / 3) * 4) throw new SkillPackageError('SKILL_UPLOAD_LIMIT', 'Skill resource exceeds the expanded size limit')
  const paddingStart = data.indexOf('=')
  const content = paddingStart === -1 ? data : data.slice(0, paddingStart)
  const padding = paddingStart === -1 ? '' : data.slice(paddingStart)
  if (data.length % 4 !== 0 || /[^A-Za-z0-9+/]/u.test(content) || !['', '=', '=='].includes(padding)) {
    throw new SkillPackageError('SKILL_UPLOAD_ARCHIVE', 'Invalid saved skill resource encoding')
  }
  return Uint8Array.from(atob(data), char => char.charCodeAt(0))
}

/** Validate saved resources before settings imports or Host materialization.
 * @param skill Skill definition, including optional packaged resources.
 * @returns Parsed manifest, or undefined for a legacy text skill.
 * @throws SkillPackageError for invalid metadata, paths or expansion limits.
 */
export function validateSkillPackage(skill: WorkbenchSkillView): SkillManifest | undefined {
  if (skill.package === undefined) return undefined
  const manifest = parseSkillManifest(`---\n${skill.package.frontmatter}\n---\n${skill.content}`)
  if (manifest.name !== skill.slug || !skill.description.trim() || skill.description.length > 1024) throw new SkillPackageError('SKILL_UPLOAD_METADATA', 'Saved skill identifier or description is invalid')
  const seen = new Set(['skill.md'])
  let size = new TextEncoder().encode(`---\n${skill.package.frontmatter}\n---\n${skill.content}`).byteLength
  if (skill.package.files.length >= SKILL_PACKAGE_LIMITS.entries) throw new SkillPackageError('SKILL_UPLOAD_LIMIT', 'Too many skill resources')
  for (const file of skill.package.files) {
    validateSkillPath(file.path)
    const key = file.path.normalize('NFC').toLowerCase()
    if (seen.has(key) || [...seen].some(other => other.startsWith(`${key}/`) || key.startsWith(`${other}/`))) throw new SkillPackageError('SKILL_UPLOAD_PATH', 'Conflicting skill resource paths')
    seen.add(key)
    size += skillResourceBytes(file.data).byteLength
    if (size > SKILL_PACKAGE_LIMITS.expandedBytes) throw new SkillPackageError('SKILL_UPLOAD_LIMIT', 'Skill resources exceed the expanded size limit')
  }
  return manifest
}

/** Schema for existing text skills and complete imported packages. */
export const workbenchSkillSchema = z.object({
  slug: z.string().pattern(/^[a-z0-9][a-z0-9_-]{0,63}$/u).required(),
  name: z.string().min(1).max(120).required(),
  description: z.string().max(65536).required(),
  content: z.string().min(1).max(65536).required(),
  package: z.union([z.const(undefined), z.object({
    frontmatter: z.string().max(16384).required(),
    files: z.array(z.object({
      path: z.string().max(1024).required(), data: z.string().max(27962028).required(),
      executable: z.union([z.const(undefined), z.boolean()]),
    })).max(255).required(),
  })]),
})
