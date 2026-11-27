"""Tokenized official-client OpenVPN profiles, served only on the shop host.

Generated decrypted copies live in a directory outside the web root
(VIRANET_CLIENT_PROFILES_DIR). The Android app still uses baked encrypted
profiles; /api/login still does not return VPN configs.
"""
import hmac
import os
import re
from pathlib import Path

from fastapi import HTTPException, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, Response

from . import db, login, mail_template, updateguard

TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{16,64}$")
SLUG_RE = re.compile(r"^s([1-7])$")
AUTH_LINE_RE = re.compile(r"(?m)^[ \t]*auth-user-pass(?:[ \t]+\S+)?[ \t]*\r?$")
AUTH_BLOCK_RE = re.compile(r"(?is)<auth-user-pass>.*?</auth-user-pass>")
GROUP_SLOTS = {"new": 2, "old": 7}
MAX_PROFILE_BYTES = 256 * 1024
DEFAULT_LINKS = {
    "openvpn_connect_url": "https://openvpn.net/client/",
    "openvpn_android_url": "https://play.google.com/store/apps/details?id=net.openvpn.openvpn",
    "openvpn_ios_url": "https://apps.apple.com/us/app/openvpn-connect/id590379981",
    "openvpn_linux_url": "https://openvpn.net/connect-docs/linux-clients/",
    "openvpn_for_android_url": "https://play.google.com/store/apps/details?id=de.blinkt.openvpn",
}

# Distinct keys for IP and token windows.
profile_ip_limiter = updateguard.RateLimiter(max_keys=4096, window_sec=600, max_hits=30)
profile_token_limiter = updateguard.RateLimiter(max_keys=4096, window_sec=600, max_hits=30)


def reset_limiters():
    profile_ip_limiter.reset()
    profile_token_limiter.reset()


def _https_or_default(key):
    raw = str(db.get(key) or "").strip()
    if raw.startswith("https://") and " " not in raw and "javascript:" not in raw.lower():
        return raw
    return DEFAULT_LINKS[key]


def client_app_urls():
    connect = _https_or_default("openvpn_connect_url")
    return {
        "windows": connect,
        "macos": connect,
        "android": _https_or_default("openvpn_android_url"),
        "ios": _https_or_default("openvpn_ios_url"),
        "linux": _https_or_default("openvpn_linux_url"),
        "alt_android": _https_or_default("openvpn_for_android_url"),
    }

def profiles_dir():
    raw = (os.environ.get("VIRANET_CLIENT_PROFILES_DIR") or "").strip()
    if not raw:
        raw = str(db.get("client_profiles_dir") or "").strip()
    if not raw:
        return None
    path = Path(raw).expanduser()
    try:
        path = path.resolve()
    except OSError:
        return None
    if not path.is_dir():
        return None
    return path


def servers_group(product_id):
    """Return the servers.group_code for official-client profiles, or ''."""
    grp = login.group_of(product_id)
    if grp not in ("mr", "s1s7"):
        return ""
    pid, _ = login.resolve_product(product_id)
    pid = pid or str(product_id or "").strip()
    row = db.q("SELECT group_code FROM product_map WHERE product_id=?", (pid,), one=True)
    if row and row["group_code"]:
        return row["group_code"]
    return str(db.get("default_group") or "old")


def slot_count(group):
    return GROUP_SLOTS.get(group) or 0


def slugs_for(group):
    return [f"s{i}" for i in range(1, slot_count(group) + 1)]


def slug_ok(group, slug):
    allowed = slugs_for(group)
    if not allowed:
        return False
    if not isinstance(slug, str) or not SLUG_RE.fullmatch(slug):
        return False
    return any(hmac.compare_digest(slug, item) for item in allowed)


def server_label(slug):
    m = SLUG_RE.fullmatch(slug or "")
    if not m:
        return "سرور"
    return "سرور " + mail_template.fa_digits(m.group(1))


def profile_filename(group, slug):
    m = SLUG_RE.fullmatch(slug or "")
    if not m or group not in GROUP_SLOTS:
        return ""
    return f"{group}-{m.group(1)}.ovpn"


def shop_base_url():
    from . import main
    host = main.shop_public_host()
    if not host:
        return ""
    return "https://" + host


def profile_credentials(order):
    """Return (username, password) from the done order, or None.

    Same source as the payment email: orders.public() reads the result JSON
    (password only lives there; username may fall back to the orders column).
    Empty values or any CR/LF are rejected so they cannot break the inline block.
    """
    from . import orders
    view = orders.public(order or {})
    user = view.get("username")
    password = view.get("password")
    if user is None or password is None:
        return None
    user = str(user)
    password = str(password)
    if not user.strip() or not password.strip():
        return None
    if "\n" in user or "\r" in user or "\n" in password or "\r" in password:
        return None
    return user, password


def embed_auth_user_pass(text, username, password):
    """Replace the single bare auth-user-pass line with an inline credentials block.

    Disk templates stay credential-free; this runs only on the response copy.
    Does not add auth-nocache. Returns None when the template is not a safe host
    for the block (missing or multiple lines, or a block already present).
    """
    if not isinstance(text, str) or not text:
        return None
    if AUTH_BLOCK_RE.search(text):
        return None
    matches = list(AUTH_LINE_RE.finditer(text))
    if len(matches) != 1:
        return None
    block = "<auth-user-pass>\n%s\n%s\n</auth-user-pass>" % (username, password)
    m = matches[0]
    out = text[:m.start()] + block + text[m.end():]
    if len(out) > MAX_PROFILE_BYTES:
        return None
    return out


