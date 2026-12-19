"""Self-update metadata from GitHub Releases, and the verified template APK.

The GitHub token stays in this process. Asset URLs from the API are accepted
only when they are this repository's release-asset endpoints; redirects are
limited to known GitHub download hosts and never carry the token.
"""
import hashlib, json, os, re, shutil, subprocess, threading, time, urllib.parse
import httpx
from . import db, updateguard

# Canonical private repo after the owner's rename. GitHub treats the slug case-insensitively.
REPO_DEFAULT = "silent4time/ViraNet"
META_TTL = 60
ERROR_TTL = 15 * 60
FORCE_MIN_INTERVAL = 30
TEMPLATE_ASSET = "viranet-template.apk"
TEMPLATE_ASSET_ALIASES = ("viranet-template.apk", "ViraVPN-template.apk")
SUMS_ASSET = "SHA256SUMS"
TOKEN_FILES = (updateguard.Path("/etc/viranet/token"), updateguard.Path("/etc/viravpn/token"))
TOKEN_FILE = TOKEN_FILES[0]
LOG = db.DATA_DIR / "update.log"
TEMPLATE_PATH = db.DATA_DIR / "template.apk"
_WANTED = frozenset(set(TEMPLATE_ASSET_ALIASES) | {SUMS_ASSET})
# Installed Android apps ask for this name only. Do not widen it: a Windows asset must not be
# chosen as the phone APK.
_APP_RE = re.compile(r"^viranet-\d+\.\d+\.\d+\.apk$")
# GitHub release asset for the Windows client. The Android regex above does not match it.
_WIN_RE = re.compile(r"^viranet-(\d+\.\d+\.\d+)-windows\.(exe|zip)$")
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


def version_code_of(version):
    """Same numbering as the Android app: 0.7.0 -> 700, 0.6.11 -> 611."""
    m = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", version or "")
    if not m:
        return 0
    major, minor, patch = (int(x) for x in m.groups())
    if major > 99 or minor > 99 or patch > 99:
        return 0
    return major * 1000 + minor * 100 + patch


def android_asset_name(version):
    """Panel label, same shape as viranet-X.Y.Z-windows.exe."""
    ver = str(version or "").strip()
    if ver[:1] in ("v", "V"):
        ver = ver[1:]
    if not re.fullmatch(r"\d+\.\d+\.\d+", ver):
        return ""
    return "viranet-%s-android.apk" % ver


def pick_app_asset(names):
    """Newest full Android APK. Template and Windows names are ignored."""
    matched = [n for n in names if isinstance(n, str) and _APP_RE.match(n)]
    if not matched:
        return ""
    return sorted(matched, key=lambda n: _ver(n[len("viranet-"):-4]))[-1]


def pick_windows_asset(names):
    """Newest Windows installer or zip. An equal version prefers the .exe."""
    matched = []
    for n in names:
        m = _WIN_RE.match(n) if isinstance(n, str) else None
        if not m:
            continue
        matched.append((n, _ver(m.group(1)), n.endswith(".exe")))
    if not matched:
        return ""
    matched.sort(key=lambda item: (item[1], item[2]))
    return matched[-1][0]


def windows_should_replace(local_code, remote_code, file_exists):
    """True when the GitHub Windows asset should replace the file on disk."""
    if not file_exists:
        return remote_code > 0
    try:
        local_code = int(local_code or 0)
        remote_code = int(remote_code or 0)
    except (TypeError, ValueError):
        return False
    return remote_code > local_code


def windows_download_url(asset_name):
    if isinstance(asset_name, str) and asset_name.endswith(".zip"):
        return "/download/latest-windows.zip"
    return "/download/latest-windows.exe"


def _token_paths():
    paths = []
    for path in (TOKEN_FILE,) + tuple(TOKEN_FILES):
        if path not in paths:
            paths.append(path)
    return paths


def token_state():
    saved = db.get("github_token")
    db_tok = "" if saved is None else str(saved)
    if db_tok.strip():
        return updateguard.load_github_token(db_tok, _token_paths()[0])
    problem = ""
    for path in _token_paths():
        try:
            present = path.exists() or path.is_symlink()
        except OSError:
            present = False
        if not present:
            continue
        tok, problem = updateguard.load_github_token("", path)
        if tok or problem:
            return tok, problem
    return "", problem


def _repo():
    raw = os.environ.get("VIRANET_REPO") or os.environ.get("VIRA_REPO") or REPO_DEFAULT
    return updateguard.repo_name(raw)


def _asset_url(info, names):
    assets = info.get("assets") or {}
    for name in names:
        if assets.get(name):
            return name, assets[name]
    return names[0], ""


