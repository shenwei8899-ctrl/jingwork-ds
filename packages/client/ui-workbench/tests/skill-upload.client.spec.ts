/** ZIP imports adapt nonstandard packages and reject unsafe archives before draft mutation. */
import { describe, expect, it } from 'vitest'
import { zipSync, strToU8 } from 'fflate'
import { bytesToBase64 } from '@deepseek-ai/dsh-util-crypto'
import { parseUploadedSkill } from '../src/client/skill-upload.ts'
import { parseSkillManifest, SKILL_PACKAGE_LIMITS, validateSkillPackage } from '../src/skill-package.ts'
import { validateWorkbench } from '../src/validation.ts'
import { defaultWorkbench } from '../src/defaults.ts'

const manifest = (header = 'name: meeting-notes\ndescription: Summarize meetings', body = 'Read references/example.md and preserve action items.') => `---\n${header}\n---\n${body}`
const archive = (files: Record<string, string | Uint8Array>) => zipSync(Object.fromEntries(Object.entries(files).map(([path, value]) => [path, typeof value === 'string' ? strToU8(value) : value])), { level: 0 })

it.each(['', 'meeting-notes/'])('imports a complete Skill at %s and preserves binary resources through settings', async (root) => {
  const binary = new Uint8Array([0, 255, 42, 1])
  const skill = await parseUploadedSkill(archive({ [`${root}SKILL.md`]: manifest(), [`${root}references/example.md`]: 'Example notes', [`${root}assets/sample.bin`]: binary }), '会议纪要.ZIP')
  expect(skill).toMatchObject({ slug: 'meeting-notes', name: 'meeting-notes', description: 'Summarize meetings', content: 'Read references/example.md and preserve action items.' })
  expect(skill.package?.files).toEqual([{ path: 'references/example.md', data: btoa('Example notes') }, { path: 'assets/sample.bin', data: 'AP8qAQ==' }])
  const data = defaultWorkbench()
  data.skills = [skill]
  data.experts[0]!.skills = [skill.slug]
  expect(validateWorkbench(JSON.parse(JSON.stringify(data))).skills).toEqual([skill])
})

it('keeps long standard names and optional metadata and invocation controls', async () => {
  const name = 'a'.repeat(64)
  const source = manifest(`name: ${name}\ndescription: Summary\nlicense: MIT\nmetadata:\n  author: Example\ndisable-model-invocation: true\nuser-invocable: false`)
  const skill = await parseUploadedSkill(archive({ 'SKILL.md': source }), 'skill.zip')
  expect(skill.slug).toBe(name)
  expect(validateSkillPackage(skill)?.invocation).toEqual({ modelInvocable: false, userInvocable: false })
  const data = defaultWorkbench(); data.skills = [skill]; data.experts[0]!.skills = [name]
  expect(validateWorkbench(data).skills[0]?.package?.frontmatter).toContain('author: Example')
})

it('accepts BOM/CRLF and ignores macOS archive metadata', async () => {
  const skill = await parseUploadedSkill(archive({ 'SKILL.md': '\uFEFF' + manifest().replaceAll('\n', '\r\n'), '.DS_Store': 'mac metadata', '__MACOSX/._SKILL.md': 'metadata' }), 'skill.zip')
  expect(skill.package?.files).toEqual([])
})

