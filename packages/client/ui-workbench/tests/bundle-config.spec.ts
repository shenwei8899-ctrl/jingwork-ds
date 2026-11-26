/** Host bundling must not load the Client-phase Skill archive parser. */
import { expect, it, vi } from 'vitest'
import type { UserConfig } from 'tsdown'

vi.mock('../build/jingwork-skills.ts', () => {
  throw new Error('The Skill catalog requires completed Host artifacts')
})

it('skips the Skill catalog while bundling the Host face', async () => {
  // Native build configurations load outside the application compiler faces.
  const configurationUrl = new URL('../tsdown.config.ts', import.meta.url).href
  const { default: configure }: { default: (options: Pick<UserConfig, 'env'>) => Promise<UserConfig[]> } = await import(configurationUrl)
  await expect(configure({ env: { DSH_BUILD_FACE: 'host' } })).resolves.toEqual([{ entry: '' }])
})
