import contextvars, hashlib, hmac, json, logging, os, secrets, time, re, pathlib, threading
from urllib.parse import quote, urlparse, urlunparse
from fastapi import FastAPI, Request, Form, UploadFile, File, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse, FileResponse, JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
from starlette.formparsers import MultiPartException, MultiPartParser
from starlette.middleware.gzip import GZipMiddleware
from starlette.middleware.sessions import SessionMiddleware
from starlette.middleware.base import BaseHTTPMiddleware
from . import db, gateway, orders, bot, updater, apkinfo, updateguard, login, ovpnutil, profiles, viracard, viracard_routes, coupons

HERE = pathlib.Path(__file__).resolve().parent
log = logging.getLogger("viranet")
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

# Sale revision captured before a page loads its rows. render() uses this so a
# sale that lands while the page is being built is not stamped as already shown.
_page_sale_rev = contextvars.ContextVar("page_sale_rev", default=None)

class Guard(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        snap = None
        if (request.method == "GET" and request.url.path.startswith("/admin")
                and request.session.get("admin") is True):
            snap = _page_sale_rev.set(_sale_rev())
        try:
            return await self._dispatch(request, call_next)
        finally:
            if snap is not None:
                _page_sale_rev.reset(snap)

    async def _dispatch(self, request, call_next):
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

class SkipGzipForDownloads(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        if request.url.path.startswith("/download/"):
            request.scope["headers"] = [(k, v) for k, v in request.scope["headers"] if k.lower() != b"accept-encoding"]
        return await call_next(request)

app.add_middleware(SkipGzipForDownloads)
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
T = Jinja2Templates(directory=HERE / "templates")
# Public update checks stay anonymous (existing apps send no credential).
# Limits are per trusted client address, in-process, and capped in memory.
version_limiter = updateguard.RateLimiter(max_keys=4096, window_sec=60, max_hits=600)
download_limiter = updateguard.RateLimiter(max_keys=4096, window_sec=600, max_hits=40)
download_gate = updateguard.Inflight(8)
_ver_cache = {"exp": 0.0, "body": None}
_apk_meta = {"sig": None, "sha": "", "ok": False}
_win_ver_cache = {"exp": 0.0, "body": None}
_win_meta = {"sig": None, "sha": "", "ok": False}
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
    s["shop_link"] = ("https://" + host + "/shop") if host else DEFAULT_USER_PANEL_URL
    s["user_panel_url"] = _clean_user_panel_url(s.get("user_panel_url")) or DEFAULT_USER_PANEL_URL
    s["support_email"] = _clean_support_email(s.get("support_email")) or DEFAULT_SUPPORT_EMAIL
    s["shop_support"] = shop_support_links()
    raw_points = s.get("shop_points")
    s["shop_points"] = [str(p).strip() for p in raw_points if str(p or "").strip()][:3] if isinstance(raw_points, list) else []
    s["shop_hero_title_size"] = _hero_px(s.get("shop_hero_title_size"), 26, 18, 48)
    s["shop_hero_text_size"] = _hero_px(s.get("shop_hero_text_size"), 16, 13, 28)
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

def customer_cards():
    """Cards a buyer may pay. Only ViraCard. The old gateway list is not shown."""
    from . import viracard
    out = []
    try:
        rows = viracard.list_cards()
    except Exception:
        rows = []
    for c in rows:
        if not int(c.get("enabled") or 0):
            continue
        number = "".join(ch for ch in str(c.get("number") or "") if ch.isdigit())
        if len(number) < 16:
            continue
        out.append({
            "number": number,
            "holder": str(c.get("holder") or ""),
            "bank": str(c.get("bank") or ""),
            "last4": number[-4:],
        })
    # Invoices are still keyed by card suffix; two enabled cards with the
    # same suffix are ambiguous, so neither can be offered to a new buyer.
    counts = {}
    for card in out:
        counts[card["last4"]] = counts.get(card["last4"], 0) + 1
    return [card for card in out if counts[card["last4"]] == 1]


def pay_last4(amount, preferred=""):
    """Keep a last4 the buyer already chose when it is a ViraCard. Otherwise pick one."""
    from . import viracard
    cards = customer_cards()
    known = {c["last4"] for c in cards}
    pref = "".join(ch for ch in str(preferred or "") if ch.isdigit())[-4:]
    if pref and pref in known:
        return pref
    card = viracard.select_card(int(amount or 0), cards)
    if not card:
        return ""
    return "".join(ch for ch in str(card.get("number") or "") if ch.isdigit())[-4:]


DEFAULT_USER_PANEL_URL = "https://nvlshop.site/shop"
DEFAULT_SUPPORT_EMAIL = "vira.apps.official@gmail.com"
DEFAULT_SUPPORT_TELEGRAM = "https://t.me/silentpingvpn"
_PANEL_URL_RE = re.compile(
    r"^https://[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+"
    r"(?::\d{2,5})?(?:/[A-Za-z0-9._~:/?#\[\]@!$&'()*+,;=%-]*)?$",
    re.IGNORECASE,
)
_EMAIL_RE = re.compile(r"^[a-z0-9._%+\-]+@[a-z0-9](?:[a-z0-9.\-]*[a-z0-9])?\.[a-z]{2,}$")


def _clean_user_panel_url(raw):
    """https address of the customer page. Blank means the built-in default. None means invalid."""
    url = str(raw or "").strip()
    if not url:
        return DEFAULT_USER_PANEL_URL
    if len(url) > 300 or any(ch.isspace() for ch in url) or not _PANEL_URL_RE.fullmatch(url):
        return None
    return url


def _clean_support_email(raw):
    """Address the in-app support button writes to. Blank means the built-in default. None means invalid."""
    email = str(raw or "").strip().lower()
    if not email:
        return DEFAULT_SUPPORT_EMAIL
    if len(email) > 120 or not _EMAIL_RE.fullmatch(email):
        return None
    return email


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
    cards = customer_cards()
    card_number = cards[0]["number"] if cards else ""
    card_holder = cards[0]["holder"] if cards else ""
    card_bank = cards[0]["bank"] if cards else ""
    return {"app_name": s["app_name"], "card_number": card_number, "card_holder": card_holder,
            "card_bank": card_bank, "support_text": s["support_text"], "plans": plans,
            "methods": methods, "cards": cards, "price_source": source,
            "user_panel_url": _clean_user_panel_url(s.get("user_panel_url")) or DEFAULT_USER_PANEL_URL,
            "support_email": _clean_support_email(s.get("support_email")) or DEFAULT_SUPPORT_EMAIL,
            "support_telegram": support_telegram_url()}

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
    client: str = ""     # viranet-android | viranet-windows | viranet-web | viranet-api
    coupon_code: str = ""

# Fixed origin ids. The Android and Windows apps send these constants.
# A third-party site (carunit, …) sends header X-ViraNet-Partner: <token>.
# Tokens live in VIRANET_PARTNER_TOKENS or setting partner_tokens as name:token,name2:token2.
_APP_CLIENTS = {"viranet-android", "viranet-windows", "viranet-web", "viranet-api"}

def resolve_client(raw: str, partner_header: str) -> str:
    partner = (partner_header or "").strip()
    configured = os.environ.get("VIRANET_PARTNER_TOKENS") or str(db.get("partner_tokens") or "")
    if partner:
        for part in str(configured).split(","):
            if ":" not in part:
                continue
            name, token = part.split(":", 1)
            name = re.sub(r"[^a-z0-9_-]", "", name.strip().lower())[:24]
            token = token.strip()
            if name and token and hmac.compare_digest(token, partner):
                return "partner-" + name
        raise HTTPException(401, "توکن سایت شریک نامعتبر است")
    raw = re.sub(r"[^a-z0-9_-]", "", (raw or "").strip().lower())[:40]
    if raw in _APP_CLIENTS:
        return raw
    return "viranet-api"

class CouponPreviewIn(BaseModel):
    code: str
    plan_id: int = 0
    kind: str = "new"
    amount: int = 0

@app.post("/api/coupon/preview")
def api_coupon_preview(b: CouponPreviewIn):
    base = int(b.amount or 0)
    if base <= 0 and b.plan_id:
        cat = public_catalog()
        plan = next((p for p in cat["plans"] if int(p.get("id") or 0) == int(b.plan_id)), None)
        if plan:
            base = int(plan.get("renew_toman") or 0) if b.kind == "renew" else int(plan.get("price_toman") or 0)
    return coupons.evaluate(b.code, base, plan_id=b.plan_id, order_kind=b.kind)

@app.post("/api/orders")
def api_order(b: OrderIn, req: Request):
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
        cat = public_catalog()
        plan = next((p for p in cat["plans"] if int(p.get("id") or 0) == int(b.plan_id)), None)
        amount = 0
        if plan:
            amount = int(plan.get("renew_toman") or 0) if b.kind == "renew" else int(plan.get("price_toman") or 0)
        elif b.amount:
            amount = int(b.amount)
        if not customer_cards():
            raise HTTPException(503, "کارتی برای واریز تنظیم نشده است")
        last4 = pay_last4(amount, b.card_last4)
        client = resolve_client(b.client, req.headers.get("x-viranet-partner", ""))
        o = orders.create(b.kind, b.plan_id, b.username.strip(), b.tracking.strip(), last4,
                          method, amount or None, client, coupon_code=b.coupon_code.strip())
    except ValueError as e:
        raise HTTPException(400, str(e))
    bot.notify_order(o)
    return {"id": o["id"], "token": o["token"], **orders.public(o)}

@app.get("/api/orders/{oid}")
def api_order_status(oid: int, token: str):
    o = db.q("SELECT * FROM orders WHERE id=?", (oid,), one=True)
    if not o or not hmac.compare_digest(o["token"], token):
        raise HTTPException(404, "سفارش پیدا نشد")
    if o.get("status") in ("pending", "review"):
        try:
            from . import viracard_routes
            viracard_routes.settle_saved_payment(o)
            o = db.q("SELECT * FROM orders WHERE id=?", (oid,), one=True) or o
        except Exception:
            pass
    try:
        o = orders.refresh(o)
    except Exception:
        pass
    o = orders.auto_cancel(o)
    view = orders.public(o)
    if o.get("status") == "done":
        orders._forget_login(view.get("username") or o.get("username"))
    return view

@app.post("/api/orders/{oid}/cancel")
def api_order_cancel(oid: int, token: str):
    """The customer cancels an unpaid order from the Android or Windows app."""
    o = db.q("SELECT * FROM orders WHERE id=?", (oid,), one=True)
    if not o or not hmac.compare_digest(str(o.get("token") or "").encode(), token.encode()):
        raise HTTPException(404, "سفارش پیدا نشد")
    try:
        # A deposit that already arrived wins over cancelling.
        from . import viracard_routes
        viracard_routes.settle_saved_payment(o)
        o = orders.refresh(db.q("SELECT * FROM orders WHERE id=?", (oid,), one=True))
    except Exception:
        log.warning("payment check before cancel failed", exc_info=True)
    if o.get("status") != "pending" or o.get("receipt") or _receipt_job.get(oid) == "sending":
        raise HTTPException(409, "این سفارش دیگر قابل لغو نیست.")
    if not orders.cancel_unpaid(oid):
        raise HTTPException(409, "این سفارش دیگر قابل لغو نیست.")
    try:
        bot.notify_rejected(o, "سفارش توسط مشتری لغو شد")
    except Exception:
        pass
    return {"ok": True}

@app.post("/api/orders/{oid}/receipt")
async def api_order_receipt(oid: int, token: str, req: Request):
    """Receipt photo from the Android and Windows apps; the body is the image itself."""
    o = db.q("SELECT * FROM orders WHERE id=?", (oid,), one=True)
    if not o or not hmac.compare_digest(str(o.get("token") or "").encode(), token.encode()):
        raise HTTPException(404, "سفارش پیدا نشد")
    o = orders.auto_cancel(o)
    if o.get("status") not in ("pending", "review", "processing"):
        raise HTTPException(409, "برای این فاکتور دیگر نمی‌شود رسید فرستاد.")
    if o.get("receipt") or _receipt_job.get(oid) == "sending":
        return {"ok": True}
    if not bot.endpoints():
        raise HTTPException(503, "ربات مدیر هنوز در اتصال تنظیم نشده است.")
    blob = bytearray()
    async for chunk in req.stream():
        blob += chunk
        if len(blob) > 4_000_000:
            raise HTTPException(400, "حداکثر حجم عکس رسید ۴ مگابایت است.")
    mime = _receipt_kind(bytes(blob))
    if not mime:
        raise HTTPException(400, "فقط عکس JPG، PNG یا WEBP قبول می‌شود.")
    _start_receipt(oid, o, bytes(blob), mime)
    return {"ok": True}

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
    want = shop_public_host() or "nvlshop.site"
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
    elif kind == "whatsapp" and not text.startswith("https://"):
        digits = re.sub(r"\D", "", text)
        if digits.startswith("0"):
            digits = "98" + digits[1:]
        text = "https://wa.me/" + digits if digits else ""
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
    for item in raw:
        if not isinstance(item, dict):
            continue
        kind = str(item.get("kind") or "custom")
        if kind not in SUPPORT_KINDS:
            kind = "custom"
        url = _https_url(item.get("url"))
        if not url:
            continue
        label = str(item.get("label") or SUPPORT_KINDS[kind]).strip()[:40] or SUPPORT_KINDS[kind]
        out.append({"kind": kind, "label": label, "url": url})
        if len(out) == 8:
            break
    return out

def support_telegram_url():
    """Telegram support button in the apps. The user panel's Telegram link wins; otherwise the known channel."""
    for item in shop_support_links():
        url = str(item.get("url") or "")
        if item.get("kind") == "telegram" and url.startswith("https://"):
            return url
    for item in shop_support_links():
        url = str(item.get("url") or "")
        if url.startswith("https://") and ("t.me/" in url or "telegram." in url):
            return url
    return DEFAULT_SUPPORT_TELEGRAM

def _hero_px(raw, default, lo, hi):
    try:
        n = int(str(raw or "").strip())
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))

def shop_copy():
    title = str(db.get("shop_hero_title") or "").strip()[:90]
    text = str(db.get("shop_hero_text") or "").strip()[:240]
    raw = db.get("shop_points")
    points = []
    if isinstance(raw, list):
        for item in raw:
            point = str(item or "").strip()[:40]
            if point:
                points.append(point)
            if len(points) == 3:
                break
    return {"title": title, "text": text, "points": points,
            "title_size": _hero_px(db.get("shop_hero_title_size"), 26, 18, 48),
            "text_size": _hero_px(db.get("shop_hero_text_size"), 16, 13, 28)}

def _save_shop_support(f):
    kinds = f.getlist("support_kind") if hasattr(f, "getlist") else []
    labels = f.getlist("support_label") if hasattr(f, "getlist") else []
    urls = f.getlist("support_url") if hasattr(f, "getlist") else []
    rows = []
    for i, kind in enumerate(kinds):
        kind = kind if kind in SUPPORT_KINDS else "custom"
        url = _support_url(kind, urls[i] if i < len(urls) else "")
        if not url:
            continue
        label = str(labels[i] if i < len(labels) else "").strip()[:40] or SUPPORT_KINDS[kind]
        rows.append({"kind": kind, "label": label, "url": url})
        if len(rows) == 8:
            break
    db.put("shop_support", rows)

