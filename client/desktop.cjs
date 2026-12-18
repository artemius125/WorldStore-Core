'use strict';
const fs = require('node:fs');
const http = require('node:http');
const https = require('node:https');
const path = require('node:path');
const crypto = require('node:crypto');
const {spawn} = require('node:child_process');

const root = path.join(process.env.LOCALAPPDATA || process.env.HOME, 'WorldStore');
const dir = path.join(root,'v3');
const read = file => fs.readFileSync(file,'utf8').trim();
const assets = new Map([
  ['/', '../ws/static/index.html'], ['/ui/app.js','../ws/static/app.js'],
  ['/ui/app.css','../ws/static/app.css'], ['/ui/secrets.js','vault/secrets.js']
]);
const allowed = {
  GET: /^\/(?:v3\/(?:me|tokens|admin\/(?:status|storage)|(?:records|history|files)\/.+)|v1\/(?:describe|records)|private\/journal\/(?:review|derived))$/,
  PUT: /^\/v3\/files\/[^/]+$/,
  POST: /^\/(?:v3\/(?:commit|ui\/feed|search|tables(?:\/[^/]+\/(?:query|rows))?)|v1\/commits|private\/journal\/derived)$/,
  DELETE: /^\/v3\/tokens\/[0-9a-f]{64}$/
};
const security = {
  'Cache-Control':'no-store','X-Content-Type-Options':'nosniff','Referrer-Policy':'no-referrer',
  'Content-Security-Policy':"default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
};
function start(ready) {
  const host = process.env.WORLDSTORE_HOST || read(path.join(dir,'host.txt'));
  const port = Number(process.env.WORLDSTORE_PORT || 8743);
  const ca = fs.readFileSync(process.env.WORLDSTORE_CA || path.join(dir,'server.crt'));
  const owner = path.join(dir,'owner.token');
  const tokenPath = process.env.WORLDSTORE_TOKEN_FILE || (fs.existsSync(owner) ? owner : path.join(root,'writer.token'));
  const journal = process.env.JOURNAL_TOKEN_FILE || path.join(dir,'journal.token');
  const session = crypto.randomBytes(32).toString('hex');
  let base,closed=false,expiry;
  const server = http.createServer((req,res)=>{
    const fail = code=>{
      if (res.headersSent) return res.destroy();
      res.writeHead(code,security);
      res.end();
    };
    try {
      if (closed || req.headers.host !== base ||
          (req.headers.origin && req.headers.origin !== 'http://'+base) ||
          !/^\/[^/\\]/.test(req.url) && req.url !== '/') return fail(403);
      const pathOnly = req.url.split('?')[0];
      if (req.method === 'GET' && assets.has(pathOnly)) {
        if (pathOnly === '/' && !['none', 'same-origin'].includes(req.headers['sec-fetch-site'] || '')) return fail(403);
        let body = fs.readFileSync(path.resolve(__dirname,assets.get(pathOnly)),'utf8');
        if (pathOnly === '/') body=body.replace('<html ', '<html data-desktop="'+session+'" ');
        const type = pathOnly === '/' ? 'text/html' : pathOnly.endsWith('.css') ? 'text/css' : 'text/javascript';
        res.writeHead(200,{...security,'Content-Type':type+'; charset=utf-8'});
        return res.end(body);
      }
      const target = pathOnly;
      if (req.headers['x-worldstore'] !== session || req.headers['sec-fetch-site'] !== 'same-origin') return fail(403);
      expiry.refresh();
      if (req.method === 'POST' && req.url === '/local/logout') {
        closed=true;
        res.writeHead(204,security);
        res.end();
        server.close();
        return;
      }
      if (!allowed[req.method]?.test(target) || /\\|%(?:2f|5c|2e|25)|\/\.\.?(?:\/|$)/i.test(target)) return fail(403);
      const privateRoute = target.startsWith('/private/');
      const useJournal = privateRoute && fs.existsSync(journal);
      if (privateRoute && !useJournal && req.method !== 'GET') return fail(403);
      const token = read(useJournal ? journal : tokenPath);
      if (!(useJournal ? /^[a-f0-9]{64}$/ : /^[!-~]{32,512}$/).test(token)) return fail(403);
      const headers = {authorization:(useJournal ? 'Journal ' : 'Bearer ')+token};
      for (const name of ['content-length','content-type']) if (req.headers[name]) headers[name]=req.headers[name];
      const out = https.request({host,port,ca,rejectUnauthorized:true,method:req.method,path:req.url,headers,timeout:60000},r=>{
        if (r.statusCode >= 300 && r.statusCode < 400) { r.destroy(); return fail(502); }
        const binary = target.startsWith('/v3/files/') && req.method === 'GET';
        res.writeHead(r.statusCode,{...security,...(useJournal ? {'X-WorldStore-Journal':'write'} : {}),'Content-Type':binary?'application/octet-stream':'application/json'});
        r.on('error',()=>res.destroy()).pipe(res);
      });
      out.on('timeout',()=>out.destroy()).on('error',()=>fail(502));
      res.on('close',()=>out.destroy());
      req.pipe(out);
    } catch { fail(502); }
  });
  expiry=setTimeout(()=>{ closed=true; server.close(); },30*60*1000);
  server.once('close',()=>clearTimeout(expiry));
  server.listen(0,'127.0.0.1',()=>{
    base='127.0.0.1:'+server.address().port;
    const state = process.argv.includes('--state') || process.env.WORLDSTORE_PAGE === 'state';
    ready('http://'+base+'/' + (state ? '?page=state' : ''));
  });
  return server;
}
module.exports={start};
if (require.main === module) {
  try {
    start(url=>{
      if (process.platform !== 'win32' || process.argv.includes('--no-open')) console.log(url);
      else spawn(path.join(process.env.SystemRoot,'System32','rundll32.exe'),['url.dll,FileProtocolHandler',url],{windowsHide:true,stdio:'ignore'}).unref();
    });
  } catch {
    console.error('Проверьте конфигурацию клиента WorldStore v3.');
    process.exitCode=1;
  }
}
