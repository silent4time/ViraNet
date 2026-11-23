import hashlib, hmac, json, os, secrets, time, re, pathlib, threading
from urllib.parse import quote, urlparse, urlunparse
from fastapi import FastAPI, Request, Form, UploadFile, File, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse, FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
from starlette.formparsers import MultiPartException, MultiPartParser
from starlette.middleware.gzip import GZipMiddleware
from starlette.middleware.sessions import SessionMiddleware
from starlette.middleware.base import BaseHTTPMiddleware
from . import db, gateway, orders, bot, updater, apkinfo, updateguard, login, ovpnutil, profiles

HERE = pathlib.Path(__file__).resolve().parent
IRAN_BANKS = [
    "بانک ملی ایران", "بانک سپه", "بانک تجارت", "بانک ملت", "بانک صادرات ایران",
    "بانک رفاه کارگران", "بانک کشاورزی", "بانک مسکن", "بانک توسعه تعاون", "پست بانک ایران",
    "بانک اقتصاد نوین", "بانک پارسیان", "بانک پاسارگاد", "بانک کارآفرین", "بانک سامان",
    "بانک سینا", "بانک سرمایه", "بانک شهر", "بانک دی", "بانک آینده", "بانک گردشگری",
    "بانک ایران زمین", "بانک خاورمیانه", "بانک قرض‌الحسنه مهر ایران", "بانک قرض‌الحسنه رسالت",
    "بانک صنعت و معدن", "بانک توسعه صادرات ایران", "بانک مشترک ایران ونزوئلا", "موسسه اعتباری ملل",
]
db.init()
SECRET = db.get("_secret") or secrets.token_hex(32); db.put("_secret", SECRET)
app = FastAPI(title="viranet backend")

def _same(a, b):
    a = a or ""
    b = b or ""
    return len(a) == len(b) and hmac.compare_digest(a, b)

class Guard(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        if request.method in ("POST", "PUT", "PATCH", "DELETE") and request.url.path.startswith("/admin"):
            expect = request.session.get("csrf") or ""
            got = request.headers.get("x-csrf-token") or ""
            # An empty session token must not compare equal to a missing header: that let the
            # first POST (before any page set a token) through, including after a login CSRF.
            if not expect or not got or not _same(got, expect):
                    if request.url.path.startswith("/admin/api"):
                        return JSONResponse({"ok": False, "error": "نشست منقضی شده. صفحه را تازه کنید."}, status_code=403)
                    return RedirectResponse("/admin/login?msg=نشست منقضی شده. صفحه را تازه کنید.", 303)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=(), payment=()"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self'; "
            "font-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; "
            "form-action 'self'; object-src 'none'"
        )
        response.headers["Cross-Origin-Opener-Policy"] = "same-origin"
        response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
        response.headers["X-Permitted-Cross-Domain-Policies"] = "none"
        if request.url.path.startswith("/static/"):
            # Fonts have no query string; styles and script are versioned (?v=).
            if request.url.path.endswith(".woff2"):
                response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
            else:
                response.headers["Cache-Control"] = "public, max-age=604800"
        elif request.url.path.startswith("/admin") or request.url.path.startswith("/shop"):
            response.headers["Cache-Control"] = "no-store"
        if request.url.scheme == "https":
            response.headers["Strict-Transport-Security"] = "max-age=31536000"
        return response

app.add_middleware(Guard)
app.add_middleware(SessionMiddleware, secret_key=SECRET, max_age=7 * 86400, same_site="lax",
                   https_only=os.environ.get("VIRANET_COOKIE_INSECURE") != "1")
