"""Bounded guards for the update and APK download path.

Public clients stay anonymous: a static key baked into the APK is not
authentication. These checks limit abuse, keep the GitHub token on the
server, and reject update URLs that could leak it or reach other hosts.
"""
import hashlib, hmac, ipaddress, os, re, socket, stat, threading, time, urllib.parse
from pathlib import Path

MAX_APK_BYTES = 100 * 1024 * 1024
MAX_UPLOAD_BODY = MAX_APK_BYTES + 1024 * 1024
MAX_RELEASE_BYTES = MAX_APK_BYTES
# A self-contained Windows build is larger than an APK. The Android cap stays 100 MiB.
MAX_WIN_BYTES = 250 * 1024 * 1024
MAX_WIN_UPLOAD_BODY = MAX_WIN_BYTES + 1024 * 1024
MAX_SUMS_BYTES = 256 * 1024
MAX_META_BYTES = 1024 * 1024

# Rightmost-untrusted forwarding only. "*" would trust the client-supplied
# leftmost address; the installer pins the peer to loopback instead.
TRUSTED_PROXIES = frozenset({"127.0.0.1", "::1"})
API_HOST = "api.github.com"
REDIRECT_HOSTS = frozenset({
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
    "github-releases.githubusercontent.com",
    "codeload.github.com",
})
_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$")
_TOKEN_RE = re.compile(r"^[A-Za-z0-9_]{10,300}$")
_SHA_RE = re.compile(r"^[0-9a-f]{64}$")
_SECRET_RE = re.compile(
    r"(github_pat_[A-Za-z0-9_]+|ghp_[A-Za-z0-9_]+|gho_[A-Za-z0-9_]+|"
    r"ghu_[A-Za-z0-9_]+|ghs_[A-Za-z0-9_]+|ghr_[A-Za-z0-9_]+|"
    r"x-access-token:[^\s@]+|Bearer\s+[A-Za-z0-9_\-]+|(?i:token=)[A-Za-z0-9_\-]{8,})"
)
_BLOCKED = tuple(ipaddress.ip_network(n) for n in (
    "0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8", "169.254.0.0/16",
    "172.16.0.0/12", "192.0.2.0/24", "192.168.0.0/16", "198.18.0.0/15",
    "198.51.100.0/24", "203.0.113.0/24", "224.0.0.0/4", "240.0.0.0/4",
    "::/128", "::1/128", "fc00::/7", "fe80::/10", "2001:db8::/32",
))


class UrlRejected(ValueError):
    pass


def repo_name(value):
    if not _REPO_RE.fullmatch(value or ""):
        raise UrlRejected("نام ریپو نامعتبر است")
    owner, name = value.split("/", 1)
    if owner in (".", "..") or name in (".", "..") or ".." in owner or ".." in name:
        raise UrlRejected("نام ریپو نامعتبر است")
    return value


def token_shape_ok(value):
    return bool(_TOKEN_RE.fullmatch(value or ""))


def _parse_ip(raw):
    if raw is None:
        return None
    host = str(raw).strip().strip('"').strip("'")
    if not host:
        return None
    if host.startswith("["):
        end = host.find("]")
        if end <= 1:
            return None
        host = host[1:end]
    elif host.count(":") == 1:
        left, right = host.rsplit(":", 1)
        if right.isdigit():
            host = left
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return None
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip


def _trusted(ip):
    return ip.is_loopback or str(ip) in TRUSTED_PROXIES


def client_ip_from(peer, forwarded_for):
    """Client address for rate limits.

    When the immediate peer is a trusted loopback proxy (the process is bound
    to 127.0.0.1 and the proxy appends ``$remote_addr``), only the rightmost
    untrusted hop is the client. A public peer is used as-is: Uvicorn >= 0.29
    has already applied that same rule, and a direct client must not be able
    to pick another key through ``X-Forwarded-For``. A malformed rightmost hop
    stops the walk so earlier, client-supplied values are not trusted.
    """
    peer_ip = _parse_ip(peer or "")
    if peer_ip is None or not _trusted(peer_ip):
        if peer_ip is not None:
            return str(peer_ip)
        token = (peer or "unknown").strip()
        if not re.fullmatch(r"[A-Za-z0-9._:-]{1,64}", token or ""):
            return "unknown"
        return token
    parts = [p.strip() for p in (forwarded_for or "").split(",") if p.strip()]
    for raw in reversed(parts):
        ip = _parse_ip(raw)
        if ip is None:
            return str(peer_ip)
        if not _trusted(ip):
            return str(ip)
    return str(peer_ip)


