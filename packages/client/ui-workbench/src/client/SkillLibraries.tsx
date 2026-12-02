/** Project tooling remains local; enterprise libraries are supplied by the backend. */
import type { PropsLocale } from '@deepseek-ai/dsh-client-ui-slots'
import { BuiltinSkills } from './BuiltinSkills.tsx'

type Props = Pick<PropsLocale<'workbench'>, 't'> & { query: string }

/** Render repository tooling without a compiled enterprise catalog.
 * @param props Localized labels and search text.
 * @returns The project tooling catalog.
 */
export function SkillLibraries({ t, query }: Props) {
  return <BuiltinSkills t={t} query={query} />
}