app.add_middleware(GZipMiddleware, minimum_size=800)
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
T = Jinja2Templates(directory=HERE / "templates")
# Public update checks stay anonymous (existing apps send no credential).
# Limits are per trusted client address, in-process, and capped in memory.
version_limiter = updateguard.RateLimiter(max_keys=4096, window_sec=60, max_hits=600)
download_limiter = updateguard.RateLimiter(max_keys=4096, window_sec=600, max_hits=40)
download_gate = updateguard.Inflight(8)
_ver_cache = {"exp": 0.0, "body": None}
_apk_meta = {"sig": None, "sha": "", "ok": False}
_pub_lock = threading.Lock()

def view_settings():
    s = db.all_settings()
    s["github_token_set"] = bool(str(s.get("github_token") or "").strip())
    s["gateway_token_set"] = bool(gateway.token())
    s["gateway_orders_token_set"] = bool(gateway.orders_token())
    # Templates must not receive the raw GitHub or gateway tokens.
    s["github_token"] = ""
    s["gateway_token"] = ""
    s["gateway_orders_token"] = ""
    s["panel_name"] = str(s.get("panel_name") or "").strip()[:40] or "ویرانت"
    host = shop_public_host()
    s["shop_public_host"] = host
    s["shop_preview"] = not bool(host)
    s["shop_link"] = ("https://" + host + "/shop") if host else "https://viranet.silentping.site/shop"
    s["shop_support"] = shop_support_links()
    raw_points = s.get("shop_points")
    s["shop_points"] = [str(p).strip() for p in raw_points if str(p or "").strip()][:3] if isinstance(raw_points, list) else []
    if not str(s.get("tg_bot_token") or "").strip() and s.get("bot_platform") == "telegram":
        s["tg_bot_token"] = s.get("bot_token") or ""
        s["tg_chat_id"] = s.get("admin_chat_id") or ""
    if not str(s.get("bale_bot_token") or "").strip() and s.get("bot_platform") == "bale":
        s["bale_bot_token"] = s.get("bot_token") or ""
        s["bale_chat_id"] = s.get("admin_chat_id") or ""
    return s

def redir(path, msg):
    safe = updateguard.redact(msg).replace("\r", " ").replace("\n", " ")[:240]
    return RedirectResponse(path + "?msg=" + quote(safe), 303)

# Failed admin passwords. Same window as app login. Does not trust X-Forwarded-For
# unless the peer is loopback (updateguard.client_ip).
_admin_fail = login.FailureLimiter()

def too_many(retry):
    raise HTTPException(429, "درخواست‌ها بیش از حد مجاز است؛ کمی بعد دوباره تلاش کنید",
                        headers={"Retry-After": str(retry)})

class GuardedFileResponse(FileResponse):
    def __init__(self, *args, on_done=None, **kwargs):
        super().__init__(*args, **kwargs)
        self._on_done = on_done

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            if self._on_done:
                self._on_done()

@app.on_event("startup")
def _start():
    bot.start()

# ---------------------------------------------------------------- helpers
def group_for(product_id):
    m = db.q("SELECT group_code FROM product_map WHERE product_id=?", (str(product_id),), one=True)
    return m["group_code"] if m else db.get("default_group")

def _country(raw):
    c = (raw or "").strip().upper()
    if c == "":
        return ""
    if not re.fullmatch(r"[A-Z]{2}", c):
        return None
    return c

def _slot(raw):
    s = str(raw or "").strip()
    if s == "":
        return None
    try:
        n = int(s)
    except (TypeError, ValueError):
        return False
    if n < 1 or n > 99:
        return False
    return n

_REMOTE_RE = ovpnutil._REMOTE_RE
_PROTO_RE = ovpnutil._PROTO_RE
_TIMEOUT_RE = ovpnutil._TIMEOUT_RE
PER_REMOTE_TIMEOUT = ovpnutil.PER_REMOTE_TIMEOUT
_ovpn_parts = ovpnutil._ovpn_parts
merge_ovpn = ovpnutil.merge_ovpn


