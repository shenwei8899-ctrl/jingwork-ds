/** Enterprise account settings with an explicitly revealed, transient IAM key. */
import { useEffect, useState } from 'react'
import { Button } from '@deepseek-ai/dsh-client-ui-primitives'
import type { InjectFace, PropsLocale } from '@deepseek-ai/dsh-client-ui-slots'
import css from './JingworkAccountSection.module.css'

/** Native account operations available only to the enterprise settings page. */
export interface JingworkAccountSectionInjected {
  /** Fetch the authenticated user's default key without persisting it. */
  loadKey: () => Promise<string>
}

/** Show the IAM key used by the default knowledge connector.
 * @param props Native credential reader and localized account copy.
 * @returns A masked key field with reveal, copy and retry actions.
 */
export function JingworkAccountSection({ loadKey, t }: InjectFace<JingworkAccountSectionInjected> & PropsLocale<'settings.account'>) {
  const [key, setKey] = useState<string>()
  const [failed, setFailed] = useState(false)
  const [revealed, setRevealed] = useState(false)
  const [copy, setCopy] = useState<'idle' | 'copied' | 'failed'>('idle')
  const [revision, setRevision] = useState(0)
  useEffect(() => {
    let active = true
    setKey(undefined)
    setFailed(false)
    setRevealed(false)
    setCopy('idle')
    void loadKey().then((value) => { if (active) setKey(value) })
      .catch(() => { if (active) setFailed(true) })
    return () => { active = false }
  }, [loadKey, revision])
  return <section className={css.section} aria-label={t('enterpriseAccount')} aria-busy={key === undefined && !failed}>
    <p>{t('enterpriseKeyHint')}</p>
    {failed
      ? <div role="alert"><p>{t('enterpriseKeyFailed')}</p><Button variant="outline" onClick={() => { setRevision(value => value + 1) }}>{t('platformRetry')}</Button></div>
      : key === undefined ? <p role="status">{t('loading')}</p> : <>
        <label className={css.field}>{t('enterpriseKey')}
          <input readOnly autoComplete="off" spellCheck={false} type={revealed ? 'text' : 'password'} value={key} />
        </label>
        <div className={css.actions}>
          <Button variant="outline" onClick={() => { setRevealed(value => !value) }}>{t(revealed ? 'enterpriseKeyHide' : 'enterpriseKeyShow')}</Button>
          <Button variant="outline" onClick={() => {
            void Promise.resolve().then(() => navigator.clipboard.writeText(key))
              .then(() => { setCopy('copied') }).catch(() => { setCopy('failed') })
          }}>{t('enterpriseKeyCopy')}</Button>
          <span role="status">{copy === 'copied' ? t('enterpriseKeyCopied') : copy === 'failed' ? t('copyFailed') : ''}</span>
        </div>
      </>}
  </section>
}
