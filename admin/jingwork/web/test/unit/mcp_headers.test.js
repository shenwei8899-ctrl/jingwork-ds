import { test } from 'node:test'
import assert from 'node:assert/strict'
import { buildMcpHeaders, mcpHeaderFields } from '../../src/components/extensions/mcp_headers.js'

test('administrator token is separate from dynamically injected user key', () => {
  const fields = mcpHeaderFields({ authorization: 'Bearer admin-fixture', 'x-linker-api-key': 'stale', Custom: 'kept' })
  assert.deepEqual(fields, { authorization: 'admin-fixture', headersText: '{\n  "Custom": "kept"\n}' })
  assert.deepEqual(buildMcpHeaders(fields), { Authorization: 'Bearer admin-fixture', Custom: 'kept' })
  assert.deepEqual(buildMcpHeaders({ authorization: 'Bearer admin-fixture', headersText: '' }), { Authorization: 'Bearer admin-fixture' })
  assert.deepEqual(buildMcpHeaders({ authorization: '', headersText: '' }), {})
})

test('custom headers reject reserved names and malformed JSON values', () => {
  for (const value of ['[]', 'null', '"text"', '{"Custom":1}', '{"X-Linker-Api-Key":"static"}', '{"AUTHORIZATION":"Bearer bypass"}']) {
    assert.throws(() => buildMcpHeaders({ authorization: '', headersText: value }))
  }
})