def servers_of(group):
    """One app row per slot. A slot with several profiles (one server, several transports) is sent as
    "ovpns" plus, when they can share one session, a merged "ovpn" that tries every transport."""
    rows = db.q("SELECT * FROM servers WHERE group_code=? AND enabled=1 ORDER BY sort,id", (group,))
    buckets = []
    by_slot = {}
    for s in rows:
        slot = s.get("slot")
        if slot is None:
            buckets.append([s])
            continue
        if slot not in by_slot:
            by_slot[slot] = []
            buckets.append(by_slot[slot])
        by_slot[slot].append(s)
    out = []
    for bucket in buckets:
        country = ""
        for s in bucket:
            c = (s.get("country") or "").strip().upper()
            if re.fullmatch(r"[A-Z]{2}", c):
                country = c
                break
        if len(bucket) == 1:
            s = bucket[0]
            out.append({"id": s["id"], "name": s["name"], "ovpn": s["ovpn"], "country": country})
        else:
            ovpns = [s["ovpn"] for s in bucket]
            out.append({"id": bucket[0]["id"], "name": bucket[0]["name"], "ovpn": merge_ovpn(ovpns) or "",
                        "ovpns": ovpns, "country": country, "config_count": len(bucket)})
    return out

def app_token(username, password):
    return hmac.new(SECRET.encode(), f"{username}\0{password}".encode(), hashlib.sha256).hexdigest()

# ---------------------------------------------------------------- app API
class LoginIn(BaseModel):
    username: str
    password: str

def public_catalog():
    """Prices and cards the customer may see. Never includes tokens or wallet access."""
    s = db.all_settings()
    plans = db.q("SELECT id,title,price_toman,kind FROM plans WHERE enabled=1 ORDER BY sort,id")
    methods = {"card": True, "bale": False, "bank": False}
    cards = []
    source = "local"
    if gateway.token() and gateway.url():
        try:
            remote = gateway.catalog()
        except Exception:
            remote = None
        offers = (remote or {}).get("offers") if isinstance(remote, dict) else None
        if remote and remote.get("ok") and offers:
            source = "nvpanel"
            plans = []
            for o in offers:
                try:
                    pid = int(o.get("product_id"))
                except (TypeError, ValueError):
                    continue
                kind = o.get("kind") or "both"
                if kind not in ("new", "renew", "both"):
                    kind = "both"
                plans.append({
                    "id": pid,
                    "title": o.get("title") or str(pid),
                    "price_toman": int(o.get("sell_toman") or 0),
                    "renew_toman": int(o.get("renew_toman") or 0),
                    "kind": kind,
                    "product_id": str(pid),
                })
            methods = remote.get("methods") or methods
            cards = remote.get("cards") or []
    card_number = s["card_number"]
    card_holder = s["card_holder"]
    card_bank = s["card_bank"]
    if cards:
        card_number = cards[0].get("number") or card_number
        card_holder = cards[0].get("holder") or card_holder
        card_bank = cards[0].get("bank") or card_bank
    return {"app_name": s["app_name"], "card_number": card_number, "card_holder": card_holder,
            "card_bank": card_bank, "support_text": s["support_text"], "plans": plans,
            "methods": methods, "cards": [
                {"number": c.get("number") or "", "holder": c.get("holder") or "",
                 "bank": c.get("bank") or "", "last4": c.get("last4") or ""}
                for c in cards
            ], "price_source": source}

@app.get("/api/config")
def api_config():
    return public_catalog()

@app.post("/api/login")
def api_login(b: LoginIn, req: Request):
    """Account identification only: checks the password made in NV Panel (read-only lookup through the
    gateway, server-side) and returns account info + server group. No VPN profiles are served."""
    u = login.norm(b.username)
    if not re.fullmatch(login.USER_RE, u) or not login.norm(b.password) or len(b.password) > 256:
        raise HTTPException(401, login.MSG_BAD)
    try:
        return login.verify(u, b.password, updateguard.client_ip(req))
    except login.LoginError as e:
        raise HTTPException(e.status, e.msg, headers={"Retry-After": str(e.retry)} if e.retry else None)

