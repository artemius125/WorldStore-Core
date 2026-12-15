import test from 'node:test'
import assert from 'node:assert/strict'
import { createServer } from 'node:https'
import { execFileSync, spawn } from 'node:child_process'
import { once } from 'node:events'
import { randomBytes } from 'node:crypto'
import { mkdtempSync, writeFileSync, readFileSync, rmSync, existsSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'

test('stdio to loopback HTTPS', { timeout: 30000 }, async t => {
  const dir = mkdtempSync(join(tmpdir(), 'ws-mcp-'))
  t.after(() => rmSync(dir, { recursive: true, force: true }))
  const gitSSL = 'C:/Program Files/Git/usr/bin/openssl.exe'
  execFileSync(existsSync(gitSSL) ? gitSSL : 'openssl', [
    'req','-x509','-newkey','rsa:2048','-nodes','-days','1','-subj','/CN=localhost',
    '-addext','subjectAltName=IP:127.0.0.1','-keyout','key','-out','cert'
  ], { cwd: dir, stdio: 'ignore' })
  const secret = randomBytes(32).toString('hex')
  writeFileSync(join(dir,'token'), secret + '\n')
  const seen = []
  const server = createServer({ key: readFileSync(join(dir,'key')), cert: readFileSync(join(dir,'cert')) },
    async (req, res) => {
      const chunks = []
      for await (const chunk of req) chunks.push(chunk)
      const data = Buffer.concat(chunks)
      seen.push([req.method,req.url,data.toString('hex')])
      if (req.headers.authorization !== 'Bearer ' + secret) return res.writeHead(401).end()
      if (req.url === '/v3/records/error') return res.writeHead(403).end(secret)
      if (req.url === '/v3/records/leak') return res.end(JSON.stringify({ value: secret }))
      if (req.url === '/v3/records/redirect') return res.writeHead(302,{ location: '/v3/me' }).end()
      if (req.url.startsWith('/v3/records?')) return res.end(JSON.stringify({ items: [
        { id:'a',source_id:'src',target_id:'dst' }, { id:'b' }
      ] }))
      if (req.url === '/v3/snapshot') return res.end('{"seq":9007199254740993}')
      if (req.url === '/v3/files/x?at=2') return res.end(Buffer.from([0,255]))
      res.end(JSON.stringify({ id: 'x', body: data.length && req.method === 'POST' ? JSON.parse(data) : null }))
    })
  server.listen(0,'127.0.0.1')
  await once(server, 'listening')
  t.after(() => server.close())
  const url = 'https://127.0.0.1:' + server.address().port
  async function run(config, requests, exit = 0) {
    const path = join(dir,'config.json')
    writeFileSync(path, JSON.stringify({ url, tokenFile:'token', caFile:'cert', ...config }))
    const proc = spawn(process.execPath,[fileURLToPath(new URL('index.mjs',import.meta.url)),path],{ windowsHide:true })
    let stdout = '', stderr = ''
    proc.stdout.setEncoding('utf8').on('data', s => stdout += s)
    proc.stderr.on('data', s => stderr += s)
    proc.stdin.end(requests.map((r,i) => JSON.stringify({ jsonrpc:'2.0', id:i, ...r }) + '\n').join(''))
    const [code] = await once(proc,'close')
    assert.ok(!(stdout + stderr).includes(secret))
    assert.equal(code, exit)
    if (!exit) assert.equal(stderr,'')
    return stdout.trim().split('\n').filter(Boolean).map(s => JSON.parse(s))
  }
  const call = (name, args = {}) => ({ method:'tools/call', params:{ name:'worldstore_' + name, arguments:args } })
  const list = { method:'tools/list' }
  const record = { id:'x', namespace:'demo', expected:0 }
  const commit = call('commit',{ ops:[{ ...record,source_id:'src',target_id:'dst' }], key:'batch' })
  const reader = await run({}, [{ method:'initialize',params:{ protocolVersion:'2025-06-18' } },
    { method:'notifications/initialized', id:undefined }, list, commit])
  assert.equal(reader.length,3)
  assert.equal(reader[0].result.protocolVersion,'2025-06-18')
  assert.ok(reader[1].result.tools.every(t => t.annotations.readOnlyHint))
  assert.equal(reader[2].error.code,-32602)
  const restricted = await run({ profile:'writer', tools:['worldstore_read'] }, [list,commit])
  assert.equal(restricted[0].result.tools.length,1)
  assert.equal(restricted[1].error.code,-32602)
  assert.equal(seen.length,0)
  const requests = [
    call('me'), call('snapshot'), call('search',{ q:'тест' }), call('records'),
    call('read',{ id:'я?#',at:3 }), call('history',{ id:'x' }), call('sync',{ after:1 }),
    call('links',{ id:'dst',direction:'in',limit:2 }), commit,
    call('vector',{ id:'x',version:1,model:'v',vector:[0.5] }),
    call('table',{ id:'x' }), call('table_put',{ ...record,title:'T',columns:[{ name:'n',type:'integer' }] }),
    call('row_put',{ table_id:'x',id:'r',expected:0,values:{ n:1 } }),
    call('view_put',{ table_id:'x',id:'v',expected:0,title:'V',query:{} }),
    call('query',{ table_id:'x',view_id:'v' }), call('file_get',{ id:'x',at:2 }),
    call('file_put',{ ...record,base64:'AP8=',title:'A B',key:'k' }),
    call('timeline',{ at:0,limit:5,namespace:'demo',kind:'link',source_id:'a',target_id:'b',after:'a/b' })
  ]
  const results = await run({ profile:'writer' },[list,...requests])
  assert.equal(results.shift().result.tools.length,requests.length)
  assert.equal(results.length,requests.length)
  assert.equal(results[1].result.content[0].text,'{"seq":9007199254740993}')
  const values = results.map(({ result },i) => {
    assert.ok(result && !result.isError, requests[i].params.name)
    return JSON.parse(result.content[0].text)
  })
  assert.equal(values[2].body.q,'тест')
  assert.equal(values[7].items.length,1)
  assert.equal(values[7].next_after,'b')
  assert.deepEqual(values[8].body,commit.params.arguments)
  assert.equal(values[15].base64,'AP8=')
  assert.equal(seen[16][2],'00ff')
  assert.deepEqual(seen.map(([method,path]) => method+' '+path),[
    'GET /v3/me','GET /v3/snapshot','POST /v3/search','GET /v3/records?limit=10',
    'GET /v3/records/%D1%8F%3F%23?at=3','GET /v3/history/x?limit=10','GET /v3/sync?limit=2&after=1',
    'GET /v3/records?limit=2','POST /v3/commit','PUT /v3/search/vectors','GET /v3/tables/x',
    'POST /v3/tables','POST /v3/tables/x/rows','POST /v3/tables/x/views','POST /v3/tables/x/query',
    'GET /v3/files/x?at=2','PUT /v3/files/x?namespace=demo&expected=0&title=A+B&key=k',
    'GET /v3/timeline?limit=5&at=0&namespace=demo&kind=link&source_id=a&target_id=b&after=a%2Fb'
  ])
  const bad = await run({ profile:'writer' },[
    ...['error','leak','redirect','..'].map(id => call('read',{ id })),
    call('file_put',{ ...record,base64:'!' }),call('commit',{ ops:[{ ...record,sha256:'bad' }] }),
    call('read',{ id:'x',path:'x' })
  ])
  assert.deepEqual(bad.map(r => r.result.content[0].text),['HTTP 403','unsafe_response','HTTP 302',
    ...Array(4).fill('invalid_arguments')])
  const untrusted = await run({ caFile:undefined },[call('me')])
  assert.ok(untrusted[0].result.isError)
  const times = { known_at:'2026-03-05T12:00:00+03:00', event_from:'2026-01-01T00:00:00Z',
    event_until:'2026-02-01T00:00:00Z', valid_at:'2026-01-10T00:00:00Z' }
  const timeline = await run({ tools:['worldstore_timeline'] },[
    call('timeline',times),call('timeline',{ ...times,at:0 }),call('timeline',{ valid_at:'2026-01-10T00:00:00' })
  ])
  assert.ok(!timeline[0].result.isError)
  assert.ok(timeline[1].result.isError && timeline[2].result.isError)
  assert.equal(seen.length,22)
  const endpoint = new URL(seen.at(-1)[1],url)
  assert.equal(endpoint.pathname,'/v3/timeline')
  assert.deepEqual(Object.fromEntries(endpoint.searchParams),{ limit:'10',...times })
  await run({ url:'http://localhost' },[],1)
  await run({ profile:'owner' },[],1)
})
