/** Account-owned recovery of the macOS shared JingWork task store before Host startup. */
import { createHash } from 'node:crypto'
import { constants } from 'node:fs'
import { copyFile, link, lstat, mkdir, mkdtemp, open, readFile, readdir, rm } from 'node:fs/promises'
import type { FileHandle } from 'node:fs/promises'
import { dirname, join, relative, resolve } from 'node:path'
import { z } from 'zod'
import { writeFileAtomic, withFileLock } from '@deepseek-ai/dsh-atomic-write'
import { HarnessError } from '@deepseek-ai/dsh-error'
import { scheduleDomain } from '@deepseek-ai/dsh-schedule'
import { tryLockExclusive } from '@deepseek-ai/node-addon-system/flock'

const envelope = z.object({
  unit: z.object({ name: z.literal('schedule'), version: z.union([z.literal(1), z.literal(2)]) }).strict(),
  global: z.null(),
  tables: z.object({ tasks: z.preprocess((value) => {
    if (value !== null && typeof value === 'object' && Object.hasOwn(value, '__proto__')) {
      throw new Error('Invalid saved task identity')
    }
    return value
  }, z.record(z.string(), z.unknown())) }).strict(),
}).strict()
const claimSchema = z.object({
  accountHome: z.string(), phase: z.enum(['snapshot', 'ready', 'done']),
  before: z.string().nullable(), after: z.string().nullable(),
}).strict()
const manifestSchema = z.array(z.object({ path: z.string().refine(path => !path.startsWith('/') && !path.split('/').some(part => part === '..' || part === '.' || part === '')), hash: z.string() }).strict())
const hash = (bytes: Uint8Array): string => createHash('sha256').update(bytes).digest('hex')

/** Inputs contain no credentials; confirmation associates shared history with one signed-in account. */
export interface LegacyAutomationRecovery {
  readonly legacyHome: string
  readonly accountHome: string
  readonly userData: string
  readonly confirm: (taskCount: number) => Promise<boolean>
}

async function optionalFile(path: string): Promise<Buffer | undefined> {
  try {
    const info = await lstat(path)
    if (!info.isFile()) throw new Error('Recovery requires regular files')
    return await readFile(path)
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code === 'ENOENT') return undefined
    throw error
  }
}

function tasks(bytes: Buffer) {
  const document = envelope.parse(JSON.parse(bytes.toString('utf8')))
  const rows = Object.fromEntries(Object.entries(document.tables.tasks).map(([id, value]) => {
    const row = scheduleDomain.tables.tasks.valueSchema.parse(value)
    if (id !== row.record.id) throw new Error('Saved task identity differs from its storage key')
    return [id, row]
  }))
  return { document, rows }
}

async function directory(path: string): Promise<void> {
  await mkdir(path, { recursive: true, mode: 0o700 })
  if (!(await lstat(path)).isDirectory()) throw new Error('Recovery requires directories without symbolic links')
}

async function files(root: string, prefix = ''): Promise<string[]> {
  const result: string[] = []
  if (!(await lstat(join(root, prefix))).isDirectory()) throw new Error('Symbolic links are not recoverable')
  for (const entry of await readdir(join(root, prefix), { withFileTypes: true })) {
    const path = join(prefix, entry.name)
    if (entry.isDirectory()) result.push(...await files(root, path))
    else if (!entry.isFile()) throw new Error('Symbolic links and special files are not recoverable')
    else if (/^session(?:\.v\d+)?\.jsonl(?:\.zstd)?$/u.test(entry.name)) result.push(path)
  }
  return result.sort()
}

async function sessionLock(path: string): Promise<FileHandle> {
  const handle = await open(path, constants.O_CREAT | constants.O_RDWR | constants.O_NOFOLLOW, 0o600)
  try {
    await tryLockExclusive(handle.fd)
    const held = await handle.stat()
    const current = await lstat(path)
    if (held.ino !== current.ino || held.dev !== current.dev) throw new Error('Session ownership changed')
    return handle
  } catch (error) {
    await handle.close()
    throw error
  }
}

async function childDirectory(root: string, child: string): Promise<void> {
  if (resolve(root, child) === resolve(root) || relative(root, resolve(root, child)).startsWith('..')) {
    throw new Error('Invalid recovery path')
  }
  await directory(root)
  let path = root
  for (const part of child.split('/')) {
    path = join(path, part)
    await directory(path)
  }
}

/**
 * Recover shared tasks and Session files once, with imported live tasks paused and existing rows retained.
 * Call on macOS after sign-in and before starting the account Host, with other legacy Hosts closed.
 * Confirmation binds the shared data to this account; declining leaves all data untouched. Originals and
 * independent snapshots remain in place. A pending claim retries for the same account only. Conflicts,
 * invalid files and busy Sessions throw; the caller must stop Host startup. Session files publish without
 * replacement, then one complete task document publishes atomically. Power-loss durability is not promised.
 * @param input - Private roots and the account ownership confirmation.
 * @returns Number of imported tasks, or zero when declined, absent, already recovered or owned elsewhere.
 */
export async function recoverLegacyAutomation(input: LegacyAutomationRecovery): Promise<number> {
  try {
    return await recover(input)
  } catch (cause) {
    throw new HarnessError('Legacy automation recovery stopped. Close other JingWork instances and retry. Original data and recovery snapshots are retained.', 'legacy-automation-recovery-failed', {
      cause,
    })
  }
}