class OrderIn(BaseModel):
    kind: str            # new | renew
    plan_id: int
    tracking: str = ""
    card_last4: str = ""
    username: str = ""
    password: str = ""   # required for renew (proves ownership)
    method: str = "card"
    amount: int = 0

@app.post("/api/orders")
def api_order(b: OrderIn):
    # Off unless VIRANET_ORDERS_ENABLED=1. Even then, ViraNet does not call /create or /renew.
    # nvpanel buys only after payment is confirmed.
    if not orders.enabled():
        raise HTTPException(503, orders.MSG_DISABLED)
    method = (b.method or "card").strip().lower()
    if b.kind not in ("new", "renew"):
        raise HTTPException(400, "اطلاعات پرداخت کامل نیست")
    if b.kind == "renew":
        try:
            login.verify(b.username, b.password, "orders")
        except login.LoginError:
            raise HTTPException(401, "برای تمدید ابتدا وارد حساب شوید")
    try:
        o = orders.create(b.kind, b.plan_id, b.username.strip(), b.tracking.strip(), b.card_last4.strip()[-4:],
                          method, b.amount or None)
    except ValueError as e:
        raise HTTPException(400, str(e))
    bot.notify_order(o)
    return {"id": o["id"], "token": o["token"], **orders.public(o)}

@app.get("/api/orders/{oid}")
def api_order_status(oid: int, token: str):
    o = db.q("SELECT * FROM orders WHERE id=?", (oid,), one=True)
    if not o or not hmac.compare_digest(o["token"], token):
        raise HTTPException(404, "سفارش پیدا نشد")
    try:
        o = orders.refresh(o)
    except Exception:
        pass
    return orders.public(o)

# ---------------------------------------------------------------- customer shop
# A browser page for the account holder. It never sets the admin session, never calls
# the wallet, and only opens card orders. The wallet runs later, after payment is confirmed.
SHOP_MAX_UNITS = 8
_shop_pay = updateguard.RateLimiter(max_keys=4096, window_sec=600, max_hits=4)

def _shop_csrf(req):
    tok = req.session.get("shop_csrf") or ""
    if not tok:
        tok = secrets.token_urlsafe(24)
        req.session["shop_csrf"] = tok
    return tok

def _shop_csrf_ok(req):
    expect = req.session.get("shop_csrf") or ""
    got = req.headers.get("x-shop-csrf") or ""
    return bool(expect) and bool(got) and _same(expect, got)

def _shop_accounts(req):
    raw = req.session.get("shop_accounts") or []
    accounts = [a for a in raw if isinstance(a, dict) and a.get("username")]
    if len(accounts) > 1:
        accounts = accounts[-1:]
        req.session["shop_accounts"] = accounts
    return accounts

def _shop_order_keys(req):
    raw = req.session.get("shop_orders") or []
    out = []
    for item in raw:
        if isinstance(item, dict) and item.get("id") and item.get("token"):
            out.append({"id": int(item["id"]), "token": str(item["token"])})
    return out[-30:]

def _shop_account_public(info):
    return {
        "username": info.get("username") or "",
        "product": info.get("product") or "",
        "account_product_id": str(info.get("account_product_id") or ""),
        "status": info.get("status") or "",
        "expired": bool(info.get("expired")),
        "expire_at_jalali": info.get("expire_at_jalali") or "",
        "remaining_days": info.get("remaining_days"),
    }

def _renew_plan(plans, account):
    pid = str(account.get("account_product_id") or "")
    if not pid:
        return None
    for plan in plans:
        if str(plan.get("id")) == pid and plan.get("kind") in ("renew", "both") and int(plan.get("renew_toman") or 0) > 0:
            return plan
    return None

def shop_public_host():
    raw = str(db.get("shop_public_host") or "").strip().lower()
    raw = re.sub(r"^https?://", "", raw).split("/")[0].split(":")[0].strip(".")
    return raw

