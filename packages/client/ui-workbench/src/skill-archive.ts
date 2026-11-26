/** ZIP imports preserve resources and supply an entry point for nonstandard packages. */
import { ZipReader, Uint8ArrayReader, Uint8ArrayWriter, type FileEntry } from '@zip.js/zip.js'
import { bytesToBase64, randomUUID } from '@deepseek-ai/dsh-util-crypto'
import { parseSkillManifest, SKILL_PACKAGE_LIMITS, SkillPackageError, validateSkillPackage, validateSkillPath } from './skill-package.ts'
import type { WorkbenchSkill } from './types.ts'

/** Import one complete Skill ZIP without executing packaged resources.
 * @param bytes Uploaded archive bytes.
 * @param filename Original filename; ZIP is the only accepted upload format.
 * @returns Skill and supporting files, with a generated entry point when the ZIP has no usable single manifest.
 * @throws SkillPackageError for unreadable archives, unsafe paths or resource limits.
 */
export async function parseUploadedSkill(bytes: Uint8Array, filename: string): Promise<WorkbenchSkill> {
  if (!/\.zip$/iu.test(filename)) throw new SkillPackageError('SKILL_UPLOAD_FORMAT', 'Upload a .zip Skill package')
  if (bytes.byteLength > SKILL_PACKAGE_LIMITS.compressedBytes) throw new SkillPackageError('SKILL_UPLOAD_LIMIT', 'Skill ZIP exceeds 5 MiB')
  return readSkillArchive(bytes, false, filename)
}

/** Read an application-bundled archive with a root manifest and optional nested Skill resources.
 * @param bytes Bundled ZIP bytes; the upload compression limit does not apply to application assets.
 * @returns Complete Skill after path, checksum, strict manifest and expansion checks.
 * @throws SkillPackageError when a bundled archive is invalid.
 */
export async function parseBundledSkill(bytes: Uint8Array): Promise<WorkbenchSkill> {
  return readSkillArchive(bytes, true)
}

