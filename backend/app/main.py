import hashlib, hmac, json, os, secrets, time, re, pathlib, threading
from urllib.parse import quote
from fastapi import FastAPI, Request, Form, UploadFile, File, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse, FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
from starlette.formparsers import MultiPartException, MultiPartParser
from starlette.middleware.gzip import GZipMiddleware
from starlette.middleware.sessions import SessionMiddleware
from starlette.middleware.base import BaseHTTPMiddleware
from . import db, gateway, orders, bot, updater, apkinfo, updateguard, login

HERE = pathlib.Path(__file__).resolve().parent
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
        elif request.url.path.startswith("/admin"):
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

_REMOTE_RE = re.compile(r"^\s*remote\s+(\S+)(?:\s+(\S+))?(?:\s+(\S+))?\s*$")
_PROTO_RE = re.compile(r"^\s*proto\s+(\S+)\s*$")
_TIMEOUT_RE = re.compile(r"^\s*(connect-timeout|server-poll-timeout)\s+\S+\s*$")
PER_REMOTE_TIMEOUT = 15

def _ovpn_parts(text):
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    proto = None
    for l in lines:
        m = _PROTO_RE.match(l)
        if m:
            proto = m.group(1)
    remotes, rest, first = [], [], -1
    for l in lines:
        m = _REMOTE_RE.match(l)
        if m:
            if first < 0:
                first = len(rest)
            parts = ["remote", m.group(1), m.group(2) or "1194", m.group(3) or proto or ""]
            remotes.append(" ".join(p for p in parts if p))
            continue
        if _PROTO_RE.match(l) or _TIMEOUT_RE.match(l):
            continue
        rest.append(l.rstrip())
    if not remotes:
        return None
    return remotes, rest, max(first, 0)

def merge_ovpn(texts):
    """Fold profiles of one server that differ only in remote/proto (e.g. s7 TCP 70 + UDP 71) into one
    profile with every remote, so OpenVPN tries each transport. None when keys/settings differ.
    Mirrors ir.viranet.OvpnMerge in the app."""
    texts = [t for t in texts if t and t.strip()]
    if not texts:
        return None
    if len(texts) == 1:
        return texts[0]
    parsed = [_ovpn_parts(t) for t in texts]
    if any(p is None for p in parsed):
        return None
    body = lambda p: [l for l in p[1] if l.strip() and not l.lstrip().startswith(("#", ";"))]
    if any(body(p) != body(parsed[0]) for p in parsed):
        return None
    remotes = []
    for p in parsed:
        for r in p[0]:
            if r not in remotes:
                remotes.append(r)
    if len(remotes) == 1:
        return texts[0]
    _, rest, first = parsed[0]
    return "\n".join(rest[:first] + remotes + [f"connect-timeout {PER_REMOTE_TIMEOUT}"] + rest[first:])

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

@app.get("/api/config")
def api_config():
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
    return T.TemplateResponse(req, name, {"s": view_settings(), "msg": req.query_params.get("msg"),
                                          "csrf": ensure_csrf(req), **kw})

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

@app.get("/admin", response_class=HTMLResponse)
def dash(req: Request):
    need(req)
    shop, shop_error = _load_shop()
    o = db.q("SELECT * FROM orders ORDER BY id DESC LIMIT 30")
    return render(req, "desk.html", shop=shop, shop_error=shop_error, orders=o, fa=orders.STATUS_FA,
                  sales_on=orders.enabled())

_shop_cache = {"t": 0.0, "shop": None, "err": None}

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
    cards = []
    numbers = form.getlist("card_number")
    holders = form.getlist("card_holder")
    banks = form.getlist("card_bank")
    for i, number in enumerate(numbers):
        if str(number).strip():
            cards.append({
                "number": number,
                "holder": holders[i] if i < len(holders) else "",
                "bank": banks[i] if i < len(banks) else "",
            })
    if str(form.get("add_card_number") or "").strip():
        cards.append({
            "number": form.get("add_card_number"),
            "holder": form.get("add_card_holder") or "",
            "bank": form.get("add_card_bank") or "",
        })
    current = {}
    if gateway.orders_ready():
        try:
            current = gateway.shop()
        except Exception:
            current = {}
    methods = current.get("methods") if isinstance(current.get("methods"), dict) else {}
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

@app.post("/admin/api/card")
async def api_card(req: Request):
    need(req)
    body = await req.json()
    shop, err = _load_shop()
    if err:
        return _api_fail(err, 502)
    number = "".join(ch for ch in str(body.get("number") or "") if ch.isdigit())
    if len(number) < 8:
        return _api_fail("شماره کارت کوتاه است")
    cards = shop.get("cards") or []
    previous = "".join(ch for ch in str(body.get("previous") or "") if ch.isdigit())
    target = previous or number
    found = False
    for card in cards:
        if "".join(ch for ch in str(card.get("number") or "") if ch.isdigit()) == target:
            card["number"] = number
            card["holder"] = str(body.get("holder") or "")[:80]
            card["bank"] = str(body.get("bank") or "")[:40]
            found = True
    if not found:
        cards.append({"number": number, "holder": str(body.get("holder") or "")[:80], "bank": str(body.get("bank") or "")[:40]})
    shop["cards"] = cards
    saved, err = _commit_shop(shop)
    if err:
        return _api_fail(err, 502)
    return {"ok": True, "cards": saved["cards"]}

