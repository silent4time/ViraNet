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
