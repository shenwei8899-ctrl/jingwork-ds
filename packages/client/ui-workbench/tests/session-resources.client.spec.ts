/** Resource menus follow the active composition and preserve composer text through guarded edits. */
import { Context } from '@deepseek-ai/cordis'
import { TestSessions } from '@deepseek-ai/dsh-client-test-runtime'
import type { CommandContribution } from '@deepseek-ai/dsh-client-ui-commands/client'
import type { InsertTextRequest } from '@deepseek-ai/dsh-client-ui-conversation/client'
import type { SessionId } from '@deepseek-ai/dsh-session/types'
import { expect, it, onTestFinished, vi } from 'vitest'
import { registerSessionResources } from '../src/client/session-resources.ts'

vi.mock('../src/client/jingwork-skills.ts', () => ({ JINGWORK_SKILLS: [
  { slug: 'meeting-note-summarizer', category: 'office', nameKey: 'jingworkMeetingNoteSummarizerName', descriptionKey: 'jingworkMeetingNoteSummarizerDescription' },
] }))

async function fixture() {
  const ctx = new Context()
  const sessions = new TestSessions(async (action) => { await action() }, ctx)
  ctx.provide('sessions', sessions)
  onTestFinished(async () => { await sessions.disposeScopes(); await ctx.fiber.dispose() })
  await sessions.add({ id: 'general', summary: { projectionValues: { agentPreset: 'workbench-jingwork-general' } } })
  await sessions.add({ id: 'standard', summary: { projectionValues: { agentPreset: 'standard' } } })
  const sessionId = 'general' as SessionId
  const scope = sessions.retainFor(ctx, sessionId).binding.ctx
  const state = { draft: '已有内容', draftRev: 4 }
  ctx.provide('conversation', { input: { for: () => ({ state: { getSnapshot: () => state } }) } } as never)
  const edits: InsertTextRequest[] = []
  scope.on('slash/input-insert-text', (request) => { edits.push(request); return true })
  const contributions = new Map<string, CommandContribution>()
  const dismiss = vi.fn()
  ctx.provide('commandUi', {
    register: (row: CommandContribution) => { contributions.set(row.name, row); return () => { contributions.delete(row.name) } }, dismiss,
  } as never)
  ctx.provide('locale', { bind: () => (key: string) => key } as never)
  const skills = vi.fn().mockResolvedValue({ ok: true, value: { skills: [
    { name: 'meeting-note-summarizer', description: 'Meeting notes', modelInvocable: true },
    { name: 'published-demo', description: 'Shared reference', modelInvocable: false },
  ] } })
  const knowledge = vi.fn().mockResolvedValue({ ok: true, value: { status: 'ready', bases: [
    { id: 'authorized', name: 'Authorized knowledge', description: 'Account catalog' },
  ] } })
  const events = new Map<string, () => void>()
  ctx.provide('remote', { skills: { list: skills }, workbenchConnectors: { listKnowledge: knowledge },
    $on: (name: string, callback: () => void) => { events.set(name, callback); return () => { events.delete(name) } },
  } as never)
  registerSessionResources(ctx)
  const menu = (name: string) => {
    const row = contributions.get(name)
    if (row?.ui.kind !== 'popupSelect') throw new Error('Missing resource menu')
    return { row, ui: row.ui }
  }
  return { ctx, sessions, sessionId, state, edits, menu, skills, knowledge, events, dismiss, contributions }
}

it('shows every Agent’s catalog, localizes bundled metadata and inserts the invocation without replacing the draft', async () => {
  const f = await fixture()
  const { row, ui } = f.menu('skills')
  expect(row.section).toBe('add')
  expect(row.available({ sessionId: f.sessionId })).toBe(true)
  expect(row.available({ sessionId: 'standard' as SessionId })).toBe(true)
  expect(row.available({ sessionId: 'missing' as SessionId })).toBe(false)
  await ui.options({ sessionId: 'standard' as SessionId }, new AbortController().signal)
  expect(f.skills).toHaveBeenCalledWith({ sessionId: 'standard' }, expect.any(AbortSignal))
  const rows = await ui.options({ sessionId: f.sessionId }, new AbortController().signal)
  expect(rows[0]).toMatchObject({ id: 'meeting-note-summarizer', label: 'jingworkMeetingNoteSummarizerName', group: { name: 'office' } })
  expect(rows[1]).toMatchObject({ id: 'published-demo', detail: 'published-demo · Shared reference' })
  expect(f.skills).toHaveBeenCalledWith({ sessionId: f.sessionId }, expect.any(AbortSignal))
  if (rows[0] === undefined) throw new Error('Missing meeting Skill')
  await ui.onSelect(rows[0], { sessionId: f.sessionId })
  expect(f.state.draft).toBe('已有内容')
  expect(f.edits).toEqual([{ text: '/meeting-note-summarizer ', span: { start: 0, end: 0, draftRev: 4 } }])
  f.state.draft = '/skills 已有内容'
  await ui.onSelect(rows[0], { sessionId: f.sessionId })
  expect(f.edits[1]?.span).toEqual({ start: 0, end: 8, draftRev: 4 })
})

it('reads only managed MCP knowledge, retries failures without caching and refuses stale selections after a preset change', async () => {
  const f = await fixture()
  const { ui } = f.menu('knowledge')
  const signal = new AbortController().signal
  await expect(ui.options({ sessionId: f.sessionId }, signal)).resolves.toEqual([
    { id: 'authorized', label: 'Authorized knowledge', detail: 'Account catalog' },
  ])
  expect(f.knowledge).toHaveBeenCalledWith('https://aim.hnjing.com/linker/mcp-servers/know-kb-read', 'jingwork-knowledge', signal)
  f.knowledge.mockResolvedValueOnce({ ok: true, value: { status: 'failed', bases: [] } })
  await expect(ui.options({ sessionId: f.sessionId }, signal)).rejects.toThrow('sessionKnowledgeFailed')
  await expect(ui.options({ sessionId: f.sessionId }, signal)).resolves.toHaveLength(1)
  const aborted = new AbortController(); aborted.abort()
  await expect(ui.options({ sessionId: f.sessionId }, aborted.signal)).rejects.toThrow('sessionKnowledgeFailed')
  await f.sessions.updateSummary('general', { projectionValues: { agentPreset: 'standard' } })
  expect(f.menu('skills').row.available({ sessionId: f.sessionId })).toBe(true)
  expect(f.menu('knowledge').row.available({ sessionId: f.sessionId })).toBe(false)
  expect(() => ui.onSelect({ id: 'authorized', label: 'Authorized knowledge' }, { sessionId: f.sessionId }))
    .toThrow('sessionResourcesUnavailable')
  expect(f.edits).toEqual([])
  f.events.get('agent-preset/selected')?.()
  expect(f.dismiss.mock.calls).toEqual([['skills'], ['knowledge']])
})
