/** Legacy account recovery preserves source bytes, scheduling state and retry ownership. */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { mkdtemp, mkdir, readFile, rm, writeFile, symlink, open, stat } from 'node:fs/promises'
import { join } from 'node:path'
import { tmpdir } from 'node:os'
import { createAfterScheduleRecord } from '@deepseek-ai/dsh-schedule'
import { brandString } from '@deepseek-ai/dsh-brand'
import { tryLockExclusive } from '@deepseek-ai/node-addon-system/flock'
import { recoverLegacyAutomation } from '../src/jingwork-legacy-automation.ts'

const roots: string[] = []
afterEach(async () => { await Promise.all(roots.splice(0).map(root => rm(root, { recursive: true, force: true }))) })
const task = (id: string, status = 'active') => ({
  record: createAfterScheduleRecord(brandString<Parameters<typeof createAfterScheduleRecord>[0]>(id), 'Fixture task', 3600, Date.parse('2026-12-01T00:00:00.000Z'), 'Fixture prompt'),
  target: { kind: 'session', sessionId: 'fixture-session' }, status,
})
const document = (rows: Record<string, unknown>) => JSON.stringify({ unit: { name: 'schedule', version: 2 }, global: null, tables: { tasks: rows } })
async function fixture() {
  const root = await mkdtemp(join(tmpdir(), 'jingwork-legacy-automation-'))
  roots.push(root)
  const input = { legacyHome: join(root, 'legacy'), accountHome: join(root, 'account'), userData: join(root, 'user-data'), confirm: vi.fn(async () => true) }
  const source = join(input.legacyHome, 'storages', 'schedule.json')
  const destination = join(input.accountHome, 'storages', 'schedule.json')
  const session = join('project', 'fixture-session', 'session.v6.jsonl.zstd')
  await mkdir(join(input.legacyHome, 'storages'), { recursive: true })
  await mkdir(join(input.legacyHome, 'sessions', 'project', 'fixture-session'), { recursive: true })
  const bytes = document({ first: task('first'), second: task('second', 'ended') })
  await writeFile(source, bytes)
  await writeFile(join(input.legacyHome, 'sessions', session), Buffer.from([0, 255, 20, 5]))
  const read = async () => JSON.parse(await readFile(destination, 'utf8')) as { tables: { tasks: Record<string, { status: string }> } }
  return { input, source, destination, bytes, session, read, claim: join(input.userData, 'legacy-automation-recovery', 'owner.json') }
}

