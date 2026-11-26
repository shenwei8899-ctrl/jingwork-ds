/** Skill discovery for every Agent and managed knowledge selection for the general agent. */
import type { Context } from '@deepseek-ai/cordis'
import type { SessionId } from '@deepseek-ai/dsh-session/types'
import type { CommandUiContract } from '@deepseek-ai/dsh-client-ui-commands/client'
import type {} from '@deepseek-ai/dsh-client-ui-conversation/client'
import { IconDataOutlineRegular, IconSkillOutlineRegular } from '@deepseek-ai/dsh-client-ui-primitives'
import { JINGWORK_KNOWLEDGE } from '../connector-catalog.ts'
import { JINGWORK_SKILLS } from './jingwork-skills.ts'

declare module '@deepseek-ai/dsh-api-session-controller/client' {
  interface SessionReferenceSourceMap {
    /** A composer resource catalog request retaining its current Session. */
    workbenchResources: unknown
  }
}

/** Register searchable resource menus without loading Skill instruction bodies.
 * @param ctx Browser context with command UI, retained Sessions and resource Remotes.
 */
export function registerSessionResources(ctx: Context): void {
  const command: CommandUiContract = ctx.commandUi
  const t = ctx.locale.bind('workbench')
  const skillsAvailable = ({ sessionId }: { sessionId: SessionId }): boolean =>
    ctx.sessions.list.getSnapshot().byId[sessionId] !== undefined || ctx.sessions.subagentAddress(sessionId) !== undefined
  const knowledgeAvailable = ({ sessionId }: { sessionId: SessionId }): boolean =>
    ctx.sessions.subagentAddress(sessionId) === undefined
    && ctx.sessions.list.getSnapshot().byId[sessionId]?.projectionValues?.agentPreset === 'workbench-jingwork-general'
  const requireAvailable = (sessionId: SessionId, kind: 'skills' | 'knowledge'): void => {
    if (!(kind === 'skills' ? skillsAvailable : knowledgeAvailable)({ sessionId })) throw new Error(t('sessionResourcesUnavailable'))
  }
  const insert = (sessionId: SessionId, name: 'skills' | 'knowledge', text: string): void => {
    requireAvailable(sessionId, name)
    const scope = ctx.sessions.scope(sessionId)
    if (scope === undefined) throw new Error(t('sessionResourcesUnavailable'))
    const state = ctx.conversation.input.for(scope).state.getSnapshot()
    const token = `/${name}`
    // Slash invocation replaces its leading command; the + menu prepends to the draft.
    const end = state.draft.startsWith(token) && /^\s|^$/.test(state.draft.slice(token.length))
      ? token.length + (state.draft[token.length] === ' ' ? 1 : 0) : 0
    const accepted = scope.bail(scope, 'slash/input-insert-text', {
      text, span: { start: 0, end, draftRev: state.draftRev },
    })
    if (accepted !== true) throw new Error(t('sessionResourcesInsertFailed'))
  }
  ctx.effect(() => command.register({
    name: 'skills', label: () => t('sessionSkills'), description: () => t('sessionSkillsHint'),
    icon: IconSkillOutlineRegular, section: 'add', available: skillsAvailable,
    ui: {
      kind: 'popupSelect',
      searchLabels: () => ({ placeholder: t('sessionSkillsSearch'), empty: t('sessionSkillsEmpty'), noResults: t('sessionResourcesNoResults') }),
      options: async ({ sessionId }, signal) => {
        requireAvailable(sessionId, 'skills')
        try {
          return await ctx.sessions.using(sessionId, { source: 'workbenchResources', signal }, async (reference) => {
            signal.throwIfAborted()
            if (reference.binding.session.getSnapshot().openState !== 'open') throw new Error('Session is not open')
            const result = await ctx.remote.skills.list({ sessionId }, signal)
            signal.throwIfAborted()
            requireAvailable(sessionId, 'skills')
            if (!result.ok) throw new Error('Skill catalog request failed')
            return result.value.skills.map((skill) => {
              const bundled = JINGWORK_SKILLS.find(item => item.slug === skill.name)
              return {
                id: skill.name,
                label: bundled === undefined ? skill.name : t(bundled.nameKey),
                detail: `${skill.name} · ${bundled === undefined ? skill.description : t(bundled.descriptionKey)}`,
                group: bundled === undefined
                  ? { name: 'other', label: t('sessionOtherSkills') }
                  : { name: bundled.category, label: t(`jingworkCategory_${bundled.category}`) },
              }
            })
          })
        } catch (_error: unknown) {
          // Remote bodies and filesystem paths are excluded from the menu's retry notice.
          throw new Error(t('sessionSkillsFailed'))
        }
      },
      onSelect: (option, { sessionId }) => { insert(sessionId, 'skills', `/${option.id} `) },
    },
  }), 'workbench: session Skills menu')
  ctx.effect(() => command.register({
    name: 'knowledge', label: () => t('sessionKnowledge'), description: () => t('sessionKnowledgeHint'),
    icon: IconDataOutlineRegular, section: 'add', available: knowledgeAvailable,
    ui: {
      kind: 'popupSelect',
      searchLabels: () => ({ placeholder: t('sessionKnowledgeSearch'), empty: t('sessionKnowledgeEmpty'), noResults: t('sessionResourcesNoResults') }),
      options: async ({ sessionId }, signal) => {
        requireAvailable(sessionId, 'knowledge')
        try {
          const result = await ctx.remote.workbenchConnectors.listKnowledge(JINGWORK_KNOWLEDGE.url, JINGWORK_KNOWLEDGE.slug, signal)
          signal.throwIfAborted()
          requireAvailable(sessionId, 'knowledge')
          if (!result.ok || result.value.status !== 'ready') throw new Error('Knowledge catalog request failed')
          return result.value.bases.map(base => ({ id: base.id, label: base.name, detail: base.description }))
        } catch (_error: unknown) {
          // Gateway bodies may contain secrets; only localized recovery text reaches the view.
          throw new Error(t('sessionKnowledgeFailed'))
        }
      },
      onSelect: (option, { sessionId }) => {
        insert(sessionId, 'knowledge', t('sessionKnowledgePrompt', { name: option.label, id: option.id }))
      },
    },
  }), 'workbench: session knowledge menu')
  const dismiss = (): void => { command.dismiss('skills'); command.dismiss('knowledge') }
  ctx.remote.$on('agent-preset/selected', dismiss)
  ctx.remote.$on('plugin-manager/changed', dismiss)
  ctx.on('connection/reset', dismiss)
  ctx.effect(() => dismiss, 'workbench: resource menu lifetime')
}