def client_ip(request):
    peer = request.client.host if request.client else None
    return client_ip_from(peer, request.headers.get("x-forwarded-for"))


class RateLimiter:
    """Fixed window counter with a hard cap on tracked keys."""

    def __init__(self, max_keys=4096, window_sec=60, max_hits=60, clock=None):
        self.max_keys = int(max_keys)
        self.window_sec = float(window_sec)
        self.max_hits = int(max_hits)
        self.clock = clock or time.monotonic
        self._lock = threading.Lock()
        self._buckets = {}

    def size(self):
        with self._lock:
            return len(self._buckets)

    def reset(self):
        with self._lock:
            self._buckets.clear()

    def _evict_one(self):
        oldest = min(self._buckets, key=lambda k: self._buckets[k][0])
        del self._buckets[oldest]

    def allow(self, key):
        key = ((key or "unknown").strip() or "unknown")[:64]
        now = self.clock()
        with self._lock:
            expired = [k for k, (start, _) in self._buckets.items() if now - start >= self.window_sec]
            for k in expired:
                del self._buckets[k]
            rec = self._buckets.get(key)
            if rec is None:
                while len(self._buckets) >= self.max_keys:
                    self._evict_one()
                self._buckets[key] = [now, 1]
                return True
            if rec[1] >= self.max_hits:
                return False
            rec[1] += 1
            return True


class Inflight:
    def __init__(self, max_n=8):
        self.max_n = int(max_n)
        self._n = 0
        self._lock = threading.Lock()

    def try_enter(self):
        with self._lock:
            if self._n >= self.max_n:
                return False
            self._n += 1
            return True

    def leave(self):
        with self._lock:
            if self._n:
                self._n -= 1

    def reset(self):
        with self._lock:
            self._n = 0

    @property
    def count(self):
        with self._lock:
            return self._n


def _host_of(url):
    return (urllib.parse.urlsplit(url).hostname or "").lower().rstrip(".")


def _host_is_ip(host):
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False


def validate_https_url(url, hosts, allow_query):
    raw = (url or "").strip()
    parts = urllib.parse.urlsplit(raw)
    host = (parts.hostname or "").lower().rstrip(".")
    if parts.scheme != "https" or not host or _host_is_ip(host) or host not in hosts:
        raise UrlRejected("آدرس دانلود نامعتبر است")
    if parts.username or parts.password or parts.port not in (None, 443):
        raise UrlRejected("آدرس دانلود نامعتبر است")
    if "\\" in parts.path or ".." in urllib.parse.unquote(parts.path):
        raise UrlRejected("آدرس دانلود نامعتبر است")
    if not allow_query and (parts.query or parts.fragment):
        raise UrlRejected("آدرس دانلود نامعتبر است")
    return urllib.parse.urlunsplit(("https", host, parts.path, parts.query if allow_query else "", ""))


def validate_asset_api(url, repo):
    clean = validate_https_url(url, frozenset({API_HOST}), allow_query=False)
    path = urllib.parse.urlsplit(clean).path
    if not re.fullmatch(r"/repos/" + re.escape(repo) + r"/releases/assets/[0-9]+", path):
        raise UrlRejected("آدرس دانلود نامعتبر است")
    return clean


def safe_https_link(url, fallback):
    """https link with no userinfo and no IP literal. Used for admin-facing release pages."""
    raw = (url or "").strip()
    parts = urllib.parse.urlsplit(raw)
    host = (parts.hostname or "").lower().rstrip(".")
    if (parts.scheme != "https" or not host or _host_is_ip(host)
            or parts.username or parts.password or parts.port not in (None, 443)):
        return fallback
    if "\\" in parts.path or ".." in urllib.parse.unquote(parts.path):
        return fallback
    return raw


def validate_release_page(url, repo):
    clean = validate_https_url(url, frozenset({"github.com"}), allow_query=False)
    path = urllib.parse.urlsplit(clean).path.rstrip("/") or "/"
    prefix = "/" + repo + "/releases"
    if path != prefix and not path.startswith(prefix + "/"):
        raise UrlRejected("آدرس دانلود نامعتبر است")
    return clean


