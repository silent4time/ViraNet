"""App login: verify username + password against NV Panel through the gateway, server-side only.

The gateway (nvpanel-gateway v1.3.5) has no /login. We use the read-only lookup
GET /user/{username}?with_password=1 (never /create or /renew). The gateway scrapes the live panel
(list search + service page, ~4-5 s, up to ~55 s when the panel is slow), so:
- a verified login is remembered in memory (username -> keyed hash of the password + public info) for
  VERIFIED_TTL; the same username+password is answered instantly and refreshed in the background when
  older than REFRESH_AFTER (a changed password or a removed service invalidates it);
- concurrent lookups for one username share a single gateway call.
Input is normalised before comparing: Persian/Arabic-Indic digits -> ASCII, NFKC, surrounding whitespace
and invisible marks removed (phones often type ۱۲۳ or add a trailing space). The panel username match is
case-sensitive, so a 404 for a username with capitals is retried once in lower case.
The panel password and the gateway token never leave this process and are never logged.
"""
import hashlib, hmac, logging, secrets, threading, time, unicodedata

from . import gateway

log = logging.getLogger("uvicorn.error")

USER_RE = r"[A-Za-z0-9_.\-]{2,64}"
FAIL_WINDOW = 600      # seconds
FAIL_MAX = 5           # failures per window, per IP and per username
VERIFIED_TTL = 6 * 3600   # a verified username+password is accepted from memory this long
REFRESH_AFTER = 120       # ... and re-checked with the panel in the background after this age
MAX_INFLIGHT = 6       # concurrent panel lookups (1 CPU server, slow panel)
MR_PRODUCT = "19"

MSG_BAD = "نام کاربری یا رمز عبور اشتباه است"
MSG_LIMIT = "تلاش‌های ناموفق زیاد بود. چند دقیقه بعد دوباره امتحان کنید."
MSG_UPSTREAM = "ارتباط با سرور مدیریت برقرار نشد، کمی بعد تلاش کنید"
MSG_BUSY = "سرور مدیریت مشغول است، کمی بعد تلاش کنید"
MSG_AMBIGUOUS = "این نام کاربری در پنل بیش از یک سرویس دارد. با پشتیبانی تماس بگیرید."

_INVISIBLE = "\u200b\u200c\u200d\u200e\u200f\u2066\u2067\u2068\u2069\u202a\u202b\u202c\u202d\u202e\ufeff\u00ad"


def norm(s):
    """Same text a person means: NFKC, any Unicode decimal digit -> ASCII, no invisible marks, trimmed."""
    s = unicodedata.normalize("NFKC", str(s or ""))
    out = []
    for ch in s:
        if ch in _INVISIBLE:
            continue
        if not ch.isascii() and unicodedata.category(ch) == "Nd":
            out.append(str(unicodedata.decimal(ch)))
        else:
            out.append(ch)
    return "".join(out).strip()


class LoginError(Exception):
    def __init__(self, status, msg, retry=None):
        super().__init__(msg)
        self.status, self.msg, self.retry = status, msg, retry


class FailureLimiter:
    """Counts failures only. Bounded memory; blocked() does not record a hit."""

    def __init__(self, window=FAIL_WINDOW, max_fail=FAIL_MAX, max_keys=8192, clock=None):
        self.window, self.max_fail, self.max_keys = float(window), int(max_fail), int(max_keys)
        self.clock = clock or time.monotonic
        self._lock = threading.Lock()
        self._b = {}

    def _prune(self, now):
        for k in [k for k, v in self._b.items() if now - v[0] >= self.window]:
            del self._b[k]

    def blocked(self, key):
        now = self.clock()
        with self._lock:
            self._prune(now)
            v = self._b.get(key)
            if v and v[1] >= self.max_fail:
                return max(1, int(self.window - (now - v[0])))
            return 0

    def fail(self, key):
        now = self.clock()
        with self._lock:
            self._prune(now)
            v = self._b.get(key)
            if v is None:
                while len(self._b) >= self.max_keys:
                    del self._b[min(self._b, key=lambda k: self._b[k][0])]
                self._b[key] = [now, 1]
            else:
                v[1] += 1

    def clear(self, key):
        with self._lock:
            self._b.pop(key, None)

    def reset(self):
        with self._lock:
            self._b.clear()


limiter = FailureLimiter()
_KEY = secrets.token_bytes(32)          # per process: the memo never holds a reusable password hash
_memo = {}                              # username -> {"h", "info", "at", "refreshing"}
_memo_lock = threading.Lock()
_user_locks = {}
_inflight = [0]
_inflight_lock = threading.Lock()
MAX_MEMO = 20000


def reset():
    limiter.reset()
    with _memo_lock:
        _memo.clear()
        _user_locks.clear()


def _h(password):
    return hmac.new(_KEY, password.encode(), hashlib.sha256).digest()