def _save_shop_page(f):
    cleaned = None
    if "shop_public_host" in f:
        cleaned = _clean_shop_host(f.get("shop_public_host"))
        if cleaned == "ip":
            return "برای صفحه مشتری آی‌پی نگذارید؛ فقط دامنه"
        if cleaned is None:
            return "دامنه صفحه مشتری نامعتبر است"
        if cleaned is False:
            return "صفحه مشتری نباید روی دامنه پنل باشد"
    title = str(f.get("shop_hero_title") or "").strip()
    if not title:
        return "عنوان صفحه را بنویسید"
    if len(title) > 90:
        return "عنوان صفحه حداکثر ۹۰ حرف است"
    text = str(f.get("shop_hero_text") or "").strip()
    if len(text) > 240:
        return "متن زیر عنوان حداکثر ۲۴۰ حرف است"
    points = []
    for raw in (f.getlist("shop_point") if hasattr(f, "getlist") else []):
        point = str(raw or "").strip()
        if not point:
            continue
        if len(point) > 40:
            return "هر برچسب حداکثر ۴۰ حرف است"
        points.append(point)
        if len(points) == 3:
            break
    note = None
    if "support_text" in f:
        note = str(f.get("support_text") or "").strip()
        if len(note) > 300:
            return "توضیح پشتیبانی حداکثر ۳۰۰ حرف است"
    panel_url = None
    if "user_panel_url" in f:
        panel_url = _clean_user_panel_url(f.get("user_panel_url"))
        if panel_url is None:
            return "نشانی صفحهٔ کاربری نامعتبر است. فقط نشانی https"
    support_mail = None
    if "support_email" in f:
        support_mail = _clean_support_email(f.get("support_email"))
        if support_mail is None:
            return "ایمیل پشتیبانی نامعتبر است"
    if cleaned is not None:
        db.put("shop_public_host", cleaned)
    db.put("shop_hero_title", title)
    db.put("shop_hero_text", text)
    db.put("shop_hero_title_size", _hero_px(f.get("shop_hero_title_size"), 26, 18, 48))
    db.put("shop_hero_text_size", _hero_px(f.get("shop_hero_text_size"), 16, 13, 28))
    db.put("shop_points", points)
    if note is not None:
        db.put("support_text", note)
    if panel_url is not None:
        db.put("user_panel_url", panel_url)
    if support_mail is not None:
        db.put("support_email", support_mail)
    if "support_kind" in f or "support_url" in f:
        _save_shop_support(f)
    return ""

def app_download_url():
    base = str(db.get("backend_public_url") or "").strip().rstrip("/")
    try:
        p = urlparse(base)
    except ValueError:
        return ""
    host = (p.hostname or "").lower()
    if p.scheme != "https" or not host or "example." in host:
        return ""
    return base + "/download/latest.apk"

def app_windows_url():
    apk = app_download_url()
    if not apk.endswith("/download/latest.apk"):
        return ""
    asset = str(db.get("win_asset_name") or "")
    if not asset.endswith((".exe", ".zip")):
        return ""
    blob = db.DATA_DIR / "app-windows.bin"
    if not blob.is_file() or blob.is_symlink():
        return ""
    return apk[: -len("latest.apk")] + "latest-windows.exe"

_windows_warm = {"busy": False}

def _warm_windows_download():
    if _windows_warm["busy"]:
        return
    blob = db.DATA_DIR / "app-windows.bin"
    if blob.is_file() and not blob.is_symlink() and str(db.get("win_asset_name") or "").endswith((".exe", ".zip")):
        return
    _windows_warm["busy"] = True
    try:
        updater.ensure_windows_release(blob)
    except Exception:
        log.warning("windows release fetch failed", exc_info=True)
    finally:
        _windows_warm["busy"] = False

def _need_shop_host(req):
    if not shop_allowed(req):
        raise HTTPException(404, "پیدا نشد")

def _shop_public_order(o):
    view = orders.public(o)
    if o.get("kind") != "new":
        view.pop("password", None)
    view.pop("pay_ref", None)
    if o.get("status") == "pending" and view.get("card"):
        view["pay_number"] = view["card"]
        view["pay_holder"] = view["holder"]
        view["pay_bank"] = view["bank"]
    return view

def _shop_sync_account_from_orders(req, order_views):
    """A finished renewal must show the new expiry in the panel right away.

    The logged-in account is cached in the session at login time only, so
    without this the panel kept the pre-renewal expiry/remaining_days until
    the user logged out and back in -- i.e. it waited for a fresh login the
    same way the native apps used to wait for a fresh VPN connection.
    """
    if not order_views:
        return
    accounts = _shop_accounts(req)
    if not accounts:
        return
    by_user = {a.get("username", "").lower(): a for a in accounts if a.get("username")}
    changed = False
    for view in order_views:
        if view.get("kind") != "renew" or view.get("status") != "done":
            continue
        acc = by_user.get(str(view.get("username") or "").lower())
        if not acc:
            continue
        exp = str(view.get("expire_at_jalali") or "").strip()
        if exp and acc.get("expire_at_jalali") != exp:
            acc["expire_at_jalali"] = exp
            acc["expired"] = False
            acc["remaining_days"] = _remaining_from_expire(exp)
            changed = True
    if changed:
        req.session["shop_accounts"] = accounts

def _shop_live_orders(req):
    views = []
    keep = []
    for item in _shop_order_keys(req):
        o = db.q("SELECT * FROM orders WHERE id=?", (item["id"],), one=True)
        if not o or not hmac.compare_digest(str(o.get("token") or ""), item["token"]):
            continue
        if o.get("status") in ("pending", "review"):
            try:
                viracard_routes.settle_saved_payment(o)
                o = db.q("SELECT * FROM orders WHERE id=?", (o["id"],), one=True) or o
            except Exception:
                pass
        try:
            o = orders.refresh(o)
        except Exception:
            pass
        o = orders.auto_cancel(o)
        if o.get("status") in ("rejected", "expired", "cancelled"):
            continue
        keep.append(item)
        views.append(_shop_public_order(o))
    if keep != _shop_order_keys(req):
        req.session["shop_orders"] = keep
    _shop_sync_account_from_orders(req, views)
    active_statuses = {"pending", "processing", "review", "paid", "failed"}
    if any(v.get("status") in active_statuses for v in views):
        views = [v for v in views if v.get("status") in active_statuses]
    return views

@app.get("/favicon.ico", include_in_schema=False)
def favicon_ico():
    return FileResponse(HERE / "static" / "favicon.png", media_type="image/png",
                        headers={"Cache-Control": "public, max-age=3600"})

@app.get("/shop", response_class=HTMLResponse)
def shop_page(req: Request):
    _need_shop_host(req)
    _shop_csrf(req)
    copy = shop_copy()
    return T.TemplateResponse(req, "shop.html", {
        "hero_title": copy["title"],
        "hero_text": copy["text"],
        "hero_points": copy["points"],
        "hero_title_size": copy["title_size"],
        "hero_text_size": copy["text_size"],
    })

