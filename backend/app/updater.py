"""Self-update metadata from GitHub Releases, and the verified template APK.

The GitHub token stays in this process. Asset URLs from the API are accepted
only when they are this repository's release-asset endpoints; redirects are
limited to known GitHub download hosts and never carry the token.
"""
import hashlib, json, os, shutil, subprocess, threading, time, urllib.parse
import httpx
from . import db, updateguard

REPO_DEFAULT = "silent4time/viravpn"
META_TTL = 6 * 3600
ERROR_TTL = 15 * 60
FORCE_MIN_INTERVAL = 30
TEMPLATE_ASSET = "ViraVPN-template.apk"
SUMS_ASSET = "SHA256SUMS"
TOKEN_FILE = updateguard.Path("/etc/viravpn/token")
LOG = db.DATA_DIR / "update.log"
TEMPLATE_PATH = db.DATA_DIR / "template.apk"
_WANTED = frozenset({TEMPLATE_ASSET, SUMS_ASSET})
_meta_lock = threading.Lock()
_pull_lock = threading.Lock()
_last_pull_attempt = 0.0
# Tests inject these. Production resolves DNS and opens a direct connection.
TRANSPORT = None
RESOLVE = None


def current():
    try:
        return (updateguard.Path(__file__).resolve().parent.parent.parent / "VERSION").read_text().strip()
    except OSError:
        return "0.0.0"


def _ver(v):
    import re
    m = re.match(r"^v?(\d+)\.(\d+)\.(\d+)", v or "")
    return tuple(map(int, m.groups())) if m else (0, 0, 0)


def newer(a, b):
    return _ver(a) > _ver(b)


def token_state():
    saved = db.get("github_token")
    return updateguard.load_github_token("" if saved is None else str(saved), TOKEN_FILE)


def _repo():
    return updateguard.repo_name(os.environ.get("VIRA_REPO", REPO_DEFAULT))


def _client():
    kw = dict(timeout=httpx.Timeout(10.0, read=60.0), follow_redirects=False, trust_env=False)
    if TRANSPORT is not None:
        kw["transport"] = TRANSPORT
    return httpx.Client(**kw)


def _check_host(host):
    updateguard.assert_public_host(host, resolver=RESOLVE)


def _read_cache():
    raw = db.get("_upd_cache")
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw:
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError):
            return None
        return parsed if isinstance(parsed, dict) else None
    return None


def _write_cache(info):
    db.put("_upd_cache", info)


def _empty(error=""):
    return {"at": time.time(), "version": "", "error": updateguard.redact(error)[:300],
            "notes": "", "url": "", "tag": "", "assets": {}, "repo": ""}


def _cache_fresh(cached, force, now, repo):
    if not isinstance(cached, dict):
        return False
    if cached.get("repo") and cached.get("repo") != repo:
        return False
    try:
        age = now - float(cached.get("at") or 0)
    except (TypeError, ValueError):
        return False
    if age < 0:
        return False
    if force:
        return age < FORCE_MIN_INTERVAL
    if cached.get("error") or not cached.get("version"):
        return age < ERROR_TTL
    return age < META_TTL


def _http_error(code):
    hint = " (توکن؟)" if code in (401, 403, 404) else ""
    return "GitHub HTTP %s%s" % (code, hint)


def _auth_headers(url, repo, accept, tok):
    headers = {"Accept": accept, "User-Agent": "viravpn-updater", "X-GitHub-Api-Version": "2022-11-28"}
    path = urllib.parse.urlsplit(url).path
    asset = "/repos/%s/releases/assets/" % repo
    meta = "/repos/%s/releases/latest" % repo
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    if tok and host == updateguard.API_HOST and (path == meta or path.startswith(asset)):
        headers["Authorization"] = "Bearer " + tok
    return headers


def _read_capped(resp, max_bytes):
    buf = bytearray()
    for chunk in resp.iter_bytes():
        if len(buf) + len(chunk) > max_bytes:
            raise RuntimeError("حجم پاسخ بیش از حد مجاز است")
        buf += chunk
    return bytes(buf)


def _stream_to_part(resp, dest, max_bytes):
    tmp = dest.with_name(dest.name + ".part")
    if tmp.is_symlink():
        raise RuntimeError("مسیر موقت نامعتبر است")
    if tmp.exists():
        tmp.unlink()
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    fd = os.open(tmp, flags, 0o644)
    h = hashlib.sha256()
    total = 0
    try:
        with os.fdopen(fd, "wb") as fh:
            fd = -1
            for chunk in resp.iter_bytes(65536):
                if not chunk:
                    continue
                total += len(chunk)
                if total > max_bytes:
                    raise RuntimeError("حجم فایل بیش از حد مجاز است")
                h.update(chunk)
                fh.write(chunk)
            fh.flush()
            os.fsync(fh.fileno())
    except Exception:
        if fd >= 0:
            os.close(fd)
        if tmp.exists() and not tmp.is_symlink():
            tmp.unlink()
        raise
    return tmp, h.hexdigest()


