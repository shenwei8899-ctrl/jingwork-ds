/** Sidebar menu for the account validated by the native Jingwork login. */
import { useRef, useState } from 'react'
import {
  Menu, Toast, IconUserOutlineMedium, IconSettingsOutlineMedium, IconDataOutlineMedium, IconQuestionOutlineMedium, IconLinkOutlineMedium,
} from '@deepseek-ai/dsh-client-ui-primitives'
import type { HostObservable, InjectFace, PropsLocale, PropsRuntime } from '@deepseek-ai/dsh-client-ui-slots'
import { LogoutIcon } from './LogoutIcon.tsx'
import css from './AccountMenu.module.css'

/** Public native account presentation and enterprise sign-out operation. */
export interface JingworkAccountMenuInjected {
  /** Native account name, without credentials. */
  hooks: { identity: HostObservable<string | null> }
  /** Revoke enterprise platform sessions and restart native sign-in. */
  signOut: () => Promise<void>
  /** Open the deployment’s IAM user-key console in the system browser; rejects if opening fails. */
  openUserKeys: () => Promise<void>
  /** Whether the installed product registers the JingWork getting-started guide. */
  guideAvailable: boolean
}

/** Render the Jingwork account and shared application settings.
 * @param props Settings navigation and native account operations.
 * @returns Sidebar account launcher.
 */
export function JingworkAccountMenu({
  wide, openSettings, openSection, openOnboarding, settingsShortcut, useIdentity, signOut, openUserKeys, guideAvailable, t,
}: PropsRuntime<'settings.launcher'> & PropsLocale<'settings.account'> & InjectFace<JingworkAccountMenuInjected>) {
  const name = useIdentity(value => value)
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const [failed, setFailed] = useState<'signout' | 'keys' | null>(null)
  const trigger = useRef<HTMLButtonElement>(null)
  return <div className={css.root}>
    {failed && <Toast text={t(failed === 'keys' ? 'enterpriseUserKeysFailed' : 'enterpriseSignOutFailed')} onDone={() => { setFailed(null) }} />}
    <Menu open={open} side="top" portal autoFocus className={css.anchor}
      anchor={<button ref={trigger} type="button" className={css.trigger} data-collapsed={!wide}
        aria-label={t('menu')} aria-haspopup="menu" aria-expanded={open} onClick={() => { setOpen(value => !value) }}>
        <IconUserOutlineMedium size={16} />
        {wide && <span className={css.label}>{name ?? t('loading')}</span>}
      </button>}
      items={[
        { id: 'settings', label: t('settings'), icon: <IconSettingsOutlineMedium size={16} />,
          ...(settingsShortcut === undefined ? {} : { shortcut: settingsShortcut }) },
        { id: 'models', label: t('modelSettings'), icon: <IconDataOutlineMedium size={16} /> },
        { id: 'keys', label: t('enterpriseUserKeys'), icon: <IconLinkOutlineMedium size={16} /> },
        ...(guideAvailable ? [{ id: 'guide', label: t('usageGuide'), icon: <IconQuestionOutlineMedium size={16} /> }] : []),
        { id: 'signout', label: t('enterpriseSignOut'), icon: <LogoutIcon />, disabled: busy },
      ]}
      onClose={() => { setOpen(false) }} onSelect={(id) => {
        setOpen(false)
        if (id === 'settings') { trigger.current?.focus(); openSettings(); return }
        if (id === 'models') { trigger.current?.focus(); openSection('models'); return }
        if (id === 'guide') { trigger.current?.focus(); openOnboarding('jingwork-setup'); return }
        if (id === 'keys') {
          trigger.current?.focus()
          void openUserKeys().catch(() => { setFailed('keys') })
          return
        }
        setBusy(true)
        void signOut().catch(() => { setFailed('signout') }).finally(() => { setBusy(false) })
      }} />
  </div>
}