it.each(['skill.md', 'skill.txt', 'skill.rar', 'skill.tar.gz'])('requires a ZIP even when another extension contains ZIP bytes: %s', async (filename) => {
  await expect(parseUploadedSkill(archive({ 'SKILL.md': manifest() }), filename)).rejects.toMatchObject({ code: 'SKILL_UPLOAD_FORMAT' })
})
it('rejects a renamed text file', async () => {
  await expect(parseUploadedSkill(strToU8(manifest()), 'renamed.zip')).rejects.toMatchObject({ code: 'SKILL_UPLOAD_ARCHIVE' })
})
it('checks ZIP checksums', async () => {
  const bytes = archive({ 'SKILL.md': manifest() })
  const offset = new TextDecoder().decode(bytes).indexOf('Read references')
  bytes[offset] = 0x58
  await expect(parseUploadedSkill(bytes, 'corrupted.zip')).rejects.toMatchObject({ code: 'SKILL_UPLOAD_ARCHIVE' })
})
it.each([
  { 'notes.md': manifest() },
  { 'first/SKILL.md': manifest(), 'second/SKILL.md': manifest('name: second\ndescription: Second') },
  { 'meeting-notes/SKILL.md': manifest(), 'outside.txt': 'outside' },
])('imports ZIP layouts without requiring a single root manifest', async (files) => {
  const skill = await parseUploadedSkill(archive(files), 'skill.zip')
  expect(skill.slug).toBe('skill')
  expect(skill.package?.files.map(file => file.path)).toEqual(Object.keys(files).map(path => `source/${path}`))
  const data = defaultWorkbench(); data.skills = [skill]
  expect(validateWorkbench(JSON.parse(JSON.stringify(data))).skills).toEqual([skill])
})
it.each(['../escape.txt', '/absolute.txt', 'C:/drive.txt', 'scripts\\escape.py', 'scripts/../escape.py', 'CON.txt', 'scripts/file.', 'x'.repeat(256)])('rejects unsafe paths: %s', async (path) => {
  await expect(parseUploadedSkill(archive({ 'SKILL.md': manifest(), [path]: 'bad' }), 'skill.zip')).rejects.toMatchObject({ code: 'SKILL_UPLOAD_PATH' })
})
it('rejects paths that collide on case-insensitive filesystems', async () => {
  await expect(parseUploadedSkill(archive({ 'SKILL.md': manifest(), 'assets/Icon.png': 'one', 'assets/icon.png': 'two' }), 'skill.zip')).rejects.toMatchObject({ code: 'SKILL_UPLOAD_PATH' })
})
it('rejects symbolic links', async () => {
  const bytes = zipSync({ 'SKILL.md': strToU8(manifest()), 'scripts/link': [strToU8('/outside'), { os: 3, attrs: 0o120777 << 16 }] }, { level: 0 })
  await expect(parseUploadedSkill(bytes, 'skill.zip')).rejects.toMatchObject({ code: 'SKILL_UPLOAD_PATH' })
})
it('bounds compressed size, expanded size and entry count', async () => {
  await expect(parseUploadedSkill(new Uint8Array(SKILL_PACKAGE_LIMITS.compressedBytes + 1), 'large.zip')).rejects.toMatchObject({ code: 'SKILL_UPLOAD_LIMIT' })
  const bomb = zipSync({ 'SKILL.md': strToU8(manifest()), 'assets/big': new Uint8Array(SKILL_PACKAGE_LIMITS.expandedBytes) })
  await expect(parseUploadedSkill(bomb, 'large.zip')).rejects.toMatchObject({ code: 'SKILL_UPLOAD_LIMIT' })
  await expect(parseUploadedSkill(archive(Object.fromEntries(Array.from({ length: 257 }, (_, i) => [`assets/${i}`, '']))), 'many.zip')).rejects.toMatchObject({ code: 'SKILL_UPLOAD_LIMIT' })
})
describe('SKILL.md requirements', () => {
  it.each([
    'No frontmatter', '---\nname: open', manifest('name: valid'), manifest('description: Description'),
    manifest('name: Invalid name\ndescription: Description'), manifest('name: invalid--name\ndescription: Description'),
    manifest(`name: ${'a'.repeat(65)}\ndescription: Description`), manifest('name: valid\ndescription: []'),
    manifest('name: valid\ndescription: ""'), manifest(`name: valid\ndescription: ${'a'.repeat(1025)}`),
    manifest('name: valid\ndescription: [broken'), manifest('name: valid\nname: duplicate\ndescription: Description'),
    manifest('name: valid\ndescription: Description\nuser-invocable: nope'), manifest('name: valid\ndescription: Description\nmetadata: []'),
    manifest('name: valid\ndescription: Description\ncompatibility: 123'), manifest('name: valid\ndescription: Description\nallowed-tools: []'),
  ])('rejects invalid metadata', (source) => {
    expect(() => parseSkillManifest(source)).toThrow(expect.objectContaining({ code: 'SKILL_UPLOAD_METADATA' }))
  })
  it.each(['', ' ', 'x'.repeat(65537), 'binary\0data'])('requires bounded nonempty text instructions', (body) => {
    expect(() => parseSkillManifest(manifest(undefined, body))).toThrow(expect.objectContaining({ code: 'SKILL_UPLOAD_CONTENT' }))
  })
  it('preserves a non-UTF-8 manifest as a resource', async () => {
    const skill = await parseUploadedSkill(archive({ 'SKILL.md': new Uint8Array([255]) }), 'skill.zip')
    expect(skill.package?.files).toEqual([{ path: 'source/SKILL.md', data: '/w==' }])
    expect(validateSkillPackage(skill)).toBeDefined()
  })
})

