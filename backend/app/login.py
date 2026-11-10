"""App login: verify username + password against NV Panel through the gateway, server-side only.

The gateway (nvpanel-gateway v1.3.5) has no /login. We use the read-only lookup
GET /user/{username}?with_password=1 (never /create or /renew) and compare the panel password
with hmac.compare_digest. The panel password and the gateway token never leave this process.
Failures are rate limited per client IP and per username; successful lookups are cached briefly
so the panel (slow, up to ~55 s per lookup) is not hit on every app refresh.
"""
import hmac, threading, time

from . import gateway

USER_RE = r"[A-Za-z0-9_.\-]{2,64}"
FAIL_WINDOW = 600      # seconds
FAIL_MAX = 5           # failures per window, per IP and per username
CACHE_TTL = 60         # seconds a successful panel lookup is reused
MAX_INFLIGHT = 6       # concurrent panel lookups (1 CPU server, slow panel)
MR_PRODUCT = "19"

MSG_BAD = "نام کاربری یا رمز عبور اشتباه است"
MSG_LIMIT = "تلاش‌های ناموفق زیاد بود. چند دقیقه بعد دوباره امتحان کنید."
MSG_UPSTREAM = "ارتباط با سرور مدیریت برقرار نشد، کمی بعد تلاش کنید"
MSG_BUSY = "سرور مدیریت مشغول است، کمی بعد تلاش کنید"
MSG_AMBIGUOUS = "این نام کاربری در پنل بیش از یک سرویس دارد. با پشتیبانی تماس بگیرید."


class LoginError(Exception):
    def __init__(self, status, msg, retry=None):
        super().__init__(msg)
        self.status, self.msg, self.retry = status, msg, retry


class FailureLimiter:
    """Counts failures only. Bounded memory; check() does not record a hit."""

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
_cache = {}            # username -> (expires, record)
_cache_lock = threading.Lock()
_inflight = [0]
_inflight_lock = threading.Lock()


def reset():
    limiter.reset()
    with _cache_lock:
        _cache.clear()


def group_of(product_id):
    """Group is decided by product_id only: 19 = mr, everything else (incl. 11) = s1s7."""
    return "mr" if str(product_id or "").strip() == MR_PRODUCT else "s1s7"


def _cached(username, clock):
    with _cache_lock:
        v = _cache.get(username)
        if v and v[0] > clock():
            return v[1]
        _cache.pop(username, None)
        return None


def _lookup(username):
    with _inflight_lock:
        if _inflight[0] >= MAX_INFLIGHT:
            raise LoginError(503, MSG_BUSY, retry=10)
        _inflight[0] += 1
    try:
        r = gateway.user(username, True)
    except Exception:
        raise LoginError(503, MSG_UPSTREAM)
    finally:
        with _inflight_lock:
            _inflight[0] -= 1
    code = r.get("_http")
    if code == 404 or r.get("code") == "not_found":
        return None
    if code == 409:
        raise LoginError(409, MSG_AMBIGUOUS)
    if code != 200 or not r.get("ok"):
        # 401 (our token), 502 lookup_failed, 504 timeout, anything else: not the user's fault.
        raise LoginError(503, MSG_UPSTREAM)
    got = r.get("username")
    if got is not None and str(got) != username:
        return None
    return r


def verify(username, password, ip, clock=time.monotonic):
    """Return public account info, or raise LoginError. Never returns the panel password."""
    username = (username or "").strip()
    password = password or ""
    ukey, ikey = "u:" + username.lower(), "ip:" + (ip or "unknown")
    wait = max(limiter.blocked(ukey), limiter.blocked(ikey))
    if wait:
        raise LoginError(429, MSG_LIMIT, retry=wait)

    rec = _cached(username, clock)
    if rec is not None and not hmac.compare_digest(str(rec.get("password") or "").encode(), password.encode()):
        rec = None   # password may have changed in the panel: look it up again (failures are rate limited)
    if rec is None:
        rec = _lookup(username)
    panel_pw = str((rec or {}).get("password") or "")
    if not rec or not panel_pw or not hmac.compare_digest(panel_pw.encode(), password.encode()):
        limiter.fail(ukey)
        limiter.fail(ikey)
        raise LoginError(401, MSG_BAD)
    with _cache_lock:
        _cache[username] = (clock() + CACHE_TTL, rec)
    limiter.clear(ukey)
    return public(username, rec)


def public(username, rec):
    pid = rec.get("product_id")
    out = {
        "ok": True,
        "username": username,
        "product_id": str(pid) if pid is not None else "",
        "product": rec.get("product"),
        "group": group_of(pid),
        "status": rec.get("status"),
        "expired": rec.get("expired"),
        "expire_at": rec.get("expire_at"),
        "expire_at_jalali": rec.get("expire_at_jalali"),
        "remaining_days": rec.get("remaining_days"),
    }
    return {k: v for k, v in out.items() if v is not None}
