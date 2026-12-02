// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, within, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { brandString } from '@deepseek-ai/dsh-brand'
import { EnterpriseSkillLibraries } from '../src/client/EnterpriseSkillLibraries.tsx'
import type { EnterpriseSkillCard, ServerSkillId } from '../src/types.ts'
import { zh } from '../src/client/locales.ts'

afterEach(cleanup)
const dictionary: Record<string, string> = zh
const skills: EnterpriseSkillCard[] = [
  { id: brandString<ServerSkillId>('shared:one'), slug: 'one', name: '客户研究', description: '完整说明第一项', library: '后台技能库', category: '客户开发' },
  { id: brandString<ServerSkillId>('shared:two'), slug: 'two', name: '经营报告', description: '完整说明第二项', library: '后台技能库', category: '数据分析' },
]

it('renders server-owned library names, categories, full details and current download identities', async () => {
  const install = vi.fn().mockResolvedValue(null)
  render(<EnterpriseSkillLibraries t={key => dictionary[key] ?? key} skills={skills} query="" loading={false} failed={false}
    refresh={vi.fn()} installed={[]} disabled={false} install={install} />)
  expect(screen.getByRole('heading', { name: '后台技能库' })).toBeDefined()
  fireEvent.click(screen.getByRole('button', { name: '客户开发 1' }))
  expect(screen.queryByText('经营报告')).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: zh.viewSkillDetails }))
  const dialog = await screen.findByRole('dialog')
  expect(within(dialog).getByText('完整说明第一项')).toBeDefined()
  fireEvent.click(within(dialog).getByText(zh.close))
  fireEvent.click(screen.getByRole('button', { name: zh.serverSkillInstall }))
  await waitFor(() => { expect(install).toHaveBeenCalledWith('shared:one') })
})

it('keeps unavailable skills visible and preserves personal copies', () => {
  render(<EnterpriseSkillLibraries t={key => dictionary[key] ?? key} skills={[skills[0]!, { ...skills[1]!, available: false, unavailableReason: 'backend-runtime' }]}
    query="" loading={false} failed={false} refresh={vi.fn()} installed={[{ slug: 'one' }]} disabled={false} install={vi.fn()} />)
  expect(screen.getByRole('button', { name: zh.jingworkSkillInstalled }).hasAttribute('disabled')).toBe(true)
  expect(screen.getByText(zh.enterpriseSkillBackendOnly)).toBeDefined()
  expect(screen.queryByRole('button', { name: zh.serverSkillInstall })).toBeNull()
})