# NV Panel products (nvpanel, 2026-11-14). Category 4 OpenVPN/L2TP/PPTP: 19 = mr, 11 = s1..s7 (non-static IP).
# Category 5 WireGuard is not OpenVPN and cannot use viranet. Legacy OpenVPN products still on some accounts use
# s1..s7 like every non-19 OpenVPN product.
WIREGUARD_PRODUCTS = {"59", "61", "66", "67", "68", "69", "73"}
KNOWN_OPENVPN_PRODUCTS = {"11", "19"}
LEGACY_OPENVPN_PRODUCTS = {"12", "14", "23", "32", "50"}
GROUP_WIREGUARD = "wireguard"


def _product_ids(product_id):
    vals = product_id if isinstance(product_id, (list, tuple)) else [product_id]
    return [str(v).strip() for v in vals if v is not None and str(v).strip()]


def resolve_product(product_id):
    """(product_id, group) for the app. product_id from the gateway is a string, a list (renew form with several
    options) or null (not renewable / layout change). 19 alone = mr; a list uses 19 only when it is the only
    product, else the first OpenVPN product; any other OpenVPN product = s1s7; only WireGuard products =
    "wireguard"; nothing usable = ("", "")."""
    ids = _product_ids(product_id)
    if not ids:
        return "", ""
    ovpn = [i for i in ids if i not in WIREGUARD_PRODUCTS]
    if not ovpn:
        return ids[0], GROUP_WIREGUARD
    chosen = MR_PRODUCT if set(ids) == {MR_PRODUCT} else ovpn[0]
    if chosen not in KNOWN_OPENVPN_PRODUCTS:
        log.info("viranet login: %s OpenVPN product %s mapped to s1s7",
                 "legacy" if chosen in LEGACY_OPENVPN_PRODUCTS else "unlisted", chosen)
    return chosen, ("mr" if chosen == MR_PRODUCT else "s1s7")


def group_of(product_id):
    """Group is decided by product_id only (see resolve_product); "" when no product is known."""
    return resolve_product(product_id)[1]


def _last_key(username):
    return "last_group:" + hashlib.sha256(("viranet-lg\n" + username.lower()).encode()).hexdigest()[:32]


def _last_known(username):
    """Last (product_id, group) seen for this user, stored under a hash of the username (no usernames in the db)."""
    try:
        from . import db
        v = db.get(_last_key(username)) or ""
        pid, _, grp = str(v).partition(":")
        return (pid, grp) if pid and grp in ("mr", "s1s7", GROUP_WIREGUARD) else ("", "")
    except Exception:
        return "", ""


def _store_last(username, pid, grp):
    try:
        from . import db
        if _last_known(username) != (pid, grp):
            db.put(_last_key(username), pid + ":" + grp)
    except Exception:
        pass


def _user_lock(username):
    with _memo_lock:
        lk = _user_locks.get(username)
        if lk is None:
            if len(_user_locks) > MAX_MEMO:
                _user_locks.clear()
            lk = _user_locks[username] = threading.Lock()
        return lk


def _gateway_user(username):
    with _inflight_lock:
        if _inflight[0] >= MAX_INFLIGHT:
            raise LoginError(503, MSG_BUSY, retry=10)
        _inflight[0] += 1
    t0 = time.monotonic()
    try:
        r = gateway.user(username, True)
    except Exception as e:
        log.warning("viranet login: gateway error %s after %.1fs", type(e).__name__, time.monotonic() - t0)
        raise LoginError(503, MSG_UPSTREAM)
    finally:
        with _inflight_lock:
            _inflight[0] -= 1
    code = r.get("_http")
    log.info("viranet login: gateway /user -> %s in %.1fs", code, time.monotonic() - t0)
    if code == 404 or r.get("code") == "not_found":
        return None
    if code == 409:
        raise LoginError(409, MSG_AMBIGUOUS)
    if code != 200 or not r.get("ok"):
        # 401 (our token), 502 lookup_failed, 504 timeout, anything else: not the user's fault.
        raise LoginError(503, MSG_UPSTREAM)
    return r


def _lookup(username):
    """Panel record for username, or None. Panel match is case-sensitive: retry lower case once."""
    rec = _gateway_user(username)
    if rec is None and username != username.lower():
        rec = _gateway_user(username.lower())
        if rec is not None:
            username = username.lower()
    if rec is None:
        return None, username
    got = rec.get("username")
    if got is not None and norm(got) != username:
        return None, username
    return rec, username


def _shape(s):
    """Non-secret description of a typed value for the log (never the value itself)."""
    return "len=%d nonascii=%s space=%s" % (len(s), any(not c.isascii() for c in s), any(c.isspace() for c in s))


