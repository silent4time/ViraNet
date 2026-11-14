import fs from 'fs'; import './apktool.js';
const A = globalThis.ViraApk;
const key = fs.existsSync('/tmp/k.json') ? JSON.parse(fs.readFileSync('/tmp/k.json')) : await A.generateKey('viranet');
fs.writeFileSync('/tmp/k.json', JSON.stringify(key));
const icon = process.argv[3] ? new Uint8Array(fs.readFileSync(process.argv[3])) : null;
const out = await A.buildApk(new Uint8Array(fs.readFileSync(process.argv[2])),
  { versionCode: 26110219, versionName: "1.0.1", config: { backend_url: 'https://app.silentping.site', app_name: "تست نام", server_group: process.env.GROUP || 's1s7' }, icon }, key, console.log);
fs.writeFileSync('/tmp/out.apk', out);
