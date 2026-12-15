'use strict';
const assert = require('node:assert/strict');
const {randomBytes, randomUUID, pbkdf2Sync, createCipheriv} = require('node:crypto');
const vault = require('../client/vault/secrets.js');

async function test() {
  // Independent ws1 producer, using Node classic crypto instead of Web Crypto.
  const phrase = randomUUID();
  const salt = randomBytes(16);
  const raw = pbkdf2Sync(phrase, salt, 600000, 32, 'sha256');
  function legacy(id, data) {
    const iv = randomBytes(12);
    const cipher = createCipheriv('aes-256-gcm', raw, iv);
    cipher.setAAD(Buffer.from('ws1|ws.vault.root|ws.vault.sealed|' + id));
    const bytes = Buffer.concat([cipher.update(JSON.stringify(data)), cipher.final(), cipher.getAuthTag()]);
    return {id, seq: 42, value: 'ws1.' + iv.toString('base64') + '.' + bytes.toString('base64')};
  }
  const header = legacy('ws.vault.header', 'WorldStore');
  header.value = salt.toString('base64') + ':' + header.value;
  const data = {title: randomUUID(), login: randomUUID(), secret: randomUUID() + '\r\n', note: 'тест 🚀'};
  const item = legacy('ws.vault.item.' + randomUUID(), data);
  const key = await vault.unlock(phrase, header);
  assert.equal(key.extractable, false);
  await assert.rejects(vault.unlock(phrase + '!', header));
  assert.deepEqual(await vault.unseal(key, item), data);
  await assert.rejects(vault.unseal(key, {...item, id: item.id + '0'}));
  await assert.rejects(vault.unseal(key, {...item, value: item.value.slice(0, -8) + 'AAAAAAAA'}));
  const edit = await vault.operation(key, data, item);
  assert.equal(edit.expected, item.seq);
  assert.equal(edit.id, item.id);
  assert.notEqual(edit.value.split('.')[1], item.value.split('.')[1]);
  assert.deepEqual(await vault.unseal(key, edit), data);
  await assert.rejects(vault.operation(key, {secret: 'я'.repeat(32768)}), RangeError);

  const {ops} = await vault.setup(phrase);
  assert.deepEqual(ops.map(op => op.id), ['ws.vault.type','ws.vault.root','ws.vault.sealed','ws.vault.header']);
  const fresh = await vault.unlock(phrase, ops.at(-1));
  const created = await vault.operation(fresh, data);
  assert.deepEqual(await vault.unseal(fresh, created), data);
  for (const field of [phrase, ...Object.values(data)]) {
    assert.ok(!JSON.stringify([ops, created, edit]).includes(field));
  }
  const signal = new AbortController().signal;
  const api = async (path, opts) => {
    assert.equal(opts.signal, signal);
    const url = new URL(path, 'https://test.invalid');
    assert.equal(url.pathname, '/v1/records');
    if (url.searchParams.has('after')) return {items: [header]};
    assert.equal(url.searchParams.get('subject'), 'ws.vault.root');
    assert.equal(url.searchParams.get('property'), 'ws.vault.sealed');
    return {items: [item], continueWith: {after: item.id}};
  };
  assert.deepEqual(await vault.readAll(api, signal), [item, header]);
  await assert.rejects(vault.readAll(async () => ({items: [item]}), signal));
}
test().catch(error => { console.error(error.name); process.exitCode = 1; });