@app.get("/c/{token}/{name}")
def shop_client_profile(req: Request, token: str, name: str):
    """Official-client profile landing or raw .ovpn. Shop host only. 404 on any auth failure."""
    _need_shop_host(req)
    return profiles.handle_request(req, token, name)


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
        account["email"] = _shop_email(account.get("username") or "")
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
        for os_name, label, url in (
            ("windows", "ویندوز", urls.get("windows")),
            ("macos", "مک", urls.get("macos")),
            ("android", "اندروید", urls.get("android")),
            ("ios", "آیفون", urls.get("ios")),
            ("linux", "لینوکس", urls.get("linux")),
        ):
            if url:
                ovpn_links.append({"os": os_name, "label": label, "url": url})
    except Exception:
        pass
    cfg_token = ""
    if accounts and accounts[0].get("_pw"):
        prev = req.session.get("shop_cfg_token") or ""
        cfg_token = _shop_cfg_touch(prev, accounts[0])
        req.session["shop_cfg_token"] = cfg_token
    threading.Thread(target=_warm_windows_download, daemon=True).start()
    return {
        "ok": True,
        "csrf": _shop_csrf(req),
        "app_name": cat["app_name"],
        "support_text": cat["support_text"],
        "support_links": shop_support_links(),
        "app_download": app_download_url(),
        "app_windows": app_windows_url(),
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
        "cfg_token": cfg_token,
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
    account["email"] = _shop_email(account["username"])
    # Store password only for the duration of the panel session so configs can be injected on the fly.
    # Cleared on logout. Session cookie is signed and HTTPS-only.
    account["_pw"] = password
    req.session["shop_accounts"] = [account]
    return {"ok": True}

def _clean_mail(raw):
    email = str(raw or "").strip().lower()
    if not email:
        return ""
    if not re.fullmatch(r"[^@\s]{1,64}@[^@\s]{1,190}\.[^@\s]{2,24}", email) or len(email) > 254:
        return None
    return email

def _shop_email(username):
    try:
        body = gateway.user_email(username)
    except Exception:
        return ""
    if isinstance(body, dict) and body.get("ok"):
        return str(body.get("email") or "")
    return ""

@app.post("/shop/email")
async def shop_save_email(req: Request):
    _need_shop_host(req)
    if not _shop_csrf_ok(req):
        return JSONResponse({"ok": False, "error": "نشست منقضی شده. صفحه را تازه کنید."}, status_code=403)
    accounts = _shop_accounts(req)
    if not accounts:
        return JSONResponse({"ok": False, "error": "اول وارد شوید."}, status_code=401)
    try:
        body = await req.json()
    except Exception:
        body = {}
    email = _clean_mail((body or {}).get("email"))
    if not email:
        return JSONResponse({"ok": False, "error": "ایمیل معتبر وارد کنید."}, status_code=400)
    user = accounts[0].get("username") or ""
    if _shop_email(user):
        return JSONResponse({"ok": False, "error": "ایمیل این کاربر قبلاً ثبت شده است."}, status_code=409)
    try:
        saved = gateway.set_user_email(user, email)
    except Exception:
        saved = {}
    if not isinstance(saved, dict) or not saved.get("ok"):
        return JSONResponse({"ok": False, "error": "ثبت ایمیل ممکن نشد."}, status_code=502)
    accounts[0]["email"] = email
    req.session["shop_accounts"] = accounts
    return {"ok": True, "email": email}

@app.post("/shop/logout")
async def shop_logout(req: Request):
    _need_shop_host(req)
    if not _shop_csrf_ok(req):
        return JSONResponse({"ok": False, "error": "نشست منقضی شده. صفحه را تازه کنید."}, status_code=403)
    try:
        body = await req.json()
    except Exception:
        body = {}
    _shop_cfg_drop(req.session.get("shop_cfg_token") or "")
    req.session["shop_cfg_token"] = ""
    req.session["shop_accounts"] = []
    return {"ok": True}



_SHOP_CFG = {}

def _shop_cfg_touch(token, acc):
    row = _SHOP_CFG.get(token) if token else None
    if not row or row.get("username") != (acc.get("username") or "") or row.get("exp", 0) < time.time():
        if token:
            _SHOP_CFG.pop(token, None)
        token = secrets.token_urlsafe(24)
    _SHOP_CFG[token] = {
        "username": acc.get("username") or "",
        "password": acc.get("_pw") or "",
        "pid": acc.get("account_product_id"),
        "exp": time.time() + 12 * 3600,
    }
    return token

def _shop_cfg_drop(token):
    if token:
        _SHOP_CFG.pop(token, None)

def _shop_slug_from_name(name):
    base = str(name or "")
    if base.lower().endswith(".ovpn"):
        base = base[:-5]
    m = re.fullmatch(r"(?i)viranet-(s[1-7])-.+", base)
    if m:
        return m.group(1).lower()
    if re.fullmatch(r"(?i)s[1-7]", base):
        return base.lower()
    return ""

def _shop_cfg_response(username, password, pid, slug):
    if not username or not password or not slug:
        raise HTTPException(404, "پیدا نشد")
    group = profiles.servers_group(pid) if pid else ""
    if not group or not profiles.slug_ok(group, slug):
        raise HTTPException(404, "پیدا نشد")
    body = profiles.read_profile(group, slug)
    if not body:
        raise HTTPException(404, "پیدا نشد")
    body = profiles.embed_auth_user_pass(body, username, password)
    if not body:
        raise HTTPException(404, "پیدا نشد")
    filename = profiles.attachment_filename(slug, username) or ("viranet-%s.ovpn" % slug)
    body = profiles.with_friendly_name(body, filename[:-5] if filename.endswith(".ovpn") else filename)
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


@app.get("/shop/config/{name}")
def shop_config(req: Request, name: str):
    """Temporary OpenVPN profile for the logged-in browser session. Nothing is stored on disk."""
    _need_shop_host(req)
    accounts = _shop_accounts(req)
    if not accounts:
        raise HTTPException(404, "پیدا نشد")
    acc = accounts[0]
    slug = _shop_slug_from_name(name)
    return _shop_cfg_response(acc.get("username") or "", acc.get("_pw") or "", acc.get("account_product_id"), slug)


@app.get("/shop/ovpn/{token}/{name}")
def shop_ovpn(req: Request, token: str, name: str):
    """Profile fetched by OpenVPN Connect. The token is memory-only and cleared on logout."""
    _need_shop_host(req)
    row = _SHOP_CFG.get(token or "")
    if not row or row.get("exp", 0) < time.time() or not row.get("password"):
        raise HTTPException(404, "پیدا نشد")
    slug = _shop_slug_from_name(name)
    return _shop_cfg_response(row.get("username") or "", row.get("password") or "", row.get("pid"), slug)


@app.post("/shop/bye/{token}")
async def shop_bye(req: Request, token: str):
    _need_shop_host(req)
    if token and token == (req.session.get("shop_cfg_token") or ""):
        _shop_cfg_drop(token)
        req.session["shop_cfg_token"] = ""
        req.session["shop_accounts"] = []
    return {"ok": True}


@app.post("/shop/checkout")
async def shop_checkout(req: Request):
    _need_shop_host(req)
    if not _shop_csrf_ok(req):
        return JSONResponse({"ok": False, "error": "نشست منقضی شده. صفحه را تازه کنید."}, status_code=403)
    if not _shop_pay.allow(updateguard.client_ip(req)):
        return JSONResponse({"ok": False, "error": "درخواست پرداخت زیاد بود. چند دقیقه بعد دوباره تلاش کنید."}, status_code=429)
    if not orders.enabled() or not gateway.orders_ready():
        return JSONResponse({"ok": False, "error": "پرداخت الان بسته است. با پشتیبانی تماس بگیرید."}, status_code=503)
    try:
        body = await req.json()
    except Exception:
        body = {}
    lines = (body or {}).get("lines")
    if not isinstance(lines, list) or not lines:
        return JSONResponse({"ok": False, "error": "سبد خرید خالی است."}, status_code=400)
    cat = public_catalog()
    if not cat["methods"].get("card"):
        return JSONResponse({"ok": False, "error": "پرداخت کارت‌به‌کارت خاموش است."}, status_code=503)
    if not customer_cards():
        return JSONResponse({"ok": False, "error": "کارتی برای واریز تنظیم نشده. در ویراکارت یک کارت اضافه کنید."}, status_code=503)
    by_id = {int(p["id"]): p for p in cat["plans"]}
    accounts = {a["username"].lower(): a for a in _shop_accounts(req)}
    units = []
    seen_users = set()
    for line in lines:
        if not isinstance(line, dict):
            return JSONResponse({"ok": False, "error": "سفارش نامعتبر است."}, status_code=400)
        kind = str(line.get("kind") or "")
        try:
            pid = int(line.get("plan_id"))
            qty = int(line.get("qty") or 1)
        except (TypeError, ValueError):
            return JSONResponse({"ok": False, "error": "سفارش نامعتبر است."}, status_code=400)
        plan = by_id.get(pid)
        if not plan:
            return JSONResponse({"ok": False, "error": "این پلن برای فروش نیست."}, status_code=400)
        if kind == "new":
            if plan.get("kind") not in ("new", "both") or int(plan.get("price_toman") or 0) <= 0:
                return JSONResponse({"ok": False, "error": "این پلن فروشی نیست."}, status_code=400)
            if qty != 1:
                return JSONResponse({"ok": False, "error": "در هر فاکتور فقط یک اکانت ساخته می‌شود."}, status_code=400)
            units.append(("new", pid, ""))
        elif kind == "renew":
            username = login.norm(str(line.get("username") or ""))
            account = accounts.get(username.lower())
            owned = _renew_plan(cat["plans"], account or {})
            if not account or not owned or int(owned["id"]) != pid or username.lower() in seen_users:
                return JSONResponse({"ok": False, "error": "تمدید فقط برای اکانتی است که با رمز خودش وارد شده باشد."}, status_code=403)
            if qty != 1:
                return JSONResponse({"ok": False, "error": "هر اکانت در هر فاکتور یک بار تمدید می‌شود."}, status_code=400)
            seen_users.add(username.lower())
            units.append(("renew", pid, account["username"]))
        else:
            return JSONResponse({"ok": False, "error": "نوع سفارش نامعتبر است."}, status_code=400)
        if len(units) > 1:
            return JSONResponse({"ok": False, "error": "در هر فاکتور فقط یک اکانت جا می‌شود."}, status_code=400)
    email = str((body or {}).get("email") or "").strip().lower()
    if not re.fullmatch(r"[^@\s]{1,64}@[^@\s]{1,190}\.[^@\s]{2,24}", email) or len(email) > 254:
        return JSONResponse({"ok": False, "error": "ایمیل معتبر وارد کنید."}, status_code=400)
    coupon_code = str((body or {}).get("coupon_code") or "").strip()
    made = []
    try:
        for kind, pid, username in units:
            # Amount is chosen on the server. The browser cannot name a price or touch the wallet.
            plan = by_id[pid]
            amount = int(plan.get("renew_toman") or 0) if kind == "renew" else int(plan.get("price_toman") or 0)
            row = orders.create(kind, pid, username, "", pay_last4(amount), "card", amount, "viranet-web", coupon_code=coupon_code)
            orders.remember_email(row["id"], email)
            row = db.q("SELECT * FROM orders WHERE id=?", (row["id"],), one=True)
            made.append({"id": row["id"], "token": row["token"]})
            req.session["shop_orders"] = (_shop_order_keys(req) + made)[-30:]
            try:
                bot.notify_order(row)
            except Exception:
                pass
    except ValueError as e:
        return JSONResponse({"ok": False, "error": str(e), "partial": len(made)}, status_code=400)
    return {"ok": True, "orders": _shop_live_orders(req)}

@app.post("/shop/orders/cancel")
async def shop_cancel_order(req: Request):
    _need_shop_host(req)
    if not _shop_csrf_ok(req):
        return JSONResponse({"ok": False, "error": "\u0646\u0634\u0633\u062a \u0645\u0646\u0642\u0636\u06cc \u0634\u062f\u0647. \u0635\u0641\u062d\u0647 \u0631\u0627 \u062a\u0627\u0632\u0647 \u06a9\u0646\u06cc\u062f."}, status_code=403)
    try:
        body = await req.json()
    except Exception:
        body = {}
    try:
        oid = int((body or {}).get("id"))
    except (TypeError, ValueError):
        return JSONResponse({"ok": False, "error": "\u0641\u0627\u06a9\u062a\u0648\u0631 \u0646\u0627\u0645\u0639\u062a\u0628\u0631 \u0627\u0633\u062a."}, status_code=400)
    owned = None
    for item in _shop_order_keys(req):
        if int(item["id"]) == oid:
            owned = item
            break
    if not owned:
        return JSONResponse({"ok": False, "error": "\u0641\u0627\u06a9\u062a\u0648\u0631 \u067e\u06cc\u062f\u0627 \u0646\u0634\u062f."}, status_code=404)
    row = db.q("SELECT * FROM orders WHERE id=?", (oid,), one=True)
    if not row or not hmac.compare_digest(str(row.get("token") or ""), str(owned["token"])):
        return JSONResponse({"ok": False, "error": "\u0641\u0627\u06a9\u062a\u0648\u0631 \u067e\u06cc\u062f\u0627 \u0646\u0634\u062f."}, status_code=404)
    try:
        viracard_routes.settle_saved_payment(row)
        row = orders.refresh(db.q("SELECT * FROM orders WHERE id=?", (oid,), one=True))
    except Exception:
        log.warning("payment check before web cancel failed", exc_info=True)
    if row.get("status") != "pending":
        return JSONResponse({"ok": False, "error": "\u0627\u06cc\u0646 \u0641\u0627\u06a9\u062a\u0648\u0631 \u062f\u06cc\u06af\u0631 \u0642\u0627\u0628\u0644 \u0644\u063a\u0648 \u0646\u06cc\u0633\u062a."}, status_code=409)
    if not orders.cancel_unpaid(oid):
        return JSONResponse({"ok": False, "error": "این فاکتور دیگر قابل لغو نیست."}, status_code=409)
    try:
        bot.notify_rejected(row, "سفارش توسط مشتری لغو شد")
    except Exception:
        pass
    return {"ok": True, "orders": _shop_live_orders(req)}


def _receipt_kind(blob: bytes):
    if blob.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if blob.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if len(blob) > 12 and blob.startswith(b"RIFF") and blob[8:12] == b"WEBP":
        return "image/webp"
    return ""


_receipt_job = {}
_receipt_note = {}

def _start_receipt(oid, row, blob, mime):
    # Holds off auto-cancel while the photo is on its way to the admin.
    now = time.time()
    if not db.change("UPDATE orders SET receipt_started=? WHERE id=? AND status IN ('pending','review','processing') "
                     "AND COALESCE(receipt,0)=0 AND COALESCE(receipt_started,0)<?", (now, oid, now - 120)):
        return
    _receipt_job[oid] = "sending"
    threading.Thread(target=_deliver_receipt, args=(oid, row, blob, mime), daemon=True).start()

def _receipt_saved(oid):
    row = db.q("SELECT receipt FROM orders WHERE id=?", (oid,), one=True)
    return bool(row and row["receipt"])

def _deliver_receipt(oid, row, blob, mime):
    _receipt_job[oid] = "sending"
    try:
        ok, note = bot.notify_receipt(row, blob, mime)
        if not ok:
            if not _receipt_saved(oid):
                db.q("UPDATE orders SET receipt_started=0 WHERE id=? AND COALESCE(receipt,0)=0", (oid,))
                _receipt_job[oid] = "failed"
                _receipt_note[oid] = note or "ربات مدیر عکس را قبول نکرد."
            return
        orders._set(oid, receipt=1)
        _receipt_job[oid] = "sent"
        _receipt_note.pop(oid, None)
        fresh = db.q("SELECT * FROM orders WHERE id=?", (oid,), one=True)
        if fresh and fresh.get("status") == "review":
            orders.approve(oid)
        elif fresh and fresh.get("status") == "pending":
            viracard_routes.settle_saved_payment(fresh)
    except Exception as exc:
        log.warning("receipt delivery failed", exc_info=True)
        if not _receipt_saved(oid):
            _receipt_job[oid] = "failed"
            _receipt_note[oid] = str(exc)[:180]

@app.post("/shop/orders/receipt")
async def shop_receipt(req: Request):
    _need_shop_host(req)
    if not _shop_csrf_ok(req):
        return JSONResponse({"ok": False, "error": "نشست منقضی شده. صفحه را تازه کنید."}, status_code=403)
    if not bot.endpoints():
        return JSONResponse({"ok": False, "error": "ربات مدیر هنوز در اتصال تنظیم نشده است."}, status_code=503)
    form = await req.form()
    try:
        oid = int(form.get("id"))
    except (TypeError, ValueError):
        return JSONResponse({"ok": False, "error": "فاکتور نامعتبر است."}, status_code=400)
    owned = next((item for item in _shop_order_keys(req) if int(item["id"]) == oid), None)
    row = db.q("SELECT * FROM orders WHERE id=?", (oid,), one=True) if owned else None
    if not row or not hmac.compare_digest(str(row.get("token") or ""), str(owned["token"])):
        return JSONResponse({"ok": False, "error": "فاکتور پیدا نشد."}, status_code=404)
    if row.get("status") not in ("pending", "review", "processing"):
        return JSONResponse({"ok": False, "error": "برای این فاکتور دیگر نمی‌شود رسید فرستاد."}, status_code=409)
    upload = form.get("file")
    blob = await upload.read() if upload is not None and hasattr(upload, "read") else b""
    if not blob or len(blob) > 4_000_000:
        return JSONResponse({"ok": False, "error": "عکس رسید را انتخاب کنید. حداکثر ۴ مگابایت."}, status_code=400)
    mime = _receipt_kind(blob)
    if not mime:
        return JSONResponse({"ok": False, "error": "فقط عکس JPG، PNG یا WEBP قبول می‌شود."}, status_code=400)

    _start_receipt(oid, row, blob, mime)
    return {"ok": True, "waiting": True, "orders": _shop_live_orders(req)}

@app.get("/shop/orders/receipt-status")
def shop_receipt_status(req: Request, id: int):
    _need_shop_host(req)
    owned = next((item for item in _shop_order_keys(req) if int(item["id"]) == id), None)
    if not owned:
        return JSONResponse({"ok": False}, status_code=404)
    if _receipt_saved(id) or _receipt_job.get(id) == "sent":
        return {"ok": True, "state": "sent"}
    if _receipt_job.get(id) == "failed":
        return {"ok": True, "state": "failed", "error": _receipt_note.get(id) or "ربات مدیر عکس را قبول نکرد."}
    return {"ok": True, "state": "sending"}


@app.get("/shop/orders")
def shop_orders(req: Request):
    _need_shop_host(req)
    return {"ok": True, "orders": _shop_live_orders(req)}

@app.get("/health")
def health():
    return {"ok": True, "service": "viranet"}

@app.get("/robots.txt")
def robots():
    return PlainTextResponse("User-agent: *\nDisallow: /api\nDisallow: /download\n")

# ---------------------------------------------------------------- admin panel
def admin_ok(req):
    return req.session.get("admin") is True

def need(req):
    if not admin_ok(req):
        raise HTTPException(303, headers={"Location": "/admin/login"})

def pw_hash(p, salt):
    return hashlib.pbkdf2_hmac("sha256", p.encode(), salt.encode(), 200000).hex()

def ensure_csrf(req):
    tok = req.session.get("csrf")
    if not tok:
        tok = secrets.token_urlsafe(32)
        req.session["csrf"] = tok
    return tok

def render(req, name, **kw):
    # Do not call updater.status() here. It opens GitHub when the cache is cold, and the
    # value was not shown on these pages. /admin/about checks on purpose.
    # The session pill is only on signed pages. Login must not wait on the gateway.
    panel = _panel_view() if admin_ok(req) else {"session": "", "fa": "", "cls": ""}
    wallet = _balance_snapshot() if admin_ok(req) else None
    shown = _page_sale_rev.get()
    if shown is None:
        shown = _sale_rev() if admin_ok(req) else ""
    return T.TemplateResponse(req, name, {"s": view_settings(), "msg": req.query_params.get("msg"),
                                          "csrf": ensure_csrf(req), "banks": IRAN_BANKS,
                                          "panel_fa": panel["fa"], "panel_cls": panel["cls"],
                                          "wallet": wallet, "sale_rev": shown, **kw})

@app.get("/admin/login", response_class=HTMLResponse)
def login_page(req: Request):
    return render(req, "login.html", first=not db.get("_admin_user"))

@app.post("/admin/login")
def login_post(req: Request, username: str = Form(...), password: str = Form(...)):
    ip = updateguard.client_ip(req)
    ukey = "u:" + (username or "")[:80]
    retry = _admin_fail.blocked("ip:" + ip) or _admin_fail.blocked(ukey)
    if retry:
        return redir("/admin/login", "تلاش‌های ناموفق زیاد بود. چند دقیقه بعد دوباره امتحان کنید.")
    au = db.get("_admin_user")
    if not au:  # first run: create admin, only from the server itself (SSH tunnel), never via the public proxy
        peer = req.client.host if req.client else ""
        if peer not in ("127.0.0.1", "::1", "testclient") or req.headers.get("x-forwarded-for"):
            return redir("/admin/login", "حساب مدیر هنوز ساخته نشده؛ از روی خود سرور بسازید")
        if len(password) < 8:
            return redir("/admin/login", "رمز حداقل ۸ کاراکتر")
        salt = secrets.token_hex(16); db.put("_admin_user", username); db.put("_admin_salt", salt)
        db.put("_admin_hash", pw_hash(password, salt))
    elif not (username == au and hmac.compare_digest(pw_hash(password, db.get("_admin_salt")), db.get("_admin_hash"))):
        _admin_fail.fail("ip:" + ip)
        _admin_fail.fail(ukey)
        return redir("/admin/login", "اطلاعات ورود اشتباه است")
    # New session id material: drop anything planted before the password check.
    req.session.clear()
    req.session["admin"] = True
    req.session["csrf"] = secrets.token_urlsafe(32)
    return RedirectResponse("/admin", 303)

@app.post("/admin/logout")
def logout(req: Request):
    req.session.clear(); return RedirectResponse("/admin/login", 303)

def _order_rows(rows):
    out = []
    for o in rows:
        d = dict(o)
        exp = ""
        try:
            raw = json.loads(d.get("result") or "{}")
            if isinstance(raw, dict):
                exp = raw.get("expire_at_jalali") or raw.get("expire_at") or ""
        except Exception:
            exp = ""
        d["expire"] = exp or "—"
        d["payable"] = viracard.format_payable(d)
        # Add Shamsi and Gregorian display strings
        created = d.get("created") or 0
        try:
            d["shamsi"] = _jalali(created) or "—"
            from . import jalali
            d["created_str"] = jalali.to_gregorian(float(created)) if created else "—"
        except Exception:
            d["shamsi"] = "—"
            d["created_str"] = "—"
        d.pop("result", None)
        d.pop("token", None)
        out.append(d)
    return out

@app.get("/admin", response_class=HTMLResponse)
def dash(req: Request):
    need(req)
    shop, shop_error = _load_shop()
    o = db.q("SELECT * FROM orders ORDER BY id DESC LIMIT 30")
    brief = _ops_bundle(limit=8)
    return render(req, "desk.html", shop=shop, shop_error=shop_error, orders=_order_rows(o), fa=orders.STATUS_FA,
                  sales_on=orders.enabled(), brief=brief, ops=_ops_rows(brief))

_shop_cache = {"t": 0.0, "shop": None, "err": None}
_panel_cache = {"t": 0.0, "view": None}
_balance_cache = {"t": 0.0, "ok": False, "balance_toman": None, "updated_at": None,
                  "low": False, "error": "", "stale": False}
_BALANCE_TTL = 30
_FA_NUM = str.maketrans("0123456789,", "۰۱۲۳۴۵۶۷۸۹٬")
_SESSION_FA = {
    "ok": "نشست فعال",
    "logged_out": "نشست خارج‌شده",
    "wrong_credentials": "رمز پنل نادرست",
    "captcha_failed": "کپچا ناموفق",
    "unknown": "نشست نامعلوم",
}
_OP_STATUS_FA = {
    "success": "موفق", "failed": "ناموفق", "pending": "در حال انجام",
    "needs_review": "نیاز به بررسی", "resolved": "بررسی‌شده",
}
_OP_KIND_FA = {"create": "ساخت", "renew": "تمدید"}

def _panel_view():
    now = time.monotonic()
    if _panel_cache["view"] and now - _panel_cache["t"] < 20:
        return _panel_cache["view"]
    view = {"session": "", "fa": "درگاه قطع", "cls": "bad"}
    try:
        if gateway.url() and gateway.token():
            body = gateway.health()
            if isinstance(body, dict) and body.get("ok"):
                sess = str(body.get("session") or "unknown")
                # Same colours as NV Panel: only a rejected login or captcha is red.
                # logged_out and unknown stay amber. A dead gateway stays red.
                if sess == "ok":
                    cls = "done"
                elif sess in ("wrong_credentials", "captcha_failed"):
                    cls = "bad"
                else:
                    cls = "mid"
                view = {"session": sess, "fa": _SESSION_FA.get(sess, "نشست نامعلوم"), "cls": cls}
                if not _balance_cache["t"] and body.get("balance_toman") is not None:
                    try:
                        _balance_cache.update(t=now, ok=True, balance_toman=int(body["balance_toman"]),
                                              updated_at=None, low=False, error="", stale=False)
                    except (TypeError, ValueError):
                        pass
    except Exception:
        pass
    _panel_cache.update(t=now, view=view)
    return view

def _toman_fa(n):
    if n is None:
        return "—"
    try:
        return f"{int(n):,}".translate(_FA_NUM)
    except (TypeError, ValueError):
        return "—"

def _clock_fa(ts):
    if not ts:
        return ""
    try:
        from datetime import datetime
        from zoneinfo import ZoneInfo
        wall = datetime.fromtimestamp(float(ts), ZoneInfo("Asia/Tehran"))
        return wall.strftime("%H:%M").translate(_FA_NUM)
    except (TypeError, ValueError, OSError):
        return ""

def _balance_payload():
    return {
        "ok": _balance_cache["balance_toman"] is not None or not _balance_cache["error"],
        "balance_toman": _balance_cache["balance_toman"],
        "balance_fa": _toman_fa(_balance_cache["balance_toman"]),
        "unit": "تومان",
        "updated_at": _balance_cache["updated_at"],
        "updated_fa": _clock_fa(_balance_cache["updated_at"]),
        "low": bool(_balance_cache["low"]),
        "stale": bool(_balance_cache["stale"]),
        "error": _balance_cache["error"],
    }

def _invalidate_balance():
    _balance_cache["t"] = 0.0

def _balance_snapshot(force=False):
    now = time.monotonic()
    if not force and _balance_cache["t"] and now - _balance_cache["t"] < _BALANCE_TTL:
        return _balance_payload()
    if not gateway.url() or not gateway.token():
        _balance_cache.update(t=now, ok=False, error="اتصال درگاه تنظیم نشده",
                              stale=_balance_cache["balance_toman"] is not None)
        return _balance_payload()
    try:
        body = gateway.balance()
        if isinstance(body, dict) and body.get("ok") and body.get("balance_toman") is not None:
            amt = int(body["balance_toman"])
            _balance_cache.update(
                t=now, ok=True, balance_toman=amt,
                updated_at=float(body.get("updated_at") or time.time()),
                low=amt < 200000, error="", stale=False,
            )
            return _balance_payload()
        err = (body.get("error_fa") or body.get("error") or "درگاه پاسخ نداد") if isinstance(body, dict) else "درگاه پاسخ نداد"
    except Exception:
        err = "درگاه پاسخ نداد"
    _balance_cache.update(t=now, ok=False, error=str(err), stale=_balance_cache["balance_toman"] is not None)
    return _balance_payload()

@app.get("/admin/api/balance")
def admin_api_balance(req: Request, refresh: int = 0):
    need(req)
    return _balance_snapshot(force=bool(refresh))

@app.get("/admin/coupons", response_class=HTMLResponse)
def admin_coupons_page(req: Request, edit: int = 0):
    need(req)
    from . import jalali
    rows = coupons.list_coupons()
    for r in rows:
        exp = float(r.get("expires_at") or 0)
        r["expires_fa"] = jalali.to_shamsi(exp) if exp > 0 else ""
    editing = coupons.get_coupon(edit) if edit else None
    plans = db.q("SELECT id, title FROM plans ORDER BY sort, id")
    return render(req, "coupons.html", coupons=rows, edit=editing, plans=plans)

@app.post("/admin/coupons/save")
def admin_coupons_save(
    req: Request,
    csrf: str = Form(""),
    cid: str = Form(""),
    code: str = Form(...),
    kind: str = Form("percent"),
    value: int = Form(...),
    max_uses: int = Form(0),
    expire_days: int = Form(0),
    order_kind: str = Form(""),
    plan_id: int = Form(0),
    note: str = Form(""),
    enabled: str = Form(""),
):
    need_csrf(req, csrf)
    edit_id = int(cid) if str(cid).strip().isdigit() else None
    exp_at = 0.0
    if int(expire_days or 0) > 0:
        exp_at = time.time() + int(expire_days) * 86400
    elif edit_id:
        old = coupons.get_coupon(edit_id)
        if old:
            exp_at = float(old.get("expires_at") or 0)
    try:
        coupons.save_coupon(
            code=code, kind=kind, value=value, max_uses=max_uses,
            expires_at=exp_at, plan_id=plan_id, order_kind=order_kind,
            enabled=1 if enabled else 0, note=note, cid=edit_id,
        )
        return redir("/admin/coupons", "کد تخفیف ذخیره شد")
    except ValueError as e:
        return redir("/admin/coupons", str(e))

@app.post("/admin/coupons/{cid}/toggle")
def admin_coupons_toggle(req: Request, cid: int, csrf: str = Form("")):
    need_csrf(req, csrf)
    coupons.toggle_coupon(cid)
    return redir("/admin/coupons", "وضعیت کد تخفیف تغییر کرد")

@app.post("/admin/coupons/{cid}/delete")
def admin_coupons_delete(req: Request, cid: int, csrf: str = Form("")):
    need_csrf(req, csrf)
    coupons.delete_coupon(cid)
    return redir("/admin/coupons", "کد تخفیف حذف شد")


_OP_PARAM_KEYS = ("username", "product_id", "product")
_OP_RESULT_KEYS = ("username", "order_id", "service_id", "expire_at", "expire_at_jalali", "order_status")

def _ops_bundle(status="", limit=30):
    empty = {"ops": [], "counts": {}, "error": "درگاه پاسخ نداد.", "balance_toman": None,
             "balance_at": None, "login_blocked": False}
    if not gateway.url() or not gateway.token():
        empty["error"] = "اتصال درگاه تنظیم نشده."
        return empty
    try:
        body = gateway.ops(status or None, limit)
    except Exception:
        return empty
    if not isinstance(body, dict) or not body.get("ok"):
        empty["error"] = _manual_text(body) or "فهرست عملیات نیامد."
        return empty
    body["error"] = ""
    return body

def _ops_rows(body):
    rows = []
    for o in (body or {}).get("ops") or []:
        if not isinstance(o, dict):
            continue
        params = o.get("params") if isinstance(o.get("params"), dict) else {}
        result = o.get("result") if isinstance(o.get("result"), dict) else {}
        item = dict(o)
        item["when"] = _jalali(o.get("created_at"))
        item["kind_fa"] = _OP_KIND_FA.get(o.get("kind"), o.get("kind") or "")
        item["status_fa"] = _OP_STATUS_FA.get(o.get("status"), o.get("status") or "")
        item["params"] = {k: params.get(k) for k in _OP_PARAM_KEYS if params.get(k) not in (None, "")}
        item["result_lines"] = [(k, result.get(k)) for k in _OP_RESULT_KEYS if result.get(k) not in (None, "")]
        item["stage"] = o.get("stage") or ""
        item["note"] = o.get("resolved_note") or ""
        item["can_recheck"] = bool(o.get("can_recheck")) and o.get("status") == "needs_review"
        rows.append(item)
    return rows

def _tool_text(body):
    extra = {
        "not_found": "این نام کاربری در پنل پیدا نشد.",
        "ambiguous": "بیش از یک سرویس با این نام پیدا شد.",
        "username_required": "نام کاربری را بنویسید.",
        "captcha_rejected": "کپچا پذیرفته نشد.",
        "timeout": "پنل در زمان مقرر پاسخ نداد.",
        "recheck_failed": "بررسی دوباره ممکن نشد.",
        "nothing_to_recheck": "این مورد سفارش قابل بررسی ندارد.",
    }
    if not isinstance(body, dict):
        return "پاسخ درگاه نامفهوم بود."
    code = str(body.get("code") or "")
    return extra.get(code) or _manual_text(body) or str(body.get("error") or "")

@app.get("/admin/ops", response_class=HTMLResponse)
def ops_page(req: Request):
    need(req)
    status = str(req.query_params.get("status") or "")
    if status not in ("", "needs_review", "failed", "success", "pending", "resolved"):
        status = ""
    brief = _ops_bundle(status, 80)
    return render(req, "ops.html", brief=brief, ops=_ops_rows(brief), filt=status)

@app.post("/admin/ops/{op_id}/recheck")
async def ops_recheck(req: Request, op_id: int):
    need(req)
    form = await req.form()
    back = str(form.get("back") or "")
    if back not in ("needs_review", "failed", "success", "pending", "resolved"):
        back = ""
    dest = "/admin/ops" + (("?status=" + quote(back)) if back else "")
    _panel_cache["t"] = 0
    try:
        body = gateway.recheck(op_id)
    except Exception:
        return redir(dest, "درگاه پاسخ نداد.")
    if isinstance(body, dict) and body.get("ok"):
        state = str(body.get("order_status") or "نامعلوم")
        if body.get("status") == "success":
            return redir(dest, "سفارش «" + state + "» است و عملیات موفق شد.")
        return redir(dest, "سفارش هنوز «" + state + "» است. چیزی دوباره خریده نشد.")
    return redir(dest, _tool_text(body) or "بررسی دوباره انجام نشد.")

@app.get("/admin/tools", response_class=HTMLResponse)
def tools_page(req: Request):
    need(req)
    has_captcha = False
    try:
        code, _ = gateway.captcha_image()
        has_captcha = code == 200
    except Exception:
        has_captcha = False
    return render(req, "tools.html", has_captcha=has_captcha)

@app.get("/admin/tools/captcha.jpg")
def tools_captcha(req: Request):
    need(req)
    try:
        code, content = gateway.captcha_image()
    except Exception:
        raise HTTPException(404)
    if code != 200 or not content:
        raise HTTPException(404)
    return Response(content, media_type="image/jpeg", headers={"Cache-Control": "no-store"})

@app.post("/admin/tools")
async def tools_post(req: Request):
    need(req)
    form = await req.form()
    action = str(form.get("do") or "")
    _panel_cache["t"] = 0
    try:
        if action == "lookup":
            user = str(form.get("username") or "").strip()
            if not re.fullmatch(login.USER_RE, user):
                return redir("/admin/tools", "نام کاربری نامعتبر است.")
            body = gateway.panel_tool("lookup", {"username": user})
            if isinstance(body, dict) and body.get("ok"):
                bits = [body.get("username") or user, body.get("product") or "", body.get("status") or ""]
                if body.get("service_id"):
                    bits.append("سرویس " + str(body.get("service_id")))
                exp_raw = body.get("expire_at") or ""
                exp_shamsi = "—"
                if exp_raw:
                    try:
                        from datetime import datetime
                        dt = datetime.fromisoformat(str(exp_raw).replace("Z", "+00:00"))
                        ts = dt.timestamp()
                        exp_shamsi = _jalali(ts) or str(exp_raw)
                    except Exception:
                        exp_shamsi = str(exp_raw)
                bits.append("انقضا " + exp_shamsi)
                return redir("/admin/tools", "پیدا شد: " + " — ".join(str(x) for x in bits if x))
        elif action == "test":
            body = gateway.panel_tool("test")
            if isinstance(body, dict) and "session" in body:
                word = _SESSION_FA.get(str(body.get("session") or ""), "نشست نامعلوم")
                if body.get("ok"):
                    return redir("/admin/tools", "ورود برقرار است. نشست: " + word)
                return redir("/admin/tools", "ورود برقرار نیست. نشست: " + word)
        elif action == "login":
            body = gateway.panel_tool("login")
            if isinstance(body, dict) and body.get("ok"):
                word = _SESSION_FA.get(str(body.get("session") or ""), "نشست نامعلوم")
                if body.get("session") == "ok":
                    return redir("/admin/tools", "ورود دوباره انجام شد. نشست: " + word)
                return redir("/admin/tools", "ورود دوباره نشست را فعال نکرد. نشست: " + word)
        elif action == "balance":
            body = gateway.panel_tool("balance")
            if isinstance(body, dict) and body.get("ok"):
                bal = body.get("balance_toman")
                shown = f"{int(bal):,}" if isinstance(bal, (int, float)) else "نامعلوم"
                return redir("/admin/tools", "موجودی کیف‌پول: " + shown + " تومان")
        elif action == "captcha_load":
            body = gateway.panel_tool("captcha_load", wait=70)
            if isinstance(body, dict) and body.get("ok"):
                return redir("/admin/tools", "کپچا آماده است. کد را بنویسید.")
        elif action == "captcha_submit":
            code = str(form.get("code") or "").strip()
            if not code:
                return redir("/admin/tools", "کد کپچا را بنویسید.")
            body = gateway.panel_tool("captcha_submit", {"code": code}, wait=70)
            if isinstance(body, dict) and body.get("ok"):
                return redir("/admin/tools", "ورود با کپچا انجام شد.")
        else:
            return redir("/admin/tools", "درخواست نامعتبر است.")
    except Exception:
        return redir("/admin/tools", "درگاه پاسخ نداد.")
    return redir("/admin/tools", _tool_text(body) or "انجام نشد.")

def _load_shop_now():
    if not gateway.orders_ready():
        return None, "توکن سفارش روی این سرور نیست. بدون آن قیمت ذخیره نمی‌شود."
    try:
        body = gateway.shop()
    except Exception:
        return None, "درگاه پاسخ نداد."
    if body.get("_http", 500) >= 400 or not body.get("ok", True):
        return None, body.get("error_fa") or body.get("error") or "درگاه قیمت‌ها را نداد."
    return body, ""

def _load_shop(force=False):
    """Desk reads are cached briefly so a refresh does not wait on the gateway again."""
    now = time.monotonic()
    ttl = 3 if _shop_cache["err"] else 15
    if not force and _shop_cache["err"] is not None and now - _shop_cache["t"] < ttl:
        shop = _shop_cache["shop"]
        return (json.loads(json.dumps(shop)) if isinstance(shop, dict) else None), _shop_cache["err"]
    shop, err = _load_shop_now()
    _shop_cache.update(t=now, shop=shop, err=err)
    return (json.loads(json.dumps(shop)) if isinstance(shop, dict) else None), err

def _invalidate_shop():
    _shop_cache.update(t=0.0, shop=None, err=None)

@app.post("/admin/sales")
def sales_switch(req: Request, on: str = Form("0")):
    need(req)
    db.put("orders_enabled", "1" if on == "1" else "0")
    return redir("/admin", "خرید و تمدید روشن شد" if on == "1" else "خرید و تمدید خاموش شد")

@app.post("/admin/shop")
async def shop_save(req: Request):
    need(req)
    form = await req.form()
    rows = []
    ids = form.getlist("product_id")
    titles = form.getlist("title")
    sells = form.getlist("sell_toman")
    renews = form.getlist("renew_toman")
    kinds = form.getlist("kind")
    enabled = set(form.getlist("on"))
    for i, pid in enumerate(ids):
        pid = str(pid).strip()
        if not pid:
            continue
        rows.append({
            "product_id": pid,
            "title": titles[i] if i < len(titles) else "",
            "sell_toman": sells[i] if i < len(sells) else 0,
            "renew_toman": renews[i] if i < len(renews) else 0,
            "kind": kinds[i] if i < len(kinds) else "both",
            "enabled": pid in enabled,
        })
    add = str(form.get("add_product_id") or "").strip()
    if add:
        rows.append({
            "product_id": add,
            "title": form.get("add_title") or "",
            "sell_toman": form.get("add_sell") or 0,
            "renew_toman": form.get("add_renew") or 0,
            "kind": form.get("add_kind") or "both",
            "enabled": True,
        })
    current = {}
    if gateway.orders_ready():
        try:
            current = gateway.shop()
        except Exception:
            current = {}
    methods = current.get("methods") if isinstance(current.get("methods"), dict) else {}
    # Buyer cards live in ViraCard. This price form must not write or wipe the old gateway list.
    cards = [c for c in (current.get("cards") or []) if isinstance(c, dict)]
    payload = {
        "offers": rows,
        "methods": {
            "card": "method_card" in form,
            "bale": bool(methods.get("bale")),
            "bank": bool(methods.get("bank")),
        },
        "cards": cards,
    }
    try:
        saved = gateway.save_shop(payload)
    except Exception:
        return redir("/admin", "درگاه پاسخ نداد")
    if saved.get("_http", 500) >= 400 or saved.get("ok") is False:
        text = saved.get("error_fa") or saved.get("error") or "ذخیره نشد"
        return redir("/admin", str(text)[:180])
    return redir("/admin", "قیمت‌ها ذخیره شد")

def _commit_shop(shop):
    cards = []
    for card in shop.get("cards") or []:
        if str(card.get("number") or "").strip():
            cards.append({"number": card.get("number"), "holder": card.get("holder") or "", "bank": card.get("bank") or ""})
    try:
        saved = gateway.save_shop({
            "offers": shop.get("offers") or [],
            "methods": shop.get("methods") or {},
            "cards": cards,
        })
    except Exception:
        return None, "درگاه پاسخ نداد"
    if saved.get("_http", 500) >= 400 or saved.get("ok") is False:
        return None, saved.get("error_fa") or saved.get("error") or "ذخیره نشد"
    _invalidate_shop()
    return saved, ""

def _api_fail(msg, code=400):
    return JSONResponse({"ok": False, "error": msg}, status_code=code)

def _note_manual_finished(op_id, result):
    """Remember a manual create/renew once, when it is no longer pending.

    Accepting the operation is not enough: other admin pages must not reload
    until the result exists. A later read of the same finished op does not bump again.
    """
    if not isinstance(result, dict):
        return
    status = str(result.get("status") or "")
    if not status or status == "pending":
        return
    try:
        key = str(int(op_id))
    except (TypeError, ValueError):
        return
    # One lock covers the read and both writes. Sync admin routes run on
    # different threads, and two finished ops must not drop each other's id.
    with db._lock:
        seen = db.get("manual_sale_done") or []
        if isinstance(seen, str):
            seen = [seen] if seen else []
        if not isinstance(seen, list):
            seen = []
        seen = [str(item) for item in seen]
        if key in seen:
            return
        seen.append(key)
        db.put("manual_sale_done", seen[-200:])
        db.put("manual_sale_n", int(db.get("manual_sale_n") or 0) + 1)
    # This page shows the finished operation, so its marker may include this one
    # step. Leave the order part as it was when the page started loading.
    current = _page_sale_rev.get()
    if isinstance(current, str) and current.count(":") == 2:
        head, _, tail = current.rpartition(":")
        try:
            _page_sale_rev.set(head + ":" + str(int(tail) + 1))
        except ValueError:
            pass

def _sale_rev():
    """Local marker for the newest shop order or manual sale. No gateway call."""
    row = db.q("SELECT MAX(id) AS id, MAX(updated) AS updated FROM orders", one=True) or {}
    try:
        oid = int(row.get("id") or 0)
    except (TypeError, ValueError):
        oid = 0
    try:
        updated = float(row.get("updated") or 0)
    except (TypeError, ValueError):
        updated = 0.0
    try:
        manual = int(db.get("manual_sale_n") or 0)
    except (TypeError, ValueError):
        manual = 0
    return "%d:%.6f:%d" % (oid, updated, manual)

@app.get("/admin/api/sale-rev")
def api_sale_rev(req: Request):
    need(req)
    return {"rev": _sale_rev()}

@app.post("/admin/api/sales")
async def api_sales(req: Request):
    need(req)
    body = await req.json()
    db.put("orders_enabled", "1" if body.get("on") else "0")
    return {"ok": True, "on": orders.enabled()}

@app.post("/admin/api/offer")
async def api_offer(req: Request):
    need(req)
    body = await req.json()
    shop, err = _load_shop()
    if err:
        return _api_fail(err, 502)
    pid = str(body.get("product_id") or "").strip()
    row = next((r for r in shop.get("offers") or [] if str(r.get("product_id")) == pid), None)
    if row is None:
        return _api_fail("این پلن پیدا نشد", 404)
    if "title" in body:
        row["title"] = str(body["title"])[:80]
    if "kind" in body:
        row["kind"] = str(body["kind"])
    if "sell_toman" in body:
        row["sell_toman"] = body["sell_toman"]
    if "renew_toman" in body:
        row["renew_toman"] = body["renew_toman"]
    if "enabled" in body:
        row["enabled"] = bool(body["enabled"])
    saved, err = _commit_shop(shop)
    if err:
        return _api_fail(err, 502)
    return {"ok": True, "offer": next(r for r in saved["offers"] if str(r["product_id"]) == pid)}

@app.post("/admin/api/offer/new")
async def api_offer_new(req: Request):
    need(req)
    body = await req.json()
    shop, err = _load_shop()
    if err:
        return _api_fail(err, 502)
    pid = str(body.get("product_id") or "").strip()
    if not pid:
        return _api_fail("شناسه محصول را بنویسید")
    if any(str(r.get("product_id")) == pid for r in shop.get("offers") or []):
        return _api_fail("این شناسه قبلاً هست")
    shop.setdefault("offers", []).append({
        "product_id": pid,
        "title": str(body.get("title") or "")[:80],
        "sell_toman": body.get("sell_toman") or 0,
        "renew_toman": body.get("renew_toman") or 0,
        "kind": str(body.get("kind") or "both"),
        "enabled": True,
    })
    saved, err = _commit_shop(shop)
    if err:
        return _api_fail(err, 502)
    return {"ok": True, "offer": next(r for r in saved["offers"] if str(r["product_id"]) == pid)}

@app.post("/admin/api/method")
async def api_method(req: Request):
    need(req)
    body = await req.json()
    shop, err = _load_shop()
    if err:
        return _api_fail(err, 502)
    methods = shop.get("methods") if isinstance(shop.get("methods"), dict) else {}
    methods["card"] = bool(body.get("card"))
    shop["methods"] = methods
    saved, err = _commit_shop(shop)
    if err:
        return _api_fail(err, 502)
    return {"ok": True, "card": bool(saved["methods"].get("card"))}

@app.post("/admin/api/offer/delete")
async def api_offer_delete(req: Request):
    need(req)
    body = await req.json()
    shop, err = _load_shop()
    if err:
        return _api_fail(err, 502)
    pid = str(body.get("product_id") or "").strip()
    offers = [r for r in (shop.get("offers") or []) if str(r.get("product_id")) != pid]
    if len(offers) == len(shop.get("offers") or []):
        return _api_fail("این پلن پیدا نشد", 404)
    shop["offers"] = offers
    saved, err = _commit_shop(shop)
    if err:
        return _api_fail(err, 502)
    return {"ok": True}

_USER_FIELDS = ("service_id", "username", "product", "status", "expired", "expire_at",
               "remaining_days", "created_at", "email")

def _remaining_from_expire(expire_at, remaining_days=None):
    """Prefer panel remaining_days; otherwise count whole days until expire_at."""
    if remaining_days is not None and remaining_days != "":
        try:
            return int(round(float(remaining_days)))
        except (TypeError, ValueError):
            pass
    raw = str(expire_at or "").strip()
    if not raw:
        return None
    try:
        from datetime import datetime
        from zoneinfo import ZoneInfo
        import jdatetime
        head = raw[:4]
        if head.isdigit() and 1300 <= int(head) <= 1499:
            parts = [x for x in re.split(r"\D+", raw) if x]
            y, m, d = int(parts[0]), int(parts[1]), int(parts[2])
            end = jdatetime.date(y, m, d).togregorian()
        else:
            dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            if dt.tzinfo is not None:
                dt = dt.astimezone(ZoneInfo("Asia/Tehran"))
            end = dt.date()
        today = datetime.now(ZoneInfo("Asia/Tehran")).date()
        return (end - today).days
    except Exception:
        return None

def _public_users(rows):
    out = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        item = {k: row.get(k) for k in _USER_FIELDS}
        item["remaining_days"] = _remaining_from_expire(row.get("expire_at"), row.get("remaining_days"))
        out.append(item)
    return out

@app.get("/admin/cards", response_class=HTMLResponse)
def cards_page(req: Request):
    need(req)
    from . import jalali, viracard
    shop, shop_error = _load_shop()
    viracard.ensure_tables()
    events = db.q("SELECT event_id, kind, payload, created FROM viracard_events ORDER BY created DESC LIMIT 30")
    for event in events:
        event["shamsi"] = jalali.to_shamsi(event.get("created") or 0)
        event["when"] = jalali.to_gregorian(event.get("created") or 0)
        event["payload_short"] = str(event.get("payload") or "")[:300]
    shown = req.session.pop("viracard_token_once", "") or ""
    dest_json, dest_svg = _viracard_destination(req)
    return render(req, "cards.html", shop=shop, shop_error=shop_error,
                  cards=viracard.list_cards(), events=events,
                  hook_url=_viracard_hook_url(req),
                  token_set=bool(str(db.get("viracard_token") or "").strip()),
                  fresh_token=shown,
                  dest_json=dest_json, dest_svg=dest_svg,
                  sms=_sms_panel(req),
                  unique_on=str(db.get("viracard_unique_amount") or "").strip().lower() in ("1", "true", "yes", "on"))

def _viracard_hook_url(req):
    base = str(db.get("backend_public_url") or "").strip().rstrip("/")
    if base.startswith("https://") and "example." not in base:
        return base + "/api/viracard/hook"
    host = (req.headers.get("host") or "").split(":")[0].strip()
    return ("https://" + host + "/api/viracard/hook") if host else ""

def _viracard_destination(req):
    """JSON the ViraPay phone accepts as a destination QR. Empty until a token exists."""
    token = str(db.get("viracard_token") or "").strip()
    api = _viracard_hook_url(req)
    if len(token) < 16 or any(ch.isspace() for ch in token) or not api.startswith("https://"):
        return "", ""
    store = str(db.get("viracard_store") or "").strip()
    if not re.fullmatch(r"[A-Z0-9]{2,8}", store):
        store = "VNET"
        db.put("viracard_store", store)
    secret = str(db.get("viracard_sms_secret") or "").strip()
    if not re.fullmatch(r"[A-Z2-7]{52}", secret):
        alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"
        secret = "".join(secrets.choice(alphabet) for _ in range(52))
        db.put("viracard_sms_secret", secret)
    payload = {
        "v": 1,
        "t": "viracard-dest",
        "kind": "wc",
        "store": store,
        "secret": secret,
        "mac_len": 8,
        "name": "ویرانت",
        "api": api,
        "token": token,
    }
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    if len(raw.encode("utf-8")) > 600:
        payload.pop("name", None)
        raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    if len(raw.encode("utf-8")) > 600:
        return "", ""
    return raw, _qr_svg(raw)

def _qr_svg(text):
    from .qrcodegen import QrCode
    qr = QrCode.encode_text(text, QrCode.Ecc.MEDIUM)
    border, scale = 2, 4
    n = qr.get_size()
    dim = (n + border * 2) * scale
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {dim} {dim}" width="232" height="232" role="img" aria-label="کد QR مقصد">',
        f'<rect width="{dim}" height="{dim}" fill="#fff"/>',
    ]
    for y in range(n):
        for x in range(n):
            if qr.get_module(x, y):
                parts.append(
                    f'<rect x="{(x + border) * scale}" y="{(y + border) * scale}" width="{scale}" height="{scale}" fill="#111"/>'
                )
    parts.append("</svg>")
    return "".join(parts)