def _open(url, repo, tok, accept, max_redirects):
    """Return ``(client, response)`` after validating each hop. Auth only on our API URL."""
    client = _client()
    current = url
    resp = None
    try:
        for _ in range(max_redirects + 1):
            _check_host(urllib.parse.urlsplit(current).hostname)
            req = client.build_request("GET", current, headers=_auth_headers(current, repo, accept, tok))
            resp = client.send(req, stream=True)
            if resp.status_code in (301, 302, 303, 307, 308):
                loc = resp.headers.get("location") or ""
                if tok and tok in loc:
                    raise RuntimeError("ریدایرکت نامعتبر است")
                _read_capped(resp, 65536)
                resp.close()
                resp = None
                current = updateguard.validate_redirect(current, loc, repo)
                continue
            return client, resp
        raise RuntimeError("ریدایرکت بیش از حد")
    except Exception:
        if resp is not None:
            resp.close()
        client.close()
        raise


def _get_bytes(url, repo, tok, accept, max_bytes, max_redirects):
    try:
        client, resp = _open(url, repo, tok, accept, max_redirects)
    except updateguard.UrlRejected as e:
        raise RuntimeError(str(e)) from None
    except httpx.HTTPError:
        raise RuntimeError("ارتباط با GitHub برقرار نشد") from None
    try:
        if resp.status_code != 200:
            raise RuntimeError(_http_error(resp.status_code))
        return _read_capped(resp, max_bytes)
    finally:
        resp.close()
        client.close()


def _get_file(url, repo, tok, dest, max_bytes):
    try:
        client, resp = _open(url, repo, tok, "application/octet-stream", 3)
    except updateguard.UrlRejected as e:
        raise RuntimeError(str(e)) from None
    except httpx.HTTPError:
        raise RuntimeError("ارتباط با GitHub برقرار نشد") from None
    try:
        if resp.status_code != 200:
            raise RuntimeError(_http_error(resp.status_code))
        return _stream_to_part(resp, dest, max_bytes)
    finally:
        resp.close()
        client.close()


def _fetch_meta(repo, tok):
    url = "https://api.github.com/repos/%s/releases/latest" % repo
    updateguard.validate_https_url(url, frozenset({updateguard.API_HOST}), allow_query=False)
    raw = _get_bytes(url, repo, tok, "application/vnd.github+json", updateguard.MAX_META_BYTES, 0)
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeError, ValueError, TypeError):
        raise RuntimeError("پاسخ GitHub نامعتبر است")
    if not isinstance(data, dict):
        raise RuntimeError("پاسخ GitHub نامعتبر است")
    import re
    tag = str(data.get("tag_name") or "")
    if not re.fullmatch(r"v?\d+\.\d+\.\d+", tag):
        raise RuntimeError("برچسب نسخه نامعتبر است")
    assets = {}
    for item in data.get("assets") or []:
        if not isinstance(item, dict) or item.get("name") not in _WANTED:
            continue
        link = item.get("url")
        if not isinstance(link, str):
            continue
        try:
            assets[item["name"]] = updateguard.validate_asset_api(link, repo)
        except updateguard.UrlRejected:
            continue
    page = ""
    html = data.get("html_url")
    if isinstance(html, str) and html:
        try:
            page = updateguard.validate_release_page(html, repo)
        except updateguard.UrlRejected:
            page = ""
    return {"at": time.time(), "version": tag.lstrip("vV"), "error": "",
            "notes": updateguard.redact(data.get("body") or "")[:8000], "url": page,
            "tag": tag, "assets": assets, "repo": repo}


def latest(force=False):
    try:
        repo = _repo()
    except updateguard.UrlRejected as e:
        return _empty(str(e))
    now = time.time()
    with _meta_lock:
        cached = _read_cache()
        if _cache_fresh(cached, force, now, repo):
            return cached
        tok, problem = token_state()
        if problem:
            info = _empty(problem)
        else:
            try:
                info = _fetch_meta(repo, tok)
            except Exception as e:
                info = _empty(str(e) or "بررسی نسخه ناموفق بود")
        info["repo"] = repo
        info["error"] = updateguard.redact(info.get("error") or "")[:300]
        info["notes"] = updateguard.redact(info.get("notes") or "")[:8000]
        _write_cache(info)
        return info


