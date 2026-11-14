#!/usr/bin/env python3
"""viranet release audit of a finished (signed) APK. Never prints secret values, only pass/fail.

usage: audit-release-apk.py <apk> <mr|s1s7|auto>   (auto = 0.5.0 unified app with both packs) [--forbid-file F ...] [--json out.json]
Checks: config.json (real backend URL, group, key passphrase), baked server pack (hosts/ports/protos per row),
encrypted client keys open with the baked passphrase, tunnel-fix lines in the dex, manifest (package, version,
label, adaptive icon, allowBackup=false, backup rules), no forbidden strings (tokens, signing passwords, NV panel
host, plaintext private keys).
"""
import json, re, subprocess, sys, tempfile, os, zipfile

BT = "/opt/android-sdk/build-tools/36.0.0"
EXPECT = {
    "mr": {1: [("mr.novinland.xyz", "1370", "tcp")], 2: [("mr.novinland.xyz", "1360", "udp")]},
    "s1s7": {**{n: [(f"s{n}.novinland.xyz", None, None)] for n in range(1, 7)},
             7: [("s7.novinland.xyz", "71", "udp"), ("s7.novinland.xyz", "70", "tcp")]},
}
TUNNEL_LINES = ['pull-filter ignore "redirect-gateway"', 'pull-filter ignore "ifconfig-ipv6"',
                'pull-filter ignore "route-ipv6"', "route 0.0.0.0 0.0.0.0 ", "1.1.1.1", "8.8.8.8"]

def remotes(ovpn):
    proto = (re.search(r"^proto\s+(\S+)", ovpn, re.M) or [None, None])[1]
    out = []
    for m in re.finditer(r"^remote\s+(\S+)\s+(\d+)(?:\s+(\S+))?", ovpn, re.M):
        p = (m.group(3) or proto or "udp").lower().replace("-client", "")
        out.append((m.group(1).lower(), m.group(2), p))
    return out