ATTACHMENT_TYPE = "application/x-openvpn-profile"


FILENAME_USER_RE = re.compile(r"[^A-Za-z0-9_.-]+")
FILENAME_USER_MAX = 40


def filename_username(username):
    """Username part for a profile filename: ASCII letters, digits, '_', '.', '-' only.

    Anything else is dropped; leading/trailing dots and hyphens are trimmed. "" when nothing is left.
    """
    text = FILENAME_USER_RE.sub("", str(username or ""))
    text = text.strip(".-")[:FILENAME_USER_MAX].strip(".-")
    return text


def attachment_filename(slug, username=None):
    """viranet-<server>-<username>.ovpn (OpenVPN Connect names the profile after the file).

    Falls back to viranet-<server>.ovpn when the username is empty after sanitizing.
    """
    if not SLUG_RE.fullmatch(slug or ""):
        return ""
    user = filename_username(username)
    if user:
        return "viranet-%s-%s.ovpn" % (slug, user)
    return "viranet-%s.ovpn" % slug



def with_friendly_name(text, name):
    """OpenVPN Connect uses this comment as the profile name, not the remote host."""
    name = filename_username(name)
    if not text or not name or "OVPN_ACCESS_SERVER_FRIENDLY_NAME" in text:
        return text
    return "# OVPN_ACCESS_SERVER_FRIENDLY_NAME=%s\n%s" % (name, text)

def order_attachments(order):
    """Per-server .ovpn files for the payment email, credentials embedded at send time.

    Same content as GET /c/{token}/{slug}.ovpn. Disk templates stay credential-free.
    Returns [] for non-OpenVPN products (e.g. WireGuard), non-done orders, missing
    profiles dir or unusable credentials. A slot whose template is unusable is skipped.
    """
    if not order or order.get("status") != "done":
        return []
    group = servers_group(order.get("product"))
    if not group:
        return []
    creds = profile_credentials(order)
    if not creds:
        return []
    out = []
    for slug in slugs_for(group):
        body = read_profile(group, slug)
        if not body:
            continue
        body = embed_auth_user_pass(body, creds[0], creds[1])
        if not body:
            continue
        fname = attachment_filename(slug, creds[0])
        body = with_friendly_name(body, fname[:-5] if fname.endswith(".ovpn") else fname)
        out.append({
            "slug": slug,
            "label": server_label(slug),
            "filename": fname,
            "content": body.encode("utf-8"),
            "content_type": ATTACHMENT_TYPE,
        })
    return out


def _deny():
    raise HTTPException(404, "پیدا نشد")


def _load_order(token):
    if not token or not TOKEN_RE.fullmatch(token):
        return None
    row = db.q("SELECT * FROM orders WHERE token=?", (token,), one=True)
    stored = str((row or {}).get("token") or "")
    if not row or len(stored) != len(token) or not hmac.compare_digest(stored, token):
        return None
    if row.get("status") != "done":
        return None
    return row


def resolve_profile(token, slug):
    """Return (order, group, slug) or None. Never distinguishes why it failed."""
    order = _load_order(token)
    if not order:
        return None
    group = servers_group(order.get("product"))
    if not group or not slug_ok(group, slug):
        return None
    return order, group, slug


def read_profile(group, slug):
    root = profiles_dir()
    name = profile_filename(group, slug)
    if not root or not name:
        return None
    path = (root / name).resolve()
    try:
        path.relative_to(root)
    except ValueError:
        return None
    if not path.is_file():
        return None
    try:
        if path.stat().st_size > MAX_PROFILE_BYTES:
            return None
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return None
    if "BEGIN ENCRYPTED PRIVATE KEY" in text:
        return None
    if len(text) > MAX_PROFILE_BYTES:
        return None
    return text


def allow_request(req: Request, token: str):
    ip = updateguard.client_ip(req)
    if not profile_ip_limiter.allow(ip) or not profile_token_limiter.allow(token or "unknown"):
        raise HTTPException(429, "درخواست‌ها بیش از حد مجاز است؛ کمی بعد دوباره تلاش کنید",
                            headers={"Retry-After": "60"})


def handle_request(req: Request, token: str, name: str):
    raw = str(name or "").endswith(".ovpn")
    slug = str(name or "")[:-5] if raw else str(name or "")
    allow_request(req, token)
    found = resolve_profile(token, slug)
    if not found:
        _deny()
    _order, group, slug = found
    body = read_profile(group, slug)
    if not body:
        _deny()
    creds = profile_credentials(_order)
    if not creds:
        _deny()
    if raw:
        body = embed_auth_user_pass(body, creds[0], creds[1])
        if not body:
            _deny()
        filename = attachment_filename(slug, creds[0])
        return Response(
            content=body.encode("utf-8"),
            media_type=ATTACHMENT_TYPE,
            headers={
                "Content-Disposition": 'attachment; filename="%s"' % filename,
                "Cache-Control": "no-store",
            },
        )
    from . import main
    host = main.shop_public_host()
    ovpn_url = "https://%s/c/%s/%s.ovpn" % (host, token, slug)
    import_url = "openvpn://import-profile/" + ovpn_url
    return main.T.TemplateResponse(req, "client_profile.html", {
        "server_label": server_label(slug),
        "ovpn_url": ovpn_url,
        "import_url": import_url,
    })