it('validates saved resources independently of the file chooser', async () => {
  const skill = await parseUploadedSkill(archive({ 'SKILL.md': manifest() }), 'skill.zip')
  const data = defaultWorkbench()
  data.skills = [{ ...skill, package: { frontmatter: skill.package!.frontmatter, files: [{ path: '../escape', data: 'YQ==' }] } }]
  expect(() => validateWorkbench(data)).toThrow(expect.objectContaining({ code: 'SKILL_UPLOAD_PATH' }))
  data.skills[0]!.package!.files = [{ path: 'safe', data: 'not base64!' }]
  expect(() => validateWorkbench(data)).toThrow(expect.objectContaining({ code: 'SKILL_UPLOAD_ARCHIVE' }))
})

it('retains owner execution flags and decodes large binary resources', async () => {
  const bytes = zipSync({
    'SKILL.md': strToU8(manifest()),
    'scripts/helper.sh': [strToU8('echo example'), { os: 3, attrs: 0o100755 << 16 }],
    'assets/data.bin': new Uint8Array(1024 * 1024),
  })
  const skill = await parseUploadedSkill(bytes, 'skill.zip')
  expect(skill.package?.files[0]).toMatchObject({ path: 'scripts/helper.sh', executable: true })
  expect(validateSkillPackage(skill)).toBeDefined()
})
it('rejects an entry whose actual expansion exceeds its declared size', async () => {
  const bytes = archive({ 'SKILL.md': manifest() })
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength)
  view.setUint32(22, 1, true)
  for (let offset = 0; offset + 28 < bytes.length; offset++) {
    if (view.getUint32(offset, true) === 0x02014b50) { view.setUint32(offset + 24, 1, true); break }
  }
  await expect(parseUploadedSkill(bytes, 'forged.zip')).rejects.toHaveProperty('code', expect.stringMatching(/^SKILL_UPLOAD_(ARCHIVE|LIMIT)$/u))
})

it.each(['wrong-name/', 'outer/meeting-notes/'])('accepts a manifest in any enclosing directory: %s', async (root) => {
  const skill = await parseUploadedSkill(archive({ [`${root}SKILL.md`]: manifest(), [`${root}notes.txt`]: 'notes' }), 'skill.zip')
  expect(skill.slug).toBe('meeting-notes')
  expect(skill.package?.files).toEqual([{ path: 'notes.txt', data: btoa('notes') }])
})

it.each([
  'Plain Markdown without YAML', manifest('name: 中文名称\ndescription: []'),
  manifest('name: valid\ndescription: Summary\nallowed-tools: [Read, Bash]'),
  manifest(undefined, ''), manifest(undefined, 'x'.repeat(65537)),
])('keeps nonstandard manifest bytes in an adapted package', async (source) => {
  const skill = await parseUploadedSkill(archive({ 'SKILL.md': source }), 'My Skill.zip')
  expect(skill).toMatchObject({ slug: 'my-skill', name: 'My Skill' })
  expect(skill.package?.files).toEqual([{ path: 'source/SKILL.md', data: bytesToBase64(strToU8(source)) }])
  expect(validateSkillPackage(skill)).toBeDefined()
})

it('accepts an empty ZIP and generates a portable identifier for a Chinese filename', async () => {
  const skill = await parseUploadedSkill(archive({}), '会议纪要.zip')
  expect(skill.name).toBe('会议纪要')
  expect(skill.slug).toMatch(/^uploaded-skill-[a-f0-9]{8}$/u)
  expect(skill.package?.files).toEqual([])
  expect(validateSkillPackage(skill)).toBeDefined()
})

it('preserves invocation controls when adapting a manifest with sibling files', async () => {
  const skill = await parseUploadedSkill(archive({
    'nested/SKILL.md': manifest('name: restricted\ndescription: Restricted\ndisable-model-invocation: true\nuser-invocable: false'),
    'README.md': 'Shared documentation',
  }), 'restricted.zip')
  expect(validateSkillPackage(skill)?.invocation).toEqual({ modelInvocable: false, userInvocable: false })
  expect(skill.content).toBe('This skill contains the uploaded ZIP resources under source/. Inspect that directory and read the relevant SKILL.md, README or other documentation before using the packaged files. Resolve relative references from the original document directory.')
})
