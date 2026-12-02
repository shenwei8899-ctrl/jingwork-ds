/** Backend-owned Skill catalogs with category filters, details and optional personal copies. */
import { useState } from 'react'
import { Button, Modal, IconAppsAddOutlineRegular } from '@deepseek-ai/dsh-client-ui-primitives'
import type { PropsLocale } from '@deepseek-ai/dsh-client-ui-slots'
import type { EnterpriseSkillCard, ServerSkillId } from '../types.ts'
import type { WorkbenchKey } from './locales.ts'
import cardStyles from './card.module.css'
import css from './page.module.css'

type Props = Pick<PropsLocale<'workbench'>, 't'> & {
  skills: readonly EnterpriseSkillCard[]
  query: string
  loading: boolean
  failed: boolean
  refresh: () => Promise<void>
  installed: readonly { slug: string }[]
  disabled: boolean
  install?: (id: ServerSkillId) => Promise<WorkbenchKey | null>
}

/** Render server-supplied library names and categories without importing a compiled catalog.
 * @param props Current catalog, profile-owned copies and revision-fenced installation.
 * @returns Searchable libraries and a full-description dialog.
 */
export function EnterpriseSkillLibraries({ t, skills, query, loading, failed, refresh, installed, disabled, install }: Props) {
  const [categories, setCategories] = useState<Record<string, string>>({})
  const [selectedId, setSelectedId] = useState<ServerSkillId | null>(null)
  const [pending, setPending] = useState<ServerSkillId | null>(null)
  const [error, setError] = useState<WorkbenchKey | null>(null)
  const selected = skills.find(skill => skill.id === selectedId)
  const groups = new Map<string, EnterpriseSkillCard[]>()
  for (const skill of skills) {
    const title = skill.library ?? ''
    const group = groups.get(title) ?? []
    group.push(skill)
    groups.set(title, group)
  }
  if (!groups.size) groups.set('', [])
  const installSkill = async (id: ServerSkillId) => {
    if (install === undefined) return
    setPending(id)
    setError(null)
    try { setError(await install(id)) }
    catch (_error) { setError('serverSkillInstallError') }
    finally { setPending(null) }
  }
  return <>
    {loading && <p role="status" className={css.skillHint}>{t('sharedSkillsLoading')}</p>}
    {failed && <p role="alert" className={css.error}>{t('serverSkillsError')}</p>}
    {error && <p role="alert" className={css.error}>{t(error)}</p>}
    {[...groups].sort(([a], [b]) => Number(!a) - Number(!b)).map(([library, rows]) => {
      const title = library || t('serverSkills')
      const options = [...new Set(rows.map(skill => skill.category).filter(value => value !== undefined))]
      const chosen = categories[library] ?? ''
      const category = options.includes(chosen) ? chosen : ''
      const search = query.trim().toLocaleLowerCase()
      const matching = rows.filter(skill => (!category || skill.category === category)
        && `${skill.slug} ${skill.name} ${skill.description} ${skill.category ?? ''}`.toLocaleLowerCase().includes(search))
      return <section className={css.skillCatalog} aria-label={title} key={library}>
        <div className={css.skillSectionHeader}><h2>{title}</h2><span>{rows.length}</span>
          <Button disabled={loading} onClick={() => { void refresh() }}>{t('refresh')}</Button>
        </div>
        <p className={css.skillHint}>{t('enterpriseResourceHint')}</p>
        {options.length > 0 && <div className={css.skillCategories} role="group" aria-label={t('skillCategory')}>
          {['', ...options].map(value => <Button key={value} variant={category === value ? 'primary' : 'outline'}
            aria-pressed={category === value} onClick={() => { setCategories(current => ({ ...current, [library]: value })) }}>
            {value || t('allSkills')} <span>{value ? rows.filter(skill => skill.category === value).length : rows.length}</span>
          </Button>)}
        </div>}
        <div className={css.skillGrid}>
          {matching.map(skill => <article key={skill.id} data-enterprise-skill={skill.slug}
            className={`${cardStyles.surface} ${cardStyles.catalogSurface} ${css.card} ${css.skillCard}`}>
            <div className={css.skillCardHeader}>
              <span className={css.skillIcon} aria-hidden="true"><IconAppsAddOutlineRegular size={26} /></span>
              <div className={css.skillIdentity}><h3 className={css.skillTitle}>{skill.name}</h3>
                <span className={css.skillBadge}>{skill.category ?? `/${skill.slug}`}</span>
              </div>
            </div>
            <p className={`${css.skillDescription} ${css.jingworkSkillDescription}`}>{skill.description}</p>
            <div className={css.skillFooter}>
              <Button onClick={() => { setSelectedId(skill.id) }}>{t('viewSkillDetails')}</Button>
              <span className={css.skillBadge}>{t(skill.available === false
                ? skill.unavailableReason === 'backend-runtime' ? 'enterpriseSkillBackendOnly' : 'enterpriseSkillIncompatible'
                : 'enterpriseResourceReady')}</span>
              {install !== undefined && skill.available !== false && <Button variant="outline"
                disabled={disabled || pending !== null || installed.some(local => local.slug === skill.slug)}
                onClick={() => { void installSkill(skill.id) }}>
                {t(installed.some(local => local.slug === skill.slug) ? 'jingworkSkillInstalled'
                  : pending === skill.id ? 'jingworkSkillInstalling' : 'serverSkillInstall')}
              </Button>}
            </div>
          </article>)}
        </div>
        {!loading && !failed && !matching.length && <p className={css.empty}>{t(rows.length ? 'noResults' : 'serverSkillsEmpty')}</p>}
      </section>
    })}
    <Modal open={selected !== undefined} className={`${css.skillModal}`} title={t('skillDetails')} closeLabel={t('close')}
      onClose={() => { setSelectedId(null) }} footer={<Button onClick={() => { setSelectedId(null) }}>{t('close')}</Button>}>
      {selected && <div className={`${css.form} ${css.skillForm} ${css.builtinSkillDetails}`}>
        <h3>{selected.name}</h3><code>/{selected.slug}</code><p>{selected.description}</p>
        {selected.category && <dl><dt>{t('skillCategory')}</dt><dd>{selected.category}</dd></dl>}
        <p className={css.skillHint}>{t('enterpriseResourceHint')}</p>
      </div>}
    </Modal>
  </>
}