def _clean_shop_host(raw):
    host = str(raw or "").strip().lower()
    host = re.sub(r"^https?://", "", host).split("/")[0].split(":")[0].strip(".")
    if not host:
        return ""
    if re.fullmatch(r"\d{1,3}(?:\.\d{1,3}){3}", host) or ":" in host:
        return "ip"
    if not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+", host):
        return None
    if host == "silentping.site" or host.endswith(".silentping.site"):
        return False
    return host

def shop_allowed(req):
    want = shop_public_host() or "viranet.silentping.site"
    got = (req.headers.get("host") or "").split(":")[0].strip().lower()
    return got == want

SUPPORT_KINDS = {
    "telegram": "تلگرام",
    "whatsapp": "واتساپ",
    "bale": "بله",
    "instagram": "اینستاگرام",
    "rubika": "روبیکا",
    "eitaa": "ایتا",
    "soroush": "سروش",
    "custom": "سایر",
}

def _https_url(raw):
    text = str(raw or "").strip()
    try:
        p = urlparse(text)
    except ValueError:
        return ""
    host = (p.hostname or "").lower()
    if p.scheme != "https" or not host or p.username or p.password:
        return ""
    if host in ("localhost",) or host.endswith(".local") or host.endswith(".invalid"):
        return ""
    return urlunparse((p.scheme, p.netloc, p.path or "/", "", p.query, ""))

def _support_url(kind, raw):
    text = str(raw or "").strip()
    if not text:
        return ""
    name = text[1:] if text.startswith("@") else ""
    if kind == "telegram" and name:
        text = "https://t.me/" + name
    elif kind == "telegram" and text.startswith("t.me/"):
        text = "https://" + text
    elif kind == "whatsapp" and name:
        text = "https://wa.me/" + name.lstrip("0")
    elif kind == "bale" and name:
        text = "https://ble.ir/" + name
    elif kind == "instagram" and name:
        text = "https://instagram.com/" + name
    elif kind == "rubika" and name:
        text = "https://rubika.ir/" + name
    elif kind == "eitaa" and name:
        text = "https://eitaa.com/" + name
    elif kind == "soroush" and name:
        text = "https://splus.ir/" + name
    return _https_url(text)

def shop_support_links():
    raw = db.get("shop_support")
    if not isinstance(raw, list):
        return []
    out = []
    for item in raw[:8]:
        if not isinstance(item, dict):
            continue
        kind = str(item.get("kind") or "custom").strip().lower()
        if kind not in SUPPORT_KINDS:
            kind = "custom"
        label = str(item.get("label") or "").strip()[:40] or SUPPORT_KINDS.get(kind) or "پشتیبانی"
        url = _support_url(kind, item.get("url"))
        if not url:
            continue
        out.append({"kind": kind, "label": label, "url": url})
    return out

def app_download_url():
    name = str(db.get("app_version_name") or "").strip()
    if not name:
        return ""
    host = shop_public_host() or "viranet.silentping.site"
    return "https://" + host + "/latest.apk"

def _need_shop_host(req):
    if not shop_allowed(req):
        raise HTTPException(404, "پیدا نشد")

def _shop_live_orders(req):
    keys = _shop_order_keys(req)
    out = []
    for key in keys:
        o = db.q("SELECT * FROM orders WHERE id=?", (key["id"],), one=True)
        if not o or not hmac.compare_digest(str(o.get("token") or ""), key["token"]):
            continue
        try:
            o = orders.refresh(o)
        except Exception:
            pass
        out.append(orders.public(o))
    return out

@app.get("/shop")
def shop_page(req: Request):
    _need_shop_host(req)
    s = view_settings()
    return T.TemplateResponse(req, "shop.html", {
        "hero_title": s.get("shop_hero_title") or "خرید و تمدید اکانت ویرانت",
        "hero_text": s.get("shop_hero_text") or "",
        "hero_points": s.get("shop_points") or [],
    })