def _template_digest(text):
    last = None
    for name in TEMPLATE_ASSET_ALIASES:
        try:
            return updateguard.parse_sha256sums(text, name), name
        except ValueError as exc:
            last = exc
    raise RuntimeError(str(last) if last else "checksum قالب در SHA256SUMS نیست")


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
    headers = {"Accept": accept, "User-Agent": "viranet-updater", "X-GitHub-Api-Version": "2022-11-28"}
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
        if not isinstance(item, dict):
            continue
        name = item.get("name")
        if not isinstance(name, str) or (
                name not in _WANTED and not _APP_RE.match(name) and not _WIN_RE.match(name)):
            continue
        link = item.get("url")
        if not isinstance(link, str):
            continue
        try:
            assets[name] = updateguard.validate_asset_api(link, repo)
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


def _release_cached(stored_tag, latest_tag, stored_code, asset_code, file_ok):
    """True when this GitHub tag is already on disk at the same or a newer code.

    A matching tag with an older stored code must be fetched again. That is what left
    the apps on 1.0.3 after 1.0.5 was published.
    """
    if not file_ok or str(stored_tag or "") != str(latest_tag or ""):
        return False
    try:
        stored = int(stored_code or 0)
    except (TypeError, ValueError):
        stored = 0
    try:
        asset = int(asset_code or 0)
    except (TypeError, ValueError):
        asset = 0
    return asset <= 0 or stored >= asset


def ensure_app_release(dest):
    """Cache the latest full APK from GitHub (never the template) when a token is configured.

    Returns True when dest and the stored version fields now match that release.
    Returns False when there is no token, so the caller keeps the admin-uploaded file.
    """
    tok, problem = token_state()
    if problem or not tok:
        return False
    info = latest(True)
    if info.get("error") or not info.get("version"):
        raise RuntimeError(info.get("error") or "نسخه‌ای در گیت‌هاب پیدا نشد")
    assets = info.get("assets") or {}
    name = pick_app_asset(assets)
    if not name:
        raise RuntimeError("فایل کامل APK در ریلیز گیت‌هاب نیست")
    tag = str(info.get("tag") or info.get("version"))
    file_ok = dest.is_file() and not dest.is_symlink()
    try:
        stored_code = int(db.get("app_version_code") or 0)
    except (TypeError, ValueError):
        stored_code = 0
    named = re.fullmatch(r"viranet-(\d+\.\d+\.\d+)\.apk", name or "")
    asset_code = version_code_of(named.group(1) if named else str(info.get("version") or ""))
    if _release_cached(db.get("github_app_tag"), tag, stored_code, asset_code, file_ok):
        return False
    repo = info.get("repo") or _repo()
    url = updateguard.validate_asset_api(assets[name], repo)
    expected = ""
    sums_url = assets.get(SUMS_ASSET)
    if sums_url:
        blob = _get_bytes(updateguard.validate_asset_api(sums_url, repo), repo, tok,
                          "application/octet-stream", updateguard.MAX_SUMS_BYTES, 3)
        try:
            expected = updateguard.parse_sha256sums(blob.decode("utf-8"), name)
        except (UnicodeError, RuntimeError):
            expected = ""
    tmp, digest = _get_file(url, repo, tok, dest, updateguard.MAX_APK_BYTES)
    try:
        if expected and not updateguard.same_digest(digest, expected):
            raise RuntimeError("checksum فایل گیت‌هاب نمی‌خواند")
        from . import apkinfo
        meta = apkinfo.info(tmp.read_bytes())
        code = int(meta.get("version_code") or 0)
        if code <= 0:
            raise RuntimeError("versionCode فایل گیت‌هاب خوانده نشد")
        os.replace(tmp, dest)
    except Exception:
        if tmp.exists() and not tmp.is_symlink():
            tmp.unlink()
        raise
    db.put("github_app_tag", tag)
    db.put("app_version_code", str(code))
    shown = str(meta.get("version_name") or info.get("version") or "")[:64]
    db.put("app_version_name", shown)
    asset = android_asset_name(shown) or android_asset_name(info.get("version"))
    if asset:
        db.put("app_asset_name", asset)
    db.put("app_sha256", digest)
    # The GitHub release text is not shown in the app. A note appears only after it is saved in the panel.
    db.put("app_notes", "")
    return True


