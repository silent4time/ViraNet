// node builder/test-group.mjs : checks server_group pinning without any signing key.
import assert from 'assert'; import './apktool.js';
const A = globalThis.ViraApk;
const base = () => [{ name: 'assets/config.json' }, { name: 'assets/servers/mr.json' }, { name: 'assets/servers/s1s7.json' }, { name: 'classes.dex' }];
let cfg = { server_group: 'MR' };
assert.deepStrictEqual(A.pinServerGroup(base(), cfg).map(e => e.name), ['assets/config.json', 'assets/servers/mr.json', 'classes.dex']);
assert.strictEqual(cfg.server_group, 'mr');
assert.deepStrictEqual(A.pinServerGroup(base(), { server_group: 's1s7' }).map(e => e.name), ['assets/config.json', 'assets/servers/s1s7.json', 'classes.dex']);
assert.strictEqual(A.pinServerGroup(base(), {}).length, 4);
assert.throws(() => A.pinServerGroup(base(), { server_group: 'old' }));
assert.throws(() => A.pinServerGroup([{ name: 'assets/config.json' }], { server_group: 'mr' }));
console.log('server_group pinning OK');
// 0.5.0 unified: "auto" keeps every pack and needs both.
cfg = { server_group: 'AUTO' };
assert.strictEqual(A.pinServerGroup(base(), cfg).length, 4); assert.strictEqual(cfg.server_group, 'auto');
assert.throws(() => A.pinServerGroup(base().filter(e => !e.name.endsWith('mr.json')), { server_group: 'auto' }));
for (const u of ['', 'https://vpn.example.com', 'https://example.com/x', 'ftp://a.b', 'viranet.silentping.site']) assert.ok(!A.realBackend(u), u);
for (const u of ['https://viranet.silentping.site', 'http://10.0.0.2:8091', 'https://a.example.org']) assert.ok(A.realBackend(u), u);
console.log('auto group + backend guard OK');
