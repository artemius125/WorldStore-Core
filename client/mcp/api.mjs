import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { request } from 'node:https'

export const maxBytes = 8 * 1024 * 1024
export class Failure extends Error {}

export function connect(path) {
  const config = JSON.parse(readFileSync(path, 'utf8').replace(/^\uFEFF/, ''))
  const file = name => readFileSync(resolve(dirname(path), name))
  const url = new URL(config.url)
  const { profile = 'reader', tools } = config
  if (url.protocol !== 'https:' || url.username || url.password || url.pathname !== '/' ||
      url.search || url.hash || !['reader', 'writer'].includes(profile) ||
      (tools !== undefined && !Array.isArray(tools))) throw new Error()
  const ca = config.caFile === undefined ? undefined : file(config.caFile)
  const token = () => {
    const value = file(config.tokenFile).toString('utf8').trim()
    if (!/^[!-~]{32,512}$/.test(value)) throw new Error()
    return value
  }
  token()

  async function call(method, route, { query = {}, body, raw, binary } = {}) {
    const target = new URL('/v3/' + route, url)
    target.search = new URLSearchParams(query)
    const payload = raw ?? (body === undefined ? undefined : Buffer.from(JSON.stringify(body)))
    if (payload?.length > maxBytes) throw new Failure('request_too_large')
    const secret = token()
    const headers = { Authorization: 'Bearer ' + secret, 'Accept-Encoding': 'identity' }
    if (payload) {
      headers['Content-Length'] = payload.length
      headers['Content-Type'] = raw ? 'application/octet-stream' : 'application/json'
    }
    const response = await new Promise((accept, reject) => {
      const req = request(target, { method, headers, ca, rejectUnauthorized: true,
        agent: false, signal: AbortSignal.timeout(60000) }, accept)
      req.on('error', reject)
      req.end(payload)
    })
    const status = response.statusCode
    if (status < 200 || status >= 300) {
      response.destroy()
      throw new Failure('HTTP ' + status)
    }
    const chunks = []
    let size = 0
    for await (const chunk of response) {
      size += chunk.length
      if (size > maxBytes) throw new Failure('response_too_large')
      chunks.push(chunk)
    }
    const bytes = Buffer.concat(chunks)
    if (bytes.includes(secret)) throw new Failure('unsafe_response')
    if (binary) return { base64: bytes.toString('base64'), size }
    // Keep database bigint values exact in the MCP text result.
    const result = JSON.parse(bytes.toString('utf8'), (_, value, context) =>
      typeof value === 'number' ? JSON.rawJSON(context.source) : value)
    if (JSON.stringify(result).includes(secret)) throw new Failure('unsafe_response')
    return result
  }
  return { profile, tools, call }
}