def main():
    a = sys.argv[1:]; apk, group = a[0], a[1]
    forbid = [a[i + 1] for i, x in enumerate(a) if x == "--forbid-file"]
    jout = a[a.index("--json") + 1] if "--json" in a else None
    res = []
    def check(name, ok, detail=""):
        res.append({"check": name, "ok": bool(ok), "detail": detail}); print(("PASS " if ok else "FAIL ") + name + (f" — {detail}" if detail else ""))
    z = zipfile.ZipFile(apk)
    cfg = json.loads(z.read("assets/config.json"))
    url = cfg.get("backend_url", ""); host = url.split("://")[-1].split("/")[0].split(":")[0].lower()
    check("config: backend_url real https", url.startswith("https://") and host and not host.endswith("example.com"), url)
    check("config: server_group", cfg.get("server_group") == group, str(cfg.get("server_group")))
    kp = cfg.get("key_passphrase") or ""
    check("config: key passphrase set", bool(kp), "set" if kp else "empty")
    names = z.namelist()
    packs = sorted(n for n in names if n.startswith("assets/servers/"))
    want_groups = ["mr", "s1s7"] if group == "auto" else [group]
    check("pack: baked groups", packs == [f"assets/servers/{g}.json" for g in want_groups], ", ".join(packs))
    keys_ok = 0; keys_total = 0; all_rows = {}
    for pg in want_groups:
      doc = json.loads(z.read(f"assets/servers/{pg}.json"))
      check(f"pack {pg}: format/group", doc.get("format") == "viranet-servers-v1" and doc.get("group") == pg, f"{doc.get('format')} {doc.get('group')}")
      rows = {s["id"]: s for s in doc["servers"]}; all_rows[pg] = rows
      exp = EXPECT[pg]
      check(f"pack {pg}: row count", sorted(rows) == sorted(exp), f"{len(rows)} rows")
      for n, want in exp.items():
        got = [r for o in rows.get(n, {}).get("ovpns", []) for r in remotes(o)]
        ok = len(got) == len(want) and all(g[0] == w[0] and (w[1] is None or g[1] == w[1]) and (w[2] is None or g[2] == w[2]) for g, w in zip(got, want))
        check(f"pack {pg}: row {n} remotes", ok, "; ".join(f"{h} {p}/{pr}" for h, p, pr in got))
        for o in rows.get(n, {}).get("ovpns", []):
            m = re.search(r"<key>\s*(.*?)\s*</key>", o, re.S)
            keys_total += 1
            if not m: continue
            k = m.group(1)
            if "BEGIN ENCRYPTED PRIVATE KEY" not in k: continue
            with tempfile.TemporaryDirectory() as t:
                os.chmod(t, 0o700)
                open(f"{t}/k.pem", "w").write(k + "\n"); open(f"{t}/p", "w").write(kp)
                r = subprocess.run(["openssl", "pkey", "-in", f"{t}/k.pem", "-passin", f"file:{t}/p", "-noout"], capture_output=True)
                keys_ok += r.returncode == 0
    check("keys: every client key is encrypted and opens with the baked passphrase", keys_total and keys_ok == keys_total, f"{keys_ok}/{keys_total}")
    dex = b"".join(z.read(n) for n in names if re.match(r"classes\d*\.dex$", n))
    missing = [l for l in TUNNEL_LINES if l.encode() not in dex]
    check("dex: tunnel routing/DNS/IPv6 fix lines", not missing, "missing: " + ", ".join(missing) if missing else "all present")
    data = [n for n in names if n.startswith(("assets/", "res/"))]  # libs/dex carry OpenSSL's PEM header constants
    bad = [n for n in data if re.search(rb"-----BEGIN (RSA |EC )?PRIVATE KEY-----", z.read(n))]
    check("secrets: no unencrypted private key in assets/res", not bad, ", ".join(bad))
    blob = b"".join(z.read(n) for n in names)
    hits = []
    for f in forbid:
        for line in open(f, encoding="utf-8", errors="ignore").read().splitlines():
            v = line.split("p12: ", 1)[1].strip() if "p12: " in line else line.strip()
            if len(v) >= 12 and ("p12: " in line or f.endswith("token")) and v.encode() in blob: hits.append(os.path.basename(f))
    for pat in [rb"nvgw_[A-Za-z0-9_-]{20,}", rb"nvpanel\.silentping\.site", rb"NV_GATEWAY_TOKEN", rb"Bearer [A-Za-z0-9._-]{20,}"]:
        if re.search(pat, blob): hits.append(pat.decode())
    check("secrets: no NV token / signing password / panel host in APK", not hits, ", ".join(hits) if hits else "none found")
    # Code/native libs are not scanned: a short passphrase can occur by chance in binary tables.
    kp_in = [n for n in data if kp and kp.encode() in z.read(n)]
    check("secrets: key passphrase only in assets/config.json among assets/res (by design)", kp_in == ["assets/config.json"], ", ".join(kp_in))
    badge = subprocess.run([f"{BT}/aapt2", "dump", "badging", apk], capture_output=True, text=True).stdout
    mf = subprocess.run([f"{BT}/aapt2", "dump", "xmltree", "--file", "AndroidManifest.xml", apk], capture_output=True, text=True).stdout
    pk = re.search(r"package: name='([^']+)' versionCode='(\d+)' versionName='([^']+)'", badge)
    check("manifest: package/version", pk is not None, " ".join(pk.groups()) if pk else "")
    check("manifest: label viranet", "application: label='viranet'" in badge)
    icon = re.search(r"application: label='[^']*' icon='([^']+)'", badge)
    it = subprocess.run([f"{BT}/aapt2", "dump", "xmltree", "--file", icon.group(1), apk], capture_output=True, text=True).stdout if icon else ""
    check("icon: adaptive with background/foreground/monochrome", all(x in it for x in ("adaptive-icon", "background", "foreground", "monochrome")), icon.group(1) if icon else "")
    check("manifest: allowBackup=false", re.search(r"allowBackup\(0x01010280\)=false", mf) is not None)
    check("manifest: backup + data-extraction rules", "fullBackupContent" in mf and "dataExtractionRules" in mf)
    check("manifest: launcher ir.viranet.MainActivity", "launchable-activity: name='ir.viranet.MainActivity'" in badge)
    if jout: json.dump({"apk": os.path.basename(apk), "group": group, "results": res,
                        "remotes": {pg: {n: [r for o in rows[n]["ovpns"] for r in remotes(o)] for n in rows} for pg, rows in all_rows.items()}},
                       open(jout, "w"), ensure_ascii=False, indent=1)
    sys.exit(0 if all(r["ok"] for r in res) else 1)

main()