def drop(username):
    """Forget a remembered login so the next check reads the panel again.

    A renewal keeps the same password, so the six-hour memory would keep showing the old
    expiry and remaining days until it aged out. The stored key may differ in case from
    the name on the invoice, so every matching entry is removed.
    """
    username = norm(username or "")
    if not username:
        return
    low = username.lower()
    with _memo_lock:
        for key in list(_memo):
            if key == username or str(key).lower() == low:
                _memo.pop(key, None)


def _remember(username, password, rec):
    info = public(username, rec)
    with _memo_lock:
        if len(_memo) >= MAX_MEMO:
            _memo.pop(min(_memo, key=lambda k: _memo[k]["at"]))
        _memo[username] = {"h": _h(password), "info": info, "at": time.monotonic(), "refreshing": False}
    return info


def _refresh(username):
    """Background re-check of a remembered login: keeps status/expiry fresh, drops it if the
    password changed or the service is gone. Upstream errors keep the old entry."""
    try:
        rec, _ = _lookup(username)
        with _memo_lock:
            m = _memo.get(username)
            if not m:
                return
            pw = norm((rec or {}).get("password") or "")
            if not rec or not pw or not hmac.compare_digest(_h(pw), m["h"]):
                _memo.pop(username, None)
                return
            m["info"] = public(username, rec)
            m["at"] = time.monotonic()
    except Exception:
        pass
    finally:
        with _memo_lock:
            m = _memo.get(username)
            if m:
                m["refreshing"] = False


def _from_memo(username, password):
    with _memo_lock:
        m = _memo.get(username)
        if not m:
            return None
        age = time.monotonic() - m["at"]
        if age > VERIFIED_TTL or not hmac.compare_digest(_h(password), m["h"]):
            return None
        info = dict(m["info"])
        if age > REFRESH_AFTER and not m["refreshing"]:
            m["refreshing"] = True
            threading.Thread(target=_refresh, args=(username,), daemon=True).start()
        return info


def verify(username, password, ip):
    """Return public account info, or raise LoginError. Never returns the panel password."""
    raw_pw = password or ""
    username = norm(username)
    password = norm(raw_pw)
    ukey, ikey = "u:" + username.lower(), "ip:" + (ip or "unknown")
    wait = max(limiter.blocked(ukey), limiter.blocked(ikey))
    if wait:
        raise LoginError(429, MSG_LIMIT, retry=wait)

    info = _from_memo(username, password) or _from_memo(username.lower(), password)
    if info:
        limiter.clear(ukey)
        return info
    with _user_lock(username):
        # Someone else may have just verified the same login while we waited.
        info = _from_memo(username, password) or _from_memo(username.lower(), password)
        if info:
            return info
        rec, found_as = _lookup(username)
        panel_pw = norm((rec or {}).get("password") or "")
        if not rec or not panel_pw or not hmac.compare_digest(panel_pw.encode(), password.encode()):
            limiter.fail(ukey)
            limiter.fail(ikey)
            if not rec:
                log.info("viranet login rejected: not_found (user len=%d)", len(username))
            else:
                log.info("viranet login rejected: password_mismatch sent[%s] raw_sent[%s] same_len=%s",
                         _shape(password), _shape(raw_pw), len(password) == len(panel_pw))
            raise LoginError(401, MSG_BAD)
        limiter.clear(ukey)
        return _remember(found_as, password, rec)


def _legacy_group(product_id):
    """Pre-0.5.0 rule, kept byte-for-byte for installed 0.4.x apps: 19 = mr, everything else = s1s7."""
    return "mr" if str(product_id or "").strip() == MR_PRODUCT else "s1s7"


def public(username, rec):
    raw = rec.get("product_id")
    legacy = raw[0] if isinstance(raw, list) and len(raw) == 1 else (None if isinstance(raw, list) else raw)
    pid, grp = resolve_product(raw)
    cached = False
    if grp:
        _store_last(username, pid, grp)
    else:
        # null product_id (suspended/deleted service or changed page): keep the last known group of this user.
        pid, grp = _last_known(username)
        cached = bool(grp)
    out = {
        "ok": True,
        "username": username,
        # Unchanged for 0.4.x apps (pinned builds compare "group" with their baked pack).
        "product_id": str(legacy) if legacy is not None else "",
        "group": _legacy_group(legacy),
        # 0.5.0 unified app: server-authoritative group ("mr" | "s1s7" | "wireguard" | "" = unknown).
        "account_group": grp,
        "account_product_id": pid,
        "product": rec.get("product"),
        "group_cached": True if cached else None,
        "status": rec.get("status"),
        "status_badges": rec.get("status_badges"),
        "expired": rec.get("expired"),
        "expire_at": rec.get("expire_at"),
        "expire_at_jalali": rec.get("expire_at_jalali"),
        "remaining_days": rec.get("remaining_days"),
    }
    return {k: v for k, v in out.items() if v is not None}
