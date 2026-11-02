"""Self-update from GitHub Releases (mirrors Carunit-login-WP Updater: releases/latest, tag without 'v',
SemVer compare, 6h cache, fixed asset names, sha256 verification)."""
import hashlib, json, os, pathlib, re, shutil, subprocess, time
import httpx
from . import db

REPO = os.environ.get("VIRA_REPO", "silent4time/viravpn")
CACHE_TTL = 6 * 3600
TEMPLATE_ASSET = "ViraVPN-template.apk"
SUMS_ASSET = "SHA256SUMS"
ROOT = pathlib.Path(__file__).resolve().parent.parent.parent
TOKEN_FILE = pathlib.Path("/etc/viravpn/token")
LOG = db.DATA_DIR / "update.log"
TEMPLATE_PATH = db.DATA_DIR / "template.apk"

def current() -> str:
    try: return (ROOT / "VERSION").read_text().strip()
    except OSError: return "0.0.0"

def _ver(v):
    m = re.match(r"^v?(\d+)\.(\d+)\.(\d+)", v or "")
    return tuple(map(int, m.groups())) if m else (0, 0, 0)

def newer(a, b) -> bool: return _ver(a) > _ver(b)

def token() -> str:
    t = db.get("github_token") or ""
    if not t and TOKEN_FILE.exists():
        try: t = TOKEN_FILE.read_text().strip()
        except OSError: pass
    return t

def _h(accept="application/vnd.github+json"):
    h = {"Accept": accept, "User-Agent": "viravpn-updater", "X-GitHub-Api-Version": "2022-11-28"}
    if token(): h["Authorization"] = "Bearer " + token()
    return h

def latest(force=False) -> dict:
    c = db.get("_upd_cache")
    if c and not force:
        c = json.loads(c)
        if time.time() - c.get("at", 0) < (CACHE_TTL if c.get("version") else 3600): return c
    info = {"at": time.time(), "version": "", "error": ""}
    try:
        r = httpx.get(f"https://api.github.com/repos/{REPO}/releases/latest", headers=_h(), timeout=8)
        if r.status_code != 200: raise RuntimeError(f"GitHub HTTP {r.status_code}" + (" (توکن؟)" if r.status_code in (401, 404) else ""))
        d = r.json()
        info.update(version=d["tag_name"].lstrip("vV"), tag=d["tag_name"], notes=d.get("body") or "", url=d.get("html_url"),
                    published=d.get("published_at"), assets={a["name"]: a["url"] for a in d.get("assets", [])})
    except Exception as e:
        info["error"] = str(e)
    db.put("_upd_cache", json.dumps(info)); return info

def status(force=False) -> dict:
    l = latest(force); cur = current()
    return {"current": cur, "latest": l.get("version"), "available": bool(l.get("version")) and newer(l["version"], cur),
            "notes": l.get("notes", ""), "url": l.get("url"), "error": l.get("error"), "checked": l.get("at"),
            "running": running()}

def _asset(info, name) -> bytes:
    u = (info.get("assets") or {}).get(name)
    if not u: raise RuntimeError(f"فایل {name} در ریلیز نیست")
    r = httpx.get(u, headers=_h("application/octet-stream"), timeout=300, follow_redirects=True); r.raise_for_status()
    return r.content

def _verify(info, name, data):
    sums = _asset(info, SUMS_ASSET).decode()
    for line in sums.splitlines():
        p = line.split()
        if len(p) == 2 and p[1].lstrip("*") == name:
            if hashlib.sha256(data).hexdigest() != p[0].lower(): raise RuntimeError("checksum مطابقت ندارد")
            return
    raise RuntimeError(f"checksum برای {name} در SHA256SUMS نیست")

def pull_template() -> str:
    """Download the latest template APK from the release (verified by SHA256SUMS) for the admin."""
    info = latest(force=True)
    if info.get("error"): raise RuntimeError(info["error"])
    data = _asset(info, TEMPLATE_ASSET); _verify(info, TEMPLATE_ASSET, data)
    TEMPLATE_PATH.write_bytes(data); db.put("template_version", info["version"]); return info["version"]

def running() -> bool:
    return subprocess.run(["systemctl", "is-active", "--quiet", "viravpn-update"], capture_output=True).returncode == 0 \
        if shutil.which("systemctl") else False

def run_update() -> str:
    """Same as `viravpn update`, detached in its own systemd unit (the update restarts this service)."""
    cli = shutil.which("viravpn") or "/usr/local/bin/viravpn"
    if not os.path.exists(cli): raise RuntimeError("دستور viravpn پیدا نشد (با install.sh نصب کنید)")
    if running(): return "به‌روزرسانی در حال اجراست"
    if shutil.which("systemd-run"):
        subprocess.run(["systemd-run", "--unit", "viravpn-update", "--collect", "/bin/bash", "-c",
                        f"{cli} update > {LOG} 2>&1"], check=True, capture_output=True)
    else:
        subprocess.Popen(["/bin/bash", "-c", f"{cli} update > {LOG} 2>&1"], start_new_session=True)
    return "به‌روزرسانی شروع شد؛ چند ثانیه دیگر صفحه را تازه کنید"

def log() -> str:
    try: return LOG.read_text()[-4000:]
    except OSError: return ""
