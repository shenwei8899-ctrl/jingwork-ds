/** Adjacent project and Jingwork libraries with category filtering and complete-package installation. */
import { useMemo, useState } from 'react'
import { Button, Modal, IconAppsAddOutlineRegular } from '@deepseek-ai/dsh-client-ui-primitives'
import { TextSearchIndex } from '@deepseek-ai/dsh-util-text-search'
import type { PropsLocale } from '@deepseek-ai/dsh-client-ui-slots'
import type { WorkbenchSkill } from '../types.ts'
import type { WorkbenchKey } from './locales.ts'
import { BuiltinSkills } from './BuiltinSkills.tsx'
import { builtinSkills } from './builtin-skills.ts'
import { JINGWORK_SKILLS, JINGWORK_SKILL_CATEGORIES } from './jingwork-skills.ts'
import { parseBundledSkill } from './skill-upload.ts'
import cardStyles from './card.module.css'
import css from './page.module.css'

type Category = typeof JINGWORK_SKILL_CATEGORIES[number]
/** Resolve the locale-owned label for one exact category. */
const categoryKey = (value: Category): WorkbenchKey => `jingworkCategory_${value}`
type Props = Pick<PropsLocale<'workbench'>, 't'> & {
  query: string
  installed: readonly { slug: string }[]
  disabled: boolean
  install: (skill: WorkbenchSkill) => Promise<WorkbenchKey | null>
}

/** Render bundled catalogs; installation creates a user-owned local copy without running resources.
 * @param props Search, current local identities, localized copy and revision-fenced save callback.
 * @returns Library selectors, category filters, skill cards and read-only details.
 */
export function SkillLibraries({ t, query, installed, disabled, install }: Props) {
  const [library, setLibrary] = useState<'builtin' | 'jingwork'>('builtin')
  const [category, setCategory] = useState<Category | 'all'>('all')
  const [selected, setSelected] = useState<typeof JINGWORK_SKILLS[number] | null>(null)
  const [pending, setPending] = useState<string | null>(null)
  const [error, setError] = useState<WorkbenchKey | null>(null)
  const index = useMemo(() => new TextSearchIndex(JINGWORK_SKILLS, skill => ({
    fuzzy: [skill.slug, t(skill.nameKey), t(categoryKey(skill.category))],
    substring: [t(skill.descriptionKey)],
  })), [t])
  const matching = index.search(query).filter(skill => category === 'all' || skill.category === category)
  const localExists = (slug: string) => installed.some(skill => skill.slug === slug)
  const installSkill = async (entry: typeof JINGWORK_SKILLS[number]) => {
    setPending(entry.slug)
    setError(null)
    try {
      const response = await fetch(new URL(entry.archive, document.baseURI))
      if (!response.ok) { setError('jingworkSkillInstallError'); return }
      const skill = await parseBundledSkill(new Uint8Array(await response.arrayBuffer()))
      if (skill.slug !== entry.slug) { setError('jingworkSkillInstallError'); return }
      setError(await install({ ...skill, name: t(entry.nameKey) }))
    } catch (_cause) {
      // Loading or decoding cannot publish a partial Skill; Settings owns save failures.
      setError('jingworkSkillInstallError')
    } finally {
      setPending(null)
    }
  }
  return <>
    <div className={css.skillLibraryTabs} role="group" aria-label={t('skillLibraries')}>
      <Button variant={library === 'builtin' ? 'primary' : 'ghost'} aria-pressed={library === 'builtin'}
        onClick={() => { setLibrary('builtin') }}>
        {t('builtinSkills')} <span>{builtinSkills().length}</span>
      </Button>
      <Button variant={library === 'jingwork' ? 'primary' : 'ghost'} aria-pressed={library === 'jingwork'}
        onClick={() => { setLibrary('jingwork') }}>
        {t('jingworkSkills')} <span>{JINGWORK_SKILLS.length}</span>
      </Button>
    </div>
    {library === 'builtin' ? <BuiltinSkills t={t} query={query} showHeading={false} /> : (
      <section className={css.skillCatalog} aria-label={t('jingworkSkills')}>
        <p className={css.skillHint}>{t('jingworkSkillHint')}</p>
        <div className={css.skillCategories} role="group" aria-label={t('skillCategory')}>
          {(['all', ...JINGWORK_SKILL_CATEGORIES] as const).map(value => (
            <Button key={value} variant={category === value ? 'primary' : 'outline'} aria-pressed={category === value}
              onClick={() => { setCategory(value) }}>
              {t(value === 'all' ? 'allSkills' : categoryKey(value))}
              <span>{value === 'all' ? JINGWORK_SKILLS.length : JINGWORK_SKILLS.filter(skill => skill.category === value).length}</span>
            </Button>
          ))}
        </div>
        {error && <p role="alert" className={css.error}>{t(error)}</p>}
        <div className={css.skillGrid}>
          {matching.map(skill => <article key={skill.slug} data-jingwork-skill={skill.slug}
            className={`${cardStyles.surface} ${cardStyles.catalogSurface} ${css.card} ${css.skillCard}`}>
            <div className={css.skillCardHeader}>
              <span className={css.skillIcon} aria-hidden="true"><IconAppsAddOutlineRegular size={26} /></span>
              <div className={css.skillIdentity}>
                <h3 className={css.skillTitle}>{t(skill.nameKey)}</h3>
                <span className={css.skillBadge}>{t(categoryKey(skill.category))}</span>
              </div>
            </div>
            <p className={`${css.skillDescription} ${css.jingworkSkillDescription}`}>{t(skill.descriptionKey)}</p>
            <div className={css.skillFooter}>
              <Button onClick={() => { setSelected(skill) }}>{t('viewSkillDetails')}</Button>
              <Button variant="outline" disabled={disabled || pending !== null || localExists(skill.slug)}
                onClick={() => { void installSkill(skill) }}>
                {t(localExists(skill.slug) ? 'jingworkSkillInstalled' : pending === skill.slug ? 'jingworkSkillInstalling' : 'serverSkillInstall')}
              </Button>
            </div>
          </article>)}
        </div>
        {!matching.length && <p className={css.empty}>{t('noResults')}</p>}
      </section>
    )}
    <Modal open={selected !== null} className={`${css.skillModal}`} title={t('skillDetails')} closeLabel={t('close')}
      onClose={() => { setSelected(null) }} footer={<Button onClick={() => { setSelected(null) }}>{t('close')}</Button>}>
      {selected && <div className={`${css.form} ${css.skillForm} ${css.builtinSkillDetails}`}>
        <h3>{t(selected.nameKey)}</h3>
        <code>{selected.slug}</code>
        <p>{t(selected.descriptionKey)}</p>
        <dl><dt>{t('skillCategory')}</dt><dd>{t(categoryKey(selected.category))}</dd></dl>
        <p className={css.skillHint}>{t('jingworkSkillHint')}</p>
      </div>}
    </Modal>
  </>
}