def _recent_windows_asset(repo, tok):
    """Newest Windows zip or exe on the last few releases, when the latest release has none."""
    url = "https://api.github.com/repos/%s/releases?per_page=8" % repo
    updateguard.validate_https_url(url, frozenset({updateguard.API_HOST}), allow_query=True)
    raw = _get_bytes(url, repo, tok, "application/vnd.github+json", updateguard.MAX_META_BYTES, 0)
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeError, ValueError, TypeError):
        return None
    if not isinstance(data, list):
        return None
    best = None
    for rel in data:
        if not isinstance(rel, dict):
            continue
        tag = str(rel.get("tag_name") or "")
        for item in rel.get("assets") or []:
            if not isinstance(item, dict):
                continue
            asset_name = item.get("name")
            if not isinstance(asset_name, str) or not _WIN_RE.match(asset_name):
                continue
            link = item.get("url")
            if not isinstance(link, str):
                continue
            try:
                link = updateguard.validate_asset_api(link, repo)
            except updateguard.UrlRejected:
                continue
            rank = (_ver(_WIN_RE.match(asset_name).group(1)), asset_name.endswith(".exe"))
            if best is None or rank > best[0]:
                best = (rank, {"name": asset_name, "url": link, "tag": tag})
    return best[1] if best else None


def ensure_windows_release(dest):
    """Cache the newest Windows asset (exe or zip) from GitHub. Never touches the Android APK.

    Returns False when there is no token or the release has no Windows asset, so an
    admin-uploaded file is left in place. Returns True when a new file was stored.
    """
    tok, problem = token_state()
    if problem or not tok:
        return False
    info = latest(True)
    if info.get("error") or not info.get("version"):
        raise RuntimeError(info.get("error") or "نسخه‌ای در گیت‌هاب پیدا نشد")
    assets = info.get("assets") or {}
    name = pick_windows_asset(list(assets))
    tag = str(info.get("tag") or info.get("version"))
    asset_url = assets.get(name) if name else ""
    if not name:
        older = _recent_windows_asset(info.get("repo") or _repo(), tok)
        if not older:
            return False
        name = older["name"]
        asset_url = older["url"]
        tag = older["tag"]
    matched = _WIN_RE.match(name)
    ver = matched.group(1) if matched else str(info.get("version") or "")
    code = version_code_of(ver)
    present = dest.is_file() and not dest.is_symlink()
    try:
        local_code = int(db.get("win_version_code") or 0)
    except (TypeError, ValueError):
        local_code = 0
    if _release_cached(db.get("github_win_tag"), tag, local_code, code, present):
        return False
    # An admin upload can be newer than the GitHub asset. Never replace it with an older file.
    if not windows_should_replace(local_code, code, present):
        return False
    repo = info.get("repo") or _repo()
    url = updateguard.validate_asset_api(asset_url, repo)
    expected = ""
    sums_url = assets.get(SUMS_ASSET) if name in assets else ""
    if sums_url:
        blob = _get_bytes(updateguard.validate_asset_api(sums_url, repo), repo, tok,
                          "application/octet-stream", updateguard.MAX_SUMS_BYTES, 3)
        try:
            expected = updateguard.parse_sha256sums(blob.decode("utf-8"), name)
        except (UnicodeError, ValueError, RuntimeError):
            expected = ""
    tmp, digest = _get_file(url, repo, tok, dest, updateguard.MAX_WIN_BYTES)
    try:
        if expected and not updateguard.same_digest(digest, expected):
            raise RuntimeError("checksum فایل ویندوز گیت‌هاب نمی‌خواند")
        if code <= 0:
            raise RuntimeError("نسخهٔ فایل ویندوز خوانده نشد")
        os.replace(tmp, dest)
    except Exception:
        if tmp.exists() and not tmp.is_symlink():
            tmp.unlink()
        raise
    db.put("github_win_tag", tag)
    db.put("win_version_code", str(code))
    db.put("win_version_name", ver[:64])
    db.put("win_sha256", digest)
    db.put("win_asset_name", name)
    return True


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
    prog = progress()
    return {"current": cur, "latest": version,
            "available": bool(version) and newer(version, cur),
            "notes": info.get("notes") or "", "url": info.get("url") or "",
            "error": info.get("error") or "", "checked": info.get("at"), "running": running(),
            "pct": prog["pct"], "step": prog["step"], "line": prog["line"]}


def _plain(text):
    import re
    return re.sub(r"\x1b\[[0-9;]*m", "", text or "")


_DONE_MARKS = ("به‌روزرسانی انجام شد", "سرور به‌روز است", "آخرین نسخه است", "update done")


def _log_text():
    try:
        text = LOG.read_text(encoding="utf-8", errors="replace")[-4000:]
    except OSError:
        text = ""
    return _plain(updateguard.redact(text))