@app.post("/admin/cards/token")
async def cards_token(req: Request):
    need(req)
    token = secrets.token_urlsafe(32)
    db.put("viracard_token", token)
    req.session["viracard_token_once"] = token
    return redir("/admin/cards", "توکن ساخته شد. همین یک بار آن را کپی کنید.")

_SMS_PROVIDERS = (
    ("faraz", "فراز اس‌ام‌اس"),
    ("ippanel_edge", "آی‌پی‌پنل"),
    ("kavenegar", "کاوه‌نگار"),
    ("smsir", "اس‌ام‌اس‌آی‌آر"),
    ("ghasedak", "قاصدک"),
    ("payamresan", "پیام‌رسان"),
    ("asanak", "آسانک"),
    ("generic_webhook", "انتقال به نشانی"),
)

def _sms_panel(req):
    key = str(db.get("sms_hook_key") or "").strip()
    if not key:
        key = secrets.token_urlsafe(18)
        db.put("sms_hook_key", key)
    base = _viracard_hook_url(req).replace("/api/viracard/hook", "")
    provider = str(db.get("sms_provider") or "faraz")
    if provider not in {item[0] for item in _SMS_PROVIDERS}:
        provider = "faraz"
    return {
        "on": str(db.get("sms_panel_on") or "") == "1",
        "provider": provider,
        "providers": _SMS_PROVIDERS,
        "lines": str(db.get("sms_lines") or ""),
        "sender": str(db.get("sms_sender_mobile") or ""),
        "key_set": bool(str(db.get("sms_api_key") or "").strip()),
        "url": (base + "/api/viracard/sms-in/" + key) if base.startswith("https://") else "",
    }