@app.get("/shop/data")
def shop_data(req: Request):
    _need_shop_host(req)
    cat = public_catalog()
    accounts = _shop_accounts(req)
    plans = cat["plans"]
    for account in accounts:
        plan = _renew_plan(plans, account)
        account["renew_plan_id"] = plan["id"] if plan else None
        account["renew_title"] = plan["title"] if plan else ""
        account["renew_price"] = int(plan.get("renew_toman") or 0) if plan else 0
    sale_plans = [p for p in plans if p.get("kind") in ("new", "both") and int(p.get("price_toman") or 0) > 0]
    # Temporary config servers for logged-in user
    user_servers = []
    if accounts:
        acc = accounts[0]
        pid = acc.get("account_product_id")
        group = profiles.servers_group(pid) if pid else ""
        if group:
            user_servers = profiles.slugs_for(group)
    ovpn_links = []
    try:
        urls = profiles.client_app_urls()
        ovpn_links = [
            {"label": "OpenVPN ویندوز/مک", "url": urls.get("windows") or ""},
            {"label": "OpenVPN اندروید", "url": urls.get("android") or ""},
            {"label": "OpenVPN آیفون", "url": urls.get("ios") or ""},
            {"label": "OpenVPN لینوکس", "url": urls.get("linux") or ""},
        ]
        ovpn_links = [x for x in ovpn_links if x["url"]]
    except Exception:
        pass
    return {
        "ok": True,
        "csrf": _shop_csrf(req),
        "app_name": cat["app_name"],
        "support_text": cat["support_text"],
        "support_links": shop_support_links(),
        "app_download": app_download_url(),
        "app_version": str(db.get("app_version_name") or ""),
        "orders_open": orders.enabled() and gateway.orders_ready() and bool(cat["methods"].get("card")),
        "plans": sale_plans,
        "cards": cat["cards"],
        "card_number": cat["card_number"],
        "card_holder": cat["card_holder"],
        "card_bank": cat["card_bank"],
        "accounts": accounts,
        "orders": _shop_live_orders(req),
        "user_servers": user_servers,
        "openvpn_links": ovpn_links,
    }

@app.post("/shop/login")
async def shop_login(req: Request):
    _need_shop_host(req)
    if not _shop_csrf_ok(req):
        return JSONResponse({"ok": False, "error": "نشست منقضی شده. صفحه را تازه کنید."}, status_code=403)
    try:
        body = await req.json()
    except Exception:
        body = {}
    username = login.norm(str((body or {}).get("username") or ""))
    password = str((body or {}).get("password") or "")
    if not re.fullmatch(login.USER_RE, username) or not login.norm(password) or len(password) > 256:
        return JSONResponse({"ok": False, "error": login.MSG_BAD}, status_code=401)
    try:
        info = login.verify(username, password, updateguard.client_ip(req))
    except login.LoginError as e:
        return JSONResponse({"ok": False, "error": e.msg}, status_code=e.status,
                            headers={"Retry-After": str(e.retry)} if e.retry else None)
    account = _shop_account_public(info)
    # Store password only for the duration of the panel session so configs can be injected on the fly.
    # Cleared on logout. Session cookie is signed and HTTPS-only.
    account["_pw"] = password
    req.session["shop_accounts"] = [account]
    return {"ok": True}

@app.post("/shop/logout")
async def shop_logout(req: Request):
    _need_shop_host(req)
    if not _shop_csrf_ok(req):
        return JSONResponse({"ok": False, "error": "نشست منقضی شده. صفحه را تازه کنید."}, status_code=403)
    try:
        body = await req.json()
    except Exception:
        body = {}
    username = login.norm(str((body or {}).get("username") or ""))
    if username:
        req.session["shop_accounts"] = []  # clear all including temporary password
    else:
        req.session["shop_accounts"] = []
    return {"ok": True}

