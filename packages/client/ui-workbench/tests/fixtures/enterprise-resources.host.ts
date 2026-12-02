/** Test-only Loader composition for the production enterprise tool registrations. */
import type { Context } from '@deepseek-ai/cordis'
import { registerEnterpriseMcp } from '../../src/enterprise-resources.ts'

/** Registry required by the production registration. */
export const inject = ['tools']
/** Register the production tools with fixture request limits.
 * @param ctx Loader-owned plugin context.
 */
export function apply(ctx: Context): void {
  registerEnterpriseMcp(ctx, { timeoutMs: 5000, maxBytes: 4096 })
}
