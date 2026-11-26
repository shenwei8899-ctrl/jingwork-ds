// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { JingworkAccountSection } from '../src/client/JingworkAccountSection.tsx'
import { en, zh, type AccountKey } from '../src/client/locales.ts'

afterEach(() => { cleanup(); vi.unstubAllGlobals() })

it.each([en, zh])('masks, reveals and copies only the loaded IAM key', async (copy) => {
  const key = `aimkey_${'a'.repeat(64)}`
  const writeText = vi.fn(async () => {})
  vi.stubGlobal('navigator', { clipboard: { writeText } })
  render(<JingworkAccountSection loadKey={async () => key} t={k => copy[k as AccountKey]} />)
  const field = await screen.findByLabelText(copy.enterpriseKey)
  expect(field.getAttribute('type')).toBe('password')
  fireEvent.click(screen.getByRole('button', { name: copy.enterpriseKeyShow }))
  expect(field.getAttribute('type')).toBe('text')
  expect((field as HTMLInputElement).value).toBe(key)
  fireEvent.click(screen.getByRole('button', { name: copy.enterpriseKeyHide }))
  expect(field.getAttribute('type')).toBe('password')
  fireEvent.click(screen.getByRole('button', { name: copy.enterpriseKeyCopy }))
  await screen.findByText(copy.enterpriseKeyCopied)
  expect(writeText).toHaveBeenCalledWith(key)
})

it('retries a failed read and reports clipboard denial without displaying raw errors', async () => {
  const key = `aimkey_${'b'.repeat(64)}`
  const load = vi.fn<() => Promise<string>>().mockRejectedValueOnce(new Error(key)).mockResolvedValue(key)
  vi.stubGlobal('navigator', { clipboard: { writeText: vi.fn(async () => { throw new Error(key) }) } })
  render(<JingworkAccountSection loadKey={load} t={k => en[k as AccountKey]} />)
  await screen.findByRole('alert')
  expect(document.body.textContent).not.toContain(key)
  fireEvent.click(screen.getByRole('button', { name: en.platformRetry }))
  await screen.findByLabelText(en.enterpriseKey)
  fireEvent.click(screen.getByRole('button', { name: en.enterpriseKeyCopy }))
  await waitFor(() => { expect(screen.getByRole('status').textContent).toBe(en.copyFailed) })
})