@app.post("/admin/cards/sms")
async def cards_sms(req: Request):
    need(req)
    form = await req.form()
    db.put("sms_panel_on", "1" if form.get("sms_panel_on") == "1" else "0")
    provider = str(form.get("sms_provider") or "faraz")
    if provider not in {item[0] for item in _SMS_PROVIDERS}:
        provider = "faraz"
    db.put("sms_provider", provider)
    db.put("sms_lines", str(form.get("sms_lines") or "").strip()[:80])
    db.put("sms_sender_mobile", "".join(ch for ch in str(form.get("sms_sender_mobile") or "") if ch.isdigit())[:15])
    secret = str(form.get("sms_api_key") or "").strip()
    if secret:
        db.put("sms_api_key", secret[:200])
    return redir("/admin/cards", "تنظیم پنل پیامکی ذخیره شد")

@app.post("/admin/cards/unique")
async def cards_unique(req: Request):
    need(req)
    form = await req.form()
    on = form.get("unique_amount") == "1"
    db.put("viracard_unique_amount", "1" if on else "0")
    db.put("viracard_unique_direction", "subtract")
    return redir("/admin/cards", "مبلغ یکتا روشن شد" if on else "مبلغ یکتا خاموش شد")

@app.post("/admin/cards/add")
async def cards_add(req: Request):
    need(req)
    from . import viracard
    form = await req.form()
    try:
        viracard.save_card(
            number=str(form.get("number") or ""),
            holder=str(form.get("holder") or "")[:80],
            bank=str(form.get("bank") or "")[:80],
            account=form.get("account"),
            account_number=form.get("account_number"),
            iban=form.get("iban"),
            sms_sender=str(form.get("sms_sender") or "")[:40],
            sms_sample=str(form.get("sms_sample") or "")[:500],
        )
    except ValueError as e:
        return redir("/admin/cards", str(e))
    except Exception:
        return redir("/admin/cards", "کارت ذخیره نشد")
    return redir("/admin/cards", "کارت اضافه شد")

