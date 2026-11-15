/* viranet offline APK patcher + signer (v1 JAR + APK Signature Scheme v2).
   Pure JS, WebCrypto + Compression Streams only; runs in modern browsers (file://) and Node 18+.
   Spec refs: https://source.android.com/docs/security/features/apksigning/v2 ,
   JAR spec (signed JAR file), PKCS#7 RFC 2315, X.509 RFC 5280. */
(function (G) {
'use strict';
const subtle = (G.crypto || globalThis.crypto) && (G.crypto || globalThis.crypto).subtle;
function needCrypto() {
  if (!subtle || !subtle.digest || !subtle.sign) throw new Error('WebCrypto در این صفحه در دسترس نیست. Chrome یا Firefox را مستقیم روی همین فایل باز کنید. سازنده فایل امضانشده تحویل نمی‌دهد.');
}
const te = new TextEncoder(), td = new TextDecoder();

// ---------- bytes helpers
function concat(arrs) { let n = 0; for (const a of arrs) n += a.length; const o = new Uint8Array(n); let p = 0; for (const a of arrs) { o.set(a, p); p += a.length; } return o; }
function u16(n) { return new Uint8Array([n & 255, (n >>> 8) & 255]); }
function u32(n) { return new Uint8Array([n & 255, (n >>> 8) & 255, (n >>> 16) & 255, (n >>> 24) & 255]); }
function u64(n) { const lo = n % 4294967296, hi = Math.floor(n / 4294967296); return concat([u32(lo), u32(hi)]); }
function lp(b) { return concat([u32(b.length), b]); }               // little-endian u32 length prefix
async function sha256(b) { return new Uint8Array(await subtle.digest('SHA-256', b)); }
function b64(b) { let s = ''; for (let i = 0; i < b.length; i += 0x8000) s += String.fromCharCode.apply(null, b.subarray(i, i + 0x8000)); return btoa(s); }
function unb64(s) { const r = atob(s); const o = new Uint8Array(r.length); for (let i = 0; i < r.length; i++) o[i] = r.charCodeAt(i); return o; }
const CRC = (() => { const t = new Uint32Array(256); for (let n = 0; n < 256; n++) { let c = n; for (let k = 0; k < 8; k++) c = c & 1 ? 0xEDB88320 ^ (c >>> 1) : c >>> 1; t[n] = c >>> 0; } return t; })();
function crc32(b) { let c = 0xFFFFFFFF; for (let i = 0; i < b.length; i++) c = CRC[(c ^ b[i]) & 255] ^ (c >>> 8); return (c ^ 0xFFFFFFFF) >>> 0; }
async function streamAll(b, ts) { const r = new Response(new Blob([b]).stream().pipeThrough(ts)); return new Uint8Array(await r.arrayBuffer()); }
const inflate = b => streamAll(b, new DecompressionStream('deflate-raw'));
const deflate = b => streamAll(b, new CompressionStream('deflate-raw'));

// ---------- ZIP read
function readZip(buf) {
  const dv = new DataView(buf.buffer, buf.byteOffset, buf.byteLength);
  let e = -1; for (let i = buf.length - 22; i >= Math.max(0, buf.length - 65557); i--) if (dv.getUint32(i, true) === 0x06054b50) { e = i; break; }
  if (e < 0) throw new Error('فایل APK/ZIP معتبر نیست');
  const count = dv.getUint16(e + 10, true), cdOff = dv.getUint32(e + 16, true);
  const out = []; let p = cdOff;
  for (let i = 0; i < count; i++) {
    if (dv.getUint32(p, true) !== 0x02014b50) throw new Error('central directory خراب است');
    const method = dv.getUint16(p + 10, true), crc = dv.getUint32(p + 16, true), csize = dv.getUint32(p + 20, true),
      usize = dv.getUint32(p + 24, true), nl = dv.getUint16(p + 28, true), xl = dv.getUint16(p + 30, true),
      cl = dv.getUint16(p + 32, true), lho = dv.getUint32(p + 42, true);
    const nameB = buf.subarray(p + 46, p + 46 + nl);
    const lnl = dv.getUint16(lho + 26, true), lxl = dv.getUint16(lho + 28, true), data = lho + 30 + lnl + lxl;
    out.push({ name: td.decode(nameB), nameB, method, crc, csize, usize, raw: buf.subarray(data, data + csize) });
    p += 46 + nl + xl + cl;
  }
  return out;
}
async function entryData(en) { if (en.data) return en.data; return en.method === 0 ? en.raw : (en.method === 8 ? inflate(en.raw) : Promise.reject(new Error('روش فشرده‌سازی پشتیبانی نمی‌شود'))); }

// ---------- ZIP write with alignment (zipalign semantics: STORED data 4-byte aligned, .so 4096)
function writeZip(entries) {
  const parts = [], cd = []; let off = 0;
  for (const en of entries) {
    const nameB = en.nameB || te.encode(en.name);
    const hdrLen = 30 + nameB.length;
    let pad = 0;
    if (en.method === 0) { const al = en.name.endsWith('.so') ? 4096 : 4; pad = (al - ((off + hdrLen) % al)) % al; }
    const extra = new Uint8Array(pad);
    const lh = concat([u32(0x04034b50), u16(en.method === 0 ? 10 : 20), u16(0x0800 & (en.flags || 0)), u16(en.method), u16(0x0821), u16(0x0021),
      u32(en.crc), u32(en.raw.length), u32(en.usize), u16(nameB.length), u16(extra.length), nameB, extra]);
    cd.push(concat([u32(0x02014b50), u16(20), u16(en.method === 0 ? 10 : 20), u16(0), u16(en.method), u16(0x0821), u16(0x0021),
      u32(en.crc), u32(en.raw.length), u32(en.usize), u16(nameB.length), u16(0), u16(0), u16(0), u16(0), u32(0), u32(off), nameB]));
    parts.push(lh, en.raw); off += lh.length + en.raw.length;
  }
  const cdB = concat(cd);
  const eocd = concat([u32(0x06054b50), u16(0), u16(0), u16(entries.length), u16(entries.length), u32(cdB.length), u32(off), u16(0)]);
  return { body: concat(parts), cd: cdB, eocd };
}
async function makeEntry(name, data, compress) {
  const raw = compress ? await deflate(data) : data;
  return { name, method: compress ? 8 : 0, crc: crc32(data), usize: data.length, raw, data };
}

// ---------- Binary XML (AndroidManifest) string replace
function axmlReplace(x, from, to) {
  const dv = new DataView(x.buffer, x.byteOffset, x.byteLength);
  const sp = 8; if (dv.getUint16(sp, true) !== 1) throw new Error('string pool not found');
  const hs = dv.getUint16(sp + 2, true), size = dv.getUint32(sp + 4, true), n = dv.getUint32(sp + 8, true),
    ns = dv.getUint32(sp + 12, true), flags = dv.getUint32(sp + 16, true), sStart = dv.getUint32(sp + 20, true), stStart = dv.getUint32(sp + 24, true);
  const utf8 = !!(flags & 0x100);
  const strs = [];
  for (let i = 0; i < n; i++) {
    let p = sp + sStart + dv.getUint32(sp + hs + i * 4, true);
    if (utf8) {
      let l = x[p++]; if (l & 0x80) p++; let bl = x[p++]; if (bl & 0x80) bl = ((bl & 0x7f) << 8) | x[p++];
      strs.push(td.decode(x.subarray(p, p + bl)));
    } else {
      let l = dv.getUint16(p, true); p += 2; if (l & 0x8000) { l = ((l & 0x7fff) << 16) | dv.getUint16(p, true); p += 2; }
      let s = ''; for (let k = 0; k < l; k++) s += String.fromCharCode(dv.getUint16(p + k * 2, true)); strs.push(s);
    }
  }
  let hits = 0; for (let i = 0; i < n; i++) if (strs[i] === from) { strs[i] = to; hits++; }
  if (!hits) return { data: x, hits };
  const enc = strs.map(s => {
    if (utf8) { const b = te.encode(s); const cl = s.length, L = []; 
      if (cl > 0x7f) L.push(0x80 | (cl >> 8), cl & 255); else L.push(cl);
      if (b.length > 0x7f) L.push(0x80 | (b.length >> 8), b.length & 255); else L.push(b.length);
      return concat([new Uint8Array(L), b, new Uint8Array([0])]); }
    const o = new Uint8Array(2 + s.length * 2 + 2); const v = new DataView(o.buffer); v.setUint16(0, s.length, true);
    for (let k = 0; k < s.length; k++) v.setUint16(2 + k * 2, s.charCodeAt(k), true); return o; });
  const offs = []; let cur = 0; for (const e of enc) { offs.push(cur); cur += e.length; }
  let sdata = concat(enc); const padN = (4 - sdata.length % 4) % 4; sdata = concat([sdata, new Uint8Array(padN)]);
  const styleOffs = x.subarray(sp + hs + n * 4, sp + hs + n * 4 + ns * 4);
  const styles = ns ? x.subarray(sp + stStart, sp + size) : new Uint8Array(0);
  const newSStart = hs + n * 4 + ns * 4, newStStart = ns ? newSStart + sdata.length : 0;
  const head = new Uint8Array(x.subarray(sp, sp + hs)); const hv = new DataView(head.buffer);
  const pool = concat([head, concat(offs.map(u32)), styleOffs, sdata, styles]);
  const pv = new DataView(pool.buffer); pv.setUint32(4, pool.length, true); pv.setUint32(20, newSStart, true); pv.setUint32(24, newStStart, true);
  const out = concat([x.subarray(0, 8), pool, x.subarray(sp + size)]);
  new DataView(out.buffer).setUint32(4, out.length, true);
  return { data: out, hits };
}


// ---------- read/patch android:versionCode (0x0101021b) / versionName (0x0101021c) in binary manifest
function axmlVersion(x, newCode) {
  const dv = new DataView(x.buffer, x.byteOffset, x.byteLength);
  const strs = axmlStrings(x); let p = 8, resMap = [], code = null, name = null;
  while (p < x.length) {
    const t = dv.getUint16(p, true), hs = dv.getUint16(p + 2, true), sz = dv.getUint32(p + 4, true);
    if (t === 0x0180) for (let i = 0; i < (sz - hs) / 4; i++) resMap.push(dv.getUint32(p + hs + i * 4, true));
    if (t === 0x0102) {
      const as = dv.getUint16(p + 24, true), asz = dv.getUint16(p + 26, true), ac = dv.getUint16(p + 28, true);
      for (let i = 0; i < ac; i++) { const a = p + 16 + as + i * asz, nm = dv.getUint32(a + 4, true), rid = resMap[nm];
        if (rid === 0x0101021b) { code = dv.getUint32(a + 16, true); if (newCode != null) dv.setUint32(a + 16, newCode, true); }
        if (rid === 0x0101021c) { const r = dv.getUint32(a + 8, true); name = r !== 0xffffffff ? strs[r] : null; } }
      return { code, name };
    }
    p += sz;
  }
  return { code, name };
}
function axmlStrings(x) {
  const dv = new DataView(x.buffer, x.byteOffset, x.byteLength), sp = 8;
  const hs = dv.getUint16(sp + 2, true), n = dv.getUint32(sp + 8, true), flags = dv.getUint32(sp + 16, true), sStart = dv.getUint32(sp + 20, true);
  const out = [];
  for (let i = 0; i < n; i++) { let q = sp + sStart + dv.getUint32(sp + hs + i * 4, true);
    if (flags & 0x100) { let l = x[q++]; if (l & 0x80) q++; let bl = x[q++]; if (bl & 0x80) bl = ((bl & 0x7f) << 8) | x[q++]; out.push(td.decode(x.subarray(q, q + bl))); }
    else { let l = dv.getUint16(q, true); q += 2; if (l & 0x8000) { l = ((l & 0x7fff) << 16) | dv.getUint16(q, true); q += 2; }
      let t = ''; for (let k = 0; k < l; k++) t += String.fromCharCode(dv.getUint16(q + k * 2, true)); out.push(t); } }
  return out;
}
async function templateInfo(apkBytes) {
  const es = readZip(apkBytes); const m = es.find(e => e.name === 'AndroidManifest.xml');
  return axmlVersion(new Uint8Array(await entryData(m)));
}

// ---------- ASN.1 DER
function der(tag, content) { const l = content.length; let L;
  if (l < 128) L = [l]; else if (l < 256) L = [0x81, l]; else if (l < 65536) L = [0x82, l >> 8, l & 255]; else L = [0x83, l >> 16, (l >> 8) & 255, l & 255];
  return concat([new Uint8Array([tag, ...L]), content]); }
const SEQ = (...a) => der(0x30, concat(a)), SET = (...a) => der(0x31, concat(a));
function INT(b) { if (typeof b === 'number') b = new Uint8Array([b]); if (b[0] & 0x80) b = concat([new Uint8Array([0]), b]); return der(2, b); }
function OID(s) { const p = s.split('.').map(Number); const o = [40 * p[0] + p[1]];
  for (let i = 2; i < p.length; i++) { let v = p[i]; const t = [v & 127]; while ((v >>= 7)) t.unshift(128 | (v & 127)); o.push(...t); } return der(6, new Uint8Array(o)); }
const NULL = new Uint8Array([5, 0]);
const ALG = o => SEQ(OID(o), NULL);
const SHA256 = '2.16.840.1.101.3.4.2.1', RSA = '1.2.840.113549.1.1.1', SHA256RSA = '1.2.840.113549.1.1.11';
function NAME(cn) { return SEQ(SET(SEQ(OID('2.5.4.3'), der(0x0c, te.encode(cn))))); }
function TIME(d, gen) { const z = n => String(n).padStart(2, '0');
  const s = (gen ? d.getUTCFullYear() : z(d.getUTCFullYear() % 100)) + z(d.getUTCMonth() + 1) + z(d.getUTCDate()) + z(d.getUTCHours()) + z(d.getUTCMinutes()) + z(d.getUTCSeconds()) + 'Z';
  return der(gen ? 0x18 : 0x17, te.encode(s)); }
// minimal DER reader for issuer/serial extraction
function derChildren(b) { const out = []; let p = 0; while (p < b.length) { const t = b[p]; let l = b[p + 1], h = 2;
  if (l & 0x80) { const n = l & 127; l = 0; for (let i = 0; i < n; i++) l = l * 256 + b[p + 2 + i]; h = 2 + n; }
  out.push({ tag: t, full: b.subarray(p, p + h + l), body: b.subarray(p + h, p + h + l) }); p += h + l; } return out; }

// ---------- keys
const RSAPARAMS = { name: 'RSASSA-PKCS1-v1_5', hash: 'SHA-256' };
async function rsaSign(key, data) { return new Uint8Array(await subtle.sign('RSASSA-PKCS1-v1_5', key, data)); }
async function generateKey(cn) {
  needCrypto();
  const kp = await subtle.generateKey({ ...RSAPARAMS, modulusLength: 2048, publicExponent: new Uint8Array([1, 0, 1]) }, true, ['sign', 'verify']);
  const spki = new Uint8Array(await subtle.exportKey('spki', kp.publicKey));
  const serial = (G.crypto || globalThis.crypto).getRandomValues(new Uint8Array(8)); serial[0] &= 0x7f;
  const now = new Date(Date.now() - 86400000), end = new Date(Date.UTC(2075, 0, 1));
  const tbs = SEQ(der(0xa0, INT(2)), INT(serial), ALG(SHA256RSA), NAME(cn), SEQ(TIME(now, false), TIME(end, true)), NAME(cn), spki);
  const sig = await rsaSign(kp.privateKey, tbs);
  const cert = SEQ(tbs, ALG(SHA256RSA), der(3, concat([new Uint8Array([0]), sig])));
  const pkcs8 = new Uint8Array(await subtle.exportKey('pkcs8', kp.privateKey));
  return { format: 'viranet-signing-key-v1', cn, created: new Date().toISOString(), pkcs8: b64(pkcs8), cert: b64(cert) };
}
async function importKey(k) {
  if (k.format !== 'viranet-signing-key-v1' && k.format !== 'viravpn-signing-key-v1') throw new Error('فایل کلید معتبر نیست');
  const priv = await subtle.importKey('pkcs8', unb64(k.pkcs8), RSAPARAMS, false, ['sign']);
  const cert = unb64(k.cert);
  const tbs = derChildren(derChildren(cert)[0].body)[0].body; const f = derChildren(tbs);
  const i0 = f[0].tag === 0xa0 ? 1 : 0;
  return { priv, cert, serial: f[i0].full, issuer: f[i0 + 2].full, spki: f[i0 + 5].full };
}

// ---------- v1 (JAR) signing
function mfLine(s) { const b = te.encode(s); if (b.length <= 70) return s + '\r\n';
  // wrap at 72 bytes incl. continuation space (JAR spec), ascii-safe split
  let out = '', cur = s; out += td.decode(te.encode(cur).subarray(0, 70)) + '\r\n'; let rest = te.encode(cur).subarray(70);
  while (rest.length) { out += ' ' + td.decode(rest.subarray(0, 69)) + '\r\n'; rest = rest.subarray(69); } return out; }
async function v1Files(entries, key) {
  let mf = 'Manifest-Version: 1.0\r\nCreated-By: viranet offline builder\r\n\r\n';
  let sfE = '';
  for (const en of entries) {
    const d = b64(await sha256(await entryData(en)));
    const sec = mfLine('Name: ' + en.name) + 'SHA-256-Digest: ' + d + '\r\n\r\n';
    mf += sec; sfE += mfLine('Name: ' + en.name) + 'SHA-256-Digest: ' + b64(await sha256(te.encode(sec))) + '\r\n\r\n';
  }
  const mfB = te.encode(mf);
  const mainSec = te.encode('Manifest-Version: 1.0\r\nCreated-By: viranet offline builder\r\n\r\n');
  const sf = te.encode('Signature-Version: 1.0\r\nCreated-By: viranet offline builder\r\nSHA-256-Digest-Manifest: ' + b64(await sha256(mfB)) +
    '\r\nSHA-256-Digest-Manifest-Main-Attributes: ' + b64(await sha256(mainSec)) + '\r\nX-Android-APK-Signed: 2\r\n\r\n' + sfE);
  const sig = await rsaSign(key.priv, sf);
  const signerInfo = SEQ(INT(1), SEQ(key.issuer, key.serial), ALG(SHA256), ALG(RSA), der(4, sig));
  const signed = SEQ(INT(1), SET(ALG(SHA256)), SEQ(OID('1.2.840.113549.1.7.1')), der(0xa0, key.cert), SET(signerInfo));
  const p7 = SEQ(OID('1.2.840.113549.1.7.2'), der(0xa0, signed));
  return [['META-INF/MANIFEST.MF', mfB], ['META-INF/CERT.SF', sf], ['META-INF/CERT.RSA', p7]];
}

// ---------- v2 signing
async function chunkDigest(sections) {
  const CH = 1 << 20, ds = [];
  for (const s of sections) for (let i = 0; i < s.length; i += CH) {
    const c = s.subarray(i, Math.min(s.length, i + CH));
    ds.push(await sha256(concat([new Uint8Array([0xa5]), u32(c.length), c])));
  }
  return sha256(concat([new Uint8Array([0x5a]), u32(ds.length), ...ds]));
}
async function v2Block(zip, key) {
  const digest = await chunkDigest([zip.body, zip.cd, zip.eocd]);
  const ALGID = 0x0103; // RSASSA-PKCS1-v1_5 with SHA2-256
  const signedData = concat([lp(lp(concat([u32(ALGID), lp(digest)]))), lp(lp(key.cert)), lp(new Uint8Array(0))]);
  const sig = await rsaSign(key.priv, signedData);
  const signer = concat([lp(signedData), lp(lp(concat([u32(ALGID), lp(sig)]))), lp(key.spki)]);
  const v2 = lp(lp(signer));
  const pair = concat([u64(4 + v2.length), u32(0x7109871a), v2]);
  const size = pair.length + 8 + 16;
  return concat([u64(size), pair, u64(size), te.encode('APK Sig Block 42')]);
}

// ---------- main
function prepareOvpn(text, staticKey) {
  const src = String(text || '').replace(/^\uFEFF/, '');
  if (!/^remote\s+\S+\s+\d+/m.test(src)) throw new Error('فایل OpenVPN خط remote ندارد');
  if (/^tls-crypt-v2\b/m.test(src)) throw new Error('tls-crypt-v2 در این سازنده پشتیبانی نمی‌شود');
  const ext = src.match(/^(tls-auth|tls-crypt)\s+(\S+)(?:\s+(\S+))?[ \t]*$/m);
  if (!ext) {
    if (staticKey && String(staticKey).trim()) throw new Error('این پیکربندی tls-auth یا tls-crypt ندارد. کلید اشتراکی IKE یا L2TP اینجا اعمال نمی‌شود.');
    return src;
  }
  if (ext[2].startsWith('[') || src.includes('<' + ext[1] + '>')) return src;
  const key = String(staticKey || '').trim();
  if (!key) throw new Error('این پیکربندی به فایل کلید استاتیک OpenVPN اشاره می‌کند. همان فایل را انتخاب کنید. این کلید، PSK جداگانهٔ آی‌پی‌سک نیست.');
  if (!/-----BEGIN [A-Za-z0-9 ]+-----/.test(key) || key.length > 20000) throw new Error('فایل کلید استاتیک OpenVPN شناخته نشد');
  const dir = ext[3] && !/^key-direction\s/m.test(src) ? '\nkey-direction ' + ext[3] : '';
  const block = '<' + ext[1] + '>\n' + key.replace(/\s+$/, '') + '\n</' + ext[1] + '>' + dir;
  return src.replace(ext[0], block);
}
function setupDocument(opts) {
  const cfg = opts.config || {};
  for (const banned of ['gateway_token', 'gateway_orders_token', 'github_token', 'bot_token', 'gateway_url']) {
    if (cfg[banned]) throw new Error('توکن یا نشانی درگاه در پروندهٔ اپ قرار نمی‌گیرد');
  }
  const profiles = (opts.profiles || []).map(p => {
    const group = p.group === 'new' ? 'new' : (p.group === 'old' ? 'old' : '');
    if (!group) throw new Error('گروه سرور باید new یا old باشد');
    const name = String(p.name || '').trim().slice(0, 80);
    if (!name) throw new Error('نام سرور خالی است');
    const country = /^[A-Za-z]{2}$/.test(String(p.country || '').trim()) ? String(p.country).trim().toUpperCase() : '';
    if (String(p.country || '').trim() && !country) throw new Error('کد کشور باید دو حرف لاتین یا خالی باشد');
    let slot = null;
    if (p.slot !== '' && p.slot != null) {
      slot = Number(p.slot);
      if (!Number.isInteger(slot) || slot < 1 || slot > 99) throw new Error('شماره ردیف باید از ۱ تا ۹۹ یا خالی باشد');
    }
    return { group, name, country, slot, ovpn: prepareOvpn(p.ovpn, p.staticKey) };
  });
  const plans = (opts.plans || []).map((p, i) => ({
    title: String(p.title || '').trim().slice(0, 80),
    price_toman: Math.max(0, parseInt(p.price_toman, 10) || 0),
    kind: ['new', 'renew', 'both'].includes(p.kind) ? p.kind : 'both',
    sort: i + 1
  })).filter(p => p.title);
  return {
    format: 'viranet-setup-v1', app_name: String(cfg.app_name || ''),
    card_number: String(opts.card_number || ''), card_holder: String(opts.card_holder || ''),
    card_bank: String(opts.card_bank || ''), support_text: String(opts.support_text || ''),
    plans, profiles
  };
}
const BANNED_KEYS = ['gateway_token', 'gateway_orders_token', 'github_token', 'bot_token', 'gateway_url'];
// Merge the operator's settings into the template config.json. key_passphrase (passphrase of the encrypted
// .ovpn client keys, one value for all servers) is kept from the template when the field is left empty.
// Its value is never logged.
function applyConfig(cfg, conf, log) {
  log = log || (() => {});
  conf = Object.assign({}, conf || {});
  for (const banned of BANNED_KEYS) {
    if (conf[banned]) throw new Error('توکن یا نشانی درگاه داخل APK نوشته نمی‌شود');
    delete cfg[banned]; delete conf[banned];
  }
  if (conf.key_passphrase == null || conf.key_passphrase === '') delete conf.key_passphrase;
  else {
    if (typeof conf.key_passphrase !== 'string') throw new Error('گذرواژهٔ کلید فایل‌های ovpn باید متن باشد');
    conf.key_passphrase = conf.key_passphrase.replace(/[\r\n]+$/, '');
    if (/[\r\n]/.test(conf.key_passphrase)) throw new Error('گذرواژهٔ کلید فایل‌های ovpn نباید چندخطی باشد');
  }
  Object.assign(cfg, conf);
  if (typeof cfg.key_passphrase !== 'string') cfg.key_passphrase = '';
  log(conf.key_passphrase ? 'گذرواژهٔ کلید فایل‌های ovpn تنظیم شد' :
      (cfg.key_passphrase ? 'گذرواژهٔ کلید فایل‌های ovpn از قالب نگه داشته شد' : 'هشدار: گذرواژهٔ کلید فایل‌های ovpn خالی است؛ پروفایل‌های رمزدار وصل نمی‌شوند'));
  return cfg;
}
const SERVER_GROUPS = ['mr', 's1s7'];
const AUTO_GROUP = 'auto';
// "auto" (0.5.0 unified app): keep every pack, the backend picks the group after login.
// "mr" (product 19) or "s1s7" (other products): pin one pack; the other baked pack leaves the APK.
function pinServerGroup(entries, cfg, log) {
  log = log || (() => {});
  if (cfg.server_group == null || cfg.server_group === '') return entries;
  const g = String(cfg.server_group).trim().toLowerCase();
  if (g === AUTO_GROUP) {
    const miss = SERVER_GROUPS.filter(x => !entries.some(e => e.name === 'assets/servers/' + x + '.json'));
    if (miss.length) throw new Error('حالت «همهٔ سرورها» قالب ۰.۵.۰ یا تازه‌تر می‌خواهد؛ این قالب بستهٔ ' + miss.join(' و ') + ' را ندارد.');
    cfg.server_group = AUTO_GROUP;
    log('گروه سرور: همه (mr و s1 تا s7)؛ بعد از ورود، سرور واسط گروه حساب را تعیین می‌کند');
    return entries;
  }
  if (!SERVER_GROUPS.includes(g)) throw new Error('گروه سرور باید auto، mr یا s1s7 باشد');
  cfg.server_group = g;
  if (!entries.some(e => e.name === 'assets/servers/' + g + '.json')) throw new Error('این قالب بستهٔ سرور گروه ' + g + ' را ندارد. قالب تازه‌تر بسازید.');
  const drop = SERVER_GROUPS.filter(x => x !== g).map(x => 'assets/servers/' + x + '.json');
  log('گروه سرور: ' + g);
  return entries.filter(e => !drop.includes(e.name));
}
// Same rule as the app and the Gradle release guard: http(s) with a real host, never example.com.
const DEFAULT_BACKEND = 'https://viranet.silentping.site';
function realBackend(url) {
  const u = String(url || '').trim();
  if (!/^https?:\/\/[^\s]+$/i.test(u)) return false;
  const host = u.replace(/^https?:\/\//i, '').split('/')[0].split(':')[0].toLowerCase();
  return !!host && host !== 'example.com' && !host.endsWith('.example.com');
}

// ---------- encrypted PKCS#8 (PBES2 / PBKDF2 / AES-CBC) check for the shared ovpn key passphrase
function derAt(b, p) {
  const tag = b[p]; let len = b[p + 1], q = p + 2;
  if (len & 0x80) { const n = len & 0x7f; len = 0; for (let i = 0; i < n; i++) len = len * 256 + b[q + i]; q += n; }
  return { tag, start: q, end: q + len, tlv: b.subarray(p, q + len) };
}
function derKids(b, node) { const out = []; let p = node.start; while (p < node.end) { const k = derAt(b, p); out.push(k); p = k.end; } return out; }
function hex(b) { return Array.from(b, x => x.toString(16).padStart(2, '0')).join(''); }
const OID_HEX = o => hex(OID(o));
const PBES2 = '1.2.840.113549.1.5.13', PBKDF2 = '1.2.840.113549.1.5.12';
const PRF = { '1.2.840.113549.2.7': 'SHA-1', '1.2.840.113549.2.9': 'SHA-256', '1.2.840.113549.2.10': 'SHA-384', '1.2.840.113549.2.11': 'SHA-512' };
const AES = { '2.16.840.1.101.3.4.1.2': 16, '2.16.840.1.101.3.4.1.42': 32 };
function oidName(b, node, table) { const h = hex(node.tlv); for (const k of Object.keys(table)) if (OID_HEX(k) === h) return k; return null; }
function pemDer(pem) { return unb64(pem.replace(/-----[^-]+-----/g, '').replace(/\s+/g, '')); }
async function openEncryptedPkcs8(pem, pass) {
  const b = pemDer(pem);
  const top = derAt(b, 0), [alg, data] = derKids(b, top), [oid, params] = derKids(b, alg);
  if (hex(oid.tlv) !== OID_HEX(PBES2)) throw new Error('unsupported');
  const [kdf, enc] = derKids(b, params), [kOid, kParams] = derKids(b, kdf);
  if (hex(kOid.tlv) !== OID_HEX(PBKDF2)) throw new Error('unsupported');
  const kp = derKids(b, kParams);
  const salt = b.slice(kp[0].start, kp[0].end);
  let iter = 0; for (let i = kp[1].start; i < kp[1].end; i++) iter = iter * 256 + b[i];
  let hash = 'SHA-1';
  for (const k of kp.slice(2)) if (k.tag === 0x30) { const name = oidName(b, derKids(b, k)[0], PRF); if (!name) throw new Error('unsupported'); hash = PRF[name]; }
  const [eOid, ivN] = derKids(b, enc); const aes = oidName(b, eOid, AES); if (!aes) throw new Error('unsupported');
  const base = await subtle.importKey('raw', te.encode(pass), 'PBKDF2', false, ['deriveKey']);
  const key = await subtle.deriveKey({ name: 'PBKDF2', salt, iterations: iter, hash }, base, { name: 'AES-CBC', length: AES[aes] * 8 }, false, ['decrypt']);
  let plain;
  try { plain = new Uint8Array(await subtle.decrypt({ name: 'AES-CBC', iv: b.slice(ivN.start, ivN.end) }, key, b.slice(data.start, data.end))); }
  catch (e) { return false; }                                     // bad padding = wrong passphrase
  if (plain[0] !== 0x30) return false;
  try { return derAt(plain, 0).end === plain.length; } catch (e) { return false; }
}
function collectStrings(v, out) {
  if (typeof v === 'string') out.push(v);
  else if (Array.isArray(v)) v.forEach(x => collectStrings(x, out));
  else if (v && typeof v === 'object') Object.values(v).forEach(x => collectStrings(x, out));
  return out;
}
const ENC_KEY_RE = /-----BEGIN ENCRYPTED PRIVATE KEY-----[\s\S]*?-----END ENCRYPTED PRIVATE KEY-----/g;
// Count how many baked client keys (assets/servers/*.json) open with this passphrase. Never logs the passphrase.
async function checkKeyPassphrase(entries, pass) {
  needCrypto();
  const keys = new Set();
  for (const e of entries.filter(e => /^assets\/servers\/[^/]+\.json$/.test(e.name))) {
    let doc; try { doc = JSON.parse(td.decode(await entryData(e))); } catch (err) { continue; }
    for (const s of collectStrings(doc, [])) for (const m of s.match(ENC_KEY_RE) || []) keys.add(m);
  }
  let ok = 0, unsupported = 0;
  for (const k of keys) {
    try { if (pass && await openEncryptedPkcs8(k, pass)) ok++; } catch (e) { unsupported++; }
  }
  return { total: keys.size, ok, unsupported };
}
async function verifyKeyPassphrase(apkBytes, pass) { return checkKeyPassphrase(readZip(apkBytes), pass); }

function staleSig(name) {
  return /^META-INF\/.*\.(SF|RSA|DSA|EC|MF)$/i.test(name);
}
async function buildApk(apkBytes, opts, keyObj, log) {
  log = log || (() => {});
  needCrypto();
  const key = await importKey(keyObj);
  log('خواندن APK…');
  let entries = readZip(apkBytes).filter(e => !staleSig(e.name));
  const byName = Object.fromEntries(entries.map(e => [e.name, e]));
  // config.json
  const cfgE = byName['assets/config.json'];
  if (!cfgE) throw new Error('این APK قالب viranet نیست (assets/config.json ندارد)');
  const cfg = JSON.parse(td.decode(await entryData(cfgE)));
  const oldName = cfg.app_name;
  applyConfig(cfg, opts.config, log);
  entries = pinServerGroup(entries, cfg, log);
  Object.assign(cfgE, await makeEntry('assets/config.json', te.encode(JSON.stringify(cfg, null, 1)), true));
  log('config.json به‌روز شد');
  if (opts.config && opts.config.app_name && oldName && opts.config.app_name !== oldName) {
    const m = byName['AndroidManifest.xml'];
    const r = axmlReplace(await entryData(m), oldName, opts.config.app_name);
    if (r.hits) { Object.assign(m, await makeEntry('AndroidManifest.xml', r.data, true)); log('نام اپ در مانیفست عوض شد'); }
    else log('هشدار: نام قبلی در مانیفست پیدا نشد');
  }
  if (opts.versionCode || opts.versionName) {
    const m = byName['AndroidManifest.xml']; let x = new Uint8Array(await entryData(m));
    const cur = axmlVersion(x);
    if (opts.versionName && cur.name && opts.versionName !== cur.name) x = axmlReplace(x, cur.name, opts.versionName).data;
    if (opts.versionCode) {
      const floor = Math.max(cur.code, Number(opts.minInstalled) || 0);
      if (!(opts.versionCode > floor)) throw new Error('versionCode باید از ' + floor + ' بیشتر باشد');
      axmlVersion(x, opts.versionCode);
    }
    Object.assign(m, await makeEntry('AndroidManifest.xml', x, true));
    log('نسخه: ' + (opts.versionName || cur.name) + ' (' + (opts.versionCode || cur.code) + ')');
  }
  if (!realBackend(cfg.backend_url))
    throw new Error('نشانی سرور مدیریت (بک‌اند) واقعی نیست' + (cfg.backend_url ? ' (' + cfg.backend_url + ')' : '') +
      '. با این APK ورود ممکن نیست و پیام «ورود در این نسخه فعال نیست» می‌آید. نشانی درست مثل ' + DEFAULT_BACKEND + ' را وارد کنید.');
  {
    const kc = await checkKeyPassphrase(entries, cfg.key_passphrase || '');
    if (kc.total && kc.unsupported) throw new Error('قالب کلیدی با رمزنگاری ناشناخته دارد؛ گذرواژه بررسی نشد.');
    if (kc.total && kc.ok !== kc.total)
      throw new Error('گذرواژهٔ کلید فایل‌های ovpn درست نیست: ' + kc.ok + ' از ' + kc.total + ' کلید باز شد. بدون گذرواژهٔ درست هیچ سروری وصل نمی‌شود.');
    log(kc.total ? 'گذرواژهٔ کلید بررسی شد: هر ' + kc.total + ' کلید باز شد' : 'هشدار: کلید رمزداری در بستهٔ سرورها پیدا نشد');
  }
  if (opts.icon) {
    // Since 0.4.8 the launcher icon is an adaptive icon (background/foreground/monochrome layers, renamed by the
    // resource shrinker). Swapping one PNG would leave round/themed icons on the old artwork, so it is refused.
    throw new Error('آیکون سفارشی از نسخهٔ ۰.۴.۸ پشتیبانی نمی‌شود: آیکون اپ adaptive است و با یک PNG درست عوض نمی‌شود. آیکون را در سورس با tools/make-launcher-icon.py بسازید.');
  }
  if (opts.embedProfiles) {
    const doc = setupDocument(opts);
    const payload = { format: 'viranet-profiles-v1', note: 'extractable-not-a-purchase-credential', profiles: doc.profiles };
    const made = await makeEntry('assets/server-profiles.json', te.encode(JSON.stringify(payload)), true);
    if (byName['assets/server-profiles.json']) Object.assign(byName['assets/server-profiles.json'], made);
    else entries.push(made);
    log('پروفایل‌ها داخل APK گذاشته شد. این متن از APK قابل استخراج است و رمز یا مجوز خرید نیست. اتصال اپ همچنان از بک‌اند همان حساب می‌آید.');
  }
  const manifest = byName['AndroidManifest.xml'];
  const pool = axmlStrings(new Uint8Array(await entryData(manifest)));
  if (!pool.includes('ir.viravpn.app')) throw new Error('شناسه نصب ir.viravpn.app در مانیفست نیست. سازنده آن را عوض نمی‌کند.');
  log('امضای v1…');
  for (const [n, d] of await v1Files(entries, key)) entries.push(await makeEntry(n, d, true));
  const zip = writeZip(entries);
  log('امضای v2…');
  const block = await v2Block(zip, key);
  const eocd = new Uint8Array(zip.eocd); new DataView(eocd.buffer).setUint32(16, zip.body.length + block.length, true);
  log('تمام شد ✅');
  return concat([zip.body, block, zip.cd, eocd]);
}

G.ViraApk = { applyConfig, buildApk, templateInfo, generateKey, readZip, entryData, axmlReplace, prepareOvpn, setupDocument, pinServerGroup,
  realBackend, verifyKeyPassphrase, checkKeyPassphrase, DEFAULT_BACKEND };
})(typeof window !== 'undefined' ? window : globalThis);