async function recover(input: LegacyAutomationRecovery): Promise<number> {
  const accountHome = resolve(input.accountHome)
  if (accountHome === resolve(input.legacyHome)) throw new Error('Recovery requires separate data roots')
  const root = join(input.userData, 'legacy-automation-recovery')
  await directory(root)
  const claimPath = join(root, 'owner.json')
  return withFileLock(claimPath, async () => {
    const saved = await optionalFile(claimPath)
    let claim = saved === undefined ? undefined : claimSchema.parse(JSON.parse(saved.toString('utf8')))
    if (claim?.phase === 'done') return 0
    if (claim !== undefined && claim.accountHome !== accountHome) throw new Error('Recovery is pending for a different account')
    const destination = join(accountHome, 'storages', 'schedule.json')
    const source = join(input.legacyHome, 'storages', 'schedule.json')
    const snapshot = join(root, 'snapshot')
    if (claim === undefined) {
      const bytes = await optionalFile(source)
      if (bytes === undefined) return 0
      const count = Object.keys(tasks(bytes).rows).length
      if (count === 0 || !await input.confirm(count)) return 0
      claim = { accountHome, phase: 'snapshot', before: null, after: null }
      await writeFileAtomic(claimPath, JSON.stringify(claim), { mode: 0o600 })
    }
    if (claim.phase === 'snapshot') {
      await rm(snapshot, { recursive: true, force: true })
      await directory(snapshot)
      const sourceBytes = await optionalFile(source)
      if (sourceBytes === undefined) throw new Error('Legacy tasks are unavailable')
      const legacy = tasks(sourceBytes)
      const currentBytes = await optionalFile(destination)
      const current = currentBytes === undefined ? {} : tasks(currentBytes).rows
      const imported = Object.fromEntries(Object.entries(legacy.rows).map(([id, row]) => {
        if (Object.hasOwn(current, id)) throw new Error('A task identity already exists in the account')
        return [id, { ...row, status: row.status === 'ended' ? 'ended' : 'paused' }]
      }))
      const merged = { ...current, ...imported }
      await writeFileAtomic(join(snapshot, 'legacy-schedule.json'), sourceBytes, { mode: 0o600 })
      if (currentBytes !== undefined) await writeFileAtomic(join(snapshot, 'account-schedule.json'), currentBytes, { mode: 0o600 })
      const next = Buffer.from(JSON.stringify({ unit: { name: 'schedule', version: 2 }, global: null, tables: { tasks: merged } }, null, 2) + '\n')
      await writeFileAtomic(join(snapshot, 'schedule.json'), next, { mode: 0o600 })
      const sessionRoot = join(input.legacyHome, 'sessions')
      const paths = await files(sessionRoot)
      const handles: FileHandle[] = []
      const manifest: z.infer<typeof manifestSchema> = []
      try {
        for (const parent of [...new Set(paths.map(path => dirname(path)))].sort()) {
          handles.push(await sessionLock(join(sessionRoot, parent, 'session.lock')))
        }
        for (const path of paths) {
          const bytes = await optionalFile(join(sessionRoot, path))
          if (bytes === undefined) throw new Error('Legacy Session disappeared')
          await writeFileAtomic(join(snapshot, 'sessions', path), bytes, { mode: 0o600, dirMode: 0o700 })
          manifest.push({ path, hash: hash(bytes) })
        }
        if (!(await readFile(source)).equals(sourceBytes)) throw new Error('Legacy tasks changed during recovery')
      } finally {
        await Promise.all(handles.map(handle => handle.close()))
      }
      await writeFileAtomic(join(snapshot, 'files.json'), JSON.stringify(manifest), { mode: 0o600 })
      claim = { accountHome, phase: 'ready', before: currentBytes === undefined ? null : hash(currentBytes), after: hash(next) }
      await writeFileAtomic(claimPath, JSON.stringify(claim), { mode: 0o600 })
    }
    const next = await readFile(join(snapshot, 'schedule.json'))
    if (hash(next) !== claim.after) throw new Error('Recovery snapshot changed')
    const current = await optionalFile(destination)
    const currentHash = current === undefined ? null : hash(current)
    if (currentHash !== claim.after) {
      if (currentHash !== claim.before) throw new Error('Account tasks changed during recovery')
      const manifest = manifestSchema.parse(JSON.parse(await readFile(join(snapshot, 'files.json'), 'utf8')))
      const sessionRoot = join(accountHome, 'sessions')
      for (const file of manifest) {
        await childDirectory(sessionRoot, dirname(file.path))
        const target = join(sessionRoot, file.path)
        const handle = await sessionLock(join(dirname(target), 'session.lock'))
        try {
          const existing = await optionalFile(target)
          if (existing !== undefined) {
            if (hash(existing) !== file.hash) throw new Error('An account Session file conflicts with the legacy snapshot')
            continue
          }
          const bytes = await readFile(join(snapshot, 'sessions', file.path))
          if (hash(bytes) !== file.hash) throw new Error('Recovery Session snapshot changed')
          const temp = await mkdtemp(join(root, 'publish-'))
          try {
            await copyFile(join(snapshot, 'sessions', file.path), join(temp, 'data'), constants.COPYFILE_EXCL)
            await link(join(temp, 'data'), target)
          } finally {
            await rm(temp, { recursive: true, force: true })
          }
        } finally {
          await handle.close()
        }
      }
      await childDirectory(accountHome, 'storages')
      const latest = await optionalFile(destination)
      if ((latest === undefined ? null : hash(latest)) !== claim.before) throw new Error('Account tasks changed during recovery')
      await writeFileAtomic(destination, next, { mode: 0o600 })
    }
    await writeFileAtomic(claimPath, JSON.stringify({ ...claim, phase: 'done' }), { mode: 0o600 })
    return Object.keys(tasks(await readFile(join(snapshot, 'legacy-schedule.json'))).rows).length
  })
}