// macOS startup owns this recovery; Win32 Session ownership uses a different native primitive.
describe.skipIf(process.platform === 'win32')('macOS shared task recovery', () => {
  it('imports two tasks paused or ended, copies history independently and leaves originals unchanged', async () => {
    const f = await fixture()
    await writeFile(join(f.input.legacyHome, 'sessions', '.DS_Store'), 'Finder metadata')
    expect(await recoverLegacyAutomation(f.input)).toBe(2)
    expect(f.input.confirm).toHaveBeenCalledExactlyOnceWith(2)
    expect((await f.read()).tables.tasks).toMatchObject({ first: { status: 'paused' }, second: { status: 'ended' } })
    expect(await readFile(f.source, 'utf8')).toBe(f.bytes)
    const sourceLog = join(f.input.legacyHome, 'sessions', f.session)
    const targetLog = join(f.input.accountHome, 'sessions', f.session)
    expect(await readFile(targetLog)).toEqual(await readFile(sourceLog))
    expect((await stat(sourceLog)).ino).not.toBe((await stat(targetLog)).ino)
    const snapshotLog = join(f.input.userData, 'legacy-automation-recovery', 'snapshot', 'sessions', f.session)
    expect((await stat(snapshotLog)).ino).not.toBe((await stat(targetLog)).ino)
    await writeFile(targetLog, 'later account append')
    expect(await readFile(sourceLog)).toEqual(Buffer.from([0, 255, 20, 5]))
    expect(await readFile(snapshotLog)).toEqual(Buffer.from([0, 255, 20, 5]))
  })

  it('does not resurrect tasks deleted after successful migration or copy them into another account', async () => {
    const f = await fixture()
    await recoverLegacyAutomation(f.input)
    await rm(f.destination)
    expect(await recoverLegacyAutomation(f.input)).toBe(0)
    expect(await recoverLegacyAutomation({ ...f.input, accountHome: join(f.input.userData, 'other-account') })).toBe(0)
    await expect(readFile(f.destination)).rejects.toMatchObject({ code: 'ENOENT' })
    expect(f.input.confirm).toHaveBeenCalledTimes(1)
  })

  it('rejects a task identity that JSON validation would discard', async () => {
    const f = await fixture()
    const bytes = document({ ['__proto__']: task('__proto__') })
    await writeFile(f.source, bytes)
    await expect(recoverLegacyAutomation(f.input)).rejects.toMatchObject({ code: 'legacy-automation-recovery-failed' })
    expect(await readFile(f.source, 'utf8')).toBe(bytes)
    await expect(readFile(f.destination)).rejects.toMatchObject({ code: 'ENOENT' })
  })

  it('does not claim ownership or write account files when confirmation is declined', async () => {
    const f = await fixture()
    f.input.confirm.mockResolvedValue(false)
    expect(await recoverLegacyAutomation(f.input)).toBe(0)
    await expect(readFile(f.claim)).rejects.toMatchObject({ code: 'ENOENT' })
    await expect(readFile(f.destination)).rejects.toMatchObject({ code: 'ENOENT' })
  })

  it('leaves a missing store missing without asking for confirmation', async () => {
    const f = await fixture()
    await rm(f.source)
    expect(await recoverLegacyAutomation(f.input)).toBe(0)
    expect(f.input.confirm).not.toHaveBeenCalled()
  })

  it('retains existing account tasks and an independent backup', async () => {
    const f = await fixture()
    const existing = document({ current: task('current') })
    await mkdir(join(f.input.accountHome, 'storages'), { recursive: true })
    await writeFile(f.destination, existing)
    await recoverLegacyAutomation(f.input)
    expect((await f.read()).tables.tasks).toMatchObject({ current: { status: 'active' }, first: { status: 'paused' } })
    expect(await readFile(join(f.input.userData, 'legacy-automation-recovery', 'snapshot', 'account-schedule.json'), 'utf8')).toBe(existing)
  })

  it('refuses duplicate task identities without changing either store', async () => {
    const f = await fixture()
    const existing = document({ first: task('first') })
    await mkdir(join(f.input.accountHome, 'storages'), { recursive: true })
    await writeFile(f.destination, existing)
    await expect(recoverLegacyAutomation(f.input)).rejects.toMatchObject({ name: 'HarnessError', code: 'legacy-automation-recovery-failed' })
    expect(await readFile(f.destination, 'utf8')).toBe(existing)
    expect(await readFile(f.source, 'utf8')).toBe(f.bytes)
  })

  it.each(['{', document({ first: { invalid: true } })])('rejects invalid durable data before claiming an account', async (bytes) => {
    const f = await fixture()
    await writeFile(f.source, bytes)
    await expect(recoverLegacyAutomation(f.input)).rejects.toMatchObject({ code: 'legacy-automation-recovery-failed' })
    expect(f.input.confirm).not.toHaveBeenCalled()
    await expect(readFile(f.destination)).rejects.toMatchObject({ code: 'ENOENT' })
  })

  it('retries a snapshot after a busy source is released, without asking again', async () => {
    const f = await fixture()
    const handle = await open(join(f.input.legacyHome, 'sessions', 'project', 'fixture-session', 'session.lock'), 'a')
    try {
      await tryLockExclusive(handle.fd)
      await expect(recoverLegacyAutomation(f.input)).rejects.toMatchObject({ code: 'legacy-automation-recovery-failed' })
      await expect(recoverLegacyAutomation({ ...f.input, accountHome: join(f.input.userData, 'other') })).rejects.toMatchObject({ code: 'legacy-automation-recovery-failed' })
      await expect(readFile(f.destination)).rejects.toMatchObject({ code: 'ENOENT' })
    } finally { await handle.close() }
    expect(await recoverLegacyAutomation(f.input)).toBe(2)
    expect(f.input.confirm).toHaveBeenCalledTimes(1)
  })

  it('retains conflicting Session generations and retries the prepared snapshot after conflict resolution', async () => {
    const f = await fixture()
    const target = join(f.input.accountHome, 'sessions', f.session)
    await mkdir(join(f.input.accountHome, 'sessions', 'project', 'fixture-session'), { recursive: true })
    await writeFile(target, 'independent account generation')
    await expect(recoverLegacyAutomation(f.input)).rejects.toMatchObject({ code: 'legacy-automation-recovery-failed' })
    expect(await readFile(target, 'utf8')).toBe('independent account generation')
    await expect(readFile(f.destination)).rejects.toMatchObject({ code: 'ENOENT' })
    // The fixture resolves its own conflict; production recovery never removes an existing generation.
    await rm(target)
    expect(await recoverLegacyAutomation(f.input)).toBe(2)
    expect(f.input.confirm).toHaveBeenCalledTimes(1)
  })

  it('does not overwrite account tasks changed while recovery was pending', async () => {
    const f = await fixture()
    const target = join(f.input.accountHome, 'sessions', f.session)
    await mkdir(join(f.input.accountHome, 'sessions', 'project', 'fixture-session'), { recursive: true })
    await writeFile(target, 'conflicting fixture generation')
    await expect(recoverLegacyAutomation(f.input)).rejects.toMatchObject({ code: 'legacy-automation-recovery-failed' })
    await mkdir(join(f.input.accountHome, 'storages'), { recursive: true })
    const edited = document({ newTask: task('newTask') })
    await writeFile(f.destination, edited)
    await expect(recoverLegacyAutomation(f.input)).rejects.toMatchObject({ code: 'legacy-automation-recovery-failed' })
    expect(await readFile(f.destination, 'utf8')).toBe(edited)
  })

  it('recognizes the committed task document if interrupted before marking completion', async () => {
    const f = await fixture()
    await recoverLegacyAutomation(f.input)
    const claim = JSON.parse(await readFile(f.claim, 'utf8')) as Record<string, unknown>
    await writeFile(f.claim, JSON.stringify({ ...claim, phase: 'ready' }))
    await writeFile(join(f.input.accountHome, 'sessions', f.session), 'account append after commit')
    expect(await recoverLegacyAutomation(f.input)).toBe(2)
    expect(JSON.parse(await readFile(f.claim, 'utf8'))).toMatchObject({ phase: 'done' })
  })

  it('rejects a symbolic link in legacy history without publishing tasks', async () => {
    const f = await fixture()
    await symlink(f.source, join(f.input.legacyHome, 'sessions', 'shortcut'))
    await expect(recoverLegacyAutomation(f.input)).rejects.toMatchObject({ code: 'legacy-automation-recovery-failed' })
    await expect(readFile(f.destination)).rejects.toMatchObject({ code: 'ENOENT' })
  })
})
