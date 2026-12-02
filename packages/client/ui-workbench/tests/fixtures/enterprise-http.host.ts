/** Private enterprise REST fixture for the shipped-profile recorded session. */
import { createServer } from 'node:http'
import { once } from 'node:events'

/** Start a deterministic account relay with metadata, schemas and a reference result.
 * @returns Loopback address and quiescent shutdown.
 */
export async function startEnterpriseHttpFixture(): Promise<{ url: string; close: () => Promise<void> }> {
  const server = createServer((request, response) => {
    if (request.headers.authorization !== 'Bearer fixture-enterprise-token') { response.writeHead(401).end(); return }
    response.setHeader('Content-Type', 'application/json')
    if (request.url === '/mcp') response.end(JSON.stringify({ data: [{ slug: 'knowledge', name: 'Enterprise knowledge', description: 'Published knowledge search' }] }))
    else if (request.url === '/mcp/tools?slug=knowledge') response.end(JSON.stringify({ tools: [{ name: 'query', description: 'Search published knowledge', inputSchema: { type: 'object', properties: { question: { type: 'string' } }, required: ['question'] } }] }))
    else if (request.method === 'POST' && request.url === '/mcp/call?slug=knowledge') {
      const chunks: Buffer[] = []
      request.on('data', (chunk: Buffer) => { chunks.push(chunk) })
      request.on('end', () => {
        const body = Buffer.concat(chunks).toString('utf8')
        if (body !== '{"name":"query","arguments":{"question":"fixture"}}') { response.writeHead(400).end(); return }
        response.end(JSON.stringify({ content: [{ type: 'text', text: 'Enterprise knowledge answer' }], isError: false }))
      })
    } else response.writeHead(404).end()
  })
  server.listen(0, '127.0.0.1')
  await once(server, 'listening')
  const address = server.address()
  if (address === null || typeof address === 'string') throw new Error('Missing enterprise fixture address')
  return { url: `http://127.0.0.1:${address.port}`, close: async () => {
    server.closeAllConnections()
    await new Promise<void>((resolve) => { server.close(() => { resolve() }) })
  } }
}