def validate_redirect(base, location, repo):
    nxt = urllib.parse.urljoin(base, (location or "").strip())
    host = _host_of(nxt)
    if host == API_HOST:
        return validate_asset_api(nxt, repo)
    if host not in REDIRECT_HOSTS:
        raise UrlRejected("آدرس دانلود نامعتبر است")
    return validate_https_url(nxt, REDIRECT_HOSTS, allow_query=True)


def ip_is_blocked(ip):
    if (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast
            or ip.is_reserved or ip.is_unspecified):
        return True
    return any(ip in net for net in _BLOCKED)


def assert_public_host(host, resolver=None):
    """Reject DNS answers that point at loopback, link-local, or private nets.

    The hostname itself must already be allowlisted. This does not close a
    rebinding window between the lookup and the later connect.
    """
    resolver = resolver or socket.getaddrinfo
    old = socket.getdefaulttimeout()
    socket.setdefaulttimeout(5)
    try:
        try:
            infos = resolver(host, 443, type=socket.SOCK_STREAM)
        except socket.gaierror:
            raise UrlRejected("نام میزبان دانلود حل نشد") from None
    finally:
        socket.setdefaulttimeout(old)
    if not infos:
        raise UrlRejected("نام میزبان دانلود حل نشد")
    for item in infos:
        ip = ipaddress.ip_address(item[4][0])
        if ip_is_blocked(ip):
            raise UrlRejected("آدرس دانلود نامعتبر است")


def sha256_file(path, max_bytes):
    h = hashlib.sha256()
    total = 0
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            total += len(chunk)
            if total > max_bytes:
                raise ValueError("حجم فایل بیش از حد مجاز است")
            h.update(chunk)
    return h.hexdigest()


def sha256_ok(digest):
    return bool(_SHA_RE.fullmatch(digest or ""))


def same_digest(a, b):
    if not (sha256_ok(a) and sha256_ok(b)):
        return False
    return hmac.compare_digest(a, b)


def parse_sha256sums(text, filename):
    if not isinstance(text, str) or len(text) > MAX_SUMS_BYTES or "\x00" in text:
        raise ValueError("SHA256SUMS نامعتبر است")
    found = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        m = re.fullmatch(r"([0-9a-fA-F]{64})\s+\*?(\S+)", line)
        if not m:
            continue
        name = os.path.basename(m.group(2).replace("\\", "/"))
        if name != filename:
            continue
        digest = m.group(1).lower()
        if found and found != digest:
            raise ValueError("checksum تکراری و ناسازگار است")
        found = digest
    if not found:
        raise ValueError("checksum برای %s در SHA256SUMS نیست" % filename)
    return found


def load_github_token(db_token, path: Path):
    """Return ``(token, problem)``. An unsafe token file is never read."""
    saved = (db_token or "").strip()
    if saved:
        if not token_shape_ok(saved):
            return "", "قالب توکن GitHub نامعتبر است"
        return saved, ""
    try:
        exists = path.exists()
    except OSError:
        return "", "خواندن فایل توکن ممکن نشد"
    if not exists and not path.is_symlink():
        return "", ""
    try:
        st = path.lstat()
    except OSError:
        return "", "خواندن فایل توکن ممکن نشد"
    if stat.S_ISLNK(st.st_mode):
        return "", "فایل توکن نباید لینک نمادین باشد"
    if not stat.S_ISREG(st.st_mode):
        return "", "فایل توکن باید یک فایل معمولی باشد"
    if st.st_mode & 0o077:
        return "", "دسترسی فایل توکن باید فقط برای مالک باشد (chmod 600)"
    try:
        raw = path.read_text(encoding="utf-8").strip()
    except OSError:
        return "", "خواندن فایل توکن ممکن نشد"
    if not raw:
        return "", ""
    if not token_shape_ok(raw):
        return "", "قالب توکن GitHub نامعتبر است"
    return raw, ""


def redact(text):
    out = "" if text is None else str(text)
    out = _SECRET_RE.sub("[redacted]", out)
    try:
        from . import db
        for key in ("github_token", "gateway_token", "gateway_orders_token"):
            sec = db.get(key)
            if isinstance(sec, str) and len(sec) >= 8 and sec in out:
                out = out.replace(sec, "[redacted]")
    except Exception:
        pass
    return out