@app.post("/admin/cards/{cid}/details")
async def cards_details(cid: int, req: Request):
    need(req)
    from . import viracard
    form = await req.form()
    try:
        viracard.update_payment_details(cid, form.get("account_number"), form.get("iban"))
    except ValueError as e:
        return redir("/admin/cards", str(e))
    return redir("/admin/cards", "شماره حساب و شبا ذخیره شد")


@app.post("/admin/cards/local")
async def cards_local(req: Request):
    need(req)
    err = await _apply_settings(await req.form())
    return redir("/admin/cards", err or "ذخیره شد")

@app.get("/admin/panel", response_class=HTMLResponse)
def panel_page(req: Request):
    need(req)
    return render(req, "panel.html", groups=db.q("SELECT * FROM groups"))

@app.post("/admin/panel")
async def panel_post(req: Request):
    need(req)
    err = await _apply_settings(await req.form())
    return redir("/admin/panel", err or "ذخیره شد")

@app.get("/admin/users", response_class=HTMLResponse)
def users_page(req: Request):
    need(req)
    rows, err, synced, sync_error = [], "", "", ""
    if not gateway.url() or not gateway.token():
        err = "توکن API درگاه تنظیم نشده است. فهرست کاربران با توکن سفارش خوانده نمی‌شود."
    else:
        try:
            body = gateway.services()
        except Exception:
            body = {}
        code = int(body.get("_http") or 0) if isinstance(body, dict) else 0
        if not isinstance(body, dict) or not body.get("ok") or code >= 400:
            if code == 403:
                err = "این توکن اجازهٔ دیدن فهرست کاربران را ندارد. توکن سفارش ویرانت کافی نیست؛ در تب پنل توکن کامل یا فقط‌خواندنی بگذارید."
            elif code == 401:
                err = "درگاه توکن API را نپذیرفت."
            else:
                err = "خواندن فهرست کاربران از پنل اصلی ممکن نشد."
        else:
            rows = _public_users(body.get("users"))
            synced = _jalali(body.get("synced_at"))
            sync_error = str(body.get("sync_error") or "")
    return render(req, "users.html", users=rows, users_error=err, synced=synced, sync_error=sync_error)

@app.post("/admin/users/sync")
def users_sync(req: Request):
    need(req)
    if not gateway.url() or not gateway.token():
        return redir("/admin/users", "توکن API درگاه تنظیم نشده است.")
    try:
        body = gateway.sync_services()
    except Exception:
        return redir("/admin/users", "به‌روزرسانی فهرست کاربران ممکن نشد.")
    if not isinstance(body, dict) or not body.get("ok"):
        return redir("/admin/users", "به‌روزرسانی فهرست کاربران ممکن نشد.")
    return redir("/admin/users", "فهرست کاربران به‌روز شد.")

@app.post("/admin/users/email")
async def users_email_save(req: Request):
    need(req)
    form = await req.form()
    username = str(form.get("username") or "").strip()
    if not re.fullmatch(login.USER_RE, username):
        return redir("/admin/users", "نام کاربری نامعتبر است.")
    email = _clean_mail(form.get("email"))
    if email is None:
        return redir("/admin/users", "ایمیل معتبر وارد کنید.")
    try:
        body = gateway.set_user_email(username, email, require_known=True)
    except Exception:
        body = {}
    if not isinstance(body, dict) or not body.get("ok"):
        if isinstance(body, dict) and body.get("code") == "not_found":
            return redir("/admin/users", "این کاربر پیدا نشد.")
        return redir("/admin/users", "ذخیرهٔ ایمیل ممکن نشد.")
    return redir("/admin/users", "ایمیل ذخیره شد." if email else "ایمیل پاک شد.")

@app.post("/admin/users/mail")
async def users_mail_send(req: Request):
    need(req)
    form = await req.form()
    username = str(form.get("username") or "").strip()
    if not re.fullmatch(login.USER_RE, username):
        return redir("/admin/users", "نام کاربری نامعتبر است.")
    try:
        info = gateway.user(username, with_password=True)
    except Exception:
        info = {}
    if not isinstance(info, dict) or not info.get("ok") or not info.get("username"):
        return redir("/admin/users", "خواندن اطلاعات کاربر ممکن نشد.")
    try:
        stored = gateway.user_email(info.get("username") or username)
    except Exception:
        stored = {}
    email = str((stored or {}).get("email") or "").strip()
    if not email:
        return redir("/admin/users", "برای این کاربر ایمیلی ثبت نشده است.")
    password = str(info.get("password") or "")
    if not password.strip():
        return redir("/admin/users", "رمز این کاربر از پنل خوانده نشد.")
    pid = info.get("product_id")
    if isinstance(pid, list):
        pid = pid[0] if len(pid) == 1 else ""
    ok = orders.send_account_info(info.get("username") or username, password, str(pid or ""),
                                  str(info.get("product") or ""), email)
    return redir("/admin/users", "اطلاعات به ایمیل کاربر فرستاده شد." if ok else "فرستادن ایمیل ممکن نشد.")


_MANUAL_FA = {
    "token_readonly": "توکن درگاه فقط خواندنی است. فروش و تمدید دستی به توکن با دسترسی کامل نیاز دارد.",
    "insufficient_balance": "موجودی کیف‌پول پنل کافی نیست.",
    "unknown_product": "این پلن برای پنل شناخته نشد.",
    "not_found": "این نام کاربری در پنل پیدا نشد.",
    "in_progress": "عملیات هنوز روی پنل در حال انجام است. صفحه خودش نتیجه را می‌گیرد.",
    "needs_review": "نتیجه نامشخص ماند و باید در پنل بررسی شود. دوباره نفرستید.",
    "captcha_required": "پنل کپچا می‌خواهد. اول از خود nvpanel وارد شوید.",
    "login_wrong_credentials": "ورود درگاه به پنل ناموفق بود.",
    "panel_unreachable": "پنل اصلی در دسترس نیست.",
    "unauthorized": "توکن درگاه پذیرفته نشد.",
}

def _manual_offers():
    shop, err = _load_shop()
    offers = []
    if shop:
        for o in shop.get("offers") or []:
            if o.get("enabled") and str(o.get("kind") or "both") in ("new", "both"):
                offers.append(o)
    return offers, err

def _manual_users():
    if not gateway.url() or not gateway.token():
        return []
    try:
        body = gateway.services()
    except Exception:
        return []
    if not isinstance(body, dict):
        return []
    return [u for u in (body.get("users") or []) if isinstance(u, dict)]

def _manual_text(body):
    if not isinstance(body, dict):
        return "پاسخ درگاه نامفهوم بود."
    code = str(body.get("code") or "")
    return _MANUAL_FA.get(code) or str(body.get("error_fa") or body.get("error") or "")

@app.get("/admin/manual", response_class=HTMLResponse)
def manual_page(req: Request):
    need(req)
    offers, err = _manual_offers()
    result = None
    op = str(req.query_params.get("op") or "")
    if op.isdigit():
        try:
            result = gateway.op(int(op))
        except Exception:
            result = {"ok": False, "code": "panel_unreachable", "error": "درگاه پاسخ نداد."}
        if not isinstance(result, dict):
            result = {"ok": False, "code": "panel_unreachable"}
        _note_manual_finished(op, result)
    sale = str(req.query_params.get("sale") or "")
    if sale not in ("create", "renew"):
        sale = ""
    if isinstance(result, dict) and str(result.get("status") or "") == "pending" and not sale:
        sale = "both"
    return render(req, "manual.html", offers=offers, users=_manual_users(), shop_error=err,
                  result=result, result_text=_manual_text(result) if result else "",
                  pending_sale=sale if isinstance(result, dict) and str(result.get("status") or "") == "pending" else "",
                  idem=secrets.token_hex(8))

@app.post("/admin/manual")
async def manual_post(req: Request):
    need(req)
    form = await req.form()
    action = str(form.get("sale") or form.get("action") or "")
    if form.get("confirm") != "yes":
        return redir("/admin/manual", "اول تأیید خرج شدن موجودی کیف‌پول را بزنید.")
    key = str(form.get("idem") or "").strip()
    if not re.fullmatch(r"[a-f0-9]{16}", key):
        return redir("/admin/manual", "فرم منقضی شده. یک بار دیگر تلاش کنید.")
    idem = "vira-manual-" + action + "-" + key
    try:
        if action == "create":
            pid = str(form.get("product_id") or "").strip()
            if not pid.isdigit():
                return redir("/admin/manual", "یک پلن انتخاب کنید.")
            body = gateway.create(idem, pid, wait=150)
        elif action == "renew":
            user = str(form.get("username") or "").strip()
            if not re.fullmatch(login.USER_RE, user):
                return redir("/admin/manual", "نام کاربری نامعتبر است.")
            pid = str(form.get("product_id") or "").strip()
            body = gateway.renew(user, idem, pid if pid.isdigit() else None, wait=150)
        else:
            return redir("/admin/manual", "درخواست نامعتبر است.")
    except Exception:
        return redir("/admin/manual", "درگاه پاسخ نداد.")
    if isinstance(body, dict) and str(body.get("op_id") or "").isdigit():
        return RedirectResponse("/admin/manual?op=" + str(int(body["op_id"])) + "&sale=" + quote(action), 303)
    return redir("/admin/manual", _manual_text(body) or "انجام نشد.")


def _jalali(ts):
    if not ts:
        return ""
    try:
        from datetime import datetime
        from zoneinfo import ZoneInfo
        import jdatetime
        wall = datetime.fromtimestamp(float(ts), ZoneInfo("Asia/Tehran")).replace(tzinfo=None)
        return jdatetime.datetime.fromgregorian(datetime=wall).strftime("%Y/%m/%d %H:%M")
    except (TypeError, ValueError, OSError):
        return ""

@app.post("/admin/orders/{oid}/{act}")
def order_act(req: Request, oid: int, act: str):
    need(req)
    if act == "approve":
        m = orders.approve(oid)
    else:
        if not orders.reject(oid):
            return redir("/admin", "این سفارش قبلاً بسته شده است")
        m = "❌ رد شد"
        try:
            row = db.q("SELECT * FROM orders WHERE id=?", (oid,), one=True)
            bot.notify_rejected(row, "سفارش از پنل رد شد")
        except Exception:
            pass
    return redir("/admin", str(m))

def _png_icon_ok(data: bytes) -> bool:
    """A small real PNG. The filename from the upload is not consulted."""
    if not isinstance(data, (bytes, bytearray)) or len(data) < 24 or len(data) > 512 * 1024:
        return False
    if not data.startswith(b"\x89PNG\r\n\x1a\n") or data[12:16] != b"IHDR":
        return False
    w = int.from_bytes(data[16:20], "big")
    h = int.from_bytes(data[20:24], "big")
    return 8 <= w <= 1024 and 8 <= h <= 1024

SETTING_KEYS = ["app_name", "panel_name", "app_package", "backend_public_url", "gateway_url", "card_number", "card_holder",
                "card_bank", "bot_platform", "bot_token", "admin_chat_id", "tg_bot_token", "tg_chat_id",
                "bale_bot_token", "bale_chat_id", "default_group", "template_apk_url"]

async def _apply_settings(f):
    for k in SETTING_KEYS:
        if k in f:
            db.put(k, str(f[k]).strip())
    if "panel_name" in f:
        db.put("panel_name", " ".join(str(f.get("panel_name") or "").split())[:40] or "ویرانت")
    if f.get("gateway_token"):
        db.put("gateway_token", str(f["gateway_token"]).strip())
    if f.get("gateway_orders_token"):
        db.put("gateway_orders_token", str(f["gateway_orders_token"]).strip())
    gh = str(f.get("github_token") or "").strip()
    if gh:
        if not updateguard.token_shape_ok(gh):
            return "قالب توکن GitHub نامعتبر است"
        db.put("github_token", gh)
    elif f.get("clear_github_token") == "1":
        db.put("github_token", "")
    tg_token = str(f.get("tg_bot_token") or "").strip()
    tg_chat = str(f.get("tg_chat_id") or "").strip()
    bale_token = str(f.get("bale_bot_token") or "").strip()
    bale_chat = str(f.get("bale_chat_id") or "").strip()
    if "tg_bot_token" in f or "bale_bot_token" in f:
        if tg_token:
            db.put("bot_platform", "telegram")
            db.put("bot_token", tg_token)
            db.put("admin_chat_id", tg_chat)
        elif bale_token:
            db.put("bot_platform", "bale")
            db.put("bot_token", bale_token)
            db.put("admin_chat_id", bale_chat)
    icon = f.get("app_icon")
    if icon is not None and getattr(icon, "filename", ""):
        data = await icon.read()
        if not _png_icon_ok(data):
            return "آیکون باید PNG مربع‌مانند تا ۵۱۲ کیلوبایت باشد"
        (db.DATA_DIR / "app_icon.png").write_bytes(data)
        db.put("app_icon", "app_icon.png")
    return ""