/** Decode a bounded archive; uploaded nonstandard layouts receive a generated manifest. */
async function readSkillArchive(bytes: Uint8Array, bundled: boolean, filename = ''): Promise<WorkbenchSkill> {
  // Preserve raw names for portable-path validation before reading or materializing entries.
  const reader = new ZipReader(new Uint8ArrayReader(bytes), { useWebWorkers: false, filenameValidation: 'tolerant', strictness: 'strict' })
  try {
    const entries = await reader.getEntries()
    if (entries.length > SKILL_PACKAGE_LIMITS.entries) throw new SkillPackageError('SKILL_UPLOAD_LIMIT', 'Skill ZIP exceeds 256 entries')
    const seen = new Set<string>()
    let expanded = 0
    for (const entry of entries) {
      validateSkillPath(entry.filename.replace(/\/$/u, ''))
      const key = entry.filename.replace(/\/$/u, '').normalize('NFC').toLowerCase()
      if (seen.has(key)) throw new SkillPackageError('SKILL_UPLOAD_PATH', 'Skill ZIP contains duplicate paths')
      seen.add(key)
      const kind = (entry.externalFileAttributes >>> 16) & 0xf000
      if (entry.encrypted || ![0, 0x8000, 0x4000].includes(kind)) throw new SkillPackageError('SKILL_UPLOAD_PATH', 'Encrypted entries and special files are unsupported')
      expanded += entry.uncompressedSize
      if (expanded > SKILL_PACKAGE_LIMITS.expandedBytes) throw new SkillPackageError('SKILL_UPLOAD_LIMIT', 'Skill ZIP expands beyond 20 MiB')
    }
    const files = entries.filter((entry): entry is FileEntry => !entry.directory && !entry.filename.startsWith('__MACOSX/') && entry.filename.split('/').at(-1) !== '.DS_Store')
    const manifests = files.filter(entry => bundled ? entry.filename === 'SKILL.md' : entry.filename.split('/').at(-1) === 'SKILL.md')
    const entry = manifests.length === 1 ? manifests[0] : undefined
    let root = entry?.filename.slice(0, -'SKILL.md'.length) ?? ''
    let manifest: ReturnType<typeof parseSkillManifest> | undefined
    if (entry !== undefined) {
      const manifestBytes = await readEntry(entry)
      let raw: string | undefined
      try { raw = new TextDecoder('utf-8', { fatal: true }).decode(manifestBytes) } catch (cause) {
        if (bundled) throw new SkillPackageError('SKILL_UPLOAD_CONTENT', 'SKILL.md must use UTF-8 text', { cause })
      }
      if (raw !== undefined) {
        try { manifest = parseSkillManifest(raw) } catch (cause) {
          if (bundled || !(cause instanceof SkillPackageError) || !['SKILL_UPLOAD_METADATA', 'SKILL_UPLOAD_CONTENT'].includes(cause.code)) throw cause
        }
      }
    }
    const generated = manifest === undefined || files.some(file => !file.filename.startsWith(root))
    if (generated) {
      if (bundled) throw new SkillPackageError('SKILL_UPLOAD_LAYOUT', 'Bundled Skill ZIP requires a root manifest')
      root = ''
      const title = filename.replace(/\.zip$/iu, '').trim().slice(0, 120) || filename
      const slug = title.toLowerCase().replace(/[^a-z0-9]+/gu, '-').replace(/^-|-$/gu, '').slice(0, 64).replace(/-$/u, '') || `uploaded-skill-${randomUUID().slice(0, 8)}`
      const description = title
      const content = files.length
        ? 'This skill contains the uploaded ZIP resources under source/. Inspect that directory and read the relevant SKILL.md, README or other documentation before using the packaged files. Resolve relative references from the original document directory.'
        : 'This uploaded ZIP contains no resource files.'
      manifest = parseSkillManifest(`---\nname: ${slug}\ndescription: ${JSON.stringify(description)}\ndisable-model-invocation: ${manifest?.invocation.modelInvocable === false}\nuser-invocable: ${manifest?.invocation.userInvocable !== false}\n---\n${content}`)
    }
    if (manifest === undefined) throw new SkillPackageError('SKILL_UPLOAD_LAYOUT', 'Bundled Skill ZIP requires a manifest')
    const resources: { path: string; data: string; executable?: boolean }[] = []
    for (const file of files) {
      if (!generated && file === entry) continue
      const data = await readEntry(file)
      resources.push({
        path: generated ? `source/${file.filename}` : file.filename.slice(root.length), data: bytesToBase64(data),
        ...((file.externalFileAttributes >>> 16) & 0o111 ? { executable: true } : {}),
      })
    }
    const skill: WorkbenchSkill = {
      slug: manifest.name, name: generated ? filename.replace(/\.zip$/iu, '').trim().slice(0, 120) || manifest.name : manifest.name, description: manifest.description, content: manifest.content,
      package: { frontmatter: manifest.frontmatter, files: resources },
    }
    validateSkillPackage(skill)
    return skill
  } catch (cause) {
    if (cause instanceof SkillPackageError) throw cause
    throw new SkillPackageError('SKILL_UPLOAD_ARCHIVE', 'Cannot read the Skill ZIP', { cause })
  } finally {
    await reader.close()
  }
}

/** Read one entry with checksum and declared-size verification. */
async function readEntry(entry: FileEntry): Promise<Uint8Array> {
  const data = await entry.getData(new Uint8ArrayWriter(), { checkCrc32: true, onprogress: (size) => {
    if (size > entry.uncompressedSize) throw new SkillPackageError('SKILL_UPLOAD_LIMIT', 'Skill entry exceeds its declared size')
  } })
  if (data.byteLength !== entry.uncompressedSize) throw new SkillPackageError('SKILL_UPLOAD_ARCHIVE', 'Resource size differs from its ZIP entry')
  return data
}
