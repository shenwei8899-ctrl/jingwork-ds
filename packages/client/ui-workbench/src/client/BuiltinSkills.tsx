/** Read-only repository skill descriptions, localized independently from instruction files. */
import { useState } from 'react'
import { Button, Modal, IconAppsAddOutlineRegular } from '@deepseek-ai/dsh-client-ui-primitives'
import type { PropsLocale } from '@deepseek-ai/dsh-client-ui-slots'
import { builtinSkills } from './builtin-skills.ts'
import { BUILTIN_SKILL_COPY } from './builtin-skill-copy.ts'
import cardStyles from './card.module.css'
import css from './page.module.css'

type Props = Pick<PropsLocale<'workbench'>, 't'> & { query: string; showHeading?: boolean }

/** Render packaged repository skill metadata without altering the session's invocable catalog.
 * @param props Localized labels and the page's search query.
 * @returns Built-in skill cards and their description dialog.
 */
export function BuiltinSkills({ t, query, showHeading = true }: Props) {
  const [selectedName, setSelectedName] = useState<string | null>(null)
  const catalog = builtinSkills()
  const skills = Object.entries(BUILTIN_SKILL_COPY).flatMap(([name, copy]) => {
    const skill = catalog.find(item => item.name === name)
    return skill === undefined ? [] : [{ ...skill, title: t(copy.nameKey), summary: t(copy.descriptionKey) }]
  })
  const matching = skills.filter(skill =>
    `${skill.name} ${skill.title} ${skill.summary} ${skill.description}`
      .toLocaleLowerCase()
      .includes(query.trim().toLocaleLowerCase()),
  )
  const selected = skills.find(skill => skill.name === selectedName)
  return (
    <>
      <section className={css.skillCatalog} aria-label={t('builtinSkills')}>
        {showHeading && <div className={css.skillSectionHeader}>
          <h2>{t('builtinSkills')}</h2>
          <span>{skills.length}</span>
        </div>}
        <p className={css.skillHint}>{t('builtinSkillHint')}</p>
        <div className={css.skillGrid}>
          {matching.map(skill => (
            <article className={`${cardStyles.surface} ${cardStyles.catalogSurface} ${css.card} ${css.skillCard}`} key={skill.name} data-builtin-skill={skill.name}>
              <div className={css.skillCardHeader}>
                <span className={css.skillIcon} aria-hidden="true"><IconAppsAddOutlineRegular size={26} /></span>
                <div className={css.skillIdentity}>
                  <h3 className={css.skillTitle}>{skill.title}</h3>
                  <span className={css.skillBadge}>{t('builtinSkillLabel')}</span>
                </div>
              </div>
              <p className={css.skillDescription}>{skill.summary}</p>
              <div className={css.skillFooter}>
                <Button onClick={() =>{  setSelectedName(skill.name) }}>{t('viewSkillDetails')}</Button>
              </div>
            </article>
          ))}
        </div>
        {!matching.length && <p className={css.empty}>{t('noResults')}</p>}
      </section>
      <Modal
        open={selected !== undefined}
        className={`${css.skillModal}`}
        onClose={() =>{  setSelectedName(null) }}
        title={t('skillDetails')}
        closeLabel={t('close')}
        footer={<Button onClick={() => { setSelectedName(null) }}>{t('close')}</Button>}
      >
        {selected && (
          <div className={`${css.form} ${css.skillForm} ${css.builtinSkillDetails}`}>
            <h3>{selected.title}</h3>
            <code>{selected.name}</code>
            <p>{selected.summary}</p>
            <dl>
              <dt>{t('skillSource')}</dt>
              <dd>{selected.path}</dd>
              <dt>{t('skillManualInvocation')}</dt>
              <dd>{t(selected.userInvocable ? 'skillSupported' : 'skillNotSupported')}</dd>
              <dt>{t('skillModelInvocation')}</dt>
              <dd>{t(selected.modelInvocable ? 'skillSupported' : 'skillNotSupported')}</dd>
            </dl>
            <p className={css.skillHint}>{t('builtinSkillAvailability')}</p>
          </div>
        )}
      </Modal>
    </>
  )
}