@app.get("/admin/settings", response_class=HTMLResponse)
def settings_page(req: Request):
    need(req); return render(req, "settings.html", groups=db.q("SELECT * FROM groups"))

@app.post("/admin/settings")
async def settings_post(req: Request):
    need(req)
    err = await _apply_settings(await req.form())
    return redir("/admin/settings", err or "ذخیره شد")

@app.get("/admin/store", response_class=HTMLResponse)
def store_page(req: Request):
    need(req)
    return render(req, "store.html")

@app.post("/admin/store")
async def store_post(req: Request):
    need(req)
    err = _save_shop_page(await req.form())
    return redir("/admin/store", err or "ذخیره شد")

_TEST_BACK = {"/admin/settings", "/admin/panel", "/admin/cards"}

@app.post("/admin/test/{what}")
async def test(req: Request, what: str):
    need(req)
    form = await req.form()
    dest = str(form.get("back") or "/admin/settings")
    if dest not in _TEST_BACK:
        dest = "/admin/settings"
    try:
        r = gateway.health() if what == "gateway" else (bot.send("پیام آزمایشی viranet ✅") or {"ok": False})
    except Exception:
        r = {"ok": False}
    if what == "gateway":
        note = "موفق" if r.get("ok") else "ناموفق"
    else:
        note = ("موفق. " if r.get("ok") else "ناموفق. ") + str(r.get("error") or "")
    return redir(dest, note.strip())

@app.get("/admin/servers", response_class=HTMLResponse)
def servers_page(req: Request):
    need(req)
    return render(req, "servers.html", groups=db.q("SELECT * FROM groups"),
                  servers=db.q("SELECT id,group_code,name,sort,enabled,country,slot FROM servers "
                               "ORDER BY group_code,sort,id"),
                  remotes={s["id"]: (re.search(r"^remote .*$", s["ovpn"], re.M) or [""])[0]
                           for s in db.q("SELECT id,ovpn FROM servers")},
                  pmap=db.q("SELECT * FROM product_map"))

@app.post("/admin/groups")
def group_add(req: Request, code: str = Form(...), title: str = Form(...)):
    need(req); db.q("INSERT OR REPLACE INTO groups(code,title) VALUES(?,?)", (code.strip(), title.strip()))
    return RedirectResponse("/admin/servers", 303)

@app.post("/admin/groups/{gid}/delete")
def group_del(req: Request, gid: int):
    need(req); db.q("DELETE FROM groups WHERE id=?", (gid,)); return RedirectResponse("/admin/servers", 303)

@app.post("/admin/pmap")
def pmap_add(req: Request, product_id: str = Form(...), group_code: str = Form(...)):
    need(req); db.q("INSERT OR REPLACE INTO product_map VALUES(?,?)", (product_id.strip(), group_code))
    return RedirectResponse("/admin/servers", 303)

@app.post("/admin/pmap/{pid}/delete")
def pmap_del(req: Request, pid: str):
    need(req); db.q("DELETE FROM product_map WHERE product_id=?", (pid,)); return RedirectResponse("/admin/servers", 303)

@app.post("/admin/servers")
async def server_add(req: Request, group_code: str = Form(...), name: str = Form(...), sort: int = Form(0),
                     file: UploadFile = File(...), country: str = Form(""), slot: str = Form("")):
    need(req)
    raw = await file.read()
    # The client filename is ignored. A huge or binary upload must not land in the database.
    if len(raw) > 200_000 or b"\x00" in raw:
        return redir("/admin/servers", "فایل ovpn معتبر نیست")
    txt = raw.decode("utf-8", "replace")
    if "remote " not in txt or len(txt) > 200_000:
        return redir("/admin/servers", "فایل ovpn معتبر نیست")
    cc = _country(country)
    sl = _slot(slot)
    if cc is None or sl is False:
        return redir("/admin/servers", "کشور باید دو حرف لاتین یا خالی باشد و ردیف عدد ۱ تا ۹۹ یا خالی")
    db.q("INSERT INTO servers(group_code,name,ovpn,sort,country,slot) VALUES(?,?,?,?,?,?)",
         (group_code[:40], name[:80], txt, sort, cc, sl))
    return redir("/admin/servers", "اضافه شد")

@app.post("/admin/servers/{sid}/edit")
def server_edit(req: Request, sid: int, name: str = Form(...), sort: int = Form(0), group_code: str = Form(...),
                enabled: str = Form("0"), country: str = Form(""), slot: str = Form("")):
    need(req)
    cc = _country(country)
    sl = _slot(slot)
    if cc is None or sl is False:
        return redir("/admin/servers", "کشور باید دو حرف لاتین یا خالی باشد و ردیف عدد ۱ تا ۹۹ یا خالی")
    db.q("UPDATE servers SET name=?,sort=?,group_code=?,enabled=?,country=?,slot=? WHERE id=?",
         (name, sort, group_code, 1 if enabled == "1" else 0, cc, sl, sid))
    return RedirectResponse("/admin/servers", 303)

@app.post("/admin/servers/{sid}/delete")
def server_del(req: Request, sid: int):
    need(req); db.q("DELETE FROM servers WHERE id=?", (sid,)); return RedirectResponse("/admin/servers", 303)

_SETUP_BANNED = ("gateway_token", "gateway_orders_token", "github_token", "bot_token", "gateway_url")

def apply_setup(data):
    """Admin import from the offline builder. Refuses gateway and GitHub secrets."""
    if not isinstance(data, dict) or data.get("format") != "viranet-setup-v1":
        raise ValueError("format")
    if any(data.get(k) for k in _SETUP_BANNED):
        raise ValueError("privileged")
    profiles = data.get("profiles") or []
    plans = data.get("plans") or []
    if not isinstance(profiles, list) or not isinstance(plans, list):
        raise ValueError("shape")
    clean = []
    for p in profiles:
        if not isinstance(p, dict):
            raise ValueError("profile")
        group = p.get("group")
        if group not in ("new", "old"):
            raise ValueError("group")
        ovpn = p.get("ovpn") or ""
        if not isinstance(ovpn, str) or len(ovpn) > 200000 or "remote " not in ovpn:
            raise ValueError("ovpn")
        cc = _country(p.get("country") or "")
        sl = _slot("" if p.get("slot") in (None, "") else p.get("slot"))
        if cc is None or sl is False:
            raise ValueError("meta")
        name = str(p.get("name") or "").strip()[:80]
        if not name:
            raise ValueError("name")
        clean.append((group, name, ovpn, cc, sl))
    plan_rows = []
    for i, p in enumerate(plans):
        if not isinstance(p, dict):
            raise ValueError("plan")
        title = str(p.get("title") or "").strip()[:80]
        if not title:
            continue
        try:
            price = int(p.get("price_toman") or 0)
        except (TypeError, ValueError):
            raise ValueError("price")
        if price < 0 or price > 10**12:
            raise ValueError("price")
        kind = p.get("kind") if p.get("kind") in ("new", "renew", "both") else "both"
        plan_rows.append((title, price, kind, i + 1))
    for k in ("app_name", "card_number", "card_holder", "card_bank", "support_text"):
        if k in data and data[k] is not None:
            db.put(k, str(data[k])[:500])
    if plans:
        db.q("DELETE FROM plans")
        for title, price, kind, sort in plan_rows:
            db.q("INSERT INTO plans(title,price_toman,product,kind,sort,enabled) VALUES(?,?,?,?,?,1)",
                 (title, price, "", kind, sort))
    groups = sorted({g for g, *_ in clean})
    for g in groups:
        db.q("DELETE FROM servers WHERE group_code=?", (g,))
    for i, (group, name, ovpn, cc, sl) in enumerate(clean):
        db.q("INSERT INTO servers(group_code,name,ovpn,sort,country,slot) VALUES(?,?,?,?,?,?)",
             (group, name, ovpn, i, cc, sl))
    return len(clean)

@app.post("/admin/setup")
async def setup_import(req: Request, file: UploadFile = File(...)):
    need(req)
    raw = await file.read()
    if len(raw) > 2_000_000:
        return redir("/admin/servers", "پروندهٔ آماده‌سازی خیلی بزرگ است")
    try:
        data = json.loads(raw.decode("utf-8"))
        apply_setup(data)
    except (ValueError, json.JSONDecodeError, UnicodeError):
        return redir("/admin/servers", "پروندهٔ آماده‌سازی پذیرفته نشد")
    return redir("/admin/servers", "پروندهٔ آماده‌سازی وارد شد")

@app.get("/admin/plans", response_class=HTMLResponse)
def plans_page(req: Request):
    need(req); return render(req, "plans.html", plans=db.q("SELECT * FROM plans ORDER BY sort,id"))

@app.post("/admin/plans")
def plan_save(req: Request, id: int = Form(0), title: str = Form(...), price_toman: int = Form(...),
              product: str = Form(""), kind: str = Form("both"), sort: int = Form(0), enabled: str = Form("1")):
    need(req); en = 1 if enabled == "1" else 0
    if id:
        db.q("UPDATE plans SET title=?,price_toman=?,product=?,kind=?,sort=?,enabled=? WHERE id=?",
             (title, price_toman, product, kind, sort, en, id))
    else:
        db.q("INSERT INTO plans(title,price_toman,product,kind,sort,enabled) VALUES(?,?,?,?,?,?)",
             (title, price_toman, product, kind, sort, en))
    return RedirectResponse("/admin/plans?msg=ذخیره شد", 303)

@app.post("/admin/plans/{pid}/delete")
def plan_del(req: Request, pid: int):
    need(req); db.q("DELETE FROM plans WHERE id=?", (pid,)); return RedirectResponse("/admin/plans", 303)

APK_PATH = db.DATA_DIR / "app.apk"
WIN_PATH = db.DATA_DIR / "app-windows.bin"
BUILDER_HTML = HERE.parent.parent / "tools" / "apk-builder.html"
TEMPLATE_URL = "https://github.com/silent4time/ViraNet/releases"

@app.get("/admin/app", response_class=HTMLResponse)
def app_page(req: Request):
    need(req)
    from . import jalali
    try:
        if updater.ensure_windows_release(WIN_PATH):
            invalidate_publish_cache()
    except Exception:
        pass
    try:
        if updater.ensure_app_release(APK_PATH):
            invalidate_publish_cache()
    except Exception:
        pass
    info = {"has": APK_PATH.exists(), "size": APK_PATH.stat().st_size // 1024 if APK_PATH.exists() else 0,
            "when": jalali.to_gregorian(APK_PATH.stat().st_mtime) if APK_PATH.exists() else ""}
    name = db.get("app_version_name")
    info.update(code=db.get("app_version_code"), name=name, notes=db.get("app_notes"),
                asset=str(db.get("app_asset_name") or "") or updater.android_asset_name(name),
                tpl=updater.TEMPLATE_PATH.exists(), tpl_ver=db.get("template_version"),
                win_has=WIN_PATH.is_file() and not WIN_PATH.is_symlink(),
                win_name=db.get("win_version_name"), win_code=db.get("win_version_code"),
                win_asset=db.get("win_asset_name"), win_notes=db.get("win_notes"))
    link = updateguard.safe_https_link(str(db.get("template_apk_url") or ""), TEMPLATE_URL)
    return render(req, "app.html", info=info, template_url=link)

@app.get("/admin/app/builder.html")
def app_builder(req: Request):
    need(req)
    if not BUILDER_HTML.exists(): raise HTTPException(404)
    return FileResponse(BUILDER_HTML, filename="viranet-apk-builder.html", media_type="text/html")

def invalidate_publish_cache():
    _ver_cache.update(exp=0.0, body=None)
    _apk_meta.update(sig=None, sha="", ok=False)
    _win_ver_cache.update(exp=0.0, body=None)
    _win_meta.update(sig=None, sha="", ok=False)

def published_sha():
    """SHA256 of the admin-published APK, checked against the stored digest."""
    if APK_PATH.is_symlink() or not APK_PATH.is_file():
        raise HTTPException(404)
    st = APK_PATH.stat()
    sig = (st.st_mtime_ns, st.st_size)
    if _apk_meta["sig"] == sig:
        if not _apk_meta["ok"]:
            raise HTTPException(503, "فایل منتشرشده با checksum هم‌خوان نیست")
        return _apk_meta["sha"]
    try:
        digest = updateguard.sha256_file(APK_PATH, updateguard.MAX_APK_BYTES)
    except (OSError, ValueError):
        _apk_meta.update(sig=sig, sha="", ok=False)
        raise HTTPException(503, "فایل منتشرشده با checksum هم‌خوان نیست")
    stored = str(db.get("app_sha256") or "").lower()
    ok = updateguard.same_digest(digest, stored)
    _apk_meta.update(sig=sig, sha=digest if ok else "", ok=ok)
    if not ok:
        raise HTTPException(503, "فایل منتشرشده با checksum هم‌خوان نیست")
    return digest

async def _chunks(data, size=65536):
    for i in range(0, len(data), size):
        yield data[i:i + size]

async def _upload_bytes(req):
    """Read one admin upload with a hard cap. Auth must already have succeeded."""
    limit = updateguard.MAX_UPLOAD_BODY
    declared = req.headers.get("content-length")
    if declared is not None and (not declared.isdigit() or int(declared) > limit):
        raise ValueError("size")
    buf = bytearray()
    async for chunk in req.stream():
        if len(buf) + len(chunk) > limit:
            raise ValueError("size")
        buf += chunk
    ctype = req.headers.get("content-type", "")
    if "multipart/form-data" not in ctype:
        raise ValueError("form")
    parser = MultiPartParser(req.headers, _chunks(bytes(buf)), max_files=2, max_fields=6, max_part_size=64 * 1024)
    try:
        form = await parser.parse()
    except MultiPartException:
        raise ValueError("form") from None
    upload = form.get("apk")
    notes = str(form.get("notes") or "")
    version = str(form.get("version") or "")
    filename = str(getattr(upload, "filename", "") or "")
    if upload is None or not hasattr(upload, "read"):
        raise ValueError("form")
    data = bytearray()
    try:
        while True:
            piece = await upload.read(1024 * 1024)
            if not piece:
                break
            if len(data) + len(piece) > updateguard.MAX_APK_BYTES:
                raise ValueError("size")
            data += piece
    finally:
        close = getattr(upload, "close", None)
        if close:
            res = close()
            if hasattr(res, "__await__"):
                await res
    return bytes(data), notes, version, filename