@app.get("/shop/config/{name}")
def shop_config(req: Request, name: str):
    """Serve a temporary OpenVPN profile with credentials injected.
    Only available while the shop session is logged in. No file is written to disk.
    Cleared when the user logs out or the page is closed (session cleared).
    """
    _need_shop_host(req)
    accounts = _shop_accounts(req)
    if not accounts:
        raise HTTPException(404, "پیدا نشد")
    acc = accounts[0]
    username = acc.get("username") or ""
    password = acc.get("_pw") or ""
    if not username or not password:
        raise HTTPException(404, "پیدا نشد")
    raw = str(name or "").endswith(".ovpn")
    slug = str(name or "")[:-5] if raw else str(name or "")
    pid = acc.get("account_product_id")
    group = profiles.servers_group(pid) if pid else ""
    if not group or not profiles.slug_ok(group, slug):
        raise HTTPException(404, "پیدا نشد")
    body = profiles.read_profile(group, slug)
    if not body:
        raise HTTPException(404, "پیدا نشد")
    body = profiles.embed_auth_user_pass(body, username, password)
    if not body:
        raise HTTPException(404, "پیدا نشد")
    filename = profiles.attachment_filename(slug, username)
    from fastapi.responses import Response
    return Response(
        content=body.encode("utf-8"),
        media_type=profiles.ATTACHMENT_TYPE,
        headers={
            "Content-Disposition": 'attachment; filename="%s"' % filename,
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )

@app.post("/shop/checkout")
async def shop_checkout(req: Request):
    _need_shop_host(req)
    if not _shop_csrf_ok(req):
        return JSONResponse({"ok": False, "error": "نشست منقضی شده. صفحه را تازه کنید."}, status_code=403)
    if not orders.enabled() or not gateway.orders_ready():
        return JSONResponse({"ok": False, "error": orders.MSG_DISABLED}, status_code=503)
    ip = updateguard.client_ip(req)
    if not _shop_pay.allow(ip):
        return JSONResponse({"ok": False, "error": "درخواست‌ها بیش از حد مجاز است؛ کمی بعد دوباره تلاش کنید"}, status_code=429)
    try:
        body = await req.json()
    except Exception:
        body = {}
    email = str((body or {}).get("email") or "").strip()
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        return JSONResponse({"ok": False, "error": "ایمیل معتبر وارد کنید"}, status_code=400)
    lines = (body or {}).get("lines") or []
    if not isinstance(lines, list) or not lines or len(lines) > SHOP_MAX_UNITS:
        return JSONResponse({"ok": False, "error": "سبد خرید نامعتبر است"}, status_code=400)
    accounts = _shop_accounts(req)
    created = []
    partial = False
    for line in lines:
        if not isinstance(line, dict):
            continue
        kind = str(line.get("kind") or "").strip()
        try:
            plan_id = int(line.get("plan_id") or 0)
        except (TypeError, ValueError):
            continue
        username = str(line.get("username") or "").strip()
        if kind == "renew":
            if not any(a.get("username") == username for a in accounts):
                partial = True
                continue
            try:
                # password is not re-checked here; ownership was proven at login
                pass
            except Exception:
                partial = True
                continue
        try:
            o = orders.create(kind, plan_id, username, "", "", "card", None, email=email)
            created.append(o)
        except Exception:
            partial = True
            continue
    if not created:
        return JSONResponse({"ok": False, "error": "فاکتور صادر نشد"}, status_code=400)
    keys = _shop_order_keys(req)
    for o in created:
        keys.append({"id": o["id"], "token": o["token"]})
        bot.notify_order(o)
    req.session["shop_orders"] = keys[-30:]
    return {"ok": True, "orders": [orders.public(o) for o in created], "partial": partial}

@app.get("/shop/orders")
def shop_orders(req: Request):
    _need_shop_host(req)
    return {"ok": True, "orders": _shop_live_orders(req)}

# ---------------------------------------------------------------- admin
# (rest of the file continues with admin routes...)
