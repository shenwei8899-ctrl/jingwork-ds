/** JingWork identity shared by the expanded sidebar and collapsed rail. */
import type { SidebarBrandMarkOwnerProps } from '@deepseek-ai/dsh-client-ui-sidebar/client'
import type { PropsLocale } from '@deepseek-ai/dsh-client-ui-slots'
import jingworkMark from './assets/jingwork-agent.png'
import jingworkWordmark from './assets/jingwork-wordmark-blue.png'
import welcomeVideo from './assets/jingwork-welcome.webm'
import welcomePoster from './assets/jingwork-welcome.png'
import css from './brand.module.css'

/** Render the existing JingWork whale artwork at the size requested by the sidebar.
 * @param props Sidebar mark geometry.
 * @returns JingWork brand image.
 */
export function JingworkBrandMark({ size }: SidebarBrandMarkOwnerProps) {
  return <img src={jingworkMark} width={size} height={size} alt="" className={css.mark} />
}

/** Render 小竞同学's one-line wordmark and companion label.
 * @param props Workbench locale binding.
 * @returns the 小竞同学 brand name.
 */
export function JingworkBrandName({ t }: PropsLocale<'workbench'>) {
  return <span className={css.name}>
    <span className={css.title}>{t('brandTitle')}</span>
    <span className={css.subtitle}>{t('brandSubtitle')}</span>
  </span>
}

/** Replace the expanded Desktop sidebar identity with the supplied transparent artwork.
 * @param props Workbench locale binding.
 * @returns The original blue logo without a background fill.
 */
export function JingworkSidebarLogo({ t }: PropsLocale<'workbench'>) {
  return <img src={jingworkWordmark} alt={t('brandTitle')} width={176} height={44}
    className={css.sidebarLogo} data-jingwork-sidebar-logo />
}

/** Render the decorative new-session animation without taking composer focus.
 * @returns A silent looping video with a transparent background; reduced-motion users see its poster.
 */
export function JingworkWelcomeVideo() {
  return (
    <video
      className={css.welcomeVideo}
      autoPlay
      loop
      muted
      playsInline
      preload="none"
      poster={welcomePoster}
      aria-hidden="true"
      tabIndex={-1}
      width={160}
      height={90}
    >
      <source src={welcomeVideo} type="video/webm" media="(prefers-reduced-motion: no-preference)" />
    </video>
  )
}