@app.post("/admin/app/upload")
async def app_upload(req: Request):
    need(req)
    try:
        data, notes, version, filename = await _upload_bytes(req)
    except ValueError as e:
        return redir("/admin/app", "حجم APK بیش از حد مجاز است" if str(e) == "size" else "فایل APK معتبر نیست")
    try:
        inf = apkinfo.info(data)
    except Exception:
        return redir("/admin/app", "فایل APK معتبر نیست")
    old = int(db.get("app_version_code") or 0)
    if inf.get("version_code", 0) <= old:
        return redir("/admin/app", "versionCode این فایل (%s) باید از نسخه منتشرشده (%s) بیشتر باشد" % (inf.get("version_code"), old))
    shown = str(inf.get("version_name") or "").strip()
    if not updater.android_asset_name(shown):
        base = os.path.basename(str(filename or "").replace("\\", "/"))
        matched = re.fullmatch(r"viranet-(\d+\.\d+\.\d+)(?:-android)?\.apk", base, re.IGNORECASE)
        typed = version.strip()
        if matched:
            shown = matched.group(1)
        elif re.fullmatch(r"\d+\.\d+\.\d+", typed):
            shown = typed
        else:
            return redir("/admin/app", "نسخه باید به شکل X.Y.Z باشد، یا نام فایل viranet-X.Y.Z-android.apk باشد")
    asset = updater.android_asset_name(shown)
    digest = hashlib.sha256(data).hexdigest()
    part = APK_PATH.with_name(APK_PATH.name + ".part")
    with _pub_lock:
        if part.is_symlink():
            return redir("/admin/app", "مسیر فایل نامعتبر است")
        part.write_bytes(data)
        os.replace(part, APK_PATH)
        for k, v in {"app_version_code": inf.get("version_code", 0), "app_version_name": shown,
                     "app_asset_name": asset, "app_sha256": digest,
                     "app_notes": updateguard.redact(notes.strip())[:4000]}.items():
            db.put(k, str(v))
        invalidate_publish_cache()
    return redir("/admin/app", "نسخه " + shown + " منتشر شد؛ اپ‌ها اعلان به‌روزرسانی می‌گیرند")

async def _upload_windows_bytes(req):
    """Admin upload of the Windows asset. The cap is separate from the APK cap."""
    limit = updateguard.MAX_WIN_UPLOAD_BODY
    declared = req.headers.get("content-length")
    if declared is not None and (not declared.isdigit() or int(declared) > limit):
        raise ValueError("size")
    buf = bytearray()
    async for chunk in req.stream():
        if len(buf) + len(chunk) > limit:
            raise ValueError("size")
        buf += chunk
    ctype = req.headers.get("content-type", "")
    if "multipart/form-data" not in ctype:
        raise ValueError("form")
    parser = MultiPartParser(req.headers, _chunks(bytes(buf)), max_files=2, max_fields=6, max_part_size=8 * 1024)
    try:
        form = await parser.parse()
    except MultiPartException:
        raise ValueError("form") from None
    upload = form.get("win")
    notes = str(form.get("notes") or "")
    version = str(form.get("version") or "")
    filename = str(getattr(upload, "filename", "") or "")
    if upload is None or not hasattr(upload, "read"):
        raise ValueError("form")
    data = bytearray()
    try:
        while True:
            piece = await upload.read(1024 * 1024)
            if not piece:
                break
            if len(data) + len(piece) > updateguard.MAX_WIN_BYTES:
                raise ValueError("size")
            data += piece
    finally:
        close = getattr(upload, "close", None)
        if close:
            res = close()
            if hasattr(res, "__await__"):
                await res
    if not data:
        raise ValueError("form")
    return bytes(data), notes, version, filename

@app.post("/admin/app/upload-windows")
async def app_upload_windows(req: Request):
    """Publish a Windows exe or zip. Android version fields are not written."""
    need(req)
    try:
        data, notes, version, filename = await _upload_windows_bytes(req)
    except ValueError as e:
        return redir("/admin/app", "حجم فایل ویندوز بیش از حد مجاز است" if str(e) == "size" else "فایل ویندوز معتبر نیست")
    base = os.path.basename(filename.replace("\\", "/"))
    matched = updater._WIN_RE.match(base)
    if matched:
        ver, asset = matched.group(1), base
    else:
        ver = version.strip()
        if not re.fullmatch(r"\d+\.\d+\.\d+", ver):
            return redir("/admin/app", "نسخه باید به شکل X.Y.Z باشد، یا نام فایل viranet-X.Y.Z-windows.exe باشد")
        ext = ".zip" if base.lower().endswith(".zip") else ".exe"
        asset = "viranet-%s-windows%s" % (ver, ext)
    code = updater.version_code_of(ver)
    if code <= 0:
        return redir("/admin/app", "نسخهٔ فایل ویندوز خوانده نشد")
    try:
        old = int(db.get("win_version_code") or 0)
    except (TypeError, ValueError):
        old = 0
    if code <= old:
        return redir("/admin/app", "نسخهٔ ویندوز (%s) باید از نسخه منتشرشده (%s) بیشتر باشد" % (code, old))
    digest = hashlib.sha256(data).hexdigest()
    part = WIN_PATH.with_name(WIN_PATH.name + ".part")
    with _pub_lock:
        if part.is_symlink() or WIN_PATH.is_symlink():
            return redir("/admin/app", "مسیر فایل نامعتبر است")
        part.write_bytes(data)
        os.replace(part, WIN_PATH)
        db.put("win_version_code", str(code))
        db.put("win_version_name", ver[:64])
        db.put("win_sha256", digest)
        db.put("win_asset_name", asset)
        if notes.strip():
            db.put("win_notes", updateguard.redact(notes.strip())[:500])
        _win_ver_cache.update(exp=0.0, body=None)
        _win_meta.update(sig=None, sha="", ok=False)
    return redir("/admin/app", "نسخه ویندوز " + ver + " منتشر شد")

@app.post("/admin/app/notes")
def app_notes_save(req: Request, notes: str = Form("")):
    """The only text the phone may show under an update. Empty means no extra sentence."""
    need(req)
    text = updateguard.redact(notes.strip())[:500]
    db.put("app_notes", text)
    invalidate_publish_cache()
    return redir("/admin/app", "توضیح ذخیره شد" if text else "توضیح پاک شد")

def version_payload():
    # The phone asks this process. The file itself comes from the latest GitHub release when a token is set.
    try:
        if updater.ensure_app_release(APK_PATH):
            invalidate_publish_cache()
    except Exception:
        pass
    # Hash is cached by mtime. A changed file is rechecked before the old JSON is reused.
    digest = published_sha()
    sig = _apk_meta["sig"]
    now = time.monotonic()
    if _ver_cache["body"] is not None and _ver_cache.get("sig") == sig and now < _ver_cache["exp"]:
        return _ver_cache["body"]
    try:
        code = int(db.get("app_version_code") or 0)
    except (TypeError, ValueError):
        code = 0
    body = {"version_code": code,
            "version_name": updateguard.redact(str(db.get("app_version_name") or ""))[:64],
            "notes": updateguard.redact(str(db.get("app_notes") or ""))[:4000],
            "sha256": digest, "url": "/download/latest.apk"}
    _ver_cache.update(body=body, exp=now + 30, sig=sig)
    return body

def windows_published_sha():
    """SHA256 of the published Windows file, checked against the stored digest."""
    if WIN_PATH.is_symlink() or not WIN_PATH.is_file():
        raise HTTPException(404)
    st = WIN_PATH.stat()
    sig = (st.st_mtime_ns, st.st_size)
    if _win_meta["sig"] == sig:
        if not _win_meta["ok"]:
            raise HTTPException(503, "فایل ویندوز با checksum هم‌خوان نیست")
        return _win_meta["sha"]
    try:
        digest = updateguard.sha256_file(WIN_PATH, updateguard.MAX_WIN_BYTES)
    except (OSError, ValueError):
        _win_meta.update(sig=sig, sha="", ok=False)
        raise HTTPException(503, "فایل ویندوز با checksum هم‌خوان نیست")
    stored = str(db.get("win_sha256") or "").lower()
    ok = updateguard.same_digest(digest, stored)
    _win_meta.update(sig=sig, sha=digest if ok else "", ok=ok)
    if not ok:
        raise HTTPException(503, "فایل ویندوز با checksum هم‌خوان نیست")
    return digest

def windows_version_payload():
    """Windows sibling of version_payload. Does not read or write the Android APK fields."""
    try:
        if updater.ensure_windows_release(WIN_PATH):
            _win_ver_cache.update(exp=0.0, body=None)
            _win_meta.update(sig=None, sha="", ok=False)
    except Exception:
        pass
    digest = windows_published_sha()
    sig = _win_meta["sig"]
    now = time.monotonic()
    if _win_ver_cache["body"] is not None and _win_ver_cache.get("sig") == sig and now < _win_ver_cache["exp"]:
        return _win_ver_cache["body"]
    try:
        code = int(db.get("win_version_code") or 0)
    except (TypeError, ValueError):
        code = 0
    asset = str(db.get("win_asset_name") or "")
    notes = str(db.get("win_notes") or "")
    if not notes.strip():
        notes = str(db.get("app_notes") or "")
    body = {"version_code": code,
            "version_name": updateguard.redact(str(db.get("win_version_name") or ""))[:64],
            "notes": updateguard.redact(notes)[:4000],
            "sha256": digest,
            "url": updater.windows_download_url(asset),
            "platform": "windows"}
    _win_ver_cache.update(body=body, exp=now + 30, sig=sig)
    return body

@app.get("/app/version")
def app_version(req: Request, platform: str = ""):
    """Public metadata for the installed app. No platform (or android) keeps the old JSON shape."""
    if not version_limiter.allow(updateguard.client_ip(req)):
        too_many(60)
    kind = (platform or "").strip().lower()
    if kind in ("", "android"):
        body = version_payload()
    elif kind == "windows":
        body = windows_version_payload()
    else:
        raise HTTPException(404, "پیدا نشد")
    return JSONResponse(body, headers={"Cache-Control": "private, max-age=30", "X-Content-Type-Options": "nosniff"})

@app.get("/download/latest.apk")
def public_apk(req: Request):
    """Stream the APK the admin published. Relative URL kept so current apps keep working."""
    if not download_limiter.allow(updateguard.client_ip(req)):
        too_many(60)
    if not download_gate.try_enter():
        too_many(30)
    try:
        published_sha()
    except HTTPException:
        download_gate.leave()
        raise
    headers = {"Cache-Control": "private, no-cache", "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer"}
    return GuardedFileResponse(APK_PATH, filename="viranet.apk", media_type="application/vnd.android.package-archive",
                               headers=headers, on_done=download_gate.leave)

def _serve_windows(req: Request, suffix: str):
    if not download_limiter.allow(updateguard.client_ip(req)):
        too_many(60)
    asset = str(db.get("win_asset_name") or "")
    if suffix == "exe":
        path, filename = _windows_exe_file(asset)
    elif asset.endswith(".zip"):
        path, filename = WIN_PATH, asset
    else:
        raise HTTPException(404)
    if not download_gate.try_enter():
        too_many(30)
    try:
        windows_published_sha()
    except HTTPException:
        download_gate.leave()
        raise
    size = path.stat().st_size
    headers = {"Cache-Control": "private, no-cache", "X-Content-Type-Options": "nosniff",
               "Referrer-Policy": "no-referrer", "Content-Length": str(size)}
    return GuardedFileResponse(path, filename=filename, media_type="application/octet-stream",
                               headers=headers, on_done=download_gate.leave)

def _windows_exe_file(asset: str):
    if asset.endswith(".exe"):
        if not WIN_PATH.is_file() or WIN_PATH.is_symlink():
            raise HTTPException(404)
        return WIN_PATH, asset
    if not asset.endswith(".zip") or not WIN_PATH.is_file() or WIN_PATH.is_symlink():
        raise HTTPException(404)
    exe = db.DATA_DIR / "ViraNet.exe"
    fresh = exe.is_file() and not exe.is_symlink() and exe.stat().st_mtime >= WIN_PATH.stat().st_mtime
    if not fresh:
        import zipfile
        tmp = db.DATA_DIR / "ViraNet.exe.part"
        with zipfile.ZipFile(WIN_PATH) as zipped:
            member = next((n for n in zipped.namelist() if n.replace("\\", "/").endswith("/ViraNet.exe") or n == "ViraNet.exe"), "")
            if not member:
                raise HTTPException(404)
            with zipped.open(member) as src, open(tmp, "wb") as out:
                while True:
                    chunk = src.read(1024 * 1024)
                    if not chunk:
                        break
                    out.write(chunk)
        os.replace(tmp, exe)
    return exe, "ViraNet.exe"

@app.get("/download/latest-windows.exe")
def public_windows_exe(req: Request):
    """Windows installer. Separate from /download/latest.apk, which stays the Android file."""
    return _serve_windows(req, "exe")

@app.get("/download/latest-windows.zip")
def public_windows_zip(req: Request):
    return _serve_windows(req, "zip")

@app.post("/admin/app/pull-template")
def app_pull_template(req: Request):
    need(req)
    try:
        m = "قالب نسخه " + updater.pull_template() + " دریافت و checksum تایید شد"
    except Exception as e:
        m = "دریافت قالب ناموفق: " + updateguard.redact(str(e))[:200]
    return redir("/admin/app", m)

@app.get("/admin/app/template.apk")
def app_template(req: Request):
    need(req)
    path = updater.TEMPLATE_PATH
    if path.is_symlink() or not path.is_file():
        raise HTTPException(404)
    stored = str(db.get("template_sha256") or "").lower()
    if updateguard.sha256_ok(stored):
        try:
            got = updateguard.sha256_file(path, updateguard.MAX_RELEASE_BYTES)
        except (OSError, ValueError):
            raise HTTPException(503, "قالب با checksum هم‌خوان نیست")
        if not updateguard.same_digest(got, stored):
            raise HTTPException(503, "قالب با checksum هم‌خوان نیست")
    return FileResponse(path, filename="viranet-template.apk", media_type="application/vnd.android.package-archive")

@app.get("/admin/about", response_class=HTMLResponse)
def about(req: Request):
    need(req)
    st = updater.status(force=req.query_params.get("check") == "1")
    notes = ""
    path = HERE.parent.parent / "CHANGELOG-fa.md"
    try:
        notes = path.read_text(encoding="utf-8")[:4000]
    except OSError:
        notes = ""
    fresh = False
    try:
        fresh = (time.time() - updater.LOG.stat().st_mtime) < 180 and updater._finished()
    except OSError:
        fresh = False
    just_done = (req.query_params.get("done") == "1" or fresh) and not st.get("running")
    return render(req, "about.html", st=st, log=updater.log(), notes=notes, just_done=just_done)

@app.post("/admin/update")
def do_update(req: Request):
    need(req)
    try:
        m = updater.run_update()
    except Exception as e:
        m = "خطا: " + updateguard.redact(str(e))[:200]
    return redir("/admin/about", m)

# ViraCard webhook + admin routes
# viracard_routes.register(app)  # disabled for now

# Enable ViraCard routes
try:
    viracard_routes.register(app)
except Exception:
    pass