def status(force=False):
    info = latest(force)
    cur = current()
    version = info.get("version") or ""
    return {"current": cur, "latest": version,
            "available": bool(version) and newer(version, cur),
            "notes": info.get("notes") or "", "url": info.get("url") or "",
            "error": info.get("error") or "", "checked": info.get("at"), "running": running()}


def _local_matches(digest):
    if not TEMPLATE_PATH.is_file() or TEMPLATE_PATH.is_symlink():
        return False
    try:
        got = updateguard.sha256_file(TEMPLATE_PATH, updateguard.MAX_RELEASE_BYTES)
    except (OSError, ValueError):
        return False
    return updateguard.same_digest(got, digest)


def pull_template():
    """Download the latest template APK (SHA256SUMS). Skips the APK body when it already matches."""
    global _last_pull_attempt
    if not _pull_lock.acquire(blocking=False):
        raise RuntimeError("دریافت قالب در حال اجراست")
    try:
        now = time.time()
        if now - _last_pull_attempt < 20:
            raise RuntimeError("چند ثانیه دیگر دوباره تلاش کنید")
        _last_pull_attempt = now
        info = latest(force=True)
        if info.get("error"):
            raise RuntimeError(info["error"])
        if not info.get("version"):
            raise RuntimeError("نسخه‌ای در ریلیز پیدا نشد")
        repo = info.get("repo") or _repo()
        tok, problem = token_state()
        if problem:
            raise RuntimeError(problem)
        sums_url = (info.get("assets") or {}).get(SUMS_ASSET)
        if not sums_url:
            raise RuntimeError("فایل SHA256SUMS در ریلیز نیست")
        sums_url = updateguard.validate_asset_api(sums_url, repo)
        blob = _get_bytes(sums_url, repo, tok, "application/octet-stream", updateguard.MAX_SUMS_BYTES, 3)
        try:
            text = blob.decode("utf-8")
        except UnicodeError:
            raise RuntimeError("SHA256SUMS نامعتبر است")
        try:
            digest = updateguard.parse_sha256sums(text, TEMPLATE_ASSET)
        except ValueError as e:
            raise RuntimeError(str(e)) from None
        if _local_matches(digest):
            db.put("template_sha256", digest)
            db.put("template_version", info["version"])
            return info["version"]
        apk_url = (info.get("assets") or {}).get(TEMPLATE_ASSET)
        if not apk_url:
            raise RuntimeError("فایل قالب در ریلیز نیست")
        apk_url = updateguard.validate_asset_api(apk_url, repo)
        tmp, got = _get_file(apk_url, repo, tok, TEMPLATE_PATH, updateguard.MAX_RELEASE_BYTES)
        if not updateguard.same_digest(got, digest):
            if tmp.exists() and not tmp.is_symlink():
                tmp.unlink()
            raise RuntimeError("checksum مطابقت ندارد")
        os.replace(tmp, TEMPLATE_PATH)
        os.chmod(TEMPLATE_PATH, 0o644)
        db.put("template_sha256", digest)
        db.put("template_version", info["version"])
        return info["version"]
    finally:
        _pull_lock.release()


def running():
    if not shutil.which("systemctl"):
        return False
    try:
        return subprocess.run(
            ["systemctl", "is-active", "--quiet", "viravpn-update"],
            capture_output=True, timeout=5).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def update_shell(cli, log_path):
    import shlex
    return "%s update > %s 2>&1" % (shlex.quote(cli), shlex.quote(str(log_path)))


def run_update():
    """Same as ``viravpn update``, detached. The shell command is quoted."""
    cli = shutil.which("viravpn") or "/usr/local/bin/viravpn"
    if not os.path.isfile(cli):
        raise RuntimeError("دستور viravpn پیدا نشد (با install.sh نصب کنید)")
    if running():
        return "به‌روزرسانی در حال اجراست"
    script = update_shell(cli, LOG)
    try:
        if shutil.which("systemd-run"):
            subprocess.run(
                ["systemd-run", "--unit", "viravpn-update", "--collect", "/bin/bash", "-c", script],
                check=True, capture_output=True, text=True, timeout=20)
        else:
            subprocess.Popen(["/bin/bash", "-c", script], start_new_session=True)
    except Exception as e:
        raise RuntimeError(updateguard.redact(str(e))[:300] or "شروع به‌روزرسانی ناموفق بود") from None
    return "به‌روزرسانی شروع شد؛ چند ثانیه دیگر صفحه را تازه کنید"


def log():
    try:
        text = LOG.read_text(encoding="utf-8", errors="replace")[-4000:]
    except OSError:
        return ""
    return updateguard.redact(text)
