/** Host Loader entry declaring the Models credential-onboarding choice; onboarding belongs to the Client. */
import type { Context } from '@deepseek-ai/cordis'
import z from '@deepseek-ai/schemastery'
import type { ModelsConfig } from './types.ts'
import type {} from '@deepseek-ai/dsh-settings'

/** Credential-onboarding choice synced to the browser. */
export type Config = ModelsConfig

/** Credential-onboarding choice synced to the browser. */
export const Config = z.object({
  credentialOnboarding: z.boolean().default(true).volatile(),
  jingworkSetupComplete: z.boolean().default(false).volatile(),
})

/**
 * Keep the JingWork progress field out of generated settings cards. The browser receives volatile Config fields.
 * @param ctx - Host context providing settings metadata.
 * @param _config - Validated options, synchronized to the browser by the Loader.
 */
export function apply(ctx: Context, _config: Config): void {
  ctx.inject(['settings'], (scope) => {
    scope.effect(() => scope.settings.configure({ auto: false }, ctx.fiber))
  })
}
