import { dirname, join } from 'node:path'
import { createRequire } from 'node:module'
import type { UserConfig } from 'tsdown'
import { clientBundle } from '../tsdown.client.ts'
import { readBuiltinSkillCatalog } from './build/builtin-skills.ts'
import { BUILTIN_SKILL_COPY } from './src/client/builtin-skill-copy.ts'

const bundle = clientBundle(import.meta.dirname, ['lib/types/index.js'])

export default async (options: Parameters<typeof bundle>[0]): Promise<UserConfig[]> => {
  const configs = bundle(options)
  if (!configs.some(config => config.platform === 'node')) return configs
  const { readJingworkSkillCatalog } = await import('./build/jingwork-skills.ts')
  const jingworkSkills = await readJingworkSkillCatalog(join(import.meta.dirname, 'src/client/assets/jingwork-skills'))
  return configs.flatMap(config =>
  config.platform === 'browser' ? {
    ...config,
    alias: {
      ...config.alias,
      yaml: join(dirname(createRequire(import.meta.url).resolve('yaml/package.json')), 'browser/index.js'),
    },
    define: {
      ...config.define,
      __DSH_WORKBENCH_BUILTIN_SKILLS__: JSON.stringify(readBuiltinSkillCatalog(
        join(import.meta.dirname, '../../../.agents/skills'),
        Object.keys(BUILTIN_SKILL_COPY),
      )),
    },
  } : config.platform === 'node' ? [
    { ...config, define: { ...config.define, __DSH_JINGWORK_SKILLS__: JSON.stringify(jingworkSkills) } },
    ...['lib/types/connector.js', 'lib/types/custom-connector.js', 'lib/types/mcp-knowledge.js'].map(entry => ({
      ...config, entry: [entry], define: { ...config.define, __DSH_JINGWORK_SKILLS__: JSON.stringify(jingworkSkills) },
    })),
  ] : config,
  )
}
