/** Large templates must decode before any smaller resource has warmed the validator. */
import { expect, it } from 'vitest'
import { skillResourceBytes } from '../src/skill-package.ts'

it('decodes an 11 MiB template on first use', () => {
  const source = Buffer.alloc(11 * 1024 * 1024, 42)
  // Profile YAML containing Chinese can retain wide-string storage for its ASCII file data.
  const encoded = `中${source.toString('base64')}`.slice(1)
  const decoded = skillResourceBytes(encoded)
  expect(decoded.byteLength).toBe(source.byteLength)
  expect(decoded[0]).toBe(42)
  expect(decoded.at(-1)).toBe(42)
})
