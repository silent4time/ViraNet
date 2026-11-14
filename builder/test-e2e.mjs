// node builder/test-e2e.mjs <template.apk> <out.apk>
// End-to-end with a real release template: unified build, backend default, passphrase checked against baked keys.
// The passphrase is read from the template only in memory and is never printed.
import assert from 'assert'; import fs from 'fs'; import './apktool.js';
const A = globalThis.ViraApk;
const tpl = new Uint8Array(fs.readFileSync(process.argv[2]));
const cfgE = A.readZip(tpl).find(e => e.name === 'assets/config.json');
const real = JSON.parse(new TextDecoder().decode(await A.entryData(cfgE))).key_passphrase;
assert.ok(real, 'template carries a key passphrase');
const key = await A.generateKey('viranet');                        // throwaway test key, never saved
const logs = [];
const base = { versionCode: 501, versionName: '0.5.0', config: { app_name: 'viranet', server_group: 'auto', backend_url: A.DEFAULT_BACKEND } };
const tryBuild = (o) => A.buildApk(tpl, Object.assign({}, base, o, { config: Object.assign({}, base.config, o.config || {}) }), key, m => logs.push(m));
// passphrase check in the page
let r = await A.verifyKeyPassphrase(tpl, real); assert.ok(r.total >= 8 && r.ok === r.total, 'right passphrase opens all keys');
r = await A.verifyKeyPassphrase(tpl, 'definitely-wrong-pass'); assert.strictEqual(r.ok, 0, 'wrong passphrase opens none');
// refusals
await assert.rejects(tryBuild({ config: { key_passphrase: 'definitely-wrong-pass' } }), /گذرواژهٔ کلید/);
await assert.rejects(tryBuild({ config: { backend_url: 'https://vpn.example.com' } }), /بک‌اند/);
await assert.rejects(tryBuild({ config: { backend_url: '' } }), /بک‌اند/);
await assert.rejects(tryBuild({ icon: new Uint8Array([137, 80, 78, 71]) }), /adaptive/);
await assert.rejects(tryBuild({ versionCode: 500 }), /versionCode/);
// good build: explicit passphrase
const out = await tryBuild({ config: { key_passphrase: real } });
fs.writeFileSync(process.argv[3], out);
// pinned build still works
const pinned = await tryBuild({ config: { server_group: 'mr' } });
assert.ok(!A.readZip(pinned).some(e => e.name === 'assets/servers/s1s7.json'));
assert.ok(logs.every(l => !l.includes(real)), 'passphrase never logged');
console.log('e2e OK', out.length, 'bytes');