@app.post("/admin/orders/{oid}/{act}")
def order_act(req: Request, oid: int, act: str):
    need(req)
    m = orders.approve(oid) if act == "approve" else orders.reject(oid)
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

SETTING_KEYS = ["app_name", "app_package", "backend_public_url", "gateway_url", "card_number", "card_holder",
                "card_bank", "bot_platform", "bot_token", "admin_chat_id", "support_text", "default_group", "template_apk_url"]

@app.get("/admin/settings", response_class=HTMLResponse)
def settings_page(req: Request):
    need(req); return render(req, "settings.html", groups=db.q("SELECT * FROM groups"))

@app.post("/admin/settings")
async def settings_post(req: Request):
    need(req); f = await req.form()
    for k in SETTING_KEYS:
        if k in f: db.put(k, str(f[k]).strip())
    if f.get("gateway_token"):  # blank = keep current; never echo it back into the form
        db.put("gateway_token", str(f["gateway_token"]).strip())
    if f.get("gateway_orders_token"):
        db.put("gateway_orders_token", str(f["gateway_orders_token"]).strip())
    gh = str(f.get("github_token") or "").strip()
    if gh:
        if not updateguard.token_shape_ok(gh):
            return redir("/admin/settings", "قالب توکن GitHub نامعتبر است")
        db.put("github_token", gh)
    elif f.get("clear_github_token") == "1":
        db.put("github_token", "")
    icon = f.get("app_icon")
    if icon is not None and getattr(icon, "filename", ""):
        data = await icon.read()
        if not _png_icon_ok(data):
            return redir("/admin/settings", "آیکون باید PNG مربع‌مانند تا ۵۱۲ کیلوبایت باشد")
        # Fixed name under the data dir. The uploaded filename is never used as a path.
        (db.DATA_DIR / "app_icon.png").write_bytes(data); db.put("app_icon", "app_icon.png")
    return redir("/admin/settings", "ذخیره شد")

@app.post("/admin/test/{what}")
def test(req: Request, what: str):
    need(req)
    try:
        r = gateway.health() if what == "gateway" else (bot.send("پیام آزمایشی viranet ✅") or {"ok": False})
    except Exception:
        r = {"ok": False}
    # Upstream bodies and exception text stay out of the redirect (they can echo tokens).
    return redir("/admin/settings", "موفق" if r.get("ok") else "ناموفق")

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
BUILDER_HTML = HERE.parent.parent / "tools" / "apk-builder.html"
TEMPLATE_URL = "https://github.com/silent4time/ViraNet/releases"

@app.get("/admin/app", response_class=HTMLResponse)
def app_page(req: Request):
    need(req)
    info = {"has": APK_PATH.exists(), "size": APK_PATH.stat().st_size // 1024 if APK_PATH.exists() else 0,
            "when": time.strftime("%Y-%m-%d %H:%M", time.localtime(APK_PATH.stat().st_mtime)) if APK_PATH.exists() else ""}
    info.update(code=db.get("app_version_code"), name=db.get("app_version_name"), notes=db.get("app_notes"),
                tpl=updater.TEMPLATE_PATH.exists(), tpl_ver=db.get("template_version"))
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
    parser = MultiPartParser(req.headers, _chunks(bytes(buf)), max_files=2, max_fields=4, max_part_size=64 * 1024)
    try:
        form = await parser.parse()
    except MultiPartException:
        raise ValueError("form") from None
    upload = form.get("apk")
    notes = str(form.get("notes") or "")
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
    return bytes(data), notes

@app.post("/admin/app/upload")
async def app_upload(req: Request):
    need(req)
    try:
        data, notes = await _upload_bytes(req)
    except ValueError as e:
        return redir("/admin/app", "حجم APK بیش از حد مجاز است" if str(e) == "size" else "فایل APK معتبر نیست")
    try:
        inf = apkinfo.info(data)
    except Exception:
        return redir("/admin/app", "فایل APK معتبر نیست")
    old = int(db.get("app_version_code") or 0)
    if inf.get("version_code", 0) <= old:
        return redir("/admin/app", "versionCode این فایل (%s) باید از نسخه منتشرشده (%s) بیشتر باشد" % (inf.get("version_code"), old))
    digest = hashlib.sha256(data).hexdigest()
    part = APK_PATH.with_name(APK_PATH.name + ".part")
    with _pub_lock:
        if part.is_symlink():
            return redir("/admin/app", "مسیر فایل نامعتبر است")
        part.write_bytes(data)
        os.replace(part, APK_PATH)
        for k, v in {"app_version_code": inf.get("version_code", 0), "app_version_name": inf.get("version_name", ""),
                     "app_sha256": digest, "app_notes": updateguard.redact(notes.strip())[:4000]}.items():
            db.put(k, str(v))
        invalidate_publish_cache()
    return redir("/admin/app", "نسخه " + str(inf.get("version_name")) + " منتشر شد؛ اپ‌ها اعلان به‌روزرسانی می‌گیرند")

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

@app.get("/app/version")
def app_version(req: Request):
    """Public metadata for the installed app. Same JSON shape as before; no credential is required."""
    if not version_limiter.allow(updateguard.client_ip(req)):
        too_many(60)
    body = version_payload()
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
    return render(req, "about.html", st=st, log=updater.log(), notes=notes)

@app.post("/admin/update")
def do_update(req: Request):
    need(req)
    try:
        m = updater.run_update()
    except Exception as e:
        m = "خطا: " + updateguard.redact(str(e))[:200]
    return redir("/admin/about", m)
