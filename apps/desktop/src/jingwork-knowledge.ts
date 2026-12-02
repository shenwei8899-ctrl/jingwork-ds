/** Private knowledge and Skill relay. Backend credentials remain in the desktop credential owner. */
import { createServer } from 'node:http'
import { randomBytes, timingSafeEqual } from 'node:crypto'
import type { JingworkDesktopAuth } from './jingwork-auth.ts'

/** Start the account-bound relay for the child Host.
 * @param auth Current desktop identity, checked on every backend request.
 * @param timeoutMs Deployment request timeout.
 * @returns Private child environment and a disposer that closes active connections.
 */
export async function startJingworkKnowledge(auth: JingworkDesktopAuth, timeoutMs: number): Promise<{
  environment: {
    DSH_KNOWLEDGE_URL: string
    DSH_KNOWLEDGE_TOKEN: string
    DSH_KNOWLEDGE_TIMEOUT_MS: string
  }
  dispose: () => Promise<void>
}> {
  const token = randomBytes(32).toString('hex')
  const abort = new AbortController()
  const pending = new Set<Promise<void>>()
  const server = createServer((request, response) => {
    const supplied = Buffer.from(request.headers.authorization ?? '')
    const expected = Buffer.from(`Bearer ${token}`)
    if (supplied.length !== expected.length || !timingSafeEqual(supplied, expected)) {
      response.writeHead(401).end()
      return
    }
    let url: URL
    try { url = new URL(request.url ?? '/', 'http://localhost') } catch (_error) {
      response.writeHead(400).end()
      return
    }
    const cancelled = new AbortController()
    response.once('close', () => { if (!response.writableFinished) cancelled.abort() })
    const signal = AbortSignal.any([abort.signal, cancelled.signal, AbortSignal.timeout(timeoutMs)])
    const id = url.searchParams.get('id')
    const query = url.searchParams.get('query')
    let operation: Promise<unknown>
    const slug = url.searchParams.get('slug')
    if (request.method === 'POST' && url.pathname === '/connector-default-key') {
      operation = auth.defaultKey(signal).then(({ key }) => ({ key }))
    } else if (request.method === 'GET' && url.pathname === '/mcp') {
      operation = auth.enterpriseMcp(undefined, undefined, signal)
    } else if (request.method === 'GET' && url.pathname === '/knowledge-bases') {
      operation = auth.knowledgeBases(signal)
    } else if (request.method === 'GET' && url.pathname === '/mcp/tools' && slug && slug.length <= 256) {
      operation = auth.enterpriseMcp(slug, undefined, signal)
    } else if (request.method === 'POST' && url.pathname === '/mcp/call' && slug && slug.length <= 256) {
      operation = (async () => {
        const chunks: Buffer[] = []
        let size = 0
        for await (const chunk of request as AsyncIterable<Uint8Array>) {
          size += chunk.byteLength
          if (size > 1024 * 1024) throw new Error('Enterprise MCP arguments exceed the request limit')
          chunks.push(Buffer.from(chunk))
        }
        const value: unknown = JSON.parse(Buffer.concat(chunks).toString('utf8'))
        if (typeof value !== 'object' || value === null || !('name' in value) || typeof value.name !== 'string'
          || !('arguments' in value) || typeof value.arguments !== 'object' || value.arguments === null || Array.isArray(value.arguments)) {
          throw new Error('Invalid enterprise MCP call')
        }
        return auth.enterpriseMcp(slug, { name: value.name, arguments: value.arguments as Record<string, unknown> }, signal)
      })()
    } else if (request.method === 'GET' && url.pathname === '/skills') {
      operation = auth.skills(signal)
    } else if (request.method === 'GET' && url.pathname === '/skills/download' && id && id.length <= 256) {
      operation = auth.downloadSkill(id, signal)
    } else if (request.method === 'GET' && url.pathname === '/retrieve' && id && query && id.length <= 256 && query.length <= 8192) {
      operation = auth.retrieveKnowledge(id, query, signal)
    } else {
      response.writeHead(400).end()
      return
    }
    const task = operation.then((value) => {
      response.writeHead(200, { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' })
      response.end(JSON.stringify(value))
    }).catch((_error: unknown) => {
      response.writeHead(502, { 'Content-Type': 'application/json' })
      response.end(JSON.stringify({ error: 'Enterprise resource request failed. Check sign-in and backend configuration. A tool call may have completed; do not automatically retry writes.' }))
    }).finally(() => { pending.delete(task) })
    pending.add(task)
  })
  server.maxHeadersCount = 16
  server.requestTimeout = timeoutMs
  server.headersTimeout = timeoutMs
  await new Promise<void>((resolve, reject) => {
    server.once('error', reject)
    server.listen(0, '127.0.0.1', () => { server.removeListener('error', reject); resolve() })
  })
  const address = server.address()
  if (address === null || typeof address === 'string') {
    server.close()
    throw new Error('Knowledge relay did not bind a loopback port')
  }
  return {
    environment: { DSH_KNOWLEDGE_URL: `http://127.0.0.1:${address.port}`, DSH_KNOWLEDGE_TOKEN: token, DSH_KNOWLEDGE_TIMEOUT_MS: String(timeoutMs) },
    dispose: async () => {
      abort.abort()
      server.closeAllConnections()
      await new Promise<void>((resolve) => { server.close(() => { resolve() }) })
      await Promise.allSettled(pending)
    },
  }
}