def _finished(text=None):
    return any(mark in (text if text is not None else _log_text()) for mark in _DONE_MARKS)


def progress():
    """Coarse stages. A finished line stays finished even if the log continues."""
    text = _log_text()
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    last = lines[-1][:180] if lines else ""
    if _finished(text):
        return {"pct": 100, "step": "به‌روزرسانی انجام شد", "line": last}
    if not _running_raw():
        return {"pct": 0, "step": "", "line": last}
    pct, step = 12, "به‌روزرسانی شروع شد"
    for ln in lines:
        if "وابستگی‌ها نصب شد" in ln or ("پکیج" in ln and "نصب" in ln):
            pct, step = 78, "وابستگی‌ها نصب شد"
        elif "در حال نصب وابستگی" in ln:
            pct, step = 64, "در حال نصب وابستگی‌ها"
        elif "سورس دریافت شد" in ln or "سورس محلی" in ln:
            pct, step = 52, "سورس دریافت شد؛ در حال نصب وابستگی‌ها"
        elif "درخواست به‌روزرسانی ثبت شد" not in ln and pct < 30:
            pct, step = 30, "در حال دریافت نسخه از گیت‌هاب"
    return {"pct": pct, "step": step, "line": last}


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
            digest, asset_name = _template_digest(text)
        except RuntimeError:
            raise
        if _local_matches(digest):
            db.put("template_sha256", digest)
            db.put("template_version", info["version"])
            return info["version"]
        _, apk_url = _asset_url(info, (asset_name,) + TEMPLATE_ASSET_ALIASES)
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


def _running_raw():
    request = db.DATA_DIR / "update-request"
    try:
        if request.is_file() and time.time() - request.stat().st_mtime < 180:
            return True
    except OSError:
        pass
    if not shutil.which("systemctl"):
        return False
    try:
        for unit in ("viranet-update", "viravpn-update"):
            if subprocess.run(
                    ["systemctl", "is-active", "--quiet", unit],
                    capture_output=True, timeout=5).returncode == 0:
                return True
        return False
    except (OSError, subprocess.TimeoutExpired):
        return False


def running():
    # A finished log must leave the waiting screen, even while the request file is still young.
    if _finished():
        return False
    return _running_raw()


def update_shell(cli, log_path):
    import shlex
    return "%s update > %s 2>&1" % (shlex.quote(cli), shlex.quote(str(log_path)))


def _cli():
    for name in ("viranet", "viravpn"):
        found = shutil.which(name)
        if found:
            return found
    for path in ("/usr/local/bin/viranet", "/usr/local/bin/viravpn"):
        if os.path.isfile(path):
            return path
    return ""


def run_update():
    """Ask the root path-unit to run ``viranet update``.

    The panel service sets NoNewPrivileges, so sudo and setuid cannot raise
    privileges. systemd-run is also denied: this systemd build does not pass
    the unit name to polkit, and a blanket allow would let the panel start
    every system unit. A root path unit watches a file the panel is already
    allowed to write.
    """
    cli = _cli()
    if not cli:
        raise RuntimeError("دستور viranet پیدا نشد (با install.sh نصب کنید)")
    if running():
        return "به‌روزرسانی در حال اجراست"
    request = db.DATA_DIR / "update-request"
    unit_path = "/etc/systemd/system/viranet-update.path"
    if not os.path.isfile(unit_path):
        raise RuntimeError("دکمهٔ سایت به سرویس ریشه وصل نیست. یک بار روی سرور، با کاربر root، دستور viranet update را بزنید.")
    try:
        enabled = subprocess.run(
            ["systemctl", "is-enabled", "viranet-update.path"],
            capture_output=True, text=True, timeout=5)
        if enabled.returncode != 0:
            raise RuntimeError("سرویس به‌روزرسانی خاموش است. روی سرور یک بار viranet update را بزنید.")
    except RuntimeError:
        raise
    except (OSError, subprocess.TimeoutExpired):
        pass
    try:
        if request.exists():
            request.unlink()
        request.write_text(str(time.time()), encoding="ascii")
        LOG.write_text("درخواست به‌روزرسانی ثبت شد\n", encoding="utf-8")
    except OSError as e:
        raise RuntimeError("شروع به‌روزرسانی ناموفق بود") from e
    return "به‌روزرسانی شروع شد؛ چند ثانیه دیگر صفحه را تازه کنید"


def log():
    try:
        text = LOG.read_text(encoding="utf-8", errors="replace")[-4000:]
    except OSError:
        return ""
    return _plain(updateguard.redact(text))
